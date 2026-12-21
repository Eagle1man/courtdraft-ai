# CKB Operations Review (independent, read-only)

> **Superseded.** Current review: `docs/operations/CKB_GATE3_OPS_REVIEW.md`.


Дата: 2026-12-06  
Режим: read-only audit (код/доки/скрипты), без изменений runtime/данных/миграций.

## Verdict

**Operational readiness for CKB BUILD_ONLY: NOT READY for production-like shadow/preview.**  
**For isolated local BUILD_ONLY development:** conditionally acceptable only while CKB remains unmounted, no worker/cron, no shared exposure, and operators do not rely on publish/recovery guarantees.

CKB currently has no dedicated worker/topology, no backup/restore runbook, no retention/RPO-RTO, no publish reconciliation procedure, and no observability/audit runbook. Existing platform ops also lack backup/restore automation and log rotation.

## Evidence Reviewed

- `docs/operations/CKB_OPERATIONS_AUDIT.md` (baseline ops audit)
- `docs/architecture/CKB_GATE2_DECISION.md` (GATE2 conditions)
- `docs/architecture/CASE_KNOWLEDGE_WIKI_ARCHITECTURE.md` / `CASE_KNOWLEDGE_DATA_CONTRACT.md` (P0-D/P0-F, publication protocol)
- CKB code: `backend/app/services/ckb/build_pipeline.py`, `publisher.py`, `query_service.py`, `wiki_materializer.py`, `db/ckb_repository.py`, `models/ckb.py`, `api/routes/case_knowledge.py`
- Existing ops/runtime: `scripts/start.ps1`, `scripts/stop.ps1`, `scripts/health.ps1`, `scripts/install.ps1`, `scripts/migration_smoke.py`, `scripts/postgres_smoke.py`, `docker-compose.yml`, `deploy/*.service`
- Runtime wiring: `backend/app/main.py`, `backend/app/config.py`

## Findings

### CKB-OPS-001 (High) — No CKB worker/job topology; build path not operationalized
- **Evidence:** CKB build exists as callable service (`backend/app/services/ckb/build_pipeline.py:488+ run_ckb_build`) but there is no CKB worker/CLI entrypoint in `scripts/` and no app wiring in `main.py` (`backend/app/main.py:264-297` no CKB router; rg shows no CKB imports in app runtime except route module). `docs/operations/CKB_OPERATIONS_AUDIT.md` confirms only case-evidence worker exists (`backend/app/services/case_evidence_worker.py`).
- **Gap:** No defined execution model (manual script, in-process job, separate worker), no queue/lease/heartbeat/retry policy for CKB builds, no idempotency runbook.
- **Required fix:** Define BUILD_ONLY topology first (manual local CLI or dedicated worker). If worker: separate entrypoint, PID/log/health, lease/heartbeat/retry, one-owner per case build lock. Do not run in FastAPI request thread.
- **Gate impact:** **GATE 4 / D-013** (blocks production-like shadow operation). BUILD_ONLY local manual runs possible only with explicit operator procedure.

### CKB-OPS-002 (High) — No backup/restore procedure for CKB DB + snapshots/CURRENT pointer
- **Evidence:** Publisher stores snapshots under `storage_dir/ckb/<case_id>/snapshots/<build_id>` and CURRENT pointer (`backend/app/services/ckb/publisher.py:151-169`, `210-343`). CKB data also in DB tables (`ckb_*` migration). Existing repo has no backup/restore scripts (`docs/operations/CKB_OPERATIONS_AUDIT.md` sections 3/backup; `scripts/` has no backup scripts).
- **Gap:** No atomic backup covering DB + snapshot dirs + CURRENT pointer + audit/manifests. No restore validation. No guidance for partial restore mismatch.
- **Required fix:** Create runbook: stop writers -> backup DB + `storage_dir/ckb` + audit/runs/config metadata -> checksum manifest -> restore to isolated path -> verify CURRENT->manifest->checksums->DB current row.
- **Gate impact:** **GATE 4/7** blocker for shadow/preview.

### CKB-OPS-003 (High) — No reconciliation for DB/FS publish state (stale CURRENT / checksum mismatch)
- **Evidence:** Publisher verifies checksums on read/publish (`publisher.py:118-149`, `313-351`) and does inline pointer rollback on some failures (`publisher.py:323-333`), but there is no startup/operator reconciliation command. Query fails closed on manifest/DB mismatch (`backend/app/services/ckb/query_service.py:104-131`).
- **Gap:** After crash or manual FS tampering, system can fail closed with no documented recovery. "Stale CURRENT" / checksum mismatch handling not operationalized.
- **Required fix:** Add reconciliation procedure/tool: compare DB current published version, CURRENT pointer, snapshot manifest/checksums; DB is authority; if mismatch, freeze serving for case and require operator action (repoint/restore/rebuild). Add runbook for stale CURRENT and checksum mismatch.
- **Gate impact:** **GATE 4 / P0-D operational closure**.

### CKB-OPS-004 (High) — No retention / RPO / RTO defined for CKB artifacts
- **Evidence:** CKB creates immutable snapshot dirs per build and never deletes staging except cleanup on overwrite attempt (`publisher.py:181-205`); build pipeline creates rows/build runs; no retention config in `config.py` and no cleanup scripts.
- **Gap:** Snapshot accumulation, DB growth, and no retention for failed/staged builds/questions/logs. No RPO/RTO targets.
- **Required fix:** Define retention classes (published snapshots, staged/failed staging, build runs/questions/audit). Set RPO/RTO targets per mode (BUILD_ONLY local vs shadow). Add cleanup job with dry-run and audit.
- **Gate impact:** **GATE 4/7** blocker for sustained operation.

### CKB-OPS-005 (Medium) — Observability/runbook gaps (no CKB health/metrics/log routing)
- **Evidence:** `scripts/health.ps1` checks only `/api/health` and config hints; no CKB checks. `start.ps1`/`stop.ps1` manage backend/frontend only. CKB services have no structured logs/audit events. Query/publish errors are exceptions only.
- **Gap:** Cannot monitor build/publish failures, snapshot integrity, stale pointer, queue lag, or storage growth. No operator playbook.
- **Required fix:** Add runbook + minimal telemetry (IDs/status/counts/durations only): build run status, publish status, last error code, snapshot verification result, storage usage. Keep PII out.
- **Gate impact:** **GATE 4**.

### CKB-OPS-006 (Medium) — Migration/rollout safety exists but no CKB-specific deploy/rollback runbook
- **Evidence:** Migration is additive (`alembic/versions/20261206_1200_c0b000000001_ckb_storage.py` creates CKB tables/indexes). General migration smoke scripts exist (`scripts/migration_smoke.py`, `scripts/postgres_smoke.py`). But no CKB rollout gate checklist/script.
- **Gap:** Operators lack sequence for migrate -> build-only smoke -> verify no router mount -> backup before publish enablement.
- **Required fix:** Add CKB rollout checklist: backup, migrate, run migration smoke, run targeted CKB tests, confirm flags OFF and route unmounted, run manual build in isolated case, verify snapshot checksums, only then consider shadow.
- **Gate impact:** **GATE 3/GATE 4**.

### CKB-OPS-007 (Medium) — Existing platform log/ops weaknesses carry into CKB
- **Evidence:** `scripts/start.ps1` redirects backend/frontend logs to files with no rotation (`.logs/backend.out.log`, `.logs/frontend.out.log`); `docs/operations/CKB_OPERATIONS_AUDIT.md` notes no rotation and no backup/restore. Docker compose references missing Dockerfiles (ops audit) and is not CKB-ready.
- **Gap:** CKB build/publish diagnostics may be lost or grow unbounded; local disk pressure can break snapshot publish.
- **Required fix:** Add log rotation/size limits and disk-usage checks before publish/build.
- **Gate impact:** **GATE 4/7 hygiene**.

## GATE 4 / 7 Readiness (requested)

| Area | Status | Notes |
|---|---|---|
| Backup | **BLOCKED** | No CKB DB+FS snapshot backup procedure. |
| Restore | **BLOCKED** | No restore drill/procedure; no integrity verification checklist. |
| Retention | **BLOCKED** | No retention policy/cleanup; immutable snapshots accumulate. |
| RPO/RTO | **BLOCKED** | No targets defined. |
| Worker topology | **BLOCKED** | No CKB worker/CLI; no lease/heartbeat/runbook. |
| Publish recovery (stale CURRENT/checksum mismatch) | **BLOCKED** | Fail-closed behavior exists in code, but no reconciliation tool/runbook. |
| GATE 4 (ops/build shadow readiness) | **BLOCKED** | Missing worker topology, runbook, monitoring, backup/restore basics. |
| GATE 7 (recovery readiness) | **BLOCKED** | Missing restore drills, retention, reconciliation, RPO/RTO. |

## BUILD_ONLY Go/No-Go

- **BUILD_ONLY local dev (isolated, no publish, no endpoints): GO with constraints.** Constraints: run only via controlled internal call/tests; no shared/LAN; no CKB endpoints mounted; no production RAG/draft wiring; treat DB+storage as disposable unless manually backed up.
- **BUILD_ONLY with publish pointer usage:** **NO-GO** until CKB-OPS-003/002/004 resolved.
- **SHADOW/MANUAL_PREVIEW/shared exposure:** **NO-GO** (also blocked by D-011/D-013/P0-E).

## Commands Run (read-only)

```powershell
Get-ChildItem -Path 'D:\courtdraft-ai-t1079\docs' -Recurse -File | Select-Object -ExpandProperty FullName | Sort-Object
Get-ChildItem -Path 'D:\courtdraft-ai-t1079\backend\app\services\ckb' -File | Select-Object -ExpandProperty FullName | Sort-Object
Get-ChildItem -Path 'D:\courtdraft-ai-t1079\scripts' -File | Select-Object -ExpandProperty FullName | Sort-Object
Get-Content -Raw ... (CKB ops/security/GATE2/arch/data-contract docs; CKB code; scripts/start/stop/health/install/migration_smoke/postgres_smoke; main/config; migration)
rg -n "from app.services.ckb|from app.db.ckb_repository|case_knowledge" backend/app --glob "*.py"
rg -n "rollback_current_pointer|def publish_rendered|def read_published_manifest" backend/app/services/ckb/publisher.py
```

No tests/linters/builds executed.

## Risks / Unknowns

- **UNKNOWN:** Real CKB build duration/memory/CPU on 8GB CPU-only profile (no benchmark/runtime measurement in this review).
- **UNKNOWN:** SQLite lock behavior under concurrent CKB build + publish + app reads.
- **UNKNOWN:** Disk growth rate from snapshots/manifests in real cases.
- **RISK:** Operator may assume `publish_rendered` is fully crash-safe; current code is best-effort only.
- **RISK:** Without reconciliation, checksum mismatch will block reads with no recovery playbook.
- **RISK:** Accidental router mount would expose unauthenticated case-scoped CKB endpoints (security+ops incident).