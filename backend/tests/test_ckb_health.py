from __future__ import annotations

import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import CaseKnowledgeWikiMode, Settings
from app.db.ckb_repository import CkbRepository
from app.models import ckb as ckb_models  # noqa: F401 - registers tables in Base.metadata
from app.models.entities import Base, Case, CaseDocument
from app.services.ckb.health import CkbHealthStatus, evaluate_ckb_health
from app.services.ckb.publisher import CkbWikiPublisher
from app.services.ckb.wiki_materializer import CkbWikiSnapshot, render_wiki


@pytest_asyncio.fixture
async def session_factory(tmp_path: Path):
    db_path = tmp_path / "ckb_health_test.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        yield engine, factory
    finally:
        await engine.dispose()


async def _make_case_and_document(
    session: AsyncSession, *, suffix: str = ""
) -> tuple[Case, CaseDocument]:
    case = Case(
        case_number=f"H-1{suffix}",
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
        sha256="a" * 64,
    )
    session.add(doc)
    await session.flush()
    return case, doc


def _now() -> datetime:
    return datetime.now(UTC)


async def _seed_published_snapshot(
    *,
    session: AsyncSession,
    storage_root: Path,
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    case, doc = await _make_case_and_document(session)
    repo = CkbRepository(session)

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

    build = await repo.create_build_run(
        case_id=case.id,
        run_id=uuid.uuid4(),
        status="validated",
        mode="build_only",
        started_at=_now(),
        finished_at=_now(),
        input_snapshot_hash="in-1",
        document_manifest_ids=[str(doc.id)],
        document_version_ids=[str(doc_version.id)],
        source_hashes_json={str(doc_version.id): "2" * 64},
        component_versions_json={"schema": "ckb.v1"},
        renderer_version="ckb-wiki-materializer-v1",
        schema_version="ckb.v1",
        counters_json={"documents": 1},
        error_json=None,
        idempotency_key="build-health-1",
    )
    wiki_version = await repo.create_wiki_version(
        case_id=case.id,
        wiki_build_id=build.id,
        publication_status="staged",
        is_current=False,
        previous_version_id=None,
        published_at=None,
        snapshot_path="pending",
        current_pointer="CURRENT",
        manifest_sha256="0" * 64,
        content_checksum_json={},
        page_index_json=[],
        input_snapshot_hash="in-1",
        builder_version="ckb-wiki-materializer-v1",
        compat_notes=None,
    )
    await session.flush()

    snapshot = CkbWikiSnapshot(
        case_id=str(case.id),
        build=build,
        wiki_version=wiki_version,
        source_spans=[span],
        assertions=[],
        events=[],
        entities=[],
        contradictions=[],
        questions=[],
    )
    rendered = render_wiki(snapshot)
    publisher = CkbWikiPublisher(storage_root=storage_root)
    await publisher.publish_rendered(
        session=session,
        case_id=case.id,
        build_id=build.id,
        wiki_version_id=wiki_version.id,
        rendered=rendered,
        snapshot=snapshot,
        idempotency_key="health-publish-1",
        enforce_gate=True,
    )
    await session.commit()
    return case.id, build.id, wiki_version.id


def _settings(*, enabled: bool, mode: CaseKnowledgeWikiMode, tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        case_knowledge_wiki_enabled=enabled,
        case_knowledge_wiki_mode=mode,
        storage_dir=tmp_path / "storage",
        audit_log_path=tmp_path / "audit" / "audit.jsonl",
    )


@pytest.mark.asyncio
async def test_health_disabled_when_ckb_off(tmp_path: Path) -> None:
    settings = _settings(enabled=False, mode=CaseKnowledgeWikiMode.OFF, tmp_path=tmp_path)
    report = await evaluate_ckb_health(settings=settings)

    assert report.enabled is False
    assert report.status == CkbHealthStatus.DISABLED
    names = [check.name for check in report.checks]
    assert "ckb_config" in names
    assert "ckb_feature_gate" in names
    # Feature-gated: no DB/storage probes when disabled.
    assert "ckb_db_schema" not in names
    assert "ckb_current_manifest" not in names


@pytest.mark.asyncio
async def test_health_all_ok_with_temp_db_and_snapshot(session_factory, tmp_path: Path) -> None:
    engine, factory = session_factory
    storage_root = tmp_path / "storage" / "ckb_storage"
    async with factory() as session:
        case_id, _build_id, _wiki_version_id = await _seed_published_snapshot(
            session=session, storage_root=storage_root
        )

    settings = _settings(enabled=True, mode=CaseKnowledgeWikiMode.BUILD_ONLY, tmp_path=tmp_path)
    async with factory() as session:
        report = await evaluate_ckb_health(
            settings=settings,
            engine=engine,
            session=session,
            storage_root=storage_root,
            case_id=case_id,
        )

    assert report.enabled is True
    assert report.status == CkbHealthStatus.OK
    by_name = {check.name: check for check in report.checks}
    assert by_name["ckb_config"].status == CkbHealthStatus.OK
    assert by_name["ckb_db_schema"].status == CkbHealthStatus.OK
    assert by_name["ckb_case_scope"].status == CkbHealthStatus.OK
    assert by_name["ckb_storage"].status == CkbHealthStatus.OK
    assert by_name["ckb_current_manifest"].status == CkbHealthStatus.OK
    assert by_name["ckb_last_publish_run"].status == CkbHealthStatus.OK
    assert by_name["ckb_query_read_only"].status == CkbHealthStatus.OK
    assert by_name["ckb_ledger"].status == CkbHealthStatus.OK
    assert report.summary["fail"] == 0


@pytest.mark.asyncio
async def test_health_missing_table_fails(tmp_path: Path) -> None:
    # Empty DB with no CKB tables.
    empty_path = tmp_path / "empty.db"
    empty_engine = create_async_engine(f"sqlite+aiosqlite:///{empty_path.as_posix()}", future=True)
    factory = async_sessionmaker(empty_engine, class_=AsyncSession, expire_on_commit=False)
    settings = _settings(enabled=True, mode=CaseKnowledgeWikiMode.BUILD_ONLY, tmp_path=tmp_path)
    try:
        async with factory() as session:
            report = await evaluate_ckb_health(
                settings=settings,
                engine=empty_engine,
                session=session,
                storage_root=tmp_path / "storage" / "ckb_storage",
            )
    finally:
        await empty_engine.dispose()

    by_name = {check.name: check for check in report.checks}
    assert by_name["ckb_db_schema"].status == CkbHealthStatus.FAIL
    assert by_name["ckb_db_schema"].data["missing_tables"]
    assert report.status == CkbHealthStatus.FAIL


@pytest.mark.asyncio
async def test_health_current_manifest_mismatch_fails(session_factory, tmp_path: Path) -> None:
    engine, factory = session_factory
    storage_root = tmp_path / "storage" / "ckb_storage"
    async with factory() as session:
        case_id, _build_id, _wiki_version_id = await _seed_published_snapshot(
            session=session, storage_root=storage_root
        )

    # Break CURRENT pointer to simulate mismatch/tamper.
    pointer = storage_root / "ckb" / str(case_id) / "CURRENT"
    pointer.write_text("snapshots/does-not-exist\n", encoding="utf-8")

    settings = _settings(enabled=True, mode=CaseKnowledgeWikiMode.BUILD_ONLY, tmp_path=tmp_path)
    async with factory() as session:
        report = await evaluate_ckb_health(
            settings=settings,
            engine=engine,
            session=session,
            storage_root=storage_root,
            case_id=case_id,
        )

    by_name = {check.name: check for check in report.checks}
    assert by_name["ckb_current_manifest"].status == CkbHealthStatus.FAIL
    assert report.status == CkbHealthStatus.FAIL


@pytest.mark.asyncio
async def test_health_reports_config_default_off(tmp_path: Path) -> None:
    settings = Settings(
        _env_file=None,
        storage_dir=tmp_path / "storage",
        audit_log_path=tmp_path / "audit.log",
    )
    report = await evaluate_ckb_health(settings=settings)

    config = next(check for check in report.checks if check.name == "ckb_config")
    assert config.status == CkbHealthStatus.OK
    assert config.data["case_knowledge_wiki_enabled"] is False
    assert config.data["case_knowledge_wiki_mode"] == "off"
    assert config.data["active_mode_rejected"] is True
    assert report.status == CkbHealthStatus.DISABLED

