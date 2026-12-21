"""Тесты сервиса привязки evidence spans к фактам/суммам."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.config import Settings
from app.db.session import create_all, create_engine_and_session, drop_all
from app.models.entities import (
    Case,
    CaseAmountEvidenceLink,
    CaseAmountItem,
    CaseEvidenceSpan,
    CaseFact,
    CaseFactEvidenceLink,
)
from app.services.evidence_links import (
    LinkInput,
    link_amount_to_evidence,
    link_fact_to_evidence,
    list_amount_links,
    list_fact_links,
    replace_fact_links,
)


def _settings_for(url: str) -> Settings:
    return Settings(database_url=url)


@pytest_asyncio.fixture
async def engine(tmp_path: Path) -> AsyncIterator[AsyncEngine]:
    db_file = tmp_path / "evidence_links.db"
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


async def _make_span(session: AsyncSession, *, case_id: uuid.UUID, quote: str) -> CaseEvidenceSpan:
    span = CaseEvidenceSpan(case_id=case_id, quote=quote, source_ref="doc.txt")
    session.add(span)
    await session.flush()
    return span


async def _make_fact(session: AsyncSession, *, case_id: uuid.UUID, fact_type: str = "fact") -> CaseFact:
    fact = CaseFact(
        case_id=case_id,
        fact_type=fact_type,
        normalized_value={"text": "value"},
        source="test",
    )
    session.add(fact)
    await session.flush()
    return fact


async def _make_amount(session: AsyncSession, *, case_id: uuid.UUID, value: int = 10000) -> CaseAmountItem:
    amount = CaseAmountItem(
        case_id=case_id,
        value_minor_units=value,
        currency="RUB",
        amount_type="principal",
        source_role="claim",
        metadata_json={"source": "test"},
    )
    session.add(amount)
    await session.flush()
    return amount


class TestFactEvidenceLinks:
    async def test_add_and_list_fact_links(self, session: AsyncSession) -> None:
        case = await _make_case(session)
        fact = await _make_fact(session, case_id=case.id)
        span = await _make_span(session, case_id=case.id, quote="цитата")

        link = await link_fact_to_evidence(
            session,
            case_id=case.id,
            fact_id=fact.id,
            evidence_span_id=span.id,
            link_role="supports",
            quote_match_status="exact",
            confidence=0.9,
        )
        await session.commit()

        assert link.case_id == case.id
        assert link.fact_id == fact.id
        assert link.evidence_span_id == span.id
        assert link.link_role == "supports"
        assert link.quote_match_status == "exact"
        assert link.confidence == 0.9

        links = await list_fact_links(session, case_id=case.id, fact_id=fact.id)
        assert len(links) == 1
        assert links[0].id == link.id

    async def test_duplicate_fact_link_is_idempotent(self, session: AsyncSession) -> None:
        case = await _make_case(session)
        fact = await _make_fact(session, case_id=case.id)
        span = await _make_span(session, case_id=case.id, quote="цитата")

        first = await link_fact_to_evidence(
            session,
            case_id=case.id,
            fact_id=fact.id,
            evidence_span_id=span.id,
            link_role="supports",
            quote_match_status="unverified",
            confidence=None,
        )
        second = await link_fact_to_evidence(
            session,
            case_id=case.id,
            fact_id=fact.id,
            evidence_span_id=span.id,
            link_role="supports",
            quote_match_status="exact",
            confidence=0.8,
        )
        await session.commit()

        assert second.id == first.id
        count = await session.execute(
            select(func.count())
            .select_from(CaseFactEvidenceLink)
            .where(CaseFactEvidenceLink.fact_id == fact.id)
        )
        assert int(count.scalar_one()) == 1
        # Идемпотентное обновление уточняет статус/уверенность.
        assert second.quote_match_status == "exact"
        assert second.confidence == 0.8

    async def test_wrong_case_rejected(self, session: AsyncSession) -> None:
        case_a = await _make_case(session, number="A")
        case_b = await _make_case(session, number="B")
        fact = await _make_fact(session, case_id=case_a.id)
        span_other_case = await _make_span(session, case_id=case_b.id, quote="чужая")
        span_ok = await _make_span(session, case_id=case_a.id, quote="своя")

        with pytest.raises(ValueError, match="evidence span"):
            await link_fact_to_evidence(
                session,
                case_id=case_a.id,
                fact_id=fact.id,
                evidence_span_id=span_other_case.id,
            )

        fact_other = await _make_fact(session, case_id=case_b.id)
        with pytest.raises(ValueError, match="fact"):
            await link_fact_to_evidence(
                session,
                case_id=case_a.id,
                fact_id=fact_other.id,
                evidence_span_id=span_ok.id,
            )

        with pytest.raises(ValueError, match="fact"):
            await list_fact_links(session, case_id=case_a.id, fact_id=fact_other.id)

    async def test_replace_fact_links_atomically(self, session: AsyncSession) -> None:
        case = await _make_case(session)
        fact = await _make_fact(session, case_id=case.id)
        span1 = await _make_span(session, case_id=case.id, quote="q1")
        span2 = await _make_span(session, case_id=case.id, quote="q2")
        span3 = await _make_span(session, case_id=case.id, quote="q3")

        await link_fact_to_evidence(
            session,
            case_id=case.id,
            fact_id=fact.id,
            evidence_span_id=span1.id,
            link_role="supports",
        )
        await session.commit()

        replaced = await replace_fact_links(
            session,
            case_id=case.id,
            fact_id=fact.id,
            links=[
                LinkInput(evidence_span_id=span2.id, link_role="supports", quote_match_status="exact"),
                LinkInput(evidence_span_id=span3.id, link_role="context", quote_match_status="normalized"),
                # Дубликат во входе не должен ломать замену.
                LinkInput(evidence_span_id=span2.id, link_role="supports", quote_match_status="exact"),
            ],
        )
        await session.commit()

        assert {(r.evidence_span_id, r.link_role) for r in replaced} == {
            (span2.id, "supports"),
            (span3.id, "context"),
        }

        links = await list_fact_links(session, case_id=case.id, fact_id=fact.id)
        assert {(link.evidence_span_id, link.link_role) for link in links} == {
            (span2.id, "supports"),
            (span3.id, "context"),
        }
        # Старую ссылку убрали.
        assert all(link.evidence_span_id != span1.id for link in links)

    async def test_replace_rejects_foreign_evidence_without_losing_old_links(
        self, session: AsyncSession
    ) -> None:
        case_a = await _make_case(session, number="A")
        case_b = await _make_case(session, number="B")
        fact = await _make_fact(session, case_id=case_a.id)
        span_ok = await _make_span(session, case_id=case_a.id, quote="ok")
        span_foreign = await _make_span(session, case_id=case_b.id, quote="foreign")

        await link_fact_to_evidence(
            session,
            case_id=case_a.id,
            fact_id=fact.id,
            evidence_span_id=span_ok.id,
        )
        await session.commit()

        with pytest.raises(ValueError, match="evidence span"):
            await replace_fact_links(
                session,
                case_id=case_a.id,
                fact_id=fact.id,
                links=[LinkInput(evidence_span_id=span_foreign.id)],
            )
        await session.rollback()

        # Ошибка валидации не должна приводить к частичной потере старых ссылок.
        links = await list_fact_links(session, case_id=case_a.id, fact_id=fact.id)
        assert [link.evidence_span_id for link in links] == [span_ok.id]


class TestAmountEvidenceLinks:
    async def test_add_and_list_amount_links(self, session: AsyncSession) -> None:
        case = await _make_case(session)
        amount = await _make_amount(session, case_id=case.id, value=12345)
        span = await _make_span(session, case_id=case.id, quote="сумма 123,45")

        link = await link_amount_to_evidence(
            session,
            case_id=case.id,
            amount_id=amount.id,
            evidence_span_id=span.id,
            link_role="supports",
            quote_match_status="normalized",
            confidence=0.7,
        )
        await session.commit()

        assert link.amount_item_id == amount.id
        assert link.evidence_span_id == span.id
        links = await list_amount_links(session, case_id=case.id, amount_id=amount.id)
        assert len(links) == 1
        assert links[0].id == link.id

    async def test_duplicate_amount_link_is_idempotent(self, session: AsyncSession) -> None:
        case = await _make_case(session)
        amount = await _make_amount(session, case_id=case.id)
        span = await _make_span(session, case_id=case.id, quote="q")

        first = await link_amount_to_evidence(
            session,
            case_id=case.id,
            amount_id=amount.id,
            evidence_span_id=span.id,
            link_role="source",
        )
        second = await link_amount_to_evidence(
            session,
            case_id=case.id,
            amount_id=amount.id,
            evidence_span_id=span.id,
            link_role="source",
            quote_match_status="exact",
        )
        await session.commit()

        assert first.id == second.id
        count = await session.execute(
            select(func.count())
            .select_from(CaseAmountEvidenceLink)
            .where(CaseAmountEvidenceLink.amount_item_id == amount.id)
        )
        assert int(count.scalar_one()) == 1
        assert second.quote_match_status == "exact"

    async def test_amount_wrong_case_rejected(self, session: AsyncSession) -> None:
        case_a = await _make_case(session, number="A")
        case_b = await _make_case(session, number="B")
        amount = await _make_amount(session, case_id=case_a.id)
        foreign_span = await _make_span(session, case_id=case_b.id, quote="foreign")

        with pytest.raises(ValueError, match="evidence span"):
            await link_amount_to_evidence(
                session,
                case_id=case_a.id,
                amount_id=amount.id,
                evidence_span_id=foreign_span.id,
            )

        foreign_amount = await _make_amount(session, case_id=case_b.id)
        own_span = await _make_span(session, case_id=case_a.id, quote="own")
        with pytest.raises(ValueError, match="amount"):
            await link_amount_to_evidence(
                session,
                case_id=case_a.id,
                amount_id=foreign_amount.id,
                evidence_span_id=own_span.id,
            )

