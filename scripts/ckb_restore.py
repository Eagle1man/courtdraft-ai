"""CKB local draft restore script (D-013 NOT SOLVED).

Restores a backup package created by scripts/ckb_backup.py.

Safety defaults:
- dry-run by default (no filesystem mutation)
- --apply required to write files
- verifies manifest hashes before apply
- refuses overwrite of existing/non-empty target without --confirm-overwrite
- refuses overwrite of current-like storage paths without explicit confirmation
- path traversal in manifest is rejected

This is a local draft tool only. D-013 (production-like backup/restore/RPO/RTO)
is NOT solved.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
from typing import Any

MANIFEST_VERSION = "ckb-backup-v1"
TOOL_NAME = "scripts/ckb_restore.py"


class RestoreError(ValueError):
    """Fail-closed restore error."""


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _has_drive(value: str) -> bool:
    return len(value) >= 2 and value[1] == ":" and value[0].isalpha()


def _safe_rel_path(rel: str) -> Path:
    if not isinstance(rel, str) or not rel.strip():
        raise RestoreError("manifest file path is empty")
    # Reject absolute paths / drive letters / traversal.
    if rel.startswith("/") or rel.startswith("\\"):
        raise RestoreError(f"absolute path not allowed: {rel}")
    if _has_drive(rel):
        raise RestoreError(f"drive path not allowed: {rel}")
    p = Path(rel)
    if p.is_absolute():
        raise RestoreError(f"absolute path not allowed: {rel}")
    normalized = p.as_posix()
    parts = Path(normalized).parts
    if any(part in {"..", ""} for part in parts):
        raise RestoreError(f"path traversal not allowed: {rel}")
    if normalized.startswith("/") or _has_drive(normalized):
        raise RestoreError(f"absolute path not allowed: {rel}")
    return Path(normalized)


def _ensure_inside(root: Path, candidate: Path) -> Path:
    root_r = root.resolve()
    cand_r = candidate.resolve()
    if cand_r != root_r and root_r not in cand_r.parents:
        raise RestoreError(f"path escapes target root: {candidate}")
    return cand_r


def load_manifest(backup_dir: Path) -> dict[str, Any]:
    manifest_path = backup_dir / "manifest.json"
    if not manifest_path.exists():
        raise RestoreError(f"manifest.json not found in backup dir: {backup_dir}")
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise RestoreError("manifest must be a JSON object")
    if data.get("manifest_version") != MANIFEST_VERSION:
        raise RestoreError(f"unsupported manifest_version: {data.get('manifest_version')!r}")
    files = data.get("files")
    if not isinstance(files, list):
        raise RestoreError("manifest.files must be a list")
    return data


def verify_backup(backup_dir: Path, manifest: dict[str, Any]) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    seen: set[str] = set()
    for i, entry in enumerate(manifest.get("files", [])):
        if not isinstance(entry, dict):
            raise RestoreError(f"manifest.files[{i}] must be object")
        rel = entry.get("path")
        expected_sha = entry.get("sha256")
        expected_size = entry.get("size_bytes")
        if not isinstance(rel, str) or not isinstance(expected_sha, str):
            raise RestoreError(f"manifest.files[{i}] missing path/sha256")
        safe_rel = _safe_rel_path(rel)
        rel_posix = safe_rel.as_posix()
        if rel_posix in seen:
            raise RestoreError(f"duplicate manifest path: {rel_posix}")
        seen.add(rel_posix)
        src = _ensure_inside(backup_dir, backup_dir / safe_rel)
        if not src.exists() or not src.is_file():
            raise RestoreError(f"backup file missing: {rel_posix}")
        actual_size = src.stat().st_size
        if isinstance(expected_size, int) and actual_size != expected_size:
            raise RestoreError(
                f"size mismatch for {rel_posix}: expected {expected_size}, got {actual_size}"
            )
        actual_sha = sha256_file(src)
        if actual_sha != expected_sha:
            raise RestoreError(
                f"checksum mismatch for {rel_posix}: expected {expected_sha}, got {actual_sha}"
            )
        results.append(
            {
                "path": rel_posix,
                "sha256": actual_sha,
                "size_bytes": actual_size,
                "status": "ok",
            }
        )
    return results


def _looks_like_current_location(target_dir: Path) -> bool:
    resolved = target_dir.resolve()
    parts = [p.lower() for p in resolved.parts]
    # Heuristic: default project storage locations.
    if len(parts) >= 2 and parts[-2:] == ["data", "cases"]:
        return True
    as_text = str(resolved).lower().replace("/", "\\")
    return as_text.endswith("data\\cases\\ckb")


def _target_is_non_empty(target_dir: Path) -> bool:
    return target_dir.exists() and any(target_dir.iterdir())


def build_restore_plan(
    *,
    backup_dir: Path,
    target_dir: Path,
    apply: bool,
    confirm_overwrite: bool,
) -> dict[str, Any]:
    backup_dir = backup_dir.resolve()
    target_dir = target_dir.resolve()
    if target_dir == backup_dir:
        raise RestoreError("target_dir must not be the backup_dir")
    if backup_dir == target_dir or backup_dir.is_relative_to(target_dir):
        raise RestoreError("target_dir must not contain backup_dir")
    if target_dir.is_relative_to(backup_dir):
        raise RestoreError("target_dir must not be inside backup_dir")
    manifest = load_manifest(backup_dir)
    verified = verify_backup(backup_dir, manifest)

    current_like = _looks_like_current_location(target_dir)
    non_empty = _target_is_non_empty(target_dir)

    plan: dict[str, Any] = {
        "tool": TOOL_NAME,
        "mode": "draft-local",
        "d013_status": "NOT_SOLVED_BACKUP_LOCAL_DRAFT_ONLY",
        "backup_dir_name": backup_dir.name,
        "target_dir": str(target_dir),
        "apply": apply,
        "confirm_overwrite": confirm_overwrite,
        "manifest_version": manifest.get("manifest_version"),
        "case_id": manifest.get("case_id"),
        "file_count": len(verified),
        "total_bytes": sum(int(v["size_bytes"]) for v in verified),
        "verified": True,
        "current_like_target": current_like,
        "target_exists": target_dir.exists(),
        "target_non_empty": non_empty,
        "files": verified,
        "checklist": [
            "Verified manifest and file checksums before any write.",
            "Restore runs in dry-run mode unless --apply is provided.",
            (
                "Target must be isolated/temp directory; "
                "non-empty/current targets need --confirm-overwrite."
            ),
            "No DB migrations, no production wiring, no network actions.",
            "After apply: review restored files and run health/migration checks in isolated env.",
            "D-013 is NOT solved: this is a local draft restore only, not production-like DR.",
        ],
    }

    if not apply:
        plan["status"] = "dry_run"
        plan["notes"] = ["No files were written. Re-run with --apply to restore into target-dir."]
        return plan

    if current_like and not confirm_overwrite:
        raise RestoreError(
            "target_dir looks like a current storage location; "
            "refusing overwrite without --confirm-overwrite"
        )
    if non_empty and not confirm_overwrite:
        raise RestoreError(
            "target_dir exists and is not empty; refusing overwrite without --confirm-overwrite"
        )

    # Apply restore into isolated target.
    target_dir.mkdir(parents=True, exist_ok=True)
    restored: list[dict[str, Any]] = []
    for entry in manifest.get("files", []):
        rel = _safe_rel_path(str(entry["path"]))
        src = _ensure_inside(backup_dir, backup_dir / rel)
        dst = _ensure_inside(target_dir, target_dir / rel)
        dst.parent.mkdir(parents=True, exist_ok=True)
        # Never overwrite existing file unless target was explicitly confirmed.
        if dst.exists() and not confirm_overwrite:
            raise RestoreError(
                f"refusing to overwrite existing file without confirmation: {rel.as_posix()}"
            )
        # copy bytes
        with src.open("rb") as rfh, dst.open("wb") as wfh:
            while True:
                chunk = rfh.read(1024 * 1024)
                if not chunk:
                    break
                wfh.write(chunk)
            wfh.flush()
            os.fsync(wfh.fileno())
        actual_sha = sha256_file(dst)
        expected_sha = str(entry["sha256"])
        if actual_sha != expected_sha:
            raise RestoreError(f"post-copy checksum mismatch for {rel.as_posix()}")
        restored.append(
            {
                "path": rel.as_posix(),
                "sha256": actual_sha,
                "size_bytes": dst.stat().st_size,
            }
        )

    plan["status"] = "applied"
    plan["restored_files"] = restored
    plan["notes"] = [
        "Files restored into isolated target directory only.",
        (
            "No current storage was modified unless you explicitly pointed target there "
            "and confirmed overwrite."
        ),
    ]
    return plan


def _build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--backup-dir",
        required=True,
        help="Backup package directory containing manifest.json",
    )
    p.add_argument(
        "--target-dir",
        required=True,
        help="Isolated/temporary restore target directory",
    )
    p.add_argument(
        "--apply",
        action="store_true",
        help="Actually restore files (default: dry-run)",
    )
    p.add_argument(
        "--confirm-overwrite",
        action="store_true",
        help="Required when target exists/non-empty or current-like",
    )
    p.add_argument(
        "--verify-only",
        action="store_true",
        help="Only verify backup hashes, no restore plan beyond verification",
    )
    return p


def main(argv: list[str] | None = None) -> int:
    args = _build_arg_parser().parse_args(argv)
    backup_dir = Path(args.backup_dir)
    target_dir = Path(args.target_dir)
    if args.verify_only:
        manifest = load_manifest(backup_dir.resolve())
        verified = verify_backup(backup_dir.resolve(), manifest)
        print(
            json.dumps(
                {"status": "verified", "file_count": len(verified), "files": verified},
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    plan = build_restore_plan(
        backup_dir=backup_dir,
        target_dir=target_dir,
        apply=bool(args.apply),
        confirm_overwrite=bool(args.confirm_overwrite),
    )
    print(json.dumps(plan, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
