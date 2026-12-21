"""Тесты draft local backup/restore для CKB (D-013 NOT SOLVED).

Покрытие:
- backup создаёт manifest и SHA-256 хэши
- restore по умолчанию dry-run и не мутирует target
- checksum mismatch fail-closed
- path traversal в manifest отклоняется
- dry-run не мутирует файловую систему target
"""

from __future__ import annotations

import importlib.util
import json
import sqlite3
from pathlib import Path

import pytest


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    import sys
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def ckb_backup_module():
    root = Path(__file__).resolve().parents[2]
    return _load_module("ckb_backup_script", root / "scripts" / "ckb_backup.py")


@pytest.fixture(scope="module")
def ckb_restore_module():
    root = Path(__file__).resolve().parents[2]
    return _load_module("ckb_restore_script", root / "scripts" / "ckb_restore.py")


def _make_sqlite_db(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE t(id INTEGER PRIMARY KEY, value TEXT)")
        conn.execute("INSERT INTO t(value) VALUES ('hello')")
        conn.commit()
    finally:
        conn.close()


def _make_ckb_snapshot(storage_root: Path, case_id: str) -> Path:
    snap = storage_root / "ckb" / case_id / "snapshots" / "build-1"
    snap.mkdir(parents=True, exist_ok=True)
    (snap / "manifest.json").write_text('{"ok":true}\n', encoding="utf-8")
    (snap / "index.md").write_text("# Index\n", encoding="utf-8")
    # nested file to ensure recursive copy
    nested = snap / "pages"
    nested.mkdir(parents=True, exist_ok=True)
    (nested / "facts.md").write_text("facts\n", encoding="utf-8")
    return snap


def _make_audit(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"event":"case.created","case_id":"case-1"}\n', encoding="utf-8")


def _build_backup(tmp_path: Path, ckb_backup_module, *, case_id: str = "case-1") -> tuple[Path, dict]:
    storage_root = tmp_path / "storage"
    db_path = storage_root / "courtdraft.db"
    audit_path = tmp_path / "audit" / "audit.jsonl"
    _make_sqlite_db(db_path)
    _make_ckb_snapshot(storage_root, case_id)
    _make_audit(audit_path)

    out_dir = tmp_path / "backup_out"
    manifest = ckb_backup_module.build_backup(
        db_path=db_path,
        storage_root=storage_root,
        out_dir=out_dir,
        case_id=case_id,
        audit_path=audit_path,
        dry_run=False,
    )
    return out_dir, manifest


def test_backup_creates_manifest_and_hashes(tmp_path: Path, ckb_backup_module) -> None:
    out_dir, manifest = _build_backup(tmp_path, ckb_backup_module)

    manifest_path = out_dir / "manifest.json"
    assert manifest_path.exists()
    on_disk = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert on_disk["manifest_version"] == "ckb-backup-v1"
    assert on_disk["d013_status"] == "NOT_SOLVED_BACKUP_LOCAL_DRAFT_ONLY"
    assert on_disk["case_id"] == "case-1"
    assert manifest["status"] == "ok"

    files = on_disk["files"]
    paths = [f["path"] for f in files]
    assert "db/courtdraft.db" in paths
    assert "ckb/case-1/snapshots/build-1/manifest.json" in paths
    assert "audit/audit.jsonl" in paths

    # hashes correspond to actual files
    for entry in files:
        p = out_dir / entry["path"]
        assert p.exists()
        assert entry["size_bytes"] == p.stat().st_size
        assert entry["sha256"] == ckb_backup_module.sha256_file(p)

    # manifest has no obvious secret/PII fields
    dumped = json.dumps(on_disk, ensure_ascii=False).lower()
    assert "password" not in dumped
    assert "api_key" not in dumped
    assert "authorization" not in dumped
    assert "token" not in dumped


def test_restore_dry_run_does_not_mutate_target(tmp_path: Path, ckb_backup_module, ckb_restore_module) -> None:
    backup_dir, _ = _build_backup(tmp_path, ckb_backup_module)
    target_dir = tmp_path / "restore_target"

    plan = ckb_restore_module.build_restore_plan(
        backup_dir=backup_dir,
        target_dir=target_dir,
        apply=False,
        confirm_overwrite=False,
    )

    assert plan["status"] == "dry_run"
    assert plan["verified"] is True
    assert plan["file_count"] >= 3
    # no mutation
    assert not target_dir.exists()


def test_restore_apply_writes_only_to_target(tmp_path: Path, ckb_backup_module, ckb_restore_module) -> None:
    backup_dir, _ = _build_backup(tmp_path, ckb_backup_module)
    target_dir = tmp_path / "isolated_restore"

    plan = ckb_restore_module.build_restore_plan(
        backup_dir=backup_dir,
        target_dir=target_dir,
        apply=True,
        confirm_overwrite=False,
    )

    assert plan["status"] == "applied"
    assert (target_dir / "db" / "courtdraft.db").exists()
    assert (target_dir / "ckb" / "case-1" / "snapshots" / "build-1" / "manifest.json").exists()
    assert (target_dir / "audit" / "audit.jsonl").exists()

    # backup remains intact
    assert (backup_dir / "manifest.json").exists()


def test_restore_checksum_mismatch_fails(tmp_path: Path, ckb_backup_module, ckb_restore_module) -> None:
    backup_dir, _ = _build_backup(tmp_path, ckb_backup_module)
    # corrupt a backed up file but keep size the same to hit checksum check
    target_file = backup_dir / "ckb" / "case-1" / "snapshots" / "build-1" / "index.md"
    original = target_file.read_bytes()
    assert len(original) > 0
    corrupted = bytes([original[0] ^ 0xFF]) + original[1:]
    target_file.write_bytes(corrupted)

    with pytest.raises(ckb_restore_module.RestoreError) as exc:
        ckb_restore_module.build_restore_plan(
            backup_dir=backup_dir,
            target_dir=tmp_path / "restore_target",
            apply=False,
            confirm_overwrite=False,
        )
    assert "checksum mismatch" in str(exc.value)


def test_restore_rejects_path_traversal(tmp_path: Path, ckb_backup_module, ckb_restore_module) -> None:
    backup_dir, _ = _build_backup(tmp_path, ckb_backup_module)
    manifest_path = backup_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["files"][0]["path"] = "../evil.txt"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

    with pytest.raises(ckb_restore_module.RestoreError) as exc:
        ckb_restore_module.build_restore_plan(
            backup_dir=backup_dir,
            target_dir=tmp_path / "restore_target",
            apply=False,
            confirm_overwrite=False,
        )
    assert "path traversal" in str(exc.value).lower() or "escape" in str(exc.value).lower()


def test_restore_refuses_overwrite_without_confirmation(tmp_path: Path, ckb_backup_module, ckb_restore_module) -> None:
    backup_dir, _ = _build_backup(tmp_path, ckb_backup_module)
    target_dir = tmp_path / "restore_target"
    target_dir.mkdir(parents=True)
    (target_dir / "existing.txt").write_text("keep", encoding="utf-8")

    with pytest.raises(ckb_restore_module.RestoreError) as exc:
        ckb_restore_module.build_restore_plan(
            backup_dir=backup_dir,
            target_dir=target_dir,
            apply=True,
            confirm_overwrite=False,
        )
    assert "overwrite" in str(exc.value).lower()
    # existing file untouched
    assert (target_dir / "existing.txt").read_text(encoding="utf-8") == "keep"


def test_restore_refuses_current_like_target_without_confirmation(tmp_path: Path, ckb_backup_module, ckb_restore_module) -> None:
    backup_dir, _ = _build_backup(tmp_path / "x", ckb_backup_module)
    # Simulate current-like path ending with data/cases
    current_like = tmp_path / "data" / "cases"
    current_like.mkdir(parents=True, exist_ok=True)

    with pytest.raises(ckb_restore_module.RestoreError) as exc:
        ckb_restore_module.build_restore_plan(
            backup_dir=backup_dir,
            target_dir=current_like,
            apply=True,
            confirm_overwrite=False,
        )
    assert "current" in str(exc.value).lower() or "overwrite" in str(exc.value).lower()


def test_backup_dry_run_does_not_create_out_dir(tmp_path: Path, ckb_backup_module) -> None:
    storage_root = tmp_path / "storage"
    db_path = storage_root / "courtdraft.db"
    _make_sqlite_db(db_path)
    _make_ckb_snapshot(storage_root, "case-1")
    out_dir = tmp_path / "backup_out"

    plan = ckb_backup_module.build_backup(
        db_path=db_path,
        storage_root=storage_root,
        out_dir=out_dir,
        case_id="case-1",
        audit_path=None,
        dry_run=True,
    )

    assert plan["status"] == "dry_run"
    assert not out_dir.exists()
