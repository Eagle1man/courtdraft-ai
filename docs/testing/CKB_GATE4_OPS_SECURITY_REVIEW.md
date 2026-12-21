# CKB GATE 4 — Independent Ops/Security Review (BUILD_ONLY)

Дата: 2026-12-06  
Роль: SUBAGENT 52 (independent GATE 4 ops/security review)  
Режим: read-only code review + targeted tests. Код/конфиги/миграции не менялись.  
Область: D-011 exposure, case isolation, PII/logging/observability, offline/no egress, backup/restore safety, health/reconciliation fail-closed, budget semantics, remaining ops blockers.

## 1) Вердикт

**Вердикт: CONDITIONAL PASS для BUILD_ONLY (internal, no exposure).**  
**Вердикт для shared/LAN / endpoint exposure / SHADOW-MANUAL_PREVIEW runtime / production wiring / ACTIVE: FAIL / BLOCKED.**

Основание: CKB router не смонтирован, deny-by-default/flag gate присутствует, CKB service/repo/query пути case-scoped и fail-closed на ключевых negative cases; offline/PII/backup-restore safety подтверждены таргетными тестами. Но authz D-011 не реализован в endpoint/CLI/job контуре, CKB access policy не подключена, budget enforcement не интегрирован в build/query/publish runtime path, а ops recovery (reconcile tool/runbook/backup-restore drill/retention/RPO-RTO/topology D-013) не закрыты.

## 2) Evidence (прочитано)

Планы/ревью:
- `docs/testing/CKB_GATE4_PLAN.md`
- `docs/security/CKB_GATE3_SECURITY_REVIEW.md`
- `docs/operations/CKB_GATE3_OPS_REVIEW.md`
- `docs/design/CKB_ACCESS_CONTROL.md`
- `docs/design/CKB_OBSERVABILITY.md`
- `docs/design/CKB_RETENTION_POLICY.md`

Код:
- `backend/app/api/routes/case_knowledge.py`
- `backend/app/main.py` (проверка wiring/mount)
- `backend/app/config.py` (флаги CKB default OFF)
- `backend/app/auth/access.py`
- `backend/app/services/ckb/access.py`
- `backend/app/services/ckb/query_service.py`
- `backend/app/services/ckb/publisher.py`
- `backend/app/services/ckb/build_pipeline.py`
- `backend/app/services/ckb/evidencepack_adapter.py`
- `backend/app/services/ckb/observability.py`
- `backend/app/services/ckb/health.py`
- `backend/app/services/ckb/budget.py`
- `backend/app/db/ckb_repository.py`
- `backend/app/schemas/health.py` (только схема health response)
- `scripts/ckb_backup.py`
- `scripts/ckb_restore.py`

Тесты (прочитаны/запущены):
- `backend/tests/test_ckb_security.py`
- `backend/tests/test_ckb_access.py`
- `backend/tests/test_ckb_offline.py`
- `backend/tests/test_ckb_backup_restore.py`
- `backend/tests/test_ckb_health.py`

## 3) Проверка по пунктам

### 3.1 D-011 exposure: router not mounted, deny-by-default, access policy not wired, shared/LAN blocked

**Статус: PASS (no exposure) / FAIL (D-011 authz readiness) / BLOCKED (any mount or shared/LAN).**

Факты:
- `backend/app/main.py` не импортирует и не включает CKB router; `rg` по `case_knowledge|ckb|create_case_knowledge_router` в `main.py` и API router-модулях не дал совпадений.
- `create_case_knowledge_router()` в `backend/app/api/routes/case_knowledge.py` по умолчанию `allow_endpoints=False`, вешает guard dependency на router. Guard возвращает 403 с `CKB_ENDPOINTS_DISABLED_DETAIL` если `allow_endpoints` не разрешён явно; при `allow_endpoints=True` всё равно требует `_is_ckb_enabled()` и запрещает `mode == "active"`.
- Флаги CKB в `backend/app/config.py` default OFF: `case_knowledge_wiki_enabled=False`, `case_knowledge_wiki_mode=CaseKnowledgeWikiMode.OFF`, enum не содержит `ACTIVE`.
- `build` endpoint внутри router дополнительно жёстко возвращает 403 (`post_ckb_build`).
- `app/auth/access.py` содержит базовый `can_access_case()`, но он не подключён к CKB route/query/CLI/jobs; semantics legacy `owner_id is None` = deny for non-admin in local mode, off-mode allow.
- `app/services/ckb/access.py` содержит deny-by-default policy/adapter (`require_case_access`, `make_ckb_case_access_guard`, 404 на case denial для non-owner, shared exposure forbidden в AUTH_MODE=off), но **не wired** в router/endpoints/services/jobs/CLI.
- CKB router handlers (`status/query/preview`) не принимают principal и не вызывают auth/case access guard.

Вывод: текущая безопасная позиция держится на "not mounted + deny-by-default + default OFF". Это не эквивалент готовности к exposure. Любой mount до D-011 создаёт IDOR/case-scope риск.

### 3.2 Case isolation and cross-case denial in services/query/adapter

**Статус: PASS (repo/service/query/adapter negative cases) / PARTIAL (endpoint-level authz absent, but endpoints not exposed).**

Факты:
- `CkbRepository` case-scoped: `_get_case_scoped()` фильтрует по `id`+`case_id`; `_require_same_case()` проверяет принадлежность связанных объектов case; publish/status/list/get методы фильтруют по `case_id`.
- `CkbQueryService._require_case_id()` fail-closed на missing/invalid case_id. `get_published_snapshot()` резолвит только current published для case или конкретную `wiki_version_id` в пределах case; non-published version -> access denied; manifest/current mismatch -> `CkbPublishError` (fail closed). Staging path (`.staging/`) запрещён.
- `CkbQueryService.query_published()` читает только через repo case-scoped lists/gets и возвращает IDs/statuses/counts/provenance refs; нет write операций.
- `EvidencePackShadowAdapter` (shadow, no production wiring) fail-closed: missing case_id, case mismatch в payload, missing/unverified spans, cross-case span IDs (`CkbShadowCaseScopeError`/`CkbShadowDataError`).
- Тест `test_ckb_query_rejects_cross_case_and_missing_case_id` подтверждает: query case A не возвращает case B; missing case_id rejected.
- Тест `test_evidencepack_adapter_fail_closed_on_case_scope_and_unverified_anchors` подтверждает cross-case payload и unverified anchor fail-closed.

Ограничение: endpoint-level principal/case authz не реализован (D-011). Защита сейчас opирается на no-mount + repo/service case_id scoping.

### 3.3 PII/logging/observability redaction; offline/no egress

**Статус: PASS (CKB-scope static/import/offline tests) / PARTIAL (operational observability/audit wiring incomplete).**

Факты:
- `test_ckb_offline.py` явно ограничивает scope CKB-owned файлами (`app/services/ckb/*`, CKB route/repo/model, CKB scripts). Проверяет AST forbidden imports, forbidden text tokens, compile scripts, no cloud LLM/OpenAI/ALLOW_CLOUD_LLM dependency markers, и импорт CKB modules при заблокированном socket. Результат: PASS.
- `publisher.py` логирует только `logger.warning("CURRENT rollback failed: %s", rollback_exc)` (без document text/PII payload). Прямых print/logging raw document text в CKB services не найдено проверкой теста `test_logs_do_not_emit_raw_document_text_on_denied_access`.
- `observability.py` fail-closed allowlist envelope: запрещает unknown/forbidden keys (text/quote/prompt/content/query/name/email/phone/address/inn/snils/passport/traceback/etc.), ограничивает scalar/string sizes, проверяет timestamp/types; ledger append-only hash chain. Но observability не wired в pipeline/publisher/query runtime (нет evidence эмиссии событий в прод-пути; модуль есть).
- `health.py` возвращает IDs/status/counts/hashes/relative paths/error classes; явный комментарий о no raw text/PII. Diagnostic probe создаёт/удаляет только `.health-write-probe` в CKB storage root (diagnostic-only side effect, без PII).
- Backup/restore manifests содержат только относительные пути, hashes, sizes, timestamps, component metadata; тест проверяет отсутствие text/quote/prompt/secret в manifest.

Ограничение: нет CKB-specific audit event wiring/PII redaction tests для реальных build/publish/query runtime events (observability module не интегрирован). Это operational gap, не evidence текущей утечки.

### 3.4 Backup/restore dry-run safety, path traversal, no destructive default

**Статус: PASS (local draft script safety) / BLOCKED (D-013 production-like backup/restore/RPO/RTO not solved).**

Факты (`scripts/ckb_backup.py`, `scripts/ckb_restore.py`):
- Backup: dry-run опция; пишет только в новый/пустой out dir (`out_dir exists and is not empty -> BackupError`); использует SQLite backup API (`mode=ro`, `sqlite backup`, WAL-safe note); проверяет case_id на traversal; копирует только DB/CKB snapshots/audit JSONL metadata copy; manifest содержит hashes/sizes/relative paths/timestamps; не удаляет/не перезаписывает source.
- Restore: default dry-run (`--apply` required for writes); verify manifest/checksums before apply; rejects absolute/drive/traversal paths, duplicate manifest paths, missing files, size/checksum mismatch; rejects target==backup, target inside backup, backup inside target; refuses non-empty/current-like target without `--confirm-overwrite`; post-copy checksum verification; no DB migrations/network actions.
- `test_ckb_backup_restore.py`: 8 passed (backup manifest/checksums no-PII, dry-run no side effects, restore dry-run default, path traversal reject, missing file/checksum mismatch, non-empty target without confirm, isolated apply).

Ограничение: это local draft only. D-013 остаётся BLOCKED: нет production-like расписания, restore drills, RPO/RTO, topology-aware процедуры, runbook.

### 3.5 Health/reconciliation fail-closed

**Статус: PARTIAL PASS (fail-closed checks present) / BLOCKED (operator reconcile/repair workflow).**

Факты:
- `ckb/health.py` feature-gated: при CKB disabled возвращает `disabled` и не делает DB/storage probes. При enabled проверяет config, case-scope invariant (`missing case_id` rejected), storage writability, disk, ledger dir writable, DB schema, last publish/run, CURRENT pointer + manifest + checksum + DB current match, read-only probe (table counts unchanged).
- CURRENT/manifest check fail-closed: missing CURRENT when DB has current -> FAIL; empty pointer -> FAIL; manifest read/verify error -> FAIL; manifest version/build mismatch vs DB -> FAIL; pointer mismatch vs expected snapshot path -> FAIL.
- Query service fail-closed на missing case_id, non-published version, staging path, DB/manifest CURRENT mismatch.
- Publisher read-back verify after CURRENT switch; on failure tries pointer rollback and raises `CkbPublishError`.
- `test_ckb_health.py`: 5 passed (disabled gate, missing schema FAIL, missing CURRENT+DB current mismatch FAIL, valid manifest OK, read-only query no side effects).

Ограничение: нет операторской reconcile/repair команды/runbook (только detection/fail-closed checks). Авто-repair не заявляется.

### 3.6 Budget enforcement semantics PARTIAL/FAILED

**Статус: PARTIAL (module semantics defined) / FAIL for runtime enforcement integration.**

Факты:
- `budget.py` определяет machine-readable semantics: `BudgetKind`, `ExhaustionSeverity` (`soft|hard`), `BudgetOutcome` (`PARTIAL|FAILED`), `BudgetExhausted` carries kind/limit/actual/stage/severity/outcome/hard; `CkbBudget.consume/check` fail-before-mutate; supports global/stage limits and soft/hard kinds.
- По коду CKB сервисов фактическое использование: `rg` нашёл budget только в `budget.py` и `evidencepack_adapter.py` (`context_budget: int` field in shadow adapter pack). В `build_pipeline.py`, `query_service.py`, `publisher.py` enforcement вызовов нет.
- Следствие: семантика PARTIAL/FAILED определена в helper-модуле, но **не enforced** в реальном build/query/publish path. Превышение лимитов не может быть гарантированно переведено в PARTIAL/FAILED состоянием runtime pipeline (кроме будущей интеграции).

Риск: ops/perf acceptance не может опираться на budget enforcement как на действующий gate.

### 3.7 Remaining ops blockers: DB-distributed lock, operator runbook/repair, retention/RPO/RTO, worker topology D-013

**Статус: BLOCKED / OPEN.**

Факты:
- **DB-distributed lock / multi-process contention:** publisher использует файловый lock `.publish.lock` в case root + idempotency key (`acquire_publish_lock`/`release_publish_lock`). Это не DB-distributed lock; multi-process/cluster split-brain риск остаётся (также отмечено в GATE3 reviews).
- **Reconciliation tool + runbook:** есть fail-closed detection (`health`, publisher read-back/manifest verify, query mismatch), но нет операторского repair workflow/CLI runbook для safe reconcile/restore. D-013/ops gap.
- **Backup/restore drill / RPO/RTO / retention:** scripts local draft only; `docs/design/CKB_RETENTION_POLICY.md` фиксирует D-013 как owner decision, default O0 (no RPO/RTO promises), GC/retention/restore drill не реализованы.
- **Worker topology D-013:** `run_ckb_build()` — library function, без worker/queue/CLI contract/wiring; нет production-like job topology.
- **Exposure blockers:** D-011 (authz contract), D-014 (no shared/LAN/non-single-user), D-013 (ops topology/backup/restore/retention) остаются owner-decision blocked.

## 4) Targeted tests (exact results)

Команда (запущена из `D:\courtdraft-ai-t1079\backend`):

```powershell
& 'D:\courtdraft-ai\backend\.venv\Scripts\python.exe' -m pytest tests/test_ckb_security.py tests/test_ckb_access.py tests/test_ckb_offline.py tests/test_ckb_backup_restore.py tests/test_ckb_health.py -q --tb=no
```

Результат:
- Exit code: `0`
- Коллекция (`--collect-only -q`): `54 tests` (`test_ckb_access.py: 21`, `test_ckb_backup_restore.py: 8`, `test_ckb_health.py: 5`, `test_ckb_offline.py: 6`, `test_ckb_security.py: 14`)
- Прогон (`-q --tb=no`): строка прогресса `......s...............................................` + `[100%]` (итоговой summary-строки pytest не вывел; по символам прогона и коду выхода: **53 passed, 1 skipped, 0 failed**).

Примечание по evidence: summary-строка pytest не была отображена в захваченном выводе, поэтому точный разбор подтверждён комбинацией exit code 0 + collect-only 54 + progress line с одним `s`.

## 5) Blockers / risks (explicit)

### P0 blockers (для любого exposure/runtime за пределами isolated BUILD_ONLY)
- **D-011 BLOCKED:** нет endpoint/CLI/job authz contract + enforcement + negative tests; CKB access policy не wired; router handlers не проверяют principal/case access.
- **D-013 BLOCKED:** нет production-like backup/restore drill, retention windows, RPO/RTO, worker topology, operator reconcile/runbook.
- **D-014 BLOCKED:** shared/LAN/non-single-user exposure запрещён; `AUTH_MODE=off` safe only for local single-user.
- **No-wiring invariant required:** router not mounted / no draft/RAG/agents/orchestrator/core wiring / default OFF must hold.

### P1 ops/security gaps
- **Budget enforcement not integrated:** `BudgetExhausted`/PARTIAL/FAILED semantics exist in module but not enforced by build/query/publish paths.
- **File lock only:** publish lock is local FS lock, not DB-distributed lock; multi-process contention unresolved.
- **No operator reconcile/repair tool:** only fail-closed detection exists.
- **Observability not wired:** allowlisted CKB event ledger exists but runtime emission/audit integration is incomplete.
- **Legacy auth gap outside CKB:** `app/auth/access.py` exists but is not generally used by routes (per prior reviews); not a CKB mount bug, but relevant if CKB is mounted into existing app patterns.

## 6) Final decision for GATE 4 scope (ops/security review)

- **BUILD_ONLY internal/local (no mount, no shared/LAN, no prod wiring, no runtime promises): CONDITIONAL PASS.**
- **Any endpoint exposure / SHADOW / MANUAL_PREVIEW runtime / shared environment / ACTIVE / production-like ops claims: FAIL/BLOCKED.**

Не завышать статус: self-attested PASS отсутствует; этот review подтверждает только code/static/test evidence в пределах указанных CKB-scope проверок и таргетных тестов.