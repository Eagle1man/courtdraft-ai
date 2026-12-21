# CKB Runbook (DRAFT, design-only)

Дата: 2026-12-06  
Статус: **DRAFT / NOT IMPLEMENTED** — операционный runbook для будущего CKB-контура.  
Область: build/publish/query-preview/backup-restore/rollback/diagnostics для Case Knowledge Base (CKB/Wiki).

## 0. Статус и границы

### 0.1 Легенда

- **CONFIRMED** — подтверждено текущим кодом/скриптами/доками (`path:line`).
- **HYPOTHESIS** — целевая процедура для CKB; требует реализации/проверки.
- **UNKNOWN** — в репозитории не найдено подтверждения/решения owner.
- **DRAFT CMD** — пример команды; НЕ запускать как готовый production-процедурный шаг без проверки.
- **BLOCKED** — запрещено текущими gate/owner decisions.

### 0.2 Жёсткие границы (CONFIRMED)

- CKB в коде не реализован: нет CKB-таблиц/роутов/worker/feature-flag в `backend/app` (`docs/operations/CKB_OPERATIONS_AUDIT.md`, поиск по `backend/app`).
- Реализованный worker сейчас только Case Evidence ingestion: `python -m app.services.case_evidence_worker` (`backend/app/services/case_evidence_worker.py:196-225`).
- GATE 2 = PASS (design) только; production wiring / ACTIVE / auto-truth / auto-merge запрещены (`docs/architecture/CKB_GATE2_DECISION.md`).
- D-014 BLOCKED: non-single-user exposure. D-015 BLOCKED: Markdown-as-source / auto-publish unresolved facts.
- D-013 NEEDS_OWNER: production-like shadow ops блокированы до owner decision.
- Данные кейсов — локальные, чувствительные. В логах/аудите/командах вывода — только IDs/status/counts/hashes/timestamps/correlation IDs, без текста документов/PII.

### 0.3 Источники (read-only)

- `docs/operations/CKB_OPERATIONS_AUDIT.md`
- `docs/architecture/CKB_GATE2_DECISION.md`
- `docs/architecture/CASE_KNOWLEDGE_WIKI_ARCHITECTURE.md` (§4, §5, §6, §10)
- `docs/architecture/CASE_KNOWLEDGE_DATA_CONTRACT.md` (§2.2, §3, §9, §10.3, §11, §12A)
- `docs/architecture.md` (режимы MOCK/REAL, storage, health)
- `scripts/start.ps1`, `scripts/stop.ps1`, `scripts/health.ps1`, `scripts/lib.ps1`
- `scripts/migration_smoke.py`, `scripts/postgres_smoke.py`
- `docker-compose.yml`, `deploy/courtdraft-*.service`, `.env.example`

## 1. Build run (target CKB)

> **HYPOTHESIS / NOT IMPLEMENTED.** CKB build worker, CLI, routes, flags, tables и snapshots отсутствуют.

### 1.1 Prerequisites

| Prerequisite | Current CONFIRMED baseline | CKB target (HYPOTHESIS) | Status |
|---|---|---|---|
| Runtime mode | DEV: `LLM_PROVIDER=mock`, `EMBEDDING_PROVIDER=mock`, `OLLAMA_ENABLED=false` (`.env.example`) | Build-only допускает MOCK для smoke; REAL/quality-run — по отдельному решению | UNKNOWN для CKB quality-run |
| DB | SQLite default (`storage_dir/courtdraft.db`) or PostgreSQL via `DATABASE_URL` (`backend/app/db/session.py:40-91`) | Та же DB, additive CKB migrations applied | CKB migrations UNKNOWN |
| Storage | `STORAGE_DIR` default `data/cases`, originals `storage_dir/originals/...` (`backend/app/storage/case_files.py:31-79`) | Writable `data/ckb/<case_id>/.staging` and `.../snapshots` (P0-E path constraint) | UNKNOWN |
| Qdrant | memory/local/server by settings (`backend/app/rag/store.py:143-165`) | CKB build should not mutate production RAG collections by default | UNKNOWN |
| Auth/case scope | `AUTH_MODE=off` default (`backend/app/config.py:118`), case routes have access gap noted by audit | CKB endpoints deny-by-default; non-dev/shared exposure BLOCKED until P0-E + D-011 | BLOCKED for shared/LAN |
| Flags | No CKB flags | `case_knowledge_wiki_enabled=false` default, mode `off|build_only|shadow|manual_preview`; `active` forbidden (P0-F) | UNKNOWN |
| Disk | No CKB quota | Free space >= staged snapshot + DB growth + logs; quota/retention defined | UNKNOWN |
| Backups | No backup scripts (`CKB_OPERATIONS_AUDIT.md`) | Pre-build backup checkpoint for DB/originals before first real migration/build | UNKNOWN |

### 1.2 Preflight (DRAFT CMD)

```powershell
# DRAFT CMD (Windows, local dev) — read-only checks
.\scripts\health.ps1
.\backend\.venv\Scripts\python.exe .\scripts\migration_smoke.py
# If PostgreSQL target is intentionally selected and isolated:
# $env:SMOKE_DATABASE_URL="postgresql+asyncpg://user:pass@host:5432/courtdraft_smoke"
# .\backend\.venv\Scripts\python.exe .\scripts\postgres_smoke.py
```

```bash
# DRAFT CMD (Linux/systemd host) — read-only checks
curl -fsS http://127.0.0.1:8000/api/ready
cd /home/ubuntuii/courtdraft-ai/backend
./.venv/bin/python ../../scripts/postgres_smoke.py --allow-database-url
```

**HYPOTHESIS:** add CKB-specific preflight before build:
- confirm `case_knowledge_wiki_enabled=true` and mode is `build_only`/`shadow`/`manual_preview` as intended;
- confirm no `active` mode;
- confirm case exists and caller has case access (P0-E);
- confirm DB at expected Alembic head for CKB migrations;
- confirm staging/snapshot paths are inside allowed `data/ckb/<case_id>/` root;
- confirm no conflicting publish lock for same case.

### 1.3 Build staging (HYPOTHESIS)

Целевая последовательность (согласована с architecture §4 и data contract §10.3):

1. Create `ckb_build_run` (`queued` -> `running`) with `case_id`, `mode`, `input_snapshot_hash`, component versions.
2. Load persisted `ckb_document_versions` / canonical texts (P0-A). Missing hash/page map/canonical text => fail-closed for verified anchors.
3. Extract/build assertions/events/entities/conflicts/questions with source anchors (`source_span_id` only, verified anchors required for publishable records; P0-B/P0-G).
4. Materialize immutable snapshot to `data/ckb/<case_id>/.staging/<wiki_build_id>/...` (Markdown/JSON/index are derived, non-authoritative).
5. Write manifest (`manifest_sha256`, `content_checksum_json`, page index, counts, versions).
6. Validate snapshot (schema, checksums, quote/anchor verification, case isolation, no unresolved-question publication violations).
7. If mode=`build_only`: mark build completed, **do not** publish CURRENT pointer.
8. If mode=`shadow` or `manual_preview`: run publish protocol (§1.4).
9. Record PII-safe audit events (IDs/status/counts/hashes/timestamps only).

### 1.4 Publish (HYPOTHESIS, follows data contract §10.3)

Required order:
1. Stage snapshot files + manifest; fsync files/dir.
2. DB tx: lock/idempotency key `publish:{case_id}`; validate no conflicting current publish; insert/update version rows as `publish_pending`.
3. Atomic rename `CURRENT.tmp -> CURRENT` on same volume.
4. Read-back verify CURRENT + checksums + DB row.
5. Commit DB tx: mark published, set previous superseded, enforce single current.
6. Failure before rename: rollback tx / mark failed.
7. Failure after rename but before commit: restore previous CURRENT, rollback tx, mark failed.
8. Startup reconcile: DB committed current is authority; FS mismatch creates incident/freeze, never ambiguous serve.

**Operational rule:** never manually "fix" CURRENT by copying random snapshot into place without DB reconciliation record.

### 1.5 Post-verify (DRAFT CMD / HYPOTHESIS)

```powershell
# DRAFT CMD — conceptual checks (endpoints/CLI names are UNKNOWN)
# 1) Health/readiness
.\scripts\health.ps1

# 2) DB revision (existing mechanism)
cd backend
.\.venv\Scripts\python.exe -m alembic current

# 3) CKB build status (UNKNOWN CLI/endpoint)
# .\.venv\Scripts\python.exe -m app.services.ckb_build_worker --status --case-id <CASE_ID>
# curl -fsS http://127.0.0.1:8000/api/cases/<CASE_ID>/knowledge/wiki/builds/<BUILD_ID>
```

Post-verify checklist (HYPOTHESIS):
- build status is terminal (`published|failed|rolled_back|partial` as expected);
- `CURRENT` points to expected `wiki_version_id` only when publish intended;
- manifest checksum matches files;
- snapshot contains no cross-case records;
- unresolved-question blocker counts are visible in metadata;
- API `/api/health` is not worse than before run for unrelated components.

## 2. Query / preview

> **HYPOTHESIS / NOT IMPLEMENTED.** No CKB query endpoints exist. Existing generic document render route is not case-CKB and has known authz limitations (CONFIRMED: `backend/app/api/routes/core.py:86-113`).

### 2.1 Read-only rules

- Query/preview must be read-only DB transaction over published snapshot + DB metadata (architecture §5.2).
- Mandatory `case_id` filter on every DB query; deny-by-default access check before read (P0-E).
- Consumer must not write into snapshot directory.
- Only `published` + `is_current` (or explicitly selected published `wiki_version_id`) may be served.
- FS/DB mismatch => freeze/incident, not ambiguous serve.
- Markdown is derived view; DB/source spans/manifests are authority (D-001, D-015).

### 2.2 Case scope

- Input must include authenticated/authorized case context; no generic `?path=`/global wiki listing.
- Response metadata may include `case_id`, `wiki_version_id`, `build_id`, `source_span_id`, hashes, timestamps; no raw document text unless separately authorized by existing product policy.
- Audit route pattern for CKB must be case-scoped; current global admin audit route is not a model for case data (`backend/app/api/routes/audit.py:14-35`, CONFIRMED).

### 2.3 Version selection

| Requested mode | Allowed | Behavior (HYPOTHESIS) |
|---|---|---|
| Default preview | Yes | Resolve DB current published version for `case_id`; verify CURRENT pointer matches DB. |
| Explicit `wiki_version_id` | Yes | Serve only if version belongs to same case and is published/allowed for preview. |
| Staged/unverified/failed build | No | Never serve to preview users; diagnostics only by internal operator path. |
| `latest` by filesystem mtime | No | Forbidden; use DB-authoritative version. |

### 2.4 Preview commands (DRAFT CMD / UNKNOWN)

```powershell
# DRAFT CMD — endpoint names UNKNOWN; do not assume they exist.
# curl -fsS "http://127.0.0.1:8000/api/cases/<CASE_ID>/knowledge/wiki/current"
# curl -fsS "http://127.0.0.1:8000/api/cases/<CASE_ID>/knowledge/wiki/versions/<WIKI_VERSION_ID>"
```

## 3. Failure recovery

### 3.1 Partial build

**Symptoms (HYPOTHESIS):** `ckb_build_runs.status=running|partial|failed`, staging dir exists, no published version.

**Recovery:**
1. Freeze new builds for same case (lock).
2. Collect IDs/status/counts only: `case_id`, `wiki_build_id`, `run_id`, status, error code.
3. Do not publish staging snapshot.
4. Mark build failed/rolled_back in DB with PII-safe error metadata.
5. Keep staging for forensic window only if policy allows; otherwise quarantine/delete by approved command.
6. Re-run build on same input only after root cause fixed; new build ID.

**Current analogue (CONFIRMED):** case evidence ingestion is step-idempotent and can be retried/requeued by worker/job service (`backend/app/services/case_evidence_ingestion.py:452-540`, `1035-1139`; `backend/app/db/case_evidence.py:147-315`).

### 3.2 Stale CURRENT

**Definition (HYPOTHESIS):** filesystem `CURRENT` pointer does not match DB committed current published version.

**Recovery:**
1. Stop serving CKB preview/query for affected case (fail closed).
2. Read DB committed current version (authority).
3. Verify candidate snapshot manifest/checksums.
4. If DB current valid and FS pointer stale/missing: atomically repoint CURRENT to DB current.
5. If DB current invalid/missing but FS points somewhere: mark incident, do not auto-promote FS; require operator decision.
6. Record reconciliation audit event (IDs/hashes only).

**Note:** "stale" in existing code refers to draft verification report version mismatch, not CKB CURRENT (`backend/app/api/routes/drafts.py:986-989`, `backend/app/services/export_gate.py:9-23`).

### 3.3 Checksum mismatch

**Symptoms:** manifest hash/content checksum mismatch, quote hash mismatch, locator hash mismatch.

**Recovery:**
1. Treat snapshot as invalid; do not publish and do not serve.
2. If already published (should be impossible), freeze current serving for case and rollback pointer to last known good published version.
3. Preserve evidence: manifest, checksum report, build/run IDs, file paths (no content dump).
4. Rebuild from source DB/canonical texts; do not hand-edit derived markdown.
5. Escalate as data-integrity incident.

### 3.4 DB/FS mismatch

**Symptoms:** DB row missing for CURRENT snapshot, snapshot missing for DB current, duplicate current rows, or path outside allowed root.

**Recovery:**
1. Freeze case CKB serving.
2. Compare DB `ckb_wiki_versions` / pointer state with FS `CURRENT` and snapshot manifests.
3. Authority = DB committed published row after checksum verification.
4. If snapshot missing/corrupt: rollback DB current to previous valid version or mark no-current.
5. If DB missing but FS exists: do not auto-import; require manual incident review.
6. Add uniqueness/constraint check before re-enable.

### 3.5 Lock stuck

**Current analogue (CONFIRMED):** case evidence leases are requeued when expired (`backend/app/services/case_evidence_worker.py:35-125`, `148-169`; `backend/app/db/case_evidence.py:147-315`).

**CKB target (HYPOTHESIS):**
- Build lock: lease with TTL/heartbeat; stale lease requeue/fail with audit.
- Publish lock: DB transaction lock/idempotency key `publish:{case_id}`.
- If lock stuck:
  1. confirm worker is dead (PID/service/heartbeat absent);
  2. check lease expiry and last heartbeat;
  3. requeue expired lease only;
  4. never clear active lock owned by live worker.

```powershell
# DRAFT CMD — diagnostic only; SQL shape UNKNOWN until schema exists
# cd backend
# .\.venv\Scripts\python.exe -c "print('inspect ckb build leases / publish locks via approved admin script')"
```

## 4. Backup / restore

> **CONFIRMED:** no backup/restore scripts/runbook exist (`CKB_OPERATIONS_AUDIT.md`). Commands below are DRAFT examples; validate on staging before use.

### 4.1 Backup scope

| Asset | Path / source (CONFIRMED) | Include in CKB backup | Notes |
|---|---|---|---|
| Primary DB (DEV default) | `storage_dir/courtdraft.db` (SQLite) (`backend/app/db/session.py:55-91`) | Yes | Stop writes or use consistent snapshot. |
| Primary DB (PostgreSQL) | `DATABASE_URL` / `POSTGRES_*` (`backend/app/config.py`, `.env.example`) | Yes | Use pg_dump/snapshot. |
| Originals | `storage_dir/originals/<case_id>/...` (`backend/app/storage/case_files.py:31-79`) | Yes | Source evidence blobs. |
| CKB snapshots | `data/ckb/<case_id>/snapshots/...` | Yes (target) | UNKNOWN in current code; derived but needed for fast restore/forensics. |
| CKB staging | `data/ckb/<case_id>/.staging/...` | Optional | Usually exclude unless incident forensics. |
| Audit JSONL | `audit_log_path` default `data/audit/audit.jsonl` (`backend/app/config.py:132`) | Yes | Append-only hash chain. |
| Runs/cache | `data/runs`, response cache (`backend/app/config.py`, `.env.example`) | Optional | Not authoritative. |
| Qdrant local | `qdrant_path` default `data/qdrant` (`backend/app/config.py`) | Recommended | Rebuild may be possible but costly/UNKNOWN for CKB. |
| Qdrant memory | in-process | No | Lost on restart (CONFIRMED). |
| Logs | `backend/.logs/*`, `.logs/*` (`scripts/start.ps1`) | Optional | PII-safe review before retention. |
| Config | `.env` (not in git), deploy units | Yes, secrets redacted | Never backup secrets into case artifacts. |

### 4.2 Backup commands (DRAFT CMD)

```powershell
# DRAFT CMD — Windows, SQLite local dev (stop API/workers first)
$ts = Get-Date -Format "yyyyMMdd_HHmmss"
$backup = "D:\backups\courtdraft\$ts"
New-Item -ItemType Directory -Force -Path $backup | Out-Null

# Stop services first (manual confirmation)
.\scripts\stop.ps1

# DB (SQLite): copy db + wal/shm if present
Copy-Item "D:\courtdraft-ai-t1079\data\cases\courtdraft.db" "$backup\courtdraft.db" -ErrorAction SilentlyContinue
Copy-Item "D:\courtdraft-ai-t1079\data\cases\courtdraft.db-wal" "$backup\courtdraft.db-wal" -ErrorAction SilentlyContinue
Copy-Item "D:\courtdraft-ai-t1079\data\cases\courtdraft.db-shm" "$backup\courtdraft.db-shm" -ErrorAction SilentlyContinue

# Originals / audit / CKB / qdrant local (if present)
Copy-Item "D:\courtdraft-ai-t1079\data\cases\originals" "$backup\originals" -Recurse -ErrorAction SilentlyContinue
Copy-Item "D:\courtdraft-ai-t1079\data\audit" "$backup\audit" -Recurse -ErrorAction SilentlyContinue
Copy-Item "D:\courtdraft-ai-t1079\data\ckb" "$backup\ckb" -Recurse -ErrorAction SilentlyContinue
Copy-Item "D:\courtdraft-ai-t1079\data\qdrant" "$backup\qdrant" -Recurse -ErrorAction SilentlyContinue

# Record revision (no secrets)
cd D:\courtdraft-ai-t1079\backend
.\.venv\Scripts\python.exe -m alembic current > "$backup\alembic_current.txt"
```

```bash
# DRAFT CMD — Linux/PostgreSQL (isolated/approved target only)
set -euo pipefail
TS="$(date +%Y%m%d_%H%M%S)"
BACKUP="/var/backups/courtdraft/$TS"
mkdir -p "$BACKUP"
# DB: credentials must come from secure env/secret store, not command history
pg_dump --format=custom --file "$BACKUP/courtdraft.pgdump" "$DATABASE_URL"
# Files
tar -C /home/ubuntuii/courtdraft-ai -czf "$BACKUP/data_cases_originals.tar.gz" data/cases/originals
tar -C /home/ubuntuii/courtdraft-ai -czf "$BACKUP/data_ckb.tar.gz" data/ckb || true
tar -C /home/ubuntuii/courtdraft-ai -czf "$BACKUP/data_audit.tar.gz" data/audit || true
```

### 4.3 Restore commands (DRAFT CMD)

```powershell
# DRAFT CMD — Windows SQLite restore
# 1) Stop services
.\scripts\stop.ps1
# 2) Restore files into a clean target directory (prefer new path, then switch)
# Copy-Item "$backup\courtdraft.db" "D:\courtdraft-ai-t1079\data\cases\courtdraft.db" -Force
# Copy-Item "$backup\originals" "D:\courtdraft-ai-t1079\data\cases\originals" -Recurse -Force
# Copy-Item "$backup\ckb" "D:\courtdraft-ai-t1079\data\ckb" -Recurse -Force
# 3) Start and verify
.\scripts\start.ps1
.\scripts\health.ps1
```

```bash
# DRAFT CMD — PostgreSQL restore (isolated target DB only)
# pg_restore --clean --if-exists --no-owner --dbname "$DATABASE_URL" /var/backups/courtdraft/<TS>/courtdraft.pgdump
# restore files, then restart service and run /api/ready + alembic current
```

### 4.4 Restore verification checklist

- `/api/health` returns 200; `/api/ready` returns 200 when DB/migrations are OK (CONFIRMED: `backend/app/api/routes/system.py:29-72`).
- `alembic current` matches expected head.
- Case/document counts are plausible (no PII in logs).
- Originals exist for sampled manifests.
- CKB `CURRENT` matches DB current published version for sampled cases (HYPOTHESIS).
- Audit chain file is readable; no silent truncation (CONFIRMED audit format: `backend/app/audit/chain.py`).
- Rebuild derived indexes only if needed; do not treat rebuild as source-of-truth restore.

## 5. Retention / RPO / RTO

> **UNKNOWN:** no retention/RPO/RTO policy is defined in repo. Values below are options for owner decision (D-013 adjacent ops decision).

| Option | RPO (target) | RTO (target) | Backup frequency | Retention | When acceptable |
|---|---:|---:|---|---|---|
| O1 Dev/local only | 24h | 4h | Daily local copy | 7-14 days | Single-user dev, mock data only |
| O2 Internal single-user pilot | 4h | 2h | Every 4h DB + daily files | 30 days DB, 30-90 days files | Single-user, real internal cases, no shared/LAN |
| O3 Production-like shadow (BLOCKED pending D-013) | <=1h | <=1h | Hourly DB + daily files + pre-migration snapshot | 30-90 days + incident holds | Only after D-011/D-013 decisions and security hardening |

**Owner decisions needed:**
- D-013: allow production-like shadow ops? If no, O3 forbidden.
- D-011: auth/case isolation required before any non-dev/shared exposure.
- Retention period for originals, CKB snapshots, audit JSONL, logs, Qdrant snapshots.
- Legal hold / deletion workflow when case is deleted (current delete removes DB case and originals path but not vectors/derived artifacts; CONFIRMED in audit).
- Restore drill cadence and acceptance criteria.

## 6. Worker topology

### 6.1 Current CONFIRMED baseline

- API starts in-process; no separate CKB worker (`backend/app/main.py`, `scripts/start.ps1`).
- Case Evidence worker is a separate process entrypoint with polling/lease/heartbeat/requeue (`backend/app/services/case_evidence_worker.py`).
- In-process jobs registry is not multi-process safe (`backend/app/services/jobs.py:13-19`, `116-119`, `backend/app/services/job_recovery.py:68-77`).
- Systemd examples run one API process per profile/port (`deploy/courtdraft-backend.service`, `deploy/courtdraft-civil.service`, `deploy/courtdraft-criminal.service`).

### 6.2 CKB target options (HYPOTHESIS)

| Option | Description | Pros | Cons / risks | Recommendation |
|---|---|---|---|---|
| A. In-process background task | Build inside API process | Simple dev | Loses jobs on restart; conflicts with request lifecycle; poor observability; unsafe for long builds | Dev-only spike, not for shadow |
| B. Separate build worker process | Dedicated `python -m app.services.ckb_build_worker` | Matches existing evidence worker pattern; lease/heartbeat/retry; restart-safe | Needs scripts/systemd/health/logging | **Preferred** |
| C. Separate query service | Dedicated read-only query/preview process | Isolation/scaling | Premature for single-user; extra auth/scope complexity | Defer |

### 6.3 Disk / locks / OS notes

- **Windows (dev, CONFIRMED):** start/stop scripts manage PID/port; logs in files; no service manager (`scripts/start.ps1`, `scripts/stop.ps1`).
- **Linux (deploy example, CONFIRMED):** systemd `simple` services, `KillSignal=SIGINT`, `TimeoutStopSec=30`.
- **Locks (HYPOTHESIS):** use DB lease/lock as source of truth; optional filesystem lock only under same-case staging dir. No reliance on in-memory lock for multi-process.
- **Atomic rename (HYPOTHESIS):** CURRENT pointer rename must be same-volume; staging and snapshots must be on same filesystem.
- **SQLite (CONFIRMED risk):** single-writer behavior; avoid concurrent build writers. Worker count >1 not supported for case evidence; same caution for CKB.
- **PostgreSQL (HYPOTHESIS):** supports row locks better, but publish still needs idempotency key and unique-current constraint.
- **Paths:** use ASCII-safe absolute paths in automation; avoid secrets in env/CLI output.

## 7. Health / diagnostics

### 7.1 Existing checks (CONFIRMED)

```powershell
# DRAFT CMD (existing)
.\scripts\health.ps1
# or direct:
# Invoke JSON: GET http://127.0.0.1:8000/api/health
# Readiness:    GET http://127.0.0.1:8000/api/ready
# Info:         GET http://127.0.0.1:8000/api/info
```

Health/ready semantics (CONFIRMED): `GET /api/health` returns 200 with component states; `GET /api/ready` returns 503 on not-ready/schema drift (`backend/app/api/routes/system.py:29-72`, `backend/app/services/health_service.py`).

### 7.2 Target CKB metrics/logs (HYPOTHESIS)

Metrics (IDs/counts only):
- `ckb_build_runs_total{status,mode}`
- `ckb_build_duration_seconds`
- `ckb_build_last_success_timestamp{case_id}` (careful with cardinality; prefer aggregate)
- `ckb_publish_total{status}`
- `ckb_current_pointer_mismatch_total`
- `ckb_checksum_mismatch_total`
- `ckb_stale_lease_requeue_total`
- `ckb_query_requests_total{mode,result}` (if preview enabled)
- `ckb_snapshot_verify_failures_total`

Logs (PII-safe): `timestamp`, `level`, `service`, `case_id`, `wiki_build_id`, `wiki_version_id`, `run_id`, `mode`, `status`, `error_code`, `duration_ms`, `counts`, `checksums`, `correlation_id`. **Never log:** document text, quotes, PII, prompts with raw evidence, auth secrets.

### 7.3 Smoke commands (DRAFT CMD)

```powershell
# DRAFT CMD — existing safe checks
.\scripts\health.ps1
cd D:\courtdraft-ai-t1079\backend
.\.venv\Scripts\python.exe -m pytest -q tests\test_health.py
.\.venv\Scripts\python.exe .\scripts\migration_smoke.py
```

```powershell
# DRAFT CMD — future CKB smoke (UNKNOWN commands/endpoints)
# .\.venv\Scripts\python.exe -m pytest -q tests\test_ckb_storage*.py tests\test_ckb_pipeline*.py
# .\.venv\Scripts\python.exe .\scripts\ckb_build_smoke.py --case-id <CASE_ID> --mode build_only
# .\.venv\Scripts\python.exe .\scripts\ckb_verify_snapshot.py --case-id <CASE_ID> --wiki-version-id <ID>
```

## 8. Rollback / disable procedure

### 8.1 Disable CKB (HYPOTHESIS, preferred first response)

1. Set `CASE_KNOWLEDGE_WIKI_ENABLED=false` and `CASE_KNOWLEDGE_WIKI_MODE=off` in env (names are DRAFT; actual names must follow config convention).
2. Stop CKB build worker process/service.
3. Keep API running; CKB routes must be not mounted / fail-closed (P0-F).
4. Verify `/api/health` and core case/document flows.
5. Do not delete snapshots/manifests/audit records during disable.

```powershell
# DRAFT CMD — stop app (current scripts stop API/frontend only)
.\scripts\stop.ps1
# edit .env: disable CKB flags (manual)
.\scripts\start.ps1
.\scripts\health.ps1
```

```bash
# DRAFT CMD — Linux/systemd target
# sudo systemctl stop courtdraft-ckb-build.service
# sudo systemctl disable courtdraft-ckb-build.service
# edit /etc/... env, then restart API
# sudo systemctl restart courtdraft-backend.service
# curl -fsS http://127.0.0.1:8000/api/ready
```

### 8.2 Rollback CURRENT pointer (HYPOTHESIS)

Use only when published snapshot is bad but previous published snapshot is verified.

1. Freeze CKB reads for case.
2. Identify previous known-good `wiki_version_id` from DB.
3. Verify previous snapshot checksums.
4. In controlled DB tx + atomic FS repoint: set previous as current, mark bad version rolled_back/superseded.
5. Reconcile and audit.
6. Re-enable reads.

**No manual file-only rollback** without DB reconciliation.

### 8.3 Migration rollback caution

- Existing migration smoke covers SQLite upgrade head/current/check/downgrade base (`scripts/migration_smoke.py`).
- Postgres smoke is read-only by default; `--upgrade` is gated and only for empty isolated test DB (`scripts/postgres_smoke.py`).
- **Caution (HYPOTHESIS):** CKB downgrade may be destructive for new tables/snapshots; do not run `downgrade base` on production/shared DB.
- Preferred rollback for bad CKB release: disable flag + stop worker + keep data + restore from backup/snapshot; schema downgrade only by explicit reviewed migration plan.

## 9. Open gaps and D-013 decisions

### 9.1 Open operational gaps (blocking/important)

| Gap | Impact | Status |
|---|---|---|
| No CKB code/migrations/routes/workers/flags | Runbook cannot be executed as-is | CONFIRMED |
| No backup/restore scripts | Data loss risk on incident | CONFIRMED |
| No log rotation/centralized logging | Disk/log noise risk | CONFIRMED |
| No CKB CURRENT pointer/checksum verifier implementation | Stale CURRENT/checksum mismatch undetectable automatically | CONFIRMED |
| Case delete does not clean Qdrant/derived artifacts | Orphans/privacy/retention risk | CONFIRMED |
| No case-scope authz for CKB-like routes by default | Data exposure risk | CONFIRMED/BLOCKED by D-011, D-014 |
| No retention/RPO/RTO owner decision | Unclear restore expectations | UNKNOWN |
| No restore drill evidence | Backups may be unusable | UNKNOWN |
| Docker compose references missing Dockerfiles | Compose deploy path unreliable | CONFIRMED in audit |
| Schema drift hint hardcoded in DB bootstrap | Misleading ops signal | CONFIRMED |

### 9.2 D-013 (owner decision required)

**Question:** allow production-like shadow ops for CKB?

| Option | Meaning | Preconditions | Recommendation |
|---|---|---|---|
| D-013A: NO (default now) | Only local/dev BUILD_ONLY; no long-running shadow ops | GATE 3 code closure for local only | **Safe default** until evidence exists |
| D-013B: LIMITED SHADOW | Single-user/internal shadow with manual start/stop, no production draft wiring | P0-A..P0-G closed, D-011 resolved, backups/restore drill, runbook tested, PII-safe logs, rollback tested | Possible next step |
| D-013C: PRODUCTION-LIKE SHADOW | Scheduled/always-on shadow workers, monitored, near-prod ops | D-013B + retention/RPO/RTO, alerting, on-call, auth hardening, incident drills, explicit owner sign-off | BLOCKED now |

**D-013 decision record template (DRAFT):**

```text
Decision: D-013A | D-013B | D-013C
Date:
Owner:
Scope (host/case set/data class):
Allowed modes:
Worker topology:
Backup RPO/RTO:
Restore drill date:
Rollback owner:
Review date:
```

## 10. What must be implemented before GATE 4 / GATE 7

> Gate numbers are not defined in repo docs (`CKB_OPERATIONS_AUDIT.md` notes no GATE 4/7 definitions found). The mapping below is a **HYPOTHESIS** for planning.

### 10.1 Before GATE 4 (candidate: safe build/indexing readiness)

- CKB schema/migrations (P0-A/C) + DB-only build pipeline in `BUILD_ONLY`.
- Feature flags default OFF; no ACTIVE; no production wiring (P0-F).
- Separate CKB build worker entrypoint with lease/heartbeat/requeue/idempotency.
- Canonical text/version SSOT and anchor verifier (P0-A/P0-B).
- PII-safe structured logs and basic status command/endpoint (internal only).
- Runbook commands validated on dev (Windows) for start/stop/status/requeue.
- Minimal smoke tests: build happy path, partial failure resume, stale lease requeue, checksum mismatch fail-closed.
- Case-scope guard on any new internal endpoint (P0-E).

### 10.2 Before GATE 7 (candidate: backup/restore/recovery readiness)

- Documented and tested backup/restore for DB + originals + CKB snapshots + audit + config metadata.
- Restore drill with recorded RPO/RTO result.
- CURRENT/manifest checksum verifier and reconciliation procedure.
- Rollback procedure tested: disable flag, rollback CURRENT, restore from backup.
- Retention policy implemented (including case delete orphan cleanup for vectors/derived artifacts).
- Log rotation and disk-usage monitoring.
- Auth/case isolation hardening for any shared exposure (D-011) or explicit single-user-only boundary.
- Incident playbook for partial build / stale CURRENT / checksum mismatch / DB-FS mismatch.
- D-013 owner decision recorded; if D-013A, production-like shadow remains forbidden.

## 11. Final operator checklist (DRAFT)

- [ ] Confirm mode is OFF/BUILD_ONLY/SHADOW/MANUAL_PREVIEW as approved; never ACTIVE.
- [ ] Confirm backup exists before migration/build/publish.
- [ ] Confirm case scope and authorization.
- [ ] Run health/readiness and migration checks.
- [ ] Run build/publish only via approved command.
- [ ] Verify checksums/CURRENT/DB consistency.
- [ ] Record IDs/status/counts only in incident notes.
- [ ] On uncertainty: fail closed, disable CKB, preserve evidence, escalate.
