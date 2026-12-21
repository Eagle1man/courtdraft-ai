from __future__ import annotations

import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest
import pytest_asyncio
import sqlalchemy as sa
from sqlalchemy import inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db.ckb_repository import CkbRepository
from app.models import ckb as ckb_models
from app.models.entities import Base, Case, CaseDocument

# Миграции/скрипты живут относительно корня репозитория.
REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
MIGRATION_SMOKE = REPO_ROOT / "scripts" / "migration_smoke.py"
CKB_MIGRATION = (
    BACKEND_DIR / "alembic" / "versions" / "20261206_1200_c0b000000001_ckb_storage.py"
)

# Все CKB-таблицы, которые должна создать миграция/metadata.
CKB_TABLES = {
    "ckb_document_versions",
    "ckb_canonical_texts",
    "ckb_source_spans",
    "ckb_build_runs",
    "ckb_wiki_versions",
    "ckb_publication_pointers",
    "ckb_entities",
    "ckb_entity_mentions",
    "ckb_events",
    "ckb_assertions",
    "ckb_assertion_evidence_links",
    "ckb_event_mentions",
    "ckb_event_identity_decisions",
    "ckb_contradictions",
    "ckb_questions",
    "ckb_legacy_mappings",
}


def _utc_now() -> datetime:
    # timezone-aware UTC, как требует контракт.
    return datetime.now(UTC)


async def _make_case_and_document(
    session: AsyncSession, *, suffix: str = ""
) -> tuple[Case, CaseDocument]:
    case = Case(case_number=f"P-{suffix}", court_name="Court", case_type="civil", category="test")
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
        sha256=("d" * 63) + (suffix[:1] or "0"),
    )
    session.add(doc)
    await session.flush()
    return case, doc


@pytest_asyncio.fixture
async def sqlite_file_session_factory(tmp_path: Path):
    """Файловая SQLite БД (не :memory:) — как в AGENTS.md и существующих тестах."""
    db_path = tmp_path / "ckb_portability.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}", future=True)

    # Важно для переносимости поведения FK/cascade: включаем PRAGMA как в session.py.
    async with engine.begin() as conn:
        await conn.exec_driver_sql("PRAGMA foreign_keys=ON")
        await conn.run_sync(Base.metadata.create_all)

    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        yield factory, db_path
    finally:
        await engine.dispose()


def test_ckb_models_use_portable_types_only() -> None:
    """Статическая проверка portability-контракта по ORM-метаданным."""
    ckb_table_names = {name for name in Base.metadata.tables if name.startswith("ckb_")}
    assert CKB_TABLES.issubset(ckb_table_names)

    forbidden_type_markers = ("JSONB", "ENUM", "SERIAL", "BIGSERIAL")
    for table_name in sorted(CKB_TABLES):
        table = Base.metadata.tables[table_name]
        for column in table.columns:
            type_sql = str(column.type).upper()
            for marker in forbidden_type_markers:
                assert marker not in type_sql, f"{table_name}.{column.name} uses {type_sql}"
            # DateTime должен быть timezone-aware.
            if type_sql.startswith("DATETIME"):
                assert getattr(column.type, "timezone", False) is True, table_name
            # Enum в ORM хранится как String (не native Enum).
            if column.name in {
                "status",
                "publication_status",
                "validation_status",
                "assertion_type",
                "truth_status",
                "verification_status",
                "review_status",
                "question_type",
                "resolution_status",
            }:
                assert "VARCHAR" in type_sql or "STRING" in type_sql or "TEXT" in type_sql

    # Spot-check: ключевые поля действительно Uuid/JSON/String по типу SQLAlchemy.
    ver = Base.metadata.tables["ckb_document_versions"]
    assert isinstance(ver.c.id.type, sa.Uuid)
    assert isinstance(ver.c.page_map_json.type, sa.JSON)
    assert isinstance(ver.c.status.type, sa.String)
    # Явная проверка: это именно JSON, не JSONB-подкласс.
    assert type(ver.c.page_map_json.type) is sa.JSON


def test_ckb_migration_is_batch_safe_and_has_partial_index() -> None:
    """Проверка миграции на SQLite/PostgreSQL-совместимые приёмы."""
    text_content = CKB_MIGRATION.read_text(encoding="utf-8")
    assert "batch_alter_table" in text_content
    assert "sqlite_where=sa.text(\"is_current = 1 AND publication_status = 'published'\")" in text_content
    assert "postgresql_where=sa.text(\"is_current = true AND publication_status = 'published'\")" in text_content
    assert "sa.JSON()" in text_content
    assert "JSONB" not in text_content
    assert "postgresql.ENUM" not in text_content.lower()
    assert "sa.Enum(" not in text_content
    assert "CURRENT_TIMESTAMP" in text_content
    assert "def downgrade()" in text_content
    # downgrade должен удалять CKB-таблицы.
    for table in ["ckb_document_versions", "ckb_source_spans", "ckb_wiki_versions", "ckb_legacy_mappings"]:
        assert table in text_content


@pytest.mark.asyncio
async def test_metadata_create_all_on_sqlite_file_db(sqlite_file_session_factory) -> None:
    """Metadata create_all работает на файловой SQLite (smoke переносимости схемы)."""
    factory, db_path = sqlite_file_session_factory
    assert db_path.exists()

    async with factory() as session:
        conn = await session.connection()
        table_names = await conn.run_sync(
            lambda sync_conn: set(inspect(sync_conn).get_table_names())
        )
        missing = CKB_TABLES - table_names
        assert not missing, f"missing tables: {sorted(missing)}"


@pytest.mark.asyncio
async def test_json_round_trip_and_timezone_behavior(sqlite_file_session_factory) -> None:
    """JSON round-trip и timezone-aware datetime на SQLite."""
    factory, _ = sqlite_file_session_factory
    # Портируемый паттерн для проекта: хранить UTC-aware datetime.
    aware_ingested_utc = datetime(2026, 12, 6, 9, 30, 0, tzinfo=UTC)

    async with factory() as session:
        case, doc = await _make_case_and_document(session, suffix="json")
        repo = CkbRepository(session)
        version = await repo.create_document_version(
            case_id=case.id,
            document_id=doc.id,
            source_text_hash="1" * 64,
            canonical_text_hash="2" * 64,
            canonical_text_version="canon-v1",
            parser_version="parser-v1",
            ocr_version=None,
            normalization_version="norm-v1",
            page_map_json=[
                {"page_no": 1, "page_start_offset": 0, "page_end_offset": 5, "meta": {"a": [1, 2]}},
            ],
            page_count=1,
            char_count=5,
            ingested_at=aware_ingested_utc,
            build_input_fingerprint="fp-json",
            status="draft",
        )
        canonical = await repo.upsert_canonical_text(
            case_id=case.id,
            document_version_id=version.id,
            canonical_text_version="canon-v1",
            normalization_version="norm-v1",
            canonical_text="hello",
            canonical_text_hash="2" * 64,
            page_map_json={"pages": [1], "nested": {"ok": True, "n": 3}},
        )
        await session.commit()
        version_id = version.id
        canonical_id = canonical.id
        case_id = case.id

    async with factory() as session:
        repo = CkbRepository(session)
        got_version = await repo.get_document_version(case_id, version_id)
        got_canonical = await repo.get_canonical_text_by_document_version(case_id, version_id)
        assert got_version is not None
        assert got_canonical is not None
        assert got_canonical.id == canonical_id

        # JSON round-trip (dict/list/nested).
        assert got_version.page_map_json[0]["meta"] == {"a": [1, 2]}
        assert got_canonical.page_map_json == {"pages": [1], "nested": {"ok": True, "n": 3}}

        # Timezone: SQLite не хранит tzinfo. Портируемый инвариант —
        # момент времени в UTC сохраняется при UTC-aware записи.
        stored = got_version.ingested_at
        if stored.tzinfo is None:
            stored = stored.replace(tzinfo=UTC)
        assert stored.astimezone(UTC) == aware_ingested_utc

        # updated_at/created_at должны быть выставлены (server/client defaults).
        assert got_version.created_at is not None
        assert got_version.updated_at is not None


@pytest.mark.asyncio
async def test_partial_unique_current_published_index_sqlite(sqlite_file_session_factory) -> None:
    """Partial unique index: только один current+published на case в SQLite."""
    factory, _ = sqlite_file_session_factory
    async with factory() as session:
        case_a, _doc = await _make_case_and_document(session, suffix="a")
        case_b, _doc_b = await _make_case_and_document(session, suffix="b")
        repo = CkbRepository(session)
        build_a = await repo.create_build_run(
            case_id=case_a.id,
            run_id=_uuid(),
            status="validating",
            mode="build_only",
            started_at=_utc_now(),
            finished_at=None,
            input_snapshot_hash="in-a",
            document_manifest_ids=[],
            document_version_ids=[],
            source_hashes_json={},
            component_versions_json={},
            renderer_version="r1",
            schema_version="ckb.v1",
            counters_json={},
            error_json=None,
            idempotency_key="k-a",
        )
        build_b = await repo.create_build_run(
            case_id=case_b.id,
            run_id=_uuid(),
            status="validating",
            mode="build_only",
            started_at=_utc_now(),
            finished_at=None,
            input_snapshot_hash="in-b",
            document_manifest_ids=[],
            document_version_ids=[],
            source_hashes_json={},
            component_versions_json={},
            renderer_version="r1",
            schema_version="ckb.v1",
            counters_json={},
            error_json=None,
            idempotency_key="k-b",
        )

        v_a1 = await repo.create_wiki_version(
            case_id=case_a.id,
            wiki_build_id=build_a.id,
            publication_status="published",
            is_current=True,
            previous_version_id=None,
            published_at=_utc_now(),
            snapshot_path="a/v1",
            current_pointer="CURRENT",
            manifest_sha256="a" * 64,
            content_checksum_json={},
            page_index_json=[],
            input_snapshot_hash="in-a",
            builder_version="b1",
            compat_notes=None,
        )
        # Другой case может иметь свой current+published (unique scoped by case_id).
        await repo.create_wiki_version(
            case_id=case_b.id,
            wiki_build_id=build_b.id,
            publication_status="published",
            is_current=True,
            previous_version_id=None,
            published_at=_utc_now(),
            snapshot_path="b/v1",
            current_pointer="CURRENT",
            manifest_sha256="b" * 64,
            content_checksum_json={},
            page_index_json=[],
            input_snapshot_hash="in-b",
            builder_version="b1",
            compat_notes=None,
        )
        # В том же case допускается published, но не current (partial index не должен сработать).
        await repo.create_wiki_version(
            case_id=case_a.id,
            wiki_build_id=build_a.id,
            publication_status="published",
            is_current=False,
            previous_version_id=v_a1.id,
            published_at=_utc_now(),
            snapshot_path="a/v0",
            current_pointer="CURRENT",
            manifest_sha256="c" * 64,
            content_checksum_json={},
            page_index_json=[],
            input_snapshot_hash="in-a",
            builder_version="b1",
            compat_notes=None,
        )
        # И current, но не published (условие индекса ложное) — тоже допускается.
        await repo.create_wiki_version(
            case_id=case_a.id,
            wiki_build_id=build_a.id,
            publication_status="staged",
            is_current=True,
            previous_version_id=v_a1.id,
            published_at=None,
            snapshot_path="a/staged",
            current_pointer="CURRENT",
            manifest_sha256="d" * 64,
            content_checksum_json={},
            page_index_json=[],
            input_snapshot_hash="in-a",
            builder_version="b1",
            compat_notes=None,
        )
        await session.commit()

    async with factory() as session:
        repo = CkbRepository(session)
        # Вторая current+published для того же case должна ломать partial unique index.
        build_a2 = await repo.create_build_run(
            case_id=case_a.id,
            run_id=_uuid(),
            status="validating",
            mode="build_only",
            started_at=_utc_now(),
            finished_at=None,
            input_snapshot_hash="in-a2",
            document_manifest_ids=[],
            document_version_ids=[],
            source_hashes_json={},
            component_versions_json={},
            renderer_version="r1",
            schema_version="ckb.v1",
            counters_json={},
            error_json=None,
            idempotency_key="k-a2",
        )
        # repo.create_wiki_version делает flush(), поэтому нарушение может всплыть
        # либо на create, либо на commit — принимаем оба варианта.
        with pytest.raises(IntegrityError):
            await repo.create_wiki_version(
                case_id=case_a.id,
                wiki_build_id=build_a2.id,
                publication_status="published",
                is_current=True,
                previous_version_id=None,
                published_at=_utc_now(),
                snapshot_path="a/v2",
                current_pointer="CURRENT",
                manifest_sha256="e" * 64,
                content_checksum_json={},
                page_index_json=[],
                input_snapshot_hash="in-a2",
                builder_version="b1",
                compat_notes=None,
            )
            await session.commit()
        await session.rollback()


def _uuid():  # type: ignore[no-untyped-def]
    import uuid

    return uuid.uuid4()


@pytest.mark.asyncio
async def test_fk_enforced_and_cascade_delete_on_sqlite(sqlite_file_session_factory) -> None:
    """FK включены (PRAGMA) и каскадное удаление case чистит CKB-строки."""
    factory, _ = sqlite_file_session_factory
    async with factory() as session:
        case, doc = await _make_case_and_document(session, suffix="fk")
        repo = CkbRepository(session)
        version = await repo.create_document_version(
            case_id=case.id,
            document_id=doc.id,
            source_text_hash="1" * 64,
            canonical_text_hash="2" * 64,
            canonical_text_version="canon-v1",
            parser_version="parser-v1",
            ocr_version=None,
            normalization_version="norm-v1",
            page_map_json=[],
            page_count=0,
            char_count=0,
            ingested_at=_utc_now(),
            build_input_fingerprint="fp",
            status="draft",
        )
        await repo.create_source_span(
            case_id=case.id,
            document_id=doc.id,
            document_version_id=version.id,
            canonical_text_version="canon-v1",
            page_no=None,
            paragraph_no=None,
            char_start=None,
            char_end=None,
            quote_exact="q",
            quote_normalized="q",
            quote_sha256="3" * 64,
            bbox_json=None,
            locator_hash=None,
            anchor_confidence=0.0,
            validation_status="unverified",
            validator="test",
            validated_at=None,
            source_kind="manual_anchor",
        )
        await session.commit()
        case_id = case.id
        version_id = version.id

    # FK violation: несуществующий case_id.
    async with factory() as session:
        repo = CkbRepository(session)
        with pytest.raises(IntegrityError):
            await repo.create_build_run(
                case_id=_uuid(),
                run_id=_uuid(),
                status="queued",
                mode="build_only",
                started_at=None,
                finished_at=None,
                input_snapshot_hash="x",
                document_manifest_ids=[],
                document_version_ids=[],
                source_hashes_json={},
                component_versions_json={},
                renderer_version="r",
                schema_version="ckb.v1",
                counters_json={},
                error_json=None,
                idempotency_key=None,
            )
            await session.commit()
        await session.rollback()

    # Cascade: удаление case удаляет CKB rows.
    async with factory() as session:
        case = await session.get(Case, case_id)
        assert case is not None
        await session.delete(case)
        await session.commit()

    async with factory() as session:
        got = await session.get(ckb_models.CkbDocumentVersion, version_id)
        assert got is None
        spans = (await session.execute(select(ckb_models.CkbSourceSpan))).scalars().all()
        assert spans == []


@pytest.mark.asyncio
async def test_cross_case_document_fk_integrity(sqlite_file_session_factory) -> None:
    """DB-level FK не даёт привязать version к несуществующему document/case pair.

    Примечание: перекрёстный case/document (оба существуют, но принадлежат разным case)
    на уровне DB допускается FK-ами (FK проверяет только существование id), поэтому
    защита от cross-case link — ответственность репозитория (см. test_ckb_storage.py).
    Этот тест фиксирует фактическую границу: DB ловит несуществующие ссылки.
    """
    factory, _ = sqlite_file_session_factory
    async with factory() as session:
        case, _doc = await _make_case_and_document(session, suffix="xdb")
        repo = CkbRepository(session)
        with pytest.raises(IntegrityError):
            await repo.create_document_version(
                case_id=case.id,
                document_id=_uuid(),  # несуществующий document
                source_text_hash="1" * 64,
                canonical_text_hash="2" * 64,
                canonical_text_version="canon-v1",
                parser_version="parser-v1",
                ocr_version=None,
                normalization_version="norm-v1",
                page_map_json=[],
                page_count=0,
                char_count=0,
                ingested_at=_utc_now(),
                build_input_fingerprint="fp",
                status="draft",
            )
            await session.commit()
        await session.rollback()


def test_alembic_migration_upgrade_downgrade_smoke_script() -> None:
    """Smoke существующего migration-скрипта (SQLite temp DB, upgrade head + downgrade base)."""
    assert MIGRATION_SMOKE.exists(), f"missing script: {MIGRATION_SMOKE}"
    env = os.environ.copy()
    env.setdefault("PYTHONIOENCODING", "utf-8")
    # Запускаем скрипт тем же интерпретатором; рабочая директория не важна (скрипт сам вычисляет root).
    proc = subprocess.run(
        [sys.executable, str(MIGRATION_SMOKE)],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
        check=False,
    )
    output = (proc.stdout or "") + "\n" + (proc.stderr or "")
    assert proc.returncode == 0, output[-4000:]
    assert "SMOKE OK" in output
