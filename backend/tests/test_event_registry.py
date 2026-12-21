"""Tests for Event Registry service (Phase 3 / D2)."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import date
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.config import Settings
from app.db.session import create_all, create_engine_and_session, drop_all

# Event models may be created by a parallel Phase 3 agent.
entities = pytest.importorskip("app.models.entities")
Case = entities.Case
CaseEvidenceSpan = entities.CaseEvidenceSpan
CaseEvent = getattr(entities, "CaseEvent", None)
CaseEventMention = getattr(entities, "CaseEventMention", None)
CaseEventIdentityDecision = getattr(entities, "CaseEventIdentityDecision", None)
CaseEventMergeLog = getattr(entities, "CaseEventMergeLog", None)

if any(x is None for x in (CaseEvent, CaseEventMention, CaseEventIdentityDecision, CaseEventMergeLog)):
    pytest.skip("Event registry models are not ready yet", allow_module_level=True)

from app.services.event_registry import (  # noqa: E402
    EventMentionInput,
    add_mention,
    link_mention_to_event,
    merge_events,
    split_event,
)


def _settings_for(url: str) -> Settings:
    return Settings(database_url=url)


@pytest_asyncio.fixture
async def engine(tmp_path: Path) -> AsyncIterator[AsyncEngine]:
    db_file = tmp_path / "event_registry.db"
    url = f"sqlite+aiosqlite:///{db_file.as_posix()}"
    manager = create_engine_and_session(_settings_for(url))
    eng, _ = await manager.__aenter__()
    await create_all(eng)
    try:
        yield eng
    finally:
        await drop_all(eng)
        await manager.__aexit__(None, None, None)


@pytest_asyncio.fixture
async def session(engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as sess:
        yield sess
        await sess.rollback()


async def _make_case(session: AsyncSession, *, number: str = "CASE-1") -> Case:
    case = Case(case_number=number, court_name="Суд", case_type="civil")
    session.add(case)
    await session.flush()
    return case


async def _make_span(session: AsyncSession, *, case_id: uuid.UUID, quote: str = "цитата") -> CaseEvidenceSpan:
    span = CaseEvidenceSpan(case_id=case_id, quote=quote, source_ref="doc.txt")
    session.add(span)
    await session.flush()
    return span


def _mention_input(
    *,
    event_type: str = "payment_made",
    evidence_span_id: uuid.UUID | None = None,
    document_id: uuid.UUID | None = None,
    action_date: date | None = date(2026, 1, 10),
    amount_minor_units: int | None = 10000,
    actor_text: str | None = "Истец",
    source_ref: str = "л.д. 5",
    quote_text: str = "Оплата произведена",
) -> EventMentionInput:
    return EventMentionInput(
        event_type=event_type,
        mention_text=f"{event_type} {action_date}",
        quote_text=quote_text,
        document_id=document_id,
        evidence_span_id=evidence_span_id,
        source_ref=source_ref,
        factual_action_date=action_date,
        amount_minor_units=amount_minor_units,
        currency="RUB" if amount_minor_units is not None else None,
        actor_text=actor_text,
        extraction_method="test",
    )


class TestEventRegistryAddMention:
    async def test_mention_without_provenance_goes_to_review(self, session: AsyncSession) -> None:
        case = await _make_case(session)
        mention = EventMentionInput(
            event_type="payment_made",
            mention_text="Платёж без источника",
            factual_action_date=date(2026, 1, 10),
            amount_minor_units=10000,
            actor_text="Истец",
            # no evidence_span_id/document_id/quote/ref anchor
            source_ref="",
            quote_text="",
        )

        result = await add_mention(session, case_id=case.id, mention=mention)
        await session.commit()

        assert result.event is None
        assert result.linked is False
        assert result.mention.status == "needs_review"
        assert result.decision.decision == "REVIEW"
        assert "provenance_anchor" in result.decision.missing_fields

        events_count = await session.scalar(
            select(func.count()).select_from(CaseEvent).where(CaseEvent.case_id == case.id)
        )
        assert events_count == 0

        decisions = list(
            (
                await session.execute(
                    select(CaseEventIdentityDecision).where(
                        CaseEventIdentityDecision.case_id == case.id
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(decisions) == 1
        assert decisions[0].decision == "REVIEW"

    async def test_exact_event_link_auto_merges(self, session: AsyncSession) -> None:
        case = await _make_case(session)
        span1 = await _make_span(session, case_id=case.id, quote="платёж 1")
        span2 = await _make_span(session, case_id=case.id, quote="платёж 2")

        first = await add_mention(
            session,
            case_id=case.id,
            mention=_mention_input(evidence_span_id=span1.id, actor_text="Истец Иванов"),
        )
        assert first.event is not None
        assert first.created_event is True
        assert first.mention.status == "linked"

        second = await add_mention(
            session,
            case_id=case.id,
            mention=_mention_input(
                evidence_span_id=span2.id,
                actor_text="Истец Иванов",
                quote_text="Оплата произведена повторно",
            ),
        )
        await session.commit()

        assert second.event is not None
        assert second.event.id == first.event.id
        assert second.created_event is False
        assert second.linked is True
        assert second.decision.decision == "AUTO_MERGE"
        assert second.mention.status == "linked"
        assert second.mention.event_id == first.event.id

        events = list(
            (await session.execute(select(CaseEvent).where(CaseEvent.case_id == case.id)))
            .scalars()
            .all()
        )
        mentions = list(
            (
                await session.execute(
                    select(CaseEventMention).where(CaseEventMention.case_id == case.id)
                )
            )
            .scalars()
            .all()
        )
        assert len(events) == 1
        assert len(mentions) == 2
        assert {m.event_id for m in mentions} == {first.event.id}

    async def test_conflicting_candidate_goes_to_review(self, session: AsyncSession) -> None:
        case = await _make_case(session)
        span1 = await _make_span(session, case_id=case.id, quote="платёж 100")
        span2 = await _make_span(session, case_id=case.id, quote="платёж 200")

        first = await add_mention(
            session,
            case_id=case.id,
            mention=_mention_input(evidence_span_id=span1.id, amount_minor_units=10000),
        )
        assert first.event is not None

        second = await add_mention(
            session,
            case_id=case.id,
            mention=_mention_input(
                evidence_span_id=span2.id,
                amount_minor_units=20000,  # same type/date/actor but different amount
                quote_text="Оплата другой суммы",
            ),
        )
        await session.commit()

        assert second.event is None
        assert second.linked is False
        assert second.mention.status in {"needs_review", "conflicted"}
        assert second.decision.decision in {"REVIEW", "NO_MERGE"}
        assert "AMOUNT_CONFLICT" in second.decision.blockers or second.decision.decision == "REVIEW"

        # original event must not be silently merged/confirmed
        refreshed = await session.get(CaseEvent, first.event.id)
        assert refreshed is not None
        assert refreshed.status in {"candidate", "conflicted", "needs_review"}


class TestEventRegistryLinkMergeSplit:
    async def test_manual_link_requires_provenance_and_is_idempotent(
        self, session: AsyncSession
    ) -> None:
        case = await _make_case(session)
        span = await _make_span(session, case_id=case.id, quote="основание")
        event = CaseEvent(
            case_id=case.id,
            event_type="payment_made",
            title="Платёж",
            normalized_summary="Платёж",
            status="candidate",
            primary_date=date(2026, 1, 10),
        )
        mention = CaseEventMention(
            case_id=case.id,
            event_type="payment_made",
            mention_text="Платёж",
            quote_text="Оплата",
            evidence_span_id=span.id,
            source_ref="л.д. 1",
            status="extracted",
            extraction_method="test",
            normalization_json={},
            raw_payload={},
        )
        session.add_all([event, mention])
        await session.flush()

        linked = await link_mention_to_event(
            session, case_id=case.id, mention_id=mention.id, event_id=event.id, reason="test"
        )
        linked2 = await link_mention_to_event(
            session, case_id=case.id, mention_id=mention.id, event_id=event.id, reason="test"
        )
        await session.commit()

        assert linked.id == linked2.id
        assert linked.event_id == event.id
        assert linked.status == "linked"

        decisions = list(
            (
                await session.execute(
                    select(CaseEventIdentityDecision).where(
                        CaseEventIdentityDecision.left_mention_id == mention.id
                    )
                )
            )
            .scalars()
            .all()
        )
        # one real link + no-op second call
        assert len(decisions) == 1
        assert decisions[0].decision == "MERGE_MANUAL"

    async def test_link_rejects_cross_case(self, session: AsyncSession) -> None:
        case1 = await _make_case(session, number="A-1")
        case2 = await _make_case(session, number="A-2")
        span = await _make_span(session, case_id=case1.id, quote="основание")
        mention = CaseEventMention(
            case_id=case1.id,
            event_type="payment_made",
            mention_text="Платёж",
            quote_text="Оплата",
            evidence_span_id=span.id,
            status="extracted",
            extraction_method="test",
            normalization_json={},
            raw_payload={},
        )
        event_other = CaseEvent(
            case_id=case2.id,
            event_type="payment_made",
            title="Чужой",
            normalized_summary="Чужой",
            status="candidate",
        )
        session.add_all([mention, event_other])
        await session.flush()

        with pytest.raises(ValueError, match="cross-case|does not belong to case"):
            await link_mention_to_event(
                session, case_id=case1.id, mention_id=mention.id, event_id=event_other.id
            )

    async def test_merge_events_moves_mentions_and_writes_audit(self, session: AsyncSession) -> None:
        case = await _make_case(session)
        span1 = await _make_span(session, case_id=case.id, quote="q1")
        span2 = await _make_span(session, case_id=case.id, quote="q2")
        source = CaseEvent(case_id=case.id, event_type="payment_made", title="src", normalized_summary="s", status="candidate")
        target = CaseEvent(case_id=case.id, event_type="payment_made", title="tgt", normalized_summary="t", status="candidate")
        m1 = CaseEventMention(case_id=case.id, event_type="payment_made", mention_text="m1", quote_text="q1", evidence_span_id=span1.id, status="linked", extraction_method="test", normalization_json={}, raw_payload={})
        m2 = CaseEventMention(case_id=case.id, event_type="payment_made", mention_text="m2", quote_text="q2", evidence_span_id=span2.id, status="linked", extraction_method="test", normalization_json={}, raw_payload={})
        session.add_all([source, target, m1, m2])
        await session.flush()
        m1.event_id = source.id
        m2.event_id = source.id
        await session.flush()

        merged_target = await merge_events(
            session,
            case_id=case.id,
            source_event_id=source.id,
            target_event_id=target.id,
            actor="tester",
            reason="duplicate",
        )
        await session.commit()

        assert merged_target.id == target.id
        refreshed_source = await session.get(CaseEvent, source.id)
        assert refreshed_source is not None
        assert refreshed_source.status == "merged"
        assert refreshed_source.merged_into_event_id == target.id

        mentions = list(
            (
                await session.execute(
                    select(CaseEventMention)
                    .where(CaseEventMention.case_id == case.id)
                    .order_by(CaseEventMention.created_at.asc())
                )
            )
            .scalars()
            .all()
        )
        assert all(m.event_id == target.id for m in mentions)
        assert all(m.status == "linked" for m in mentions)

        logs = list(
            (
                await session.execute(
                    select(CaseEventMergeLog).where(CaseEventMergeLog.case_id == case.id)
                )
            )
            .scalars()
            .all()
        )
        assert len(logs) == 1
        assert logs[0].action == "merge"
        assert logs[0].target_event_id == target.id
        assert str(source.id) in [str(x) for x in (logs[0].source_event_ids or [])]

        decisions = list(
            (
                await session.execute(
                    select(CaseEventIdentityDecision).where(
                        CaseEventIdentityDecision.case_id == case.id,
                        CaseEventIdentityDecision.decision == "MERGE_MANUAL",
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(decisions) == 1

    async def test_merge_is_idempotent(self, session: AsyncSession) -> None:
        case = await _make_case(session)
        span = await _make_span(session, case_id=case.id, quote="q")
        source = CaseEvent(case_id=case.id, event_type="payment_made", title="src", normalized_summary="s", status="candidate")
        target = CaseEvent(case_id=case.id, event_type="payment_made", title="tgt", normalized_summary="t", status="candidate")
        mention = CaseEventMention(case_id=case.id, event_type="payment_made", mention_text="m", quote_text="q", evidence_span_id=span.id, status="linked", extraction_method="test", normalization_json={}, raw_payload={})
        session.add_all([source, target, mention])
        await session.flush()
        mention.event_id = source.id
        await session.flush()

        await merge_events(session, case_id=case.id, source_event_id=source.id, target_event_id=target.id)
        await merge_events(session, case_id=case.id, source_event_id=source.id, target_event_id=target.id)
        await session.commit()

        logs = list((await session.execute(select(CaseEventMergeLog).where(CaseEventMergeLog.case_id == case.id))).scalars().all())
        # second call returns early; one merge log
        assert len(logs) == 1

    async def test_split_event_creates_new_event_and_audit(self, session: AsyncSession) -> None:
        case = await _make_case(session)
        span1 = await _make_span(session, case_id=case.id, quote="q1")
        span2 = await _make_span(session, case_id=case.id, quote="q2")
        source = CaseEvent(
            case_id=case.id,
            event_type="payment_made",
            title="src",
            normalized_summary="source",
            status="confirmed",
            primary_date=date(2026, 1, 10),
        )
        m1 = CaseEventMention(case_id=case.id, event_type="payment_made", mention_text="m1", quote_text="q1", evidence_span_id=span1.id, status="linked", extraction_method="test", normalization_json={}, raw_payload={}, factual_action_date=date(2026, 1, 10))
        m2 = CaseEventMention(case_id=case.id, event_type="payment_made", mention_text="m2", quote_text="q2", evidence_span_id=span2.id, status="linked", extraction_method="test", normalization_json={}, raw_payload={}, factual_action_date=date(2026, 1, 10))
        session.add_all([source, m1, m2])
        await session.flush()
        m1.event_id = source.id
        m2.event_id = source.id
        await session.flush()

        new_event = await split_event(
            session,
            case_id=case.id,
            event_id=source.id,
            mention_ids=[m2.id],
            actor="tester",
            reason="different_fact",
        )
        await session.commit()

        assert new_event.id != source.id
        assert new_event.status == "candidate"
        assert new_event.review_required is True

        refreshed_source = await session.get(CaseEvent, source.id)
        refreshed_m1 = await session.get(CaseEventMention, m1.id)
        refreshed_m2 = await session.get(CaseEventMention, m2.id)
        assert refreshed_source is not None
        assert refreshed_source.review_required is True
        assert refreshed_source.status == "needs_review"  # confirmed -> needs_review
        assert refreshed_m1 is not None and refreshed_m1.event_id == source.id
        assert refreshed_m2 is not None and refreshed_m2.event_id == new_event.id

        logs = list((await session.execute(select(CaseEventMergeLog).where(CaseEventMergeLog.case_id == case.id))).scalars().all())
        assert len(logs) == 1
        assert logs[0].action == "split"
        assert logs[0].target_event_id == new_event.id
        assert str(source.id) in [str(x) for x in (logs[0].source_event_ids or [])]

        decisions = list(
            (
                await session.execute(
                    select(CaseEventIdentityDecision).where(
                        CaseEventIdentityDecision.case_id == case.id,
                        CaseEventIdentityDecision.decision == "SPLIT",
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(decisions) == 1

    async def test_cross_case_merge_rejected(self, session: AsyncSession) -> None:
        case1 = await _make_case(session, number="B-1")
        case2 = await _make_case(session, number="B-2")
        e1 = CaseEvent(case_id=case1.id, event_type="payment_made", title="1", normalized_summary="1", status="candidate")
        e2 = CaseEvent(case_id=case2.id, event_type="payment_made", title="2", normalized_summary="2", status="candidate")
        session.add_all([e1, e2])
        await session.flush()

        with pytest.raises(ValueError, match="cross-case|does not belong"):
            await merge_events(
                session,
                case_id=case1.id,
                source_event_id=e1.id,
                target_event_id=e2.id,
            )
