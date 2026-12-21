"""Контракт цитирования для draft claims.

Проверяет, что claim ссылается только на существующие факты/доказательства
текущего дела, а поля цитаты/страницы/offsets согласованы с evidence span.
Модуль не генерирует данные и не "чинит" ссылки: он только сообщает ошибки.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

__all__ = [
    "CitationRef",
    "CitationStatus",
    "CitationValidation",
    "ClaimCitation",
    "ClaimCitationResult",
    "enrich_section_citations_from_claims",
    "validate_claim_citations",
]


class CitationStatus(StrEnum):
    """Статус поддержки claim источниками."""

    SUPPORTED = "SUPPORTED"
    UNSUPPORTED = "UNSUPPORTED"
    UNVERIFIABLE = "UNVERIFIABLE"
    CONTRADICTED = "CONTRADICTED"


_ALLOWED_STATUSES = frozenset(status.value for status in CitationStatus)
# Статусы, которые допустимы только когда человек должен проверить результат.
_NEEDS_REVIEW_ONLY = frozenset(
    {CitationStatus.UNSUPPORTED.value, CitationStatus.UNVERIFIABLE.value}
)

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


def _normalize_text(value: str) -> str:
    normalized = value.translate(_QUOTE_CHARS).casefold().replace("ё", "е")
    return _WS_RE.sub(" ", normalized).strip()


def _as_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _as_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip():
        try:
            return int(value.strip())
        except ValueError:
            return None
    return None


def _owner_case_id(obj: Any) -> str | None:
    return _as_str(getattr(obj, "case_id", None))


def _field(obj: Any, name: str) -> Any:
    return getattr(obj, name, None)


@dataclass(frozen=True, slots=True)
class CitationRef:
    """Детальная ссылка claim на факт/доказательство."""

    fact_id: str | None = None
    evidence_id: str | None = None
    document_id: str | None = None
    quote: str | None = None
    page_start: int | None = None
    page_end: int | None = None
    char_start: int | None = None
    char_end: int | None = None

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> CitationRef:
        return cls(
            fact_id=_as_str(data.get("fact_id")),
            evidence_id=_as_str(data.get("evidence_id")),
            document_id=_as_str(data.get("document_id")),
            quote=_as_str(data.get("quote") or data.get("source_quote")),
            page_start=_as_int(data.get("page_start") or data.get("page")),
            page_end=_as_int(data.get("page_end")),
            char_start=_as_int(data.get("char_start")),
            char_end=_as_int(data.get("char_end")),
        )


@dataclass(frozen=True, slots=True)
class ClaimCitation:
    """Claim с привязками к фактам/доказательствам."""

    claim_id: str
    text: str
    fact_ids: tuple[str, ...] = ()
    evidence_ids: tuple[str, ...] = ()
    citation_status: str = CitationStatus.UNSUPPORTED.value
    needs_review: bool = False
    refs: tuple[CitationRef, ...] = ()

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ClaimCitation:
        raw_refs = data.get("refs") or data.get("citations") or ()
        refs: list[CitationRef] = []
        if isinstance(raw_refs, (list, tuple)):
            for item in raw_refs:
                if isinstance(item, CitationRef):
                    refs.append(item)
                elif isinstance(item, Mapping):
                    refs.append(CitationRef.from_dict(item))

        fact_ids_raw = data.get("fact_ids") or ()
        evidence_ids_raw = data.get("evidence_ids") or ()
        fact_ids = (
            tuple(str(x).strip() for x in fact_ids_raw if str(x).strip())
            if isinstance(fact_ids_raw, (list, tuple))
            else ()
        )
        evidence_ids = (
            tuple(str(x).strip() for x in evidence_ids_raw if str(x).strip())
            if isinstance(evidence_ids_raw, (list, tuple))
            else ()
        )
        return cls(
            claim_id=str(data.get("claim_id") or "").strip(),
            text=str(data.get("text") or "").strip(),
            fact_ids=fact_ids,
            evidence_ids=evidence_ids,
            citation_status=str(data.get("citation_status") or CitationStatus.UNSUPPORTED.value)
            .strip()
            .upper(),
            needs_review=bool(data.get("needs_review", False)),
            refs=tuple(refs),
        )


@dataclass(frozen=True, slots=True)
class ClaimCitationResult:
    """Результат проверки одного claim."""

    claim_id: str
    ok: bool
    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "claim_id": self.claim_id,
            "ok": self.ok,
            "errors": list(self.errors),
            "warnings": list(self.warnings),
        }


@dataclass(frozen=True, slots=True)
class CitationValidation:
    """Агрегированный результат проверки citations."""

    ok: bool
    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    claims: tuple[ClaimCitationResult, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "errors": list(self.errors),
            "warnings": list(self.warnings),
            "claims": [claim.to_dict() for claim in self.claims],
        }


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


def _append(target: list[str], message: str) -> None:
    if message not in target:
        target.append(message)


def _expected_case_id(documents_by_id: Mapping[str, Any]) -> str | None:
    case_ids = {_owner_case_id(doc) for doc in documents_by_id.values()}
    case_ids.discard(None)
    if len(case_ids) == 1:
        return next(iter(case_ids))
    return None


def _validate_ref(
    claim: ClaimCitation,
    ref: CitationRef,
    *,
    facts_by_id: Mapping[str, Any],
    evidence_by_id: Mapping[str, Any],
    documents_by_id: Mapping[str, Any],
    expected_case_id: str | None,
    errors: list[str],
    warnings: list[str],
) -> None:
    cid = claim.claim_id or "<unknown-claim>"
    fact = facts_by_id.get(ref.fact_id) if ref.fact_id else None
    evidence = evidence_by_id.get(ref.evidence_id) if ref.evidence_id else None

    if ref.fact_id and fact is None:
        _append(errors, f"{cid}: fact_id не найден: {ref.fact_id}")
    if ref.evidence_id and evidence is None:
        _append(errors, f"{cid}: evidence_id не найден: {ref.evidence_id}")

    fact_case = _owner_case_id(fact) if fact is not None else None
    evidence_case = _owner_case_id(evidence) if evidence is not None else None

    if evidence is not None:
        doc_id = _as_str(_field(evidence, "document_id"))
        ref_doc_id = ref.document_id
        if ref_doc_id and doc_id and ref_doc_id != doc_id:
            _append(
                errors,
                f"{cid}: document_id в ref не совпадает с evidence {ref.evidence_id}: "
                f"{ref_doc_id} != {doc_id}",
            )
        if doc_id is None:
            _append(errors, f"{cid}: evidence без document_id: {ref.evidence_id}")
        elif doc_id not in documents_by_id:
            _append(
                errors,
                f"{cid}: evidence ссылается на document вне case/documents_by_id: {doc_id}",
            )
        else:
            doc = documents_by_id[doc_id]
            doc_case = _owner_case_id(doc)
            if evidence_case and doc_case and evidence_case != doc_case:
                _append(
                    errors,
                    f"{cid}: evidence/document принадлежат разным case: "
                    f"{ref.evidence_id} -> {doc_id}",
                )
            if expected_case_id and evidence_case and evidence_case != expected_case_id:
                _append(
                    errors,
                    f"{cid}: evidence принадлежит другому case: "
                    f"{ref.evidence_id} ({evidence_case})",
                )

        if fact is not None and fact_case and evidence_case and fact_case != evidence_case:
            _append(
                errors,
                f"{cid}: fact/evidence принадлежат разным case: {ref.fact_id} / {ref.evidence_id}",
            )

        # quote consistency
        if ref.quote:
            evidence_quote = _as_str(_field(evidence, "quote_text"))
            if not evidence_quote:
                _append(errors, f"{cid}: evidence без quote_text: {ref.evidence_id}")
            else:
                norm_ref = _normalize_text(ref.quote)
                norm_evidence = _normalize_text(evidence_quote)
                if norm_ref not in norm_evidence and norm_evidence not in norm_ref:
                    _append(
                        errors,
                        f"{cid}: quote не согласована с evidence {ref.evidence_id}",
                    )

        # page consistency
        ev_page_start = _as_int(_field(evidence, "page_start"))
        ev_page_end = _as_int(_field(evidence, "page_end"))
        if ref.page_start is not None:
            if ev_page_start is None:
                _append(errors, f"{cid}: у evidence нет page_start для проверки: {ref.evidence_id}")
            elif ev_page_start != ref.page_start:
                _append(
                    errors,
                    f"{cid}: page_start не совпадает с evidence {ref.evidence_id}: "
                    f"{ref.page_start} != {ev_page_start}",
                )
        if ref.page_end is not None:
            if ev_page_end is None:
                _append(errors, f"{cid}: у evidence нет page_end для проверки: {ref.evidence_id}")
            elif ev_page_end != ref.page_end:
                _append(
                    errors,
                    f"{cid}: page_end не совпадает с evidence {ref.evidence_id}: "
                    f"{ref.page_end} != {ev_page_end}",
                )
        if (
            ref.page_start is not None
            and ev_page_start is not None
            and ev_page_end is not None
            and not (ev_page_start <= ref.page_start <= ev_page_end)
        ):
            _append(
                errors,
                f"{cid}: page_start вне диапазона evidence {ref.evidence_id}",
            )

        # offsets consistency
        ev_char_start = _as_int(_field(evidence, "char_start"))
        ev_char_end = _as_int(_field(evidence, "char_end"))
        if ref.char_start is not None:
            if ev_char_start is None:
                _append(errors, f"{cid}: у evidence нет char_start: {ref.evidence_id}")
            elif ref.char_start != ev_char_start:
                _append(
                    errors,
                    f"{cid}: char_start не совпадает с evidence {ref.evidence_id}: "
                    f"{ref.char_start} != {ev_char_start}",
                )
        if ref.char_end is not None:
            if ev_char_end is None:
                _append(errors, f"{cid}: у evidence нет char_end: {ref.evidence_id}")
            elif ref.char_end != ev_char_end:
                _append(
                    errors,
                    f"{cid}: char_end не совпадает с evidence {ref.evidence_id}: "
                    f"{ref.char_end} != {ev_char_end}",
                )
        if (
            ref.char_start is not None
            and ref.char_end is not None
            and ref.char_start > ref.char_end
        ):
            _append(errors, f"{cid}: char_start > char_end в ref")
        if (
            ev_char_start is not None
            and ev_char_end is not None
            and ev_char_start > ev_char_end
        ):
            _append(errors, f"{cid}: char_start > char_end в evidence {ref.evidence_id}")

    if fact is not None and expected_case_id and fact_case and fact_case != expected_case_id:
        _append(errors, f"{cid}: fact принадлежит другому case: {ref.fact_id} ({fact_case})")

    if fact is not None and ref.evidence_id:
        primary = _as_str(_field(fact, "primary_evidence_span_id"))
        if primary and primary != ref.evidence_id:
            # Не ошибка сама по себе: у факта могут быть доп. evidence links.
            _append(
                warnings,
                f"{cid}: evidence {ref.evidence_id} не является primary для fact {ref.fact_id}",
            )

    if ref.fact_id is None and ref.evidence_id is None:
        _append(errors, f"{cid}: пустая citation ref (нет fact_id/evidence_id)")


def _validate_claim(
    claim: ClaimCitation,
    *,
    facts_by_id: Mapping[str, Any],
    evidence_by_id: Mapping[str, Any],
    documents_by_id: Mapping[str, Any],
    expected_case_id: str | None,
) -> ClaimCitationResult:
    errors: list[str] = []
    warnings: list[str] = []
    cid = claim.claim_id or "<unknown-claim>"

    if not claim.claim_id:
        _append(errors, "<unknown-claim>: отсутствует claim_id")
    if not claim.text:
        _append(warnings, f"{cid}: пустой text")

    status = claim.citation_status.strip().upper() or CitationStatus.UNSUPPORTED.value
    if status not in _ALLOWED_STATUSES:
        _append(errors, f"{cid}: неизвестный citation_status: {claim.citation_status}")

    # existence checks for declared IDs
    seen_fact_ids: set[str] = set()
    for fact_id in claim.fact_ids:
        if fact_id in seen_fact_ids:
            _append(warnings, f"{cid}: дублирующийся fact_id: {fact_id}")
            continue
        seen_fact_ids.add(fact_id)
        fact = facts_by_id.get(fact_id)
        if fact is None:
            _append(errors, f"{cid}: fact_id не найден: {fact_id}")
            continue
        fact_case = _owner_case_id(fact)
        if expected_case_id and fact_case and fact_case != expected_case_id:
            _append(errors, f"{cid}: fact принадлежит другому case: {fact_id} ({fact_case})")

    seen_evidence_ids: set[str] = set()
    for evidence_id in claim.evidence_ids:
        if evidence_id in seen_evidence_ids:
            _append(warnings, f"{cid}: дублирующийся evidence_id: {evidence_id}")
            continue
        seen_evidence_ids.add(evidence_id)
        evidence = evidence_by_id.get(evidence_id)
        if evidence is None:
            _append(errors, f"{cid}: evidence_id не найден: {evidence_id}")
            continue
        evidence_case = _owner_case_id(evidence)
        doc_id = _as_str(_field(evidence, "document_id"))
        if doc_id and doc_id not in documents_by_id:
            _append(
                errors,
                f"{cid}: evidence ссылается на document вне case/documents_by_id: {doc_id}",
            )
        elif doc_id and evidence_case:
            doc = documents_by_id[doc_id]
            doc_case = _owner_case_id(doc)
            if doc_case and doc_case != evidence_case:
                _append(
                    errors,
                    f"{cid}: evidence/document принадлежат разным case: {evidence_id} -> {doc_id}",
                )
        if expected_case_id and evidence_case and evidence_case != expected_case_id:
            _append(
                errors,
                f"{cid}: evidence принадлежит другому case: {evidence_id} ({evidence_case})",
            )

    # detailed refs
    for ref in claim.refs:
        _validate_ref(
            claim,
            ref,
            facts_by_id=facts_by_id,
            evidence_by_id=evidence_by_id,
            documents_by_id=documents_by_id,
            expected_case_id=expected_case_id,
            errors=errors,
            warnings=warnings,
        )
        # refs must not point to IDs outside declared lists when lists are present
        if ref.fact_id and claim.fact_ids and ref.fact_id not in claim.fact_ids:
            _append(errors, f"{cid}: ref.fact_id отсутствует в fact_ids: {ref.fact_id}")
        if ref.evidence_id and claim.evidence_ids and ref.evidence_id not in claim.evidence_ids:
            _append(errors, f"{cid}: ref.evidence_id отсутствует в evidence_ids: {ref.evidence_id}")

    has_sources = bool(claim.fact_ids) and bool(claim.evidence_ids)
    if status == CitationStatus.SUPPORTED.value and not has_sources:
        _append(errors, f"{cid}: SUPPORTED claim должен иметь fact_ids и evidence_ids")
    if status in _NEEDS_REVIEW_ONLY and not claim.needs_review:
        _append(errors, f"{cid}: статус {status} допустим только при needs_review=true")
    if status == CitationStatus.CONTRADICTED.value and not claim.needs_review:
        _append(warnings, f"{cid}: CONTRADICTED claim должен быть помечен needs_review")

    # if evidence IDs are present but there is no fact link at all, it's suspicious
    if claim.evidence_ids and not claim.fact_ids:
        _append(errors, f"{cid}: evidence_ids указаны без fact_ids")

    # A claim with no sources can only be unsupported/unverifiable and needs review.
    if not claim.fact_ids and not claim.evidence_ids and status == CitationStatus.SUPPORTED.value:
        _append(errors, f"{cid}: SUPPORTED без источников")

    return ClaimCitationResult(
        claim_id=cid,
        ok=not errors,
        errors=tuple(errors),
        warnings=tuple(warnings),
    )


_NORM_REF_RE = re.compile(
    r"(?:ст(?:атьи|\.)?\s*\d+(?:\.\d+)?"
    r"(?:\s*(?:ч(?:асти|\.)?|п(?:ункт[аеу]?|\.)?)\s*\d+)*"
    r"|пп?\.?\s*[\d.]+\s*п\.?\s*\d+\s*ст\.?\s*\d+)",
    re.IGNORECASE,
)


def _norm_key(text: str | None) -> str:
    if not text:
        return ""
    return _normalize_text(text)


def _norm_numbers(text: str | None) -> tuple[str, ...]:
    if not text:
        return ()
    matches = _NORM_REF_RE.findall(text)
    normalized = [_normalize_text(m).replace(" ", "") for m in matches if _normalize_text(m)]
    # preserve order, unique
    seen: set[str] = set()
    out: list[str] = []
    for item in normalized:
        if item in seen:
            continue
        seen.add(item)
        out.append(item)
    return tuple(out)


@dataclass(frozen=True, slots=True)
class _CitationProvenance:
    document_id: str | None = None
    page: int | None = None
    paragraph: int | None = None
    quote: str | None = None
    evidence_id: str | None = None
    claim_text: str = ""
    source_text: str = ""

    @property
    def has_location(self) -> bool:
        return self.document_id is not None and (
            self.page is not None or self.paragraph is not None
        )


def _evidence_provenance_from_mapping(
    value: Mapping[str, Any],
    *,
    claim_text: str = "",
    default_document_id: str | None = None,
) -> _CitationProvenance | None:
    document_id = _as_str(value.get("document_id") or value.get("doc_id")) or default_document_id
    page = _as_int(value.get("page") or value.get("page_start"))
    paragraph = _as_int(value.get("paragraph") or value.get("paragraph_no"))
    quote = _as_str(value.get("quote") or value.get("source_quote") or value.get("text"))
    evidence_id = _as_str(value.get("evidence_id") or value.get("id"))
    source_text = (
        _as_str(value.get("norm_text") or value.get("source_text") or value.get("name")) or ""
    )
    if not any((document_id, page is not None, paragraph is not None, quote, evidence_id)):
        return None
    return _CitationProvenance(
        document_id=document_id,
        page=page,
        paragraph=paragraph,
        quote=quote,
        evidence_id=evidence_id,
        claim_text=claim_text,
        source_text=source_text,
    )


def _collect_claim_provenance(claim: Mapping[str, Any]) -> list[_CitationProvenance]:
    claim_text = str(claim.get("text") or "").strip()
    out: list[_CitationProvenance] = []

    def _add(raw: Any, *, default_document_id: str | None = None) -> None:
        if not isinstance(raw, Mapping):
            return
        item = _evidence_provenance_from_mapping(
            raw,
            claim_text=claim_text,
            default_document_id=default_document_id,
        )
        if item is not None:
            out.append(item)

    for key in ("evidence", "evidences", "evidence_items"):
        raw_items = claim.get(key)
        if isinstance(raw_items, list):
            for raw in raw_items:
                _add(raw)
    for key in ("citations", "refs"):
        raw_items = claim.get(key)
        if isinstance(raw_items, list):
            for raw in raw_items:
                _add(raw)
    # Иногда доказательство лежит плоско в самом claim.
    _add(claim)
    return out


def _collect_provenance(data: Mapping[str, Any]) -> list[_CitationProvenance]:
    provenance: list[_CitationProvenance] = []

    def _from_claims(raw_claims: Any) -> None:
        if not isinstance(raw_claims, list):
            return
        for raw_claim in raw_claims:
            if isinstance(raw_claim, Mapping):
                provenance.extend(_collect_claim_provenance(raw_claim))

    _from_claims(data.get("claims"))
    for section in data.get("sections") or []:
        if isinstance(section, Mapping):
            _from_claims(section.get("claims"))
    return provenance


def _citation_match_key(citation: Mapping[str, Any]) -> tuple[str, str, int | None, str]:
    doc_id = str(citation.get("document_id") or citation.get("doc_id") or "").strip()
    quote = _norm_key(_as_str(citation.get("quote")))
    page = _as_int(citation.get("page") or citation.get("page_start"))
    evidence_id = str(citation.get("evidence_id") or "").strip()
    return (doc_id, quote, page, evidence_id)


def _provenance_matches_citation(
    citation: Mapping[str, Any],
    candidate: _CitationProvenance,
) -> bool:
    cit_doc = _as_str(citation.get("document_id") or citation.get("doc_id"))
    cit_quote = _norm_key(_as_str(citation.get("quote")))
    cit_page = _as_int(citation.get("page") or citation.get("page_start"))
    cit_evidence = _as_str(citation.get("evidence_id"))
    cand_quote = _norm_key(candidate.quote)
    cand_claim = _norm_key(candidate.claim_text)
    cand_source = _norm_key(candidate.source_text)

    if cit_evidence and candidate.evidence_id and cit_evidence != candidate.evidence_id:
        return False
    if cit_doc and candidate.document_id and cit_doc != candidate.document_id:
        return False
    if cit_page is not None and candidate.page is not None and cit_page != candidate.page:
        return False

    if cit_quote and cand_quote and (
        cit_quote == cand_quote or cit_quote in cand_quote or cand_quote in cit_quote
    ):
        return True
    if cit_quote and cand_claim and (
        cit_quote == cand_claim or cit_quote in cand_claim or cand_claim in cit_quote
    ):
        return True

    cit_norms = _norm_numbers(_as_str(citation.get("quote")))
    cand_norms = (
        _norm_numbers(candidate.quote)
        or _norm_numbers(candidate.claim_text)
        or _norm_numbers(candidate.source_text)
    )
    if cit_norms and cand_norms and set(cit_norms) & set(cand_norms):
        # Номер нормы совпал; этого мало при разных документах, поэтому
        # принимаем только если документ не конфликтует.
        return not (cit_doc and candidate.document_id and cit_doc != candidate.document_id)

    # Текст утверждения/цитаты без номера нормы: допускаем только однозначное
    # совпадение по нормализованному тексту в пределах того же документа.
    if cit_quote and cand_source and cit_quote == cand_source:
        return not (cit_doc and candidate.document_id and cit_doc != candidate.document_id)

    return False


def _fill_citation_provenance(
    citation: dict[str, Any],
    candidates: list[_CitationProvenance],
) -> bool:
    # Уже есть провенанс — не перетираем.
    has_page = citation.get("page") is not None or citation.get("page_start") is not None
    has_paragraph = (
        citation.get("paragraph") is not None or citation.get("paragraph_no") is not None
    )
    has_doc = bool(str(citation.get("document_id") or citation.get("doc_id") or "").strip())
    if has_doc and has_page and has_paragraph:
        return False

    matches = [c for c in candidates if _provenance_matches_citation(citation, c)]
    if not matches:
        return False

    # Детерминированность: если совпадений несколько, берём только уникальный
    # провенанс. Разные объекты с одинаковым местом допустимы.
    unique_locations = {
        (m.document_id, m.page, m.paragraph, _norm_key(m.quote), m.evidence_id)
        for m in matches
        if m.document_id or m.page is not None or m.paragraph is not None or m.evidence_id
    }
    if len(unique_locations) != 1:
        return False

    chosen = matches[0]
    changed = False
    if not has_doc and chosen.document_id:
        citation["document_id"] = chosen.document_id
        changed = True
    if not has_page and chosen.page is not None:
        citation["page"] = chosen.page
        changed = True
    if not has_paragraph and chosen.paragraph is not None:
        citation["paragraph"] = chosen.paragraph
        changed = True
    if not _as_str(citation.get("evidence_id")) and chosen.evidence_id:
        citation["evidence_id"] = chosen.evidence_id
        changed = True
    return changed


def enrich_section_citations_from_claims(data: Mapping[str, Any]) -> dict[str, Any]:
    """Дополнить citations секций провенансом из evidence claims.

    Работает только с данными, которые уже есть в ответе. Если однозначного
    соответствия нет, цитата остаётся без изменений.
    """
    if not isinstance(data, dict):
        return {}

    provenance = _collect_provenance(data)
    if not provenance:
        return dict(data)

    # Работаем на копии верхнего уровня; вложенные словари цитат копируем
    # точечно перед изменением.
    result: dict[str, Any] = dict(data)
    changed_any = False

    sections = result.get("sections")
    if isinstance(sections, list):
        new_sections: list[Any] = []
        for section in sections:
            if not isinstance(section, dict):
                new_sections.append(section)
                continue
            section_copy = dict(section)
            citations = section_copy.get("citations")
            if isinstance(citations, list):
                new_citations: list[Any] = []
                for citation in citations:
                    if not isinstance(citation, dict):
                        new_citations.append(citation)
                        continue
                    citation_copy = dict(citation)
                    if _fill_citation_provenance(citation_copy, provenance):
                        changed_any = True
                    new_citations.append(citation_copy)
                section_copy["citations"] = new_citations
            new_sections.append(section_copy)
        result["sections"] = new_sections

    top_citations = result.get("citations")
    if isinstance(top_citations, list):
        new_top: list[Any] = []
        for citation in top_citations:
            if not isinstance(citation, dict):
                new_top.append(citation)
                continue
            citation_copy = dict(citation)
            if _fill_citation_provenance(citation_copy, provenance):
                changed_any = True
            new_top.append(citation_copy)
        result["citations"] = new_top

    return result if changed_any else dict(data)


def validate_claim_citations(
    claims: Sequence[ClaimCitation | Mapping[str, Any]],
    facts_by_id: Mapping[Any, Any] | None,
    evidence_by_id: Mapping[Any, Any] | None,
    documents_by_id: Mapping[Any, Any] | None,
) -> CitationValidation:
    """Проверяет список claim citations на целостность ссылок.

    Ошибки означают, что claim нельзя считать доказанно подтверждённым.
    Предупреждения означают риск/неполноту, требующую внимания человека.
    """
    normalized_claims: list[ClaimCitation] = []
    for item in claims:
        if isinstance(item, ClaimCitation):
            normalized_claims.append(item)
        else:
            normalized_claims.append(ClaimCitation.from_dict(item))

    facts_map = _norm_id_map(facts_by_id)
    evidence_map = _norm_id_map(evidence_by_id)
    documents_map = _norm_id_map(documents_by_id)

    expected_case_id = _expected_case_id(documents_map)

    results: list[ClaimCitationResult] = []
    all_errors: list[str] = []
    all_warnings: list[str] = []
    seen_claim_ids: set[str] = set()

    for claim in normalized_claims:
        result = _validate_claim(
            claim,
            facts_by_id=facts_map,
            evidence_by_id=evidence_map,
            documents_by_id=documents_map,
            expected_case_id=expected_case_id,
        )
        # deterministic duplicate-id check at batch level
        if claim.claim_id:
            if claim.claim_id in seen_claim_ids:
                result = ClaimCitationResult(
                    claim_id=claim.claim_id,
                    ok=False,
                    errors=(*result.errors, f"{claim.claim_id}: дублирующийся claim_id"),
                    warnings=result.warnings,
                )
            else:
                seen_claim_ids.add(claim.claim_id)

        results.append(result)
        all_errors.extend(result.errors)
        all_warnings.extend(result.warnings)

    # preserve order but remove accidental duplicates
    def _uniq(items: list[str]) -> tuple[str, ...]:
        seen: set[str] = set()
        out: list[str] = []
        for item in items:
            if item in seen:
                continue
            seen.add(item)
            out.append(item)
        return tuple(out)

    errors = _uniq(all_errors)
    warnings = _uniq(all_warnings)
    return CitationValidation(
        ok=len(errors) == 0,
        errors=errors,
        warnings=warnings,
        claims=tuple(results),
    )
