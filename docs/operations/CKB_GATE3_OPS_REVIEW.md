# CKB GATE 3 Ops Review (post-fix, independent)

Дата: 2026-12-06  
Режим: read-only code review + targeted tests/lint/type checks. Без правок кода/миграций/данных.

## Verdict

**GATE 3 (BUILD_ONLY): CONDITIONAL PASS for internal local build-only usage.**  
**GATE 4/7: FAIL / BLOCKED.**

BUILD_ONLY можно начинать только в изолированном режиме (без mount endpoints, без shared/LAN, без production wiring, без обещаний recovery/SLA). Shadow/manual preview runtime не запускать до закрытия D-011/D-013/D-014 и ops gaps.

## Evidence Reviewed

- `docs/security/CKB_SECURITY_REVIEW.md` (previous NO-GO)
- `docs/operations/CKB_OPERATIONS_AUDIT.md`
- `docs/architecture/CKB_GATE2_DECISION.md`
- `docs/architecture/CASE_KNOWLEDGE_WIKI_ARCHITECTURE.md`
- `docs/architecture/CASE_KNOWLEDGE_DATA_CONTRACT.md`
- CKB code: `services/ckb/*`, `api/routes/case_knowledge.py`, `models/ckb.py`, `db/ckb_repository.py`, migration
- Ops/runtime scripts: `scripts/start.ps1`, `scripts/stop.ps1`, `scripts/health.ps1`, `scripts/install.ps1`, `scripts/migration_smoke.py`, `scripts/postgres_smoke.py`, `docker-compose.yml`
- Checks: targeted pytest/ruff/mypy/rg (see commands)

## Previous Ops Gaps — Status

| Gap | Status | Evidence / Notes |
|---|---|---|
| No CKB worker/job topology / runbook | **OPEN (BLOCKED D-013)** | No CKB worker/CLI in `scripts/`; no main wiring; `run_ckb_build()` exists as library function only (`backend/app/services/ckb/build_pipeline.py:488+`). |
| No backup/restore procedure for DB+CKB snapshots/CURRENT | **OPEN (BLOCKED GATE 4/7)** | Publisher stores snapshots under `storage_dir/ckb/<case_id>/...` and CURRENT (`publisher.py:200-244`). No backup/restore scripts/runbook. |
| No reconciliation for stale CURRENT / checksum mismatch | **PARTIALLY IMPROVED / OPEN** | Read/publish verify checksums and fail closed (`publisher.py:171-199`, `373-394`, `433-446`); crash-point/reconciliation-detection tests pass. But no operator reconciliation/repair tool or runbook. |
| No retention/RPO/RTO | **OPEN (BLOCKED GATE 4/7)** | No cleanup/retention policy, no RPO/RTO targets, no restore drill evidence. |
| No CKB observability/health/log rotation integration | **OPEN** | `start/stop/health.ps1` unchanged (no CKB worker/metrics). CKB code has minimal logging only (rollback warning). |
| Publish safety (atomicity/gate/rollback) | **IMPROVED (code/test)** | Publish gate blocks unresolved questions/conflicts/non-verified anchors (`publisher.py:57-82`, `336-343`), rollback_current_pointer exists (`publisher.py:161-169`), lock/idempotency path exists (`publisher.py:245-286`), atomic rename/read-back verify (`publisher.py:373-394`). Crash-point tests pass. |
| No production wiring | **CLOSED** | No CKB router include in `main.py`; rg shows no CKB wiring in draft/RAG/agents/orchestrator/core routes. |

## GATE 4/7 Readiness Matrix

| Area | Status | Notes |
|---|---|---|
| CKB build execution topology | **BLOCKED** | No approved worker/CLI/queue contract. |
| Backup | **BLOCKED** | No DB+CKB FS backup procedure. |
| Restore | **BLOCKED** | No restore procedure/drill. |
| Retention | **BLOCKED** | No snapshot/build retention/cleanup. |
| RPO/RTO | **BLOCKED** | No targets. |
| Reconciliation tool/runbook | **BLOCKED** | Detection/fail-closed exists; operator repair missing. |
| Observability/alerts | **BLOCKED** | No CKB-specific metrics/health checks. |
| GATE 4 shadow ops readiness | **BLOCKED (D-013)** | Cannot run shadow safely as service. |
| GATE 7 recovery readiness | **BLOCKED** | No restore/reconciliation drills. |

## BUILD_ONLY / Shadow-prep Decision

- **BUILD_ONLY internal local (manual, isolated): GO (conditional).**
  - Allowed: local dev/test runs, manual invocation in controlled environment, offline fixture evaluation.
  - Required constraints: keep flags OFF/default; do not mount router; no shared/LAN; no prod draft/RAG wiring; no unattended publish workflow.
- **Shadow-prep (design/eval harness/docs/tests): GO (limited).**
- **Shadow runtime / manual preview exposure:** NO-GO until D-011, D-013, D-014 and GATE 4/7 gaps are closed.

## Commands / Results

Executed from `D:\courtdraft-ai-t1079\backend` unless noted.

1. `& 'D:\courtdraft-ai\backend\.venv\Scripts\python.exe' -m pytest tests/test_ckb_benchmark.py tests/test_ckb_pipeline.py tests/test_ckb_pipeline_gaps.py tests/test_ckb_storage.py tests/test_ckb_wiki.py -vv`
   - **PASS:** 27 passed in 21.48s (includes publish gate, crash points, reconciliation detection, deny-by-default router test).

2. `& 'D:\courtdraft-ai\backend\.venv\Scripts\python.exe' -m ruff check app/services/ckb app/api/routes/case_knowledge.py app/models/ckb.py app/db/ckb_repository.py tests/test_ckb_benchmark.py tests/test_ckb_pipeline.py tests/test_ckb_pipeline_gaps.py tests/test_ckb_storage.py tests/test_ckb_wiki.py`
   - **PASS:** All checks passed.

3. `& 'D:\courtdraft-ai\backend\.venv\Scripts\python.exe' -m mypy app/services/ckb app/api/routes/case_knowledge.py app/models/ckb.py app/db/ckb_repository.py`
   - **PASS:** Success, no issues found in 13 source files.

4. Wiring check (repo root):
   - `rg -n "case_knowledge|from app.services.ckb|CkbQueryService|run_ckb_build" backend/app/main.py backend/app/services/draft_service.py backend/app/api/routes/core.py backend/app/orchestrator backend/app/agents backend/app/rag`
   - **PASS:** no matches.

## Risks / UNKNOWN

- **UNKNOWN:** Migration smoke (`scripts/migration_smoke.py` / Postgres smoke) not executed in this review.
- **UNKNOWN:** Real 8GB CPU performance/storage growth for CKB builds/snapshots.
- **UNKNOWN:** Multi-process publish contention beyond local `.publish.lock` (not DB-distributed lock).
- **RISK:** Operator sees fail-closed checksum/CURRENT mismatch but lacks repair runbook.
- **RISK:** Accidental future mount before D-011 exposes unauthz endpoints.
- **RISK:** Snapshot storage accumulation without retention.
