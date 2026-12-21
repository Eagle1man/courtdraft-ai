"""Интеграционные тесты: evidence links + fact trace (Phase 2B contract).

Проверяет компоновку builder -> CRUD -> DB и поведение dual-write trace.
Синтетические данные, без PII/сети/LLM/GPU.
"""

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
    CaseAmountItem,
    CaseEvidenceSpan,
    CaseFact,
    CaseFactEvidenceLink,
)
from app.services.case_evidence_trace import dual_write_fact_registry
from app.services.evidence_link_builder import (
    EvidenceCandidate,
    FactLinkCandidate,
    build_links,
)
from app.services.evidence_links import (
    link_fact_to_evidence,
    list_fact_links,
)


def _settings_for(url: str) -> Settings:
    return Settings(database_url=url)


@pytest_asyncio.fixture
async def engine(tmp_path: Path) -> AsyncIterator[AsyncEngine]:
    db_file = tmp_path / "evidence_links_integration.db"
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


async def _make_case(session: AsyncSession, *, number: str = "CASE-INT-1") -> Case:
    case = Case(case_number=number, court_name="Суд округа N", case_type="civil")
    session.add(case)
    await session.flush()
    return case


async def _make_span(
    session: AsyncSession,
    *,
    case_id: uuid.UUID,
    quote: str,
    source_ref: str = "doc_a.txt",
    page_number: int | None = 1,
) -> CaseEvidenceSpan:
    span = CaseEvidenceSpan(
        case_id=case_id,
        quote=quote,
        source_ref=source_ref,
        page_number=page_number,
        status="extracted",
        extraction_method="test",
    )
    session.add(span)
    await session.flush()
    return span


async def _make_fact(
    session: AsyncSession,
    *,
    case_id: uuid.UUID,
    fact_type: str = "payment",
    quote: str = "",
    status: str = "extracted",
) -> CaseFact:
    fact = CaseFact(
        case_id=case_id,
        fact_type=fact_type,
        normalized_value={"text": "synthetic value"},
        source="fact_registry",
        status=status,
        legacy_source={"quote": quote, "document_id": "doc-a", "page": 1} if quote else {},
    )
    session.add(fact)
    await session.flush()
    return fact


async def _link_fact_via_builder(
    session: AsyncSession,
    *,
    case: Case,
    fact: CaseFact,
    spans: list[CaseEvidenceSpan],
) -> list[CaseFactEvidenceLink]:
    """Интеграционный шов: builder выбирает кандидатов, CRUD сохраняет ссылки."""
    candidates = tuple(
        EvidenceCandidate(
            id=str(span.id),
            quote=span.quote,
            status=span.status,
            case_id=str(span.case_id),
            confidence=span.confidence,
        )
        for span in spans
    )
    source_quote = str((fact.legacy_source or {}).get("quote") or "")
    plan = build_links(
        FactLinkCandidate(
            fact_id=str(fact.id),
            case_id=str(case.id),
            source_quote=source_quote,
            evidence_candidates=candidates,
        )
    )
    persisted: list[CaseFactEvidenceLink] = []
    for item in plan.links:
        persisted.append(
            await link_fact_to_evidence(
                session,
                case_id=case.id,
                fact_id=fact.id,
                evidence_span_id=uuid.UUID(item.evidence_span_id),
                link_role=item.link_role,
                quote_match_status=item.quote_match_status,
                confidence=item.confidence,
                metadata_json={"reason": item.reason, "source": "test_integration"},
            )
        )
    return persisted


class TestEvidenceLinkIntegration:
    async def test_exact_quote_creates_exact_link(self, session: AsyncSession) -> None:
        case = await _make_case(session)
        quote = "Оплата по договору поставки произведена в полном объеме."
        span = await _make_span(session, case_id=case.id, quote=quote)
        fact = await _make_fact(session, case_id=case.id, quote=quote)
        await session.commit()

        links = await _link_fact_via_builder(session, case=case, fact=fact, spans=[span])
        await session.commit()

        assert len(links) == 1
        assert links[0].fact_id == fact.id
        assert links[0].evidence_span_id == span.id
        assert links[0].quote_match_status == "exact"
        assert links[0].link_role == "supports"

        stored = await list_fact_links(session, case_id=case.id, fact_id=fact.id)
        assert len(stored) == 1
        assert stored[0].quote_match_status == "exact"

    async def test_normalized_quote_creates_normalized_link(self, session: AsyncSession) -> None:
        case = await _make_case(session)
        # В evidence span текст "грязнее" (лишние пробелы), в факте — нормальная цитата.
        span = await _make_span(
            session,
            case_id=case.id,
            quote='В документе указано: "Оплата   получена   полностью" по договору.',
        )
        fact = await _make_fact(
            session,
            case_id=case.id,
            quote="Оплата получена полностью",
        )
        await session.commit()

        links = await _link_fact_via_builder(session, case=case, fact=fact, spans=[span])
        await session.commit()

        assert len(links) == 1
        assert links[0].quote_match_status == "normalized"
        # Нормализованное совпадение не должно маскироваться под exact.
        assert links[0].quote_match_status != "exact"

    async def test_no_candidate_produces_no_link(self, session: AsyncSession) -> None:
        case = await _make_case(session)
        fact = await _make_fact(
            session,
            case_id=case.id,
            quote="Текст, которого нет ни в одном фрагменте доказательства.",
        )
        # Спан есть, но цитата не совпадает.
        span = await _make_span(session, case_id=case.id, quote="Совершенно другой текст.")
        await session.commit()

        links = await _link_fact_via_builder(session, case=case, fact=fact, spans=[span])
        await session.commit()

        assert links == []
        stored = await list_fact_links(session, case_id=case.id, fact_id=fact.id)
        assert stored == []

    async def test_wrong_case_candidate_does_not_create_link(self, session: AsyncSession) -> None:
        case_a = await _make_case(session, number="CASE-A")
        case_b = await _make_case(session, number="CASE-B")
        quote = "Акт приема-передачи подписан сторонами."
        span_other = await _make_span(session, case_id=case_b.id, quote=quote, source_ref="doc_b.txt")
        fact = await _make_fact(session, case_id=case_a.id, quote=quote)
        await session.commit()

        # Builder должен отфильтровать span чужого дела.
        links = await _link_fact_via_builder(session, case=case_a, fact=fact, spans=[span_other])
        await session.commit()

        assert links == []
        stored = await list_fact_links(session, case_id=case_a.id, fact_id=fact.id)
        assert stored == []

        # И прямая попытка записать cross-case link должна быть отклонена.
        with pytest.raises(ValueError, match="evidence span"):
            await link_fact_to_evidence(
                session,
                case_id=case_a.id,
                fact_id=fact.id,
                evidence_span_id=span_other.id,
            )

    async def test_duplicate_link_is_idempotent(self, session: AsyncSession) -> None:
        case = await _make_case(session)
        quote = "Счет на оплату выставлен 01.02.2026."
        span = await _make_span(session, case_id=case.id, quote=quote)
        fact = await _make_fact(session, case_id=case.id, quote=quote)
        await session.commit()

        first = await _link_fact_via_builder(session, case=case, fact=fact, spans=[span])
        second = await _link_fact_via_builder(session, case=case, fact=fact, spans=[span])
        await session.commit()

        assert len(first) == 1
        assert len(second) == 1
        assert first[0].id == second[0].id

        count = await session.execute(
            select(func.count())
            .select_from(CaseFactEvidenceLink)
            .where(CaseFactEvidenceLink.fact_id == fact.id)
        )
        assert int(count.scalar_one()) == 1

    async def test_flag_off_dual_write_creates_no_links(self, session: AsyncSession) -> None:
        """При выключенных флагах dual-write не должен создавать evidence links."""
        case = await _make_case(session, number="CASE-FLAG-OFF")
        quote = "Поставка выполнена в срок."
        span = await _make_span(session, case_id=case.id, quote=quote)
        # Факт как будто уже есть в trace (для контроля отсутствия побочных эффектов).
        await session.commit()

        class _Source:
            document_id = "doc-a"
            page = 1
            paragraph = 1
            quote = "Поставка выполнена в срок."

            def model_dump(self, mode: str = "json") -> dict[str, object]:
                return {
                    "document_id": self.document_id,
                    "page": self.page,
                    "paragraph": self.paragraph,
                    "quote": self.quote,
                }

        class _Fact:
            fact_type = "delivery"
            value = "в срок"
            fact_id = "f-1"
            party = "plaintiff"
            status = "source_matched"
            confidence = 0.9
            source = _Source()

        class _Registry:
            facts = [_Fact()]
            amounts = []
            dates = []

        settings = _settings_for("sqlite+aiosqlite:///unused.db")
        # Явно выключаем флаги, если они появятся в Settings.
        for name in (
            "case_fact_evidence_linking_enabled",
            "case_evidence_integrity_enabled",
            "case_evidence_backfill_enabled",
            "case_evidence_versioning_enabled",
        ):
            if hasattr(settings, name):
                setattr(settings, name, False)

        result = await dual_write_fact_registry(session, case.id, _Registry(), settings=settings)
        await session.commit()

        # dual-write фактов может быть выключен (enabled=0) или включен в зависимости от env,
        # но links не должны создаваться при выключенном linking-флаге.
        assert isinstance(result, dict)

        link_count = await session.execute(
            select(func.count())
            .select_from(CaseFactEvidenceLink)
            .where(CaseFactEvidenceLink.case_id == case.id)
        )
        assert int(link_count.scalar_one()) == 0

        # Контроль: исходный span не изменён.
        refreshed = await session.get(CaseEvidenceSpan, span.id)
        assert refreshed is not None
        assert refreshed.quote == quote

    async def test_legacy_dual_write_behavior_unchanged_without_linking(
        self, session: AsyncSession
    ) -> None:
        """Legacy dual-write сохраняет факты как раньше (без link side-effects)."""
        case = await _make_case(session, number="CASE-LEGACY")

        class _Source:
            document_id = "doc-a"
            page = 2
            paragraph = 3
            quote = "Сумма задолженности составляет 1000 рублей."

            def model_dump(self, mode: str = "json") -> dict[str, object]:
                return {
                    "document_id": self.document_id,
                    "page": self.page,
                    "paragraph": self.paragraph,
                    "quote": self.quote,
                }

        class _Fact:
            fact_type = "debt_amount"
            value = "1000"
            fact_id = "f-legacy-1"
            party = "defendant"
            status = "source_matched"
            confidence = 0.95
            source = _Source()

        class _Amount:
            kind = "principal"
            value = "1000"
            source = _Source()

        class _Registry:
            facts = [_Fact()]
            amounts = [_Amount()]
            dates = []

        settings = _settings_for("sqlite+aiosqlite:///unused.db")
        # Включаем trace через существующий gate, но linking (если появится) держим выключенным.
        settings.case_ingest_enabled = True
        settings.legal_verification_enabled = False
        for name in (
            "case_fact_evidence_linking_enabled",
            "case_evidence_integrity_enabled",
            "case_evidence_backfill_enabled",
            "case_evidence_versioning_enabled",
        ):
            if hasattr(settings, name):
                setattr(settings, name, False)

        result = await dual_write_fact_registry(session, case.id, _Registry(), settings=settings)
        await session.commit()

        assert result.get("enabled") == 1
        assert result.get("facts") == 1
        assert result.get("amount_items") == 1

        facts = list(
            (await session.execute(select(CaseFact).where(CaseFact.case_id == case.id)))
            .scalars()
            .all()
        )
        assert len(facts) == 1
        fact = facts[0]
        assert fact.fact_type == "debt_amount"
        assert fact.source == "fact_registry"
        # Legacy контракт: evidence_span_ids остаются пустыми, quote сохранён в legacy_source.
        assert fact.evidence_span_ids == []
        assert (fact.legacy_source or {}).get("quote") == "Сумма задолженности составляет 1000 рублей."

        amounts = list(
            (await session.execute(select(CaseAmountItem).where(CaseAmountItem.case_id == case.id)))
            .scalars()
            .all()
        )
        assert len(amounts) == 1
        assert amounts[0].evidence_span_ids == []

        link_count = await session.execute(
            select(func.count())
            .select_from(CaseFactEvidenceLink)
            .where(CaseFactEvidenceLink.case_id == case.id)
        )
        assert int(link_count.scalar_one()) == 0
