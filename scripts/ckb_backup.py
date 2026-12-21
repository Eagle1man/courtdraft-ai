"""CKB local draft backup script (D-013 NOT SOLVED).

Creates a local backup package for CKB-related artifacts:
- SQLite DB copy using sqlite3 backup API (WAL-safe when possible)
- CKB snapshot directory (data/ckb or selected case)
- audit JSONL reference/copy (metadata-only file)
- manifest.json with SHA-256 hashes and sizes

Safety:
- no destructive actions
- no secrets/PII in manifest
- local draft only, NOT production-like backup solution (D-013)
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

MANIFEST_VERSION = "ckb-backup-v1"
TOOL_NAME = "scripts/ckb_backup.py"


class BackupError(ValueError):
    """Fail-closed backup error."""


@dataclass(frozen=True, slots=True)
class FileRecord:
    path: str
    sha256: str
    size_bytes: int
    component: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "sha256": self.sha256,
            "size_bytes": self.size_bytes,
            "component": self.component,
        }


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _safe_rel(path: Path, root: Path) -> str:
    rel = path.resolve().relative_to(root.resolve())
    return rel.as_posix()


def _ensure_inside(root: Path, candidate: Path) -> Path:
    root_r = root.resolve()
    cand_r = candidate.resolve()
    if cand_r != root_r and root_r not in cand_r.parents:
        raise BackupError(f"path escapes root: {candidate}")
    return cand_r


def _validate_case_id(case_id: str) -> str:
    safe = str(case_id).strip()
    if not safe or "/" in safe or "\\" in safe or ".." in safe or ":" in safe:
        raise BackupError("invalid case_id")
    return safe


def _copy_sqlite_db(src: Path, dst: Path) -> dict[str, Any]:
    if not src.exists() or not src.is_file():
        raise BackupError(f"sqlite db not found: {src}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    # Use sqlite backup API for WAL-safe copy when possible.
    src_uri = src.resolve().as_uri() + "?mode=ro"
    src_conn = sqlite3.connect(src_uri, uri=True, timeout=30)
    try:
        dst_conn = sqlite3.connect(str(dst.resolve()), timeout=30)
        try:
            src_conn.backup(dst_conn)
            dst_conn.commit()
        finally:
            dst_conn.close()
    finally:
        src_conn.close()
    # fsync best-effort
    with dst.open("rb") as fh, contextlib.suppress(OSError):
        os.fsync(fh.fileno())
    return {
        "included": True,
        "path": None,
        "sha256": sha256_file(dst),
        "size_bytes": dst.stat().st_size,
        "wal_safe": True,
        "method": "sqlite_backup_api",
    }


def _copy_file(src: Path, dst: Path) -> FileRecord:
    dst.parent.mkdir(parents=True, exist_ok=True)
    # Byte copy; no metadata that may contain secrets.
    with src.open("rb") as rfh, dst.open("wb") as wfh:
        while True:
            chunk = rfh.read(1024 * 1024)
            if not chunk:
                break
            wfh.write(chunk)
        wfh.flush()
        os.fsync(wfh.fileno())
    return FileRecord(
        path="",
        sha256=sha256_file(dst),
        size_bytes=dst.stat().st_size,
        component="",
    )


def _collect_files(root: Path) -> list[Path]:
    if not root.exists():
        return []
    if root.is_file():
        return [root]
    files = [p for p in root.rglob("*") if p.is_file()]
    return sorted(files, key=lambda p: p.as_posix())


def _copy_tree(src_root: Path, dst_root: Path, *, component: str) -> list[FileRecord]:
    records: list[FileRecord] = []
    for src in _collect_files(src_root):
        _ensure_inside(src_root, src)
        rel = _safe_rel(src, src_root)
        dst = dst_root / rel
        _ensure_inside(dst_root, dst)
        rec = _copy_file(src, dst)
        records.append(
            FileRecord(
                path=_safe_rel(dst, dst_root.parent.parent) if False else rel,
                sha256=rec.sha256,
                size_bytes=rec.size_bytes,
                component=component,
            )
        )
    return records


def build_backup(
    *,
    db_path: Path | None,
    storage_root: Path,
    out_dir: Path,
    case_id: str | None,
    audit_path: Path | None,
    dry_run: bool,
) -> dict[str, Any]:
    storage_root = storage_root.resolve()
    out_dir = out_dir.resolve()
    if case_id is not None:
        case_id = _validate_case_id(case_id)

    ckb_root = (storage_root / "ckb").resolve()
    if case_id:
        ckb_src = (ckb_root / case_id).resolve()
        _ensure_inside(ckb_root, ckb_src)
    else:
        ckb_src = ckb_root

    plan: dict[str, Any] = {
        "manifest_version": MANIFEST_VERSION,
        "tool": TOOL_NAME,
        "mode": "draft-local",
        "d013_status": "NOT_SOLVED_BACKUP_LOCAL_DRAFT_ONLY",
        "dry_run": dry_run,
        "case_id": case_id,
        "sources": {
            "db_included": bool(db_path),
            "db_name": db_path.name if db_path else None,
            "ckb_scope": "case" if case_id else "all",
            "audit_included": bool(audit_path),
            "audit_name": audit_path.name if audit_path else None,
        },
        "target": {"out_dir_name": out_dir.name},
    }

    ckb_files = _collect_files(ckb_src) if ckb_src.exists() else []
    plan["planned_components"] = {
        "db": bool(db_path and db_path.exists()),
        "ckb_snapshots": len(ckb_files),
        "audit": bool(audit_path and audit_path.exists()),
    }

    if dry_run:
        plan["status"] = "dry_run"
        plan["notes"] = [
            "No files were copied.",
            "No secrets/PII are written to manifest.",
            "D-013 not solved: local draft backup only.",
        ]
        return plan

    if out_dir.exists() and any(out_dir.iterdir()):
        raise BackupError("out_dir exists and is not empty; choose a new directory")
    out_dir.mkdir(parents=True, exist_ok=True)

    files: list[FileRecord] = []
    components: dict[str, Any] = {}

    # DB
    if db_path is not None:
        db_dst = out_dir / "db" / db_path.name
        db_meta = _copy_sqlite_db(db_path.resolve(), db_dst)
        rel = _safe_rel(db_dst, out_dir)
        db_meta["path"] = rel
        components["db"] = db_meta
        files.append(
            FileRecord(
                path=rel,
                sha256=db_meta["sha256"],
                size_bytes=db_meta["size_bytes"],
                component="db",
            )
        )
    else:
        components["db"] = {"included": False, "reason": "db_path_not_provided"}

    # CKB snapshots
    ckb_dst_root = out_dir / "ckb"
    ckb_records: list[FileRecord] = []
    if ckb_src.exists():
        # Copy selected source tree under out_dir/ckb/<...>
        if case_id:
            target_root = ckb_dst_root / case_id
            src_root = ckb_src
            # store as ckb/<case_id>/...
            for src in _collect_files(src_root):
                _ensure_inside(src_root, src)
                rel_under_case = src.resolve().relative_to(src_root.resolve()).as_posix()
                dst = target_root / rel_under_case
                _ensure_inside(target_root, dst)
                rec = _copy_file(src, dst)
                rel = (Path("ckb") / case_id / rel_under_case).as_posix()
                ckb_records.append(
                    FileRecord(
                        path=rel,
                        sha256=rec.sha256,
                        size_bytes=rec.size_bytes,
                        component="ckb_snapshots",
                    )
                )
        else:
            src_root = ckb_src
            for src in _collect_files(src_root):
                _ensure_inside(src_root, src)
                rel_under = src.resolve().relative_to(src_root.resolve()).as_posix()
                dst = ckb_dst_root / rel_under
                _ensure_inside(ckb_dst_root, dst)
                rec = _copy_file(src, dst)
                rel = (Path("ckb") / rel_under).as_posix()
                ckb_records.append(
                    FileRecord(
                        path=rel,
                        sha256=rec.sha256,
                        size_bytes=rec.size_bytes,
                        component="ckb_snapshots",
                    )
                )
    files.extend(ckb_records)
    components["ckb_snapshots"] = {
        "included": bool(ckb_records),
        "path": "ckb",
        "file_count": len(ckb_records),
        "total_bytes": sum(r.size_bytes for r in ckb_records),
    }

    # Audit ref/copy
    if audit_path and audit_path.exists() and audit_path.is_file():
        audit_dst = out_dir / "audit" / audit_path.name
        rec = _copy_file(audit_path.resolve(), audit_dst)
        rel = _safe_rel(audit_dst, out_dir)
        audit_record = FileRecord(
            path=rel,
            sha256=rec.sha256,
            size_bytes=rec.size_bytes,
            component="audit",
        )
        files.append(audit_record)
        components["audit"] = {
            "included": True,
            "path": rel,
            "sha256": rec.sha256,
            "size_bytes": rec.size_bytes,
        }
    else:
        components["audit"] = {
            "included": False,
            "path": str(audit_path.resolve()) if audit_path else None,
            "reason": "not_found_or_not_provided",
        }

    files_sorted = sorted(files, key=lambda r: r.path)
    manifest = {
        "manifest_version": MANIFEST_VERSION,
        "created_at_utc": datetime.now(UTC).isoformat(),
        "tool": TOOL_NAME,
        "mode": "draft-local",
        "d013_status": "NOT_SOLVED_BACKUP_LOCAL_DRAFT_ONLY",
        "case_id": case_id,
        "sources": plan["sources"],
        "components": components,
        "files": [r.to_dict() for r in files_sorted],
        "notes": [
            (
                "Local draft backup only; D-013 "
                "(production-like backup/restore/RPO/RTO) is NOT solved."
            ),
            "Manifest contains only relative paths, hashes, sizes, timestamps; no secrets/PII.",
            "Restore is dry-run by default and requires explicit --apply + isolated --target-dir.",
        ],
    }
    manifest_path = out_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    manifest["manifest_path"] = str(manifest_path)
    manifest["manifest_sha256"] = sha256_file(manifest_path)
    manifest["status"] = "ok"
    return manifest


def _build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--db-path",
        default="data/cases/courtdraft.db",
        help="Path to SQLite DB (default: data/cases/courtdraft.db)",
    )
    p.add_argument(
        "--storage-root",
        default="data/cases",
        help="Storage root containing ckb/ (default: data/cases)",
    )
    p.add_argument(
        "--case-id",
        default="",
        help="Optional case_id to backup only one case's CKB snapshots",
    )
    p.add_argument(
        "--audit-path",
        default="data/audit/audit.jsonl",
        help="Audit JSONL path (copied as metadata ref)",
    )
    p.add_argument(
        "--out",
        required=True,
        help="Output backup directory (must be new/empty)",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="Show plan only; do not copy files",
    )
    p.add_argument(
        "--skip-db",
        action="store_true",
        help="Do not include DB (for snapshot-only backup)",
    )
    p.add_argument(
        "--skip-audit",
        action="store_true",
        help="Do not include audit file",
    )
    return p


def main(argv: list[str] | None = None) -> int:
    args = _build_arg_parser().parse_args(argv)
    db_path = None if args.skip_db else Path(args.db_path)
    audit_path = None if args.skip_audit else Path(args.audit_path)
    case_id = args.case_id.strip() or None
    manifest = build_backup(
        db_path=db_path,
        storage_root=Path(args.storage_root),
        out_dir=Path(args.out),
        case_id=case_id,
        audit_path=audit_path,
        dry_run=bool(args.dry_run),
    )
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
