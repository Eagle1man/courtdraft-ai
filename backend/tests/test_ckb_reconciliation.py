from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db.ckb_repository import CkbRepository
from app.models import ckb as ckb_models  # noqa: F401 - registers tables in Base.metadata
from app.models.ckb import CkbPublicationPointer, CkbWikiVersion
from app.models.entities import Base, Case, CaseDocument
from app.services.ckb.publisher import CkbWikiPublisher
from app.services.ckb.reconciliation import (
    CkbReconciliationReport,
    CkbRepairResult,
    ReconciliationStatus,
    reconcile_case_knowledge,
)
from app.services.ckb.wiki_materializer import CkbWikiSnapshot, render_wiki


@pytest_asyncio.fixture
async def session_factory(tmp_path: Path) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    db_path = tmp_path / "ckb_recon_test.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        yield factory
    finally:
        await engine.dispose()


async def _make_case(session: AsyncSession, *, suffix: str = "") -> Case:
    case = Case(case_number=f"R-{suffix}", court_name="Court", case_type="civil", category="test")
    session.add(case)
    await session.flush()
    return case


async def _make_doc(session: AsyncSession, case: Case, *, suffix: str = "") -> CaseDocument:
    doc = CaseDocument(
        case_id=case.id,
        filename=f"doc{suffix}.txt",
        document_type="OTHER",
        mime_type="text/plain",
        page_count=1,
        text="hello",
        metadata_json={},
        sha256=("e" * 63) + (suffix or "0"),
    )
    session.add(doc)
    await session.flush()
    return doc


def _now() -> datetime:
    return datetime.now(UTC)


async def _seed_snapshot(session: AsyncSession, *, case: Case, doc: CaseDocument) -> CkbWikiSnapshot:
    repo = CkbRepository(session)
    build = await repo.create_build_run(
        case_id=case.id,
        run_id=uuid.uuid4(),
        status="validated",
        mode="build_only",
        started_at=_now(),
        finished_at=_now(),
        input_snapshot_hash="input-hash-1",
        document_manifest_ids=[],
        document_version_ids=[],
        source_hashes_json={},
        component_versions_json={"builder": "test-builder-v1"},
        renderer_version="test-renderer-v1",
        schema_version="ckb.v1",
        counters_json={},
        error_json=None,
        idempotency_key=f"build-{case.id}",
    )
    version = await repo.create_wiki_version(
        case_id=case.id,
        wiki_build_id=build.id,
        publication_status="staged",
        is_current=False,
        previous_version_id=None,
        published_at=None,
        snapshot_path="",
        current_pointer="CURRENT",
        manifest_sha256="",
        content_checksum_json={},
        page_index_json=[],
        input_snapshot_hash="input-hash-1",
        builder_version="test-builder-v1",
        compat_notes=None,
    )
    doc_version = await repo.create_document_version(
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
    span = await repo.create_source_span(
        case_id=case.id,
        document_id=doc.id,
        document_version_id=doc_version.id,
        canonical_text_version="canon-v1",
        page_no=1,
        paragraph_no=1,
        char_start=0,
        char_end=5,
        quote_exact="hello",
        quote_normalized="hello",
        quote_sha256="3" * 64,
        bbox_json=None,
        locator_hash="loc-1",
        anchor_confidence=1.0,
        validation_status="verified",
        validator="test",
        validated_at=_now(),
        source_kind="document_page",
    )
    event = await repo.create_event(
        case_id=case.id,
        title="Event",
        event_type="hearing",
        time_label="2026-01-01",
        time_precision="day",
        status="active",
        confidence=0.9,
        review_status="pending",
        lifecycle_status="active",
        provenance_json={},
    )
    assertion = await repo.create_assertion(
        case_id=case.id,
        subject="Claimant",
        subject_entity_id=None,
        predicate="states",
        object="amount",
        object_entity_id=None,
        assertion_type="DOCUMENT_STATEMENT",
        modality="asserted",
        polarity="positive",
        source_evidence_ids=[str(span.id)],
        event_id=event.id,
        time_scope_json=None,
        valid_time=None,
        recorded_at=_now(),
        verification_status="verified",
        truth_status="UNDETERMINED",
        review_status="pending",
        confidence=0.5,
        supersedes_assertion_id=None,
        superseded_by_assertion_id=None,
        provenance_json={},
        created_by="system",
    )
    await repo.add_assertion_evidence_link(
        case_id=case.id,
        assertion_id=assertion.id,
        source_span_id=span.id,
        link_role="supports",
    )
    contradiction = await repo.create_contradiction(
        case_id=case.id,
        contradiction_type="amount",
        severity="high",
        status="resolved",
        left_assertion_id=assertion.id,
        right_assertion_id=None,
        left_event_id=event.id,
        right_event_id=None,
        context_alignment_json={},
        detection_method="rule",
        detected_by="system",
        resolution_status="resolved",
        resolution_note="resolved",
        provenance_json={},
    )
    question = await repo.create_question(
        case_id=case.id,
        build_id=build.id,
        question_type="missing_evidence",
        status="closed",
        priority="high",
        question_text="Need source",
        related_assertion_ids=[str(assertion.id)],
        related_event_ids=[str(event.id)],
        related_source_span_ids=[str(span.id)],
        blocking_reason="resolved",
        recommended_action="review",
        resolved_at=_now(),
    )
    await session.flush()
    return CkbWikiSnapshot(
        case_id=str(case.id),
        build=build,
        wiki_version=version,
        source_spans=[span],
        assertions=[assertion],
        events=[event],
        entities=[],
        contradictions=[contradiction],
        questions=[question],
    )


async def _publish_snapshot(
    session: AsyncSession,
    *,
    storage_root: Path,
    snapshot: CkbWikiSnapshot,
) -> Path:
    publisher = CkbWikiPublisher(storage_root=storage_root)
    rendered = render_wiki(snapshot)
    await publisher.publish_rendered(
        session=session,
        case_id=uuid.UUID(snapshot.case_id),
        build_id=snapshot.build.id,
        wiki_version_id=snapshot.wiki_version.id,  # type: ignore[union-attr]
        rendered=rendered,
        snapshot=snapshot,
        idempotency_key=f"pub-{snapshot.build.id}",
    )
    await session.commit()
    return publisher.current_pointer_path(snapshot.case_id)


def _manifest_path(storage_root: Path, case_id: str) -> Path:
    current = (storage_root / "ckb" / case_id / "CURRENT").read_text(encoding="utf-8").strip()
    return storage_root / "ckb" / case_id / current / "manifest.json"


@pytest.mark.asyncio
async def test_reconciliation_match(session_factory: async_sessionmaker[AsyncSession], tmp_path: Path) -> None:
    storage_root = tmp_path / "storage"
    async with session_factory() as session:
        case = await _make_case(session, suffix="match")
        doc = await _make_doc(session, case, suffix="1")
        snapshot = await _seed_snapshot(session, case=case, doc=doc)
        await _publish_snapshot(session, storage_root=storage_root, snapshot=snapshot)

    async with session_factory() as session:
        report = await reconcile_case_knowledge(
            session=session,
            case_id=case.id,
            storage_root=storage_root,
        )

    assert report.status == ReconciliationStatus.MATCH
    assert report.ok is True
    assert report.issues == []
    assert report.db_current_version_id == str(snapshot.wiki_version.id)  # type: ignore[union-attr]
    assert report.fs_current_pointer == f"snapshots/{snapshot.build.id}"
    assert report.expected_snapshot_path == f"snapshots/{snapshot.build.id}"
    assert report.fs_manifest_sha256
    assert report.checks["current_exists"] is True
    assert report.checks["fs_snapshot_exists"] is True


@pytest.mark.asyncio
async def test_reconciliation_db_only_when_current_missing(session_factory: async_sessionmaker[AsyncSession], tmp_path: Path) -> None:
    storage_root = tmp_path / "storage"
    async with session_factory() as session:
        case = await _make_case(session, suffix="dbonly")
        doc = await _make_doc(session, case, suffix="1")
        snapshot = await _seed_snapshot(session, case=case, doc=doc)
        current_path = await _publish_snapshot(session, storage_root=storage_root, snapshot=snapshot)

    # Simulate FS loss of CURRENT pointer (DB still has current published version).
    current_path.unlink()

    async with session_factory() as session:
        report = await reconcile_case_knowledge(session=session, case_id=case.id, storage_root=storage_root)

    assert report.status == ReconciliationStatus.DB_ONLY
    assert "fs_current_missing" in report.issues
    assert report.db_current_version_id is not None
    assert report.fs_current_pointer is None


@pytest.mark.asyncio
async def test_reconciliation_fs_only_when_db_current_missing(session_factory: async_sessionmaker[AsyncSession], tmp_path: Path) -> None:
    storage_root = tmp_path / "storage"
    async with session_factory() as session:
        case = await _make_case(session, suffix="fsonly")
        doc = await _make_doc(session, case, suffix="1")
        snapshot = await _seed_snapshot(session, case=case, doc=doc)
        await _publish_snapshot(session, storage_root=storage_root, snapshot=snapshot)

        # Remove DB current marker but keep FS CURRENT intact.
        await session.execute(
            update(CkbWikiVersion)
            .where(CkbWikiVersion.case_id == case.id)
            .values(is_current=False, publication_status="superseded")
        )
        pointer = (
            await session.execute(select(CkbPublicationPointer).where(CkbPublicationPointer.case_id == case.id))
        ).scalar_one()
        pointer.current_wiki_version_id = None
        await session.commit()

    async with session_factory() as session:
        report = await reconcile_case_knowledge(session=session, case_id=case.id, storage_root=storage_root)

    assert report.status == ReconciliationStatus.FS_ONLY
    assert "db_current_missing" in report.issues
    assert report.db_current_version_id is None
    assert report.fs_current_pointer == f"snapshots/{snapshot.build.id}"


@pytest.mark.asyncio
async def test_reconciliation_checksum_mismatch(session_factory: async_sessionmaker[AsyncSession], tmp_path: Path) -> None:
    storage_root = tmp_path / "storage"
    async with session_factory() as session:
        case = await _make_case(session, suffix="cksum")
        doc = await _make_doc(session, case, suffix="1")
        snapshot = await _seed_snapshot(session, case=case, doc=doc)
        await _publish_snapshot(session, storage_root=storage_root, snapshot=snapshot)

    # Corrupt a snapshot file without touching CURRENT/DB.
    manifest = json.loads(_manifest_path(storage_root, str(case.id)).read_text(encoding="utf-8"))
    rel_path = next(p for p in manifest["checksums"] if p != "manifest.json")
    target = storage_root / "ckb" / str(case.id) / f"snapshots/{snapshot.build.id}" / rel_path
    target.write_text(target.read_text(encoding="utf-8") + "\ncorrupted", encoding="utf-8")

    async with session_factory() as session:
        report = await reconcile_case_knowledge(session=session, case_id=case.id, storage_root=storage_root)

    assert report.status == ReconciliationStatus.CHECKSUM_MISMATCH
    assert "checksum_mismatch" in report.issues
    manifest_check = report.checks["manifest"]
    assert manifest_check["checksum_mismatches"]
    assert manifest_check["checksum_mismatches"][0]["path"] == rel_path


@pytest.mark.asyncio
async def test_reconciliation_missing_manifest(session_factory: async_sessionmaker[AsyncSession], tmp_path: Path) -> None:
    storage_root = tmp_path / "storage"
    async with session_factory() as session:
        case = await _make_case(session, suffix="missing")
        doc = await _make_doc(session, case, suffix="1")
        snapshot = await _seed_snapshot(session, case=case, doc=doc)
        await _publish_snapshot(session, storage_root=storage_root, snapshot=snapshot)

    manifest_path = _manifest_path(storage_root, str(case.id))
    manifest_path.unlink()

    async with session_factory() as session:
        report = await reconcile_case_knowledge(session=session, case_id=case.id, storage_root=storage_root)

    assert report.status == ReconciliationStatus.MISSING_MANIFEST
    assert "manifest_missing" in report.issues
    assert report.fs_manifest_sha256 is None


@pytest.mark.asyncio
async def test_reconciliation_stale_current_pointer(session_factory: async_sessionmaker[AsyncSession], tmp_path: Path) -> None:
    storage_root = tmp_path / "storage"
    async with session_factory() as session:
        case = await _make_case(session, suffix="stale")
        doc = await _make_doc(session, case, suffix="1")
        snapshot = await _seed_snapshot(session, case=case, doc=doc)
        await _publish_snapshot(session, storage_root=storage_root, snapshot=snapshot)

    # Point CURRENT to a different existing snapshot (stale pointer).
    stale_build_id = uuid.uuid4()
    stale_dir = storage_root / "ckb" / str(case.id) / "snapshots" / str(stale_build_id)
    published_dir = storage_root / "ckb" / str(case.id) / f"snapshots/{snapshot.build.id}"
    stale_dir.mkdir(parents=True, exist_ok=False)
    # Copy published snapshot to make stale dir structurally valid.
    for src in published_dir.rglob("*"):
        if src.is_file():
            dst = stale_dir / src.relative_to(published_dir)
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(src.read_bytes())
    (storage_root / "ckb" / str(case.id) / "CURRENT").write_text(
        f"snapshots/{stale_build_id}\n", encoding="utf-8"
    )

    async with session_factory() as session:
        report = await reconcile_case_knowledge(session=session, case_id=case.id, storage_root=storage_root)

    assert report.status == ReconciliationStatus.STALE_CURRENT
    assert "stale_current_pointer" in report.issues
    assert report.expected_snapshot_path == f"snapshots/{snapshot.build.id}"
    assert report.fs_current_pointer == f"snapshots/{stale_build_id}"


@pytest.mark.asyncio
async def test_detect_mode_does_not_mutate_db_or_fs(session_factory: async_sessionmaker[AsyncSession], tmp_path: Path) -> None:
    storage_root = tmp_path / "storage"
    async with session_factory() as session:
        case = await _make_case(session, suffix="nomut")
        doc = await _make_doc(session, case, suffix="1")
        snapshot = await _seed_snapshot(session, case=case, doc=doc)
        current_path = await _publish_snapshot(session, storage_root=storage_root, snapshot=snapshot)

    current_before = current_path.read_text(encoding="utf-8")
    manifest_path = _manifest_path(storage_root, str(case.id))
    manifest_before = manifest_path.read_bytes()

    async with session_factory() as session:
        before_version = (
            await session.execute(select(CkbWikiVersion).where(CkbWikiVersion.case_id == case.id))
        ).scalar_one()
        before_state = (
            before_version.is_current,
            before_version.publication_status,
            before_version.published_at,
        )
        before_pointer = (
            await session.execute(select(CkbPublicationPointer).where(CkbPublicationPointer.case_id == case.id))
        ).scalar_one()
        before_pointer_state = (before_pointer.current_wiki_version_id, before_pointer.last_publish_status)

        report = await reconcile_case_knowledge(session=session, case_id=case.id, storage_root=storage_root)
        await session.commit()  # even if committed, detect must not mutate rows

    assert report.status == ReconciliationStatus.MATCH

    async with session_factory() as session:
        after_version = (
            await session.execute(select(CkbWikiVersion).where(CkbWikiVersion.case_id == case.id))
        ).scalar_one()
        after_pointer = (
            await session.execute(select(CkbPublicationPointer).where(CkbPublicationPointer.case_id == case.id))
        ).scalar_one()

    assert (after_version.is_current, after_version.publication_status, after_version.published_at) == before_state
    assert (after_pointer.current_wiki_version_id, after_pointer.last_publish_status) == before_pointer_state
    assert current_path.read_text(encoding="utf-8") == current_before
    assert manifest_path.read_bytes() == manifest_before


@pytest.mark.asyncio
async def test_repair_callback_not_called_without_apply_flag(session_factory: async_sessionmaker[AsyncSession], tmp_path: Path) -> None:
    storage_root = tmp_path / "storage"
    async with session_factory() as session:
        case = await _make_case(session, suffix="norepair")
        doc = await _make_doc(session, case, suffix="1")
        snapshot = await _seed_snapshot(session, case=case, doc=doc)
        current_path = await _publish_snapshot(session, storage_root=storage_root, snapshot=snapshot)

    current_path.unlink()  # create DB_ONLY drift

    called = {"count": 0}

    def _repair(_report: CkbReconciliationReport) -> CkbRepairResult:
        called["count"] += 1
        return CkbRepairResult(applied=True, action="should_not_run")

    async with session_factory() as session:
        report = await reconcile_case_knowledge(
            session=session,
            case_id=case.id,
            storage_root=storage_root,
            apply_repair=False,
            repair_callback=_repair,
        )

    assert report.status == ReconciliationStatus.DB_ONLY
    assert called["count"] == 0
    assert report.repair is not None
    assert report.repair.applied is False
    assert report.repair.action == "ignored"


@pytest.mark.asyncio
async def test_repair_callback_runs_only_when_explicitly_enabled(session_factory: async_sessionmaker[AsyncSession], tmp_path: Path) -> None:
    storage_root = tmp_path / "storage"
    async with session_factory() as session:
        case = await _make_case(session, suffix="repair")
        doc = await _make_doc(session, case, suffix="1")
        snapshot = await _seed_snapshot(session, case=case, doc=doc)
        await _publish_snapshot(session, storage_root=storage_root, snapshot=snapshot)

    observed: dict[str, str] = {}

    def _repair(report: CkbReconciliationReport) -> CkbRepairResult:
        observed["status"] = report.status.value
        return CkbRepairResult(applied=True, action="recorded", details={"status": report.status.value})

    async with session_factory() as session:
        report = await reconcile_case_knowledge(
            session=session,
            case_id=case.id,
            storage_root=storage_root,
            apply_repair=True,
            repair_callback=_repair,
        )

    assert report.status == ReconciliationStatus.MATCH
    assert observed["status"] == "MATCH"
    assert report.repair is not None
    assert report.repair.applied is True
    assert report.repair.action == "recorded"
