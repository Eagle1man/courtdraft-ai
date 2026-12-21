"""Deterministic gap/question resolver for CKB.

Creates unresolved questions for missing/unverified anchors, missing event anchors,
and unresolved conflicts. No external fetch.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ckb import (
    CkbAssertion,
    CkbContradiction,
    CkbEventMention,
    CkbQuestion,
    CkbQuestionStatus,
    CkbSourceSpan,
)

QUESTION_NAMESPACE = uuid.UUID("a13f8f8e-6b2f-4a8e-9fd5-1f1a3b8d0a11")


@dataclass(frozen=True, slots=True)
class GapSummary:
    created: int
    existing: int
    question_ids: list[uuid.UUID]


def _question_id(case_id: uuid.UUID, question_type: str, stable_key: str) -> uuid.UUID:
    return uuid.uuid5(QUESTION_NAMESPACE, f"{case_id}:{question_type}:{stable_key}")


async def _get_existing_question_ids(session: AsyncSession, case_id: uuid.UUID) -> set[uuid.UUID]:
    rows = (
        (await session.execute(select(CkbQuestion.id).where(CkbQuestion.case_id == case_id)))
        .scalars()
        .all()
    )
    return {uuid.UUID(str(row)) for row in rows}


async def _create_question_if_missing(
    session: AsyncSession,
    *,
    case_id: uuid.UUID,
    build_id: uuid.UUID | None,
    question_type: str,
    stable_key: str,
    question_text: str,
    priority: str,
    blocking_reason: str,
    recommended_action: str,
    related_assertion_ids: list[str] | None = None,
    related_event_ids: list[str] | None = None,
    related_source_span_ids: list[str] | None = None,
    existing_ids: set[uuid.UUID],
) -> uuid.UUID | None:
    qid = _question_id(case_id, question_type, stable_key)
    if qid in existing_ids:
        return None
    session.add(
        CkbQuestion(
            id=qid,
            case_id=case_id,
            build_id=build_id,
            question_type=question_type,
            status=CkbQuestionStatus.OPEN.value,
            priority=priority,
            question_text=question_text,
            related_assertion_ids=list(related_assertion_ids or []),
            related_event_ids=list(related_event_ids or []),
            related_source_span_ids=list(related_source_span_ids or []),
            blocking_reason=blocking_reason,
            recommended_action=recommended_action,
            resolved_at=None,
        )
    )
    existing_ids.add(qid)
    return qid


async def resolve_gaps_for_build(
    session: AsyncSession,
    *,
    case_id: uuid.UUID,
    build_id: uuid.UUID | None,
) -> GapSummary:
    """Create deterministic open questions for blocking gaps.

    The function is idempotent per (case_id, question_type, stable_key).
    """

    existing_ids = await _get_existing_question_ids(session, case_id)
    created: list[uuid.UUID] = []

    spans = (
        (await session.execute(select(CkbSourceSpan).where(CkbSourceSpan.case_id == case_id)))
        .scalars()
        .all()
    )
    for span in spans:
        if span.validation_status in {"verified"}:
            continue
        qid = await _create_question_if_missing(
            session,
            case_id=case_id,
            build_id=build_id,
            question_type="missing_evidence"
            if span.validation_status == "unverified"
            else "ambiguous_anchor",
            stable_key=f"span:{span.id}:{span.validation_status}",
            question_text=(
                f"Source span {span.id} is not publishable (status={span.validation_status}). "
                "Manual verification or source correction is required."
            ),
            priority="high",
            blocking_reason="publish_blocked_unverified_source_anchor",
            recommended_action=(
                "Review source span against canonical text and confirm/correct anchor."
            ),
            related_source_span_ids=[str(span.id)],
            existing_ids=existing_ids,
        )
        if qid:
            created.append(qid)

    mentions = (
        (await session.execute(select(CkbEventMention).where(CkbEventMention.case_id == case_id)))
        .scalars()
        .all()
    )
    for mention in mentions:
        if mention.source_span_id is not None:
            continue
        qid = await _create_question_if_missing(
            session,
            case_id=case_id,
            build_id=build_id,
            question_type="source_missing",
            stable_key=f"event_mention:{mention.id}:missing_anchor",
            question_text=f"Event mention {mention.id} has no verified source anchor.",
            priority="high",
            blocking_reason="publish_blocked_missing_event_anchor",
            recommended_action="Attach a verified source span or mark mention as non-publishable.",
            related_event_ids=[str(mention.event_id)] if mention.event_id else [],
            existing_ids=existing_ids,
        )
        if qid:
            created.append(qid)

    contradictions = (
        (await session.execute(select(CkbContradiction).where(CkbContradiction.case_id == case_id)))
        .scalars()
        .all()
    )
    for contradiction in contradictions:
        if contradiction.resolution_status == "resolved":
            continue
        qid = await _create_question_if_missing(
            session,
            case_id=case_id,
            build_id=build_id,
            question_type="conflict_unresolved",
            stable_key=f"contradiction:{contradiction.id}:{contradiction.resolution_status}",
            question_text=(
                f"Contradiction {contradiction.id} is unresolved "
                f"(status={contradiction.resolution_status})."
            ),
            priority="critical",
            blocking_reason="publish_blocked_unresolved_conflict",
            recommended_action="Human/legal review required; do not auto-resolve conflict.",
            related_assertion_ids=[
                str(value)
                for value in [contradiction.left_assertion_id, contradiction.right_assertion_id]
                if value is not None
            ],
            related_event_ids=[
                str(value)
                for value in [contradiction.left_event_id, contradiction.right_event_id]
                if value is not None
            ],
            existing_ids=existing_ids,
        )
        if qid:
            created.append(qid)

    # Assertions without evidence are not publishable.
    assertions = (
        (await session.execute(select(CkbAssertion).where(CkbAssertion.case_id == case_id)))
        .scalars()
        .all()
    )
    for assertion in assertions:
        has_evidence = bool(assertion.source_evidence_ids)
        if has_evidence:
            continue
        qid = await _create_question_if_missing(
            session,
            case_id=case_id,
            build_id=build_id,
            question_type="missing_evidence",
            stable_key=f"assertion:{assertion.id}:missing_evidence",
            question_text=f"Assertion {assertion.id} has no source evidence links.",
            priority="high",
            blocking_reason="publish_blocked_missing_assertion_evidence",
            recommended_action="Link verified source spans or exclude assertion from publication.",
            related_assertion_ids=[str(assertion.id)],
            existing_ids=existing_ids,
        )
        if qid:
            created.append(qid)

    await session.flush()
    return GapSummary(
        created=len(created),
        existing=len(existing_ids) - len(created),
        question_ids=created,
    )
