from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.models import ckb as ckb_models  # noqa: F401
from app.models.ckb import (
    CkbAssertion,
    CkbContradiction,
    CkbEvent,
    CkbEventIdentityDecision,
    CkbEventMention,
    CkbQuestion,
    CkbSourceSpan,
)
from app.models.entities import Base, Case
from app.services.ckb.consolidator import (
    ConsolidationSummary,
    assertion_exact_key,
    consolidate_case,
    event_exact_key,
)
from app.services.ckb.gap_resolver import GapSummary, resolve_gaps_for_build


@pytest_asyncio.fixture
async def session_factory(tmp_path: Path) -> Any:
    db_path = tmp_path / "ckb_gap_resolver_consolidator_test.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        yield factory
    finally:
        await engine.dispose()


async def _make_case(session: AsyncSession, *, suffix: str = "1") -> Case:
    case = Case(case_number=f"GC-{suffix}", court_name="Court", case_type="civil", category="test")
    session.add(case)
    await session.flush()
    return case


def _span(
    *,
    case_id: uuid.UUID,
    span_id: uuid.UUID | None = None,
    validation_status: str = "unverified",
    quote: str = "quote",
) -> CkbSourceSpan:
    return CkbSourceSpan(
        id=span_id or uuid.uuid4(),
        case_id=case_id,
        document_id=uuid.uuid4(),
        document_version_id=uuid.uuid4(),
        canonical_text_version="v1",
        quote_exact=quote,
        quote_normalized=quote.lower(),
        quote_sha256="a" * 64,
        validation_status=validation_status,
    )


def _assertion(
    *,
    case_id: uuid.UUID,
    assertion_id: uuid.UUID | None = None,
    subject: str = "subject",
    predicate: str = "owes",
    obj: str | None = "sum",
    evidence_ids: list[str] | None = None,
) -> CkbAssertion:
    from datetime import UTC, datetime

    return CkbAssertion(
        id=assertion_id or uuid.uuid4(),
        case_id=case_id,
        subject=subject,
        predicate=predicate,
        object=obj,
        assertion_type="fact",
        source_evidence_ids=evidence_ids if evidence_ids is not None else [],
        recorded_at=datetime.now(UTC),
    )


def _event(
    *,
    case_id: uuid.UUID,
    event_id: uuid.UUID | None = None,
    title: str = "Event",
    event_type: str = "payment",
    provenance: dict[str, Any] | None = None,
    time_label: str | None = "",
) -> CkbEvent:
    return CkbEvent(
        id=event_id or uuid.uuid4(),
        case_id=case_id,
        title=title,
        event_type=event_type,
        time_label=time_label,
        provenance_json=provenance or {},
    )


def _mention(
    *,
    case_id: uuid.UUID,
    mention_id: uuid.UUID | None = None,
    source_span_id: uuid.UUID | None = None,
    event_id: uuid.UUID | None = None,
    assertion_id: uuid.UUID | None = None,
) -> CkbEventMention:
    return CkbEventMention(
        id=mention_id or uuid.uuid4(),
        case_id=case_id,
        source_span_id=source_span_id,
        event_id=event_id,
        assertion_id=assertion_id,
    )


def _contradiction(
    *,
    case_id: uuid.UUID,
    contradiction_id: uuid.UUID | None = None,
    resolution_status: str = "open",
    left_assertion_id: uuid.UUID | None = None,
    right_assertion_id: uuid.UUID | None = None,
) -> CkbContradiction:
    return CkbContradiction(
        id=contradiction_id or uuid.uuid4(),
        case_id=case_id,
        contradiction_type="direct_conflict",
        resolution_status=resolution_status,
        left_assertion_id=left_assertion_id,
        right_assertion_id=right_assertion_id,
    )


# ---------------------------------------------------------------------------
# gap_resolver
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_resolve_gaps_empty_input_returns_empty_summary(session_factory: Any) -> None:
    async with session_factory() as session:
        case = await _make_case(session, suffix="empty")
        await session.commit()
        case_id = case.id

    async with session_factory() as session:
        result = await resolve_gaps_for_build(session, case_id=case_id, build_id=None)
        await session.commit()

    assert isinstance(result, GapSummary)
    assert result.created == 0
    assert result.existing == 0
    assert result.question_ids == []


@pytest.mark.asyncio
async def test_resolve_gaps_one_blocking_unverified_span(session_factory: Any) -> None:
    async with session_factory() as session:
        case = await _make_case(session, suffix="one-span")
        span = _span(case_id=case.id, validation_status="unverified")
        session.add(span)
        await session.commit()
        case_id = case.id
        span_id = span.id

    async with session_factory() as session:
        result = await resolve_gaps_for_build(session, case_id=case_id, build_id=None)
        await session.commit()

    assert result.created == 1
    assert len(result.question_ids) == 1

    async with session_factory() as session:
        questions = list(
            (await session.execute(select(CkbQuestion).where(CkbQuestion.case_id == case_id)))
            .scalars()
            .all()
        )
    assert len(questions) == 1
    q = questions[0]
    assert q.status == "open"
    assert q.question_type == "missing_evidence"
    assert q.blocking_reason == "publish_blocked_unverified_source_anchor"
    assert q.related_source_span_ids == [str(span_id)]
    assert q.resolved_at is None


@pytest.mark.asyncio
async def test_resolve_gaps_multiple_gaps_deterministic_order(session_factory: Any) -> None:
    # ??????? ?? ????: spans -> mentions -> contradictions -> assertions.
    async with session_factory() as session:
        case = await _make_case(session, suffix="multi")
        span = _span(case_id=case.id, validation_status="ambiguous")
        mention = _mention(case_id=case.id, source_span_id=None)
        left = _assertion(case_id=case.id, subject="l", predicate="p", evidence_ids=["e1"])
        right = _assertion(case_id=case.id, subject="r", predicate="p", evidence_ids=["e2"])
        contradiction = _contradiction(
            case_id=case.id,
            resolution_status="open",
            left_assertion_id=left.id,
            right_assertion_id=right.id,
        )
        assertion_no_evidence = _assertion(case_id=case.id, subject="noev", predicate="p", evidence_ids=[])
        session.add_all([span, mention, left, right, contradiction, assertion_no_evidence])
        await session.commit()
        case_id = case.id

    async with session_factory() as session:
        result = await resolve_gaps_for_build(session, case_id=case_id, build_id=None)
        await session.commit()

    assert result.created == 4
    assert len(result.question_ids) == 4
    assert len(set(result.question_ids)) == 4

    async with session_factory() as session:
        questions = list(
            (await session.execute(select(CkbQuestion).where(CkbQuestion.case_id == case_id)))
            .scalars()
            .all()
        )
    by_id = {q.id: q for q in questions}
    ordered = [by_id[qid] for qid in result.question_ids]
    assert [q.question_type for q in ordered] == [
        "ambiguous_anchor",  # span (ambiguous)
        "source_missing",  # mention without anchor
        "conflict_unresolved",  # contradiction
        "missing_evidence",  # assertion without evidence
    ]
    assert all(q.blocking_reason for q in ordered)
    assert all(q.status == "open" for q in ordered)


@pytest.mark.asyncio
async def test_resolve_gaps_dedup_same_key_on_repeat(session_factory: Any) -> None:
    async with session_factory() as session:
        case = await _make_case(session, suffix="dedup")
        session.add(_span(case_id=case.id, validation_status="invalid"))
        await session.commit()
        case_id = case.id

    async with session_factory() as session:
        first = await resolve_gaps_for_build(session, case_id=case_id, build_id=None)
        await session.commit()
    async with session_factory() as session:
        second = await resolve_gaps_for_build(session, case_id=case_id, build_id=None)
        await session.commit()

    assert first.created == 1
    assert second.created == 0
    assert second.question_ids == []
    assert second.existing == 1

    async with session_factory() as session:
        questions = list(
            (await session.execute(select(CkbQuestion).where(CkbQuestion.case_id == case_id)))
            .scalars()
            .all()
        )
    assert len(questions) == 1


@pytest.mark.asyncio
async def test_resolve_gaps_different_span_ids_are_not_deduped(session_factory: Any) -> None:
    # ???? ???????? span.id: ??? ?????? ?????????? span -> ??? ??????? (??? ??????).
    async with session_factory() as session:
        case = await _make_case(session, suffix="two-spans")
        session.add(_span(case_id=case.id, validation_status="unverified", quote="a"))
        session.add(_span(case_id=case.id, validation_status="unverified", quote="b"))
        await session.commit()
        case_id = case.id

    async with session_factory() as session:
        result = await resolve_gaps_for_build(session, case_id=case_id, build_id=None)
        await session.commit()

    assert result.created == 2
    assert len(set(result.question_ids)) == 2


@pytest.mark.asyncio
async def test_resolve_gaps_missing_required_fields_fact(session_factory: Any) -> None:
    # ???? ?????????: ?????????? evidence ?????????? ??? blocking gap, ? ?? ?????.
    # - assertion.source_evidence_ids == [] -> ????????? blocking question.
    # - assertion.source_evidence_ids is None -> ????? blocking question (bool(None) == False).
    # - mention ??? source_span_id ? ??? event_id -> ?????? ?????????, related_event_ids ????.
    async with session_factory() as session:
        case = await _make_case(session, suffix="missing-fields")
        session.add(_assertion(case_id=case.id, subject="empty", predicate="p", evidence_ids=[]))
        session.add(_assertion(case_id=case.id, subject="none", predicate="p", evidence_ids=None))
        session.add(_mention(case_id=case.id, source_span_id=None, event_id=None))
        await session.commit()
        case_id = case.id

    async with session_factory() as session:
        result = await resolve_gaps_for_build(session, case_id=case_id, build_id=None)
        await session.commit()

    assert result.created == 3
    async with session_factory() as session:
        questions = list(
            (await session.execute(select(CkbQuestion).where(CkbQuestion.case_id == case_id)))
            .scalars()
            .all()
        )
    by_type: dict[str, list[CkbQuestion]] = {}
    for q in questions:
        by_type.setdefault(q.question_type, []).append(q)
    assert len(by_type.get("missing_evidence", [])) == 2
    mention_questions = by_type.get("source_missing", [])
    assert len(mention_questions) == 1
    assert mention_questions[0].related_event_ids == []
    assert all(q.blocking_reason for q in questions)


@pytest.mark.asyncio
async def test_resolve_gaps_blocking_semantics_not_lost(session_factory: Any) -> None:
    # Verified span ?? ?????????? gap; ?????????? span ???????? blocking.
    async with session_factory() as session:
        case = await _make_case(session, suffix="blocking")
        session.add(_span(case_id=case.id, validation_status="verified", quote="ok"))
        session.add(_span(case_id=case.id, validation_status="stale", quote="stale"))
        await session.commit()
        case_id = case.id

    async with session_factory() as session:
        result = await resolve_gaps_for_build(session, case_id=case_id, build_id=None)
        await session.commit()

    assert result.created == 1
    async with session_factory() as session:
        questions = list(
            (await session.execute(select(CkbQuestion).where(CkbQuestion.case_id == case_id)))
            .scalars()
            .all()
        )
    assert len(questions) == 1
    q = questions[0]
    assert q.blocking_reason == "publish_blocked_unverified_source_anchor"
    assert q.status == "open"
    # ?? ?????????????: blocking_reason ????????, priority high.
    assert q.priority == "high"


@pytest.mark.asyncio
async def test_resolve_gaps_resolved_contradiction_not_blocking(session_factory: Any) -> None:
    async with session_factory() as session:
        case = await _make_case(session, suffix="resolved-contr")
        session.add(_contradiction(case_id=case.id, resolution_status="resolved"))
        session.add(_contradiction(case_id=case.id, resolution_status="open"))
        await session.commit()
        case_id = case.id

    async with session_factory() as session:
        result = await resolve_gaps_for_build(session, case_id=case_id, build_id=None)
        await session.commit()

    assert result.created == 1
    async with session_factory() as session:
        questions = list(
            (await session.execute(select(CkbQuestion).where(CkbQuestion.case_id == case_id)))
            .scalars()
            .all()
        )
    assert len(questions) == 1
    assert questions[0].question_type == "conflict_unresolved"
    assert questions[0].priority == "critical"
    assert questions[0].blocking_reason == "publish_blocked_unresolved_conflict"


# ---------------------------------------------------------------------------
# consolidator
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_consolidate_case_empty_input(session_factory: Any) -> None:
    async with session_factory() as session:
        case = await _make_case(session, suffix="c-empty")
        await session.commit()
        case_id = case.id

    async with session_factory() as session:
        result = await consolidate_case(session, case_id=case_id, build_id=None)
        await session.commit()

    assert isinstance(result, ConsolidationSummary)
    assert result.duplicate_assertion_groups == 0
    assert result.duplicate_event_groups == 0
    assert result.questions_created == 0
    assert result.identity_decisions_created == 0


@pytest.mark.asyncio
async def test_consolidate_duplicate_assertions_create_question_no_data_loss(
    session_factory: Any,
) -> None:
    async with session_factory() as session:
        case = await _make_case(session, suffix="c-assert-dup")
        a1 = _assertion(case_id=case.id, subject="S", predicate="P", obj="O", evidence_ids=["e1"])
        a2 = _assertion(case_id=case.id, subject="S", predicate="P", obj="O", evidence_ids=["e1"])
        session.add_all([a1, a2])
        await session.commit()
        case_id = case.id
        a1_id, a2_id = a1.id, a2.id

    async with session_factory() as session:
        result = await consolidate_case(session, case_id=case_id, build_id=None)
        await session.commit()

    assert result.duplicate_assertion_groups == 1
    assert result.questions_created == 1

    async with session_factory() as session:
        assertions = list(
            (await session.execute(select(CkbAssertion).where(CkbAssertion.case_id == case_id)))
            .scalars()
            .all()
        )
        questions = list(
            (await session.execute(select(CkbQuestion).where(CkbQuestion.case_id == case_id)))
            .scalars()
            .all()
        )
    # ?????? ?? ????????: ??? assertion ????????.
    assert {a.id for a in assertions} == {a1_id, a2_id}
    assert len(questions) == 1
    q = questions[0]
    assert q.question_type == "normalization_needed"
    assert q.blocking_reason == "publish_blocked_duplicate_assertions_need_review"
    assert set(q.related_assertion_ids) == {str(a1_id), str(a2_id)}
    assert q.status == "open"


@pytest.mark.asyncio
async def test_consolidate_different_assertion_keys_both_remain(session_factory: Any) -> None:
    async with session_factory() as session:
        case = await _make_case(session, suffix="c-assert-diff")
        session.add(_assertion(case_id=case.id, subject="S1", predicate="P", obj="O", evidence_ids=["e1"]))
        session.add(_assertion(case_id=case.id, subject="S2", predicate="P", obj="O", evidence_ids=["e1"]))
        await session.commit()
        case_id = case.id

    async with session_factory() as session:
        result = await consolidate_case(session, case_id=case_id, build_id=None)
        await session.commit()

    assert result.duplicate_assertion_groups == 0
    assert result.questions_created == 0
    async with session_factory() as session:
        assertions = list(
            (await session.execute(select(CkbAssertion).where(CkbAssertion.case_id == case_id)))
            .scalars()
            .all()
        )
    assert len(assertions) == 2


@pytest.mark.asyncio
async def test_consolidate_conflict_payload_not_silently_merged(session_factory: Any) -> None:
    # ????: ?????? payload => ?????? exact-key => ?? ???????????? ? ?? ????????.
    async with session_factory() as session:
        case = await _make_case(session, suffix="c-conflict")
        # ?????????? subject/predicate, ?? ?????? object ? ??? ?? exact-key ?????.
        session.add(_assertion(case_id=case.id, subject="S", predicate="P", obj="100", evidence_ids=["e1"]))
        session.add(_assertion(case_id=case.id, subject="S", predicate="P", obj="200", evidence_ids=["e1"]))
        await session.commit()
        case_id = case.id

    async with session_factory() as session:
        result = await consolidate_case(session, case_id=case_id, build_id=None)
        await session.commit()

    assert result.duplicate_assertion_groups == 0
    async with session_factory() as session:
        assertions = list(
            (await session.execute(select(CkbAssertion).where(CkbAssertion.case_id == case_id)))
            .scalars()
            .all()
        )
        questions = list(
            (await session.execute(select(CkbQuestion).where(CkbQuestion.case_id == case_id)))
            .scalars()
            .all()
        )
    assert len(assertions) == 2
    # ???????? payload ?? ?????????? ??? exact duplicate; ?????? normalization_needed ?? ?????????.
    assert not any(q.question_type == "normalization_needed" for q in questions)


@pytest.mark.asyncio
async def test_consolidate_duplicate_events_create_decision_and_question(
    session_factory: Any,
) -> None:
    async with session_factory() as session:
        case = await _make_case(session, suffix="c-event-dup")
        e1 = _event(case_id=case.id, title="Payment", event_type="payment", provenance={"normalized_identity_key": "k1"})
        e2 = _event(case_id=case.id, title="Payment", event_type="payment", provenance={"normalized_identity_key": "k1"})
        session.add_all([e1, e2])
        await session.commit()
        case_id = case.id
        e1_id, e2_id = e1.id, e2.id

    async with session_factory() as session:
        result = await consolidate_case(session, case_id=case_id, build_id=None)
        await session.commit()

    assert result.duplicate_event_groups == 1
    assert result.identity_decisions_created == 1
    assert result.questions_created == 1

    async with session_factory() as session:
        events = list(
            (await session.execute(select(CkbEvent).where(CkbEvent.case_id == case_id))).scalars().all()
        )
        decisions = list(
            (
                await session.execute(
                    select(CkbEventIdentityDecision).where(CkbEventIdentityDecision.case_id == case_id)
                )
            )
            .scalars()
            .all()
        )
        questions = list(
            (await session.execute(select(CkbQuestion).where(CkbQuestion.case_id == case_id)))
            .scalars()
            .all()
        )

    assert {e.id for e in events} == {e1_id, e2_id}
    assert len(decisions) == 1
    d = decisions[0]
    assert d.decision == "exact_key_duplicate_candidate"
    assert d.decided_by == "system"
    assert {str(d.left_event_id), str(d.right_event_id)} == {str(e1_id), str(e2_id)}
    assert len(questions) == 1
    q = questions[0]
    assert q.question_type == "identity_unresolved"
    assert q.blocking_reason == "publish_blocked_event_identity_unresolved"
    assert set(q.related_event_ids) == {str(e1_id), str(e2_id)}


@pytest.mark.asyncio
async def test_consolidate_repeat_is_idempotent_no_duplicate_questions(session_factory: Any) -> None:
    async with session_factory() as session:
        case = await _make_case(session, suffix="c-idem")
        session.add(_assertion(case_id=case.id, subject="S", predicate="P", obj="O", evidence_ids=["e1"]))
        session.add(_assertion(case_id=case.id, subject="S", predicate="P", obj="O", evidence_ids=["e1"]))
        session.add(_event(case_id=case.id, title="E", event_type="t", provenance={"normalized_identity_key": "x"}))
        session.add(_event(case_id=case.id, title="E", event_type="t", provenance={"normalized_identity_key": "x"}))
        await session.commit()
        case_id = case.id

    async with session_factory() as session:
        first = await consolidate_case(session, case_id=case_id, build_id=None)
        await session.commit()
    async with session_factory() as session:
        second = await consolidate_case(session, case_id=case_id, build_id=None)
        await session.commit()

    assert first.questions_created == 2
    assert first.identity_decisions_created == 1
    assert second.questions_created == 0
    assert second.identity_decisions_created == 0

    async with session_factory() as session:
        questions = list(
            (await session.execute(select(CkbQuestion).where(CkbQuestion.case_id == case_id)))
            .scalars()
            .all()
        )
        decisions = list(
            (
                await session.execute(
                    select(CkbEventIdentityDecision).where(CkbEventIdentityDecision.case_id == case_id)
                )
            )
            .scalars()
            .all()
        )
    assert len(questions) == 2
    assert len(decisions) == 1


@pytest.mark.asyncio
async def test_consolidate_exact_key_functions_stable() -> None:
    case_id = uuid.uuid4()
    a = _assertion(case_id=case_id, subject=" S ", predicate=" P ", obj=" O ", evidence_ids=["b", "a"])
    b = _assertion(case_id=case_id, subject="S", predicate="P", obj="O", evidence_ids=["a", "b"])
    assert assertion_exact_key(a) == assertion_exact_key(b)

    e1 = _event(case_id=case_id, title=" T ", event_type=" E ", time_label="", provenance={"normalized_identity_key": "k"})
    e2 = _event(case_id=case_id, title="T", event_type="E", time_label="", provenance={"normalized_identity_key": "k"})
    assert event_exact_key(e1) == event_exact_key(e2)


@pytest.mark.asyncio
async def test_consolidate_event_time_label_none_does_not_crash(session_factory: Any) -> None:
    # Регрессия: time_label nullable в реальных данных; None должен трактоваться как "".
    case_id = uuid.uuid4()
    e_none = _event(
        case_id=case_id,
        title="T",
        event_type="E",
        time_label=None,
        provenance={"normalized_identity_key": "k"},
    )
    e_empty = _event(
        case_id=case_id,
        title="T",
        event_type="E",
        time_label="",
        provenance={"normalized_identity_key": "k"},
    )
    assert event_exact_key(e_none) == event_exact_key(e_empty)
    # event_date в CkbEvent нет (есть time_start/time_end, они уже optional и обрабатываются).

    async with session_factory() as session:
        case = await _make_case(session, suffix="c-none-time")
        session.add(
            _event(
                case_id=case.id,
                title="Event",
                event_type="payment",
                time_label=None,
                provenance={},
            )
        )
        await session.commit()
        db_case_id = case.id

    async with session_factory() as session:
        result = await consolidate_case(session, case_id=db_case_id, build_id=None)
        await session.commit()

    assert isinstance(result, ConsolidationSummary)
    assert result.duplicate_event_groups == 0
    assert result.questions_created == 0
    assert result.identity_decisions_created == 0


@pytest.mark.asyncio
async def test_consolidate_incomplete_mention_creates_question(session_factory: Any) -> None:
    async with session_factory() as session:
        case = await _make_case(session, suffix="c-mention")
        # event_id ????, ?? source_span_id ??????????? -> ???????? ??????.
        session.add(_mention(case_id=case.id, source_span_id=None, event_id=uuid.uuid4()))
        await session.commit()
        case_id = case.id

    async with session_factory() as session:
        result = await consolidate_case(session, case_id=case_id, build_id=None)
        await session.commit()

    assert result.questions_created == 1
    async with session_factory() as session:
        q = (
            (await session.execute(select(CkbQuestion).where(CkbQuestion.case_id == case_id)))
            .scalars()
            .one()
        )
    assert q.question_type == "identity_unresolved"
    assert q.blocking_reason == "publish_blocked_incomplete_event_identity"


# ---------------------------------------------------------------------------
# production safety / non-production contract
# ---------------------------------------------------------------------------


def test_gap_and_consolidation_summaries_have_no_production_eligible_flag() -> None:
    gap = GapSummary(created=0, existing=0, question_ids=[])
    cons = ConsolidationSummary(
        duplicate_assertion_groups=0,
        duplicate_event_groups=0,
        questions_created=0,
        identity_decisions_created=0,
    )
    assert not hasattr(gap, "production_eligible")
    assert not hasattr(cons, "production_eligible")
    # ????? ????????: ?? ???? ???? ?? ?????????? ??? production-????.
    gap_fields = set(gap.__dataclass_fields__)
    cons_fields = set(cons.__dataclass_fields__)
    assert "production_eligible" not in gap_fields
    assert "production_eligible" not in cons_fields
