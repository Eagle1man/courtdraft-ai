from __future__ import annotations

import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db.ckb_repository import CkbRepository
from app.models import ckb as ckb_models  # noqa: F401
from app.models.ckb import (
    CkbAssertion,
    CkbAssertionEvidenceLink,
    CkbBuildRun,
    CkbContradiction,
    CkbDocumentVersion,
    CkbEntity,
    CkbQuestion,
    CkbSourceSpan,
    CkbWikiVersion,
)
from app.models.entities import Base, Case, CaseDocument
from app.services.ckb.publish_gate_db import evaluate_publish_gate_db


@pytest_asyncio.fixture
async def session_factory(tmp_path: Path):
    db_path = tmp_path / "ckb_publish_gate_test.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        yield factory
    finally:
        await engine.dispose()


def _now() -> datetime:
    return datetime.now(UTC)


async def _make_case_and_document(
    session: AsyncSession, *, suffix: str = ""
) -> tuple[Case, CaseDocument]:
    case = Case(
        case_number=f"PG-{suffix}",
        court_name="Court",
        case_type="civil",
        category="test",
    )
    session.add(case)
    await session.flush()
    doc = CaseDocument(
        case_id=case.id,
        filename=f"doc{suffix}.txt",
        document_type="OTHER",
        mime_type="text/plain",
        page_count=1,
        text="hello",
        metadata_json={},
        sha256=("a" * 63) + (suffix[:1] or "0"),
    )
    session.add(doc)
    await session.flush()
    return case, doc


async def _make_build(session: AsyncSession, *, case_id: uuid.UUID) -> CkbBuildRun:
    build = CkbBuildRun(
        case_id=case_id,
        run_id=uuid.uuid4(),
        status="validating",
        mode="build_only",
        started_at=_now(),
        finished_at=None,
        input_snapshot_hash="in-1",
        document_manifest_ids=[],
        document_version_ids=[],
        source_hashes_json={},
        component_versions_json={"schema": "v1"},
        renderer_version="r1",
        schema_version="ckb.v1",
        counters_json={},
        error_json=None,
        idempotency_key=f"build-{uuid.uuid4()}",
    )
    session.add(build)
    await session.flush()
    return build


async def _make_wiki_version(
    session: AsyncSession, *, case_id: uuid.UUID, build_id: uuid.UUID
) -> CkbWikiVersion:
    version = CkbWikiVersion(
        case_id=case_id,
        wiki_build_id=build_id,
        publication_status="staged",
        is_current=False,
        previous_version_id=None,
        published_at=None,
        snapshot_path="snap/v1",
        current_pointer="CURRENT",
        manifest_sha256="m" * 64,
        content_checksum_json={},
        page_index_json=[],
        input_snapshot_hash="in-1",
        builder_version="b1",
        compat_notes=None,
    )
    session.add(version)
    await session.flush()
    return version


async def _make_doc_version(
    session: AsyncSession, *, case: Case, doc: CaseDocument
) -> CkbDocumentVersion:
    dv = CkbDocumentVersion(
        case_id=case.id,
        document_id=doc.id,
        source_text_hash="1" * 64,
        canonical_text_hash="2" * 64,
        canonical_text_version="canon-v1",
        parser_version="parser-v1",
        ocr_version=None,
        normalization_version="norm-v1",
        page_map_json=[{"page_no": 1, "page_start_offset": 0, "page_end_offset": 5}],
        page_count=1,
        char_count=5,
        ingested_at=_now(),
        build_input_fingerprint="fp-1",
        status="verified",
    )
    session.add(dv)
    await session.flush()
    return dv


async def _make_span(
    session: AsyncSession,
    *,
    case: Case,
    doc: CaseDocument,
    dv: CkbDocumentVersion,
    validation_status: str = "verified",
) -> CkbSourceSpan:
    span = CkbSourceSpan(
        case_id=case.id,
        document_id=doc.id,
        document_version_id=dv.id,
        canonical_text_version="canon-v1",
        page_no=1,
        paragraph_no=1,
        char_start=0,
        char_end=5,
        quote_exact="hello",
        quote_normalized="hello",
        quote_sha256="3" * 64,
        bbox_json=None,
        locator_hash=f"loc-{uuid.uuid4()}",
        anchor_confidence=1.0,
        validation_status=validation_status,
        validator="test",
        validated_at=_now(),
        source_kind="document_page",
    )
    session.add(span)
    await session.flush()
    return span


async def _make_assertion(
    session: AsyncSession,
    *,
    case_id: uuid.UUID,
    span: CkbSourceSpan,
    truth_status: str = "UNDETERMINED",
    with_link: bool = True,
    with_source_evidence_ids: bool = True,
) -> CkbAssertion:
    assertion = CkbAssertion(
        case_id=case_id,
        subject="s",
        predicate="p",
        object="o",
        assertion_type="DOCUMENT_STATEMENT",
        modality="asserted",
        polarity="positive",
        source_evidence_ids=[str(span.id)] if with_source_evidence_ids else [],
        event_id=None,
        time_scope_json=None,
        valid_time=None,
        recorded_at=_now(),
        verification_status="verified",
        truth_status=truth_status,
        review_status="pending",
        confidence=1.0,
        supersedes_assertion_id=None,
        superseded_by_assertion_id=None,
        provenance_json={},
        created_by="test",
    )
    session.add(assertion)
    await session.flush()
    if with_link:
        link = CkbAssertionEvidenceLink(
            case_id=case_id,
            assertion_id=assertion.id,
            source_span_id=span.id,
            link_role="supports",
        )
        session.add(link)
        await session.flush()
    return assertion


@pytest.mark.asyncio
async def test_clean_case_allowed_with_build_and_version(session_factory) -> None:
    async with session_factory() as session:
        case, doc = await _make_case_and_document(session, suffix="clean")
        build = await _make_build(session, case_id=case.id)
        version = await _make_wiki_version(session, case_id=case.id, build_id=build.id)
        dv = await _make_doc_version(session, case=case, doc=doc)
        span = await _make_span(session, case=case, doc=doc, dv=dv, validation_status="verified")
        await _make_assertion(session, case_id=case.id, span=span, truth_status="UNDETERMINED")
        await session.commit()

    async with session_factory() as session:
        result = await evaluate_publish_gate_db(
            session, case.id, build_id=build.id, wiki_version_id=version.id
        )
        assert result.allowed is True
        assert result.blockers == []
        assert result.case_id == str(case.id)
        assert result.build_id == str(build.id)
        assert result.wiki_version_id == str(version.id)


@pytest.mark.asyncio
async def test_missing_build_blocks(session_factory) -> None:
    async with session_factory() as session:
        case, _doc = await _make_case_and_document(session, suffix="mb")
        await session.commit()
        missing_build = uuid.uuid4()

    async with session_factory() as session:
        result = await evaluate_publish_gate_db(session, case.id, build_id=missing_build)
        assert result.allowed is False
        assert any(b.code == "missing_build" for b in result.blockers)


@pytest.mark.asyncio
async def test_missing_wiki_version_blocks(session_factory) -> None:
    async with session_factory() as session:
        case, _doc = await _make_case_and_document(session, suffix="mv")
        build = await _make_build(session, case_id=case.id)
        await session.commit()
        missing_version = uuid.uuid4()

    async with session_factory() as session:
        result = await evaluate_publish_gate_db(
            session, case.id, build_id=build.id, wiki_version_id=missing_version
        )
        assert result.allowed is False
        codes = {b.code for b in result.blockers}
        assert "missing_wiki_version" in codes


@pytest.mark.asyncio
async def test_build_case_mismatch_blocks(session_factory) -> None:
    async with session_factory() as session:
        case_a, _doc_a = await _make_case_and_document(session, suffix="a")
        case_b, _doc_b = await _make_case_and_document(session, suffix="b")
        build_b = await _make_build(session, case_id=case_b.id)
        await session.commit()

    async with session_factory() as session:
        result = await evaluate_publish_gate_db(session, case_a.id, build_id=build_b.id)
        assert result.allowed is False
        assert any(b.code == "build_case_mismatch" for b in result.blockers)


@pytest.mark.asyncio
async def test_wiki_version_case_mismatch_blocks(session_factory) -> None:
    async with session_factory() as session:
        case_a, _doc_a = await _make_case_and_document(session, suffix="a")
        case_b, _doc_b = await _make_case_and_document(session, suffix="b")
        build_b = await _make_build(session, case_id=case_b.id)
        version_b = await _make_wiki_version(session, case_id=case_b.id, build_id=build_b.id)
        await session.commit()

    async with session_factory() as session:
        result = await evaluate_publish_gate_db(session, case_a.id, wiki_version_id=version_b.id)
        assert result.allowed is False
        assert any(b.code == "wiki_version_case_mismatch" for b in result.blockers)


@pytest.mark.asyncio
async def test_wiki_version_build_mismatch_blocks(session_factory) -> None:
    async with session_factory() as session:
        case, _doc = await _make_case_and_document(session, suffix="vbm")
        build_a = await _make_build(session, case_id=case.id)
        build_b = await _make_build(session, case_id=case.id)
        version_b = await _make_wiki_version(session, case_id=case.id, build_id=build_b.id)
        await session.commit()

    async with session_factory() as session:
        result = await evaluate_publish_gate_db(
            session, case.id, build_id=build_a.id, wiki_version_id=version_b.id
        )
        assert result.allowed is False
        assert any(b.code == "wiki_version_build_mismatch" for b in result.blockers)


@pytest.mark.asyncio
async def test_open_question_blocks(session_factory) -> None:
    async with session_factory() as session:
        case, _doc = await _make_case_and_document(session, suffix="q")
        build = await _make_build(session, case_id=case.id)
        q = CkbQuestion(
            case_id=case.id,
            build_id=build.id,
            question_type="conflict_unresolved",
            status="open",
            priority="high",
            question_text="Need review",
            related_assertion_ids=[],
            related_event_ids=[],
            related_source_span_ids=[],
            blocking_reason="x",
            recommended_action="y",
            resolved_at=None,
        )
        session.add(q)
        await session.commit()
        question_id = q.id

    async with session_factory() as session:
        result = await evaluate_publish_gate_db(session, case.id, build_id=build.id)
        assert result.allowed is False
        blocker = next(b for b in result.blockers if b.code == "unresolved_question")
        assert blocker.entity_id == str(question_id)


@pytest.mark.asyncio
async def test_deferred_question_blocks(session_factory) -> None:
    async with session_factory() as session:
        case, _doc = await _make_case_and_document(session, suffix="qd")
        build = await _make_build(session, case_id=case.id)
        session.add(
            CkbQuestion(
                case_id=case.id,
                build_id=build.id,
                question_type="missing_evidence",
                status="deferred",
                priority="medium",
                question_text="Deferred",
                related_assertion_ids=[],
                related_event_ids=[],
                related_source_span_ids=[],
                blocking_reason=None,
                recommended_action=None,
                resolved_at=None,
            )
        )
        await session.commit()

    async with session_factory() as session:
        result = await evaluate_publish_gate_db(session, case.id, build_id=build.id)
        assert result.allowed is False
        assert any(b.code == "unresolved_question" and b.details.get("status") == "deferred" for b in result.blockers)


@pytest.mark.asyncio
async def test_unresolved_contradiction_blocks(session_factory) -> None:
    async with session_factory() as session:
        case, _doc = await _make_case_and_document(session, suffix="c")
        build = await _make_build(session, case_id=case.id)
        c = CkbContradiction(
            case_id=case.id,
            contradiction_type="temporal",
            severity="high",
            status="open",
            left_assertion_id=None,
            right_assertion_id=None,
            left_event_id=None,
            right_event_id=None,
            context_alignment_json={},
            detection_method="test",
            detected_by="test",
            resolution_status="unresolved",
            resolution_note="",
            provenance_json={},
        )
        session.add(c)
        await session.commit()
        cid = c.id

    async with session_factory() as session:
        result = await evaluate_publish_gate_db(session, case.id, build_id=build.id)
        assert result.allowed is False
        blocker = next(b for b in result.blockers if b.code == "unresolved_contradiction")
        assert blocker.entity_id == str(cid)


@pytest.mark.asyncio
async def test_non_verified_source_span_blocks(session_factory) -> None:
    async with session_factory() as session:
        case, doc = await _make_case_and_document(session, suffix="s")
        build = await _make_build(session, case_id=case.id)
        dv = await _make_doc_version(session, case=case, doc=doc)
        span = await _make_span(session, case=case, doc=doc, dv=dv, validation_status="unverified")
        await session.commit()
        span_id = span.id

    async with session_factory() as session:
        result = await evaluate_publish_gate_db(session, case.id, build_id=build.id)
        assert result.allowed is False
        blocker = next(b for b in result.blockers if b.code == "non_verified_source_span")
        assert blocker.entity_id == str(span_id)


@pytest.mark.asyncio
async def test_truth_status_not_undetermined_blocks(session_factory) -> None:
    async with session_factory() as session:
        case, doc = await _make_case_and_document(session, suffix="t")
        build = await _make_build(session, case_id=case.id)
        dv = await _make_doc_version(session, case=case, doc=doc)
        span = await _make_span(session, case=case, doc=doc, dv=dv, validation_status="verified")
        assertion = await _make_assertion(
            session, case_id=case.id, span=span, truth_status="CONFIRMED"
        )
        await session.commit()
        aid = assertion.id

    async with session_factory() as session:
        result = await evaluate_publish_gate_db(session, case.id, build_id=build.id)
        assert result.allowed is False
        blocker = next(b for b in result.blockers if b.code == "invalid_truth_status")
        assert blocker.entity_id == str(aid)


@pytest.mark.asyncio
async def test_missing_evidence_links_blocks(session_factory) -> None:
    async with session_factory() as session:
        case, doc = await _make_case_and_document(session, suffix="e")
        build = await _make_build(session, case_id=case.id)
        dv = await _make_doc_version(session, case=case, doc=doc)
        span = await _make_span(session, case=case, doc=doc, dv=dv, validation_status="verified")
        assertion = await _make_assertion(
            session,
            case_id=case.id,
            span=span,
            truth_status="UNDETERMINED",
            with_link=False,
            with_source_evidence_ids=False,
        )
        await session.commit()
        aid = assertion.id

    async with session_factory() as session:
        result = await evaluate_publish_gate_db(session, case.id, build_id=build.id)
        assert result.allowed is False
        blocker = next(b for b in result.blockers if b.code == "missing_evidence_links")
        assert blocker.entity_id == str(aid)


@pytest.mark.asyncio
async def test_cross_case_link_blocks(session_factory) -> None:
    async with session_factory() as session:
        case_a, doc_a = await _make_case_and_document(session, suffix="xa")
        case_b, doc_b = await _make_case_and_document(session, suffix="xb")
        build_a = await _make_build(session, case_id=case_a.id)
        dv_a = await _make_doc_version(session, case=case_a, doc=doc_a)
        span_a = await _make_span(session, case=case_a, doc=doc_a, dv=dv_a, validation_status="verified")

        # Cross-case entity referenced by assertion in case A (raw insert bypasses repo guard).
        entity_b = CkbEntity(case_id=case_b.id, entity_type="person", canonical_name="X")
        session.add(entity_b)
        await session.flush()
        bad_assertion = CkbAssertion(
            case_id=case_a.id,
            subject="s",
            subject_entity_id=entity_b.id,
            predicate="p",
            object="o",
            assertion_type="DOCUMENT_STATEMENT",
            modality="asserted",
            polarity="positive",
            source_evidence_ids=[str(span_a.id)],
            recorded_at=_now(),
            verification_status="verified",
            truth_status="UNDETERMINED",
            review_status="pending",
            confidence=1.0,
            provenance_json={},
            created_by="test",
        )
        session.add(bad_assertion)
        await session.flush()
        session.add(
            CkbAssertionEvidenceLink(
                case_id=case_a.id,
                assertion_id=bad_assertion.id,
                source_span_id=span_a.id,
                link_role="supports",
            )
        )
        await session.commit()
        bad_id = bad_assertion.id

    async with session_factory() as session:
        result = await evaluate_publish_gate_db(session, case_a.id, build_id=build_a.id)
        assert result.allowed is False
        cross = [b for b in result.blockers if b.code == "cross_case_link"]
        assert cross
        assert any(b.entity_id == str(bad_id) and b.details.get("field") == "subject_entity_id" for b in cross)


@pytest.mark.asyncio
async def test_missing_target_blocks_fail_closed(session_factory) -> None:
    async with session_factory() as session:
        case, _doc = await _make_case_and_document(session, suffix="mt")
        await session.commit()

    async with session_factory() as session:
        result = await evaluate_publish_gate_db(session, case.id)
        assert result.allowed is False
        assert any(b.code == "missing_target" for b in result.blockers)


@pytest.mark.asyncio
async def test_missing_case_blocks_fail_closed(session_factory) -> None:
    async with session_factory() as session:
        result = await evaluate_publish_gate_db(session, uuid.uuid4(), build_id=uuid.uuid4())
        assert result.allowed is False
        codes = {b.code for b in result.blockers}
        assert "missing_case" in codes
        assert "missing_build" in codes


@pytest.mark.asyncio
async def test_idempotent_read_only(session_factory) -> None:
    async with session_factory() as session:
        case, doc = await _make_case_and_document(session, suffix="idem")
        build = await _make_build(session, case_id=case.id)
        dv = await _make_doc_version(session, case=case, doc=doc)
        span = await _make_span(session, case=case, doc=doc, dv=dv, validation_status="verified")
        await _make_assertion(session, case_id=case.id, span=span, truth_status="UNDETERMINED")
        await session.commit()

    async with session_factory() as session:
        r1 = await evaluate_publish_gate_db(session, case.id, build_id=build.id)
        r2 = await evaluate_publish_gate_db(CkbRepository(session), case.id, build_id=build.id)
        assert r1.allowed is True
        assert r2.allowed is True
        assert r1 == r2

        # no side effects
        questions = (await session.execute(__import__('sqlalchemy').select(CkbQuestion))).scalars().all()
        contradictions = (await session.execute(__import__('sqlalchemy').select(CkbContradiction))).scalars().all()
        assert questions == []
        assert contradictions == []


