"""Structured-output layer for weak/local models.

Flow: schema -> validate -> repair/retry (N attempts) -> deterministic fallback.

Design goals:
- Never trust a weak model's raw text: always parse and validate against a JSON schema.
- On invalid output, send a focused repair message with the validation errors and retry
  (temperature forced to 0 for repairs).
- If all attempts fail, return a caller-provided deterministic fallback (or `failed`).
- Fail-safe: adapter errors are recorded, never raised to the caller.

Signals only: the result is model output validated against a schema — not verified data.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from app.harnesses.adapters.base import ModelAdapterError, ModelResponse

logger = logging.getLogger(__name__)

try:
    import jsonschema  # type: ignore

    _HAS_JSONSCHEMA = True
except Exception:  # noqa: BLE001
    _HAS_JSONSCHEMA = False


@dataclass(slots=True)
class StructuredResult:
    status: str  # ok | repaired | fallback | failed
    value: Any = None
    attempts: int = 0
    errors: list[str] = field(default_factory=list)
    fallback_used: bool = False
    raw_texts: list[str] = field(default_factory=list)
    usage: dict[str, Any] = field(default_factory=dict)
    schema_validated: bool = False
    prompt_ref: dict[str, Any] | None = None
    input_guard: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "value": self.value,
            "attempts": self.attempts,
            "errors": list(self.errors),
            "fallback_used": self.fallback_used,
            "raw_texts": list(self.raw_texts),
            "usage": dict(self.usage),
            "schema_validated": self.schema_validated,
            "prompt_ref": dict(self.prompt_ref) if self.prompt_ref else None,
            "input_guard": dict(self.input_guard) if self.input_guard else None,
        }


def extract_json(text: str) -> Any | None:
    """Best-effort JSON extraction from model text (direct, fenced, first {...})."""
    if not text:
        return None
    candidate = text.strip()
    try:
        return json.loads(candidate)
    except Exception as exc:
        # В лог попадает только тип ошибки: сырой ответ модели может содержать данные дела.
        logger.debug("Не удалось разобрать JSON напрямую: %s", type(exc).__name__)
    fenced = re.search(r"```(?:json)?\s*(.+?)```", candidate, re.DOTALL)
    if fenced:
        try:
            return json.loads(fenced.group(1).strip())
        except Exception as exc:
            logger.debug("Не удалось разобрать JSON в блоке markdown: %s", type(exc).__name__)
    block = re.search(r"\{.*\}", candidate, re.DOTALL)
    if block:
        try:
            return json.loads(block.group(0))
        except Exception as exc:
            logger.debug(
                "Не удалось разобрать JSON внутри текстового ответа: %s", type(exc).__name__
            )
    return None


def validate_value(
    value: Any, schema: dict[str, Any], *, validator: Callable[[Any], Sequence[str]] | None = None
) -> list[str]:
    """Validate a parsed value against a JSON schema (and an optional custom validator)."""
    errors: list[str] = []
    if value is None:
        return ["not_json"]
    if _HAS_JSONSCHEMA:
        try:
            jsonschema.validate(instance=value, schema=schema)
        except jsonschema.ValidationError as exc:
            path = (
                ".".join(str(p) for p in exc.absolute_path)
                if getattr(exc, "absolute_path", None)
                else ""
            )
            errors.append(f"{path or '$'}: {exc.message}")
        except jsonschema.SchemaError as exc:
            errors.append(f"schema_error: {exc.message}")
    else:
        # minimal fallback validator: required + top-level types
        required = schema.get("required") or []
        if isinstance(value, dict):
            for key in required:
                if key not in value:
                    errors.append(f"missing required: {key}")
            props = schema.get("properties") or {}
            for key, spec in props.items():
                if (
                    key in value
                    and isinstance(spec, dict)
                    and "type" in spec
                    and not _type_ok(value[key], spec["type"])
                ):
                    errors.append(f"{key}: expected {spec['type']}")
        else:
            errors.append("expected object")
    if validator is not None:
        try:
            errors.extend([str(e) for e in validator(value)])
        except Exception as exc:  # noqa: BLE001
            errors.append(f"validator_error: {exc}")
    return errors


def _type_ok(value: Any, expected: str) -> bool:
    return {
        "string": isinstance(value, str),
        "number": isinstance(value, (int, float)) and not isinstance(value, bool),
        "integer": isinstance(value, int) and not isinstance(value, bool),
        "boolean": isinstance(value, bool),
        "array": isinstance(value, list),
        "object": isinstance(value, dict),
        "null": value is None,
    }.get(expected, True)


def repair_prompt(schema: dict[str, Any], errors: Sequence[str]) -> str:
    schema_text = json.dumps(schema, ensure_ascii=False)
    err_text = "; ".join(list(errors)[:10])
    return (
        "Предыдущий ответ не прошёл проверку схемы. Ошибки: "
        f"{err_text}. Верни ТОЛЬКО корректный JSON, строго по схеме, без пояснений:\n{schema_text}"
    )


async def run_structured(
    adapter: Any,
    messages: Sequence[dict[str, str]],
    schema: dict[str, Any],
    *,
    validator: Callable[[Any], Sequence[str]] | None = None,
    max_attempts: int = 3,
    max_tokens: int = 512,
    temperature: float = 0.0,
    fallback: Any | Callable[[], Any] | None = None,
    thinking: bool | None = None,
) -> StructuredResult:
    """Schema -> validate -> repair/retry -> deterministic fallback. Fail-safe (never raises)."""
    if max_attempts < 1:
        max_attempts = 1
    raw_texts: list[str] = []
    errors: list[str] = []
    usage: dict[str, Any] = {}
    convo = list(messages)
    tokens = max_tokens

    for attempt in range(1, max_attempts + 1):
        try:
            resp: ModelResponse = await adapter.generate(
                convo,
                max_tokens=tokens,
                temperature=temperature if attempt == 1 else 0.0,
                response_schema=schema,
                thinking=thinking,
            )
        except ModelAdapterError as exc:
            errors.append(f"adapter_error:{exc.kind}:{exc}")
            break
        except Exception as exc:  # noqa: BLE001
            errors.append(f"adapter_exception:{type(exc).__name__}:{exc}")
            break

        raw_texts.append(resp.text or "")
        usage = dict(resp.usage or {})
        value = (
            resp.structured_data
            if isinstance(resp.structured_data, dict)
            else extract_json(resp.text or "")
        )
        errs = validate_value(value, schema, validator=validator)
        if not errs:
            return StructuredResult(
                status="ok" if attempt == 1 else "repaired",
                value=value,
                attempts=attempt,
                errors=errors,
                raw_texts=raw_texts,
                usage=usage,
                schema_validated=True,
            )
        # Обрыв по лимиту токенов — это не «модель не умеет JSON», а
        # «ответ не поместился». Повторяем с удвоенным лимитом, иначе
        # многословная модель всегда выглядит сломанной.
        finish = str(getattr(resp, "finish_reason", "") or "")
        if finish == "length" and tokens < 1024:
            tokens = min(tokens * 2, 1024)
            errors.append(f"attempt_{attempt}: truncated at {tokens // 2} tokens")
        else:
            errors.append(f"attempt_{attempt}: " + "; ".join(errs[:6]))
        convo = list(messages) + [
            {"role": "assistant", "content": (resp.text or "")[:4000]},
            {"role": "user", "content": repair_prompt(schema, errs)},
        ]

    if fallback is not None:
        try:
            fb = fallback() if callable(fallback) else fallback
            return StructuredResult(
                status="fallback",
                value=fb,
                attempts=len(raw_texts),
                errors=errors,
                fallback_used=True,
                raw_texts=raw_texts,
                usage=usage,
                schema_validated=False,
            )
        except Exception as exc:  # noqa: BLE001
            errors.append(f"fallback_error:{type(exc).__name__}:{exc}")

    return StructuredResult(
        status="failed",
        value=None,
        attempts=len(raw_texts),
        errors=errors,
        raw_texts=raw_texts,
        usage=usage,
        schema_validated=False,
    )


# ---------------------------------------------------------------------------
# Domain helper: fact extraction with deterministic fallback
# ---------------------------------------------------------------------------

FACT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["amounts", "dates"],
    "properties": {
        "amounts": {"type": "array", "items": {"type": "string"}},
        "dates": {"type": "array", "items": {"type": "string"}},
        "parties": {"type": "array", "items": {"type": "string"}},
        "summary": {"type": "string"},
    },
    "additionalProperties": False,
}


#: Суммы, записанные без «руб.»: «20 921 (стоимость ущерба)», «10 460,76».
#: Требуем либо разряды через пробел, либо копейки — иначе правило начнёт
#: вытаскивать годы, номера статей и номера дел.
BARE_AMOUNT_RE = re.compile(
    r"(?<![\d.,])(\d{1,3}(?:[ \u00a0]\d{3})+(?:[.,]\d{2})?|\d{3,}[.,]\d{2})(?![\d])"
)
#: Числа, после которых в тексте стоит признак года/даты/номера.
BARE_AMOUNT_STOP = re.compile(r"\s*(?:год|года|г\.|руб|₽|%|№)", re.IGNORECASE)
#: «5530 (пять тысяч пятьсот тридцать) рублей» — сумма прописью в скобках.
#: Обычная запись в протоколах; валюта стоит после скобок и не примыкает
#: к числу, поэтому оба шаблона выше её пропускают.
AMOUNT_WORDS_RE = re.compile(
    r"(?<![\d.,])(\d{1,3}(?:[ \u00a0]\d{3})+|\d{3,})\s*"
    r"\([а-яё\s\-]{3,80}\)\s*(?:руб|₽)",
    re.IGNORECASE,
)


def _bare_amounts(src: str) -> list[str]:
    found: list[str] = []
    for match in AMOUNT_WORDS_RE.finditer(src):
        found.append(match.group(1))
    for match in BARE_AMOUNT_RE.finditer(src):
        value = match.group(1)
        if BARE_AMOUNT_STOP.match(src, match.end()):
            continue
        # Год, записанный с разрядом («2 013»), суммой не является.
        digits = re.sub(r"\D", "", value)
        if len(digits) == 4 and 1900 <= int(digits) <= 2100 and not re.search(r"[.,]\d{2}$", value):
            continue
        found.append(value)
    return found


def deterministic_facts(text: str) -> dict[str, Any]:
    """Deterministic fallback: regex extraction of amounts and dates (no model)."""
    src = text or ""
    amounts = re.findall(r"\d[\d\s\u00a0.,]*\s*(?:руб(?:\.|лей|ля|ль)?|₽)", src, re.IGNORECASE)
    # Второй проход: суммы без валюты. В протоколах и расчётах они обычны,
    # а первый шаблон их пропускал — на golden это 6 сумм из 39 доступных.
    amounts += _bare_amounts(src)
    dates = re.findall(r"\b\d{2}\.\d{2}\.\d{4}\b", src)

    # de-dup preserving order, cap
    def _dedup(seq: Iterable[str]) -> list[str]:
        seen: set[str] = set()
        out: list[str] = []
        for x in seq:
            x = re.sub(r"\s+", " ", x).strip()
            if x and x not in seen:
                seen.add(x)
                out.append(x)
        return out[:20]

    return {
        "amounts": _dedup(amounts),
        "dates": _dedup(dates),
        "parties": [],
        "summary": "deterministic fallback (regex); model output was unavailable or invalid",
    }


async def extract_facts_structured(
    adapter: Any, text: str, *, max_attempts: int = 3, max_tokens: int = 128
) -> StructuredResult:
    """Extract facts via structured output with a deterministic regex fallback."""
    from app.harnesses.input_guard import guard_input

    guarded = guard_input(text, mode="wrap")
    if guarded.blocked:
        return StructuredResult(
            status="fallback",
            value=deterministic_facts(text),
            fallback_used=True,
            errors=["prompt_injection_suspected"],
            input_guard=guarded.to_dict(),
        )

    system_prompt = "Ты извлекаешь факты из судебного документа. Верни только JSON по схеме."
    ref: dict[str, Any] | None = None
    try:
        from app.harnesses.prompt_registry import default_registry

        spec = default_registry().get("fact_extraction")
        system_prompt = spec.template
        ref = {"prompt_id": spec.prompt_id, "version": spec.version, "sha256": spec.sha256}
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "Не удалось загрузить промпт fact_extraction (%s); используется резервный промпт",
            type(exc).__name__,
        )
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": guarded.text[:12000]},
    ]
    res = await run_structured(
        adapter,
        messages,
        FACT_SCHEMA,
        max_attempts=max_attempts,
        max_tokens=max_tokens,
        fallback=lambda: deterministic_facts(text),
    )
    res.prompt_ref = ref
    res.input_guard = guarded.to_dict()
    return res
