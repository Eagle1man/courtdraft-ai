"""Read-only health/diagnostics checks for Case Knowledge Wiki (CKB).

This module does not change routes, config, or production wiring. It is a
feature-gated diagnostic helper: when CKB is disabled it reports ``disabled``
and performs no storage/DB probes.

Checks are read-only and PII-safe: they return IDs, statuses, counts, hashes,
paths relative to the storage root, and error classes/codes. Raw document text,
prompts, quotes, and user content are never included.
"""

from __future__ import annotations

import json
import os
import sqlite3
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from sqlalchemy import inspect, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.config import CaseKnowledgeWikiMode, Settings, get_settings
from app.db.ckb_repository import CkbRepository
from app.models.ckb import CkbBuildRun, CkbWikiVersion
from app.services.ckb.publisher import CkbPublishError, CkbWikiPublisher
from app.services.ckb.query_service import CkbQueryAccessDenied, CkbQueryService


class CkbHealthStatus(StrEnum):
    """Structured check status for CKB diagnostics."""

    OK = "ok"
    DEGRADED = "degraded"
    FAIL = "fail"
    UNKNOWN = "unknown"
    DISABLED = "disabled"


# CKB tables that must exist when CKB diagnostics are enabled.
REQUIRED_CKB_TABLES: tuple[str, ...] = (
    "ckb_document_versions",
    "ckb_canonical_texts",
    "ckb_source_spans",
    "ckb_build_runs",
    "ckb_wiki_versions",
    "ckb_publication_pointers",
    "ckb_assertions",
    "ckb_assertion_evidence_links",
    "ckb_entities",
    "ckb_entity_mentions",
    "ckb_events",
    "ckb_event_mentions",
    "ckb_event_identity_decisions",
    "ckb_contradictions",
    "ckb_questions",
    "ckb_legacy_mappings",
)

# Case-scoped CKB tables used by the "case scope" invariant probe.
CASE_SCOPED_CKB_TABLES: tuple[str, ...] = tuple(
    name for name in REQUIRED_CKB_TABLES if name != "ckb_legacy_mappings"
) + ("ckb_legacy_mappings",)


@dataclass(slots=True)
class CkbHealthCheck:
    name: str
    status: CkbHealthStatus
    detail: str
    required: bool = True
    data: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "status": self.status.value,
            "detail": self.detail,
            "required": self.required,
            "data": self.data,
        }


@dataclass(slots=True)
class CkbHealthReport:
    component: str
    status: CkbHealthStatus
    enabled: bool
    checks: list[CkbHealthCheck]
    summary: dict[str, int] = field(default_factory=dict)
    generated_at: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "component": self.component,
            "status": self.status.value,
            "enabled": self.enabled,
            "summary": self.summary,
            "generated_at": self.generated_at,
            "checks": [check.as_dict() for check in self.checks],
        }


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _summarize(checks: list[CkbHealthCheck]) -> dict[str, int]:
    summary = {status.value: 0 for status in CkbHealthStatus}
    for check in checks:
        summary[check.status.value] = summary.get(check.status.value, 0) + 1
    return summary


def _overall_status(checks: list[CkbHealthCheck], *, enabled: bool) -> CkbHealthStatus:
    if not enabled:
        return CkbHealthStatus.DISABLED
    if any(check.status == CkbHealthStatus.FAIL and check.required for check in checks):
        return CkbHealthStatus.FAIL
    if any(check.status == CkbHealthStatus.FAIL for check in checks):
        return CkbHealthStatus.DEGRADED
    if any(check.status == CkbHealthStatus.DEGRADED for check in checks):
        return CkbHealthStatus.DEGRADED
    if any(check.status == CkbHealthStatus.UNKNOWN for check in checks):
        return CkbHealthStatus.DEGRADED
    return CkbHealthStatus.OK


def _safe_rel(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except Exception:
        return path.name


def _check_config(settings: Settings) -> CkbHealthCheck:
    enabled = settings.case_knowledge_wiki_enabled
    mode = settings.case_knowledge_wiki_mode
    active_rejected = "active" not in {item.value for item in CaseKnowledgeWikiMode}
    data = {
        "case_knowledge_wiki_enabled": enabled,
        "case_knowledge_wiki_mode": mode.value,
        "active_mode_rejected": active_rejected,
    }

    if not active_rejected:
        return CkbHealthCheck(
            name="ckb_config",
            status=CkbHealthStatus.FAIL,
            detail="CKB config exposes forbidden ACTIVE mode",
            data=data,
        )

    if not enabled:
        return CkbHealthCheck(
            name="ckb_config",
            status=CkbHealthStatus.OK,
            detail="CKB disabled by default/config (feature-gated off)",
            required=False,
            data=data,
        )

    if mode == CaseKnowledgeWikiMode.OFF:
        return CkbHealthCheck(
            name="ckb_config",
            status=CkbHealthStatus.DEGRADED,
            detail=(
                "CKB enabled flag is true but mode is off; "
                "effective behavior should remain disabled"
            ),
            data=data,
        )

    if mode not in {
        CaseKnowledgeWikiMode.BUILD_ONLY,
        CaseKnowledgeWikiMode.SHADOW,
        CaseKnowledgeWikiMode.MANUAL_PREVIEW,
    }:
        return CkbHealthCheck(
            name="ckb_config",
            status=CkbHealthStatus.FAIL,
            detail=f"Unsupported CKB mode: {mode.value}",
            data=data,
        )

    return CkbHealthCheck(
        name="ckb_config",
        status=CkbHealthStatus.OK,
        detail=f"CKB enabled in {mode.value} mode; ACTIVE rejected",
        data=data,
    )


async def _check_db_schema(engine: AsyncEngine) -> CkbHealthCheck:
    def _inspect(sync_conn: Any) -> tuple[set[str], str]:
        inspector = inspect(sync_conn)
        return set(inspector.get_table_names()), str(sync_conn.dialect.name)

    async with engine.connect() as conn:
        table_names, dialect = await conn.run_sync(_inspect)

    missing = [name for name in REQUIRED_CKB_TABLES if name not in table_names]
    data = {
        "dialect": dialect,
        "required_tables": list(REQUIRED_CKB_TABLES),
        "missing_tables": missing,
        "present_count": len(REQUIRED_CKB_TABLES) - len(missing),
    }
    if missing:
        return CkbHealthCheck(
            name="ckb_db_schema",
            status=CkbHealthStatus.FAIL,
            detail=f"Missing CKB tables: {', '.join(missing)}",
            data=data,
        )
    return CkbHealthCheck(
        name="ckb_db_schema",
        status=CkbHealthStatus.OK,
        detail="CKB schema present",
        data=data,
    )


def _check_case_scope_guard() -> CkbHealthCheck:
    service = CkbQueryService(storage_root=Path("."))
    try:
        # Missing case_id must fail closed.
        service._require_case_id(None)  # noqa: SLF001 - intentional invariant probe
    except CkbQueryAccessDenied as exc:
        return CkbHealthCheck(
            name="ckb_case_scope",
            status=CkbHealthStatus.OK,
            detail="Case scope guard rejects missing case_id (fail-closed)",
            data={"missing_case_id_rejected": True, "error_class": type(exc).__name__},
        )
    except Exception as exc:  # noqa: BLE001
        return CkbHealthCheck(
            name="ckb_case_scope",
            status=CkbHealthStatus.FAIL,
            detail="Case scope probe failed with unexpected error",
            data={"error_class": type(exc).__name__},
        )

    return CkbHealthCheck(
        name="ckb_case_scope",
        status=CkbHealthStatus.FAIL,
        detail="Case scope guard accepted missing case_id",
        data={"missing_case_id_rejected": False},
    )


def _check_storage_paths(*, storage_root: Path) -> CkbHealthCheck:
    data: dict[str, Any] = {"storage_root": str(storage_root)}
    try:
        storage_root.mkdir(parents=True, exist_ok=True)
        ckb_root = storage_root / "ckb"
        ckb_root.mkdir(parents=True, exist_ok=True)
        probe = ckb_root / ".health-write-probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        data.update(
            {
                "ckb_root": str(ckb_root),
                "storage_root_exists": storage_root.exists(),
                "ckb_root_exists": ckb_root.exists(),
                "writable": True,
            }
        )
        return CkbHealthCheck(
            name="ckb_storage",
            status=CkbHealthStatus.OK,
            detail="CKB storage root exists and is writable",
            data=data,
        )
    except Exception as exc:  # noqa: BLE001
        data.update({"writable": False, "error_class": type(exc).__name__})
        return CkbHealthCheck(
            name="ckb_storage",
            status=CkbHealthStatus.FAIL,
            detail="CKB storage root is not writable",
            data=data,
        )


def _check_disk_capacity(*, storage_root: Path) -> CkbHealthCheck:
    try:
        usage = os.statvfs(storage_root) if hasattr(os, "statvfs") else None
        if usage is not None:
            free_bytes = usage.f_bavail * usage.f_frsize
            total_bytes = usage.f_blocks * usage.f_frsize
        else:
            import shutil

            disk = shutil.disk_usage(storage_root)
            free_bytes = int(disk.free)
            total_bytes = int(disk.total)
        free_mb = free_bytes // (1024 * 1024)
        data = {
            "storage_root": str(storage_root),
            "free_bytes": free_bytes,
            "total_bytes": total_bytes,
            "free_mb": free_mb,
        }
        if free_bytes <= 0:
            return CkbHealthCheck(
                name="ckb_disk",
                status=CkbHealthStatus.FAIL,
                detail="No free disk space for CKB storage",
                data=data,
            )
        if free_mb < 256:
            return CkbHealthCheck(
                name="ckb_disk",
                status=CkbHealthStatus.DEGRADED,
                detail="Low free disk space for CKB storage (<256 MB)",
                data=data,
            )
        return CkbHealthCheck(
            name="ckb_disk",
            status=CkbHealthStatus.OK,
            detail="Disk space available for CKB storage",
            required=False,
            data=data,
        )
    except Exception as exc:  # noqa: BLE001
        return CkbHealthCheck(
            name="ckb_disk",
            status=CkbHealthStatus.UNKNOWN,
            detail="Disk capacity could not be determined",
            required=False,
            data={"storage_root": str(storage_root), "error_class": type(exc).__name__},
        )


def _check_ledger_writable(*, settings: Settings) -> CkbHealthCheck:
    # CKB event ledger is not implemented yet; we check the existing audit log path
    # as a writable append target because CKB high-value actions integrate there.
    audit_path = settings.audit_log_path
    data: dict[str, Any] = {"audit_log_path": str(audit_path)}
    try:
        audit_path.parent.mkdir(parents=True, exist_ok=True)
        probe = audit_path.parent / ".ckb-ledger-write-probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        data.update({"parent_exists": audit_path.parent.exists(), "writable": True})
        return CkbHealthCheck(
            name="ckb_ledger",
            status=CkbHealthStatus.OK,
            detail=(
                "Audit/ledger path is writable "
                "(CKB event ledger not implemented; audit path probe only)"
            ),
            required=False,
            data=data,
        )
    except Exception as exc:  # noqa: BLE001
        data.update({"writable": False, "error_class": type(exc).__name__})
        return CkbHealthCheck(
            name="ckb_ledger",
            status=CkbHealthStatus.DEGRADED,
            detail="Audit/ledger path is not writable",
            required=False,
            data=data,
        )


async def _check_last_publish_run(*, session: AsyncSession) -> CkbHealthCheck:
    build_stmt = select(CkbBuildRun).order_by(CkbBuildRun.created_at.desc()).limit(1)
    version_stmt = select(CkbWikiVersion).order_by(CkbWikiVersion.created_at.desc()).limit(1)
    last_build = (await session.execute(build_stmt)).scalar_one_or_none()
    last_version = (await session.execute(version_stmt)).scalar_one_or_none()

    data: dict[str, Any] = {
        "last_build_run_id": str(last_build.id) if last_build else None,
        "last_build_status": last_build.status if last_build else None,
        "last_build_case_id": str(last_build.case_id) if last_build else None,
        "last_build_started_at": (
            last_build.started_at.isoformat() if last_build and last_build.started_at else None
        ),
        "last_build_finished_at": (
            last_build.finished_at.isoformat() if last_build and last_build.finished_at else None
        ),
        "last_wiki_version_id": str(last_version.id) if last_version else None,
        "last_wiki_publication_status": (
            last_version.publication_status if last_version else None
        ),
        "last_wiki_case_id": str(last_version.case_id) if last_version else None,
        "last_wiki_is_current": bool(last_version.is_current) if last_version else None,
    }

    if last_build is None and last_version is None:
        return CkbHealthCheck(
            name="ckb_last_publish_run",
            status=CkbHealthStatus.UNKNOWN,
            detail="No CKB build runs or wiki versions found",
            required=False,
            data=data,
        )

    if last_build and last_build.status == "failed":
        return CkbHealthCheck(
            name="ckb_last_publish_run",
            status=CkbHealthStatus.DEGRADED,
            detail="Latest CKB build run failed",
            required=False,
            data=data,
        )

    if last_version and last_version.publication_status in {"rolled_back", "failed"}:
        return CkbHealthCheck(
            name="ckb_last_publish_run",
            status=CkbHealthStatus.DEGRADED,
            detail="Latest CKB wiki version is not healthy",
            required=False,
            data=data,
        )

    return CkbHealthCheck(
        name="ckb_last_publish_run",
        status=CkbHealthStatus.OK,
        detail="Latest CKB build/publish records present",
        required=False,
        data=data,
    )


async def _check_current_manifest(
    *,
    session: AsyncSession,
    storage_root: Path,
    case_id: uuid.UUID | None,
) -> CkbHealthCheck:
    repo = CkbRepository(session)
    publisher = CkbWikiPublisher(storage_root=storage_root)
    data: dict[str, Any] = {"case_id": str(case_id) if case_id else None}

    if case_id is None:
        # Pick a case that has a current published version, if any.
        stmt = (
            select(CkbWikiVersion.case_id)
            .where(
                CkbWikiVersion.is_current.is_(True),
                CkbWikiVersion.publication_status == "published",
            )
            .order_by(CkbWikiVersion.created_at.desc())
            .limit(1)
        )
        found_case_id = (await session.execute(stmt)).scalar_one_or_none()
        if found_case_id is None:
            return CkbHealthCheck(
                name="ckb_current_manifest",
                status=CkbHealthStatus.UNKNOWN,
                detail="No current published CKB version to verify",
                required=False,
                data=data,
            )
        case_id = found_case_id
        data["case_id"] = str(case_id)

    current = await repo.get_current_published_wiki_version(case_id)
    data["db_current_version_id"] = str(current.id) if current else None
    data["db_current_build_id"] = str(current.wiki_build_id) if current else None

    pointer_path = publisher.current_pointer_path(str(case_id))
    data["current_pointer_path"] = _safe_rel(pointer_path, storage_root)
    if not pointer_path.exists():
        if current is None:
            return CkbHealthCheck(
                name="ckb_current_manifest",
                status=CkbHealthStatus.UNKNOWN,
                detail="No CURRENT pointer and no DB current version for case",
                required=False,
                data=data,
            )
        return CkbHealthCheck(
            name="ckb_current_manifest",
            status=CkbHealthStatus.FAIL,
            detail="DB has current version but CURRENT pointer is missing",
            data=data,
        )

    pointer_value = pointer_path.read_text(encoding="utf-8").strip()
    data["current_pointer_value"] = pointer_value
    if not pointer_value:
        return CkbHealthCheck(
            name="ckb_current_manifest",
            status=CkbHealthStatus.FAIL,
            detail="CURRENT pointer is empty",
            data=data,
        )

    try:
        manifest = publisher.read_published_manifest(case_id=str(case_id))
    except (CkbPublishError, OSError, json.JSONDecodeError) as exc:
        data["error_class"] = type(exc).__name__
        return CkbHealthCheck(
            name="ckb_current_manifest",
            status=CkbHealthStatus.FAIL,
            detail="CURRENT pointer/manifest/checksum verification failed",
            data=data,
        )

    if manifest is None:
        return CkbHealthCheck(
            name="ckb_current_manifest",
            status=CkbHealthStatus.FAIL,
            detail="CURRENT pointer exists but manifest could not be read",
            data=data,
        )

    manifest_version = str(manifest.get("wiki_version_id") or "")
    manifest_build = str(manifest.get("build_id") or "")
    manifest_sha = str(manifest.get("manifest_sha256") or "")
    data.update(
        {
            "manifest_wiki_version_id": manifest_version or None,
            "manifest_build_id": manifest_build or None,
            "manifest_sha256": manifest_sha or None,
        }
    )

    if current is None:
        return CkbHealthCheck(
            name="ckb_current_manifest",
            status=CkbHealthStatus.FAIL,
            detail="Manifest/CURRENT exists but DB current version is missing",
            data=data,
        )

    if manifest_version != str(current.id):
        return CkbHealthCheck(
            name="ckb_current_manifest",
            status=CkbHealthStatus.FAIL,
            detail="CURRENT/manifest version does not match DB current version",
            data=data,
        )

    if manifest_build != str(current.wiki_build_id):
        return CkbHealthCheck(
            name="ckb_current_manifest",
            status=CkbHealthStatus.FAIL,
            detail="Manifest build_id does not match DB current version",
            data=data,
        )

    expected_snapshot = CkbWikiPublisher(storage_root=storage_root)._snapshot_rel_path(  # noqa: SLF001
        publisher.snapshot_dir_for_build(str(case_id), str(current.wiki_build_id)),
        str(case_id),
    )
    data["expected_snapshot_path"] = expected_snapshot
    if pointer_value != expected_snapshot:
        return CkbHealthCheck(
            name="ckb_current_manifest",
            status=CkbHealthStatus.FAIL,
            detail="CURRENT pointer does not match DB current snapshot path",
            data=data,
        )

    return CkbHealthCheck(
        name="ckb_current_manifest",
        status=CkbHealthStatus.OK,
        detail="CURRENT pointer, manifest, checksum, and DB current version match",
        data=data,
    )


async def _check_query_read_only(*, session: AsyncSession) -> CkbHealthCheck:
    """Ensure a harmless read-only query probe does not mutate CKB tables."""

    def _counts(sync_conn: Any) -> dict[str, int]:
        result: dict[str, int] = {}
        allowed = {
            "ckb_build_runs": text("SELECT COUNT(*) FROM ckb_build_runs"),
            "ckb_wiki_versions": text("SELECT COUNT(*) FROM ckb_wiki_versions"),
            "ckb_publication_pointers": text("SELECT COUNT(*) FROM ckb_publication_pointers"),
        }
        for table, stmt in allowed.items():
            row = sync_conn.execute(stmt).scalar_one()
            result[table] = int(row)
        return result

    before = await session.connection()
    counts_before = await before.run_sync(_counts)

    # Probe uses a random case id; repository query is read-only and should return None.
    repo = CkbRepository(session)
    await repo.get_current_published_wiki_version(uuid.uuid4())

    after = await session.connection()
    counts_after = await after.run_sync(_counts)

    data = {"counts_before": counts_before, "counts_after": counts_after}
    if counts_before != counts_after:
        return CkbHealthCheck(
            name="ckb_query_read_only",
            status=CkbHealthStatus.FAIL,
            detail="Read-only probe changed CKB table counts",
            data=data,
        )
    return CkbHealthCheck(
        name="ckb_query_read_only",
        status=CkbHealthStatus.OK,
        detail="Read-only repository probe did not mutate CKB tables",
        data=data,
    )


async def evaluate_ckb_health(
    *,
    settings: Settings | None = None,
    engine: AsyncEngine | None = None,
    session: AsyncSession | None = None,
    storage_root: Path | None = None,
    case_id: uuid.UUID | None = None,
) -> CkbHealthReport:
    """Evaluate CKB health as a read-only, feature-gated diagnostic report.

    The function never writes business data. It may create the CKB storage root
    directory and perform a small create/delete probe file to verify writability;
    this is diagnostic-only and contains no PII.
    """

    cfg = settings or get_settings()
    checks: list[CkbHealthCheck] = []
    config_check = _check_config(cfg)
    checks.append(config_check)

    ckb_enabled = bool(cfg.case_knowledge_wiki_enabled) and (
        cfg.case_knowledge_wiki_mode != CaseKnowledgeWikiMode.OFF
    )
    if not ckb_enabled:
        # Feature-gated off: do not touch DB/storage beyond config reporting.
        checks.append(
            CkbHealthCheck(
                name="ckb_feature_gate",
                status=CkbHealthStatus.DISABLED,
                detail="CKB diagnostics skipped because CKB is disabled",
                required=False,
                data={"enabled": False, "mode": cfg.case_knowledge_wiki_mode.value},
            )
        )
        summary = _summarize(checks)
        return CkbHealthReport(
            component="ckb",
            status=CkbHealthStatus.DISABLED,
            enabled=False,
            checks=checks,
            summary=summary,
            generated_at=_now_iso(),
        )

    checks.append(_check_case_scope_guard())
    root = storage_root or (cfg.storage_dir / "ckb_storage")
    checks.append(_check_storage_paths(storage_root=root))
    checks.append(_check_disk_capacity(storage_root=root))
    checks.append(_check_ledger_writable(settings=cfg))

    if engine is None and session is not None:
        engine = session.get_bind()  # type: ignore[assignment]
    if engine is None:
        checks.append(
            CkbHealthCheck(
                name="ckb_db_schema",
                status=CkbHealthStatus.UNKNOWN,
                detail="No DB engine/session provided for CKB schema check",
                data={},
            )
        )
    else:
        try:
            checks.append(await _check_db_schema(engine))
        except Exception as exc:  # noqa: BLE001
            checks.append(
                CkbHealthCheck(
                    name="ckb_db_schema",
                    status=CkbHealthStatus.FAIL,
                    detail="CKB schema check failed",
                    data={"error_class": type(exc).__name__},
                )
            )

    if session is None:
        checks.append(
            CkbHealthCheck(
                name="ckb_last_publish_run",
                status=CkbHealthStatus.UNKNOWN,
                detail="No DB session provided for CKB publish/run check",
                required=False,
                data={},
            )
        )
        checks.append(
            CkbHealthCheck(
                name="ckb_current_manifest",
                status=CkbHealthStatus.UNKNOWN,
                detail="No DB session provided for CURRENT/manifest check",
                required=False,
                data={},
            )
        )
        checks.append(
            CkbHealthCheck(
                name="ckb_query_read_only",
                status=CkbHealthStatus.UNKNOWN,
                detail="No DB session provided for read-only query probe",
                required=False,
                data={},
            )
        )
    else:
        try:
            checks.append(await _check_last_publish_run(session=session))
        except Exception as exc:  # noqa: BLE001
            checks.append(
                CkbHealthCheck(
                    name="ckb_last_publish_run",
                    status=CkbHealthStatus.DEGRADED,
                    detail="Failed to read CKB build/publish records",
                    required=False,
                    data={"error_class": type(exc).__name__},
                )
            )

        try:
            checks.append(
                await _check_current_manifest(session=session, storage_root=root, case_id=case_id)
            )
        except Exception as exc:  # noqa: BLE001
            checks.append(
                CkbHealthCheck(
                    name="ckb_current_manifest",
                    status=CkbHealthStatus.DEGRADED,
                    detail="CURRENT/manifest diagnostic failed",
                    required=False,
                    data={"error_class": type(exc).__name__},
                )
            )

        try:
            checks.append(await _check_query_read_only(session=session))
        except Exception as exc:  # noqa: BLE001
            checks.append(
                CkbHealthCheck(
                    name="ckb_query_read_only",
                    status=CkbHealthStatus.DEGRADED,
                    detail="Read-only query probe failed",
                    required=False,
                    data={"error_class": type(exc).__name__},
                )
            )

    summary = _summarize(checks)
    return CkbHealthReport(
        component="ckb",
        status=_overall_status(checks, enabled=True),
        enabled=True,
        checks=checks,
        summary=summary,
        generated_at=_now_iso(),
    )


def has_ckb_tables_sqlite(db_path: Path) -> dict[str, bool]:
    """Small helper for local diagnostics/tests; no side effects."""

    with sqlite3.connect(db_path) as conn:
        rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    present = {str(row[0]) for row in rows}
    return {name: name in present for name in REQUIRED_CKB_TABLES}
