from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import uuid
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
PREVIOUS_HEAD = "4a42372ae6fa"
CKB_HEAD = "c0b000000001"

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


def _run_alembic(db_path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    cmd = [sys.executable, "-m", "alembic", *args]
    env = os.environ.copy()
    env["DATABASE_URL"] = f"sqlite+aiosqlite:///{db_path.as_posix()}"
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return subprocess.run(
        cmd,
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=300,
    )


def _connect(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA foreign_keys=ON")
    conn.row_factory = sqlite3.Row
    return conn


def _table_names(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    return {str(r[0]) for r in rows}


def _table_info(conn: sqlite3.Connection, table: str) -> dict[str, dict[str, object]]:
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    # cid, name, type, notnull, dflt_value, pk
    return {
        str(r[1]): {
            "notnull": bool(r[3]),
            "default": r[4],
            "pk": bool(r[5]),
            "type": str(r[2]),
        }
        for r in rows
    }


def _insert_row(conn: sqlite3.Connection, table: str, values: dict[str, object]) -> None:
    """Insert a row, filling required-no-default columns with safe minimal values.

    This keeps the test resilient to additive columns in the previous-head schema
    while still using explicit values for the fields the assertions care about.
    """
    info = _table_info(conn, table)
    row: dict[str, object] = {}
    for col, meta in info.items():
        if col in values:
            row[col] = values[col]
            continue
        if meta["default"] is not None or not meta["notnull"]:
            # nullable or has DB default -> omit
            continue
        # Required with no default: provide a conservative fallback.
        col_type = str(meta["type"]).upper()
        if "INT" in col_type or "BOOL" in col_type:
            row[col] = 0
        elif "BLOB" in col_type:
            row[col] = b""
        else:
            # TEXT/CHAR/UUID/JSON/datetime-as-text all accept a string.
            row[col] = ""
    cols = list(row.keys())
    placeholders = ", ".join(["?"] * len(cols))
    sql = f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({placeholders})"
    conn.execute(sql, [row[c] for c in cols])


def _fetch_all(conn: sqlite3.Connection, sql: str, params: tuple[object, ...] = ()) -> list[dict[str, object]]:
    rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


def _assert_alembic_ok(result: subprocess.CompletedProcess[str], *expected: str) -> None:
    output = (result.stdout or "") + "\n" + (result.stderr or "")
    assert result.returncode == 0, output[-4000:]
    for token in expected:
        assert token in output, output[-4000:]


def test_ckb_migration_on_existing_sqlite_db(tmp_path: Path) -> None:
    db_path = tmp_path / "existing.db"

    # 1) Create DB at previous head with minimal existing case/document/span data.
    r = _run_alembic(db_path, "upgrade", PREVIOUS_HEAD)
    _assert_alembic_ok(r)

    case_id = uuid.uuid4().hex
    doc_id = uuid.uuid4().hex
    manifest_id = uuid.uuid4().hex
    span_id = uuid.uuid4().hex
    now = "2026-12-06 12:00:00"

    conn = _connect(db_path)
    try:
        _insert_row(
            conn,
            "cases",
            {
                "id": case_id,
                "case_number": "A-1/2026",
                "court_name": "Test Court",
                "case_type": "civil",
                "category": "test",
                "status": "NEW",
                "is_synthetic": 0,
                "student_code": "s1",
                "created_at": now,
                "updated_at": now,
            },
        )
        _insert_row(
            conn,
            "case_documents",
            {
                "id": doc_id,
                "case_id": case_id,
                "filename": "evidence.txt",
                "document_type": "OTHER",
                "mime_type": "text/plain",
                "page_count": 1,
                "text": "hello world",
                "metadata": json.dumps({"k": "v"}, ensure_ascii=False),
                "sha256": "a" * 64,
                "created_at": now,
                "updated_at": now,
            },
        )
        _insert_row(
            conn,
            "document_manifests",
            {
                "id": manifest_id,
                "case_id": case_id,
                "original_filename": "evidence.txt",
                "stored_filename": "evidence.txt",
                "storage_path": "cases/x/evidence.txt",
                "media_type": "text/plain",
                "source_hash": "b" * 64,
                "file_size": 11,
                "status": "completed",
                "is_duplicate": 0,
                "document_version": 1,
                "metadata_json": json.dumps({}),
                "case_document_id": doc_id,
                "page_count": 1,
                "extractor_version": "v1",
                "ocr_version": "",
                "error": "",
                "created_at": now,
                "updated_at": now,
            },
        )
        _insert_row(
            conn,
            "document_spans",
            {
                "id": span_id,
                "case_id": case_id,
                "manifest_id": manifest_id,
                "case_document_id": doc_id,
                "page_id": None,
                "chunk_index": 0,
                "page_number": 1,
                "page_label": "1",
                "char_start": 0,
                "char_end": 5,
                "bbox": None,
                "quote": "hello",
                "text_hash": "c" * 64,
                "extractor_version": "v1",
                "metadata_json": json.dumps({"source": "test"}),
                "created_at": now,
                "updated_at": now,
            },
        )
        conn.commit()

        case_before = _fetch_all(conn, "SELECT id, case_number, court_name, status FROM cases")
        doc_before = _fetch_all(
            conn,
            "SELECT id, case_id, filename, text, sha256 FROM case_documents",
        )
        span_before = _fetch_all(
            conn,
            "SELECT id, case_id, manifest_id, case_document_id, quote, text_hash FROM document_spans",
        )
    finally:
        conn.close()

    assert len(case_before) == 1
    assert len(doc_before) == 1
    assert len(span_before) == 1

    # 2) Upgrade to CKB head; CKB tables exist; existing rows intact.
    r = _run_alembic(db_path, "upgrade", CKB_HEAD)
    _assert_alembic_ok(r)

    conn = _connect(db_path)
    try:
        tables_after_upgrade = _table_names(conn)
        missing = CKB_TABLES - tables_after_upgrade
        assert not missing, f"missing CKB tables: {sorted(missing)}"

        case_after = _fetch_all(conn, "SELECT id, case_number, court_name, status FROM cases")
        doc_after = _fetch_all(
            conn,
            "SELECT id, case_id, filename, text, sha256 FROM case_documents",
        )
        span_after = _fetch_all(
            conn,
            "SELECT id, case_id, manifest_id, case_document_id, quote, text_hash FROM document_spans",
        )
        assert case_after == case_before
        assert doc_after == doc_before
        assert span_after == span_before

        # 3) Insert CKB rows with FK to existing case/document; cascade behavior.
        version_id = uuid.uuid4().hex
        canonical_id = uuid.uuid4().hex
        ckb_span_id = uuid.uuid4().hex
        build_id = uuid.uuid4().hex
        question_id = uuid.uuid4().hex

        _insert_row(
            conn,
            "ckb_document_versions",
            {
                "id": version_id,
                "case_id": case_id,
                "document_id": doc_id,
                "source_text_hash": "1" * 64,
                "canonical_text_hash": "2" * 64,
                "canonical_text_version": "canon-v1",
                "parser_version": "parser-v1",
                "ocr_version": None,
                "normalization_version": "norm-v1",
                "page_map_json": json.dumps([{"page_no": 1}]),
                "page_count": 1,
                "char_count": 11,
                "ingested_at": now,
                "build_input_fingerprint": "fp-1",
                "status": "draft",
                "created_at": now,
                "updated_at": now,
            },
        )
        _insert_row(
            conn,
            "ckb_canonical_texts",
            {
                "id": canonical_id,
                "case_id": case_id,
                "document_version_id": version_id,
                "canonical_text_version": "canon-v1",
                "normalization_version": "norm-v1",
                "canonical_text": "hello world",
                "canonical_text_hash": "2" * 64,
                "page_map_json": json.dumps({"pages": [1]}),
                "created_at": now,
                "updated_at": now,
            },
        )
        _insert_row(
            conn,
            "ckb_source_spans",
            {
                "id": ckb_span_id,
                "case_id": case_id,
                "document_id": doc_id,
                "document_version_id": version_id,
                "canonical_text_version": "canon-v1",
                "page_no": 1,
                "paragraph_no": 1,
                "char_start": 0,
                "char_end": 5,
                "quote_exact": "hello",
                "quote_normalized": "hello",
                "quote_sha256": "3" * 64,
                "bbox_json": json.dumps({"x": 1, "y": 2}),
                "locator_hash": "loc-1",
                "anchor_confidence": 1.0,
                "validation_status": "verified",
                "validator": "test",
                "validated_at": now,
                "source_kind": "manual_anchor",
                "created_at": now,
                "updated_at": now,
            },
        )
        _insert_row(
            conn,
            "ckb_build_runs",
            {
                "id": build_id,
                "case_id": case_id,
                "run_id": uuid.uuid4().hex,
                "status": "completed",
                "mode": "build_only",
                "started_at": now,
                "finished_at": now,
                "input_snapshot_hash": "snap-1",
                "document_manifest_ids": json.dumps([manifest_id]),
                "document_version_ids": json.dumps([version_id]),
                "source_hashes_json": json.dumps({"doc": "1"}),
                "component_versions_json": json.dumps({"builder": "v1"}),
                "renderer_version": "r1",
                "schema_version": "ckb.v1",
                "counters_json": json.dumps({"events": 0}),
                "error_json": None,
                "idempotency_key": "idem-1",
                "created_at": now,
                "updated_at": now,
            },
        )
        _insert_row(
            conn,
            "ckb_questions",
            {
                "id": question_id,
                "case_id": case_id,
                "build_id": build_id,
                "question_type": "clarification",
                "status": "open",
                "priority": "high",
                "question_text": "Q?",
                "related_assertion_ids": json.dumps([]),
                "related_event_ids": json.dumps([]),
                "related_source_span_ids": json.dumps([ckb_span_id]),
                "blocking_reason": None,
                "recommended_action": None,
                "resolved_at": None,
                "created_at": now,
                "updated_at": now,
            },
        )
        conn.commit()

        # FK to existing case/document is real (rows are readable).
        ckb_rows = _fetch_all(
            conn,
            "SELECT id, case_id, document_id FROM ckb_document_versions WHERE case_id = ?",
            (case_id,),
        )
        assert len(ckb_rows) == 1
        assert ckb_rows[0]["document_id"] == doc_id

        # Cascade behavior: deleting a disposable case removes dependent CKB rows.
        cascade_case_id = uuid.uuid4().hex
        cascade_doc_id = uuid.uuid4().hex
        cascade_version_id = uuid.uuid4().hex
        _insert_row(
            conn,
            "cases",
            {
                "id": cascade_case_id,
                "case_number": "A-2/2026",
                "court_name": "Test Court",
                "case_type": "civil",
                "category": "test",
                "status": "NEW",
                "is_synthetic": 0,
                "student_code": "s2",
                "created_at": now,
                "updated_at": now,
            },
        )
        _insert_row(
            conn,
            "case_documents",
            {
                "id": cascade_doc_id,
                "case_id": cascade_case_id,
                "filename": "cascade.txt",
                "document_type": "OTHER",
                "mime_type": "text/plain",
                "page_count": 1,
                "text": "cascade",
                "metadata": json.dumps({}),
                "sha256": "d" * 64,
                "created_at": now,
                "updated_at": now,
            },
        )
        _insert_row(
            conn,
            "ckb_document_versions",
            {
                "id": cascade_version_id,
                "case_id": cascade_case_id,
                "document_id": cascade_doc_id,
                "source_text_hash": "4" * 64,
                "canonical_text_hash": "5" * 64,
                "canonical_text_version": "canon-v1",
                "parser_version": "parser-v1",
                "ocr_version": None,
                "normalization_version": "norm-v1",
                "page_map_json": json.dumps([]),
                "page_count": 0,
                "char_count": 0,
                "ingested_at": now,
                "build_input_fingerprint": "fp-cascade",
                "status": "draft",
                "created_at": now,
                "updated_at": now,
            },
        )
        conn.commit()

        conn.execute("DELETE FROM cases WHERE id = ?", (cascade_case_id,))
        conn.commit()
        cascaded_versions = _fetch_all(
            conn,
            "SELECT id FROM ckb_document_versions WHERE case_id = ?",
            (cascade_case_id,),
        )
        cascaded_docs = _fetch_all(
            conn,
            "SELECT id FROM case_documents WHERE case_id = ?",
            (cascade_case_id,),
        )
        assert cascaded_versions == []
        assert cascaded_docs == []

        # Original existing rows remain intact after CKB inserts/cascade of another case.
        case_still_there = _fetch_all(conn, "SELECT id FROM cases WHERE id = ?", (case_id,))
        doc_still_there = _fetch_all(conn, "SELECT id FROM case_documents WHERE id = ?", (doc_id,))
        span_still_there = _fetch_all(conn, "SELECT id FROM document_spans WHERE id = ?", (span_id,))
        assert len(case_still_there) == 1
        assert len(doc_still_there) == 1
        assert len(span_still_there) == 1
    finally:
        conn.close()

    # 4) Downgrade to previous head removes CKB tables but preserves existing data.
    r = _run_alembic(db_path, "downgrade", PREVIOUS_HEAD)
    _assert_alembic_ok(r)

    conn = _connect(db_path)
    try:
        tables_after_downgrade = _table_names(conn)
        assert CKB_TABLES.isdisjoint(tables_after_downgrade)

        case_after_downgrade = _fetch_all(
            conn, "SELECT id, case_number, court_name, status FROM cases"
        )
        doc_after_downgrade = _fetch_all(
            conn,
            "SELECT id, case_id, filename, text, sha256 FROM case_documents",
        )
        span_after_downgrade = _fetch_all(
            conn,
            "SELECT id, case_id, manifest_id, case_document_id, quote, text_hash FROM document_spans",
        )
        assert case_after_downgrade == case_before
        assert doc_after_downgrade == doc_before
        assert span_after_downgrade == span_before
    finally:
        conn.close()

    # 5) Re-upgrade works; no drift.
    r = _run_alembic(db_path, "upgrade", CKB_HEAD)
    _assert_alembic_ok(r)

    # После CKB появились новые миграции (например, карточки дела).
    # alembic check сравнивает БД с актуальным head, поэтому обновляем
    # до head: иначе он справедливо сообщает "Target database is not up to date".
    r = _run_alembic(db_path, "upgrade", "head")
    _assert_alembic_ok(r)

    conn = _connect(db_path)
    try:
        tables_after_reupgrade = _table_names(conn)
        assert CKB_TABLES.issubset(tables_after_reupgrade)
        case_after = _fetch_all(conn, "SELECT id, case_number, court_name, status FROM cases")
        doc_after = _fetch_all(
            conn,
            "SELECT id, case_id, filename, text, sha256 FROM case_documents",
        )
        span_after = _fetch_all(
            conn,
            "SELECT id, case_id, manifest_id, case_document_id, quote, text_hash FROM document_spans",
        )
        assert case_after == case_before
        assert doc_after == doc_before
        assert span_after == span_before
    finally:
        conn.close()

    r = _run_alembic(db_path, "check")
    _assert_alembic_ok(r, "No new upgrade operations detected")
