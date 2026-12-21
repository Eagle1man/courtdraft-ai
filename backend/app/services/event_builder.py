"""Deterministic builder: CaseFact/CaseEvidenceSpan -> EventMentionInput candidates.

Phase 3 (D2). Pure/async-friendly module with no LLM and no DB writes.
It only transforms already-extracted facts/spans into event mention inputs
that can be passed to event_registry.add_mention().

Rules:
- provenance is mandatory for emitted mentions (evidence span anchor);
- no facts, dates, amounts, actors, or locations are invented;
- deterministic output for the same input.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Protocol

from app.services.event_registry import EventMentionInput

_DATE_ISO_RE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_DATE_DMY_RE = re.compile(r"\b(\d{1,2})[./-](\d{1,2})[./-](\d{4})\b")
_AMOUNT_RE = re.compile(
    r"(?<!\d)(\d{1,3}(?:[ \u00a0]\d{3})+|\d+)(?:[.,](\d{1,2}))?(?!\d)"
)
_CURRENCY_HINTS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("руб", "₽", "rub", "rur"), "RUB"),
    (("usd", "доллар", "$"), "USD"),
    (("eur", "евро", "€"), "EUR"),
)

_EVENT_TYPE_BY_FACT_TYPE: dict[str, str] = {
    "payment": "payment_made",
    "payment_made": "payment_made",
    "obligation": "obligation_incurred",
    "obligation_incurred": "obligation_incurred",
    "contract_signed": "contract_signed",
    "contract": "contract_signed",
    "invoice": "invoice_issued",
    "invoice_issued": "invoice_issued",
    "transfer": "transfer_made",
    "transfer_made": "transfer_made",
    "delivery": "goods_delivered",
    "goods_delivered": "goods_delivered",
    "lawsuit_filed": "lawsuit_filed",
    "claim_filed": "claim_filed",
    "court_decision": "court_decision",
    "hearing": "court_hearing",
    "court_hearing": "court_hearing",
    "termination": "contract_terminated",
    "contract_terminated": "contract_terminated",
    "refund": "refund_made",
    "refund_made": "refund_made",
    "debt": "debt_arose",
    "debt_arose": "debt_arose",
}

# Fact types that are not event mentions by themselves.
_NON_EVENT_FACT_TYPES = {
    "amount_conflict",
    "amount_duplicate",
    "amount_reconciliation",
}


class FactLike(Protocol):
    id: uuid.UUID
    case_id: uuid.UUID
    fact_type: str
    normalized_value: dict[str, Any]
    party_role: str | None
    event_date: date | None
    status: str
    confidence: float | None
    source: str | None
    evidence_span_ids: list[Any]
    legacy_source: dict[str, Any]
    metadata_json: dict[str, Any]


class SpanLike(Protocol):
    id: uuid.UUID
    case_id: uuid.UUID
    document_id: uuid.UUID | None
    quote: str
    source_ref: str
    page_number: int | None
    char_start: int | None
    char_end: int | None
    anchor_status: str
    metadata_json: dict[str, Any]


@dataclass(slots=True)
class SkippedFact:
    fact_id: str
    reason: str
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class MentionBuildReport:
    mentions: list[EventMentionInput]
    skipped: list[SkippedFact] = field(default_factory=list)

    @property
    def review(self) -> list[SkippedFact]:
        return [item for item in self.skipped if item.reason != "non_event_fact_type"]


def _as_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return dict(value)
    return {}


def _as_list(value: Any) -> list[Any]:
    if isinstance(value, list):
        return list(value)
    return []


def _clean_text(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        value = str(value)
    cleaned = " ".join(value.split()).strip()
    return cleaned or None


def _normalize_event_type(fact_type: str, normalized_value: dict[str, Any]) -> str:
    # Explicit event_type in normalized payload wins when it is a plain string.
    explicit = _clean_text(normalized_value.get("event_type"))
    if explicit:
        return _slug_event_type(explicit)

    raw = (fact_type or "").strip().lower()
    if raw in _EVENT_TYPE_BY_FACT_TYPE:
        return _EVENT_TYPE_BY_FACT_TYPE[raw]

    # date:* facts become date_recorded unless payload gives a semantic type.
    if raw.startswith("date:"):
        suffix = raw.split(":", 1)[1].strip()
        if suffix in _EVENT_TYPE_BY_FACT_TYPE:
            return _EVENT_TYPE_BY_FACT_TYPE[suffix]
        return "date_recorded"

    if raw:
        return _slug_event_type(raw)
    return "fact_recorded"


def _slug_event_type(value: str) -> str:
    cleaned = value.strip().lower().replace("ё", "е")
    cleaned = re.sub(r"[^a-z0-9а-я]+", "_", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"_+", "_", cleaned).strip("_")
    return cleaned or "fact_recorded"


def _parse_date(value: Any) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    # ISO date or datetime prefix
    m = _DATE_ISO_RE.search(text)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    # Common dd.mm.yyyy
    m = _DATE_DMY_RE.search(text)
    if m:
        try:
            return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        except ValueError:
            return None
    # Fallback: datetime.fromisoformat for full ISO datetime strings.
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
    except ValueError:
        return None


def _extract_date_from_fact(
    fact: FactLike,
    normalized_value: dict[str, Any],
    legacy_source: dict[str, Any],
    metadata: dict[str, Any],
) -> date | None:
    # Priority: explicit event_date column, then structured fields, then known text fields.
    if fact.event_date is not None:
        return fact.event_date

    for source in (normalized_value, legacy_source, metadata):
        for key in (
            "factual_action_date",
            "event_date",
            "action_date",
            "date",
            "primary_date",
            "document_date",
        ):
            if key in source:
                parsed = _parse_date(source.get(key))
                if parsed is not None:
                    return parsed
    # As a last deterministic resort, parse date from normalized text/value if present.
    for key in ("text", "value", "normalized_statement", "mention_text"):
        raw = normalized_value.get(key)
        if isinstance(raw, str):
            parsed = _parse_date(raw)
            if parsed is not None:
                return parsed
    return None


def _parse_amount_minor_units(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        # Ambiguous int: only explicit *_minor_units keys are trusted as minor units.
        # Generic amount keys are converted by caller; keep int as-is here.
        return value
    if isinstance(value, float):
        if not value.is_integer():
            # treat as major units with decimals
            return int(round(value * 100))
        return int(value)
    if not isinstance(value, str):
        return None
    text = value.strip().lower().replace("\u00a0", " ")
    if not text:
        return None
    m = _AMOUNT_RE.search(text)
    if not m:
        return None
    whole = m.group(1).replace(" ", "")
    frac = (m.group(2) or "").ljust(2, "0")[:2]
    try:
        major = int(whole)
        minor = int(frac)
    except ValueError:
        return None
    return major * 100 + minor


def _extract_amount_minor_units(
    normalized_value: dict[str, Any],
    legacy_source: dict[str, Any],
    metadata: dict[str, Any],
) -> int | None:
    # Prefer explicit minor units.
    for source in (normalized_value, legacy_source, metadata):
        for key in ("amount_minor_units", "value_minor_units", "minor_units"):
            if key in source:
                parsed = _parse_amount_minor_units(source.get(key))
                if parsed is not None:
                    # If it was an int field named minor_units, trust it as-is.
                    raw = source.get(key)
                    if isinstance(raw, int) and not isinstance(raw, bool):
                        return raw
                    return parsed

    # Then major-unit decimal/numeric fields.
    for source in (normalized_value, legacy_source, metadata):
        for key in ("amount", "sum", "total", "value_amount", "payment_amount"):
            if key not in source:
                continue
            raw = source.get(key)
            if isinstance(raw, int) and not isinstance(raw, bool):
                # Ambiguous integer: treat as major units (rubles) deterministically.
                return raw * 100
            parsed = _parse_amount_minor_units(raw)
            if parsed is not None:
                return parsed
    return None


def _extract_currency(
    normalized_value: dict[str, Any],
    legacy_source: dict[str, Any],
    metadata: dict[str, Any],
) -> str | None:
    for source in (normalized_value, legacy_source, metadata):
        for key in ("currency", "ccy", "amount_currency"):
            val = _clean_text(source.get(key))
            if not val:
                continue
            upper = val.upper()
            if len(upper) == 3 and upper.isalpha():
                return upper
            # normalize common names
            lower = val.lower()
            for hints, code in _CURRENCY_HINTS:
                if any(h in lower for h in hints):
                    return code
            return upper[:3]

    # Infer from text hints only when unambiguous.
    haystacks: list[str] = []
    for source in (normalized_value, legacy_source, metadata):
        for key in (
            "text",
            "value",
            "mention_text",
            "normalized_statement",
            "amount",
            "sum",
            "total",
            "value_amount",
            "payment_amount",
        ):
            val = source.get(key)
            if isinstance(val, str) and val.strip():
                haystacks.append(val.lower())
    haystack = " ".join(haystacks)
    found: list[str] = []
    for hints, code in _CURRENCY_HINTS:
        if any(h in haystack for h in hints):
            found.append(code)
    if len(found) == 1:
        return found[0]
    return None


def _extract_actor(
    fact: FactLike,
    normalized_value: dict[str, Any],
    legacy_source: dict[str, Any],
    metadata: dict[str, Any],
) -> str | None:
    for source in (normalized_value, legacy_source, metadata):
        for key in ("actor", "actor_text", "payer", "debtor", "from", "subject", "party"):
            val = _clean_text(source.get(key))
            if val:
                return val
    # party_role is a role label, not an actor name; use only as a last-resort label.
    role = _clean_text(getattr(fact, "party_role", None))
    if role:
        return role
    return None


def _extract_counterparty(
    normalized_value: dict[str, Any],
    legacy_source: dict[str, Any],
    metadata: dict[str, Any],
) -> str | None:
    for source in (normalized_value, legacy_source, metadata):
        for key in (
            "counterparty",
            "counterparty_text",
            "payee",
            "creditor",
            "to",
            "recipient",
            "object_party",
        ):
            val = _clean_text(source.get(key))
            if val:
                return val
    return None


def _extract_location(
    normalized_value: dict[str, Any],
    legacy_source: dict[str, Any],
    metadata: dict[str, Any],
) -> str | None:
    for source in (normalized_value, legacy_source, metadata):
        for key in ("location", "location_text", "place", "address"):
            val = _clean_text(source.get(key))
            if val:
                return val
    return None


def _span_has_provenance(span: SpanLike) -> bool:
    quote = _clean_text(getattr(span, "quote", None))
    if quote:
        return True
    source_ref = _clean_text(getattr(span, "source_ref", None))
    has_offset = (
        getattr(span, "char_start", None) is not None
        and getattr(span, "char_end", None) is not None
    )
    has_page = getattr(span, "page_number", None) is not None
    # Same-anchor rule as registry: doc/source anchor must be meaningful.
    return bool(source_ref and (has_offset or has_page))


def _collect_spans_for_fact(
    fact: FactLike,
    spans_by_id: dict[uuid.UUID, SpanLike],
) -> list[SpanLike]:
    result: list[SpanLike] = []
    seen: set[uuid.UUID] = set()
    for raw_id in _as_list(getattr(fact, "evidence_span_ids", None)):
        try:
            span_id = raw_id if isinstance(raw_id, uuid.UUID) else uuid.UUID(str(raw_id))
        except (ValueError, TypeError, AttributeError):
            continue
        if span_id in seen:
            continue
        seen.add(span_id)
        span = spans_by_id.get(span_id)
        if span is None:
            continue
        # Never cross-case.
        if span.case_id != fact.case_id:
            continue
        result.append(span)
    # Deterministic order.
    result.sort(key=lambda s: str(s.id))
    return result


def _mention_text(
    *,
    event_type: str,
    action_date: date | None,
    amount_minor_units: int | None,
    currency: str | None,
    actor_text: str | None,
    counterparty_text: str | None,
    quote_text: str | None,
    normalized_value: dict[str, Any],
) -> str:
    explicit = _clean_text(normalized_value.get("mention_text"))
    if explicit:
        return explicit
    parts: list[str] = [event_type]
    if action_date is not None:
        parts.append(action_date.isoformat())
    if amount_minor_units is not None:
        if currency:
            parts.append(f"{amount_minor_units} {currency} minor")
        else:
            parts.append(f"{amount_minor_units} minor")
    if actor_text:
        parts.append(f"actor={actor_text}")
    if counterparty_text:
        parts.append(f"counterparty={counterparty_text}")
    if len(parts) == 1 and quote_text:
        # Keep mention meaningful but do not invent; fallback to quote.
        return quote_text[:500]
    return " | ".join(parts)


def _build_mention_for_span(
    *,
    fact: FactLike,
    span: SpanLike,
    event_type: str,
    action_date: date | None,
    amount_minor_units: int | None,
    currency: str | None,
    actor_text: str | None,
    counterparty_text: str | None,
    location_text: str | None,
    normalized_value: dict[str, Any],
    legacy_source: dict[str, Any],
    metadata: dict[str, Any],
) -> EventMentionInput:
    quote_text = _clean_text(getattr(span, "quote", None)) or ""
    mention_text = _mention_text(
        event_type=event_type,
        action_date=action_date,
        amount_minor_units=amount_minor_units,
        currency=currency,
        actor_text=actor_text,
        counterparty_text=counterparty_text,
        quote_text=quote_text or None,
        normalized_value=normalized_value,
    )
    source_ref = _clean_text(getattr(span, "source_ref", None)) or ""
    return EventMentionInput(
        event_type=event_type,
        mention_text=mention_text,
        quote_text=quote_text,
        document_id=getattr(span, "document_id", None),
        evidence_span_id=getattr(span, "id", None),
        source_ref=source_ref,
        page_number=getattr(span, "page_number", None),
        char_start=getattr(span, "char_start", None),
        char_end=getattr(span, "char_end", None),
        document_date=_parse_date(
            normalized_value.get("document_date")
            or legacy_source.get("document_date")
            or metadata.get("document_date")
        ),
        factual_action_date=action_date,
        received_date=_parse_date(
            normalized_value.get("received_date")
            or legacy_source.get("received_date")
            or metadata.get("received_date")
        ),
        event_date_from=_parse_date(
            normalized_value.get("event_date_from")
            or legacy_source.get("event_date_from")
            or metadata.get("event_date_from")
        ),
        event_date_to=_parse_date(
            normalized_value.get("event_date_to")
            or legacy_source.get("event_date_to")
            or metadata.get("event_date_to")
        ),
        amount_minor_units=amount_minor_units,
        currency=currency,
        actor_text=actor_text,
        counterparty_text=counterparty_text,
        location_text=location_text,
        confidence=getattr(fact, "confidence", None),
        extraction_method="fact_trace_builder",
        extraction_model=_clean_text(metadata.get("extraction_model"))
        or _clean_text(legacy_source.get("extraction_model")),
        normalization_json={
            "builder": "event_builder.v1",
            "fact_id": str(getattr(fact, "id", "")),
            "fact_type": getattr(fact, "fact_type", ""),
            "span_id": str(getattr(span, "id", "")),
        },
        raw_payload={
            "fact_id": str(getattr(fact, "id", "")),
            "span_id": str(getattr(span, "id", "")),
            "fact_type": getattr(fact, "fact_type", ""),
        },
        attributes_json={
            "source_fact_id": str(getattr(fact, "id", "")),
            "source_fact_status": getattr(fact, "status", None),
            "source_fact_source": getattr(fact, "source", None),
        },
    )


def build_mention_report(
    facts: Sequence[FactLike],
    spans: Sequence[SpanLike],
    *,
    require_provenance: bool = True,
) -> MentionBuildReport:
    """Build mention candidates with explicit skip/review report.

    This is the deterministic core. It does not touch DB.
    """
    spans_by_id: dict[uuid.UUID, SpanLike] = {}
    for span in spans:
        span_id = getattr(span, "id", None)
        if isinstance(span_id, uuid.UUID):
            spans_by_id[span_id] = span

    mentions: list[EventMentionInput] = []
    skipped: list[SkippedFact] = []

    # Deterministic order: by fact id.
    ordered_facts = sorted(facts, key=lambda f: str(getattr(f, "id", "")))
    for fact in ordered_facts:
        fact_id = str(getattr(fact, "id", ""))
        fact_type = str(getattr(fact, "fact_type", "") or "")
        if fact_type.strip().lower() in _NON_EVENT_FACT_TYPES:
            skipped.append(
                SkippedFact(
                    fact_id=fact_id,
                    reason="non_event_fact_type",
                    details={"fact_type": fact_type},
                )
            )
            continue

        normalized_value = _as_dict(getattr(fact, "normalized_value", None))
        legacy_source = _as_dict(getattr(fact, "legacy_source", None))
        metadata = _as_dict(getattr(fact, "metadata_json", None))

        fact_spans = _collect_spans_for_fact(fact, spans_by_id)
        if not fact_spans:
            skipped.append(
                SkippedFact(
                    fact_id=fact_id,
                    reason="missing_provenance",
                    details={"cause": "no_resolvable_evidence_spans"},
                )
            )
            continue

        provenance_spans = [s for s in fact_spans if _span_has_provenance(s)]
        if require_provenance and not provenance_spans:
            skipped.append(
                SkippedFact(
                    fact_id=fact_id,
                    reason="missing_provenance",
                    details={"cause": "evidence_spans_without_anchor"},
                )
            )
            continue

        selected_spans = provenance_spans if require_provenance else fact_spans
        event_type = _normalize_event_type(fact_type, normalized_value)
        action_date = _extract_date_from_fact(fact, normalized_value, legacy_source, metadata)
        amount_minor_units = _extract_amount_minor_units(normalized_value, legacy_source, metadata)
        currency = _extract_currency(normalized_value, legacy_source, metadata)
        if amount_minor_units is not None and currency is None:
            # Do not guess currency; leave empty.
            currency = None
        actor_text = _extract_actor(fact, normalized_value, legacy_source, metadata)
        counterparty_text = _extract_counterparty(normalized_value, legacy_source, metadata)
        location_text = _extract_location(normalized_value, legacy_source, metadata)

        for span in selected_spans:
            mentions.append(
                _build_mention_for_span(
                    fact=fact,
                    span=span,
                    event_type=event_type,
                    action_date=action_date,
                    amount_minor_units=amount_minor_units,
                    currency=currency,
                    actor_text=actor_text,
                    counterparty_text=counterparty_text,
                    location_text=location_text,
                    normalized_value=normalized_value,
                    legacy_source=legacy_source,
                    metadata=metadata,
                )
            )

    return MentionBuildReport(mentions=mentions, skipped=skipped)


def build_mentions_from_facts(
    facts: Sequence[FactLike],
    spans: Sequence[SpanLike],
    *,
    require_provenance: bool = True,
) -> list[EventMentionInput]:
    """Build deterministic EventMentionInput candidates from facts+spans.

    Only facts with resolvable provenance anchors are emitted when
    require_provenance=True (default). No DB access.
    """
    return build_mention_report(
        facts,
        spans,
        require_provenance=require_provenance,
    ).mentions


def summarize_event_candidates(
    mentions: Sequence[EventMentionInput] | MentionBuildReport,
) -> dict[str, Any]:
    """Summarize mention candidates deterministically (no DB, no LLM)."""
    report: MentionBuildReport | None = None
    mention_list: Sequence[EventMentionInput]
    if isinstance(mentions, MentionBuildReport):
        report = mentions
        mention_list = mentions.mentions
    else:
        mention_list = mentions

    by_type: dict[str, int] = {}
    with_date = 0
    with_amount = 0
    with_actor = 0
    with_location = 0
    with_provenance = 0
    case_ids: set[str] = set()

    for mention in mention_list:
        event_type = (mention.event_type or "").strip() or "unknown"
        by_type[event_type] = by_type.get(event_type, 0) + 1
        if mention.factual_action_date is not None:
            with_date += 1
        if mention.amount_minor_units is not None:
            with_amount += 1
        if (mention.actor_text or "").strip() or (mention.counterparty_text or "").strip():
            with_actor += 1
        if (mention.location_text or "").strip():
            with_location += 1
        if mention.evidence_span_id is not None or (
            mention.document_id is not None
            and bool((mention.quote_text or "").strip() or (mention.source_ref or "").strip())
        ):
            with_provenance += 1
        # EventMentionInput has no case_id; cross-case detection is caller/report context.
        _ = case_ids

    summary: dict[str, Any] = {
        "total_mentions": len(mention_list),
        "by_event_type": dict(sorted(by_type.items())),
        "with_date": with_date,
        "with_amount": with_amount,
        "with_actor": with_actor,
        "with_location": with_location,
        "with_provenance": with_provenance,
        "missing_provenance": len(mention_list) - with_provenance,
        "deterministic": True,
    }
    if report is not None:
        skipped_by_reason: dict[str, int] = {}
        for item in report.skipped:
            skipped_by_reason[item.reason] = skipped_by_reason.get(item.reason, 0) + 1
        summary["skipped_total"] = len(report.skipped)
        summary["skipped_by_reason"] = dict(sorted(skipped_by_reason.items()))
        summary["review_total"] = len(report.review)
    return summary


async def build_and_register_mentions(
    session: Any,
    *,
    case_id: uuid.UUID,
    facts: Sequence[FactLike],
    spans: Sequence[SpanLike],
    require_provenance: bool = True,
    event_registry_enabled: bool = False,
) -> dict[str, Any]:
    """Optional DB-writing helper.

    Safety: does nothing unless event_registry_enabled is True and a session is
    provided. Writes only through app.services.event_registry.add_mention.
    """
    report = build_mention_report(facts, spans, require_provenance=require_provenance)
    if not event_registry_enabled:
        return {
            "enabled": False,
            "written": 0,
            "mentions": report.mentions,
            "summary": summarize_event_candidates(report),
        }

    from app.services.event_registry import add_mention

    results = []
    for mention in report.mentions:
        result = await add_mention(session, case_id=case_id, mention=mention)
        results.append(result)
    return {
        "enabled": True,
        "written": len(results),
        "results": results,
        "mentions": report.mentions,
        "summary": summarize_event_candidates(report),
    }


__all__ = [
    "MentionBuildReport",
    "SkippedFact",
    "build_and_register_mentions",
    "build_mention_report",
    "build_mentions_from_facts",
    "summarize_event_candidates",
]
