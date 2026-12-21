"""Контролируемые A/B варианты output-контракта для eval v15.

Модуль используется в eval bundle (Kaggle). Он не должен зависеть от backend:
backend-импорты опциональны и только как источник канонической схемы, если
доступны. При недоступности используется встроенный fallback-контракт.

Варианты меняют только формат/контракт ответа модели. Retrieval, модель, LoRA,
датасет и инструментальный контур этим модулем не меняются.
"""

from __future__ import annotations

import json
import os
import warnings
from collections.abc import Mapping, Sequence
from enum import StrEnum
from typing import Any

V15_VARIANT_ENV = "V15_VARIANT"
COURTDRAFT_V15_VARIANT_ENV = "COURTDRAFT_V15_VARIANT"
# Позволяет локально подставить каноническую backend-схему DraftAnswer. На
# Kaggle backend недоступен, поэтому по умолчанию используется явный
# eval-контракт: иначе один и тот же вариант получал бы разные промпты в
# зависимости от окружения, и A/B был бы невоспроизводим.
USE_BACKEND_SCHEMA_ENV = "V15_USE_BACKEND_SCHEMA"
EVAL_ANSWER_SCHEMA_VERSION = "eval-answer-v1"

# Минимальный контракт, совместимый с eval_drtulu: парсер ждёт <answer> с JSON,
# метрики читают answer/citations/norms/needs_review/gaps и draft facts/items.
_FALLBACK_ANSWER_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": True,
    "required": ["answer", "citations", "norms", "needs_review", "gaps"],
    "properties": {
        "answer": {"type": "string", "description": "Краткий ответ по материалам дела."},
        "citations": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": True,
                "required": ["doc_id", "quote"],
                "properties": {
                    "doc_id": {"type": "string"},
                    "quote": {"type": "string"},
                    "page": {"type": ["integer", "null"]},
                },
            },
        },
        "norms": {
            "type": "array",
            "items": {
                "anyOf": [
                    {"type": "string"},
                    {
                        "type": "object",
                        "additionalProperties": True,
                        "properties": {
                            "title": {"type": "string"},
                            "citation": {"type": "string"},
                        },
                    },
                ]
            },
        },
        "needs_review": {"type": "boolean"},
        "gaps": {"type": "array", "items": {"type": "string"}},
        "facts": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": True,
                "required": ["fact", "quote", "doc_id"],
                "properties": {
                    "fact_id": {"type": "string"},
                    "fact": {"type": "string"},
                    "quote": {"type": "string"},
                    "doc_id": {"type": "string"},
                    "evidence_id": {"type": "string"},
                    "page": {"type": ["integer", "null"]},
                },
            },
        },
    },
}

_FEW_SHOT_EXAMPLE: dict[str, Any] = {
    "answer": "<краткий ответ по существу задания>",
    "citations": [
        {
            "doc_id": "<doc_id из материалов дела>",
            "quote": "<дословное предложение из этого документа>",
            "page": 1,
        }
    ],
    "norms": [],
    "needs_review": False,
    "gaps": [],
    "facts": [
        {
            "fact_id": "f-1",
            "fact": "<подтверждённый факт>",
            "quote": "<дословное предложение из этого документа>",
            "doc_id": "<doc_id из материалов дела>",
            "evidence_id": "<doc_id:pN>",
            "page": 1,
        }
    ],
}

_EVIDENCE_PACK_EXAMPLE: dict[str, Any] = {
    "answer": "<краткий ответ по существу задания>",
    "citations": [
        {
            "doc_id": "<doc_id из переданного контекста>",
            "quote": "<дословное предложение из переданного контекста>",
            "page": 2,
        }
    ],
    "norms": [],
    "needs_review": False,
    "gaps": [],
    "facts": [
        {
            "fact_id": "fact-1",
            "fact": "<факт, подтверждённый evidence>",
            "quote": "<дословное предложение из переданного контекста>",
            "doc_id": "<doc_id из переданного контекста>",
            "evidence_id": "<evidence_id>",
            "page": 2,
        }
    ],
}


class V15Variant(StrEnum):
    """Варианты A-E из Phase 5 writing-block v15."""

    BASELINE = "baseline"  # A: v7 baseline
    SCHEMA = "schema"  # B: v7 + точная JSON Schema
    SCHEMA_EXAMPLE = "schema_example"  # C: + полный пример
    CONSTRAINED = "constrained"  # D: + constrained decoding (если runtime умеет)
    EVIDENCE_PACK = "evidence_pack"  # E: + структурированный EvidencePack + citation contract


_VARIANT_ALIASES: dict[str, V15Variant] = {
    "a": V15Variant.BASELINE,
    "baseline": V15Variant.BASELINE,
    "v7": V15Variant.BASELINE,
    "v7_baseline": V15Variant.BASELINE,
    "b": V15Variant.SCHEMA,
    "schema": V15Variant.SCHEMA,
    "json_schema": V15Variant.SCHEMA,
    "c": V15Variant.SCHEMA_EXAMPLE,
    "schema_example": V15Variant.SCHEMA_EXAMPLE,
    "schema+example": V15Variant.SCHEMA_EXAMPLE,
    "d": V15Variant.CONSTRAINED,
    "constrained": V15Variant.CONSTRAINED,
    "schema_example_constrained": V15Variant.CONSTRAINED,
    "e": V15Variant.EVIDENCE_PACK,
    "evidence_pack": V15Variant.EVIDENCE_PACK,
    "evidencepack": V15Variant.EVIDENCE_PACK,
}


def _normalize_variant_name(value: str) -> str:
    return value.strip().lower().replace("-", "_").replace(" ", "_")


def resolve_variant(env: Mapping[str, str] | None = None) -> V15Variant:
    """Читает вариант из V15_VARIANT (или COURTDRAFT_V15_VARIANT).

    По умолчанию BASELINE. Неизвестное значение не ломает запуск: возвращаем
    BASELINE и выдаём предупреждение, чтобы A/B запуск был наблюдаемым.
    """
    source = env if env is not None else os.environ
    raw = source.get(V15_VARIANT_ENV)
    if raw is None or not str(raw).strip():
        raw = source.get(COURTDRAFT_V15_VARIANT_ENV)
    if raw is None or not str(raw).strip():
        return V15Variant.BASELINE

    normalized = _normalize_variant_name(str(raw))
    resolved = _VARIANT_ALIASES.get(normalized)
    if resolved is not None:
        return resolved

    warnings.warn(
        f"Unknown {V15_VARIANT_ENV}={raw!r}; falling back to {V15Variant.BASELINE.value}",
        RuntimeWarning,
        stacklevel=2,
    )
    return V15Variant.BASELINE


def _backend_schema_requested() -> bool:
    return os.getenv(USE_BACKEND_SCHEMA_ENV, "").strip().lower() in {"1", "true", "yes", "on"}


def _load_backend_schema() -> dict[str, Any] | None:
    """Пытается взять каноническую DraftAnswer-схему из backend.

    Только по явному запросу через ``V15_USE_BACKEND_SCHEMA``. Схема DraftAnswer
    требует ``sections``/``needs_review: list[str]`` и не совпадает с eval
    контрактом, поэтому молчаливая подмена сделала бы A/B невоспроизводимым.
    """
    if not _backend_schema_requested():
        return None
    try:
        from app.drafting.draft_output_schema import answer_json_schema

        schema = answer_json_schema()
    except Exception:  # noqa: BLE001 - fallback нужен для автономного eval bundle
        return None
    if isinstance(schema, dict):
        return schema
    return None


def get_answer_schema() -> dict[str, Any]:
    """Возвращает JSON Schema eval-ответа.

    По умолчанию — стабильный eval-контракт ``eval-answer-v1``. Backend-схема
    DraftAnswer подставляется только при ``V15_USE_BACKEND_SCHEMA=1``.
    """
    return _load_backend_schema() or json.loads(json.dumps(_FALLBACK_ANSWER_SCHEMA))


def eval_contract_info() -> dict[str, Any]:
    """Машиночитаемая идентификация контракта, попавшего в промпт."""
    backend = _load_backend_schema()
    return {
        "schema_version": EVAL_ANSWER_SCHEMA_VERSION,
        "source": "backend:DraftAnswer" if backend is not None else "eval:reduced_answer",
        "use_backend_schema_env": USE_BACKEND_SCHEMA_ENV,
        "backend_schema_requested": _backend_schema_requested(),
        "required_fields": list(_FALLBACK_ANSWER_SCHEMA["required"]),
    }


def validate_answer_contract(payload: object) -> list[str]:
    """Локальная структурная проверка eval-контракта без внешних зависимостей.

    Возвращает список ошибок; пустой список — ответ валиден. Проверяются только
    типы и обязательные поля, без семантики фактов/цитат.
    """
    if not isinstance(payload, dict):
        return ["answer должен быть JSON-объектом"]

    errors: list[str] = []
    required = ("answer", "citations", "norms", "needs_review", "gaps")
    for key in required:
        if key not in payload:
            errors.append(f"отсутствует обязательное поле '{key}'")

    if "answer" in payload and not isinstance(payload["answer"], str):
        errors.append("'answer' должен быть строкой")

    if "needs_review" in payload and not isinstance(payload["needs_review"], bool):
        errors.append("'needs_review' должен быть boolean")

    for key in ("citations", "norms", "gaps"):
        if key in payload and not isinstance(payload[key], list):
            errors.append(f"'{key}' должен быть массивом")

    citations = payload.get("citations")
    if isinstance(citations, list):
        for index, item in enumerate(citations):
            if not isinstance(item, dict):
                errors.append(f"citations[{index}] должен быть объектом")
                continue
            doc_id = item.get("doc_id") or item.get("document_id")
            if not isinstance(doc_id, str) or not doc_id.strip():
                errors.append(f"citations[{index}].doc_id обязателен")
            if not isinstance(item.get("quote"), str) or not str(item.get("quote")).strip():
                errors.append(f"citations[{index}].quote обязателен")

    facts = payload.get("facts")
    if facts is not None and not isinstance(facts, list):
        errors.append("'facts' должен быть массивом")
    elif isinstance(facts, list):
        for index, item in enumerate(facts):
            if not isinstance(item, dict):
                errors.append(f"facts[{index}] должен быть объектом")
                continue
            for field_name in ("fact", "quote", "doc_id"):
                value = item.get(field_name)
                if not isinstance(value, str) or not value.strip():
                    errors.append(f"facts[{index}].{field_name} обязателен")

    return errors


def _schema_block() -> str:
    schema = get_answer_schema()
    return (
        "JSON Schema ответа (строго соблюдать ключи и типы):\n"
        f"```json\n{json.dumps(schema, ensure_ascii=False, indent=2)}\n```"
    )


def _example_block(example: Mapping[str, Any] | None = None) -> str:
    payload = dict(example or _FEW_SHOT_EXAMPLE)
    return (
        "Пример валидного ответа (только структура, не факты):\n"
        "Текст в угловых скобках — заглушки. Не переноси их в ответ: замени "
        "дословными предложениями из документов дела.\n"
        f"<answer>\n{json.dumps(payload, ensure_ascii=False, indent=2)}\n</answer>"
    )


def build_output_instruction(variant: V15Variant | str) -> str:
    """Возвращает текст инструкции для выбранного варианта.

    BASELINE возвращает пустую строку, чтобы не менять поведение v7.
    """
    resolved = (
        variant
        if isinstance(variant, V15Variant)
        else V15Variant(_normalize_variant_name(str(variant)))
    )
    if resolved == V15Variant.BASELINE:
        return ""

    common = (
        "Верни финальный ответ только внутри <answer>...</answer>.\n"
        "Внутри должен быть один валидный JSON-объект, без Markdown и без текста снаружи."
    )
    schema = _schema_block()

    if resolved == V15Variant.SCHEMA:
        return f"{common}\n\n{schema}"

    if resolved == V15Variant.SCHEMA_EXAMPLE:
        return f"{common}\n\n{schema}\n\n{_example_block()}"

    if resolved == V15Variant.CONSTRAINED:
        return (
            f"{common}\n\n"
            f"{schema}\n\n"
            f"{_example_block()}\n\n"
            "Constrained decoding: если runtime поддерживает JSON schema / grammar, "
            "ответ должен быть сгенерирован по этой схеме."
        )

    if resolved == V15Variant.EVIDENCE_PACK:
        return (
            f"{common}\n\n"
            f"{schema}\n\n"
            f"{_example_block(_EVIDENCE_PACK_EXAMPLE)}\n\n"
            "EvidencePack/citation contract: используй только факты из переданного контекста. "
            "Используй сведения только из переданного контекста; ничего не выдумывай. "
            "Каждый факт/цитата должны ссылаться на переданные идентификаторы: fact_id, "
            "evidence_id, document_id/doc_id, page, quote. Не придумывай ID, страницы, "
            "цитаты, нормы или факты вне контекста."
        )

    raise ValueError(f"Unsupported variant: {variant!r}")


def _append_instruction(content: str, instruction: str) -> str:
    base = content or ""
    if not instruction:
        return base
    if not base:
        return instruction
    separator = "\n\n" if not base.endswith("\n") else "\n"
    return f"{base}{separator}{instruction}"


def augment_messages(
    messages: Sequence[Mapping[str, Any]],
    variant: V15Variant | str,
) -> list[dict[str, Any]]:
    """Возвращает новую историю сообщений с инструкцией варианта.

    Исходные messages и вложенные dict не мутируются. Инструкция добавляется
    только к последнему user-сообщению; если user-сообщений нет — к последнему
    system-сообщению; если нет ни одного — создаётся одно user-сообщение.
    """
    resolved = (
        variant
        if isinstance(variant, V15Variant)
        else V15Variant(_normalize_variant_name(str(variant)))
    )
    instruction = build_output_instruction(resolved)
    cloned: list[dict[str, Any]] = [dict(message) for message in messages]

    if not instruction:
        return cloned

    target_index: int | None = None
    for index in range(len(cloned) - 1, -1, -1):
        if cloned[index].get("role") == "user":
            target_index = index
            break
    if target_index is None:
        for index in range(len(cloned) - 1, -1, -1):
            if cloned[index].get("role") == "system":
                target_index = index
                break

    if target_index is None:
        cloned.append({"role": "user", "content": instruction})
        return cloned

    target = dict(cloned[target_index])
    content = target.get("content")
    if not isinstance(content, str):
        content = "" if content is None else str(content)
    target["content"] = _append_instruction(content, instruction)
    cloned[target_index] = target
    return cloned


def variant_metadata(variant: V15Variant | str) -> dict[str, Any]:
    """Машиночитаемое описание варианта для логов/отчётов."""
    resolved = (
        variant
        if isinstance(variant, V15Variant)
        else V15Variant(_normalize_variant_name(str(variant)))
    )
    common_unchanged = [
        "retrieval",
        "model",
        "LoRA adapter",
        "dataset",
        "tool loop / case index",
    ]
    expected = {
        V15Variant.BASELINE: "Контроль: поведение v7 без изменений output-контракта.",
        V15Variant.SCHEMA: "Добавлена точная JSON Schema без few-shot примера.",
        V15Variant.SCHEMA_EXAMPLE: "Добавлены JSON Schema и полный few-shot пример.",
        V15Variant.CONSTRAINED: (
            "Добавлены JSON Schema, пример и запрос constrained decoding "
            "при поддержке runtime."
        ),
        V15Variant.EVIDENCE_PACK: (
            "Добавлены schema/example и жёсткий citation/evidence contract "
            "по переданному контексту."
        ),
    }
    return {
        "variant": resolved.value,
        "variant_name": resolved.name,
        "env": V15_VARIANT_ENV,
        "expected_difference": expected[resolved],
        "must_not_change": common_unchanged,
        "output_wrapper": "<answer>...</answer>",
        "schema_included": resolved != V15Variant.BASELINE,
        "schema_contract": eval_contract_info(),
        "example_included": resolved
        in {V15Variant.SCHEMA_EXAMPLE, V15Variant.CONSTRAINED, V15Variant.EVIDENCE_PACK},
        "constrained_decoding_requested": resolved == V15Variant.CONSTRAINED,
        # Честная фиксация: HF `generate` в этом runtime не принимает grammar/schema,
        # поэтому D — prompt-level запрос, а не машинно-форсированный JSON.
        "constrained_decoding_enforced": False,
        "constrained_decoding_note": (
            "HF runtime не форсирует grammar; вариант D остаётся prompt-level. "
            "Разницу нельзя приписывать constrained decoding."
        ),
        "evidence_pack_contract": resolved == V15Variant.EVIDENCE_PACK,
    }


__all__ = [
    "COURTDRAFT_V15_VARIANT_ENV",
    "EVAL_ANSWER_SCHEMA_VERSION",
    "USE_BACKEND_SCHEMA_ENV",
    "V15_VARIANT_ENV",
    "V15Variant",
    "augment_messages",
    "build_output_instruction",
    "eval_contract_info",
    "get_answer_schema",
    "resolve_variant",
    "validate_answer_contract",
    "variant_metadata",
]
