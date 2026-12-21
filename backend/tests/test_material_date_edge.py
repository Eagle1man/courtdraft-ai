from __future__ import annotations

import uuid

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.models.entities import Base, Case, CaseEvidenceSpan
from app.services.case_trace_context import load_case_trace_context
from app.verification.norm_date import resolve_norm_as_of_from_trace


@pytest_asyncio.fixture
async def session(tmp_path) -> AsyncSession:
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{(tmp_path / 'material_date_edge.db').as_posix()}"
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as s:
        yield s
    await engine.dispose()


async def _make_case(session: AsyncSession) -> Case:
    case = Case(
        case_number="2-116/2026",
        court_name="Районный суд",
        case_type="civil",
        category="debt",
    )
    session.add(case)
    await session.flush()
    return case


async def _add_span(
    session: AsyncSession,
    *,
    case_id: uuid.UUID,
    quote: str,
    document_id: uuid.UUID | None = None,
) -> CaseEvidenceSpan:
    span = CaseEvidenceSpan(
        case_id=case_id,
        document_id=document_id,
        source_ref="doc-edge",
        page_number=1,
        quote=quote,
        text_hash="h-edge",
        extraction_method="ingestion.span",
        status="extracted",
        metadata_json={"source": "ingestion_span"},
    )
    session.add(span)
    await session.flush()
    return span


@pytest.mark.asyncio
async def test_invalid_calendar_dates_are_not_accepted(session: AsyncSession) -> None:
    case = await _make_case(session)
    # Некорректные календарные даты не должны превращаться в event_date.
    for quote in [
        "Оплата по договору произведена 32.13.2026 по квитанции.",
        "Возврат долга состоялся 2026-13-40 по расписке.",
        "Платёж по займу получен 30.02.2024 наличными.",
        "Оплата 00.01.2024 подтверждена чеком.",
    ]:
        await _add_span(session, case_id=case.id, quote=quote, document_id=uuid.uuid4())

    trace = await load_case_trace_context(session, case.id)

    assert trace["provenance"]["synthetic_date_facts_count"] == 0
    assert not any(f.get("source") == "trace_context_deterministic" for f in trace["facts"])

    decision = resolve_norm_as_of_from_trace("ст. 395 ГК РФ", trace)
    assert decision.as_of is None
    assert decision.reason == "material_date_missing"


@pytest.mark.asyncio
async def test_iso_date_extracted_from_quote_when_no_event_date(session: AsyncSession) -> None:
    case = await _make_case(session)
    span = await _add_span(
        session,
        case_id=case.id,
        document_id=uuid.uuid4(),
        quote="Возврат денежных средств по договору займа выполнен 2024-03-15 переводом.",
    )

    trace = await load_case_trace_context(session, case.id)

    assert trace["provenance"]["synthetic_date_facts_count"] == 1
    synthetic = [f for f in trace["facts"] if f.get("source") == "trace_context_deterministic"]
    assert len(synthetic) == 1
    fact = synthetic[0]
    assert fact["event_date"] == "2024-03-15"
    assert fact["fact_type"] in {"payment", "debt", "contract", "material_event"}
    assert fact["evidence_span_ids"] == [str(span.id)]
    assert "2024-03-15" in fact["metadata"]["quote"]

    decision = resolve_norm_as_of_from_trace("ст. 395 ГК РФ", trace)
    assert decision.status == "resolved"
    assert decision.as_of is not None
    assert decision.as_of.isoformat() == "2024-03-15"


@pytest.mark.asyncio
async def test_dmy_accepts_leading_zeros_and_separators(session: AsyncSession) -> None:
    case = await _make_case(session)
    # Одна и та же дата в разных форматах/с разделителями — не конфликт, а тот же день.
    await _add_span(
        session,
        case_id=case.id,
        document_id=uuid.uuid4(),
        quote="Оплата по договору произведена 01.02.2024 по квитанции.",
    )
    await _add_span(
        session,
        case_id=case.id,
        document_id=uuid.uuid4(),
        quote="Возврат по договору подтверждён 1/2/2024 чеком.",
    )

    trace = await load_case_trace_context(session, case.id)

    synthetic = [f for f in trace["facts"] if f.get("source") == "trace_context_deterministic"]
    assert synthetic
    assert {f["event_date"] for f in synthetic} == {"2024-02-01"}

    decision = resolve_norm_as_of_from_trace("ст. 395 ГК РФ", trace)
    assert decision.status == "resolved"
    assert decision.as_of is not None
    assert decision.as_of.isoformat() == "2024-02-01"


@pytest.mark.asyncio
async def test_conflicting_dates_different_events_do_not_invent_date(
    session: AsyncSession,
) -> None:
    case = await _make_case(session)
    # Разные материальные события/даты в разных документах — нельзя выбирать "первую".
    await _add_span(
        session,
        case_id=case.id,
        document_id=uuid.uuid4(),
        quote="Договор займа заключён 10.01.2024, денежные средства переданы.",
    )
    await _add_span(
        session,
        case_id=case.id,
        document_id=uuid.uuid4(),
        quote="Возврат долга по расписке произведён 25.02.2024.",
    )

    trace = await load_case_trace_context(session, case.id)

    assert trace["provenance"]["synthetic_date_facts_count"] == 0
    assert not any(f.get("source") == "trace_context_deterministic" for f in trace["facts"])

    decision = resolve_norm_as_of_from_trace("ст. 395 ГК РФ", trace)
    assert decision.as_of is None
    assert decision.reason in {
        "material_date_missing",
        "material_date_conflict",
        "material_date_ambiguous",
    }


@pytest.mark.asyncio
async def test_single_span_with_two_material_dates_does_not_pick_one(
    session: AsyncSession,
) -> None:
    case = await _make_case(session)
    # В одном фрагменте две разные даты материальных действий — безопасно не выбирать.
    await _add_span(
        session,
        case_id=case.id,
        document_id=uuid.uuid4(),
        quote="Оплата произведена 10.01.2024, а возврат части суммы выполнен 20.02.2024.",
    )

    trace = await load_case_trace_context(session, case.id)

    synthetic = [f for f in trace["facts"] if f.get("source") == "trace_context_deterministic"]
    assert synthetic == []
    assert trace["provenance"]["synthetic_date_facts_count"] == 0

    decision = resolve_norm_as_of_from_trace("ст. 395 ГК РФ", trace)
    assert decision.as_of is None


@pytest.mark.asyncio
async def test_no_source_spans_gives_honest_none_marker(session: AsyncSession) -> None:
    case = await _make_case(session)
    # Нет источников/цитат — нет даты. Система не должна выдумывать.
    trace = await load_case_trace_context(session, case.id)

    assert trace["provenance"]["spans_count"] == 0
    assert trace["provenance"]["facts_count"] == 0
    assert trace["provenance"]["synthetic_date_facts_count"] == 0
    assert trace["provenance"]["traceable"] is False

    decision = resolve_norm_as_of_from_trace("ст. 395 ГК РФ", trace)
    assert decision.status == "date_unresolved"
    assert decision.reason == "material_date_missing"
    assert decision.as_of is None


@pytest.mark.asyncio
async def test_deduplication_same_date_type_document_and_word_boundaries(
    session: AsyncSession,
) -> None:
    case = await _make_case(session)
    document_id = uuid.uuid4()
    # Дубликат того же события в том же документе не должен плодить synthetic-факты.
    await _add_span(
        session,
        case_id=case.id,
        document_id=document_id,
        quote="Оплата по договору займа получена 15.03.2024 по квитанции №1.",
    )
    await _add_span(
        session,
        case_id=case.id,
        document_id=document_id,
        quote="Оплата по договору займа получена 15.03.2024 по квитанции №1 (копия).",
    )
    # Похожий на дату мусор с лишней цифрой не должен матчиться.
    await _add_span(
        session,
        case_id=case.id,
        document_id=uuid.uuid4(),
        quote="Оплата по договору подтверждена номером 132.12.2024 без даты события.",
    )

    trace = await load_case_trace_context(session, case.id)

    synthetic = [f for f in trace["facts"] if f.get("source") == "trace_context_deterministic"]
    # Два первых спана дедуплицируются по (date, type, document_id); третий не даёт валидной даты.
    assert len(synthetic) == 1
    assert synthetic[0]["event_date"] == "2024-03-15"
    assert trace["provenance"]["synthetic_date_facts_count"] == 1

    decision = resolve_norm_as_of_from_trace("ст. 395 ГК РФ", trace)
    assert decision.status == "resolved"
    assert decision.as_of is not None
    assert decision.as_of.isoformat() == "2024-03-15"
