"""Deterministic CKB consolidator.

Append-only, exact-key dedup only. No probabilistic/LLM merge.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ckb import (
    CkbAssertion,
    CkbEvent,
    CkbEventIdentityDecision,
    CkbEventMention,
    CkbQuestion,
    CkbQuestionStatus,
)

QUESTION_NAMESPACE = uuid.UUID("6cb6f88f-6c8f-4f4f-8f2a-7d1f6f4a2e10")


@dataclass(frozen=True, slots=True)
class ConsolidationSummary:
    duplicate_assertion_groups: int
    duplicate_event_groups: int
    questions_created: int
    identity_decisions_created: int


def _stable_question_id(case_id: uuid.UUID, question_type: str, key: str) -> uuid.UUID:
    return uuid.uuid5(QUESTION_NAMESPACE, f"{case_id}:{question_type}:{key}")


def _normalize_key_text(value: str | None) -> str:
    """Нормализация текстового поля ключа: None -> "", иначе strip как раньше."""
    return (value or "").strip()


def assertion_exact_key(assertion: CkbAssertion) -> tuple[str, ...]:
    return (
        str(assertion.case_id),
        _normalize_key_text(assertion.subject),
        str(assertion.subject_entity_id or ""),
        _normalize_key_text(assertion.predicate),
        _normalize_key_text(assertion.object),
        str(assertion.object_entity_id or ""),
        assertion.assertion_type,
        assertion.modality,
        assertion.polarity,
        str(assertion.event_id or ""),
        "|".join(sorted(str(x) for x in (assertion.source_evidence_ids or []))),
    )


def event_exact_key(event: CkbEvent) -> tuple[str, ...]:
    provenance = event.provenance_json or {}
    normalized_identity_key = str(provenance.get("normalized_identity_key") or "")
    return (
        str(event.case_id),
        _normalize_key_text(event.event_type),
        _normalize_key_text(event.title),
        _normalize_key_text(event.time_label),
        (event.time_start.isoformat() if event.time_start else ""),
        (event.time_end.isoformat() if event.time_end else ""),
        event.time_precision,
        normalized_identity_key,
    )


async def consolidate_case(
    session: AsyncSession,
    *,
    case_id: uuid.UUID,
    build_id: uuid.UUID | None,
) -> ConsolidationSummary:
    """Deterministically detect exact duplicates/conflicts.

    No auto-merge beyond exact-key. No destructive updates. Creates questions and
    append-only identity decisions for review/audit.
    """

    existing_questions = {
        str(row)
        for row in (
            await session.execute(select(CkbQuestion.id).where(CkbQuestion.case_id == case_id))
        )
        .scalars()
        .all()
    }

    questions_created = 0
    decisions_created = 0

    assertions = (
        (await session.execute(select(CkbAssertion).where(CkbAssertion.case_id == case_id)))
        .scalars()
        .all()
    )
    by_assertion_key: dict[tuple[str, ...], list[CkbAssertion]] = {}
    for assertion in assertions:
        by_assertion_key.setdefault(assertion_exact_key(assertion), []).append(assertion)

    duplicate_assertion_groups = 0
    for key, group in by_assertion_key.items():
        if len(group) < 2:
            continue
        duplicate_assertion_groups += 1
        qid = _stable_question_id(case_id, "normalization_needed", "assertion_dup:" + "|".join(key))
        if str(qid) not in existing_questions:
            session.add(
                CkbQuestion(
                    id=qid,
                    case_id=case_id,
                    build_id=build_id,
                    question_type="normalization_needed",
                    status=CkbQuestionStatus.OPEN.value,
                    priority="medium",
                    question_text=(
                        "Exact duplicate assertions detected; keep append-only and review dedup."
                    ),
                    related_assertion_ids=[str(item.id) for item in group],
                    related_event_ids=[],
                    related_source_span_ids=[],
                    blocking_reason="publish_blocked_duplicate_assertions_need_review",
                    recommended_action=(
                        "Review duplicates; do not auto-merge beyond deterministic policy."
                    ),
                    resolved_at=None,
                )
            )
            existing_questions.add(str(qid))
            questions_created += 1

    events = (
        (await session.execute(select(CkbEvent).where(CkbEvent.case_id == case_id))).scalars().all()
    )
    by_event_key: dict[tuple[str, ...], list[CkbEvent]] = {}
    for event in events:
        by_event_key.setdefault(event_exact_key(event), []).append(event)

    duplicate_event_groups = 0
    for event_key, event_group in by_event_key.items():
        if len(event_group) < 2:
            continue
        duplicate_event_groups += 1
        left = event_group[0]
        right = event_group[1]
        decision_key = "event_exact_dup:" + "|".join(event_key)
        existing_decision = (
            await session.execute(
                select(CkbEventIdentityDecision).where(
                    CkbEventIdentityDecision.case_id == case_id,
                    CkbEventIdentityDecision.reason == decision_key,
                )
            )
        ).scalar_one_or_none()
        if existing_decision is None:
            session.add(
                CkbEventIdentityDecision(
                    case_id=case_id,
                    left_event_mention_id=None,
                    right_event_mention_id=None,
                    left_event_id=left.id,
                    right_event_id=right.id,
                    decision="exact_key_duplicate_candidate",
                    reason=decision_key,
                    decided_by="system",
                    decided_at=datetime.now(UTC),
                    provenance_json={"policy": "exact_key_only", "group_size": len(event_group)},
                )
            )
            decisions_created += 1

        qid = _stable_question_id(case_id, "identity_unresolved", decision_key)
        if str(qid) not in existing_questions:
            session.add(
                CkbQuestion(
                    id=qid,
                    case_id=case_id,
                    build_id=build_id,
                    question_type="identity_unresolved",
                    status=CkbQuestionStatus.OPEN.value,
                    priority="high",
                    question_text=(
                        "Exact-key duplicate events detected; merge requires explicit "
                        "deterministic policy approval."
                    ),
                    related_assertion_ids=[],
                    related_event_ids=[str(item.id) for item in event_group],
                    related_source_span_ids=[],
                    blocking_reason="publish_blocked_event_identity_unresolved",
                    recommended_action=(
                        "Review exact-key duplicate events; do not auto-merge beyond "
                        "approved policy."
                    ),
                    resolved_at=None,
                )
            )
            existing_questions.add(str(qid))
            questions_created += 1

    mentions = (
        (await session.execute(select(CkbEventMention).where(CkbEventMention.case_id == case_id)))
        .scalars()
        .all()
    )
    for mention in mentions:
        if mention.event_id is not None and mention.source_span_id is not None:
            continue
        qid = _stable_question_id(case_id, "identity_unresolved", f"mention:{mention.id}")
        if str(qid) not in existing_questions:
            session.add(
                CkbQuestion(
                    id=qid,
                    case_id=case_id,
                    build_id=build_id,
                    question_type="identity_unresolved",
                    status=CkbQuestionStatus.OPEN.value,
                    priority="medium",
                    question_text=(
                        f"Event mention {mention.id} lacks complete provenance/identity linkage."
                    ),
                    related_assertion_ids=[str(mention.assertion_id)]
                    if mention.assertion_id
                    else [],
                    related_event_ids=[str(mention.event_id)] if mention.event_id else [],
                    related_source_span_ids=[str(mention.source_span_id)]
                    if mention.source_span_id
                    else [],
                    blocking_reason="publish_blocked_incomplete_event_identity",
                    recommended_action="Complete anchor/event linkage before publish.",
                    resolved_at=None,
                )
            )
            existing_questions.add(str(qid))
            questions_created += 1

    await session.flush()
    return ConsolidationSummary(
        duplicate_assertion_groups=duplicate_assertion_groups,
        duplicate_event_groups=duplicate_event_groups,
        questions_created=questions_created,
        identity_decisions_created=decisions_created,
    )




