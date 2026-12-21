from __future__ import annotations

import uuid

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.models.entities import Base, Case, CaseEvidenceSpan
from app.services.case_trace_context import load_case_trace_context
from app.services.norm_as_of import resolve_as_of_for_norm
from app.verification.norm_date import resolve_norm_as_of_from_trace


@pytest_asyncio.fixture
async def session(tmp_path) -> AsyncSession:
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{(tmp_path / 'material_date_trace.db').as_posix()}"
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as s:
        yield s
    await engine.dispose()


async def _make_case(session: AsyncSession) -> Case:
    case = Case(case_number="2-115/2026", court_name="Районный суд", case_type="civil", category="debt")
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
        source_ref="doc-1",
        page_number=1,
        quote=quote,
        text_hash="h",
        extraction_method="ingestion.span",
        status="extracted",
        metadata_json={"source": "ingestion_span"},
    )
    session.add(span)
    await session.flush()
    return span


@pytest.mark.asyncio
async def test_trace_context_extracts_material_date_from_payment_span(session: AsyncSession) -> None:
    case = await _make_case(session)
    document_id = uuid.uuid4()
    span = await _add_span(
        session,
        case_id=case.id,
        document_id=document_id,
        quote="Платёж по договору займа получен 15.03.2024 в сумме 50000 руб.",
    )

    trace = await load_case_trace_context(session, case.id)

    assert trace["provenance"]["facts_count"] >= 1
    assert trace["provenance"]["synthetic_date_facts_count"] >= 1
    facts = trace["facts"]
    material = [f for f in facts if f.get("event_date") == "2024-03-15"]
    assert material, "должен быть факт с датой события из текста документа"
    fact = material[0]
    assert fact["source"] == "trace_context_deterministic"
    assert fact["fact_type"] in {"payment", "debt", "contract", "material_event"}
    assert fact["evidence_span_ids"] == [str(span.id)]
    assert fact["metadata"]["document_id"] == str(document_id)
    assert "15.03.2024" in fact["metadata"]["quote"]

    decision = resolve_norm_as_of_from_trace("ст. 395 ГК РФ", trace)
    assert decision.status == "resolved"
    assert decision.as_of is not None
    assert decision.as_of.isoformat() == "2024-03-15"
    assert decision.reason != "material_date_missing"


@pytest.mark.asyncio
async def test_trace_context_does_not_invent_date_when_document_has_no_date(
    session: AsyncSession,
) -> None:
    case = await _make_case(session)
    await _add_span(
        session,
        case_id=case.id,
        quote="Платёж по договору займа получен в полном объёме, сумма указана в квитанции.",
    )

    trace = await load_case_trace_context(session, case.id)

    assert trace["provenance"]["synthetic_date_facts_count"] == 0
    assert all(f.get("event_date") is None for f in trace["facts"])

    decision = resolve_norm_as_of_from_trace("ст. 395 ГК РФ", trace)
    assert decision.status == "date_unresolved"
    assert decision.reason == "material_date_missing"
    assert decision.as_of is None


@pytest.mark.asyncio
async def test_trace_context_does_not_guess_when_dates_are_ambiguous(session: AsyncSession) -> None:
    case = await _make_case(session)
    await _add_span(
        session,
        case_id=case.id,
        document_id=uuid.uuid4(),
        quote="Оплата по договору произведена 10.01.2024 по квитанции.",
    )
    await _add_span(
        session,
        case_id=case.id,
        document_id=uuid.uuid4(),
        quote="Оплата по договору произведена 20.02.2024 по квитанции.",
    )

    trace = await load_case_trace_context(session, case.id)

    # Разные даты материальных событий без подтверждённого выбора — не подставляем.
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
async def test_trace_context_exposes_event_mentions_and_counts(session: AsyncSession) -> None:
    case = await _make_case(session)
    trace = await load_case_trace_context(session, case.id)

    assert "event_mentions" in trace
    assert trace["event_mentions"] == []
    assert trace["provenance"]["event_mentions_count"] == 0
    assert trace["provenance"]["case_events_count"] == 0


@pytest.mark.asyncio
async def test_synthetic_fact_is_compatible_with_resolve_as_of_for_norm() -> None:
    # Проверка формата без БД: факт-словарь как в trace context.
    facts = [
        {
            "fact_id": "trace:span_date:2024-03-15:payment:abcd",
            "fact_type": "payment",
            "status": "extracted",
            "source": "trace_context_deterministic",
            "event_date": "2024-03-15",
        }
    ]
    decision = resolve_as_of_for_norm(
        norm_ref="ст. 333 ГК РФ",
        facts=facts,
        mentions=[],
        procedural_dates={},
    )
    assert decision.status == "resolved"
    assert decision.as_of is not None
    assert decision.as_of.isoformat() == "2024-03-15"


@pytest.mark.asyncio
async def test_trace_context_does_not_use_date_without_material_event_binding(
    session: AsyncSession,
) -> None:
    case = await _make_case(session)
    await _add_span(
        session,
        case_id=case.id,
        quote="Протокол судебного заседания от 15.03.2024. Стороны явились.",
    )

    trace = await load_case_trace_context(session, case.id)

    # Дата есть, но это не материальное событие (оплата/получение/договор) — не подставляем.
    assert trace["provenance"]["synthetic_date_facts_count"] == 0
    decision = resolve_norm_as_of_from_trace("ст. 395 ГК РФ", trace)
    assert decision.as_of is None
    assert decision.reason == "material_date_missing"
