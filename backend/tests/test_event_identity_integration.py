"""Интеграционные тесты: Event/Fact identity (Phase 1/2 contract).

Проверяем следующие инварианты из docs/design/EVENT_IDENTITY_RULES.md:
- persistence event + mention
- exact mention links to event
- missing provenance -> review
- date conflict -> review / no auto-merge
- cross-case reject
- merge/split audit
- idempotency

Тесты обходятся без обращения к API эндпоинтам, это pure persistence.
"""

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
from app.models.entities import (
    Case,
    CaseDocument,
    CaseEvent,
    CaseEventIdentityDecision,
    CaseEventMention,
    CaseEventMergeLog,
    CaseEvidenceSpan,
)
from app.services.event_identity import (
    EventMentionInput as IdentityMentionInput,
)
from app.services.event_identity import (
    decide_event_identity,
    score_event_match,
)
from app.services.event_registry import (
    EventMentionInput as RegistryMentionInput,
)
from app.services.event_registry import (
    add_mention,
    link_mention_to_event,
    merge_events,
    split_event,
)


def _settings_for(url: str) -> Settings:
    return Settings(database_url=url)


@pytest_asyncio.fixture
async def engine(tmp_path: Path) -> AsyncIterator[AsyncEngine]:
    db_file = tmp_path / "event_identity_integration.db"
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


async def _make_case(session: AsyncSession, *, number: str = "CASE-EVT-1") -> Case:
    case = Case(case_number=number, court_name="Суд участка №1", case_type="civil")
    session.add(case)
    await session.flush()
    return case


async def _make_document(
    session: AsyncSession,
    *,
    case_id: uuid.UUID,
    filename: str = "claim.txt",
    text: str = "Исковое заявление подано.",
) -> CaseDocument:
    doc = CaseDocument(
        case_id=case_id,
        filename=filename,
        document_type="CLAIM",
        mime_type="text/plain",
        page_count=1,
        text=text,
        sha256="a" * 64,
    )
    session.add(doc)
    await session.flush()
    return doc


async def _make_span(
    session: AsyncSession,
    *,
    case_id: uuid.UUID,
    document_id: uuid.UUID | None,
    quote: str,
    page_number: int = 1,
    source_ref: str = "claim.txt",
) -> CaseEvidenceSpan:
    span = CaseEvidenceSpan(
        case_id=case_id,
        document_id=document_id,
        source_ref=source_ref,
        page_number=page_number,
        quote=quote,
        status="extracted",
        extraction_method="test",
        char_start=0,
        char_end=len(quote),
    )
    session.add(span)
    await session.flush()
    return span


def _mention_input(**kwargs: object) -> RegistryMentionInput:
    return RegistryMentionInput(**kwargs)  # type: ignore[arg-type]


class TestEventIdentityIntegration:
    async def test_event_and_mention_persistence(self, session: AsyncSession) -> None:
        case = await _make_case(session)
        doc = await _make_document(session, case_id=case.id)
        quote = "Платёж 15 000 рублей внесён 10.03.2026."
        span = await _make_span(session, case_id=case.id, document_id=doc.id, quote=quote)
        await session.commit()

        result = await add_mention(
            session,
            case_id=case.id,
            mention=_mention_input(
                event_type="payment",
                mention_text="Оплачен платёж 15 000 рублей",
                quote_text=quote,
                document_id=doc.id,
                evidence_span_id=span.id,
                source_ref=doc.filename,
                page_number=1,
                char_start=0,
                char_end=len(quote),
                factual_action_date=date(2026, 3, 10),
                amount_minor_units=1_500_000,
                currency="RUB",
                actor_text="Покупатель",
                counterparty_text="Продавец",
                confidence=0.95,
                extraction_method="rule:test",
            ),
        )
        await session.commit()

        stored_mention = await session.get(CaseEventMention, result.mention.id)
        assert stored_mention is not None
        assert stored_mention.case_id == case.id
        assert stored_mention.event_type == "payment"
        assert stored_mention.factual_action_date == date(2026, 3, 10)
        assert stored_mention.amount_minor_units == 1_500_000
        assert stored_mention.evidence_span_id == span.id
        assert stored_mention.quote_text == quote
        # Первый чистый mention создаёт candidate event при наличии anchors+provenance.
        if result.event is not None:
            stored_event = await session.get(CaseEvent, result.event.id)
            assert stored_event is not None
            assert stored_event.case_id == case.id
            assert stored_event.event_type == "payment"
            assert stored_event.primary_date == date(2026, 3, 10)
            assert stored_event.primary_amount_minor_units == 1_500_000

    async def test_exact_mention_links_to_event(self, session: AsyncSession) -> None:
        case = await _make_case(session, number="CASE-EVT-LINK")
        doc = await _make_document(session, case_id=case.id, filename="act.txt")
        quote = "Акт о передаче 05.02.2026 на руки Иванов-Петров."
        span = await _make_span(session, case_id=case.id, document_id=doc.id, quote=quote)

        # Сначала создаём event через ORM (минимальная база сценария).
        event = CaseEvent(
            case_id=case.id,
            event_type="transfer",
            title="Передача товара",
            normalized_summary="Передача товара через курьера.",
            primary_date=date(2026, 2, 5),
            status="candidate",
            review_required=False,
            review_reason="",
            identity_version="v1",
            attributes_json={},
            participant_ids=[],
        )
        session.add(event)
        await session.flush()
        await session.commit()

        mention_result = await add_mention(
            session,
            case_id=case.id,
            mention=_mention_input(
                event_type="transfer",
                mention_text="Передача товара на руки",
                quote_text=quote,
                document_id=doc.id,
                evidence_span_id=span.id,
                source_ref=doc.filename,
                page_number=1,
                char_start=0,
                char_end=len(quote),
                factual_action_date=date(2026, 2, 5),
                actor_text="Продавец",
                counterparty_text="Покупатель",
                confidence=0.9,
                extraction_method="rule:test",
            ),
        )
        await session.commit()

        linked = await link_mention_to_event(
            session,
            case_id=case.id,
            mention_id=mention_result.mention.id,
            event_id=event.id,
            actor="system",
            reason="exact_manual_link",
        )
        await session.commit()

        refreshed_mention = await session.get(CaseEventMention, mention_result.mention.id)
        assert refreshed_mention is not None
        assert refreshed_mention.event_id == event.id
        assert refreshed_mention.status == "linked"
        assert linked.id == mention_result.mention.id

        decisions = list(
            (
                await session.execute(
                    select(CaseEventIdentityDecision).where(
                        CaseEventIdentityDecision.case_id == case.id,
                        CaseEventIdentityDecision.candidate_event_id == event.id,
                        CaseEventIdentityDecision.left_mention_id == mention_result.mention.id,
                    )
                )
            )
            .scalars()
            .all()
        )
        assert decisions, "Должна записаться явная audit decision"
        assert any(d.decision in {"AUTO_MERGE", "REVIEW", "NO_MERGE", "MERGE_MANUAL"} for d in decisions)

    async def test_missing_provenance_goes_to_review(self, session: AsyncSession) -> None:
        case = await _make_case(session, number="CASE-EVT-NOPROV")
        await session.commit()

        result = await add_mention(
            session,
            case_id=case.id,
            mention=_mention_input(
                event_type="payment",
                mention_text="Платёж без реквизитов",
                quote_text="",
                document_id=None,
                evidence_span_id=None,
                source_ref="",
                page_number=None,
                char_start=None,
                char_end=None,
                factual_action_date=date(2026, 3, 10),
                amount_minor_units=500_00,
                currency="RUB",
                confidence=0.4,
                extraction_method="rule:test",
            ),
        )
        await session.commit()

        stored = await session.get(CaseEventMention, result.mention.id)
        assert stored is not None
        assert stored.status == "needs_review"
        assert stored.event_id is None
        # Без достаточного provenance mention не должен создавать автоматически событие.
        assert result.event is None

    async def test_date_conflict_blocks_auto_merge(self, session: AsyncSession) -> None:
        case = await _make_case(session, number="CASE-EVT-CONFLICT")
        doc = await _make_document(session, case_id=case.id, filename="receipt.txt")
        quote_a = "Платёж 15 000 рублей поступил 10.03.2026."
        quote_b = "Платёж 15 000 рублей поступил 12.03.2026."
        span_a = await _make_span(session, case_id=case.id, document_id=doc.id, quote=quote_a)
        span_b = await _make_span(session, case_id=case.id, document_id=doc.id, quote=quote_b)
        await session.commit()

        mention_a = await add_mention(
            session,
            case_id=case.id,
            mention=_mention_input(
                event_type="payment",
                mention_text="Платёж 15 000 рублей",
                quote_text=quote_a,
                document_id=doc.id,
                evidence_span_id=span_a.id,
                source_ref=doc.filename,
                page_number=1,
                char_start=0,
                char_end=len(quote_a),
                factual_action_date=date(2026, 3, 10),
                amount_minor_units=1_500_000,
                currency="RUB",
                actor_text="Покупатель",
                counterparty_text="Продавец",
                confidence=0.95,
                extraction_method="rule:test",
            ),
        )
        mention_b = await add_mention(
            session,
            case_id=case.id,
            mention=_mention_input(
                event_type="payment",
                mention_text="Платёж 15 000 рублей",
                quote_text=quote_b,
                document_id=doc.id,
                evidence_span_id=span_b.id,
                source_ref=doc.filename,
                page_number=1,
                char_start=0,
                char_end=len(quote_b),
                factual_action_date=date(2026, 3, 12),
                amount_minor_units=1_500_000,
                currency="RUB",
                actor_text="Покупатель",
                counterparty_text="Продавец",
                confidence=0.95,
                extraction_method="rule:test",
            ),
        )
        await session.commit()

        score = score_event_match(
            IdentityMentionInput(
                case_id=str(case.id),
                event_type="payment",
                factual_action_date=date(2026, 3, 10),
                amount_minor_units=1_500_000,
                currency="RUB",
                actor_text="Покупатель",
                counterparty_text="Продавец",
                evidence_span_id=str(span_a.id),
                quote_text=quote_a,
            ),
            IdentityMentionInput(
                case_id=str(case.id),
                event_type="payment",
                factual_action_date=date(2026, 3, 12),
                amount_minor_units=1_500_000,
                currency="RUB",
                actor_text="Покупатель",
                counterparty_text="Продавец",
                evidence_span_id=str(span_b.id),
                quote_text=quote_b,
            ),
        )
        decision = decide_event_identity(score)

        assert decision in {"REVIEW", "NO_MERGE"}
        assert decision != "AUTO_MERGE"
        blockers = {str(code).lower() for code in score.blockers}
        assert any("date" in code or "conflict" in code for code in blockers)

        # Конфликт дат даже при прочих совпадениях ведёт в review/неавтоматическое решение.
        assert mention_a.mention.id != mention_b.mention.id
        if mention_a.event is not None and mention_b.event is not None:
            assert not (
                mention_a.event.id == mention_b.event.id
                and str(getattr(mention_b.event, "status", "")) == "confirmed"
            )

    async def test_cross_case_reject(self, session: AsyncSession) -> None:
        case_a = await _make_case(session, number="CASE-A")
        case_b = await _make_case(session, number="CASE-B")
        doc_b = await _make_document(session, case_id=case_b.id, filename="other.txt")
        quote = "Платёж 1 000 рублей поступил 01.04.2026."
        span_b = await _make_span(session, case_id=case_b.id, document_id=doc_b.id, quote=quote)

        event_a = CaseEvent(
            case_id=case_a.id,
            event_type="payment",
            title="Платёж по другому делу",
            normalized_summary="Чужое платёжное дело.",
            primary_date=date(2026, 4, 1),
            primary_amount_minor_units=100_000,
            primary_currency="RUB",
            status="candidate",
            review_required=False,
            review_reason="",
            identity_version="v1",
            attributes_json={},
            participant_ids=[],
        )
        session.add(event_a)
        await session.flush()
        await session.commit()

        mention_b = await add_mention(
            session,
            case_id=case_b.id,
            mention=_mention_input(
                event_type="payment",
                mention_text="Платёж",
                quote_text=quote,
                document_id=doc_b.id,
                evidence_span_id=span_b.id,
                source_ref=doc_b.filename,
                page_number=1,
                char_start=0,
                char_end=len(quote),
                factual_action_date=date(2026, 4, 1),
                amount_minor_units=100_000,
                currency="RUB",
                extraction_method="rule:test",
            ),
        )
        await session.commit()

        with pytest.raises(ValueError, match="case|cross|belong"):
            await link_mention_to_event(
                session,
                case_id=case_a.id,
                mention_id=mention_b.mention.id,
                event_id=event_a.id,
                actor="system",
            )

    async def test_merge_and_split_have_audit(self, session: AsyncSession) -> None:
        case = await _make_case(session, number="CASE-EVT-MERGE")
        doc = await _make_document(session, case_id=case.id, filename="messages.txt")
        quote_1 = "Покупатель прибыл в магазин 20.03.2026."
        quote_2 = "Покупатель покинул в магазин позже 20.03.2026."
        span_1 = await _make_span(session, case_id=case.id, document_id=doc.id, quote=quote_1)
        span_2 = await _make_span(session, case_id=case.id, document_id=doc.id, quote=quote_2)

        event_target = CaseEvent(
            case_id=case.id,
            event_type="defect_notice",
            title="Посещение магазина",
            normalized_summary="Покупатель приходил в магазин.",
            primary_date=date(2026, 3, 20),
            status="candidate",
            review_required=False,
            review_reason="",
            identity_version="v1",
            attributes_json={},
            participant_ids=[],
        )
        event_source = CaseEvent(
            case_id=case.id,
            event_type="defect_notice",
            title="Обращение в магазин",
            normalized_summary="Покупатель заходил в магазин.",
            primary_date=date(2026, 3, 20),
            status="candidate",
            review_required=False,
            review_reason="",
            identity_version="v1",
            attributes_json={},
            participant_ids=[],
        )
        session.add_all([event_target, event_source])
        await session.flush()
        await session.commit()

        mention_1 = await add_mention(
            session,
            case_id=case.id,
            mention=_mention_input(
                event_type="defect_notice",
                mention_text="Обращение в магазин",
                quote_text=quote_1,
                document_id=doc.id,
                evidence_span_id=span_1.id,
                source_ref=doc.filename,
                page_number=1,
                char_start=0,
                char_end=len(quote_1),
                factual_action_date=date(2026, 3, 20),
                actor_text="Покупатель",
                extraction_method="rule:test",
            ),
        )
        mention_2 = await add_mention(
            session,
            case_id=case.id,
            mention=_mention_input(
                event_type="defect_notice",
                mention_text="Посещение магазина",
                quote_text=quote_2,
                document_id=doc.id,
                evidence_span_id=span_2.id,
                source_ref=doc.filename,
                page_number=1,
                char_start=0,
                char_end=len(quote_2),
                factual_action_date=date(2026, 3, 20),
                actor_text="Покупатель",
                extraction_method="rule:test",
            ),
        )
        await session.commit()

        await link_mention_to_event(
            session,
            case_id=case.id,
            mention_id=mention_1.mention.id,
            event_id=event_target.id,
            actor="system",
        )
        await link_mention_to_event(
            session,
            case_id=case.id,
            mention_id=mention_2.mention.id,
            event_id=event_source.id,
            actor="system",
        )
        await session.commit()

        merge_result = await merge_events(
            session,
            case_id=case.id,
            source_event_id=event_source.id,
            target_event_id=event_target.id,
            actor="reviewer",
            reason="same defect notice",
        )
        await session.commit()

        source_after = await session.get(CaseEvent, event_source.id)
        target_after = await session.get(CaseEvent, event_target.id)
        mention_2_after = await session.get(CaseEventMention, mention_2.mention.id)
        assert source_after is not None
        assert target_after is not None
        assert mention_2_after is not None
        assert source_after.status == "merged"
        assert source_after.merged_into_event_id == event_target.id
        assert mention_2_after.event_id == event_target.id
        assert merge_result.id == event_target.id

        audit_rows = list(
            (
                await session.execute(
                    select(CaseEventIdentityDecision).where(
                        CaseEventIdentityDecision.case_id == case.id,
                        CaseEventIdentityDecision.decision.in_(["MERGE_MANUAL", "AUTO_MERGE"]),
                    )
                )
            )
            .scalars()
            .all()
        )
        assert audit_rows, "merge должен создавать audit record"

        merge_log_rows = list(
            (
                await session.execute(
                    select(CaseEventMergeLog).where(
                        CaseEventMergeLog.case_id == case.id,
                        CaseEventMergeLog.action == "merge",
                    )
                )
            )
            .scalars()
            .all()
        )
        assert merge_log_rows, "merge должен создавать merge log"

        split_event_result = await split_event(
            session,
            case_id=case.id,
            event_id=event_target.id,
            mention_ids=[mention_2.mention.id],
            actor="reviewer",
            reason="different communication channel",
        )
        await session.commit()

        mention_2_split = await session.get(CaseEventMention, mention_2.mention.id)
        assert mention_2_split is not None
        assert mention_2_split.event_id is not None
        assert mention_2_split.event_id != event_target.id
        new_event = await session.get(CaseEvent, mention_2_split.event_id)
        assert new_event is not None
        assert new_event.status in {"candidate", "needs_review"}
        assert new_event.review_required is True
        assert split_event_result.id == new_event.id

        split_audit = list(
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
        assert split_audit, "split должен создавать audit record"

        split_log_rows = list(
            (
                await session.execute(
                    select(CaseEventMergeLog).where(
                        CaseEventMergeLog.case_id == case.id,
                        CaseEventMergeLog.action == "split",
                    )
                )
            )
            .scalars()
            .all()
        )
        assert split_log_rows, "split должен создавать merge log"

    async def test_idempotent_link_and_merge(self, session: AsyncSession) -> None:
        case = await _make_case(session, number="CASE-EVT-IDEMP")
        doc = await _make_document(session, case_id=case.id, filename="payment.txt")
        quote = "Оплата 2 000 рублей произведена 02.04.2026."
        span = await _make_span(session, case_id=case.id, document_id=doc.id, quote=quote)

        event_target = CaseEvent(
            case_id=case.id,
            event_type="payment",
            title="Оплата",
            normalized_summary="Оплата 2 000 рублей.",
            primary_date=date(2026, 4, 2),
            primary_amount_minor_units=200_000,
            primary_currency="RUB",
            status="candidate",
            review_required=False,
            review_reason="",
            identity_version="v1",
            attributes_json={},
            participant_ids=[],
        )
        event_source = CaseEvent(
            case_id=case.id,
            event_type="payment",
            title="Оплата (дубль)",
            normalized_summary="Оплата 2 000 рублей.",
            primary_date=date(2026, 4, 2),
            primary_amount_minor_units=200_000,
            primary_currency="RUB",
            status="candidate",
            review_required=False,
            review_reason="",
            identity_version="v1",
            attributes_json={},
            participant_ids=[],
        )
        session.add_all([event_target, event_source])
        await session.flush()
        await session.commit()

        mention = await add_mention(
            session,
            case_id=case.id,
            mention=_mention_input(
                event_type="payment",
                mention_text="Оплата 2 000 рублей",
                quote_text=quote,
                document_id=doc.id,
                evidence_span_id=span.id,
                source_ref=doc.filename,
                page_number=1,
                char_start=0,
                char_end=len(quote),
                factual_action_date=date(2026, 4, 2),
                amount_minor_units=200_000,
                currency="RUB",
                extraction_method="rule:test",
            ),
        )
        await session.commit()

        await link_mention_to_event(
            session,
            case_id=case.id,
            mention_id=mention.mention.id,
            event_id=event_source.id,
            actor="system",
        )
        await session.commit()

        decisions_before = int(
            (
                await session.execute(
                    select(func.count())
                    .select_from(CaseEventIdentityDecision)
                    .where(
                        CaseEventIdentityDecision.case_id == case.id,
                        CaseEventIdentityDecision.candidate_event_id == event_source.id,
                        CaseEventIdentityDecision.left_mention_id == mention.mention.id,
                    )
                )
            ).scalar_one()
        )

        # Повторная линковка того же mention к тому же event должна быть идемпотентной.
        await link_mention_to_event(
            session,
            case_id=case.id,
            mention_id=mention.mention.id,
            event_id=event_source.id,
            actor="system",
        )
        await session.commit()

        decisions_after = int(
            (
                await session.execute(
                    select(func.count())
                    .select_from(CaseEventIdentityDecision)
                    .where(
                        CaseEventIdentityDecision.case_id == case.id,
                        CaseEventIdentityDecision.candidate_event_id == event_source.id,
                        CaseEventIdentityDecision.left_mention_id == mention.mention.id,
                    )
                )
            ).scalar_one()
        )
        assert decisions_after == decisions_before

        merge_first = await merge_events(
            session,
            case_id=case.id,
            source_event_id=event_source.id,
            target_event_id=event_target.id,
            actor="reviewer",
            reason="duplicate",
        )
        await session.commit()
        merge_logs_after_first = int(
            (
                await session.execute(
                    select(func.count())
                    .select_from(CaseEventMergeLog)
                    .where(
                        CaseEventMergeLog.case_id == case.id,
                        CaseEventMergeLog.action == "merge",
                        CaseEventMergeLog.target_event_id == event_target.id,
                    )
                )
            ).scalar_one()
        )

        merge_second = await merge_events(
            session,
            case_id=case.id,
            source_event_id=event_source.id,
            target_event_id=event_target.id,
            actor="reviewer",
            reason="duplicate",
        )
        await session.commit()

        assert merge_first.id == event_target.id
        assert merge_second.id == event_target.id

        mention_after = await session.get(CaseEventMention, mention.mention.id)
        source_after = await session.get(CaseEvent, event_source.id)
        assert mention_after is not None
        assert source_after is not None
        assert mention_after.event_id == event_target.id
        assert source_after.status == "merged"

        merge_logs_after_second = int(
            (
                await session.execute(
                    select(func.count())
                    .select_from(CaseEventMergeLog)
                    .where(
                        CaseEventMergeLog.case_id == case.id,
                        CaseEventMergeLog.action == "merge",
                        CaseEventMergeLog.target_event_id == event_target.id,
                    )
                )
            ).scalar_one()
        )
        # Повторный merge того же source->target не должен плодить дубликаты merge log.
        assert merge_logs_after_first == 1
        assert merge_logs_after_second == 1
