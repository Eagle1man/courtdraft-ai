"""Интеграционные тесты: Dispute/Contradiction (Phase 4/5, D3 contract).

Адаптировано под фактический чистый API:
- dispute_analyzer: PartyPositionInput, analyze_disputes(...) -> DisputeAnalysisResult
- contradiction_detector: detect_contradictions(...) -> list[ContradictionCandidate]

Persistence (CasePartyPosition/CaseDispute/links/CaseContradiction) создаётся
напрямую через ORM session.add/flush, потому что DB-сервисного слоя ещё нет.
Сеть/LLM/GPU не используются.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.config import Settings
from app.db.session import create_all, create_engine_and_session, drop_all
from app.models.entities import (
    Case,
    CaseContradiction,
    CaseDispute,
    CaseDisputeContradictionLink,
    CaseDisputeEvidenceLink,
    CaseDisputeFactLink,
    CaseDisputePositionLink,
    CaseDocument,
    CaseEvidenceSpan,
    CaseFact,
    CasePartyPosition,
    CasePartyPositionEvidenceLink,
    CasePartyPositionFactLink,
)
from app.services.contradiction_detector import ContradictionCandidate, detect_contradictions
from app.services.dispute_analyzer import PartyPositionInput, analyze_disputes


def _settings_for(url: str) -> Settings:
    return Settings(database_url=url)


@pytest_asyncio.fixture
async def engine(tmp_path: Path) -> AsyncIterator[AsyncEngine]:
    db_file = tmp_path / "dispute_contradiction_integration.db"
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


async def _make_case(session: AsyncSession, *, number: str = "CASE-D-1") -> Case:
    case = Case(case_number=number, court_name="АС Тест", case_type="civil")
    session.add(case)
    await session.flush()
    return case


async def _make_document(
    session: AsyncSession,
    *,
    case_id: uuid.UUID,
    filename: str = "claim.txt",
    text: str = "Текст документа.",
) -> CaseDocument:
    doc = CaseDocument(
        case_id=case_id,
        filename=filename,
        document_type="CLAIM",
        mime_type="text/plain",
        page_count=1,
        text=text,
        sha256="b" * 64,
    )
    session.add(doc)
    await session.flush()
    return doc


async def _make_span(
    session: AsyncSession,
    *,
    case_id: uuid.UUID,
    document_id: uuid.UUID | None = None,
    quote: str,
    source_ref: str = "claim.txt",
    page_number: int = 1,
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


async def _make_fact(
    session: AsyncSession,
    *,
    case_id: uuid.UUID,
    fact_type: str = "debt_amount",
    value: dict[str, object] | None = None,
    status: str = "extracted",
    evidence_span_ids: list[str] | None = None,
    party_role: str | None = None,
) -> CaseFact:
    fact = CaseFact(
        case_id=case_id,
        fact_type=fact_type,
        normalized_value=value or {"amount": "120000", "currency": "RUB"},
        source="fact_registry",
        status=status,
        party_role=party_role,
        evidence_span_ids=evidence_span_ids or [],
        legacy_source={},
    )
    session.add(fact)
    await session.flush()
    return fact


async def _persist_party_position(
    session: AsyncSession,
    *,
    case_id: uuid.UUID,
    party_role: str,
    position_kind: str,
    assertion_text: str,
    source_quote: str,
    document_id: uuid.UUID | None,
    primary_evidence_span_id: uuid.UUID | None,
    evidence_span_ids: list[uuid.UUID],
    fact_ids: list[uuid.UUID],
    status: str = "extracted",
    confidence: float | None = None,
) -> CasePartyPosition:
    """DB-persistence helper (эмулирует отсутствующий DB-service слой)."""
    # Cross-case guard: проверяем, что все ссылки принадлежат делу.
    for span_id in [primary_evidence_span_id, *evidence_span_ids]:
        if span_id is None:
            continue
        span = await session.get(CaseEvidenceSpan, span_id)
        if span is None or span.case_id != case_id:
            raise ValueError("evidence span does not belong to case")
    if document_id is not None:
        doc = await session.get(CaseDocument, document_id)
        if doc is None or doc.case_id != case_id:
            raise ValueError("document does not belong to case")
    for fact_id in fact_ids:
        fact = await session.get(CaseFact, fact_id)
        if fact is None or fact.case_id != case_id:
            raise ValueError("fact does not belong to case")

    # Простая idempotency по естественному ключу контракта.
    existing_stmt = select(CasePartyPosition).where(
        CasePartyPosition.case_id == case_id,
        CasePartyPosition.party_role == party_role,
        CasePartyPosition.position_kind == position_kind,
        CasePartyPosition.assertion_text == assertion_text,
    )
    existing = (await session.execute(existing_stmt)).scalars().first()
    if existing is not None:
        position = existing
    else:
        position = CasePartyPosition(
            case_id=case_id,
            party_role=party_role,
            position_kind=position_kind,
            side=party_role,
            assertion_text=assertion_text,
            source_quote=source_quote or None,
            status=status,
            confidence=confidence,
            document_id=document_id,
            primary_evidence_span_id=primary_evidence_span_id,
            metadata_json={},
        )
        session.add(position)
        await session.flush()

    for span_id in evidence_span_ids:
        stmt = select(CasePartyPositionEvidenceLink).where(
            CasePartyPositionEvidenceLink.case_id == case_id,
            CasePartyPositionEvidenceLink.position_id == position.id,
            CasePartyPositionEvidenceLink.evidence_span_id == span_id,
            CasePartyPositionEvidenceLink.link_role == "source",
        )
        if (await session.execute(stmt)).scalars().first() is None:
            session.add(
                CasePartyPositionEvidenceLink(
                    case_id=case_id,
                    position_id=position.id,
                    evidence_span_id=span_id,
                    link_role="source",
                )
            )
    for fact_id in fact_ids:
        stmt = select(CasePartyPositionFactLink).where(
            CasePartyPositionFactLink.case_id == case_id,
            CasePartyPositionFactLink.position_id == position.id,
            CasePartyPositionFactLink.fact_id == fact_id,
            CasePartyPositionFactLink.link_role == "asserts",
        )
        if (await session.execute(stmt)).scalars().first() is None:
            session.add(
                CasePartyPositionFactLink(
                    case_id=case_id,
                    position_id=position.id,
                    fact_id=fact_id,
                    link_role="asserts",
                )
            )
    await session.flush()
    return position


async def _persist_dispute_candidate(
    session: AsyncSession,
    *,
    candidate: Any,
    position_rows: list[CasePartyPosition],
) -> CaseDispute:
    stmt = select(CaseDispute).where(
        CaseDispute.case_id == uuid.UUID(candidate.case_id),
        CaseDispute.dispute_key == candidate.dispute_key,
    )
    existing = (await session.execute(stmt)).scalars().first()
    if existing is None:
        dispute = CaseDispute(
            case_id=uuid.UUID(candidate.case_id),
            dispute_key=candidate.dispute_key,
            title=candidate.subject_matter[:255],
            description=candidate.summary,
            dispute_type=candidate.dispute_type,
            status=candidate.status,
            confidence=candidate.confidence,
            review_required=candidate.review_required,
            metadata_json={
                **dict(candidate.metadata),
                "unresolved_questions": list(candidate.unresolved_questions),
                "detection_method": candidate.detection_method,
                "source_basis": candidate.source_basis,
            },
        )
        session.add(dispute)
        await session.flush()
    else:
        existing.status = candidate.status
        existing.confidence = candidate.confidence
        existing.description = candidate.summary
        existing.review_required = candidate.review_required
        existing.metadata_json = {
            **dict(candidate.metadata),
            "unresolved_questions": list(candidate.unresolved_questions),
            "detection_method": candidate.detection_method,
            "source_basis": candidate.source_basis,
        }
        dispute = existing
        await session.flush()

    positions_by_id = {str(p.id): p for p in position_rows}
    for pos_id in candidate.position_ids:
        pos = positions_by_id.get(pos_id)
        if pos is None:
            continue
        link_stmt = select(CaseDisputePositionLink).where(
            CaseDisputePositionLink.case_id == dispute.case_id,
            CaseDisputePositionLink.dispute_id == dispute.id,
            CaseDisputePositionLink.position_id == pos.id,
        )
        if (await session.execute(link_stmt)).scalars().first() is None:
            session.add(
                CaseDisputePositionLink(
                    case_id=dispute.case_id,
                    dispute_id=dispute.id,
                    position_id=pos.id,
                    side=pos.party_role,
                )
            )

    for fact_id in candidate.fact_ids:
        link_stmt = select(CaseDisputeFactLink).where(
            CaseDisputeFactLink.case_id == dispute.case_id,
            CaseDisputeFactLink.dispute_id == dispute.id,
            CaseDisputeFactLink.fact_id == uuid.UUID(fact_id),
            CaseDisputeFactLink.link_role == "subject",
        )
        if (await session.execute(link_stmt)).scalars().first() is None:
            session.add(
                CaseDisputeFactLink(
                    case_id=dispute.case_id,
                    dispute_id=dispute.id,
                    fact_id=uuid.UUID(fact_id),
                    link_role="subject",
                )
            )

    for evidence_id in candidate.evidence_ids:
        link_stmt = select(CaseDisputeEvidenceLink).where(
            CaseDisputeEvidenceLink.case_id == dispute.case_id,
            CaseDisputeEvidenceLink.dispute_id == dispute.id,
            CaseDisputeEvidenceLink.evidence_span_id == uuid.UUID(evidence_id),
            CaseDisputeEvidenceLink.link_role == "supporting",
        )
        if (await session.execute(link_stmt)).scalars().first() is None:
            session.add(
                CaseDisputeEvidenceLink(
                    case_id=dispute.case_id,
                    dispute_id=dispute.id,
                    evidence_span_id=uuid.UUID(evidence_id),
                    link_role="supporting",
                )
            )
    await session.flush()
    return dispute


def _ref_to_text(ref: dict[str, Any]) -> str:
    # Модель хранит source_*_ref как VARCHAR(500); сервис отдаёт dict.
    kind = str(ref.get("kind") or "ref")
    ref_id = str(ref.get("id") or "")
    case_id = str(ref.get("case_id") or "")
    compact = f"{kind}:{ref_id}" if ref_id else kind
    if case_id:
        compact = f"{compact}@{case_id}"
    return compact[:500]


async def _persist_contradiction_candidate(
    session: AsyncSession,
    *,
    candidate: ContradictionCandidate,
) -> CaseContradiction:
    stmt = select(CaseContradiction).where(
        CaseContradiction.case_id == uuid.UUID(candidate.case_id),
        CaseContradiction.contradiction_key == candidate.contradiction_key,
    )
    existing = (await session.execute(stmt)).scalars().first()
    source_a_ref = _ref_to_text(dict(candidate.source_a_ref))
    source_b_ref = _ref_to_text(dict(candidate.source_b_ref))
    if existing is None:
        row = CaseContradiction(
            case_id=uuid.UUID(candidate.case_id),
            contradiction_key=candidate.contradiction_key,
            fact_id_a=uuid.UUID(candidate.fact_id_a) if candidate.fact_id_a else None,
            fact_id_b=uuid.UUID(candidate.fact_id_b) if candidate.fact_id_b else None,
            evidence_id_a=uuid.UUID(candidate.evidence_id_a) if candidate.evidence_id_a else None,
            evidence_id_b=uuid.UUID(candidate.evidence_id_b) if candidate.evidence_id_b else None,
            relation_type=candidate.relation_type,
            detection_method=candidate.detection_method,
            confidence=candidate.confidence,
            status=candidate.status,
            review_required=candidate.review_required,
            source_a_ref=source_a_ref,
            source_b_ref=source_b_ref,
            metadata_json={
                **dict(candidate.metadata),
                "explanation_human": candidate.explanation_human,
                "source_a_ref_raw": dict(candidate.source_a_ref),
                "source_b_ref_raw": dict(candidate.source_b_ref),
            },
        )
        session.add(row)
        await session.flush()
        return row

    existing.status = candidate.status
    existing.confidence = candidate.confidence
    existing.review_required = candidate.review_required
    existing.source_a_ref = source_a_ref
    existing.source_b_ref = source_b_ref
    existing.metadata_json = {
        **dict(candidate.metadata),
        "explanation_human": candidate.explanation_human,
        "source_a_ref_raw": dict(candidate.source_a_ref),
        "source_b_ref_raw": dict(candidate.source_b_ref),
    }
    await session.flush()
    return existing


class TestDisputeContradictionIntegration:
    async def test_persist_party_positions_and_dispute_links(
        self, session: AsyncSession
    ) -> None:
        case = await _make_case(session)
        doc = await _make_document(session, case_id=case.id)
        quote = "Истец просит взыскать 120 000 руб. задолженности."
        span = await _make_span(session, case_id=case.id, document_id=doc.id, quote=quote)
        fact = await _make_fact(session, case_id=case.id, value={"amount": "120000"})
        await session.commit()

        position = await _persist_party_position(
            session,
            case_id=case.id,
            party_role="plaintiff",
            position_kind="claim",
            assertion_text="Взыскать задолженность 120 000 руб.",
            source_quote=quote,
            document_id=doc.id,
            primary_evidence_span_id=span.id,
            evidence_span_ids=[span.id],
            fact_ids=[fact.id],
            confidence=0.9,
        )
        await session.commit()

        stored = await session.get(CasePartyPosition, position.id)
        assert stored is not None
        assert stored.case_id == case.id
        assert stored.party_role == "plaintiff"
        assert stored.position_kind == "claim"
        assert stored.primary_evidence_span_id == span.id
        assert stored.document_id == doc.id
        assert "120 000" in (stored.assertion_text or "")

        evidence_links = list(
            (
                await session.execute(
                    select(CasePartyPositionEvidenceLink).where(
                        CasePartyPositionEvidenceLink.case_id == case.id,
                        CasePartyPositionEvidenceLink.position_id == position.id,
                    )
                )
            )
            .scalars()
            .all()
        )
        assert evidence_links
        assert {link.evidence_span_id for link in evidence_links} == {span.id}

        fact_links = list(
            (
                await session.execute(
                    select(CasePartyPositionFactLink).where(
                        CasePartyPositionFactLink.case_id == case.id,
                        CasePartyPositionFactLink.position_id == position.id,
                    )
                )
            )
            .scalars()
            .all()
        )
        assert fact_links
        assert {link.fact_id for link in fact_links} == {fact.id}

    async def test_dispute_candidate_with_two_sides(self, session: AsyncSession) -> None:
        case = await _make_case(session, number="CASE-D-2SIDES")
        doc = await _make_document(session, case_id=case.id, filename="case.txt")
        plaintiff_quote = "Истец указывает, что ответчик не оплатил 120 000 руб."
        defendant_quote = "Ответчик указывает, что задолженность погашена полностью."
        span_plaintiff = await _make_span(
            session,
            case_id=case.id,
            document_id=doc.id,
            quote=plaintiff_quote,
            source_ref="claim.txt",
        )
        span_defendant = await _make_span(
            session,
            case_id=case.id,
            document_id=doc.id,
            quote=defendant_quote,
            source_ref="response.txt",
            page_number=2,
        )
        fact = await _make_fact(session, case_id=case.id)
        await session.commit()

        pos_plaintiff = await _persist_party_position(
            session,
            case_id=case.id,
            party_role="plaintiff",
            position_kind="claim",
            assertion_text="Долг 120 000 руб. не оплачен.",
            source_quote=plaintiff_quote,
            document_id=doc.id,
            primary_evidence_span_id=span_plaintiff.id,
            evidence_span_ids=[span_plaintiff.id],
            fact_ids=[fact.id],
            confidence=0.9,
        )
        pos_defendant = await _persist_party_position(
            session,
            case_id=case.id,
            party_role="defendant",
            position_kind="objection",
            assertion_text="Задолженность погашена полностью.",
            source_quote=defendant_quote,
            document_id=doc.id,
            primary_evidence_span_id=span_defendant.id,
            evidence_span_ids=[span_defendant.id],
            fact_ids=[fact.id],
            confidence=0.9,
        )
        await session.commit()

        positions = [
            PartyPositionInput(
                position_id=str(pos_plaintiff.id),
                case_id=str(case.id),
                party_role="plaintiff",
                position_kind="claim",
                subject_key="debt_amount",
                subject_matter="Сумма задолженности",
                text=pos_plaintiff.assertion_text or "",
                evidence_ids=(str(span_plaintiff.id),),
                fact_ids=(str(fact.id),),
                dispute_type="factual",
            ),
            PartyPositionInput(
                position_id=str(pos_defendant.id),
                case_id=str(case.id),
                party_role="defendant",
                position_kind="objection",
                subject_key="debt_amount",
                subject_matter="Сумма задолженности",
                text=pos_defendant.assertion_text or "",
                evidence_ids=(str(span_defendant.id),),
                fact_ids=(str(fact.id),),
                dispute_type="factual",
            ),
        ]

        result = analyze_disputes(positions, facts=[fact], evidence=[span_plaintiff, span_defendant])
        assert result.case_id == str(case.id)
        assert result.candidates, "analyzer должен сформировать dispute-кандидат для двух сторон"
        candidate = result.candidates[0]
        assert candidate.status in {"disputed", "partially_disputed", "conflicting_evidence"}
        assert candidate.review_required is True
        assert set(candidate.participant_roles) >= {"plaintiff", "defendant"}

        dispute = await _persist_dispute_candidate(
            session, candidate=candidate, position_rows=[pos_plaintiff, pos_defendant]
        )
        await session.commit()

        position_links = list(
            (
                await session.execute(
                    select(CaseDisputePositionLink).where(
                        CaseDisputePositionLink.case_id == case.id,
                        CaseDisputePositionLink.dispute_id == dispute.id,
                    )
                )
            )
            .scalars()
            .all()
        )
        sides = {link.side for link in position_links}
        assert {"plaintiff", "defendant"}.issubset(sides)
        assert len({link.position_id for link in position_links}) >= 2

        fact_links = list(
            (
                await session.execute(
                    select(CaseDisputeFactLink).where(
                        CaseDisputeFactLink.case_id == case.id,
                        CaseDisputeFactLink.dispute_id == dispute.id,
                    )
                )
            )
            .scalars()
            .all()
        )
        evidence_links = list(
            (
                await session.execute(
                    select(CaseDisputeEvidenceLink).where(
                        CaseDisputeEvidenceLink.case_id == case.id,
                        CaseDisputeEvidenceLink.dispute_id == dispute.id,
                    )
                )
            )
            .scalars()
            .all()
        )
        assert fact_links or evidence_links

    async def test_contradiction_links_created(self, session: AsyncSession) -> None:
        case = await _make_case(session, number="CASE-D-CONTRA")
        doc = await _make_document(session, case_id=case.id, filename="amounts.txt")
        span_a = await _make_span(
            session,
            case_id=case.id,
            document_id=doc.id,
            quote="Сумма задолженности составляет 120 000 руб.",
            source_ref="claim.txt",
        )
        span_b = await _make_span(
            session,
            case_id=case.id,
            document_id=doc.id,
            quote="Сумма задолженности составляет 80 000 руб.",
            source_ref="response.txt",
            page_number=2,
        )
        fact_a = await _make_fact(
            session,
            case_id=case.id,
            fact_type="debt_amount",
            value={"amount": "120000", "currency": "RUB", "subject_key": "debt_amount"},
            evidence_span_ids=[str(span_a.id)],
        )
        fact_b = await _make_fact(
            session,
            case_id=case.id,
            fact_type="debt_amount",
            value={"amount": "80000", "currency": "RUB", "subject_key": "debt_amount"},
            evidence_span_ids=[str(span_b.id)],
        )
        await session.commit()

        contradictions = detect_contradictions(facts=[fact_a, fact_b], events=[], evidence=[])
        assert contradictions, "должен быть найдено противоречие по сумме"
        candidate = contradictions[0]
        assert candidate.case_id == str(case.id)
        assert candidate.relation_type in {"CONTRADICTS", "INCONSISTENT", "QUANTITATIVE"}
        assert candidate.review_required is True
        assert candidate.status in {"open", "needs_context", "confirmed", "candidate"}
        assert candidate.fact_id_a is not None or candidate.evidence_id_a is not None
        assert candidate.fact_id_b is not None or candidate.evidence_id_b is not None

        contradiction = await _persist_contradiction_candidate(session, candidate=candidate)
        dispute = CaseDispute(
            case_id=case.id,
            dispute_key="dispute:debt_amount",
            title="Сумма задолженности",
            description="Противоречие по сумме задолженности.",
            dispute_type="factual",
            status="conflicting_evidence",
            confidence=0.7,
            review_required=True,
            metadata_json={},
        )
        session.add(dispute)
        await session.flush()
        session.add(
            CaseDisputeContradictionLink(
                case_id=case.id,
                dispute_id=dispute.id,
                contradiction_id=contradiction.id,
            )
        )
        await session.commit()

        stored_links = list(
            (
                await session.execute(
                    select(CaseDisputeContradictionLink).where(
                        CaseDisputeContradictionLink.case_id == case.id,
                        CaseDisputeContradictionLink.contradiction_id == contradiction.id,
                    )
                )
            )
            .scalars()
            .all()
        )
        assert stored_links
        assert all(link.case_id == case.id for link in stored_links)

    async def test_missing_evidence_marks_review(self, session: AsyncSession) -> None:
        case = await _make_case(session, number="CASE-D-NO-EVID")
        await session.commit()

        position = await _persist_party_position(
            session,
            case_id=case.id,
            party_role="plaintiff",
            position_kind="claim",
            assertion_text="Просит взыскать долг.",
            source_quote="",
            document_id=None,
            primary_evidence_span_id=None,
            evidence_span_ids=[],
            fact_ids=[],
            status="review_required",
            confidence=0.2,
        )
        await session.commit()

        stored = await session.get(CasePartyPosition, position.id)
        assert stored is not None
        assert stored.status in {"extracted", "review_required", "rejected"}
        assert stored.status != "human_verified"
        assert stored.primary_evidence_span_id is None

        result = analyze_disputes(
            [
                PartyPositionInput(
                    position_id=str(position.id),
                    case_id=str(case.id),
                    party_role="plaintiff",
                    position_kind="claim",
                    subject_key="debt",
                    subject_matter="Долг",
                    text=position.assertion_text or "",
                    evidence_ids=(),
                    fact_ids=(),
                )
            ],
            facts=[],
            evidence=[],
        )
        assert result.candidates
        candidate = result.candidates[0]
        assert candidate.status == "insufficient_information"
        assert candidate.review_required is True

    async def test_cross_case_reject(self, session: AsyncSession) -> None:
        case_a = await _make_case(session, number="CASE-D-A")
        case_b = await _make_case(session, number="CASE-D-B")
        doc_b = await _make_document(session, case_id=case_b.id, filename="b.txt")
        span_b = await _make_span(
            session,
            case_id=case_b.id,
            document_id=doc_b.id,
            quote="Чужой спан другого дела.",
            source_ref="b.txt",
        )
        fact_b = await _make_fact(session, case_id=case_b.id)
        await session.commit()

        with pytest.raises(ValueError):
            await _persist_party_position(
                session,
                case_id=case_a.id,
                party_role="plaintiff",
                position_kind="claim",
                assertion_text="Позиция дела A с чужим evidence.",
                source_quote="Чужой спан другого дела.",
                document_id=doc_b.id,
                primary_evidence_span_id=span_b.id,
                evidence_span_ids=[span_b.id],
                fact_ids=[fact_b.id],
                confidence=0.8,
            )

        await session.rollback()

        with pytest.raises(ValueError):
            analyze_disputes(
                [
                    PartyPositionInput(
                        position_id=str(uuid.uuid4()),
                        case_id=str(case_a.id),
                        party_role="plaintiff",
                        position_kind="claim",
                        subject_key="debt",
                        subject_matter="Долг",
                        evidence_ids=(str(uuid.uuid4()),),
                    ),
                    PartyPositionInput(
                        position_id=str(uuid.uuid4()),
                        case_id=str(case_b.id),
                        party_role="defendant",
                        position_kind="objection",
                        subject_key="debt",
                        subject_matter="Долг",
                        evidence_ids=(str(uuid.uuid4()),),
                    ),
                ]
            )

        evidence_links_count = int(
            (
                await session.execute(
                    select(func.count())
                    .select_from(CasePartyPositionEvidenceLink)
                    .where(CasePartyPositionEvidenceLink.case_id == case_a.id)
                )
            ).scalar_one()
        )
        fact_links_count = int(
            (
                await session.execute(
                    select(func.count())
                    .select_from(CasePartyPositionFactLink)
                    .where(CasePartyPositionFactLink.case_id == case_a.id)
                )
            ).scalar_one()
        )
        assert evidence_links_count == 0
        assert fact_links_count == 0

    async def test_idempotency(self, session: AsyncSession) -> None:
        case = await _make_case(session, number="CASE-D-IDEMP")
        doc = await _make_document(session, case_id=case.id)
        quote = "Истец просит взыскать 50 000 руб."
        span = await _make_span(session, case_id=case.id, document_id=doc.id, quote=quote)
        fact = await _make_fact(
            session,
            case_id=case.id,
            fact_type="debt_amount",
            value={"amount": "50000", "currency": "RUB", "subject_key": "debt_50"},
            evidence_span_ids=[str(span.id)],
        )
        await session.commit()

        first = await _persist_party_position(
            session,
            case_id=case.id,
            party_role="plaintiff",
            position_kind="claim",
            assertion_text="Взыскать 50 000 руб.",
            source_quote=quote,
            document_id=doc.id,
            primary_evidence_span_id=span.id,
            evidence_span_ids=[span.id],
            fact_ids=[fact.id],
            confidence=0.9,
        )
        second = await _persist_party_position(
            session,
            case_id=case.id,
            party_role="plaintiff",
            position_kind="claim",
            assertion_text="Взыскать 50 000 руб.",
            source_quote=quote,
            document_id=doc.id,
            primary_evidence_span_id=span.id,
            evidence_span_ids=[span.id],
            fact_ids=[fact.id],
            confidence=0.9,
        )
        await session.commit()
        assert first.id == second.id

        pos_count = int(
            (
                await session.execute(
                    select(func.count())
                    .select_from(CasePartyPosition)
                    .where(CasePartyPosition.case_id == case.id)
                )
            ).scalar_one()
        )
        evidence_link_count = int(
            (
                await session.execute(
                    select(func.count())
                    .select_from(CasePartyPositionEvidenceLink)
                    .where(CasePartyPositionEvidenceLink.case_id == case.id)
                )
            ).scalar_one()
        )
        fact_link_count = int(
            (
                await session.execute(
                    select(func.count())
                    .select_from(CasePartyPositionFactLink)
                    .where(CasePartyPositionFactLink.case_id == case.id)
                )
            ).scalar_one()
        )
        assert pos_count == 1
        assert evidence_link_count == 1
        assert fact_link_count == 1

        positions = [
            PartyPositionInput(
                position_id=str(first.id),
                case_id=str(case.id),
                party_role="plaintiff",
                position_kind="claim",
                subject_key="debt_50",
                subject_matter="Долг 50 000",
                text=first.assertion_text or "",
                evidence_ids=(str(span.id),),
                fact_ids=(str(fact.id),),
            ),
            PartyPositionInput(
                position_id=str(uuid.uuid4()),
                case_id=str(case.id),
                party_role="defendant",
                position_kind="objection",
                subject_key="debt_50",
                subject_matter="Долг 50 000",
                text="Долг оплачен.",
                evidence_ids=(str(span.id),),
                fact_ids=(str(fact.id),),
            ),
        ]
        analysis_first = analyze_disputes(positions, facts=[fact], evidence=[span])
        analysis_second = analyze_disputes(positions, facts=[fact], evidence=[span])
        assert [c.dispute_key for c in analysis_first.candidates] == [
            c.dispute_key for c in analysis_second.candidates
        ]
        assert [c.status for c in analysis_first.candidates] == [
            c.status for c in analysis_second.candidates
        ]

        fact_b = await _make_fact(
            session,
            case_id=case.id,
            fact_type="debt_amount",
            value={"amount": "70000", "currency": "RUB", "subject_key": "debt_50"},
            evidence_span_ids=[str(span.id)],
        )
        await session.commit()
        contradictions_first = detect_contradictions(facts=[fact, fact_b], events=[], evidence=[])
        contradictions_second = detect_contradictions(facts=[fact, fact_b], events=[], evidence=[])
        assert [c.contradiction_key for c in contradictions_first] == [
            c.contradiction_key for c in contradictions_second
        ]

        for candidate in analysis_first.candidates:
            await _persist_dispute_candidate(session, candidate=candidate, position_rows=[first])
            await _persist_dispute_candidate(session, candidate=candidate, position_rows=[first])
        for candidate in contradictions_first:
            await _persist_contradiction_candidate(session, candidate=candidate)
            await _persist_contradiction_candidate(session, candidate=candidate)
        await session.commit()

        dispute_count = int(
            (
                await session.execute(
                    select(func.count()).select_from(CaseDispute).where(CaseDispute.case_id == case.id)
                )
            ).scalar_one()
        )
        contradiction_count = int(
            (
                await session.execute(
                    select(func.count())
                    .select_from(CaseContradiction)
                    .where(CaseContradiction.case_id == case.id)
                )
            ).scalar_one()
        )
        assert dispute_count == len(analysis_first.candidates)
        assert contradiction_count == len(contradictions_first)
