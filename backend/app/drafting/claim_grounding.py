"""Grounding-проверка claims из draft-ответа.

Модуль детерминированный: без БД, LLM и сетевых вызовов. Он связывает
извлечённые claims с evidence/fact/document и помечает непроверяемые
или выдуманные ссылки как needs_review, а не как подтверждённые факты.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from app.drafting.citation_contract import (
    CitationStatus,
    CitationValidation,
    ClaimCitation,
    validate_claim_citations,
)

# evidence_context появляется параллельно в другой задаче Phase 4.
# Импортируем осторожно: отсутствие модуля не должно ломать grounding.
_context_allows_citation: Any = None
try:
    from app.drafting.evidence_context import context_allows_citation as _context_allows_citation
except Exception:  # pragma: no cover - модуль может ещё не существовать
    _context_allows_citation = None

__all__ = [
    "ClaimGroundingResult",
    "GroundingResult",
    "extract_claims",
    "ground_claims",
    "normalize_quote",
    "quote_matches_source",
]


_QUOTE_CHARS = str.maketrans(
    {
        "\u00ab": '"',
        "\u00bb": '"',
        "\u201e": '"',
        "\u201c": '"',
        "\u201d": '"',
        "\u201f": '"',
        "\u2039": '"',
        "\u203a": '"',
        "'": '"',
        "\u2019": '"',
        "\u201a": '"',
        "\u2018": '"',
        "\u201b": '"',
        "\u02bc": '"',
        "`": '"',
        "\u00b4": '"',
    }
)
_WS_RE = re.compile(r"\s+")
_ELLIPSIS_RE = re.compile(r"(?:\.{2,}|…)")
_ALLOWED_STATUSES = frozenset(status.value for status in CitationStatus)
_NEEDS_REVIEW_STATUSES = frozenset(
    {
        CitationStatus.UNSUPPORTED.value,
        CitationStatus.UNVERIFIABLE.value,
        CitationStatus.CONTRADICTED.value,
    }
)


def _as_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _as_str_list(value: Any) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return []
    out: list[str] = []
    for item in value:
        text = _as_str(item)
        if text is not None:
            out.append(text)
    return out


def _as_claim_dict(value: Any) -> dict[str, Any] | None:
    if isinstance(value, dict):
        return value
    # Поддержка dataclass/объектов с нужными атрибутами.
    if hasattr(value, "__dict__"):
        result: dict[str, Any] = {}
        for name in (
            "claim_id",
            "text",
            "fact_ids",
            "evidence_ids",
            "citation_status",
            "needs_review",
            "refs",
            "citations",
        ):
            if hasattr(value, name):
                result[name] = getattr(value, name)
        return result or None
    return None


def _normalize_status(value: Any) -> str:
    status = _as_str(value)
    if status is None:
        return CitationStatus.UNSUPPORTED.value
    status = status.upper()
    if status in _ALLOWED_STATUSES:
        return status
    return CitationStatus.UNSUPPORTED.value


def normalize_quote(text: str | None) -> str:
    """Нормализует цитату/текст для детерминированного сравнения."""
    if text is None:
        return ""
    normalized = str(text).translate(_QUOTE_CHARS).casefold().replace("ё", "е")
    normalized = normalized.replace('"', " ")
    normalized = _ELLIPSIS_RE.sub(" ... ", normalized)
    normalized = _WS_RE.sub(" ", normalized).strip()
    # Нормализуем пробелы вокруг многоточия-маркера.
    normalized = re.sub(r"\s*\.\.\.\s*", " ... ", normalized).strip()
    return normalized


def _quote_parts(normalized_quote: str) -> list[str]:
    parts = [part.strip() for part in normalized_quote.split("...")]
    return [part for part in parts if part]


def quote_matches_source(
    quote: str | None,
    source_text: str | None,
    *,
    min_ratio: float = 0.9,
) -> bool:
    """Проверяет, что цитата встречается в источнике после нормализации.

    Разрыв в виде многоточия допускается: все непустые части цитаты должны
    встречаться в источнике в том же порядке. Fuzzy-matching не используется.
    """
    if quote is None or source_text is None:
        return False
    norm_quote = normalize_quote(quote)
    norm_source = normalize_quote(source_text)
    if not norm_quote or not norm_source:
        return False

    # Быстрый путь: полное вхождение.
    if norm_quote in norm_source:
        return True

    parts = _quote_parts(norm_quote)
    if not parts:
        return False

    # Если многоточия не было, это не совпадение (полное вхождение уже проверили).
    if len(parts) == 1:
        return False

    cursor = 0
    matched_len = 0
    for part in parts:
        idx = norm_source.find(part, cursor)
        if idx < 0:
            return False
        matched_len += len(part)
        cursor = idx + len(part)

    quote_content_len = sum(len(part) for part in parts)
    if quote_content_len <= 0:
        return False
    coverage = matched_len / quote_content_len
    # coverage по непустым частям при последовательном совпадении всегда 1.0,
    # но порог оставлен как явный контракт и защита от будущих изменений.
    return coverage >= min_ratio


def _extract_claims_from_container(
    container: Any,
    *,
    seen: set[str],
    order: list[dict[str, Any]],
) -> None:
    if not isinstance(container, dict):
        return
    raw_claims = container.get("claims")
    if isinstance(raw_claims, list):
        for item in raw_claims:
            normalized = _normalize_claim(item, seen=seen)
            if normalized is not None:
                order.append(normalized)

    raw_sections = container.get("sections")
    if isinstance(raw_sections, list):
        for section in raw_sections:
            if not isinstance(section, dict):
                continue
            section_claims = section.get("claims")
            if not isinstance(section_claims, list):
                continue
            for item in section_claims:
                normalized = _normalize_claim(item, seen=seen)
                if normalized is not None:
                    order.append(normalized)


def _normalize_claim(value: Any, *, seen: set[str]) -> dict[str, Any] | None:
    data = _as_claim_dict(value)
    if data is None:
        return None

    claim_id = _as_str(data.get("claim_id")) or ""
    text = _as_str(data.get("text")) or ""
    fact_ids = _as_str_list(data.get("fact_ids"))
    evidence_ids = _as_str_list(data.get("evidence_ids"))
    citation_status = _normalize_status(data.get("citation_status"))

    raw_needs_review = data.get("needs_review", False)
    needs_review = bool(raw_needs_review)

    errors: list[str] = []
    if not claim_id:
        errors.append("missing_claim_id")
    if not text:
        errors.append("missing_text")
    if data.get("claim_id") is None:
        errors.append("missing_claim_id_field")
    if data.get("text") is None:
        errors.append("missing_text_field")
    if data.get("citation_status") is None:
        errors.append("missing_citation_status")
    if data.get("fact_ids") is None:
        errors.append("missing_fact_ids")
    if data.get("evidence_ids") is None:
        errors.append("missing_evidence_ids")

    duplicate_claim_id = False
    if claim_id:
        if claim_id in seen:
            duplicate_claim_id = True
            errors.append("duplicate_claim_id")
        else:
            seen.add(claim_id)

    # Нормализованное представление не придумывает ID/цитаты.
    normalized: dict[str, Any] = {
        "claim_id": claim_id,
        "text": text,
        "fact_ids": fact_ids,
        "evidence_ids": evidence_ids,
        "citation_status": citation_status,
        "needs_review": needs_review,
        "refs": data.get("refs") if isinstance(data.get("refs"), list) else (
            data.get("citations") if isinstance(data.get("citations"), list) else []
        ),
    }
    if duplicate_claim_id:
        normalized["duplicate_claim_id"] = True
    if errors:
        normalized["extraction_errors"] = errors
    return normalized


def extract_claims(answer: dict[str, Any] | Mapping[str, Any]) -> list[dict[str, Any]]:
    """Извлекает claims из top-level и из sections[].claims.

    Возвращает нормализованные dict-ы. Значения не выдумываются; отсутствующие
    поля помечаются extraction_errors. Дубликаты claim_id помечаются.
    """
    if not isinstance(answer, Mapping):
        return []

    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    _extract_claims_from_container(answer, seen=seen, order=result)
    return result


def _norm_id_map(mapping: Mapping[Any, Any] | None) -> dict[str, Any]:
    if not mapping:
        return {}
    out: dict[str, Any] = {}
    for key, value in mapping.items():
        key_text = _as_str(key)
        if key_text is None:
            continue
        out[key_text] = value
    return out


def _get_source_text(source: Any) -> str | None:
    if source is None:
        return None
    if isinstance(source, str):
        text = source.strip()
        return text or None
    if isinstance(source, Mapping):
        for key in ("text", "quote_text", "content", "source_text", "excerpt"):
            value = source.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        return None
    for attr in ("text", "quote_text", "content", "source_text", "excerpt"):
        value = getattr(source, attr, None)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _check_context_allows_claim(evidence_context: Any, claim: ClaimCitation) -> list[str]:
    """Проверяет claim через evidence_context.context_allows_citation, если доступно.

    Возвращает список ошибок. Пустой список = проверка недоступна или пройдена.
    """
    if _context_allows_citation is None or evidence_context is None:
        return []
    try:
        result = _context_allows_citation(evidence_context, claim)
    except Exception as exc:  # noqa: BLE001 - внешний контракт не должен ронять grounding
        return [f"context_allows_citation_error:{exc}"]

    # Ожидаемый контракт: (ok: bool, errors: list[str])
    if isinstance(result, tuple) and len(result) == 2:
        ok, errs = result
        if ok is True:
            return []
        if isinstance(errs, list):
            return [str(err) for err in errs if str(err)]
        if errs:
            return [str(errs)]
        return ["context_denied"]

    # Неожиданный формат: считаем недоказуемым, но не молчим.
    return ["context_allows_citation_invalid_result"]


def _claim_has_source_ids(claim: ClaimCitation) -> bool:
    return bool(claim.fact_ids) and bool(claim.evidence_ids)


def _status_counts(results: Sequence[ClaimGroundingResult]) -> dict[str, int]:
    counts = {
        CitationStatus.SUPPORTED.value: 0,
        CitationStatus.UNSUPPORTED.value: 0,
        CitationStatus.CONTRADICTED.value: 0,
        CitationStatus.UNVERIFIABLE.value: 0,
    }
    for item in results:
        counts[item.status] = counts.get(item.status, 0) + 1
    return counts


@dataclass(slots=True)
class ClaimGroundingResult:
    """Результат grounding-проверки одного claim."""

    claim_id: str
    status: str
    needs_review: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    checked_evidence_ids: list[str] = field(default_factory=list)
    downgraded_from: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "claim_id": self.claim_id,
            "status": self.status,
            "needs_review": self.needs_review,
            "errors": list(self.errors),
            "warnings": list(self.warnings),
            "checked_evidence_ids": list(self.checked_evidence_ids),
            "downgraded_from": self.downgraded_from,
        }


@dataclass(slots=True)
class GroundingResult:
    """Агрегированный результат grounding-проверки claims."""

    ok: bool
    needs_review: bool
    claims: list[ClaimGroundingResult] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)
    citation_validation: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "needs_review": self.needs_review,
            "claims": [claim.to_dict() for claim in self.claims],
            "errors": list(self.errors),
            "warnings": list(self.warnings),
            "counts": dict(self.counts),
            "citation_validation": self.citation_validation,
        }
def _append_unique(target: list[str], message: str) -> None:
    if message and message not in target:
        target.append(message)


def _collect_ref_quotes(claim: ClaimCitation) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for ref in claim.refs:
        if not ref.evidence_id or not ref.quote:
            continue
        out.setdefault(ref.evidence_id, [])
        if ref.quote not in out[ref.evidence_id]:
            out[ref.evidence_id].append(ref.quote)
    return out


def _source_for_evidence(
    evidence_id: str,
    *,
    sources_by_evidence_id: Mapping[str, Any],
    evidence_by_id: Mapping[str, Any],
) -> str | None:
    source = sources_by_evidence_id.get(evidence_id)
    source_text = _get_source_text(source)
    if source_text:
        return source_text
    # Fallback: текст evidence span, если отдельный source не передан.
    evidence = evidence_by_id.get(evidence_id)
    return _get_source_text(evidence)


def _ground_one_claim(
    claim: ClaimCitation,
    *,
    base_result: Any,
    evidence_context: Any,
    sources_by_evidence_id: Mapping[str, Any],
    facts_by_id: Mapping[str, Any],
    evidence_by_id: Mapping[str, Any],
) -> ClaimGroundingResult:
    cid = claim.claim_id or "<unknown-claim>"
    errors: list[str] = []
    warnings: list[str] = []
    checked_ids: list[str] = []

    # Стартуем с результата контрактной проверки.
    if base_result is not None:
        errors.extend(list(base_result.errors))
        warnings.extend(list(base_result.warnings))

    # Ошибки извлечения (помеченные extract_claims) тоже учитываем.
    # Они передаются через атрибут/словарь на уровне вызывающего кода.

    status = (
        claim.citation_status
        if claim.citation_status in _ALLOWED_STATUSES
        else CitationStatus.UNSUPPORTED.value
    )
    downgraded_from: str | None = None
    needs_review = bool(claim.needs_review)

    ref_quotes = _collect_ref_quotes(claim)
    evidence_ids = list(claim.evidence_ids)
    # Проверяем также evidence_id из refs, чтобы не пропустить скрытые ссылки.
    for ref in claim.refs:
        if ref.evidence_id and ref.evidence_id not in evidence_ids:
            evidence_ids.append(ref.evidence_id)

    # Контекстная проверка (если модуль доступен).
    context_errors = _check_context_allows_claim(evidence_context, claim)
    for err in context_errors:
        _append_unique(errors, f"{cid}: {err}")

    for evidence_id in evidence_ids:
        checked_ids.append(evidence_id)

        # Проверка quote-vs-source.
        source_text = _source_for_evidence(
            evidence_id,
            sources_by_evidence_id=sources_by_evidence_id,
            evidence_by_id=evidence_by_id,
        )
        quotes = ref_quotes.get(evidence_id, [])
        if quotes:
            if source_text is None:
                _append_unique(errors, f"{cid}: source text не найден для evidence {evidence_id}")
            else:
                for quote in quotes:
                    if not quote_matches_source(quote, source_text):
                        _append_unique(
                            errors,
                            f"{cid}: quote не найден в source для evidence {evidence_id}",
                        )
        else:
            # Если claim ссылается на evidence, но quote не дан, сверяем через evidence.quote_text
            # только при наличии source/evidence quote; отсутствие quote в ref не ошибка.
            # Ничего не придумываем.
            if source_text is None and evidence_id in sources_by_evidence_id:
                _append_unique(errors, f"{cid}: пустой source для evidence {evidence_id}")
    # Дополнительная проверка: refs без evidence_id не дают grounding.
    for ref in claim.refs:
        if ref.quote and not ref.evidence_id:
            _append_unique(errors, f"{cid}: quote без evidence_id не может быть подтверждён")

    # Решение по статусу.
    has_contract_errors = bool(base_result.errors) if base_result is not None else False
    has_any_errors = bool(errors)

    if status == CitationStatus.SUPPORTED.value:
        if has_any_errors or not _claim_has_source_ids(claim):
            downgraded_from = status
            # Явно невалидная/выдуманная ссылка или отсутствие источников -> UNSUPPORTED,
            # недоказуемая проверка источника/контекста -> UNVERIFIABLE.
            unverifiable_markers = (
                "source text не найден",
                "не разрешён контекстом",
                "quote не найден в source",
                "пустой source",
                "не может быть подтверждён",
            )
            invalid_markers = (
                "не найден",
                "не совпадает",
                "вне диапазона",
                "принадлежит другому case",
                "дублирующийся claim_id",
            )
            is_unverifiable = any(
                marker in msg for msg in errors for marker in unverifiable_markers
            )
            is_invalid = has_contract_errors or any(
                marker in msg
                for msg in errors
                for marker in invalid_markers
                if "source text не найден" not in msg
            )
            if is_invalid and not is_unverifiable:
                status = CitationStatus.UNSUPPORTED.value
            elif is_unverifiable:
                status = CitationStatus.UNVERIFIABLE.value
            else:
                status = CitationStatus.UNVERIFIABLE.value
            needs_review = True
            _append_unique(
                warnings,
                f"{cid}: SUPPORTED понижен до {status} из-за непройденной проверки",
            )
    else:
        # Для не-SUPPORTED сохраняем безопасный статус, но enforce needs_review.
        if status in _NEEDS_REVIEW_STATUSES:
            needs_review = True
        if has_any_errors:
            needs_review = True

    # Если есть дублирующийся claim_id, это всегда needs_review.
    if any("дублирующийся claim_id" in msg for msg in errors):
        needs_review = True
        if status == CitationStatus.SUPPORTED.value:
            downgraded_from = CitationStatus.SUPPORTED.value
            status = CitationStatus.UNVERIFIABLE.value

    # Нельзя оставлять SUPPORTED без источников.
    if status == CitationStatus.SUPPORTED.value and not _claim_has_source_ids(claim):
        downgraded_from = CitationStatus.SUPPORTED.value
        status = CitationStatus.UNSUPPORTED.value
        needs_review = True
        _append_unique(errors, f"{cid}: SUPPORTED без fact_ids/evidence_ids")

    # Финальная страховка: статусы, требующие review, не должны проходить без флага.
    if status in _NEEDS_REVIEW_STATUSES and not needs_review:
        needs_review = True

    return ClaimGroundingResult(
        claim_id=cid,
        status=status,
        needs_review=needs_review,
        errors=errors,
        warnings=warnings,
        checked_evidence_ids=checked_ids,
        downgraded_from=downgraded_from,
    )
def _coerce_claims(claims: Sequence[ClaimCitation | Mapping[str, Any]]) -> list[ClaimCitation]:
    out: list[ClaimCitation] = []
    for item in claims:
        if isinstance(item, ClaimCitation):
            out.append(item)
        elif isinstance(item, Mapping):
            out.append(ClaimCitation.from_dict(item))
    return out


def _extraction_errors_by_id(
    raw_claims: Sequence[Mapping[str, Any] | ClaimCitation],
) -> dict[int, list[str]]:
    """Ошибки извлечения по позиции (не по claim_id, т.к. id может дублироваться)."""
    out: dict[int, list[str]] = {}
    for idx, item in enumerate(raw_claims):
        if isinstance(item, Mapping):
            raw_errors = item.get("extraction_errors")
            if isinstance(raw_errors, list):
                out[idx] = [str(err) for err in raw_errors if str(err)]
            # duplicate_claim_id marker
            if item.get("duplicate_claim_id") is True:
                out.setdefault(idx, [])
                msg = "duplicate_claim_id"
                if msg not in out[idx]:
                    out[idx].append(msg)
    return out


def ground_claims(
    claims: Sequence[ClaimCitation | Mapping[str, Any]],
    *,
    evidence_context: Any = None,
    sources_by_evidence_id: Mapping[Any, Any] | None = None,
    facts_by_id: Mapping[Any, Any] | None = None,
    evidence_by_id: Mapping[Any, Any] | None = None,
    documents_by_id: Mapping[Any, Any] | None = None,
) -> GroundingResult:
    """Проверяет claims по контракту цитирования, контексту evidence и source text.

    Возвращает per-claim статусы и агрегированные counts. SUPPORTED claim не
    может остаться SUPPORTED, если ссылка/контекст/quote не прошли проверку.
    """
    raw_claims = list(claims)
    normalized_claims = _coerce_claims(raw_claims)
    facts_map = _norm_id_map(facts_by_id)
    evidence_map = _norm_id_map(evidence_by_id)
    documents_map = _norm_id_map(documents_by_id)
    sources_map = _norm_id_map(sources_by_evidence_id)

    citation_validation: CitationValidation = validate_claim_citations(
        normalized_claims,
        facts_map,
        evidence_map,
        documents_map,
    )
    validation_by_index = list(citation_validation.claims)
    extraction_errors = _extraction_errors_by_id(raw_claims)

    results: list[ClaimGroundingResult] = []
    all_errors: list[str] = []
    all_warnings: list[str] = []

    for idx, claim in enumerate(normalized_claims):
        base = validation_by_index[idx] if idx < len(validation_by_index) else None
        grounded = _ground_one_claim(
            claim,
            base_result=base,
            evidence_context=evidence_context,
            sources_by_evidence_id=sources_map,
            facts_by_id=facts_map,
            evidence_by_id=evidence_map,
        )

        # Добавляем extraction errors (например duplicate_claim_id/missing fields).
        extra = extraction_errors.get(idx, [])
        for err in extra:
            cid = grounded.claim_id or "<unknown-claim>"
            if err == "duplicate_claim_id":
                _append_unique(grounded.errors, f"{cid}: дублирующийся claim_id")
                grounded.needs_review = True
                if grounded.status == CitationStatus.SUPPORTED.value:
                    grounded.downgraded_from = grounded.status
                    grounded.status = CitationStatus.UNVERIFIABLE.value
            elif err.startswith("missing_"):
                _append_unique(grounded.warnings, f"{cid}: отсутствует поле при извлечении ({err})")
                # Отсутствие обязательных полей не должно делать фиктивный SUPPORTED.
                if grounded.status == CitationStatus.SUPPORTED.value and err in {
                    "missing_claim_id",
                    "missing_claim_id_field",
                    "missing_text",
                    "missing_text_field",
                    "missing_fact_ids",
                    "missing_evidence_ids",
                }:
                    grounded.downgraded_from = grounded.status
                    grounded.status = CitationStatus.UNVERIFIABLE.value
                    grounded.needs_review = True

        if grounded.status in _NEEDS_REVIEW_STATUSES and not grounded.needs_review:
            grounded.needs_review = True

        results.append(grounded)
        all_errors.extend(grounded.errors)
        all_warnings.extend(grounded.warnings)

    # Детерминированная дедупликация сообщений.
    def _uniq(items: list[str]) -> list[str]:
        seen: set[str] = set()
        out: list[str] = []
        for item in items:
            if item in seen:
                continue
            seen.add(item)
            out.append(item)
        return out

    errors = _uniq(all_errors)
    warnings = _uniq(all_warnings)
    counts = _status_counts(results)
    needs_review = any(item.needs_review for item in results) or any(
        item.status in _NEEDS_REVIEW_STATUSES for item in results
    )
    ok = (
        len(errors) == 0
        and not needs_review
        and all(item.status == CitationStatus.SUPPORTED.value for item in results)
    )

    # Пустой список claims - не ошибка, но и не "подтверждённая поддержка".
    if not results:
        ok = True
        needs_review = False

    return GroundingResult(
        ok=ok,
        needs_review=needs_review,
        claims=results,
        errors=errors,
        warnings=warnings,
        counts=counts,
        citation_validation=citation_validation.to_dict(),
    )
