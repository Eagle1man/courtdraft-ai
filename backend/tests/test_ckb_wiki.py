from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db.ckb_repository import CkbNotFoundError, CkbRepository
from app.models import ckb as ckb_models  # noqa: F401 - registers tables in Base.metadata
from app.models.entities import Base, Case, CaseDocument
from app.services.ckb.publisher import CkbPublishBlockedError, CkbPublishError, CkbWikiPublisher
from app.services.ckb.query_service import CkbQueryAccessDenied, CkbQueryService
from app.services.ckb.wiki_materializer import (
    CkbWikiSnapshot,
    assert_safe_rendered_text,
    manifest_to_bytes,
    render_wiki,
)


@pytest_asyncio.fixture
async def session_factory(tmp_path: Path):
    db_path = tmp_path / "ckb_wiki_test.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        yield factory
    finally:
        await engine.dispose()


async def _make_case(session: AsyncSession, *, suffix: str = "") -> Case:
    case = Case(case_number=f"W-{suffix}", court_name="Court", case_type="civil", category="test")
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
        sha256=("d" * 63) + (suffix or "0"),
    )
    session.add(doc)
    await session.flush()
    return doc


def _now() -> datetime:
    return datetime.now(UTC)


async def _seed_snapshot(
    session: AsyncSession, *, case: Case, doc: CaseDocument
) -> CkbWikiSnapshot:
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
        title="Event <script>alert(1)</script>",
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
        subject="Claimant <b>ООО</b>",
        subject_entity_id=None,
        predicate="states",
        object="amount [link](javascript:alert(1))",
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
    entity = await repo.create_entity(
        case_id=case.id,
        entity_type="org",
        canonical_name="ООО <Ромашка>",
        normalized_name="ооо ромашка",
        attributes_json={},
        status="active",
        provenance_json={},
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
        resolution_note="resolved for test snapshot",
        provenance_json={},
    )
    question = await repo.create_question(
        case_id=case.id,
        build_id=build.id,
        question_type="missing_evidence",
        status="closed",
        priority="high",
        question_text="Need source for <iframe src=x>",
        related_assertion_ids=[str(assertion.id)],
        related_event_ids=[str(event.id)],
        related_source_span_ids=[str(span.id)],
        blocking_reason="resolved",
        recommended_action="review",
        resolved_at=_now(),
    )
    await session.flush()
    # Refresh-like snapshot assembly from ORM objects.
    return CkbWikiSnapshot(
        case_id=str(case.id),
        build=build,
        wiki_version=version,
        source_spans=[span],
        assertions=[assertion],
        events=[event],
        entities=[entity],
        contradictions=[contradiction],
        questions=[question],
    )


@pytest.mark.asyncio
async def test_wiki_render_is_deterministic_and_safe(session_factory) -> None:
    async with session_factory() as session:
        case = await _make_case(session, suffix="det")
        doc = await _make_doc(session, case, suffix="1")
        snapshot = await _seed_snapshot(session, case=case, doc=doc)
        await session.commit()

    rendered1 = render_wiki(snapshot)
    rendered2 = render_wiki(snapshot)

    bytes1 = {p.path: p.content.encode("utf-8") for p in rendered1.pages}
    bytes2 = {p.path: p.content.encode("utf-8") for p in rendered2.pages}
    assert bytes1 == bytes2
    assert rendered1.manifest_sha256 == rendered2.manifest_sha256
    assert manifest_to_bytes(rendered1.manifest) == manifest_to_bytes(rendered2.manifest)

    all_text = "\n".join(p.content for p in rendered1.pages)
    assert "<script" not in all_text.lower()
    assert "<iframe" not in all_text.lower()
    assert "javascript:" not in all_text.lower()
    assert "onerror=" not in all_text.lower()
    assert "&lt;script&gt;" in all_text or "script" not in all_text.lower()
    assert "[url-disabled]" in all_text or "link-disabled" in all_text
    # No raw HTML tags.
    assert "<b>" not in all_text
    # No auto-links / active markdown links.
    assert "](javascript:" not in all_text.lower()
    assert "](https://" not in all_text.lower()
    # No wall-clock fields in manifest.
    manifest_json = json.dumps(rendered1.manifest, ensure_ascii=False, sort_keys=True)
    assert "created_at" not in manifest_json
    assert "published_at" not in manifest_json

    for page in rendered1.pages:
        assert_safe_rendered_text(page.content)
        assert page.path.endswith(".md")

    # Stable ordering by path.
    assert [p.path for p in rendered1.pages] == sorted([p.path for p in rendered1.pages])


@pytest.mark.asyncio
async def test_publish_rollback_and_current_pointer(session_factory, tmp_path: Path) -> None:
    async with session_factory() as session:
        case = await _make_case(session, suffix="pub")
        doc = await _make_doc(session, case, suffix="1")
        snapshot = await _seed_snapshot(session, case=case, doc=doc)
        rendered = render_wiki(snapshot)
        publisher = CkbWikiPublisher(storage_root=tmp_path / "storage")

        result = await publisher.publish_rendered(
            session=session,
            case_id=case.id,
            build_id=snapshot.build.id,
            wiki_version_id=snapshot.wiki_version.id,  # type: ignore[union-attr]
            rendered=rendered,
            snapshot=snapshot,
            idempotency_key="pub-1",
        )
        await session.commit()

    current_path = tmp_path / "storage" / "ckb" / str(case.id) / "CURRENT"
    assert current_path.exists()
    assert current_path.read_text(encoding="utf-8").strip() == result.snapshot_path
    manifest = json.loads((tmp_path / "storage" / "ckb" / str(case.id) / result.snapshot_path / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["manifest_sha256"] == rendered.manifest_sha256

    # Idempotent re-publish.
    async with session_factory() as session:
        publisher = CkbWikiPublisher(storage_root=tmp_path / "storage")
        # Need version object presence; publish_rendered reads repo state.
        result2 = await publisher.publish_rendered(
            session=session,
            case_id=case.id,
            build_id=snapshot.build.id,
            wiki_version_id=snapshot.wiki_version.id,  # type: ignore[union-attr]
            rendered=rendered,
            snapshot=snapshot,
            idempotency_key="pub-1",
        )
        await session.commit()
    assert result2.idempotent is True

    # Rollback on failure: corrupt manifest verification by monkeypatching.
    async with session_factory() as session:
        case2 = await _make_case(session, suffix="rb")
        doc2 = await _make_doc(session, case2, suffix="2")
        snapshot2 = await _seed_snapshot(session, case=case2, doc=doc2)
        rendered2 = render_wiki(snapshot2)
        publisher = CkbWikiPublisher(storage_root=tmp_path / "storage")

        # Force verify failure after CURRENT switch by making read_published_manifest raise during publish.
        from app.services.ckb import publisher as publisher_mod

        real_verify = publisher_mod._verify_snapshot
        calls = {"n": 0}

        def flaky_verify(*args, **kwargs):
            calls["n"] += 1
            # first call: staging verification; second: post-rename read-back verify -> fail
            if calls["n"] >= 2:
                raise CkbPublishError("forced verify failure")
            return real_verify(*args, **kwargs)

        publisher_mod._verify_snapshot = flaky_verify  # type: ignore[assignment]
        try:
            with pytest.raises(CkbPublishError):
                await publisher.publish_rendered(
                    session=session,
                    case_id=case2.id,
                    build_id=snapshot2.build.id,
                    wiki_version_id=snapshot2.wiki_version.id,  # type: ignore[union-attr]
                    rendered=rendered2,
                    snapshot=snapshot2,
                    idempotency_key="pub-rb",
                )
            await session.rollback()
        finally:
            publisher_mod._verify_snapshot = real_verify  # type: ignore[assignment]

    current2 = tmp_path / "storage" / "ckb" / str(case2.id) / "CURRENT"
    # rollback should restore absence of previous pointer
    assert not current2.exists()


@pytest.mark.asyncio
async def test_query_service_read_only_and_cross_case_denied(session_factory, tmp_path: Path) -> None:
    async with session_factory() as session:
        case_a = await _make_case(session, suffix="qa")
        doc_a = await _make_doc(session, case_a, suffix="a")
        snap_a = await _seed_snapshot(session, case=case_a, doc=doc_a)
        rendered_a = render_wiki(snap_a)
        publisher = CkbWikiPublisher(storage_root=tmp_path / "storage")
        await publisher.publish_rendered(
            session=session,
            case_id=case_a.id,
            build_id=snap_a.build.id,
            wiki_version_id=snap_a.wiki_version.id,  # type: ignore[union-attr]
            rendered=rendered_a,
            snapshot=snap_a,
            idempotency_key="pub-a",
        )

        case_b = await _make_case(session, suffix="qb")
        await session.commit()

    async with session_factory() as session:
        qs = CkbQueryService(storage_root=tmp_path / "storage")
        payload = await qs.query_published(session, case_id=case_a.id)
        assert payload["case_id"] == str(case_a.id)
        assert payload["is_current"] is True
        assert len(payload["assertions"]) == 1
        assert payload["assertions"][0]["truth_status"] == "UNDETERMINED"
        assert "source_evidence_ids" in payload["assertions"][0]
        assert len(payload["source_spans"]) == 1

        # Cross-case denial / not found: version from A cannot be read under B.
        with pytest.raises(CkbNotFoundError):
            await qs.query_published(session, case_id=case_b.id, wiki_version_id=snap_a.wiki_version.id)  # type: ignore[union-attr]

        # Missing case_id.
        with pytest.raises(CkbQueryAccessDenied):
            await qs.query_published(session, case_id=None)  # type: ignore[arg-type]

        # No staging access.
        with pytest.raises(CkbQueryAccessDenied):
            qs._reject_staging_path(str(case_a.id), ".staging/build/manifest.json")

    # Read-only: no new wiki versions/build rows created by query.
    async with session_factory() as session:
        repo = CkbRepository(session)
        builds_a = await repo.list_build_runs(case_a.id)
        versions_a = await repo.list_wiki_versions(case_a.id)
        assert len(builds_a) == 1
        assert len(versions_a) == 1


@pytest.mark.asyncio
async def test_publish_gate_blocks_unresolved_question_and_unverified_anchor(
    session_factory, tmp_path: Path
) -> None:
    async with session_factory() as session:
        case = await _make_case(session, suffix="gate")
        doc = await _make_doc(session, case, suffix="g")
        snapshot = await _seed_snapshot(session, case=case, doc=doc)
        # Make question unresolved/open and anchor unverified.
        snapshot.questions[0].status = "open"
        snapshot.source_spans[0].validation_status = "ambiguous"
        rendered = render_wiki(snapshot)
        publisher = CkbWikiPublisher(storage_root=tmp_path / "storage")

        with pytest.raises(CkbPublishBlockedError) as exc:
            await publisher.publish_rendered(
                session=session,
                case_id=case.id,
                build_id=snapshot.build.id,
                wiki_version_id=snapshot.wiki_version.id,  # type: ignore[union-attr]
                rendered=rendered,
                snapshot=snapshot,
                idempotency_key="gate-1",
            )
        await session.rollback()

    msg = str(exc.value)
    assert "unresolved_question" in msg
    assert "non_verified_anchor" in msg
    # No CURRENT written.
    assert not (tmp_path / "storage" / "ckb" / str(case.id) / "CURRENT").exists()


@pytest.mark.asyncio
async def test_publish_crash_points_before_rename_and_after_rename_before_commit(
    session_factory, tmp_path: Path
) -> None:
    from app.services.ckb import publisher as publisher_mod

    # Before rename: staging verification fails on first call.
    async with session_factory() as session:
        case = await _make_case(session, suffix="br")
        doc = await _make_doc(session, case, suffix="br")
        snapshot = await _seed_snapshot(session, case=case, doc=doc)
        rendered = render_wiki(snapshot)
        publisher = CkbWikiPublisher(storage_root=tmp_path / "storage")
        real_verify = publisher_mod._verify_snapshot

        def fail_first(*args, **kwargs):
            raise CkbPublishError("forced before rename")

        publisher_mod._verify_snapshot = fail_first  # type: ignore[assignment]
        try:
            with pytest.raises(CkbPublishError):
                await publisher.publish_rendered(
                    session=session,
                    case_id=case.id,
                    build_id=snapshot.build.id,
                    wiki_version_id=snapshot.wiki_version.id,  # type: ignore[union-attr]
                    rendered=rendered,
                    snapshot=snapshot,
                    idempotency_key="before-rename",
                )
            await session.rollback()
        finally:
            publisher_mod._verify_snapshot = real_verify  # type: ignore[assignment]

    assert not (tmp_path / "storage" / "ckb" / str(case.id) / "CURRENT").exists()
    async with session_factory() as session:
        repo = CkbRepository(session)
        assert await repo.get_current_published_wiki_version(case.id) is None

    # After rename before DB commit: second verify fails, pointer rolled back, DB rolled back.
    async with session_factory() as session:
        case2 = await _make_case(session, suffix="ar")
        doc2 = await _make_doc(session, case2, suffix="ar")
        snapshot2 = await _seed_snapshot(session, case=case2, doc=doc2)
        rendered2 = render_wiki(snapshot2)
        publisher = CkbWikiPublisher(storage_root=tmp_path / "storage")
        real_verify = publisher_mod._verify_snapshot
        calls = {"n": 0}

        def fail_after_rename(*args, **kwargs):
            calls["n"] += 1
            if calls["n"] >= 2:
                raise CkbPublishError("forced after rename")
            return real_verify(*args, **kwargs)

        publisher_mod._verify_snapshot = fail_after_rename  # type: ignore[assignment]
        try:
            with pytest.raises(CkbPublishError):
                await publisher.publish_rendered(
                    session=session,
                    case_id=case2.id,
                    build_id=snapshot2.build.id,
                    wiki_version_id=snapshot2.wiki_version.id,  # type: ignore[union-attr]
                    rendered=rendered2,
                    snapshot=snapshot2,
                    idempotency_key="after-rename",
                )
            await session.rollback()
        finally:
            publisher_mod._verify_snapshot = real_verify  # type: ignore[assignment]

    assert not (tmp_path / "storage" / "ckb" / str(case2.id) / "CURRENT").exists()
    async with session_factory() as session:
        repo = CkbRepository(session)
        assert await repo.get_current_published_wiki_version(case2.id) is None


@pytest.mark.asyncio
async def test_publish_after_commit_reconciliation_detects_mismatch(
    session_factory, tmp_path: Path
) -> None:
    async with session_factory() as session:
        case = await _make_case(session, suffix="ac")
        doc = await _make_doc(session, case, suffix="ac")
        snapshot = await _seed_snapshot(session, case=case, doc=doc)
        rendered = render_wiki(snapshot)
        publisher = CkbWikiPublisher(storage_root=tmp_path / "storage")
        result = await publisher.publish_rendered(
            session=session,
            case_id=case.id,
            build_id=snapshot.build.id,
            wiki_version_id=snapshot.wiki_version.id,  # type: ignore[union-attr]
            rendered=rendered,
            snapshot=snapshot,
            idempotency_key="after-commit",
        )
        await session.commit()

    # Simulate post-commit corruption/mismatch: CURRENT points to missing snapshot.
    current_path = tmp_path / "storage" / "ckb" / str(case.id) / "CURRENT"
    current_path.write_text("snapshots/missing\n", encoding="utf-8")
    publisher = CkbWikiPublisher(storage_root=tmp_path / "storage")
    with pytest.raises(CkbPublishError):
        publisher.read_published_manifest(case_id=str(case.id))
    # DB remains authoritative (published).
    async with session_factory() as session:
        repo = CkbRepository(session)
        current = await repo.get_current_published_wiki_version(case.id)
        assert current is not None
        assert str(current.id) == result.wiki_version_id


@pytest.mark.asyncio
async def test_case_knowledge_router_factory_deny_by_default() -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api.routes.case_knowledge import (
        CKB_ENDPOINTS_DISABLED_DETAIL,
        create_case_knowledge_router,
    )

    router = create_case_knowledge_router()  # deny by default
    paths = {route.path for route in router.routes}
    assert "/api/cases/{case_id}/ckb/build" in paths
    assert "/api/cases/{case_id}/ckb/status" in paths
    assert "/api/cases/{case_id}/ckb/query" in paths
    assert "/api/cases/{case_id}/ckb/preview" in paths

    app = FastAPI()
    app.include_router(router)
    client = TestClient(app)
    case_id = str(uuid.uuid4())
    for method, url in [
        ("post", f"/api/cases/{case_id}/ckb/build"),
        ("get", f"/api/cases/{case_id}/ckb/status"),
        ("get", f"/api/cases/{case_id}/ckb/query"),
        ("get", f"/api/cases/{case_id}/ckb/preview"),
    ]:
        resp = getattr(client, method)(url)
        assert resp.status_code == 403
        assert CKB_ENDPOINTS_DISABLED_DETAIL in resp.json()["detail"]

    # No production wiring in main.py.
    main_text = Path("D:/courtdraft-ai-t1079/backend/app/main.py").read_text(  # noqa: ASYNC240
        encoding="utf-8"
    )
    assert "case_knowledge" not in main_text
    assert "create_case_knowledge_router" not in main_text


def test_fixture_exists() -> None:
    fixture = Path("D:/courtdraft-ai-t1079/backend/tests/fixtures/ckb_wiki/render_snapshot.json")
    assert fixture.exists()
    data = json.loads(fixture.read_text(encoding="utf-8"))
    assert data["input_snapshot_hash"] == "inputhash123"
