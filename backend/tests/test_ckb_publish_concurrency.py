from __future__ import annotations

import asyncio
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db.ckb_repository import CkbRepository
from app.models import ckb as ckb_models  # noqa: F401 - registers tables in Base.metadata
from app.models.entities import Base, Case, CaseDocument
from app.services.ckb import publisher as publisher_mod
from app.services.ckb.publisher import CkbPublishError, CkbWikiPublisher
from app.services.ckb.wiki_materializer import CkbWikiSnapshot, render_wiki


def _now() -> datetime:
    return datetime.now(UTC)


async def _make_case(session: AsyncSession, *, suffix: str = "") -> Case:
    case = Case(case_number=f"CC-{suffix}", court_name="Court", case_type="civil", category="test")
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
        sha256=("c" * 63) + (suffix or "0"),
    )
    session.add(doc)
    await session.flush()
    return doc


async def _seed_snapshot(
    session: AsyncSession,
    *,
    case: Case,
    doc: CaseDocument,
    suffix: str = "",
) -> CkbWikiSnapshot:
    """Minimal publishable snapshot: verified span, no open questions/conflicts."""
    repo = CkbRepository(session)
    build = await repo.create_build_run(
        case_id=case.id,
        run_id=uuid.uuid4(),
        status="validated",
        mode="build_only",
        started_at=_now(),
        finished_at=_now(),
        input_snapshot_hash=f"input-hash-{suffix}",
        document_manifest_ids=[],
        document_version_ids=[],
        source_hashes_json={},
        component_versions_json={"builder": "test-builder-v1"},
        renderer_version="test-renderer-v1",
        schema_version="ckb.v1",
        counters_json={},
        error_json=None,
        idempotency_key=f"build-{case.id}-{suffix}",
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
        input_snapshot_hash=f"input-hash-{suffix}",
        builder_version="test-builder-v1",
        compat_notes=None,
    )
    doc_version = await repo.create_document_version(
        case_id=case.id,
        document_id=doc.id,
        source_text_hash=("1" * 63) + (suffix[:1] or "1"),
        canonical_text_hash=("2" * 63) + (suffix[:1] or "2"),
        canonical_text_version="canon-v1",
        parser_version="parser-v1",
        ocr_version=None,
        normalization_version="norm-v1",
        page_map_json=[{"page_no": 1, "page_start_offset": 0, "page_end_offset": 5}],
        page_count=1,
        char_count=5,
        ingested_at=_now(),
        build_input_fingerprint=f"fp-{suffix}",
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
        quote_sha256=("3" * 63) + (suffix[:1] or "3"),
        bbox_json=None,
        locator_hash=f"loc-{suffix}",
        anchor_confidence=1.0,
        validation_status="verified",
        validator="test",
        validated_at=_now(),
        source_kind="document_page",
    )
    event = await repo.create_event(
        case_id=case.id,
        title=f"Event {suffix}",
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
    entity = await repo.create_entity(
        case_id=case.id,
        entity_type="org",
        canonical_name=f"Org {suffix}",
        normalized_name=f"org {suffix}",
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
        resolution_note="resolved",
        provenance_json={},
    )
    question = await repo.create_question(
        case_id=case.id,
        build_id=build.id,
        question_type="missing_evidence",
        status="closed",
        priority="high",
        question_text="Resolved question",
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
        entities=[entity],
        contradictions=[contradiction],
        questions=[question],
    )


def _make_session_factory(db_path: Path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}", future=True)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    return engine, factory


async def _init_db(db_path: Path) -> None:
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    await engine.dispose()


def _run(coro):
    return asyncio.run(coro)


def _read_current(storage_root: Path, case_id: uuid.UUID) -> str | None:
    current = storage_root / "ckb" / str(case_id) / "CURRENT"
    if not current.exists():
        return None
    value = current.read_text(encoding="utf-8").strip()
    return value or None


async def _current_state(db_path: Path, case_id: uuid.UUID) -> dict[str, Any]:
    engine, factory = _make_session_factory(db_path)
    try:
        async with factory() as session:
            repo = CkbRepository(session)
            current = await repo.get_current_published_wiki_version(case_id)
            versions = await repo.list_wiki_versions(case_id)
            published_current = [v for v in versions if v.is_current and v.publication_status == "published"]
            return {
                "current_id": str(current.id) if current else None,
                "published_current_count": len(published_current),
                "published_current_ids": [str(v.id) for v in published_current],
                "total_versions": len(versions),
            }
    finally:
        await engine.dispose()



@pytest.mark.asyncio
async def test_concurrent_publish_same_case_second_blocked(tmp_path: Path) -> None:
    """Two concurrent publish attempts (different keys): first succeeds, second fail-closed."""
    db_path = tmp_path / "ckb.db"
    await _init_db(db_path)
    storage_root = tmp_path / "storage"

    # Seed two publishable snapshots for the same case (two different builds/versions).
    engine, factory = _make_session_factory(db_path)
    try:
        async with factory() as session:
            case = await _make_case(session, suffix="conc")
            doc = await _make_doc(session, case, suffix="1")
            snap_a = await _seed_snapshot(session, case=case, doc=doc, suffix="a")
            snap_b = await _seed_snapshot(session, case=case, doc=doc, suffix="b")
            case_id = case.id
            await session.commit()
    finally:
        await engine.dispose()

    rendered_a = render_wiki(snap_a)
    rendered_b = render_wiki(snap_b)

    entered_lock = threading.Event()
    allow_continue = threading.Event()
    results: dict[str, Any] = {}

    real_acquire = CkbWikiPublisher.acquire_publish_lock

    def paused_acquire(self: CkbWikiPublisher, *, case_id: str, idempotency_key: str) -> Path:
        lock_path = real_acquire(self, case_id=case_id, idempotency_key=idempotency_key)
        # Only pause the first (key-a) holder to create deterministic overlap.
        if idempotency_key == "key-a":
            entered_lock.set()
            assert allow_continue.wait(timeout=10), "test timeout waiting to continue"
        return lock_path

    def worker_a() -> None:
        async def _run_a() -> None:
            eng, fac = _make_session_factory(db_path)
            try:
                async with fac() as session:
                    publisher = CkbWikiPublisher(storage_root=storage_root)
                    res = await publisher.publish_rendered(
                        session=session,
                        case_id=case_id,
                        build_id=snap_a.build.id,
                        wiki_version_id=snap_a.wiki_version.id,  # type: ignore[union-attr]
                        rendered=rendered_a,
                        snapshot=snap_a,
                        idempotency_key="key-a",
                    )
                    await session.commit()
                    results["a"] = res
            finally:
                await eng.dispose()

        try:
            _run(_run_a())
        except Exception as exc:  # pragma: no cover - diagnostic
            results["a_err"] = exc

    def worker_b() -> None:
        async def _run_b() -> None:
            eng, fac = _make_session_factory(db_path)
            try:
                async with fac() as session:
                    publisher = CkbWikiPublisher(storage_root=storage_root)
                    res = await publisher.publish_rendered(
                        session=session,
                        case_id=case_id,
                        build_id=snap_b.build.id,
                        wiki_version_id=snap_b.wiki_version.id,  # type: ignore[union-attr]
                        rendered=rendered_b,
                        snapshot=snap_b,
                        idempotency_key="key-b",
                    )
                    await session.commit()
                    results["b"] = res
            finally:
                await eng.dispose()

        try:
            _run(_run_b())
        except Exception as exc:
            results["b_err"] = exc

    original = CkbWikiPublisher.acquire_publish_lock
    CkbWikiPublisher.acquire_publish_lock = paused_acquire  # type: ignore[assignment]
    try:
        ta = threading.Thread(name="publish-a", target=worker_a)
        ta.start()
        assert entered_lock.wait(timeout=10), "worker A did not acquire lock"

        tb = threading.Thread(name="publish-b", target=worker_b)
        tb.start()
        tb.join(timeout=10)
        assert not tb.is_alive(), "worker B should fail fast on active lock"

        # B must be blocked by FS lock while A holds it.
        assert "b_err" in results, f"expected worker B to fail-closed, got: {results}"
        assert "b" not in results
        assert isinstance(results["b_err"], CkbPublishError)
        assert "lock" in str(results["b_err"]).lower()

        # Let A finish.
        allow_continue.set()
        ta.join(timeout=10)
        assert not ta.is_alive(), "worker A did not finish"
    finally:
        allow_continue.set()  # unblock if something went wrong
        CkbWikiPublisher.acquire_publish_lock = original  # type: ignore[assignment]

    assert "a_err" not in results, f"worker A failed: {results.get('a_err')!r}"
    assert "a" in results
    assert results["a"].idempotent is False

    # DB invariant: exactly one current published version for the case.
    state = await _current_state(db_path, case_id)
    assert state["published_current_count"] == 1
    assert state["current_id"] == str(snap_a.wiki_version.id)

    # FS invariant: CURRENT points to A's snapshot and manifest is readable.
    current = _read_current(storage_root, case_id)
    assert current == f"snapshots/{snap_a.build.id}"
    publisher = CkbWikiPublisher(storage_root=storage_root)
    manifest = publisher.read_published_manifest(case_id=str(case_id))
    assert manifest is not None
    assert manifest["build_id"] == str(snap_a.build.id)


@pytest.mark.asyncio
async def test_same_idempotency_key_is_idempotent_no_duplicate_current(tmp_path: Path) -> None:
    db_path = tmp_path / "ckb.db"
    await _init_db(db_path)
    storage_root = tmp_path / "storage"

    engine, factory = _make_session_factory(db_path)
    try:
        async with factory() as session:
            case = await _make_case(session, suffix="idem")
            doc = await _make_doc(session, case, suffix="1")
            snapshot = await _seed_snapshot(session, case=case, doc=doc, suffix="i")
            await session.commit()
    finally:
        await engine.dispose()

    rendered = render_wiki(snapshot)
    publisher = CkbWikiPublisher(storage_root=storage_root)

    async def _publish_once() -> Any:
        eng, fac = _make_session_factory(db_path)
        try:
            async with fac() as session:
                res = await publisher.publish_rendered(
                    session=session,
                    case_id=case.id,
                    build_id=snapshot.build.id,
                    wiki_version_id=snapshot.wiki_version.id,  # type: ignore[union-attr]
                    rendered=rendered,
                    snapshot=snapshot,
                    idempotency_key="same-key",
                )
                await session.commit()
                return res
        finally:
            await eng.dispose()

    first = await _publish_once()
    second = await _publish_once()

    assert first.idempotent is False
    assert second.idempotent is True
    assert second.wiki_version_id == first.wiki_version_id
    assert second.snapshot_path == first.snapshot_path

    state = await _current_state(db_path, case.id)
    assert state["published_current_count"] == 1
    assert state["current_id"] == str(snapshot.wiki_version.id)
    # No duplicate wiki version rows created by re-publish.
    assert state["total_versions"] == 1

    current = _read_current(storage_root, case.id)
    assert current == f"snapshots/{snapshot.build.id}"



@pytest.mark.asyncio
async def test_parallel_different_keys_only_one_current_no_partial(tmp_path: Path) -> None:
    """Two different-key publishes racing: only one current published, no partial CURRENT."""
    db_path = tmp_path / "ckb.db"
    await _init_db(db_path)
    storage_root = tmp_path / "storage"

    engine, factory = _make_session_factory(db_path)
    try:
        async with factory() as session:
            case = await _make_case(session, suffix="race")
            doc = await _make_doc(session, case, suffix="1")
            snap_a = await _seed_snapshot(session, case=case, doc=doc, suffix="a")
            snap_b = await _seed_snapshot(session, case=case, doc=doc, suffix="b")
            case_id = case.id
            await session.commit()
    finally:
        await engine.dispose()

    rendered_a = render_wiki(snap_a)
    rendered_b = render_wiki(snap_b)
    barrier = threading.Barrier(2)
    results: dict[str, Any] = {}

    def make_worker(name: str, snap: CkbWikiSnapshot, rendered: Any, key: str) -> threading.Thread:
        def _worker() -> None:
            async def _run_one() -> Any:
                eng, fac = _make_session_factory(db_path)
                try:
                    async with fac() as session:
                        publisher = CkbWikiPublisher(storage_root=storage_root)
                        res = await publisher.publish_rendered(
                            session=session,
                            case_id=case_id,
                            build_id=snap.build.id,
                            wiki_version_id=snap.wiki_version.id,  # type: ignore[union-attr]
                            rendered=rendered,
                            snapshot=snap,
                            idempotency_key=key,
                        )
                        await session.commit()
                        return res
                finally:
                    await eng.dispose()

            try:
                barrier.wait(timeout=10)
                results[name] = _run(_run_one())
            except Exception as exc:
                results[f"{name}_err"] = exc

        return threading.Thread(name=name, target=_worker)

    ta = make_worker("a", snap_a, rendered_a, "key-a")
    tb = make_worker("b", snap_b, rendered_b, "key-b")
    ta.start()
    tb.start()
    ta.join(timeout=15)
    tb.join(timeout=15)
    assert not ta.is_alive()
    assert not tb.is_alive()

    # At least one must succeed; the other must fail-closed or also succeed only if it was idempotent
    # (it cannot be idempotent here because different version/key). With FS lock it should fail.
    successes = [name for name in ("a", "b") if name in results]
    failures = [name for name in ("a", "b") if f"{name}_err" in results]
    assert len(successes) >= 1, f"no publish succeeded: {results}"
    assert len(successes) + len(failures) == 2

    # Any failure must be fail-closed (publish error / lock / DB constraint), not silent corruption.
    for name in failures:
        err = results[f"{name}_err"]
        assert isinstance(err, Exception)
        # Acceptable fail-closed errors: lock contention or sqlite busy/constraint.
        # We do NOT accept partial success.
        assert not isinstance(err, AssertionError)

    # Invariant: exactly one current published version in DB.
    state = await _current_state(db_path, case_id)
    assert state["published_current_count"] == 1
    assert state["current_id"] in {str(snap_a.wiki_version.id), str(snap_b.wiki_version.id)}

    # Invariant: CURRENT pointer exists, is valid, no temp file left behind.
    current = _read_current(storage_root, case_id)
    assert current in {f"snapshots/{snap_a.build.id}", f"snapshots/{snap_b.build.id}"}
    current_path = storage_root / "ckb" / str(case_id) / "CURRENT"
    assert not current_path.with_name("CURRENT.tmp").exists()

    # The published manifest must be readable and consistent.
    publisher = CkbWikiPublisher(storage_root=storage_root)
    manifest = publisher.read_published_manifest(case_id=str(case_id))
    assert manifest is not None
    assert manifest["case_id"] == str(case_id)

    # The winning CURRENT must correspond to DB current build.
    winner_build_id = current.split("/", 1)[1]
    winner_version_id = state["current_id"]
    # Verify the DB current version points to the same build as CURRENT.
    engine, factory = _make_session_factory(db_path)
    try:
        async with factory() as session:
            repo = CkbRepository(session)
            current_ver = await repo.get_current_published_wiki_version(case_id)
            assert current_ver is not None
            assert str(current_ver.id) == winner_version_id
            assert str(current_ver.wiki_build_id) == winner_build_id
    finally:
        await engine.dispose()



@pytest.mark.asyncio
async def test_unique_current_db_constraint_sqlite(tmp_path: Path) -> None:
    """DB partial unique index prevents two current published versions for same case."""
    db_path = tmp_path / "ckb.db"
    await _init_db(db_path)

    engine, factory = _make_session_factory(db_path)
    try:
        async with factory() as session:
            case = await _make_case(session, suffix="uq")
            doc = await _make_doc(session, case, suffix="1")
            snap1 = await _seed_snapshot(session, case=case, doc=doc, suffix="1")
            snap2 = await _seed_snapshot(session, case=case, doc=doc, suffix="2")
            await session.commit()

        # Mark first as current published (legit).
        async with factory() as session:
            repo = CkbRepository(session)
            v1 = await repo.get_wiki_version(case.id, snap1.wiki_version.id)  # type: ignore[union-attr]
            assert v1 is not None
            v1.is_current = True
            v1.publication_status = "published"
            v1.published_at = _now()
            await session.commit()

        # Attempt to mark second as current published too -> must violate unique partial index.
        constraint_failed = False
        async with factory() as session:
            repo = CkbRepository(session)
            v2 = await repo.get_wiki_version(case.id, snap2.wiki_version.id)  # type: ignore[union-attr]
            assert v2 is not None
            v2.is_current = True
            v2.publication_status = "published"
            v2.published_at = _now()
            try:
                await session.commit()
            except Exception as exc:
                await session.rollback()
                constraint_failed = True
                # SQLite surfaces IntegrityError; keep assertion broad but real.
                msg = str(exc).lower()
                assert "unique" in msg or "constraint" in msg or "integrity" in msg, msg

        assert constraint_failed, "DB allowed two current published versions for same case"

        # Invariant after failed attempt: still exactly one current published.
        async with factory() as session:
            stmt = select(ckb_models.CkbWikiVersion).where(
                ckb_models.CkbWikiVersion.case_id == case.id,
                ckb_models.CkbWikiVersion.is_current.is_(True),
                ckb_models.CkbWikiVersion.publication_status == "published",
            )
            rows = list((await session.execute(stmt)).scalars().all())
            assert len(rows) == 1
            assert rows[0].id == snap1.wiki_version.id
    finally:
        await engine.dispose()



@pytest.mark.asyncio
async def test_crash_before_rename_leaves_no_current(tmp_path: Path) -> None:
    """Crash before CURRENT rename: no CURRENT pointer, no DB current published."""
    db_path = tmp_path / "ckb.db"
    await _init_db(db_path)
    storage_root = tmp_path / "storage"

    engine, factory = _make_session_factory(db_path)
    try:
        async with factory() as session:
            case = await _make_case(session, suffix="cbr")
            doc = await _make_doc(session, case, suffix="1")
            snapshot = await _seed_snapshot(session, case=case, doc=doc, suffix="x")
            await session.commit()
    finally:
        await engine.dispose()

    rendered = render_wiki(snapshot)
    publisher = CkbWikiPublisher(storage_root=storage_root)
    real_verify = publisher_mod._verify_snapshot

    def fail_before_rename(*args: Any, **kwargs: Any) -> dict[str, Any]:
        # First verify happens in staging before rename. Fail it.
        raise CkbPublishError("forced crash before rename")

    publisher_mod._verify_snapshot = fail_before_rename  # type: ignore[assignment]
    try:
        engine, factory = _make_session_factory(db_path)
        try:
            async with factory() as session:
                with pytest.raises(CkbPublishError, match="forced crash before rename"):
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
            await engine.dispose()
    finally:
        publisher_mod._verify_snapshot = real_verify  # type: ignore[assignment]

    assert _read_current(storage_root, case.id) is None
    state = await _current_state(db_path, case.id)
    assert state["current_id"] is None
    assert state["published_current_count"] == 0


@pytest.mark.asyncio
async def test_crash_after_rename_before_commit_rolls_back_pointer(tmp_path: Path) -> None:
    """Crash after CURRENT rename but before DB commit: pointer rolled back, DB clean."""
    db_path = tmp_path / "ckb.db"
    await _init_db(db_path)
    storage_root = tmp_path / "storage"

    engine, factory = _make_session_factory(db_path)
    try:
        async with factory() as session:
            case = await _make_case(session, suffix="car")
            doc = await _make_doc(session, case, suffix="1")
            snapshot = await _seed_snapshot(session, case=case, doc=doc, suffix="y")
            await session.commit()
    finally:
        await engine.dispose()

    rendered = render_wiki(snapshot)
    publisher = CkbWikiPublisher(storage_root=storage_root)
    real_verify = publisher_mod._verify_snapshot
    calls = {"n": 0}

    def fail_after_rename(*args: Any, **kwargs: Any) -> dict[str, Any]:
        calls["n"] += 1
        # 1st call: staging verification (allow). 2nd call: post-rename read-back (fail).
        if calls["n"] >= 2:
            raise CkbPublishError("forced crash after rename")
        return real_verify(*args, **kwargs)

    publisher_mod._verify_snapshot = fail_after_rename  # type: ignore[assignment]
    try:
        engine, factory = _make_session_factory(db_path)
        try:
            async with factory() as session:
                with pytest.raises(CkbPublishError):
                    await publisher.publish_rendered(
                        session=session,
                        case_id=case.id,
                        build_id=snapshot.build.id,
                        wiki_version_id=snapshot.wiki_version.id,  # type: ignore[union-attr]
                        rendered=rendered,
                        snapshot=snapshot,
                        idempotency_key="after-rename",
                    )
                await session.rollback()
        finally:
            await engine.dispose()
    finally:
        publisher_mod._verify_snapshot = real_verify  # type: ignore[assignment]

    # No ambiguous CURRENT: pointer rolled back to previous (none).
    assert _read_current(storage_root, case.id) is None
    state = await _current_state(db_path, case.id)
    assert state["current_id"] is None
    assert state["published_current_count"] == 0
    # No temp pointer left behind.
    current_tmp = storage_root / "ckb" / str(case.id) / "CURRENT.tmp"
    assert not current_tmp.exists()


@pytest.mark.asyncio
async def test_cross_case_publish_isolation_parallel(tmp_path: Path) -> None:
    """Parallel publishes for different cases do not interfere."""
    db_path = tmp_path / "ckb.db"
    await _init_db(db_path)
    storage_root = tmp_path / "storage"

    engine, factory = _make_session_factory(db_path)
    try:
        async with factory() as session:
            case_a = await _make_case(session, suffix="iso-a")
            doc_a = await _make_doc(session, case_a, suffix="a")
            snap_a = await _seed_snapshot(session, case=case_a, doc=doc_a, suffix="a")
            case_b = await _make_case(session, suffix="iso-b")
            doc_b = await _make_doc(session, case_b, suffix="b")
            snap_b = await _seed_snapshot(session, case=case_b, doc=doc_b, suffix="b")
            case_a_id = case_a.id
            case_b_id = case_b.id
            await session.commit()
    finally:
        await engine.dispose()

    rendered_a = render_wiki(snap_a)
    rendered_b = render_wiki(snap_b)
    barrier = threading.Barrier(2)
    results: dict[str, Any] = {}

    def make_worker(
        name: str, case_id: uuid.UUID, snap: CkbWikiSnapshot, rendered: Any
    ) -> threading.Thread:
        def _worker() -> None:
            async def _run_one() -> Any:
                eng, fac = _make_session_factory(db_path)
                try:
                    async with fac() as session:
                        publisher = CkbWikiPublisher(storage_root=storage_root)
                        res = await publisher.publish_rendered(
                            session=session,
                            case_id=case_id,
                            build_id=snap.build.id,
                            wiki_version_id=snap.wiki_version.id,  # type: ignore[union-attr]
                            rendered=rendered,
                            snapshot=snap,
                            idempotency_key=f"key-{name}",
                        )
                        await session.commit()
                        return res
                finally:
                    await eng.dispose()

            try:
                barrier.wait(timeout=10)
                results[name] = _run(_run_one())
            except Exception as exc:
                results[f"{name}_err"] = exc

        return threading.Thread(name=name, target=_worker)

    ta = make_worker("a", case_a_id, snap_a, rendered_a)
    tb = make_worker("b", case_b_id, snap_b, rendered_b)
    ta.start()
    tb.start()
    ta.join(timeout=15)
    tb.join(timeout=15)
    assert not ta.is_alive()
    assert not tb.is_alive()

    assert "a_err" not in results, f"case A publish failed: {results.get('a_err')!r}"
    assert "b_err" not in results, f"case B publish failed: {results.get('b_err')!r}"
    assert results["a"].idempotent is False
    assert results["b"].idempotent is False

    # Each case has its own current.
    state_a = await _current_state(db_path, case_a_id)
    state_b = await _current_state(db_path, case_b_id)
    assert state_a["published_current_count"] == 1
    assert state_b["published_current_count"] == 1
    assert state_a["current_id"] == str(snap_a.wiki_version.id)
    assert state_b["current_id"] == str(snap_b.wiki_version.id)

    current_a = _read_current(storage_root, case_a_id)
    current_b = _read_current(storage_root, case_b_id)
    assert current_a == f"snapshots/{snap_a.build.id}"
    assert current_b == f"snapshots/{snap_b.build.id}"
    assert current_a != current_b

    # Manifests are readable and case-scoped.
    publisher = CkbWikiPublisher(storage_root=storage_root)
    manifest_a = publisher.read_published_manifest(case_id=str(case_a_id))
    manifest_b = publisher.read_published_manifest(case_id=str(case_b_id))
    assert manifest_a is not None and manifest_b is not None
    assert manifest_a["case_id"] == str(case_a_id)
    assert manifest_b["case_id"] == str(case_b_id)
    assert manifest_a["build_id"] == str(snap_a.build.id)
    assert manifest_b["build_id"] == str(snap_b.build.id)
