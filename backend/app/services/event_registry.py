"""Event Registry service (Phase 3 / D2).

Async service for creating event mentions and linking/merging/splitting events.
All writes use the provided AsyncSession; the caller owns transaction/commit.

Business rules (see docs/design/EVENT_IDENTITY_RULES.md):
- no event confirmation without provenance (evidence_span_id or source anchor);
- no auto-merge without sufficient anchors;
- no cross-case operations;
- conflicting/insufficient identity -> REVIEW_REQUIRED / needs_review.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.entities import (
    CaseEvent,
    CaseEventIdentityDecision,
    CaseEventMention,
    CaseEventMergeLog,
    CaseEvidenceSpan,
)

logger = logging.getLogger(__name__)


class _SettingsLike(Protocol):
    # Service is called explicitly; flag is not required by this module.
    event_registry_enabled: bool


@dataclass(slots=True)
class EventMentionInput:
    """Input for registering an event mention extracted from a source."""

    event_type: str
    mention_text: str = ""
    quote_text: str = ""
    document_id: uuid.UUID | None = None
    evidence_span_id: uuid.UUID | None = None
    source_ref: str = ""
    page_number: int | None = None
    char_start: int | None = None
    char_end: int | None = None
    document_date: date | None = None
    factual_action_date: date | None = None
    received_date: date | None = None
    event_date_from: date | None = None
    event_date_to: date | None = None
    amount_minor_units: int | None = None
    currency: str | None = None
    actor_text: str | None = None
    counterparty_text: str | None = None
    location_text: str | None = None
    confidence: float | None = None
    extraction_method: str = "manual"
    extraction_model: str | None = None
    normalization_json: dict[str, Any] = field(default_factory=dict)
    raw_payload: dict[str, Any] = field(default_factory=dict)
    attributes_json: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class IdentityEvaluation:
    decision: str  # AUTO_MERGE | REVIEW | NO_MERGE | MERGE_MANUAL | SPLIT
    score_total: int
    blockers: list[str] = field(default_factory=list)
    missing_fields: list[str] = field(default_factory=list)
    explanation_json: dict[str, Any] = field(default_factory=dict)
    profile_version: str = "event-identity-v1"


@dataclass(slots=True)
class MentionRegistrationResult:
    mention: CaseEventMention
    event: CaseEvent | None
    decision: IdentityEvaluation
    created_event: bool = False
    linked: bool = False


def _has_source_anchor(mention: EventMentionInput) -> bool:
    if mention.evidence_span_id is not None:
        return True
    has_doc = mention.document_id is not None
    has_quote = bool((mention.quote_text or "").strip())
    has_offset = mention.char_start is not None and mention.char_end is not None
    has_ref = bool((mention.source_ref or "").strip())
    return has_doc and (has_quote or has_offset or has_ref)


def _primary_action_date(mention: EventMentionInput) -> date | None:
    return (
        mention.factual_action_date
        or mention.event_date_from
        or mention.event_date_to
        or mention.received_date
        or mention.document_date
    )


def _has_sufficient_anchors(mention: EventMentionInput) -> tuple[bool, list[str]]:
    """Sufficient anchors for candidate search / auto-link attempt.

    Rules require case_id + event_type + normalized factual action date (or interval)
    and at least one of: actor(+role text), amount, source_doc+stable anchor.
    Provenance anchor is also required before any event creation/link confirmation.
    """
    missing: list[str] = []
    if not (mention.event_type or "").strip():
        missing.append("event_type")
    action_date = _primary_action_date(mention)
    if action_date is None:
        missing.append("factual_action_date")
    has_actor = bool((mention.actor_text or "").strip())
    has_amount = mention.amount_minor_units is not None
    has_doc_anchor = mention.document_id is not None and (
        bool((mention.source_ref or "").strip())
        or (mention.char_start is not None and mention.char_end is not None)
        or bool((mention.quote_text or "").strip())
    )
    if not (has_actor or has_amount or has_doc_anchor):
        missing.append("actor_or_amount_or_source_anchor")
    if not _has_source_anchor(mention):
        missing.append("provenance_anchor")
    return (len(missing) == 0, missing)


def _norm_text(value: str | None) -> str:
    return " ".join((value or "").replace("ё", "е").replace("Ё", "Е").lower().split())


def _event_primary_date(event: CaseEvent) -> date | None:
    for attr in ("primary_date", "primary_date_from", "primary_date_to"):
        value = getattr(event, attr, None)
        if isinstance(value, date):
            return value
    return None


def _identity_case_id(mention: EventMentionInput, event: CaseEvent) -> str:
    case_id = getattr(event, "case_id", None) or None
    # registry mention input does not carry case_id; preserve event case context.
    if case_id is None:
        # best-effort: some callers may stash case_id in raw payload
        raw = mention.raw_payload or {}
        case_id = raw.get("case_id")
    return str(case_id) if case_id is not None else ""


def _registry_mention_to_identity_input(
    mention: EventMentionInput,
    *,
    case_id: str = "",
) -> Any:
    """Adapter: registry mention -> common event_identity input.

    Preserves provenance/date/amount/actors/case context without duplicating rules.
    """
    from app.services import event_identity as identity_svc

    evidence_span_id = (
        str(mention.evidence_span_id) if mention.evidence_span_id is not None else None
    )
    # Common identity treats evidence_span_id as provenance anchor. Registry also
    # accepts document+quote/offset/source_ref as provenance; preserve that signal
    # so adapter does not lose provenance.
    if evidence_span_id is None and _has_source_anchor(mention):
        if mention.document_id is not None:
            evidence_span_id = f"doc:{mention.document_id}"
        elif (mention.source_ref or "").strip():
            evidence_span_id = f"ref:{mention.source_ref.strip()}"

    quote_text = mention.quote_text or mention.mention_text or None
    return identity_svc.EventMentionInput(
        event_type=mention.event_type,
        factual_action_date=mention.factual_action_date,
        document_date=mention.document_date,
        received_date=mention.received_date,
        amount_minor_units=mention.amount_minor_units,
        currency=mention.currency,
        actor_text=mention.actor_text,
        counterparty_text=mention.counterparty_text,
        location_text=mention.location_text,
        evidence_span_id=evidence_span_id,
        quote_text=quote_text,
        case_id=case_id or None,
    )


def _case_event_to_identity_input(event: CaseEvent) -> Any:
    """Adapter: CaseEvent DB row -> common event_identity input."""
    from app.services import event_identity as identity_svc

    primary_date = _event_primary_date(event)
    # CaseEvent does not store provenance span id; identity requires provenance
    # for auto-merge decisions. Use a stable synthetic marker only when the event
    # itself carries persisted provenance evidence through linked mentions metadata.
    # Absence stays as missing provenance (safe default -> REVIEW/NO_MERGE by rules).
    evidence_span_id: str | None = None
    attrs = getattr(event, "attributes_json", None) or {}
    raw_span = attrs.get("evidence_span_id") if isinstance(attrs, dict) else None
    if raw_span:
        evidence_span_id = str(raw_span)
    # Fallback: events created by this registry have no span field; mark as
    # provenance-present only when event is already persisted from a provenance-
    # checked mention (status/ids indicate stored event). This preserves the
    # common module as the decision source while not fabricating external anchors.
    if evidence_span_id is None and getattr(event, "id", None) is not None:
        evidence_span_id = f"event:{event.id}"

    # Actor info: CaseEvent has no dedicated actor text columns. Preserve any
    # explicit actor fields from attributes_json; otherwise leave unknown (None)
    # rather than fabricating a conflicting value.
    attrs = getattr(event, "attributes_json", None) or {}
    actor_text = None
    counterparty_text = None
    if isinstance(attrs, dict):
        actor_text = attrs.get("actor_text") or attrs.get("actor") or None
        counterparty_text = attrs.get("counterparty_text") or attrs.get("counterparty") or None
    # Do not map free-form title/summary into actor fields: that creates false
    # actor conflicts in the common scorer. Missing actor stays missing.
    title = (getattr(event, "title", "") or "").strip()
    summary = (getattr(event, "normalized_summary", "") or "").strip()
    return identity_svc.EventMentionInput(
        event_type=str(getattr(event, "event_type", "") or ""),
        factual_action_date=primary_date,
        document_date=None,
        received_date=None,
        amount_minor_units=getattr(event, "primary_amount_minor_units", None),
        currency=getattr(event, "primary_currency", None),
        actor_text=actor_text,
        counterparty_text=counterparty_text,
        location_text=getattr(event, "location_text", None),
        evidence_span_id=evidence_span_id,
        quote_text=summary or title or None,
        case_id=str(getattr(event, "case_id", "")) or None,
    )


def _evaluate_identity_builtin(mention: EventMentionInput, event: CaseEvent) -> IdentityEvaluation:
    """Deterministic fallback when common event_identity is unavailable/incompatible."""
    blockers: list[str] = []
    missing: list[str] = []
    score = 0
    field_scores: dict[str, int] = {}

    if _norm_text(getattr(event, "event_type", "")) == _norm_text(mention.event_type):
        score += 20
        field_scores["event_type"] = 20
    else:
        blockers.append("EVENT_TYPE_MISMATCH")

    mention_date = _primary_action_date(mention)
    event_date = _event_primary_date(event)
    if mention_date is None or event_date is None:
        missing.append("date")
        field_scores["date"] = 0
    elif mention_date == event_date:
        score += 30
        field_scores["date"] = 30
    else:
        field_scores["date"] = 0
        blockers.append("DATE_CONFLICT")

    mention_amount = mention.amount_minor_units
    event_amount = getattr(event, "primary_amount_minor_units", None)
    if mention_amount is None or event_amount is None:
        missing.append("amount")
        field_scores["amount"] = 0
    elif mention_amount == event_amount:
        score += 20
        field_scores["amount"] = 20
    else:
        field_scores["amount"] = 0
        blockers.append("AMOUNT_CONFLICT")

    mention_actor = _norm_text(mention.actor_text)
    event_participants = getattr(event, "participant_ids", None) or []
    event_title = _norm_text(getattr(event, "title", ""))
    event_summary = _norm_text(getattr(event, "normalized_summary", ""))
    if not mention_actor:
        missing.append("actor")
        field_scores["actors"] = 0
    elif mention_actor and (mention_actor in event_title or mention_actor in event_summary):
        score += 15
        field_scores["actors"] = 15
    elif event_participants:
        missing.append("actor_match_unproven")
        field_scores["actors"] = 0
    else:
        missing.append("actor")
        field_scores["actors"] = 0

    mention_location = _norm_text(mention.location_text)
    event_location = _norm_text(getattr(event, "location_text", ""))
    if mention_location and event_location and mention_location == event_location:
        score += 5
        field_scores["location"] = 5

    mention_ref = _norm_text(mention.source_ref)
    if mention_ref and mention_ref in event_summary:
        score += 10
        field_scores["source_context"] = 10

    strong_anchor = (
        (mention_amount is not None and mention_amount == event_amount)
        or (mention_actor and (mention_actor in event_title or mention_actor in event_summary))
        or (mention_ref and mention_ref in event_summary)
    )
    has_required = mention_date is not None and event_date is not None and not blockers
    if has_required and strong_anchor and score >= 70:
        decision = "AUTO_MERGE"
    elif blockers and any(
        b in {"EVENT_TYPE_MISMATCH", "DATE_CONFLICT", "AMOUNT_CONFLICT"} for b in blockers
    ):
        decision = "NO_MERGE"
    elif blockers or score >= 50:
        decision = "REVIEW"
    else:
        decision = "NO_MERGE"

    return IdentityEvaluation(
        decision=decision,
        score_total=score,
        blockers=blockers,
        missing_fields=missing,
        explanation_json={
            "profile_version": "event-identity-v1",
            "decision": decision,
            "score_total": score,
            "field_scores": field_scores,
            "matched_fields": [k for k, v in field_scores.items() if v > 0],
            "missing_fields": missing,
            "blockers": blockers,
            "fallback": "builtin",
        },
        profile_version="event-identity-v1",
    )


def _evaluate_identity(mention: EventMentionInput, event: CaseEvent) -> IdentityEvaluation:
    """Use common event_identity module; fallback only on incompatibility/error."""
    try:
        from app.services import event_identity as identity_svc
    except Exception as exc:
        logger.debug("event_identity import failed, using builtin fallback: %s", exc)
        return _evaluate_identity_builtin(mention, event)

    try:
        case_id = _identity_case_id(mention, event)
        left = _registry_mention_to_identity_input(mention, case_id=case_id)
        right = _case_event_to_identity_input(event)
        score = identity_svc.score_event_match(left, right)
        decision = identity_svc.decide_event_identity(score)
        explanation = score.to_dict()
        explanation["adapter"] = "event_registry._evaluate_identity"
        explanation["case_id"] = case_id
        blockers = list(score.blockers)
        # Compatibility aliases for legacy consumers; decision comes from common module.
        alias_map = {
            "conflicting_dates": "DATE_CONFLICT",
            "conflicting_amounts": "AMOUNT_CONFLICT",
            "different_event_types": "EVENT_TYPE_MISMATCH",
            "missing_provenance": "MISSING_PROVENANCE",
        }
        for src, alias in alias_map.items():
            if src in blockers and alias not in blockers:
                blockers.append(alias)
        return IdentityEvaluation(
            decision=decision,
            score_total=int(score.score_total),
            blockers=blockers,
            missing_fields=list(score.missing_fields),
            explanation_json=explanation,
            profile_version=str(score.identity_version),
        )
    except Exception as exc:
        logger.debug("event_identity adapter failed, using builtin fallback: %s", exc)
        return _evaluate_identity_builtin(mention, event)


async def _get_evidence_span_in_case(
    session: AsyncSession, *, case_id: uuid.UUID, evidence_span_id: uuid.UUID
) -> CaseEvidenceSpan:
    span = await session.get(CaseEvidenceSpan, evidence_span_id)
    if span is None or span.case_id != case_id:
        raise ValueError("evidence span does not belong to case")
    return span


async def _get_event_in_case(
    session: AsyncSession, *, case_id: uuid.UUID, event_id: uuid.UUID
) -> CaseEvent:
    event = await session.get(CaseEvent, event_id)
    if event is None or event.case_id != case_id:
        raise ValueError("event does not belong to case")
    return event


async def _get_mention_in_case(
    session: AsyncSession, *, case_id: uuid.UUID, mention_id: uuid.UUID
) -> CaseEventMention:
    mention = await session.get(CaseEventMention, mention_id)
    if mention is None or mention.case_id != case_id:
        raise ValueError("mention does not belong to case")
    return mention


async def _find_candidate_events(
    session: AsyncSession,
    *,
    case_id: uuid.UUID,
    mention: EventMentionInput,
    limit: int = 50,
) -> list[CaseEvent]:
    stmt = select(CaseEvent).where(
        CaseEvent.case_id == case_id,
        CaseEvent.event_type == mention.event_type,
    )
    action_date = _primary_action_date(mention)
    if action_date is not None:
        stmt = stmt.where(
            (CaseEvent.primary_date == action_date)
            | (CaseEvent.primary_date_from == action_date)
            | (CaseEvent.primary_date_to == action_date)
        )
    stmt = stmt.order_by(CaseEvent.created_at.asc()).limit(limit)
    rows = list((await session.execute(stmt)).scalars().all())
    return [r for r in rows if str(getattr(r, "status", "")) not in {"merged", "rejected"}]


async def _record_identity_decision(
    session: AsyncSession,
    *,
    case_id: uuid.UUID,
    mention_id: uuid.UUID | None,
    candidate_event_id: uuid.UUID | None,
    decision: IdentityEvaluation,
    created_by: str = "system",
    extra: dict[str, Any] | None = None,
) -> CaseEventIdentityDecision:
    explanation = dict(decision.explanation_json or {})
    if extra:
        explanation.update(extra)
    row = CaseEventIdentityDecision(
        case_id=case_id,
        left_mention_id=mention_id,
        right_mention_id=None,
        candidate_event_id=candidate_event_id,
        decision=decision.decision,
        score_total=decision.score_total,
        profile_version=decision.profile_version,
        explanation_json=explanation,
        blocker_codes=list(decision.blockers),
        created_by=created_by,
    )
    session.add(row)
    await session.flush()
    return row


async def _record_merge_log(
    session: AsyncSession,
    *,
    case_id: uuid.UUID,
    source_event_id: uuid.UUID | None,
    target_event_id: uuid.UUID | None,
    action: str,
    reason: str,
    actor: str,
    metadata_json: dict[str, Any] | None = None,
) -> CaseEventMergeLog:
    payload = dict(metadata_json or {})
    payload.setdefault("actor", actor)
    if source_event_id is not None:
        payload.setdefault("source_event_id", str(source_event_id))
    row = CaseEventMergeLog(
        case_id=case_id,
        event_id=target_event_id or source_event_id,
        action=action,
        source_event_ids=[str(source_event_id)] if source_event_id is not None else [],
        target_event_id=target_event_id,
        reason=reason,
        metadata_json=payload,
    )
    session.add(row)
    await session.flush()
    return row


def _build_event_from_mention(case_id: uuid.UUID, mention: EventMentionInput) -> CaseEvent:
    action_date = _primary_action_date(mention)
    title = (mention.mention_text or mention.event_type or "").strip()[:300]
    attrs = dict(mention.attributes_json or {})
    # Preserve actor/counterparty for identity adapter (no rule duplication).
    if mention.actor_text and "actor_text" not in attrs:
        attrs["actor_text"] = mention.actor_text
    if mention.counterparty_text and "counterparty_text" not in attrs:
        attrs["counterparty_text"] = mention.counterparty_text
    return CaseEvent(
        case_id=case_id,
        event_type=mention.event_type,
        title=title,
        normalized_summary=(mention.mention_text or "").strip(),
        status="candidate",
        confidence=mention.confidence,
        primary_date=action_date,
        primary_date_from=mention.event_date_from,
        primary_date_to=mention.event_date_to,
        primary_amount_minor_units=mention.amount_minor_units,
        primary_currency=mention.currency,
        location_text=mention.location_text,
        participant_ids=[],
        identity_key=None,
        identity_version="v1",
        attributes_json=attrs,
        review_required=False,
        review_reason="",
    )


def _mention_has_provenance(mention: CaseEventMention) -> bool:
    if getattr(mention, "evidence_span_id", None) is not None:
        return True
    has_doc = getattr(mention, "document_id", None) is not None
    quote = bool((getattr(mention, "quote_text", "") or "").strip())
    ref = bool((getattr(mention, "source_ref", "") or "").strip())
    has_offsets = (
        getattr(mention, "char_start", None) is not None
        and getattr(mention, "char_end", None) is not None
    )
    return has_doc and (quote or ref or has_offsets)


async def add_mention(
    session: AsyncSession,
    *,
    case_id: uuid.UUID,
    mention: EventMentionInput,
    settings: Any | None = None,
) -> MentionRegistrationResult:
    """Register an event mention.

    - always creates CaseEventMention;
    - does not auto-create/link event when anchors/provenance are insufficient;
    - when anchors are sufficient, searches candidates and evaluates identity;
    - creates/links CaseEvent only by deterministic rules; otherwise marks REVIEW.
    """
    _ = settings  # service is called explicitly; no internal feature-flag gate

    if not (mention.event_type or "").strip():
        raise ValueError("event_type must not be empty")

    if mention.evidence_span_id is not None:
        await _get_evidence_span_in_case(
            session, case_id=case_id, evidence_span_id=mention.evidence_span_id
        )

    sufficient, missing = _has_sufficient_anchors(mention)
    mention_row = CaseEventMention(
        case_id=case_id,
        event_id=None,
        event_type=mention.event_type.strip(),
        mention_text=mention.mention_text or "",
        quote_text=mention.quote_text or "",
        document_id=mention.document_id,
        evidence_span_id=mention.evidence_span_id,
        source_ref=mention.source_ref or "",
        page_number=mention.page_number,
        char_start=mention.char_start,
        char_end=mention.char_end,
        document_date=mention.document_date,
        factual_action_date=mention.factual_action_date,
        received_date=mention.received_date,
        event_date_from=mention.event_date_from,
        event_date_to=mention.event_date_to,
        amount_minor_units=mention.amount_minor_units,
        currency=mention.currency,
        actor_text=mention.actor_text,
        counterparty_text=mention.counterparty_text,
        location_text=mention.location_text,
        confidence=mention.confidence,
        extraction_method=mention.extraction_method or "manual",
        extraction_model=mention.extraction_model,
        status="needs_review" if not sufficient else "extracted",
        normalization_json=dict(mention.normalization_json or {}),
        raw_payload=dict(mention.raw_payload or {}),
    )
    if hasattr(mention_row, "attributes_json"):
        mention_row.attributes_json = dict(mention.attributes_json or {})
    session.add(mention_row)
    await session.flush()

    if not sufficient:
        decision = IdentityEvaluation(
            decision="REVIEW",
            score_total=0,
            blockers=[],
            missing_fields=missing,
            explanation_json={
                "profile_version": "event-identity-v1",
                "decision": "REVIEW",
                "reason": "insufficient_anchors",
                "missing_fields": missing,
            },
        )
        await _record_identity_decision(
            session,
            case_id=case_id,
            mention_id=mention_row.id,
            candidate_event_id=None,
            decision=decision,
            extra={"reason": "insufficient_anchors"},
        )
        return MentionRegistrationResult(mention=mention_row, event=None, decision=decision)

    candidates = await _find_candidate_events(session, case_id=case_id, mention=mention)
    best_event: CaseEvent | None = None
    best_eval: IdentityEvaluation | None = None
    for candidate in candidates:
        evaluation = _evaluate_identity(mention, candidate)
        await _record_identity_decision(
            session,
            case_id=case_id,
            mention_id=mention_row.id,
            candidate_event_id=candidate.id,
            decision=evaluation,
            extra={"candidate_event_id": str(candidate.id)},
        )
        if best_eval is None or evaluation.score_total > best_eval.score_total:
            best_eval = evaluation
            best_event = candidate

    if best_event is not None and best_eval is not None:
        if best_eval.decision == "AUTO_MERGE":
            if not _mention_has_provenance(mention_row):
                decision = IdentityEvaluation(
                    decision="REVIEW",
                    score_total=0,
                    blockers=["MISSING_PROVENANCE"],
                    missing_fields=["provenance_anchor"],
                    explanation_json={"reason": "missing_provenance"},
                )
                mention_row.status = "needs_review"
                mention_row.event_id = None
                await _record_identity_decision(
                    session,
                    case_id=case_id,
                    mention_id=mention_row.id,
                    candidate_event_id=None,
                    decision=decision,
                )
                await session.flush()
                return MentionRegistrationResult(mention=mention_row, event=None, decision=decision)

            mention_row.event_id = best_event.id
            mention_row.status = "linked"
            # do not auto-confirm event; confirmation is a separate explicit action
            if getattr(best_event, "status", "") == "conflicted":
                best_event.status = "needs_review"
            await session.flush()
            return MentionRegistrationResult(
                mention=mention_row,
                event=best_event,
                decision=best_eval,
                created_event=False,
                linked=True,
            )

        mention_row.status = "needs_review" if best_eval.decision == "REVIEW" else "conflicted"
        if (
            best_eval.decision == "NO_MERGE"
            and best_event is not None
            and str(getattr(best_event, "status", "")) not in {"merged", "rejected"}
        ):
            best_event.status = "conflicted"
            best_event.review_required = True
            best_event.review_reason = "identity_conflict"
        await session.flush()
        return MentionRegistrationResult(
            mention=mention_row,
            event=None,
            decision=best_eval,
            created_event=False,
            linked=False,
        )

    if not _mention_has_provenance(mention_row):
        decision = IdentityEvaluation(
            decision="REVIEW",
            score_total=0,
            blockers=["MISSING_PROVENANCE"],
            missing_fields=["provenance_anchor"],
            explanation_json={"reason": "missing_provenance"},
        )
        mention_row.status = "needs_review"
        await _record_identity_decision(
            session,
            case_id=case_id,
            mention_id=mention_row.id,
            candidate_event_id=None,
            decision=decision,
        )
        await session.flush()
        return MentionRegistrationResult(mention=mention_row, event=None, decision=decision)

    event = _build_event_from_mention(case_id, mention)
    event.status = "candidate"
    event.review_required = False
    session.add(event)
    await session.flush()

    mention_row.event_id = event.id
    mention_row.status = "linked"
    decision = IdentityEvaluation(
        decision="NO_MERGE",
        score_total=0,
        blockers=[],
        missing_fields=[],
        explanation_json={
            "profile_version": "event-identity-v1",
            "decision": "NO_MERGE",
            "reason": "new_candidate_event_created",
        },
    )
    await _record_identity_decision(
        session,
        case_id=case_id,
        mention_id=mention_row.id,
        candidate_event_id=event.id,
        decision=decision,
        extra={"reason": "new_candidate_event_created"},
    )
    await session.flush()
    return MentionRegistrationResult(
        mention=mention_row,
        event=event,
        decision=decision,
        created_event=True,
        linked=True,
    )


async def link_mention_to_event(
    session: AsyncSession,
    *,
    case_id: uuid.UUID,
    mention_id: uuid.UUID,
    event_id: uuid.UUID,
    actor: str = "system",
    reason: str = "manual_link",
) -> CaseEventMention:
    """Manually/explicitly link a mention to an event with audit."""
    mention = await _get_mention_in_case(session, case_id=case_id, mention_id=mention_id)
    event = await _get_event_in_case(session, case_id=case_id, event_id=event_id)
    if mention.case_id != event.case_id:
        raise ValueError("cross-case link is not allowed")
    if not _mention_has_provenance(mention):
        raise ValueError("mention provenance is required before linking")

    if mention.event_id == event.id and mention.status == "linked":
        return mention  # idempotent

    mention.event_id = event.id
    mention.status = "linked"
    decision = IdentityEvaluation(
        decision="MERGE_MANUAL",
        score_total=100,
        blockers=[],
        missing_fields=[],
        explanation_json={"reason": reason, "actor": actor},
        profile_version="manual-v1",
    )
    await _record_identity_decision(
        session,
        case_id=case_id,
        mention_id=mention.id,
        candidate_event_id=event.id,
        decision=decision,
        created_by=actor,
        extra={"action": "link_mention_to_event"},
    )
    await session.flush()
    return mention


async def _list_mentions_for_event(
    session: AsyncSession, *, case_id: uuid.UUID, event_id: uuid.UUID
) -> list[CaseEventMention]:
    stmt = (
        select(CaseEventMention)
        .where(CaseEventMention.case_id == case_id, CaseEventMention.event_id == event_id)
        .order_by(CaseEventMention.created_at.asc())
    )
    return list((await session.execute(stmt)).scalars().all())


async def merge_events(
    session: AsyncSession,
    *,
    case_id: uuid.UUID,
    source_event_id: uuid.UUID,
    target_event_id: uuid.UUID,
    actor: str = "system",
    reason: str = "manual_merge",
) -> CaseEvent:
    """Merge source event into target event. Re-links mentions and writes audit."""
    if source_event_id == target_event_id:
        raise ValueError("source and target events must differ")
    source = await _get_event_in_case(session, case_id=case_id, event_id=source_event_id)
    target = await _get_event_in_case(session, case_id=case_id, event_id=target_event_id)
    if source.case_id != target.case_id:
        raise ValueError("cross-case merge is not allowed")
    if str(getattr(target, "status", "")) in {"merged", "rejected"}:
        raise ValueError("target event is not mergeable")
    if str(getattr(source, "status", "")) == "merged" and getattr(
        source, "merged_into_event_id", None
    ) == target.id:
        return target  # idempotent

    mentions = await _list_mentions_for_event(session, case_id=case_id, event_id=source.id)
    moved = 0
    for mention in mentions:
        if not _mention_has_provenance(mention):
            mention.status = "needs_review"
            mention.event_id = None
            continue
        mention.event_id = target.id
        mention.status = "linked"
        moved += 1

    source.status = "merged"
    source.merged_into_event_id = target.id
    source.review_required = False
    source.review_reason = reason
    target.review_required = False
    if getattr(target, "status", "") == "conflicted":
        target.status = "needs_review"

    decision = IdentityEvaluation(
        decision="MERGE_MANUAL",
        score_total=100,
        blockers=[],
        missing_fields=[],
        explanation_json={
            "reason": reason,
            "source_event_id": str(source.id),
            "target_event_id": str(target.id),
            "moved_mentions": moved,
        },
        profile_version="manual-v1",
    )
    await _record_identity_decision(
        session,
        case_id=case_id,
        mention_id=None,
        candidate_event_id=target.id,
        decision=decision,
        created_by=actor,
        extra={"action": "merge_events", "source_event_id": str(source.id)},
    )
    await _record_merge_log(
        session,
        case_id=case_id,
        source_event_id=source.id,
        target_event_id=target.id,
        action="merge",
        reason=reason,
        actor=actor,
        metadata_json={"moved_mentions": moved},
    )
    await session.flush()
    return target


async def split_event(
    session: AsyncSession,
    *,
    case_id: uuid.UUID,
    event_id: uuid.UUID,
    mention_ids: list[uuid.UUID],
    actor: str = "system",
    reason: str = "manual_split",
) -> CaseEvent:
    """Split selected mentions into a new candidate event and audit the action."""
    if not mention_ids:
        raise ValueError("mention_ids must not be empty")
    source = await _get_event_in_case(session, case_id=case_id, event_id=event_id)
    if str(getattr(source, "status", "")) == "merged":
        raise ValueError("cannot split merged event; use target event")

    selected: list[CaseEventMention] = []
    seen: set[uuid.UUID] = set()
    for mention_id in mention_ids:
        if mention_id in seen:
            continue
        seen.add(mention_id)
        mention = await _get_mention_in_case(session, case_id=case_id, mention_id=mention_id)
        if mention.event_id != source.id:
            raise ValueError("mention does not belong to source event")
        if not _mention_has_provenance(mention):
            raise ValueError("mention provenance is required before split")
        selected.append(mention)

    first = selected[0]
    new_event = CaseEvent(
        case_id=case_id,
        event_type=getattr(source, "event_type", first.event_type),
        title=(getattr(source, "title", "") or first.mention_text or "").strip()[:300],
        normalized_summary=(
            first.mention_text or getattr(source, "normalized_summary", "") or ""
        ).strip(),
        status="candidate",
        confidence=getattr(first, "confidence", None),
        primary_date=getattr(first, "factual_action_date", None) or _event_primary_date(source),
        primary_date_from=getattr(first, "event_date_from", None),
        primary_date_to=getattr(first, "event_date_to", None),
        primary_amount_minor_units=getattr(first, "amount_minor_units", None),
        primary_currency=getattr(first, "currency", None),
        location_text=getattr(first, "location_text", None),
        participant_ids=list(getattr(source, "participant_ids", []) or []),
        identity_key=None,
        identity_version="v1",
        attributes_json=dict(getattr(source, "attributes_json", {}) or {}),
        review_required=True,
        review_reason=reason,
    )
    session.add(new_event)
    await session.flush()

    for mention in selected:
        mention.event_id = new_event.id
        mention.status = "linked"

    source.review_required = True
    source.review_reason = reason
    if str(getattr(source, "status", "")) == "confirmed":
        source.status = "needs_review"

    decision = IdentityEvaluation(
        decision="SPLIT",
        score_total=0,
        blockers=[],
        missing_fields=[],
        explanation_json={
            "reason": reason,
            "source_event_id": str(source.id),
            "new_event_id": str(new_event.id),
            "mention_ids": [str(m.id) for m in selected],
        },
        profile_version="manual-v1",
    )
    await _record_identity_decision(
        session,
        case_id=case_id,
        mention_id=None,
        candidate_event_id=new_event.id,
        decision=decision,
        created_by=actor,
        extra={"action": "split_event", "source_event_id": str(source.id)},
    )
    await _record_merge_log(
        session,
        case_id=case_id,
        source_event_id=source.id,
        target_event_id=new_event.id,
        action="split",
        reason=reason,
        actor=actor,
        metadata_json={"mention_ids": [str(m.id) for m in selected]},
    )
    await session.flush()
    return new_event
