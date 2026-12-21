"""Detect-first reconciliation for CKB DB/FS publication state.

Read-only by default. Compares DB current published version with FS CURRENT pointer,
manifest, checksums, and expected snapshot path.

No PII: report contains only IDs, relative paths, hashes, statuses, and counts.
No mutation in detect mode. Optional controlled repair is only possible via explicit
`apply_repair=True` and a caller-provided callback.
"""

from __future__ import annotations

import hashlib
import inspect
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.ckb_repository import CkbRepository
from app.models.ckb import CkbPublicationPointer, CkbWikiVersion
from app.services.ckb.wiki_materializer import manifest_to_bytes


class ReconciliationStatus(StrEnum):
    MATCH = "MATCH"
    DB_ONLY = "DB_ONLY"
    FS_ONLY = "FS_ONLY"
    CHECKSUM_MISMATCH = "CHECKSUM_MISMATCH"
    MISSING_MANIFEST = "MISSING_MANIFEST"
    STALE_CURRENT = "STALE_CURRENT"
    PARTIAL = "PARTIAL"


@dataclass(frozen=True, slots=True)
class CkbRepairResult:
    applied: bool
    action: str
    details: dict[str, Any] = field(default_factory=dict)


RepairCallback = Callable[["CkbReconciliationReport"], Awaitable[CkbRepairResult] | CkbRepairResult]


@dataclass(frozen=True, slots=True)
class CkbReconciliationReport:
    case_id: str
    status: ReconciliationStatus
    issues: list[str]
    db_current_version_id: str | None
    db_current_build_id: str | None
    db_pointer_version_id: str | None
    db_snapshot_path: str | None
    db_manifest_sha256: str | None
    fs_current_pointer: str | None
    fs_manifest_sha256: str | None
    fs_snapshot_path: str | None
    expected_snapshot_path: str | None
    checks: dict[str, Any]
    repair: CkbRepairResult | None = None

    @property
    def ok(self) -> bool:
        return self.status == ReconciliationStatus.MATCH


def _safe_case_root(storage_root: Path, case_id: str) -> Path:
    safe = str(case_id).strip()
    if not safe or "/" in safe or "\\" in safe or ".." in safe:
        raise ValueError("invalid case_id for filesystem path")
    base = (storage_root / "ckb").resolve()
    root = (base / safe).resolve()
    if base not in root.parents and root != base:
        raise ValueError("case path escapes ckb storage root")
    return root


def _read_current(path: Path) -> str | None:
    if not path.exists():
        return None
    value = path.read_text(encoding="utf-8").strip()
    return value or None


def _resolve_snapshot_dir(case_root: Path, pointer: str) -> Path | None:
    # pointer is a relative path like snapshots/<build_id>
    candidate = (case_root / pointer).resolve()
    root = case_root.resolve()
    if root not in candidate.parents and candidate != root:
        return None
    return candidate


def _verify_manifest_and_files(snapshot_dir: Path) -> dict[str, Any]:
    """Read-only checksum verification. Returns structured check details, no PII."""
    result: dict[str, Any] = {
        "manifest_exists": False,
        "manifest_readable": False,
        "manifest_sha256": None,
        "manifest_sha256_field": None,
        "manifest_sha256_matches": None,
        "files_checked": 0,
        "files_missing": [],
        "checksum_mismatches": [],
        "errors": [],
    }
    manifest_path = snapshot_dir / "manifest.json"
    if not manifest_path.is_file():
        result["errors"].append("manifest_missing")
        return result
    result["manifest_exists"] = True
    try:
        manifest_raw = manifest_path.read_bytes()
        manifest_obj = json.loads(manifest_raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        result["errors"].append(f"manifest_unreadable:{type(exc).__name__}")
        return result
    if not isinstance(manifest_obj, dict):
        result["errors"].append("manifest_not_object")
        return result
    result["manifest_readable"] = True

    manifest_sha = manifest_obj.get("manifest_sha256")
    result["manifest_sha256_field"] = manifest_sha if isinstance(manifest_sha, str) else None

    try:
        canonical = manifest_to_bytes(manifest_obj)
        canonical_obj = json.loads(canonical.decode("utf-8"))
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        result["errors"].append(f"manifest_canonicalize_failed:{type(exc).__name__}")
        return result
    if not isinstance(canonical_obj, dict):
        result["errors"].append("canonical_manifest_not_object")
        return result
    canonical_sha = canonical_obj.get("manifest_sha256")
    result["manifest_sha256"] = canonical_sha if isinstance(canonical_sha, str) else None
    if isinstance(manifest_sha, str) and isinstance(canonical_sha, str):
        result["manifest_sha256_matches"] = manifest_sha == canonical_sha
    else:
        result["manifest_sha256_matches"] = False

    checksums = manifest_obj.get("checksums")
    if not isinstance(checksums, dict):
        result["errors"].append("checksums_missing")
        return result

    for rel_path, expected_sha in checksums.items():
        if not isinstance(rel_path, str) or not isinstance(expected_sha, str):
            result["errors"].append("checksum_entry_invalid")
            continue
        file_path = snapshot_dir / rel_path
        if not file_path.is_file():
            result["files_missing"].append(rel_path)
            continue
        actual = hashlib.sha256(file_path.read_bytes()).hexdigest()
        result["files_checked"] += 1
        if actual != expected_sha:
            result["checksum_mismatches"].append(
                {
                    "path": rel_path,
                    "expected_sha256": expected_sha,
                    "actual_sha256": actual,
                }
            )
    return result


def _classify(
    *,
    db_version: CkbWikiVersion | None,
    pointer_row: CkbPublicationPointer | None,
    fs_pointer: str | None,
    expected_snapshot_path: str | None,
    snapshot_dir: Path | None,
    snapshot_dir_exists: bool,
    manifest_check: dict[str, Any] | None,
) -> tuple[ReconciliationStatus, list[str]]:
    issues: list[str] = []
    has_db = db_version is not None
    has_fs_pointer = fs_pointer is not None

    if (
        pointer_row is not None
        and db_version is not None
        and pointer_row.current_wiki_version_id != db_version.id
    ):
        issues.append("db_pointer_version_mismatch")
    if (
        pointer_row is not None
        and db_version is None
        and pointer_row.current_wiki_version_id is not None
    ):
        issues.append("db_pointer_without_current_version")

    if not has_db and not has_fs_pointer:
        # Nothing published - treat as match/empty state.
        return ReconciliationStatus.MATCH, issues

    if has_db and not has_fs_pointer:
        issues.append("fs_current_missing")
        return ReconciliationStatus.DB_ONLY, issues

    if not has_db and has_fs_pointer:
        issues.append("db_current_missing")
        # FS has pointer but DB has no current - FS_ONLY unless FS itself is broken.
        if snapshot_dir is None:
            issues.append("fs_pointer_invalid")
            return ReconciliationStatus.PARTIAL, issues
        if not snapshot_dir_exists:
            issues.append("fs_snapshot_missing")
            return ReconciliationStatus.PARTIAL, issues
        if manifest_check is None or not manifest_check.get("manifest_exists"):
            issues.append("manifest_missing")
            return ReconciliationStatus.MISSING_MANIFEST, issues
        has_integrity_issue = bool(
            manifest_check.get("errors")
            or manifest_check.get("checksum_mismatches")
            or manifest_check.get("files_missing")
        )
        if has_integrity_issue:
            issues.append("fs_checksum_or_manifest_invalid")
            if manifest_check.get("checksum_mismatches") or manifest_check.get("files_missing"):
                return ReconciliationStatus.CHECKSUM_MISMATCH, issues
            return ReconciliationStatus.PARTIAL, issues
        return ReconciliationStatus.FS_ONLY, issues

    # Both DB and FS pointer exist.
    assert db_version is not None
    if snapshot_dir is None:
        issues.append("fs_pointer_invalid")
        return ReconciliationStatus.PARTIAL, issues
    if not snapshot_dir_exists:
        issues.append("fs_snapshot_missing")
        return ReconciliationStatus.DB_ONLY, issues

    if expected_snapshot_path and fs_pointer != expected_snapshot_path:
        issues.append("stale_current_pointer")
    db_snapshot_path = (db_version.snapshot_path or "").strip() or None
    if db_snapshot_path and fs_pointer != db_snapshot_path:
        issues.append("db_snapshot_path_mismatch")
    if db_snapshot_path and expected_snapshot_path and db_snapshot_path != expected_snapshot_path:
        issues.append("db_snapshot_path_not_expected")

    if manifest_check is None or not manifest_check.get("manifest_exists"):
        issues.append("manifest_missing")
        # stale pointer + missing manifest is partial.
        stale_markers = (
            "stale_current_pointer",
            "db_snapshot_path_mismatch",
            "db_pointer_version_mismatch",
        )
        if any(i in issues for i in stale_markers):
            return ReconciliationStatus.PARTIAL, issues
        return ReconciliationStatus.MISSING_MANIFEST, issues

    manifest_errors = list(manifest_check.get("errors") or [])
    if manifest_errors:
        issues.extend(f"manifest_error:{e}" for e in manifest_errors)
    if manifest_check.get("manifest_sha256_matches") is False:
        issues.append("manifest_sha256_mismatch")
    if manifest_check.get("files_missing"):
        issues.append("snapshot_files_missing")
    if manifest_check.get("checksum_mismatches"):
        issues.append("checksum_mismatch")

    db_manifest_sha = (db_version.manifest_sha256 or "").strip() or None
    fs_manifest_sha = manifest_check.get("manifest_sha256")
    if db_manifest_sha and isinstance(fs_manifest_sha, str) and db_manifest_sha != fs_manifest_sha:
        issues.append("db_manifest_sha_mismatch")
    elif db_manifest_sha and not isinstance(fs_manifest_sha, str):
        issues.append("db_manifest_sha_unverifiable")

    has_checksum_issue = bool(
        manifest_check.get("checksum_mismatches")
        or manifest_check.get("files_missing")
        or manifest_check.get("manifest_sha256_matches") is False
    )
    has_stale_issue = any(
        i in issues
        for i in (
            "stale_current_pointer",
            "db_snapshot_path_mismatch",
            "db_snapshot_path_not_expected",
            "db_pointer_version_mismatch",
        )
    )
    has_manifest_issue = bool(manifest_errors) or not manifest_check.get("manifest_exists")

    if not issues:
        return ReconciliationStatus.MATCH, issues

    # Priority: checksum/manifest integrity problems are reported explicitly.
    if has_checksum_issue and not has_stale_issue and not has_manifest_issue:
        return ReconciliationStatus.CHECKSUM_MISMATCH, issues
    if has_manifest_issue and not has_checksum_issue and not has_stale_issue:
        return ReconciliationStatus.MISSING_MANIFEST, issues
    if has_stale_issue and not has_checksum_issue and not has_manifest_issue:
        return ReconciliationStatus.STALE_CURRENT, issues
    if has_checksum_issue:
        # checksum mismatch takes precedence when it's the primary integrity signal
        if not has_stale_issue:
            return ReconciliationStatus.CHECKSUM_MISMATCH, issues
        return ReconciliationStatus.PARTIAL, issues
    if has_manifest_issue:
        if not has_stale_issue:
            return ReconciliationStatus.MISSING_MANIFEST, issues
        return ReconciliationStatus.PARTIAL, issues
    if has_stale_issue:
        return ReconciliationStatus.STALE_CURRENT, issues
    return ReconciliationStatus.PARTIAL, issues


async def _get_publication_pointer(
    session: AsyncSession, case_id: UUID
) -> CkbPublicationPointer | None:
    stmt = select(CkbPublicationPointer).where(CkbPublicationPointer.case_id == case_id)
    return (await session.execute(stmt)).scalar_one_or_none()


async def reconcile_case_knowledge(
    *,
    session: AsyncSession,
    case_id: UUID,
    storage_root: Path,
    apply_repair: bool = False,
    repair_callback: RepairCallback | None = None,
) -> CkbReconciliationReport:
    """Detect-first reconciliation for one case.

    Does not mutate DB/FS. Reads DB and filesystem only.
    Controlled repair runs only when apply_repair=True and repair_callback is provided.
    """

    case_root = _safe_case_root(storage_root, str(case_id))
    current_path = case_root / "CURRENT"
    fs_pointer = _read_current(current_path)

    repo = CkbRepository(session)
    db_version = await repo.get_current_published_wiki_version(case_id)
    pointer_row = await _get_publication_pointer(session, case_id)

    expected_snapshot_path: str | None = None
    if db_version is not None:
        expected_snapshot_path = f"snapshots/{db_version.wiki_build_id}"

    snapshot_dir: Path | None = None
    snapshot_dir_exists = False
    manifest_check: dict[str, Any] | None = None
    fs_manifest_sha: str | None = None
    fs_snapshot_rel: str | None = None

    if fs_pointer is not None:
        snapshot_dir = _resolve_snapshot_dir(case_root, fs_pointer)
        if snapshot_dir is not None:
            try:
                fs_snapshot_rel = snapshot_dir.resolve().relative_to(case_root.resolve()).as_posix()
            except ValueError:
                fs_snapshot_rel = None
            snapshot_dir_exists = snapshot_dir.exists()
            if snapshot_dir_exists:
                manifest_check = _verify_manifest_and_files(snapshot_dir)
                sha = manifest_check.get("manifest_sha256")
                fs_manifest_sha = sha if isinstance(sha, str) else None

    status, issues = _classify(
        db_version=db_version,
        pointer_row=pointer_row,
        fs_pointer=fs_pointer,
        expected_snapshot_path=expected_snapshot_path,
        snapshot_dir=snapshot_dir,
        snapshot_dir_exists=snapshot_dir_exists,
        manifest_check=manifest_check,
    )

    expected_matches_fs: bool | None = None
    if expected_snapshot_path is not None and fs_pointer is not None:
        expected_matches_fs = expected_snapshot_path == fs_pointer

    checks: dict[str, Any] = {
        "case_root_exists": case_root.exists(),
        "current_exists": current_path.exists(),
        "db_has_current_version": db_version is not None,
        "db_has_pointer_row": pointer_row is not None,
        "fs_snapshot_exists": snapshot_dir_exists,
        "expected_snapshot_path_matches_fs": expected_matches_fs,
    }
    if manifest_check is not None:
        checks["manifest"] = manifest_check

    db_snapshot_path = (
        (db_version.snapshot_path or "").strip() or None if db_version is not None else None
    )
    db_manifest_sha256 = (
        (db_version.manifest_sha256 or "").strip() or None if db_version is not None else None
    )

    report = CkbReconciliationReport(
        case_id=str(case_id),
        status=status,
        issues=issues,
        db_current_version_id=str(db_version.id) if db_version is not None else None,
        db_current_build_id=str(db_version.wiki_build_id) if db_version is not None else None,
        db_pointer_version_id=(
            str(pointer_row.current_wiki_version_id)
            if pointer_row is not None and pointer_row.current_wiki_version_id is not None
            else None
        ),
        db_snapshot_path=db_snapshot_path,
        db_manifest_sha256=db_manifest_sha256,
        fs_current_pointer=fs_pointer,
        fs_manifest_sha256=fs_manifest_sha,
        fs_snapshot_path=fs_snapshot_rel,
        expected_snapshot_path=expected_snapshot_path,
        checks=checks,
        repair=None,
    )

    if apply_repair:
        if repair_callback is None:
            raise ValueError("apply_repair=True requires repair_callback")
        result = repair_callback(report)
        if inspect.isawaitable(result):
            result = await result
        if not isinstance(result, CkbRepairResult):
            raise TypeError("repair_callback must return CkbRepairResult")
        report = CkbReconciliationReport(
            case_id=report.case_id,
            status=report.status,
            issues=report.issues,
            db_current_version_id=report.db_current_version_id,
            db_current_build_id=report.db_current_build_id,
            db_pointer_version_id=report.db_pointer_version_id,
            db_snapshot_path=report.db_snapshot_path,
            db_manifest_sha256=report.db_manifest_sha256,
            fs_current_pointer=report.fs_current_pointer,
            fs_manifest_sha256=report.fs_manifest_sha256,
            fs_snapshot_path=report.fs_snapshot_path,
            expected_snapshot_path=report.expected_snapshot_path,
            checks=report.checks,
            repair=result,
        )
    elif repair_callback is not None:
        # Explicitly ignore callback when apply_repair is false to avoid accidental mutation.
        report = CkbReconciliationReport(
            case_id=report.case_id,
            status=report.status,
            issues=report.issues,
            db_current_version_id=report.db_current_version_id,
            db_current_build_id=report.db_current_build_id,
            db_pointer_version_id=report.db_pointer_version_id,
            db_snapshot_path=report.db_snapshot_path,
            db_manifest_sha256=report.db_manifest_sha256,
            fs_current_pointer=report.fs_current_pointer,
            fs_manifest_sha256=report.fs_manifest_sha256,
            fs_snapshot_path=report.fs_snapshot_path,
            expected_snapshot_path=report.expected_snapshot_path,
            checks=report.checks,
            repair=CkbRepairResult(
                applied=False,
                action="ignored",
                details={"reason": "apply_repair_false"},
            ),
        )

    return report
