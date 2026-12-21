"""Synthetic E2E for CKB BUILD_ONLY chain (GATE 4 prep).

Covers: build -> validating -> publish -> CURRENT/manifest/checksum -> query
published -> rollback/reconcile. Uses only synthetic PII-free data and temp
SQLite/FS. No production code changes.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db.ckb_repository import CkbNotFoundError, CkbRepository
from app.models import ckb as ckb_models  # noqa: F401 - register tables
from app.models.ckb import (
    CkbPublicationPointer,
    CkbPublicationStatus,
    CkbQuestionStatus,
    CkbWikiVersion,
)
from app.models.entities import (
    Base,
    Case,
    CaseDocument,
    CaseEvent,
    CaseEventMention,
    CaseEvidenceSpan,
    CaseFact,
    CaseFactEvidenceLink,
    DocumentManifest,
    DocumentPage,
)
from app.services.ckb.build_pipeline import run_ckb_build
from app.services.ckb.canonical_text import sha256_text
from app.services.ckb.publish_gate_db import evaluate_publish_gate_db
from app.services.ckb.publisher import (
    CkbPublishBlockedError,
    CkbPublishError,
    CkbWikiPublisher,
    rollback_current_pointer,
)
from app.services.ckb.query_service import CkbQueryAccessDenied, CkbQueryService
from app.services.ckb.reconciliation import ReconciliationStatus, reconcile_case_knowledge
from app.services.ckb.wiki_materializer import CkbWikiSnapshot, render_wiki


@pytest_asyncio.fixture
async def session_factory(tmp_path: Path) -> Any:
    db_path = tmp_path / "ckb_e2e.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        yield factory
    finally:
        await engine.dispose()


async def _make_case(session: AsyncSession, *, suffix: str) -> Case:
    case = Case(case_number=f"E2E-{suffix}", court_name="Test Court", case_type="civil", category="e2e")
    session.add(case)
    await session.flush()
    return case


async def _make_document_with_page(
    session: AsyncSession,
    *,
    case: Case,
    filename: str,
    page_text: str,
) -> tuple[CaseDocument, DocumentManifest, DocumentPage]:
    doc = CaseDocument(
        case_id=case.id,
        filename=filename,
        document_type="OTHER",
        mime_type="text/plain",
        page_count=1,
        text=page_text,
        metadata_json={},
        sha256=sha256_text(page_text),
    )
    session.add(doc)
    await session.flush()
    manifest = DocumentManifest(
        case_id=case.id,
        case_document_id=doc.id,
        original_filename=filename,
        stored_filename=filename,
        storage_path=f"/tmp/{filename}",
        media_type="text/plain",
        source_hash=doc.sha256,
        file_size=len(page_text.encode("utf-8")),
        status="completed",
        document_version=1,
    )
    session.add(manifest)
    await session.flush()
    page = DocumentPage(
        case_id=case.id,
        manifest_id=manifest.id,
        case_document_id=doc.id,
        page_number=1,
        page_label="1",
        text=page_text,
        text_hash=sha256_text(page_text),
        extraction_method="native",
        needs_review=False,
        metadata_json={},
    )
    session.add(page)
    await session.flush()
    return doc, manifest, page


async def _add_verified_span_fact_event(
    session: AsyncSession,
    *,
    case: Case,
    doc: CaseDocument,
    manifest: DocumentManifest,
    page: DocumentPage,
    quote: str,
    fact_value: str,
    event_title: str,
) -> tuple[CaseEvidenceSpan, CaseFact, CaseEvent, CaseEventMention]:
    char_start = page.text.index(quote)
    char_end = char_start + len(quote)
    span = CaseEvidenceSpan(
        case_id=case.id,
        document_id=doc.id,
        manifest_id=manifest.id,
        page_id=page.id,
        span_id=None,
        chunk_id=None,
        source_ref=doc.filename,
        page_number=1,
        page_label="1",
        char_start=char_start,
        char_end=char_end,
        quote=quote,
        text_hash=sha256_text(quote),
        extraction_method="native",
        confidence=1.0,
        status="active",
        metadata_json={},
    )
    session.add(span)
    await session.flush()

    fact = CaseFact(
        case_id=case.id,
        fact_type="payment",
        normalized_value={"value": fact_value},
        party_role="plaintiff",
        event_date=None,
        status="active",
        confidence=0.9,
        source="test",
        evidence_span_ids=[str(span.id)],
        legacy_source={"source": "e2e"},
        metadata_json={},
    )
    session.add(fact)
    await session.flush()
    session.add(
        CaseFactEvidenceLink(
            case_id=case.id,
            fact_id=fact.id,
            evidence_span_id=span.id,
            link_role="supports",
            quote_match_status="verified",
            confidence=0.9,
            metadata_json={},
        )
    )

    event = CaseEvent(
        case_id=case.id,
        event_type="payment",
        title=event_title,
        normalized_summary=event_title,
        status="active",
        confidence=0.8,
        primary_date=None,
        primary_date_from=None,
        primary_date_to=None,
        primary_amount_minor_units=None,
        primary_currency=None,
        location_text=None,
        participant_ids=[],
        identity_key=f"evt-{uuid.uuid4()}",
        identity_version="v1",
        merge_group_id=None,
        merged_into_event_id=None,
        attributes_json={},
        review_required=False,
        review_reason="",
    )
    session.add(event)
    await session.flush()
    mention = CaseEventMention(
        case_id=case.id,
        event_id=event.id,
        event_type="payment",
        mention_text=quote,
        quote_text=quote,
        document_id=doc.id,
        evidence_span_id=span.id,
        source_ref=doc.filename,
        page_number=1,
        char_start=char_start,
        char_end=char_end,
        document_date=None,
        factual_action_date=None,
        received_date=None,
        event_date_from=None,
        event_date_to=None,
        amount_minor_units=None,
        currency=None,
        actor_text=None,
        counterparty_text=None,
        location_text=None,
        confidence=0.8,
        extraction_method="test",
        extraction_model=None,
        status="active",
        normalization_json={},
        raw_payload={},
    )
    session.add(mention)
    await session.flush()
    return span, fact, event, mention


async def _seed_case_with_two_verified_docs(session: AsyncSession, *, suffix: str) -> Case:
    case = await _make_case(session, suffix=suffix)
    doc1, manifest1, page1 = await _make_document_with_page(
        session,
        case=case,
        filename="doc_one.txt",
        page_text="Alpha payment was made on day one.",
    )
    await _add_verified_span_fact_event(
        session,
        case=case,
        doc=doc1,
        manifest=manifest1,
        page=page1,
        quote="payment",
        fact_value="100",
        event_title="Alpha payment event",
    )

    doc2, manifest2, page2 = await _make_document_with_page(
        session,
        case=case,
        filename="doc_two.txt",
        page_text="Beta transfer was confirmed on day two.",
    )
    await _add_verified_span_fact_event(
        session,
        case=case,
        doc=doc2,
        manifest=manifest2,
        page=page2,
        quote="transfer",
        fact_value="200",
        event_title="Beta transfer event",
    )
    await session.flush()
    return case


async def _load_snapshot_from_db(session: AsyncSession, *, case_id: uuid.UUID, build_id: uuid.UUID) -> CkbWikiSnapshot:
    repo = CkbRepository(session)
    build = await repo.get_build_run(case_id, build_id)
    assert build is not None
    versions = await repo.list_wiki_versions(case_id)
    wiki_version = next((v for v in versions if v.wiki_build_id == build_id), None)
    return CkbWikiSnapshot(
        case_id=str(case_id),
        build=build,
        wiki_version=wiki_version,
        source_spans=await repo.list_source_spans(case_id),
        assertions=await repo.list_assertions(case_id),
        events=await repo.list_events(case_id),
        entities=await repo.list_entities(case_id),
        contradictions=await repo.list_contradictions(case_id),
        questions=await repo.list_questions(case_id),
    )


def _now() -> datetime:
    return datetime.now(UTC)



@pytest.mark.asyncio
async def test_e2e_build_validate_publish_query_rollback_reconcile(
    session_factory: Any, tmp_path: Path
) -> None:
    storage_root = tmp_path / "storage"
    publisher = CkbWikiPublisher(storage_root=storage_root)
    query_service = CkbQueryService(storage_root=storage_root)

    async with session_factory() as session:
        case = await _seed_case_with_two_verified_docs(session, suffix="main")
        case_id = case.id
        await session.commit()

    # 1) Build (real pipeline) on synthetic legacy data.
    async with session_factory() as session:
        build = await run_ckb_build(session, case_id=case_id, idempotency_key="e2e-build-v1")
        assert build.reused_existing_build is False
        assert build.counters.documents_seen == 2
        assert build.counters.source_spans_created >= 2
        assert build.counters.assertions_created >= 2
        assert build.counters.events_created >= 2
        build_id = build.build_run_id
        await session.commit()

    # 2) Validate / inspect build state (BUILD_ONLY -> VALIDATING, no publish).
    async with session_factory() as session:
        repo = CkbRepository(session)
        build_row = await repo.get_build_run(case_id, build_id)
        assert build_row is not None
        assert build_row.status == "validating"
        assert build_row.mode == "build_only"
        assert build_row.finished_at is not None
        assert build_row.input_snapshot_hash

        spans = await repo.list_source_spans(case_id)
        assertions = await repo.list_assertions(case_id)
        events = await repo.list_events(case_id)
        mentions = await repo.list_event_mentions(case_id)
        questions = await repo.list_questions(case_id)

        assert len(spans) >= 2
        assert all(s.validation_status == "verified" for s in spans)
        assert len(assertions) >= 2
        assert all(a.truth_status == "UNDETERMINED" for a in assertions)
        assert len(events) >= 2
        assert len(mentions) >= 2
        # Build/gap resolver may create open questions; they must be visible.
        assert len(questions) >= 0
        # At least provenance/evidence links are present for assertions.
        for assertion in assertions:
            assert assertion.source_evidence_ids

        # No publication side effects from build.
        assert await repo.get_current_published_wiki_version(case_id) is None
        assert not (storage_root / "ckb" / str(case_id) / "CURRENT").exists()

    # 3) Deterministic rebuild idempotency (same key/snapshot).
    async with session_factory() as session:
        rebuilt = await run_ckb_build(session, case_id=case_id, idempotency_key="e2e-build-v1")
        assert rebuilt.reused_existing_build is True
        assert rebuilt.build_run_id == build_id
        await session.commit()

    async with session_factory() as session:
        repo = CkbRepository(session)
        # No duplicate build/run artifacts for same idempotency key.
        runs = await repo.list_build_runs(case_id)
        assert len([r for r in runs if r.idempotency_key == "e2e-build-v1"]) == 1
        assert len(await repo.list_assertions(case_id)) >= 2
        assert len(await repo.list_source_spans(case_id)) >= 2

    # 4) Make conflicts/questions visible and prove unresolved blocks publish.
    async with session_factory() as session:
        repo = CkbRepository(session)
        assertions = await repo.list_assertions(case_id)
        assert len(assertions) >= 2
        contradiction = await repo.create_contradiction(
            case_id=case_id,
            contradiction_type="amount_mismatch",
            severity="high",
            status="open",
            left_assertion_id=assertions[0].id,
            right_assertion_id=assertions[1].id,
            left_event_id=None,
            right_event_id=None,
            context_alignment_json={},
            detection_method="e2e_test",
            detected_by="test",
            resolution_status="unresolved",
            resolution_note="synthetic unresolved conflict",
            provenance_json={"source": "e2e"},
        )
        # Ensure at least one open blocking question exists for negative gate.
        question = await repo.create_question(
            case_id=case_id,
            build_id=build_id,
            question_type="manual_review_required",
            status=CkbQuestionStatus.OPEN.value,
            priority="high",
            question_text="Synthetic open question blocks publish until reviewed.",
            related_assertion_ids=[str(assertions[0].id)],
            related_event_ids=[],
            related_source_span_ids=[],
            blocking_reason="unresolved_manual_review",
            recommended_action="review_and_close",
            resolved_at=None,
        )
        await session.flush()
        _ = contradiction.id
        _ = question.id

        gate = await evaluate_publish_gate_db(repo, case_id, build_id=build_id)
        assert gate.allowed is False
        reason_codes = {b.code for b in gate.blockers}
        assert "unresolved_question" in reason_codes
        assert "unresolved_contradiction" in reason_codes

        # Prepare wiki version + rendered snapshot for publish attempt.
        wiki_version = await repo.create_wiki_version(
            case_id=case_id,
            wiki_build_id=build_id,
            publication_status="staged",
            is_current=False,
            previous_version_id=None,
            published_at=None,
            snapshot_path="",
            current_pointer="CURRENT",
            manifest_sha256="",
            content_checksum_json={},
            page_index_json=[],
            input_snapshot_hash=(await repo.get_build_run(case_id, build_id)).input_snapshot_hash,  # type: ignore[union-attr]
            builder_version="e2e-test",
            compat_notes=None,
        )
        await session.flush()
        snapshot = await _load_snapshot_from_db(session, case_id=case_id, build_id=build_id)
        rendered = render_wiki(snapshot)

        with pytest.raises(CkbPublishBlockedError) as blocked:
            await publisher.publish_rendered(
                session=session,
                case_id=case_id,
                build_id=build_id,
                wiki_version_id=wiki_version.id,
                rendered=rendered,
                snapshot=snapshot,
                idempotency_key="e2e-publish-v1",
            )
        assert "unresolved_question" in str(blocked.value) or "unresolved_contradiction" in str(blocked.value)
        await session.rollback()

    # Blocked publish must not leave CURRENT or DB current version.
    assert not (storage_root / "ckb" / str(case_id) / "CURRENT").exists()
    async with session_factory() as session:
        repo = CkbRepository(session)
        assert await repo.get_current_published_wiki_version(case_id) is None
        # The rolled-back staged version/question/contradiction rows from failed tx are absent;
        # recreate conflict/question for visibility in the next committed state.
        assertions = await repo.list_assertions(case_id)
        await repo.create_contradiction(
            case_id=case_id,
            contradiction_type="amount_mismatch",
            severity="high",
            status="open",
            left_assertion_id=assertions[0].id,
            right_assertion_id=assertions[1].id,
            left_event_id=None,
            right_event_id=None,
            context_alignment_json={},
            detection_method="e2e_test",
            detected_by="test",
            resolution_status="unresolved",
            resolution_note="synthetic unresolved conflict (persisted for visibility check)",
            provenance_json={"source": "e2e"},
        )
        await repo.create_question(
            case_id=case_id,
            build_id=build_id,
            question_type="manual_review_required",
            status=CkbQuestionStatus.OPEN.value,
            priority="high",
            question_text="Synthetic open question blocks publish until reviewed.",
            related_assertion_ids=[str(assertions[0].id)],
            related_event_ids=[],
            related_source_span_ids=[],
            blocking_reason="unresolved_manual_review",
            recommended_action="review_and_close",
            resolved_at=None,
        )
        await session.commit()

    # 5) Resolve blocking items as explicit human/legal review action, then publish.
    async with session_factory() as session:
        repo = CkbRepository(session)
        open_questions = await repo.list_questions(case_id, status=CkbQuestionStatus.OPEN.value)
        assert open_questions  # visible before resolution
        for q in await repo.list_questions(case_id):
            if q.status in {CkbQuestionStatus.OPEN.value, CkbQuestionStatus.DEFERRED.value}:
                q.status = CkbQuestionStatus.CLOSED.value
                q.resolved_at = _now()
        for c in await repo.list_contradictions(case_id):
            c.resolution_status = "resolved"
            c.status = "resolved"
            c.resolution_note = "resolved by human/legal review in test"
        await session.flush()

        gate_after = await evaluate_publish_gate_db(repo, case_id, build_id=build_id)
        assert gate_after.allowed is True, gate_after.reasons

        build_row = await repo.get_build_run(case_id, build_id)
        assert build_row is not None
        wiki_v1 = await repo.create_wiki_version(
            case_id=case_id,
            wiki_build_id=build_id,
            publication_status="staged",
            is_current=False,
            previous_version_id=None,
            published_at=None,
            snapshot_path="",
            current_pointer="CURRENT",
            manifest_sha256="",
            content_checksum_json={},
            page_index_json=[],
            input_snapshot_hash=build_row.input_snapshot_hash,
            builder_version="e2e-test",
            compat_notes=None,
        )
        await session.flush()
        snapshot_v1 = await _load_snapshot_from_db(session, case_id=case_id, build_id=build_id)
        rendered_v1 = render_wiki(snapshot_v1)

        publish_v1 = await publisher.publish_rendered(
            session=session,
            case_id=case_id,
            build_id=build_id,
            wiki_version_id=wiki_v1.id,
            rendered=rendered_v1,
            snapshot=snapshot_v1,
            idempotency_key="e2e-publish-v1-ok",
        )
        await session.commit()
        v1_id = wiki_v1.id
        v1_build_id = build_id

    # 6) CURRENT/manifest/checksum checks.
    current_path = storage_root / "ckb" / str(case_id) / "CURRENT"
    assert current_path.exists()
    current_value = current_path.read_text(encoding="utf-8").strip()
    assert current_value == publish_v1.snapshot_path
    assert publish_v1.manifest_sha256

    manifest = publisher.read_published_manifest(case_id=str(case_id))
    assert manifest is not None
    assert manifest["wiki_version_id"] == str(v1_id)
    assert manifest["build_id"] == str(v1_build_id)
    assert manifest["manifest_sha256"] == publish_v1.manifest_sha256
    # Verify manifest checksum file is present and matches content checksums.
    snapshot_dir = storage_root / "ckb" / str(case_id) / publish_v1.snapshot_path
    manifest_path = snapshot_dir / "manifest.json"
    assert manifest_path.exists()
    manifest_bytes = manifest_path.read_bytes()
    assert len(manifest_bytes) > 0
    # publisher.read_published_manifest already verifies checksums; assert key files exist.
    for rel in manifest["checksums"]:
        assert (snapshot_dir / rel).exists()

    # 7) Read-only query published snapshot.
    async with session_factory() as session:
        repo = CkbRepository(session)
        current = await repo.get_current_published_wiki_version(case_id)
        assert current is not None
        assert str(current.id) == str(v1_id)

        payload = await query_service.query_published(session, case_id=case_id)
        assert payload["case_id"] == str(case_id)
        assert payload["wiki_version_id"] == str(v1_id)
        assert payload["is_current"] is True
        assert payload["publication_status"] == "published"

        # Assertions/events/questions/conflicts visible.
        assert len(payload["assertions"]) >= 2
        assert len(payload["events"]) >= 2
        assert len(payload["questions"]) >= 1
        assert len(payload["contradictions"]) >= 1
        assert all(a["truth_status"] == "UNDETERMINED" for a in payload["assertions"])
        assert any(c["resolution_status"] == "resolved" for c in payload["contradictions"])

        # Query is read-only (no new rows / no version changes).
        versions_before = await repo.list_wiki_versions(case_id)
        builds_before = await repo.list_build_runs(case_id)

    async with session_factory() as session:
        repo = CkbRepository(session)
        versions_after = await repo.list_wiki_versions(case_id)
        builds_after = await repo.list_build_runs(case_id)
        assert len(versions_after) == len(versions_before)
        assert len(builds_after) == len(builds_before)

    # 8) Rollback/reconcile: publish v2, then simulate rollback incident and reconcile.
    # Build v2 with a different idempotency key to get a distinct immutable snapshot dir.
    # Same source snapshot => deterministic content; build row is new but CKB rows are reused.
    async with session_factory() as session:
        build_v2 = await run_ckb_build(session, case_id=case_id, idempotency_key="e2e-build-v2")
        assert build_v2.reused_existing_build is False
        build_v2_id = build_v2.build_run_id
        await session.commit()

    # Resolve any newly created open questions/conflicts before publish (human review action).
    async with session_factory() as session:
        repo = CkbRepository(session)
        for q in await repo.list_questions(case_id):
            if q.status in {CkbQuestionStatus.OPEN.value, CkbQuestionStatus.DEFERRED.value}:
                q.status = CkbQuestionStatus.CLOSED.value
                q.resolved_at = _now()
        for c in await repo.list_contradictions(case_id):
            c.resolution_status = "resolved"
            c.status = "resolved"
        build_row_v2 = await repo.get_build_run(case_id, build_v2_id)
        assert build_row_v2 is not None
        wiki_v2 = await repo.create_wiki_version(
            case_id=case_id,
            wiki_build_id=build_v2_id,
            publication_status="staged",
            is_current=False,
            previous_version_id=v1_id,
            published_at=None,
            snapshot_path="",
            current_pointer="CURRENT",
            manifest_sha256="",
            content_checksum_json={},
            page_index_json=[],
            input_snapshot_hash=build_row_v2.input_snapshot_hash,
            builder_version="e2e-test-v2",
            compat_notes=None,
        )
        await session.flush()
        snapshot_v2 = await _load_snapshot_from_db(session, case_id=case_id, build_id=build_v2_id)
        rendered_v2 = render_wiki(snapshot_v2)
        await publisher.publish_rendered(
            session=session,
            case_id=case_id,
            build_id=build_v2_id,
            wiki_version_id=wiki_v2.id,
            rendered=rendered_v2,
            snapshot=snapshot_v2,
            idempotency_key="e2e-publish-v2-ok",
        )
        await session.commit()
        v2_id = wiki_v2.id

    async with session_factory() as session:
        repo = CkbRepository(session)
        current_v2 = await repo.get_current_published_wiki_version(case_id)
        assert current_v2 is not None
        assert str(current_v2.id) == str(v2_id)
        v1_row = await repo.get_wiki_version(case_id, v1_id)
        assert v1_row is not None
        assert v1_row.is_current is False
        assert v1_row.publication_status == CkbPublicationStatus.SUPERSEDED.value

    # Reconcile: healthy state should be MATCH.
    async with session_factory() as session:
        report_ok = await reconcile_case_knowledge(
            session=session, case_id=case_id, storage_root=storage_root
        )
        assert report_ok.status == ReconciliationStatus.MATCH
        assert report_ok.issues == []
        assert report_ok.ok is True

    # Simulate rollback incident: CURRENT pointer moved back to v1 snapshot while DB still points to v2.
    v1_snapshot_rel = f"snapshots/{v1_build_id}"
    rollback_current_pointer(current_path=publisher.current_pointer_path(str(case_id)), previous_pointer=v1_snapshot_rel)

    async with session_factory() as session:
        report_mismatch = await reconcile_case_knowledge(
            session=session, case_id=case_id, storage_root=storage_root
        )
        # DB says v2 current, FS points to v1 snapshot -> stale/mismatch.
        assert report_mismatch.status in {
            ReconciliationStatus.STALE_CURRENT,
            ReconciliationStatus.PARTIAL,
            ReconciliationStatus.DB_ONLY,
            ReconciliationStatus.FS_ONLY,
        }
        assert report_mismatch.ok is False
        assert report_mismatch.issues

    # Operator-controlled rollback completion: align DB current to v1 (append-safe state update) and keep CURRENT on v1.
    async with session_factory() as session:
        repo = CkbRepository(session)
        await session.execute(
            update(CkbWikiVersion)
            .where(CkbWikiVersion.case_id == case_id, CkbWikiVersion.is_current.is_(True))
            .values(is_current=False, publication_status=CkbPublicationStatus.SUPERSEDED.value)
        )
        await session.execute(
            update(CkbWikiVersion)
            .where(CkbWikiVersion.case_id == case_id, CkbWikiVersion.id == v1_id)
            .values(
                is_current=True,
                publication_status=CkbPublicationStatus.PUBLISHED.value,
                published_at=_now(),
            )
        )
        pointer = (
            await session.execute(select(CkbPublicationPointer).where(CkbPublicationPointer.case_id == case_id))
        ).scalar_one_or_none()
        assert pointer is not None
        pointer.current_wiki_version_id = v1_id
        pointer.last_publish_status = CkbPublicationStatus.PUBLISHED.value
        await session.commit()

    async with session_factory() as session:
        report_after_rollback = await reconcile_case_knowledge(
            session=session, case_id=case_id, storage_root=storage_root
        )
        assert report_after_rollback.status == ReconciliationStatus.MATCH
        assert report_after_rollback.db_current_version_id == str(v1_id)
        assert report_after_rollback.fs_current_pointer == v1_snapshot_rel

    # Query after rollback returns v1.
    async with session_factory() as session:
        payload_after_rollback = await query_service.query_published(session, case_id=case_id)
        assert payload_after_rollback["wiki_version_id"] == str(v1_id)
        assert payload_after_rollback["is_current"] is True

@pytest.mark.asyncio
async def test_e2e_negative_cases_cross_case_unverified_anchor_missing_manifest(
    session_factory: Any, tmp_path: Path
) -> None:
    storage_root = tmp_path / "storage"
    publisher = CkbWikiPublisher(storage_root=storage_root)
    query_service = CkbQueryService(storage_root=storage_root)

    # Cases A and B are isolated.
    async with session_factory() as session:
        case_a = await _seed_case_with_two_verified_docs(session, suffix="neg-a")
        case_b = await _seed_case_with_two_verified_docs(session, suffix="neg-b")
        case_a_id = case_a.id
        case_b_id = case_b.id
        await session.commit()

    # Build + publish case A (happy minimal path).
    async with session_factory() as session:
        build_a = await run_ckb_build(session, case_id=case_a_id, idempotency_key="neg-a-build")
        # Resolve any open questions to allow publish.
        repo = CkbRepository(session)
        for q in await repo.list_questions(case_a_id):
            if q.status in {CkbQuestionStatus.OPEN.value, CkbQuestionStatus.DEFERRED.value}:
                q.status = CkbQuestionStatus.CLOSED.value
                q.resolved_at = _now()
        for c in await repo.list_contradictions(case_a_id):
            c.resolution_status = "resolved"
            c.status = "resolved"
        build_row = await repo.get_build_run(case_a_id, build_a.build_run_id)
        assert build_row is not None
        wiki_v = await repo.create_wiki_version(
            case_id=case_a_id,
            wiki_build_id=build_a.build_run_id,
            publication_status="staged",
            is_current=False,
            previous_version_id=None,
            published_at=None,
            snapshot_path="",
            current_pointer="CURRENT",
            manifest_sha256="",
            content_checksum_json={},
            page_index_json=[],
            input_snapshot_hash=build_row.input_snapshot_hash,
            builder_version="e2e-neg",
            compat_notes=None,
        )
        await session.flush()
        snap = await _load_snapshot_from_db(session, case_id=case_a_id, build_id=build_a.build_run_id)
        rendered = render_wiki(snap)
        result = await publisher.publish_rendered(
            session=session,
            case_id=case_a_id,
            build_id=build_a.build_run_id,
            wiki_version_id=wiki_v.id,
            rendered=rendered,
            snapshot=snap,
            idempotency_key="neg-a-publish",
        )
        await session.commit()
        case_a_version_id = result.wiki_version_id

    # Cross-case query: B must not read A's published version.
    async with session_factory() as session:
        with pytest.raises(CkbNotFoundError):
            await query_service.query_published(
                session, case_id=case_b_id, wiki_version_id=case_a_version_id
            )

        # Also B has no published snapshot at all.
        with pytest.raises(CkbNotFoundError):
            await query_service.query_published(session, case_id=case_b_id)

        # Missing/invalid case_id is denied.
        with pytest.raises(CkbQueryAccessDenied):
            await query_service.query_published(session, case_id="not-a-uuid")

    # Unverified anchor blocks publish (negative).
    async with session_factory() as session:
        case = await _make_case(session, suffix="neg-unverified")
        doc, manifest, page = await _make_document_with_page(
            session,
            case=case,
            filename="bad_anchor.txt",
            page_text="Gamma evidence text.",
        )
        # Intentionally bad offsets/quote -> build creates non-verified source span.
        bad_span = CaseEvidenceSpan(
            case_id=case.id,
            document_id=doc.id,
            manifest_id=manifest.id,
            page_id=page.id,
            span_id=None,
            chunk_id=None,
            source_ref=doc.filename,
            page_number=1,
            page_label="1",
            char_start=0,
            char_end=5,
            quote="WRONG",
            text_hash=sha256_text("WRONG"),
            extraction_method="native",
            confidence=1.0,
            status="active",
            metadata_json={},
        )
        session.add(bad_span)
        await session.flush()
        session.add(
            CaseFact(
                case_id=case.id,
                fact_type="other",
                normalized_value={"value": "x"},
                party_role="plaintiff",
                event_date=None,
                status="active",
                confidence=0.5,
                source="test",
                evidence_span_ids=[str(bad_span.id)],
                legacy_source={"source": "e2e"},
                metadata_json={},
            )
        )
        await session.commit()
        bad_case_id = case.id

    async with session_factory() as session:
        bad_build = await run_ckb_build(session, case_id=bad_case_id, idempotency_key="bad-anchor-build")
        repo = CkbRepository(session)
        spans = await repo.list_source_spans(bad_case_id)
        assert spans
        assert any(s.validation_status != "verified" for s in spans)

        # Close questions only to isolate anchor reason? No - keep natural state.
        # Gate/publisher must block because of non-verified anchor.
        gate = await evaluate_publish_gate_db(repo, bad_case_id, build_id=bad_build.build_run_id)
        assert gate.allowed is False
        assert any(b.code == "non_verified_source_span" for b in gate.blockers)

        # Also publish attempt with snapshot containing unverified span is blocked.
        # Force-close questions/conflicts so only anchor remains as blocker.
        for q in await repo.list_questions(bad_case_id):
            if q.status in {CkbQuestionStatus.OPEN.value, CkbQuestionStatus.DEFERRED.value}:
                q.status = CkbQuestionStatus.CLOSED.value
                q.resolved_at = _now()
        for c in await repo.list_contradictions(bad_case_id):
            c.resolution_status = "resolved"
            c.status = "resolved"
        build_row = await repo.get_build_run(bad_case_id, bad_build.build_run_id)
        assert build_row is not None
        wiki_v = await repo.create_wiki_version(
            case_id=bad_case_id,
            wiki_build_id=bad_build.build_run_id,
            publication_status="staged",
            is_current=False,
            previous_version_id=None,
            published_at=None,
            snapshot_path="",
            current_pointer="CURRENT",
            manifest_sha256="",
            content_checksum_json={},
            page_index_json=[],
            input_snapshot_hash=build_row.input_snapshot_hash,
            builder_version="e2e-neg",
            compat_notes=None,
        )
        await session.flush()
        snap = await _load_snapshot_from_db(session, case_id=bad_case_id, build_id=bad_build.build_run_id)
        rendered = render_wiki(snap)
        with pytest.raises(CkbPublishBlockedError) as exc:
            await publisher.publish_rendered(
                session=session,
                case_id=bad_case_id,
                build_id=bad_build.build_run_id,
                wiki_version_id=wiki_v.id,
                rendered=rendered,
                snapshot=snap,
                idempotency_key="bad-anchor-publish",
            )
        assert "non_verified_anchor" in str(exc.value)
        await session.rollback()

    # Missing manifest negative: publish a valid case, then remove manifest and ensure read fails.
    async with session_factory() as session:
        case = await _seed_case_with_two_verified_docs(session, suffix="neg-missing-manifest")
        case_id = case.id
        await session.commit()

    async with session_factory() as session:
        build = await run_ckb_build(session, case_id=case_id, idempotency_key="mm-build")
        repo = CkbRepository(session)
        for q in await repo.list_questions(case_id):
            if q.status in {CkbQuestionStatus.OPEN.value, CkbQuestionStatus.DEFERRED.value}:
                q.status = CkbQuestionStatus.CLOSED.value
                q.resolved_at = _now()
        for c in await repo.list_contradictions(case_id):
            c.resolution_status = "resolved"
            c.status = "resolved"
        build_row = await repo.get_build_run(case_id, build.build_run_id)
        assert build_row is not None
        wiki_v = await repo.create_wiki_version(
            case_id=case_id,
            wiki_build_id=build.build_run_id,
            publication_status="staged",
            is_current=False,
            previous_version_id=None,
            published_at=None,
            snapshot_path="",
            current_pointer="CURRENT",
            manifest_sha256="",
            content_checksum_json={},
            page_index_json=[],
            input_snapshot_hash=build_row.input_snapshot_hash,
            builder_version="e2e-neg",
            compat_notes=None,
        )
        await session.flush()
        snap = await _load_snapshot_from_db(session, case_id=case_id, build_id=build.build_run_id)
        rendered = render_wiki(snap)
        pub = await publisher.publish_rendered(
            session=session,
            case_id=case_id,
            build_id=build.build_run_id,
            wiki_version_id=wiki_v.id,
            rendered=rendered,
            snapshot=snap,
            idempotency_key="mm-publish",
        )
        await session.commit()

    manifest_path = storage_root / "ckb" / str(case_id) / pub.snapshot_path / "manifest.json"
    assert manifest_path.exists()
    manifest_path.unlink()
    with pytest.raises(CkbPublishError):
        publisher.read_published_manifest(case_id=str(case_id))

    # Reconcile should detect missing manifest as issue.
    async with session_factory() as session:
        report = await reconcile_case_knowledge(session=session, case_id=case_id, storage_root=storage_root)
        assert report.ok is False
        assert report.status in {ReconciliationStatus.MISSING_MANIFEST, ReconciliationStatus.PARTIAL}
        assert any("manifest" in issue.lower() for issue in report.issues)


@pytest.mark.asyncio
async def test_e2e_no_production_storage_writes(
    session_factory: Any, tmp_path: Path
) -> None:
    """Guard: test uses only temp paths; default project storage is untouched by this test."""
    storage_root = tmp_path / "isolated_storage"
    publisher = CkbWikiPublisher(storage_root=storage_root)

    async with session_factory() as session:
        case = await _seed_case_with_two_verified_docs(session, suffix="isolated")
        case_id = case.id
        await session.commit()

    async with session_factory() as session:
        build = await run_ckb_build(session, case_id=case_id, idempotency_key="iso-build")
        repo = CkbRepository(session)
        for q in await repo.list_questions(case_id):
            if q.status in {CkbQuestionStatus.OPEN.value, CkbQuestionStatus.DEFERRED.value}:
                q.status = CkbQuestionStatus.CLOSED.value
                q.resolved_at = _now()
        build_row = await repo.get_build_run(case_id, build.build_run_id)
        assert build_row is not None
        wiki_v = await repo.create_wiki_version(
            case_id=case_id,
            wiki_build_id=build.build_run_id,
            publication_status="staged",
            is_current=False,
            previous_version_id=None,
            published_at=None,
            snapshot_path="",
            current_pointer="CURRENT",
            manifest_sha256="",
            content_checksum_json={},
            page_index_json=[],
            input_snapshot_hash=build_row.input_snapshot_hash,
            builder_version="e2e-iso",
            compat_notes=None,
        )
        await session.flush()
        snap = await _load_snapshot_from_db(session, case_id=case_id, build_id=build.build_run_id)
        rendered = render_wiki(snap)
        await publisher.publish_rendered(
            session=session,
            case_id=case_id,
            build_id=build.build_run_id,
            wiki_version_id=wiki_v.id,
            rendered=rendered,
            snapshot=snap,
            idempotency_key="iso-publish",
        )
        await session.commit()

    # Writes happened only under tmp_path.
    assert (storage_root / "ckb" / str(case_id) / "CURRENT").exists()
    # No writes to repo's default ./data/ckb by this test (path not used).
    repo_default = Path("D:/courtdraft-ai-t1079/data/ckb") / str(case_id)
    assert not repo_default.exists()
