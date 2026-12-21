from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.models.entities import (
    Base,
    Case,
    CaseEvidenceSpan,
    CaseFact,
    CaseFactEvidenceLink,
)
from app.services.case_evidence_trace import dual_write_fact_registry


class _Source:
    def __init__(self, *, document_id: str, page: int | None, quote: str) -> None:
        self.document_id = document_id
        self.page = page
        self.quote = quote

    def model_dump(self, mode: str = "json") -> dict[str, object]:
        return {
            "document_id": self.document_id,
            "page": self.page,
            "paragraph": None,
            "quote": self.quote,
        }


class _Fact:
    def __init__(self, *, fact_type: str, value: str, quote: str, page: int | None = 1, doc: str = "doc-1") -> None:
        self.fact_type = fact_type
        self.value = value
        self.fact_id = str(uuid.uuid4())
        self.party = "plaintiff"
        self.status = SimpleNamespace(value="source_matched")
        self.confidence = 0.9
        self.source = _Source(document_id=doc, page=page, quote=quote)


class _Registry:
    def __init__(self, facts: list[_Fact]) -> None:
        self.facts = facts
        self.amounts: list[object] = []
        self.dates: list[object] = []


@pytest_asyncio.fixture
async def session(tmp_path) -> AsyncSession:
    engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'trace_links.db').as_posix()}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as s:
        yield s
    await engine.dispose()


async def _make_case(session: AsyncSession) -> Case:
    case = Case(case_number="A-1", court_name="Court", case_type="civil", category="test")
    session.add(case)
    await session.flush()
    return case


async def _add_span(
    session: AsyncSession,
    *,
    case_id: uuid.UUID,
    quote: str,
    page_number: int | None = 1,
    source_ref: str = "doc-1",
) -> CaseEvidenceSpan:
    span = CaseEvidenceSpan(
        case_id=case_id,
        source_ref=source_ref,
        page_number=page_number,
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
async def test_exact_link_created_and_fact_has_span_id(session: AsyncSession) -> None:
    case = await _make_case(session)
    span = await _add_span(session, case_id=case.id, quote="Ответчик оплатил 100 рублей.", page_number=1)
    registry = _Registry([_Fact(fact_type="payment", value="100", quote="оплатил 100 рублей", page=1)])
    settings = SimpleNamespace(case_ingest_enabled=True, case_fact_evidence_linking_enabled=True)

    res = await dual_write_fact_registry(session, case.id, registry, settings=settings)

    assert res["enabled"] == 1
    assert res["links_created"] == 1
    facts = list((await session.execute(select(CaseFact).where(CaseFact.case_id == case.id))).scalars().all())
    assert len(facts) == 1
    assert facts[0].evidence_span_ids == [str(span.id)]
    links = list((await session.execute(select(CaseFactEvidenceLink))).scalars().all())
    assert len(links) == 1
    assert links[0].quote_match_status == "exact"
    assert links[0].link_role == "supports"
    assert links[0].evidence_span_id == span.id
    assert links[0].fact_id == facts[0].id


@pytest.mark.asyncio
async def test_normalized_match_creates_unverified_link(session: AsyncSession) -> None:
    case = await _make_case(session)
    await _add_span(
        session,
        case_id=case.id,
        quote='Он сказал: "оплатил   100   рублей" вчера.',
        page_number=1,
    )
    registry = _Registry(
        [_Fact(fact_type="payment", value="100", quote="«оплатил 100 рублей»", page=1)]
    )
    settings = SimpleNamespace(case_ingest_enabled=True, case_fact_evidence_linking_enabled=True)

    res = await dual_write_fact_registry(session, case.id, registry, settings=settings)

    assert res["links_created"] == 1
    links = list((await session.execute(select(CaseFactEvidenceLink))).scalars().all())
    assert len(links) == 1
    # normalized must not be auto-confirmed
    assert links[0].quote_match_status == "unverified"
    assert links[0].metadata_json["resolver_method"] == "normalized"


@pytest.mark.asyncio
async def test_no_candidate_no_link(session: AsyncSession) -> None:
    case = await _make_case(session)
    await _add_span(session, case_id=case.id, quote="Совсем другой текст.", page_number=1)
    registry = _Registry([_Fact(fact_type="payment", value="100", quote="оплатил 100 рублей", page=1)])
    settings = SimpleNamespace(case_ingest_enabled=True, case_fact_evidence_linking_enabled=True)

    res = await dual_write_fact_registry(session, case.id, registry, settings=settings)

    assert res["links_created"] == 0
    facts = list((await session.execute(select(CaseFact).where(CaseFact.case_id == case.id))).scalars().all())
    assert facts[0].evidence_span_ids == []
    links = list((await session.execute(select(CaseFactEvidenceLink))).scalars().all())
    assert links == []


@pytest.mark.asyncio
async def test_flag_off_no_links(session: AsyncSession) -> None:
    case = await _make_case(session)
    await _add_span(session, case_id=case.id, quote="Ответчик оплатил 100 рублей.", page_number=1)
    registry = _Registry([_Fact(fact_type="payment", value="100", quote="оплатил 100 рублей", page=1)])
    settings = SimpleNamespace(case_ingest_enabled=True, case_fact_evidence_linking_enabled=False)

    res = await dual_write_fact_registry(session, case.id, registry, settings=settings)

    assert res["enabled"] == 1
    assert res.get("links_created", 0) == 0
    links = list((await session.execute(select(CaseFactEvidenceLink))).scalars().all())
    assert links == []
    facts = list((await session.execute(select(CaseFact).where(CaseFact.case_id == case.id))).scalars().all())
    assert facts[0].evidence_span_ids == []


@pytest.mark.asyncio
async def test_idempotent_rerun_no_duplicate_links(session: AsyncSession) -> None:
    case = await _make_case(session)
    span = await _add_span(session, case_id=case.id, quote="Ответчик оплатил 100 рублей.", page_number=1)
    registry = _Registry([_Fact(fact_type="payment", value="100", quote="оплатил 100 рублей", page=1)])
    settings = SimpleNamespace(case_ingest_enabled=True, case_fact_evidence_linking_enabled=True)

    await dual_write_fact_registry(session, case.id, registry, settings=settings)
    await dual_write_fact_registry(session, case.id, registry, settings=settings)

    links = list((await session.execute(select(CaseFactEvidenceLink))).scalars().all())
    # replace_for_case_source recreates facts; old links cascade-deleted; only 1 link remains
    assert len(links) == 1
    facts = list((await session.execute(select(CaseFact).where(CaseFact.case_id == case.id))).scalars().all())
    assert len(facts) == 1
    assert facts[0].evidence_span_ids == [str(span.id)]


@pytest.mark.asyncio
async def test_wrong_case_span_not_linked(session: AsyncSession) -> None:
    case1 = await _make_case(session)
    case2 = Case(case_number="B-2", court_name="Court", case_type="civil", category="test")
    session.add(case2)
    await session.flush()
    # span belongs to case2, fact belongs to case1
    await _add_span(session, case_id=case2.id, quote="Ответчик оплатил 100 рублей.", page_number=1)
    registry = _Registry([_Fact(fact_type="payment", value="100", quote="оплатил 100 рублей", page=1)])
    settings = SimpleNamespace(case_ingest_enabled=True, case_fact_evidence_linking_enabled=True)

    res = await dual_write_fact_registry(session, case1.id, registry, settings=settings)

    assert res["links_created"] == 0
    links = list((await session.execute(select(CaseFactEvidenceLink))).scalars().all())
    assert links == []
