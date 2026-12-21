# CKB — GATE 4 Acceptance Plan (build → validate → publish → CURRENT → read-only query → rollback/reconcile)

Дата: 2026-12-06  
Статус: **DRAFT PLAN (docs-only, not executed)**  
Автор: SUBAGENT 43  
Область: только acceptance-план для GATE 4. Код/миграции/конфиги не менялись.

## 0. Основания (прочитано)

- GATE3 decision / acceptance baseline: `docs/testing/CKB_GATE3_DECISION.md`, `docs/testing/CKB_ACCEPTANCE_PLAN.md`, `docs/testing/CKB_GATE_EVIDENCE_MATRIX.md`.
- Security/ops: `docs/security/CKB_GATE3_SECURITY_REVIEW.md`, `docs/security/CKB_SECURITY_REVIEW.md`, `docs/security/CKB_SECURITY_AUDIT.md`, `docs/operations/CKB_GATE3_OPS_REVIEW.md`.
- Архитектура/контракт: `docs/architecture/CKB_GATE2_DECISION.md`, `docs/architecture/CKB_ARCHITECTURE_REVIEW.md`, `docs/architecture/CASE_KNOWLEDGE_WIKI_ARCHITECTURE.md`, `docs/architecture/CASE_KNOWLEDGE_DATA_CONTRACT.md`.
- Design docs (наличные): `docs/design/CKB_ACCESS_CONTROL.md`, `docs/design/CKB_API_CONTRACT.md`, `docs/design/CKB_CLI.md`, `docs/design/CKB_DB_PORTABILITY.md`, `docs/design/CKB_INCREMENTAL_UPDATE_PLAN.md`, `docs/design/CKB_LEGACY_BACKFILL_PLAN.md`, `docs/design/CKB_LEGAL_INTERFACE.md`, `docs/design/CKB_OBSERVABILITY.md`, `docs/design/CKB_QUERY_RANKING.md`, `docs/design/CKB_RETENTION_POLICY.md`.
- Текущий CKB code/test surface (факт наличия): `backend/app/services/ckb/*`, `backend/app/db/ckb_repository.py`, `backend/app/models/ckb.py`, `backend/app/api/routes/case_knowledge.py`, `backend/tests/test_ckb_*.py`, `scripts/ckb_benchmark.py`, `scripts/migration_smoke.py`.

## 1. Жёсткие правила принятия (non-negotiable)

- **No self-attested PASS.** Статус PASS возможен только по независимому evidence-pack (логи команд, артефакты, manifest/checksum, DB/FS снимки, review). Самостоятельное утверждение исполнителя не является evidence.
- **No production exposure.** GATE 4 не даёт права на mount router, shared/LAN, wiring в DraftService/RAG/orchestrator/prompts/preflight/evaluator, ACTIVE mode, public CLI/API exposure.
- **No A/B/C claims.** Benchmark harness/smoke допустимы только как техническая проверка формата/детерминизма/fail-closed. Любые заявления о качестве/превосходстве RAG vs CKB vs RAG+CKB запрещены до D-012 (gold/adjudication/reproducibility owner decision).
- **Default OFF / BUILD_ONLY only.** Любой runtime-путь CKB остаётся выключенным по умолчанию и изолированным от product path.
- **Fail-closed.** Отсутствие hash/page map/anchor/case scope/CURRENT integrity/checksum/owner decision => блокировка операции, а не деградация в «успех».
- **PII-safe evidence.** В артефактах только IDs, counts, hashes, timestamps, статусы, пути в пределах storage root, exit codes. Никакого текста документов/PII/цитат/промптов.

## 2. GATE 4 цель и границы

**Цель:** доказать, что изолированный CKB BUILD_ONLY контур безопасно проходит цепочку `build -> validate -> publish -> CURRENT -> read-only query -> rollback/reconcile` на контролируемом fixture/synthetic кейсе, без влияния на product path и без exposure.

**Входит:** DB-only build/validate, staging publish, atomic CURRENT switch, read-only query по `case_id` и `wiki_version_id`/CURRENT, rollback/reconcile, crash-point evidence, idempotency, case isolation, no-exposure proof.

**Не входит:** SHADOW/MANUAL_PREVIEW runtime, shared/LAN, production wiring, A/B/C quality benchmark, auto-truth/auto-merge/auto-publish, real PII datasets, UI exposure.

## 3. Критерии приёмки (end-to-end chain)

| # | Этап | Критерий PASS (только с evidence) | Обязательные negative cases | Evidence / артефакты |
|---|---|---|---|---|
| G4-1 | Build | На synthetic/fixture case build создаёт versioned snapshot/build manifest; повторный build по тем же входам детерминирован по policy (IDs/hashes/counts согласно контракту) либо явно фиксирует разрешённые недетерминизмы. Missing input/hash/page map => fail-closed. | missing source/page map/hash; ambiguous/invalid anchor; duplicate/idempotent build key; partial input failure не маскируется success. | pytest log, build manifest JSON (IDs/counts/hashes only), DB rows snapshot (redacted), command output. |
| G4-2 | Validate | Pre-publish validation блокирует unresolved questions/conflicts, non-verified anchors, truth_status != UNDETERMINED, checksum/manifest mismatch, missing snapshot. | publish attempt with unresolved question; unresolved contradiction; non-verified span; invalid truth_status; missing/stale manifest. | test log, validation report JSON, reason codes/counts. |
| G4-3 | Publish | Publish пишет staging snapshot, проверяет checksums/manifest, выполняет атомарное переключение CURRENT, делает read-back verification. Partial publish не оставляет two-current. | checksum mismatch; rename/copy failure; crash before commit; crash after pointer switch; duplicate publish same idempotency key. | publish manifest, before/after CURRENT pointer, checksum verification output, crash-point test log. |
| G4-4 | CURRENT | Для case существует не более одного CURRENT published pointer/version. Чтение резолвит explicit `wiki_version_id` или CURRENT; при CURRENT mismatch/ambiguity — fail-closed. | two current rows (DB constraint/path); CURRENT points to missing snapshot; DB current != FS current. | DB constraint evidence, query/read result, mismatch negative test. |
| G4-5 | Read-only query | Query читает только published snapshot по `case_id` + (`wiki_version_id` или CURRENT). Ответ содержит provenance IDs/status/counts/warnings; side effects/write отсутствуют. | unknown version; missing case scope; cross-case ID substitution; attempt to read staging/mutable state; write via query path. | pytest log, JSON sample без PII, code-review checklist (no writes). |
| G4-6 | Rollback | Rollback переключает CURRENT на предыдущий валидный published snapshot; история append-only сохраняется; read-after-rollback видит rollback target. | rollback with no previous; rollback target missing/corrupt; cross-case rollback; rollback after partial publish. | before/after version IDs, rollback audit/manifest, read-back output. |
| G4-7 | Reconcile | Есть операторский reconcile/check: detect DB/FS/CURRENT/checksum mismatch и даёт fail-closed статус + безопасный next action. Auto-repair допустим только если идемпотентен и аудируем; иначе detection + runbook. | orphan staging; missing snapshot dir; checksum mismatch; stale CURRENT pointer; duplicate current candidate. | reconcile command output/report, exit code, runbook reference. |

## 4. Evidence matrix (что считать доказательством)

| Категория | Минимальный evidence | Отрицательные/краевые случаи | Статус до запуска |
|---|---|---|---|
| Unit/integration tests | Полный лог pytest для CKB suite + отдельный лог crash-point/idempotency/case-isolation. | fail-closed assertions, not-found/denied, invalid manifest, checksum mismatch. | CAN RUN NOW (локально, CPU). |
| Static no-exposure proof | `rg` по wiring (`main.py`, draft/RAG/agents/orchestrator/core routes, config flags), проверка deny-by-default router. | случайный mount, default ON, ACTIVE mode, generic render bypass reuse. | CAN RUN NOW. |
| Migration/schema smoke | `alembic upgrade head` на clean test DB + migration smoke script; проверка unique CURRENT/index/FK. | duplicate current, missing table/column/index, downgrade/upgrade hazard. | CAN RUN NOW на изолированной test DB; не на прод/общей БД. |
| Crash-point evidence | Тесты/контролируемые fault-injection точки: before rename, after rename/before commit, after commit/before verify/read-back. | two CURRENT, lost CURRENT, orphan staging, partial manifest. | AFTER 36-42 если нужны новые fault hooks; частично CAN RUN NOW если существующие тесты уже покрывают. |
| Idempotency | Повтор build/publish/query/rollback с тем же idempotency key/input; counts/rows/pointers не дублируются. | retry after timeout; repeated publish; parallel publish same case (ожидаемо lock/conflict). | PARTIAL CAN RUN NOW; parallel/DB-lock сценарий AFTER 36-42. |
| Case isolation | Тесты repo/service/API-contract уровня на cross-case read/write/query/rollback. | ID substitution A->B, missing case_id, mixed-case batch, path traversal. | CAN RUN NOW для repo/service; API-level AFTER 36-42 / BLOCKED D-011 для endpoint exposure. |
| No exposure | Доказательство отсутствия wiring/mount/runtime calls + config default OFF. | mounted router, env default true, direct service call from product path. | CAN RUN NOW static; runtime mount tests AFTER 36-42. |
| Reconciliation ops | Dry-run reconcile report + восстановление по runbook на synthetic case. | DB/FS mismatch, missing CURRENT, orphan snapshot/staging. | BLOCKED до reconcile tool/runbook (P1). |
| Backup/restore | Backup DB+CKB snapshot dir, restore в temp path, verify CURRENT/read-only query/audit chain. | missing manifest/snapshot, broken CURRENT mapping, orphan files. | BLOCKED до D-013 procedure/drill. |

## 5. Команды (план запуска; не выполнять как self-attestation PASS)

> Выполнять на изолированной dev/test среде. Любой non-zero exit = FAIL/BLOCKED для соответствующего пункта, не «warning».

### 5.1 CAN RUN NOW (локальный static + targeted tests)

```powershell
# 0) Базовая фиксация evidence-контекста (без git-команд в отчёте PASS/FAIL)
cd D:\courtdraft-ai-t1079

# 1) No-exposure / no-wiring proof
rg -n "case_knowledge|CKB_WIKI|ckb_" backend/app/main.py backend/app/config.py backend/app/services/draft_service.py backend/app/rag backend/app/agents backend/app/orchestrator backend/app/api/routes/core.py
rg -n "router\.include_router\(.*case_knowledge|case_knowledge" backend/app/main.py backend/app/api/routes

# 2) CKB-targeted tests (существующий контур)
cd D:\courtdraft-ai-t1079\backend
.\.venv\Scripts\python.exe -m pytest -q tests/test_ckb_flags.py tests/test_ckb_storage.py tests/test_ckb_pipeline.py tests/test_ckb_pipeline_gaps.py tests/test_ckb_wiki.py tests/test_ckb_adapter.py tests/test_ckb_canonical_properties.py tests/test_ckb_portability.py tests/test_ckb_markdown_sanitization.py tests/test_ckb_benchmark.py tests/test_ckb_gold_manifest.py

# 3) Static quality gates
.\.venv\Scripts\ruff.exe check app tests
.\.venv\Scripts\mypy.exe app

# 4) Benchmark skeleton smoke (NO A/B/C quality claim)
cd D:\courtdraft-ai-t1079
.\backend\.venv\Scripts\python.exe scripts\ckb_benchmark.py --help
```

### 5.2 CAN RUN NOW (изолированная test DB / FS sandbox)

```powershell
# 5) Migration smoke on isolated test DB only
cd D:\courtdraft-ai-t1079\backend
$env:DATABASE_URL="sqlite:///./.tmp_ckb_gate4.db"   # пример: использовать отдельный temp DB, не production/dev case DB
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe scripts\migration_smoke.py  # если скрипт поддерживает env; иначе зафиксировать BLOCKED/UNKNOWN

# 6) Targeted publish/query/rollback/idempotency focus
.\.venv\Scripts\python.exe -m pytest -q tests/test_ckb_storage.py -k "case_isolation or mapping or version or canonical"
.\.venv\Scripts\python.exe -m pytest -q tests/test_ckb_pipeline.py tests/test_ckb_pipeline_gaps.py -k "build or manifest or deterministic or anchor or idempotent or injection"
.\.venv\Scripts\python.exe -m pytest -q tests/test_ckb_wiki.py -k "publish or current or rollback or query or cross_case or deny or checksum or reconcile or crash"
```

### 5.3 AFTER 36-42 (нужны реализации/инструменты/контракты)

```powershell
# 7) Reconcile operator tool dry-run (ожидаемый будущий интерфейс; имя команды уточнить при реализации)
python -m app.services.ckb_diagnostics reconcile-current --case-id <case_uuid> --dry-run

# 8) Publish lock/idempotency contention check (DB-distributed lock evidence)
.\.venv\Scripts\python.exe -m pytest -q tests/test_ckb_wiki.py -k "parallel_publish or lock or idempotency"

# 9) Backup/restore drill (isolated temp restore)
# backup: DB + data/ckb/<case_id>/snapshots + manifests + audit metadata
# restore: new temp path -> verify current pointer + read-only query + checksums
python -m app.services.ckb_diagnostics verify-current --case-id <case_uuid>
python -m app.services.ckb_diagnostics verify-manifest --case-id <case_uuid> --wiki-version-id <uuid>

# 10) API contract tests only after D-011 authz design is approved and endpoints remain non-mounted by default
.\.venv\Scripts\python.exe -m pytest -q tests/test_ckb_wiki.py -k "auth or deny or case_scope"
```

## 6. P0/P1 blockers (GATE 4)

| Priority | Blocker | Почему блокирует GATE 4 | Что нужно для закрытия | Текущий статус |
|---|---|---|---|---|
| P0 | D-011 case authz / deny-by-default contract for any endpoint/CLI/job exposure | Без principal+case-scope guard нельзя безопасно поднимать query/preview/build surfaces; текущий router deny-by-default и unmounted, но не authz-complete. | Утверждённый authz contract, enforcement в каждом entrypoint, negative tests (401/403/404/no leak), audit IDs-only. | BLOCKED (owner decision + implementation/tests). |
| P0 | D-013 ops topology/backup/restore/retention/RPO/RTO/runbook | GATE 4 требует publish/reconcile evidence; без operator recovery нельзя принимать rollback/reconcile как operationally safe. | Решение по topology + backup/restore procedure + retention + reconcile runbook + restore drill evidence. | BLOCKED. |
| P0 | No production exposure / no wiring | Любой mount/wiring превращает BUILD_ONLY в рискованный product surface. | Static+runtime proof: router not mounted, flags OFF, no draft/RAG/agents/orchestrator/core render usage. | MUST HOLD (can verify static now). |
| P1 | DB-distributed publish lock / multi-process contention | Файловый lock недостаточен для multi-process/cluster; параллельный publish может стать split-brain вне одного процесса. | DB-level lock/idempotency constraint or equivalent distributed lock + contention tests. | OPEN. |
| P1 | Operator reconciliation tool + runbook | Сейчас есть fail-closed detection/checksum logic в коде/тестах, но не operator-grade repair workflow. | Команда/скрипт reconcile (dry-run/apply policy), runbook, audit-safe report, tested mismatch scenarios. | OPEN. |
| P1 | Backup/restore drill evidence for CKB DB+snapshots | Без restore drill CURRENT/snapshot/manifests могут быть невосстановимы. | Регулярный drill на temp restore: DB + `data/ckb/<case_id>/snapshots` + manifests + audit metadata; checksum/current verification. | OPEN/BLOCKED by D-013. |
| P1 | CURRENT/previous_version_id/pointer reconciliation semantics fully evidenced | Нужно доказать, что CURRENT единственный, previous link корректен, DB-authoritative recovery определён. | Migration/constraint evidence + crash-point tests + reconcile report before/after. | PARTIAL. |
| P1 | PII-safe observability/audit for CKB operations | Без metadata-only diagnostics расследование publish/rollback небезопасно. | Event schema/log fields review, redaction tests, no raw text in logs/artifacts. | PARTIAL. |

## 7. Что можно проверить сейчас / после 36-42 / BLOCKED owner decisions

### CAN RUN NOW (без изменения кода/конфига/экспозиции)

- Static no-wiring/no-exposure (`rg`, config/router inspection).
- CKB-targeted pytest suites (storage/pipeline/wiki/adapter/portability/sanitization/flags/benchmark skeleton/gold manifest/canonical properties).
- `ruff` + `mypy` для backend.
- Benchmark harness `--help` / fixture validation only (**no A/B/C claims**).
- Migration smoke на изолированной temp DB (если окружение подготовлено).
- Case-isolation negative tests на уровне repo/service.
- Publish/rollback/query deterministic checks на synthetic fixtures.

### AFTER 36-42 (когда будут готовы зависимости/инструменты из последующих подзадач)

- Reconcile operator tool (dry-run/apply) и его негативные сценарии.
- DB-distributed lock / parallel publish contention tests.
- Backup/restore drill automation и evidence pack.
- Observability event schema validation + PII redaction tests для CKB runtime events.
- Endpoint-level authz tests (только если D-011 решён; router остаётся unmounted by default).
- Performance/storage smoke на representative synthetic corpus (CPU-only budget evidence).

### BLOCKED (owner decisions / policy / environment)

- D-011: модель доступа (owner/tenant/roles/non-admin legacy cases), 403 vs 404 policy, audit scope.
- D-013: deploy topology, backup schedule/scope, RPO/RTO, restore drills, retention windows, GC/quarantine, Qdrant/index backup mode.
- D-012: gold/adjudication owner/process — блокирует любые A/B/C credibility claims (но не блокирует технический harness smoke).
- D-014: shared/LAN/non-single-user exposure запрещён до hardening.
- D-015: Markdown/derived views не становятся source of truth; auto-publish unresolved facts запрещён.
- Legal/ops acceptance of real-case evidence pack (PII) — вне локального synthetic scope.

## 8. Handoff в GATE 5 / 6 / 7

### GATE 5 (Security / Isolation / Injection / Exposure hardening)

Передать:
- G4 evidence pack: no-wiring proof, case-isolation tests, publish/read-only query/rollback results, negative cases.
- Открытые P0: D-011, generic render bypass risk, no CKB authz on future endpoints.
- Обязательные G5 проверки: endpoint/CLI/job authz, deny-by-default, ID substitution/cross-case, path traversal, prompt injection/data-only, PII-safe logs/audit, shared/LAN block.
- Критерий входа: G4 chain PASS по независимому evidence, router still unmounted, no production wiring.

### GATE 6 (Benchmark / Evaluation credibility)

Передать:
- Только технически подтверждённый CKB build/publish/query/rollback contour (G4 PASS) и fixture-safe benchmark harness smoke.
- Явный запрет: no A/B/C claims, no v15 comparability claims, no real-metric claims без frozen manifest + adjudication.
- Обязательные G6 входы: D-012 owner decision, frozen PII-safe manifest, provider outputs/raw artifacts, fixed denominators/formulas.
- Критерий входа: G4/G5 security blockers closed for evaluation environment; reproducibility pack готов.

### GATE 7 (Ops / Pre-exposure readiness)

Передать:
- G4 rollback/reconcile evidence, G5 security sign-off, G6 benchmark protocol (без quality claims если D-012 не закрыт).
- Обязательные G7 артефакты: backup/restore drill, retention/GC policy decision (D-013), runbook, observability/alerts, CURRENT/checksum reconciliation procedure, stop conditions, owner approval log.
- Жёсткий стоп: default OFF, no ACTIVE, no production wiring, no shared/LAN, no auto-publish unresolved facts.
- Критерий входа: independent evidence for recovery + access control + no-exposure; owner decisions D-011/D-013/D-014 закрыты.

## 9. UNKNOWN / gaps (не закрывать догадками)

- UNKNOWN: фактический результат команд из раздела 5 в текущем окружении (не запускались в этом docs-only задании).
- UNKNOWN: есть ли уже DB-distributed lock/idempotency enforcement на уровне publish path, достаточный для multi-process contention (в ops review отмечен риск file-lock only).
- UNKNOWN: есть ли операторский reconcile tool/CLI в текущем коде или только detection/fail-closed в publisher/tests.
- UNKNOWN: поддерживает ли `scripts/migration_smoke.py` изолированный `DATABASE_URL`/temp DB без побочных эффектов.
- UNKNOWN: финальные owner decisions D-011/D-012/D-013/D-014/D-015; без них часть G4/G5/G6/G7 остаётся BLOCKED.
- UNKNOWN: фактическая полнота crash-point coverage для publish/reconcile (нужно сверить по тестам при выполнении, не по названию файлов).
- UNKNOWN: требования к legal/export/hold процессу для реальных данных; в GATE 4 допускаются только synthetic/fixture cases.

## 10. Формат итогового evidence-pack для GATE 4 (когда будет выполнение)

Пакет должен лежать в изолированном каталоге артефактов (без PII), например `artifacts/ckb/gate4/`:

- `summary.json` — дата/время, commit SHA, operator, environment (local CPU), commands, exit codes, PASS/FAIL/BLOCKED/NOT RUN по G4-1..G4-7.
- `pytest-*.txt`, `ruff.txt`, `mypy.txt`, `rg-no-wiring.txt`.
- `migration-smoke.txt` (isolated temp DB).
- `publish-manifest.json`, `current-pointer-before-after.json`, `checksum-verify.txt`.
- `rollback-evidence.json`, `reconcile-report.json`.
- `negative-cases.md` — кейс, ожидаемое поведение, фактический результат, ссылка на лог.
- `decision-log.md` — ссылки на owner decisions; при отсутствии решения статус BLOCKED.

Итоговый GATE 4 статус может быть только: **PASS / FAIL / PARTIAL / BLOCKED / NOT RUN** с доказательствами; self-attested PASS запрещён.
