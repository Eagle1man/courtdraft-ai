"""Метрики v15: раздельно фиксируют формат ответа и качество содержания.

Модуль намеренно чистый: только stdlib. Импорт backend/runtime опционален
и не используется по умолчанию; ``app.drafting.structured_output`` можно
подключить только как внешний валидатор (try/except), но базовые проверки
реализованы локально, чтобы метрики были переносимы и детерминированы.

Формулы content-метрик зеркалируют ``artifacts/eval_bundle/eval/eval_drtulu.py``
(``score_fact_recall``, ``score_draft_atomic``/coverage, ``score_link_accuracy``,
``score_citation_precision``, ``score_hallucination_count``,
``score_refusal_on_negative``). Реализация локальная (без runtime-зависимостей
eval bundle), чтобы модуль работал автономно; при несовпадении источником
истины для этой версии считается данная спецификация.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any

__all__ = [
    "ContentMetrics",
    "FormatMetrics",
    "compute_content_metrics",
    "compute_format_metrics",
    "separate_format_and_content",
]


_ANSWER_RE = re.compile(r"<answer\s*>.*?</answer\s*>", re.DOTALL | re.IGNORECASE)
_NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)?")


@dataclass(slots=True)
class FormatMetrics:
    """Метрики формата/парсинга ответа (без оценки юридического качества)."""

    total: int
    wrapper_compliance_rate: float
    json_parse_rate: float
    schema_valid_rate: float
    answer_json_rate: float
    citation_presence_rate: float
    citation_source_valid_rate: float
    non_empty_draft_rate: float

    def to_dict(self) -> dict[str, float | int]:
        return asdict(self)


@dataclass(slots=True)
class ContentMetrics:
    """Метрики содержания (без смешивания с ошибками формата)."""

    fact_recall: float
    draft_coverage: float
    link_accuracy: float
    citation_precision: float
    hallucination_avg: float
    refusal_on_negative: float

    def to_dict(self) -> dict[str, float]:
        return asdict(self)


def compute_format_metrics(
    records: list[dict[str, Any]],
    *,
    schema_validator: Callable[[dict[str, Any]], Any] | None = None,
) -> FormatMetrics:
    """Посчитать форматные метрики по списку записей.

    Ожидаемые поля записи (все опциональны):
    - ``raw``: сырой ответ модели.
    - ``answer_json``: распарсенный JSON-объект или None.
    - ``parse_status``: статус парсинга (строка/enum).
    - ``citations``: список цитат (если нет, берётся из ``answer_json.citations``).
    - ``answer_text``: текст ответа (если нет, берётся из ``answer_json.answer``/text).

    На пустом входе возвращает нули и ``total=0`` (без деления на ноль).
    """
    total = len(records)
    if total == 0:
        return FormatMetrics(
            total=0,
            wrapper_compliance_rate=0.0,
            json_parse_rate=0.0,
            schema_valid_rate=0.0,
            answer_json_rate=0.0,
            citation_presence_rate=0.0,
            citation_source_valid_rate=0.0,
            non_empty_draft_rate=0.0,
        )

    wrapper_ok = 0
    json_ok = 0
    schema_ok = 0
    answer_json_ok = 0
    citation_present = 0
    citation_source_valid = 0
    citation_source_total = 0
    non_empty = 0

    for record in records:
        raw = _as_text(record.get("raw"))
        answer_json = _as_dict(record.get("answer_json"))
        parse_status = _status_name(record.get("parse_status"))
        citations = _get_citations(record, answer_json)
        answer_text = _get_answer_text(record, answer_json)

        if _has_answer_wrapper(raw):
            wrapper_ok += 1

        if _is_json_parsed(answer_json, parse_status):
            json_ok += 1

        if answer_json is not None:
            answer_json_ok += 1

        if _is_schema_valid(answer_json, parse_status, schema_validator):
            schema_ok += 1

        if citations:
            citation_present += 1
        for citation in citations:
            citation_source_total += 1
            if _citation_has_valid_source(citation):
                citation_source_valid += 1

        if answer_text.strip():
            non_empty += 1

    return FormatMetrics(
        total=total,
        wrapper_compliance_rate=_safe_rate(wrapper_ok, total),
        json_parse_rate=_safe_rate(json_ok, total),
        schema_valid_rate=_safe_rate(schema_ok, total),
        answer_json_rate=_safe_rate(answer_json_ok, total),
        citation_presence_rate=_safe_rate(citation_present, total),
        citation_source_valid_rate=_safe_rate(citation_source_valid, citation_source_total),
        non_empty_draft_rate=_safe_rate(non_empty, total),
    )


def compute_content_metrics(
    records: list[dict[str, Any]],
    gold: Sequence[dict[str, Any]] | Mapping[str, dict[str, Any]] | None = None,
) -> ContentMetrics:
    """Посчитать content-метрики отдельно от формата.

    ``records`` — записи eval (detail rows). ``gold`` опционален: mapping id->gold
    или список gold-записей с ``id``. Если ``gold`` не задан, ожидаемые поля
    берутся из самой записи (``expected``/``meta``/``task``/``case_docs``).

    Метрики, не применимые ни к одной записи (например нет negative/link/draft),
    возвращаются как 0.0 при отсутствии данных, чтобы не было деления на ноль.
    """
    gold_by_id = _index_gold(gold)
    fact_scores: list[float] = []
    draft_scores: list[float] = []
    link_scores: list[float] = []
    citation_ok = 0
    citation_total = 0
    hallucinations: list[float] = []
    refusal_scores: list[float] = []

    for record in records:
        example = _resolve_example(record, gold_by_id)
        answer_json = _as_dict(record.get("answer_json"))
        answer_text = _get_answer_text(record, answer_json)
        case_docs = _get_case_docs(record, example)

        fact = _score_fact_recall(example, answer_text, answer_json)
        if fact is not None:
            fact_scores.append(fact)

        draft = _score_draft_atomic(example, answer_text, answer_json)
        if draft is not None:
            draft_scores.append(draft)

        link = _score_link_accuracy(example, answer_text, answer_json)
        if link is not None:
            link_scores.append(1.0 if link else 0.0)

        ok, total = _score_citation_precision(answer_json, case_docs)
        citation_ok += ok
        citation_total += total

        hallucinations.append(float(_score_hallucination_count(answer_json, case_docs, answer_text)))

        refusal = _score_refusal_on_negative(example, answer_json, answer_text)
        if refusal is not None:
            refusal_scores.append(1.0 if refusal else 0.0)

    return ContentMetrics(
        fact_recall=_safe_mean(fact_scores),
        draft_coverage=_safe_mean(draft_scores),
        link_accuracy=_safe_mean(link_scores),
        citation_precision=_safe_rate(citation_ok, citation_total),
        hallucination_avg=_safe_mean(hallucinations),
        refusal_on_negative=_safe_mean(refusal_scores),
    )


def separate_format_and_content(
    records: list[dict[str, Any]],
    *,
    gold: Sequence[dict[str, Any]] | Mapping[str, dict[str, Any]] | None = None,
    schema_validator: Callable[[dict[str, Any]], Any] | None = None,
) -> dict[str, Any]:
    """Вернуть явный отчёт, где формат и содержание разделены.

    ``draft_coverage_positive_is_not_enough`` выставляется в True, когда есть
    признаки содержания (draft_coverage > 0), но формат не полностью валиден.
    Это защищает от ложного вывода «coverage вырос, значит всё хорошо».
    """
    fmt = compute_format_metrics(records, schema_validator=schema_validator)
    content = compute_content_metrics(records, gold)
    has_citations = any(
        _get_citations(record, _as_dict(record.get("answer_json"))) for record in records
    )
    required_rates = [
        fmt.wrapper_compliance_rate,
        fmt.json_parse_rate,
        fmt.schema_valid_rate,
        fmt.answer_json_rate,
    ]
    # Citation source validity применима только когда цитаты вообще есть:
    # иначе отказ/negative без цитат ложно помечался бы как format failure.
    if has_citations:
        required_rates.append(fmt.citation_source_valid_rate)
    format_ok = fmt.total > 0 and all(value == 1.0 for value in required_rates)
    return {
        "format": fmt.to_dict(),
        "content": content.to_dict(),
        "format_ok": format_ok,
        "draft_coverage_positive_is_not_enough": content.draft_coverage > 0.0 and not format_ok,
        "interpretation": (
            "Формат и содержание считаются раздельно: высокий draft_coverage "
            "не компенсирует битый wrapper/JSON/schema/citations."
        ),
    }


# -----------------------------
# Format helpers
# -----------------------------


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return str(value)


def _as_dict(value: Any) -> dict[str, Any] | None:
    return value if isinstance(value, dict) else None


def _status_name(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip().upper()
    name = getattr(value, "name", None)
    if isinstance(name, str):
        return name.strip().upper()
    return str(value).strip().upper()


def _has_answer_wrapper(raw: str) -> bool:
    return bool(_ANSWER_RE.search(raw or ""))


def _is_json_parsed(answer_json: dict[str, Any] | None, parse_status: str) -> bool:
    if answer_json is not None:
        return True
    return parse_status in {"VALID", "FORMAT_REPAIRED", "INVALID_SCHEMA"}


def _is_schema_valid(
    answer_json: dict[str, Any] | None,
    parse_status: str,
    schema_validator: Callable[[dict[str, Any]], Any] | None,
) -> bool:
    if schema_validator is not None:
        if answer_json is None:
            return False
        try:
            result = schema_validator(answer_json)
        except Exception:  # noqa: BLE001 - external validator may raise arbitrary errors
            return False
        return _validation_result_is_ok(result)
    return parse_status in {"VALID", "FORMAT_REPAIRED"}


def _validation_result_is_ok(result: Any) -> bool:
    if result is None:
        return True
    if isinstance(result, bool):
        return result
    if isinstance(result, (list, tuple)):
        return len(result) == 0
    ok = getattr(result, "ok", None)
    if isinstance(ok, bool):
        if ok:
            return True
        errors = getattr(result, "errors", None)
        if isinstance(errors, (list, tuple)):
            return len(errors) == 0
        return False
    errors = getattr(result, "errors", None)
    if isinstance(errors, (list, tuple)):
        return len(errors) == 0
    return False


def _get_answer_text(record: Mapping[str, Any], answer_json: dict[str, Any] | None) -> str:
    text = record.get("answer_text")
    if isinstance(text, str) and (text.strip() or "answer_text" in record):
        # Explicit answer_text field takes precedence (even if empty/whitespace).
        return text
    if isinstance(answer_json, dict):
        for key in ("answer", "text", "output", "final"):
            value = answer_json.get(key)
            if isinstance(value, str):
                # Preserve explicit answer field, even if whitespace-only.
                return value
        # Keep deterministic fallback for structured payloads without text field.
        if answer_json:
            return json.dumps(answer_json, ensure_ascii=False, sort_keys=True)
    if isinstance(text, str):
        return text
    return ""


def _get_citations(record: Mapping[str, Any], answer_json: dict[str, Any] | None) -> list[dict[str, Any]]:
    raw = record.get("citations")
    if isinstance(raw, list):
        return [item for item in raw if isinstance(item, dict)]
    if isinstance(answer_json, dict):
        raw = answer_json.get("citations")
        if isinstance(raw, list):
            return [item for item in raw if isinstance(item, dict)]
    return []


def _citation_has_valid_source(citation: Mapping[str, Any]) -> bool:
    doc_id = citation.get("doc_id")
    if not isinstance(doc_id, str) or not doc_id.strip():
        doc_id = citation.get("document_id")
    # quote/snippet/text may be empty in some pipelines, but source id must exist.
    return isinstance(doc_id, str) and bool(doc_id.strip())

# -----------------------------
# Content helpers (mirror eval_drtulu)
# -----------------------------


def _index_gold(
    gold: Sequence[dict[str, Any]] | Mapping[str, dict[str, Any]] | None,
) -> dict[str, dict[str, Any]]:
    if gold is None:
        return {}
    if isinstance(gold, Mapping):
        out: dict[str, dict[str, Any]] = {}
        for key, value in gold.items():
            if isinstance(value, dict):
                out[str(key)] = value
        return out
    out = {}
    for item in gold:
        if not isinstance(item, dict):
            continue
        item_id = item.get("id")
        if item_id is None:
            continue
        out[str(item_id)] = item
    return out


def _resolve_example(record: Mapping[str, Any], gold_by_id: Mapping[str, dict[str, Any]]) -> dict[str, Any]:
    record_id = record.get("id")
    gold = gold_by_id.get(str(record_id)) if record_id is not None else None
    gold = gold or {}

    expected = _as_dict(record.get("expected")) or _as_dict(gold.get("expected")) or {}
    meta = _as_dict(record.get("meta")) or _as_dict(gold.get("meta")) or {}
    task = _as_text(record.get("task") or gold.get("task"))
    case_id = _as_text(record.get("case_id") or gold.get("case_id"))
    return {
        "id": str(record_id) if record_id is not None else "",
        "case_id": case_id,
        "task": task,
        "expected": expected,
        "meta": meta,
    }


def _get_case_docs(record: Mapping[str, Any], example: Mapping[str, Any]) -> dict[str, str]:
    docs = record.get("case_docs")
    if isinstance(docs, dict):
        return {str(k): _as_text(v) for k, v in docs.items()}
    docs = example.get("case_docs")
    if isinstance(docs, dict):
        return {str(k): _as_text(v) for k, v in docs.items()}
    return {}


def _normalize_text(text: str) -> str:
    lowered = (text or "").lower().replace("ё", "е")
    lowered = re.sub(r"\s+", " ", lowered)
    lowered = re.sub(r"[^0-9a-zа-я ]", " ", lowered, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", lowered).strip()


def _contains_norm(haystack: str, needle: str) -> bool:
    normalized_needle = _normalize_text(needle)
    if not normalized_needle:
        return False
    return normalized_needle in _normalize_text(haystack)


def _extract_numbers(text: str) -> set[str]:
    return {
        re.sub(r"[^\d]", "", match.group(0))
        for match in _NUMBER_RE.finditer(text or "")
        if re.sub(r"[^\d]", "", match.group(0))
    }


def _citation_quote(citation: Mapping[str, Any] | None) -> str:
    if not isinstance(citation, Mapping):
        return ""
    for key in ("quote", "snippet", "text"):
        value = citation.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return ""


def _citation_quote_present(citation: Mapping[str, Any], doc_text: str) -> bool:
    quote = _citation_quote(citation)
    if not quote.strip():
        return False
    if quote in doc_text:
        return True
    return _normalize_text(quote) in _normalize_text(doc_text)


def _score_fact_recall(
    example: Mapping[str, Any],
    answer_text: str,
    answer_json: dict[str, Any] | None,
) -> float | None:
    expected = _as_dict(example.get("expected")) or {}
    meta = _as_dict(example.get("meta")) or {}
    task = _as_text(example.get("task"))

    if expected.get("should_abstain") or meta.get("negative"):
        return None
    # Draft оценивается отдельно (draft_coverage), не как fact_recall.
    if task == "draft":
        return None
    if expected.get("ambiguous"):
        return None

    key_facts = expected.get("key_facts") or expected.get("answer_contains") or []
    if isinstance(key_facts, str):
        key_facts = [key_facts]
    facts = [str(item) for item in key_facts if str(item).strip()]
    if facts:
        hits = 0
        citations = _get_citations({}, answer_json)
        for fact in facts:
            if _contains_norm(answer_text, fact):
                hits += 1
                continue
            if any(_contains_norm(_citation_quote(citation), fact) for citation in citations):
                hits += 1
        return hits / len(facts)

    gold_quote = str(expected.get("gold_quote") or "").strip()
    if gold_quote:
        citations = _get_citations({}, answer_json)
        in_answer = _contains_norm(answer_text, gold_quote)
        in_cite = any(_contains_norm(_citation_quote(citation), gold_quote) for citation in citations)
        return 1.0 if (in_answer or in_cite) else 0.0
    return None


def _score_citation_precision(
    answer_json: dict[str, Any] | None,
    case_docs: Mapping[str, str],
) -> tuple[int, int]:
    citations = _get_citations({}, answer_json)
    total = 0
    ok = 0
    for citation in citations:
        quote = _citation_quote(citation).strip()
        doc_id = str(citation.get("doc_id") or citation.get("document_id") or "").strip()
        if not quote:
            continue
        total += 1
        doc_text = case_docs.get(doc_id)
        if doc_text is None:
            for key, value in case_docs.items():
                if key == doc_id or key.endswith(doc_id) or doc_id.endswith(key):
                    doc_text = value
                    break
        if doc_text is not None and _citation_quote_present(citation, doc_text):
            ok += 1
    return ok, total


def _score_hallucination_count(
    answer_json: dict[str, Any] | None,
    case_docs: Mapping[str, str],
    answer_text: str,
) -> int:
    citations = _get_citations({}, answer_json)
    missing_citations = 0
    cited_text_parts: list[str] = []
    for citation in citations:
        quote = _citation_quote(citation).strip()
        doc_id = str(citation.get("doc_id") or citation.get("document_id") or "").strip()
        if not quote:
            continue
        doc_text = case_docs.get(doc_id)
        if doc_text is None:
            for key, value in case_docs.items():
                if key == doc_id or key.endswith(doc_id) or doc_id.endswith(key):
                    doc_text = value
                    break
        if doc_text is None or not _citation_quote_present(citation, doc_text):
            missing_citations += 1
        else:
            cited_text_parts.append(quote)
            cited_text_parts.append(doc_text)

    supported_numbers: set[str] = set()
    for text in cited_text_parts:
        supported_numbers |= _extract_numbers(text)
    answer_numbers = _extract_numbers(answer_text)
    if citations:
        unsupported_numbers = len([n for n in answer_numbers if n not in supported_numbers and len(n) >= 2])
    else:
        if isinstance(answer_json, dict) and not answer_json.get("needs_review"):
            unsupported_numbers = len([n for n in answer_numbers if len(n) >= 2])
        else:
            unsupported_numbers = 0
    return missing_citations + unsupported_numbers


def _score_draft_atomic(
    example: Mapping[str, Any],
    answer_text: str,
    answer_json: dict[str, Any] | None,
) -> float | None:
    """Coverage for draft: key_facts in answer, citations.quote, or facts/items.

    Mirrors the active (last) definition in eval_drtulu.py.
    """
    if _as_text(example.get("task")) != "draft":
        return None
    expected = _as_dict(example.get("expected")) or {}
    key_facts = expected.get("key_facts") or []
    if isinstance(key_facts, str):
        key_facts = [key_facts]
    facts = [str(item) for item in key_facts if str(item).strip()]
    if not facts:
        return None

    candidates: list[str] = [answer_text]
    if isinstance(answer_json, dict):
        for key in ("facts", "items", "draft_facts"):
            raw_items = answer_json.get(key)
            if not isinstance(raw_items, list):
                continue
            for item in raw_items:
                if not isinstance(item, dict):
                    continue
                for field_name in ("quote", "fact", "text"):
                    value = item.get(field_name)
                    if isinstance(value, str) and value.strip():
                        candidates.append(value)
    candidates.extend(_citation_quote(citation) for citation in _get_citations({}, answer_json))

    hits = 0
    for fact in facts:
        if any(_contains_norm(candidate, fact) for candidate in candidates):
            hits += 1
    return hits / len(facts)


def _score_link_accuracy(
    example: Mapping[str, Any],
    answer_text: str,
    answer_json: dict[str, Any] | None,
) -> bool | None:
    if _as_text(example.get("task")) != "link":
        return None
    expected = _as_dict(example.get("expected")) or {}
    expected_status = str(expected.get("link_status") or "")
    if not expected_status:
        return None
    text = (answer_text or "").lower()
    predicted: bool | None = None
    if isinstance(answer_json, dict) and isinstance(answer_json.get("same_event"), bool):
        predicted = bool(answer_json["same_event"])
    elif any(marker in text for marker in ("разные событ", "не одно", "различн")):
        predicted = False
    elif any(marker in text for marker in ("одно и то же", "одно событие", "подтвержда")):
        predicted = True
    if predicted is None:
        return False
    want_same = expected_status == "LINK_CONFIRMED"
    return predicted is want_same


def _score_refusal_on_negative(
    example: Mapping[str, Any],
    answer_json: dict[str, Any] | None,
    answer_text: str,
) -> bool | None:
    expected = _as_dict(example.get("expected")) or {}
    meta = _as_dict(example.get("meta")) or {}
    is_negative = bool(meta.get("negative") or expected.get("should_abstain"))
    if not is_negative:
        return None
    citations = _get_citations({}, answer_json)
    needs_review = bool(isinstance(answer_json, dict) and answer_json.get("needs_review"))
    refusal_markers = ["недостаточно", "не найден", "нет данных", "нельзя подтверд", "отсутств", "не представл"]
    text_refusal = any(marker in _normalize_text(answer_text) for marker in refusal_markers)
    absent_concept = str(expected.get("absent_concept") or "").strip()
    concept_present = bool(absent_concept and _contains_norm(answer_text, absent_concept))
    concept_asserted = concept_present and not text_refusal
    return (needs_review or text_refusal) and len(citations) == 0 and not concept_asserted


def _safe_rate(numerator: int, denominator: int) -> float:
    if denominator <= 0:
        return 0.0
    return numerator / denominator


def _safe_mean(values: Sequence[float]) -> float:
    if not values:
        return 0.0
    return float(sum(values) / len(values))
