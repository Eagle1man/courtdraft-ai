# CKB — GATE 4 Acceptance Review (BUILD_ONLY)

Дата: 2026-12-06  
Ревьюер: SUBAGENT 51 (independent gate4 acceptance review, read-only по коду; targeted tests запущены)  
Статус: **CONDITIONAL PASS for BUILD_ONLY (internal, no exposure)**  
Scope: `build -> validate -> publish -> CURRENT/manifest/checksum -> read-only query -> rollback/reconcile` на synthetic/fixture/temp SQLite+FS evidence. **Не** production exposure, **не** SHADOW runtime, **не** A/B/C quality claim.

## 0. Основание и evidence

Прочитано (source of truth для этого review):
- `docs/testing/CKB_GATE4_PLAN.md`
- `docs/testing/CKB_GATE3_DECISION.md`
- `docs/security/CKB_GATE3_SECURITY_REVIEW.md`
- `docs/architecture/CASE_KNOWLEDGE_DATA_CONTRACT.md` (P0-A..P0-G / D-011..D-015 контекст)
- код: `backend/app/services/ckb/publisher.py`, `publish_gate_db.py`, `reconciliation.py`, `query_service.py`, `backend/app/api/routes/case_knowledge.py`, `backend/app/config.py`, `backend/app/main.py`
- тесты: `backend/tests/test_ckb_e2e.py`, `test_ckb_publish_gate_db.py`, `test_ckb_publish_concurrency.py`, `test_ckb_reconciliation.py`, `test_ckb_wiki.py`

Команды (фактически выполнены):

```powershell
cd D:\courtdraft-ai-t1079\backend
& 'D:\courtdraft-ai\backend\.venv\Scripts\python.exe' -m pytest tests/test_ckb_e2e.py tests/test_ckb_publish_gate_db.py tests/test_ckb_publish_concurrency.py tests/test_ckb_reconciliation.py tests/test_ckb_wiki.py -v
```

Результат: **43 passed in 94.90s (0:01:34)**.

No-wiring/exposure checks (фактически выполнены):

```powershell
cd D:\courtdraft-ai-t1079
rg -n "case_knowledge|ckb" backend/app/main.py backend/app/api/routes/core.py backend/app/services/draft_service.py backend/app/config.py
rg -n "create_case_knowledge_router|case_knowledge" backend/app/api/routes --glob "*.py"
rg -n "case_knowledge|CaseKnowledgeWikiMode|ACTIVE" backend/app/config.py
```

Наблюдение: упоминания CKB в app code ограничены `backend/app/config.py` (flags default OFF, enum без `ACTIVE`), `backend/app/api/routes/case_knowledge.py` (deny-by-default router factory, не смонтирован), и CKB service/repo/model/test модулями. В `main.py`, `core.py`, `draft_service.py`, `services/` (вне ckb), `agents/`, `rag/`, `orchestrator/` wiring не найден.

## 1. Вердикт

**GATE 4 verdict for BUILD_ONLY: CONDITIONAL PASS.**

Почему PASS (внутренний BUILD_ONLY контур):
- Цепочка `build -> validate/publish-gate -> publish -> CURRENT/manifest/checksum -> read-only query -> rollback/reconcile` подтверждена passing tests на synthetic fixture/temp SQLite+FS.
- Negative cases подтверждены: unresolved question/conflict, non-verified anchor, missing manifest, DB/FS mismatch, cross-case denial, missing/invalid case_id, staging access deny.
- Concurrency/integrity evidence есть на локальном уровне: same-case second publish blocked/fail-closed, DB partial unique index для одного current published, crash-point rollback leaves no ambiguous CURRENT.
- No production wiring / no endpoint exposure подтверждены static checks + config defaults + deny-by-default router.

Почему только CONDITIONAL (не full PASS / не exposure PASS):
- D-011 unresolved: endpoint/CLI/job authz для principal+case-scope не реализован; router остаётся deny-by-default и unmounted.
- D-013 unresolved: ops topology/backup/restore/retention/RPO/RTO/runbook/reconciliation drill не доказаны.
- D-014 unresolved: shared/LAN/non-single-user hardening отсутствует.
- Publish lock в `publisher.py` — локальный filesystem lock; distributed/multi-process DB lock не доказан.
- Reconciliation — detect-first библиотечная функция; operator CLI/runbook/controlled repair workflow не доказаны.
- Evidence получен только на temp SQLite/FS и synthetic data; нет migration smoke в этом review, нет full backend suite run в этом review, нет Postgres/real-case drill.

## 2. Оценка G4-1..G4-7

| Gate | Status | Evidence | Notes / limits |
|---|---|---|---|
| G4-1 Build | PASS (synthetic, scoped) | `test_ckb_e2e.py::test_e2e_build_publish_query_rollback_reconcile_happy_path` (build produces versioned snapshot/build manifest fields; build+doc+span counts asserted); `test_ckb_e2e.py::test_e2e_negative_cases...` builds bad-anchor case and observes non-verified span. Code: `build_pipeline.py` used by test; `publisher.write_staging_snapshot` verifies manifest/checksums before publish. | Не проверял реальные ingestion inputs/large corpus/perf; не запускал весь CKB build suite за пределами выбранных 5 файлов. |
| G4-2 Validate / publish gate | PASS (synthetic, scoped) | `test_ckb_publish_gate_db.py` (16 tests): clean case allowed; missing build/wiki version/case/target blocked; build/version case mismatch blocked; open/deferred question blocked; unresolved contradiction blocked; non-verified span blocked; truth_status != UNDETERMINED blocked; missing evidence links blocked; cross-case link blocked; idempotent read-only. `test_ckb_wiki.py::test_publish_gate_blocks_unresolved_question_and_unverified_anchor`. `test_ckb_e2e.py` also asserts gate blocks bad anchor. Code: `publish_gate_db.evaluate_publish_gate_db()` fail-closed; `publisher.evaluate_publish_gate()` blocks unresolved/open/deferred questions, unresolved contradictions, non-verified spans, `truth_status != UNDETERMINED`. | Два gate-слоя есть (DB gate и in-memory snapshot gate). Это усиливает fail-closed, но требует дисциплины вызова; отдельного end-to-end enforcement через единый публичный API нет (и не должен быть exposed). |
| G4-3 Publish | PASS (code+targeted tests, local FS/SQLite) | Happy path e2e: publish returns manifest sha, CURRENT exists, manifest readable, manifest/case/build/version IDs match. `test_ckb_wiki.py::test_publish_rollback_and_current_pointer` (idempotent republish). Concurrency: `test_concurrent_publish_same_case_second_blocked` (one success, one fail-closed; single CURRENT; no CURRENT.tmp; manifest readable). `test_publish_crash_points_before_rename_and_after_rename_before_commit` and concurrency crash tests. Code: staging->immutable dir, checksum verify, atomic `os.replace` CURRENT, read-back verify, rollback on post-rename failure. | FS lock local-only (`acquire_publish_lock` file lock). Нет distributed/DB lock proof. Нет operator reconciliation tool после post-commit mismatch (detect only). |
| G4-4 CURRENT / uniqueness | PASS (local evidence) | DB unique partial index tested: `test_unique_current_db_constraint_sqlite` (second current published fails with unique/constraint/integrity). E2E/reconciliation/publisher tests verify single current and CURRENT pointer match. `publisher.py` writes CURRENT atomically and read-back verifies. | Доказано на SQLite partial index + local tests. Multi-process contention beyond local file lock не доказан. |
| G4-5 Read-only query | PASS (synthetic, scoped) | E2E happy path: `query_published()` returns expected case/version/build, is_current, assertions/events/entities/contradictions/questions/source_spans counts and status fields. `test_ckb_wiki.py::test_query_service_read_only_and_cross_case_denied` confirms read-only (no new build/version rows), no staging access, missing case_id denied, cross-case version denied. `query_service.py` requires case_id, rejects staging paths, blocks non-published version, fail-closes on CURRENT/manifest DB mismatch. | Нет endpoint authz (D-011). Query service — internal code path; API exposure запрещён. |
| G4-6 Rollback | PASS (local targeted evidence) | E2E rollback after v2 publish: CURRENT restored to v1, v1 remains readable, v2 not current; DB/FS reconciliation still MATCH. `test_publish_crash_points_before_rename...` shows no CURRENT/no DB current on failure before rename and pointer rollback on failure after rename before commit. `publisher.rollback_current_pointer()` exists and is used. | Rollback сценарий доказан для publish-failure и для «superseded previous version remains published/current after rollback switch» в synthetic test. Полный operator rollback workflow/runbook/D-013 recovery drill не доказан. |
| G4-7 Reconcile | PASS (detect-first, scoped) / PARTIAL for ops readiness | `test_ckb_reconciliation.py` (9 tests): MATCH; DB_ONLY when CURRENT missing; FS_ONLY when DB current missing; CHECKSUM_MISMATCH; MISSING_MANIFEST; STALE_CURRENT; detect mode does not mutate DB/FS; repair callback not called without apply flag; repair callback runs only when explicitly enabled. E2E checks reconcile MATCH after happy path and after rollback; mismatch detected when manifest removed. Code: read-only by default, no mutation in detect mode, controlled repair only via explicit `apply_repair=True` + callback. | Нет operator CLI/command/runbook/scheduled checks/alerting. Repair callback is not an approved/operator-safe repair workflow. Поэтому detection PASS, ops-readiness PARTIAL. |

## 3. P0-D / P0-G оценка

| P0 | Status | Evidence | Decision |
|---|---|---|---|
| P0-D Atomic publish / CURRENT uniqueness / rollback basics | **PASS for BUILD_ONLY code+targeted tests; NOT PASS for production-like ops** | `publisher.py`: staging write, checksum verify, manifest verify, DB publish candidate, atomic CURRENT rename, read-back verify, rollback_current_pointer on post-rename failure, idempotency key/file lock. Tests: e2e publish+rollback, wiki crash points, concurrency same-case blocked, unique current DB constraint, post-commit mismatch detection. GATE3 security review previously marked MOSTLY CLOSED with ops caveat. | Acceptable for internal BUILD_ONLY no-exposure. Blocks promotion where D-013/distributed lock/operator recovery are required. |
| P0-G No auto-truth / no auto-merge / no auto-resolve / no unsafe publish | **PASS for BUILD_ONLY scope evidenced** | Code: `evaluate_publish_gate()` and `evaluate_publish_gate_db()` block unresolved questions/conflicts, non-verified spans, missing evidence links, invalid `truth_status != UNDETERMINED`; `query_service` is read-only and case-scoped; router build/status/query/preview are deny-by-default and side-effect constrained by design (not mounted). Tests: publish gate DB negative matrix; wiki publish gate blocked; e2e bad-anchor blocked. | No evidence of auto-publish bypass in tested CKB contour. Not a claim about product-wide business logic outside CKB. |

## 4. Blockers (must remain explicit)

| ID | Priority | Blocker | Why it blocks |
|---|---|---|---|
| D-011 | P0 | Case authz / principal+case-scope contract for any endpoint/CLI/job exposure | `case_knowledge.py` has no principal/case-access guard; router is safe only because deny-by-default and not mounted. Any exposure before D-011 is unsafe. |
| D-013 | P0 for ops/promotion | Ops topology / backup / restore / retention / RPO/RTO / runbook / reconcile drill | No proven recovery procedure for DB+FS+CURRENT+snapshots; reconciliation is detect-only library code. |
| D-014 | P0 for shared exposure | Shared/LAN/non-single-user isolation hardening | No evidence of deployment hardening; current safe posture depends on no exposure/local-only BUILD_ONLY. |

Additional non-owner blockers / gaps (P1, do not overclaim as closed):
- DB-distributed publish lock / multi-process contention proof. Current lock is local file lock (`publisher.acquire_publish_lock`).
- Operator reconciliation CLI/tooling + runbook (detect exists; controlled repair workflow not operationalized).
- Backup/restore drill evidence for CKB DB + snapshot dirs + manifests.
- Post-commit CURRENT/DB mismatch has detection but no automated/operator-approved repair path.

## 5. Что не доказано

- Не доказан PASS на Postgres / production-like DB; targeted tests запускались на temp SQLite (`sqlite+aiosqlite` fixtures).
- Не доказан multi-process / distributed publish lock; concurrency tests используют threads + local file lock.
- Не доказаны backup/restore, retention/GC, RPO/RTO, operator runbook, reconcile drill.
- Не доказан endpoint authz (D-011). Любой mount/exposure остаётся запрещённым.
- Не запускались в этом review: full backend pytest suite, `ruff`, `mypy`, `alembic` migration smoke, benchmark smoke.
- Не доказана работа на реальных кейсах/PII данных; только synthetic fixtures.
- Не доказана производительность/ресурсная пригодность на целевом корпусе.
- Не доказан автоматический repair/recovery after post-commit mismatch; есть только detect/report and explicit callback hook.

## 6. Forbidden claims (запрещено утверждать по этому review)

- Нельзя утверждать, что GATE 4 полностью PASS для production/exposed режима.
- Нельзя утверждать, что CKB можно монтировать в API/UI/CLI или включать в DraftService/RAG/orchestrator/agents.
- Нельзя утверждать SHADOW/MANUAL_PREVIEW/ACTIVE readiness.
- Нельзя утверждать A/B/C quality improvement, comparability with v15, или real-metric benchmark claims.
- Нельзя утверждать distributed publish safety / multi-process cluster safety.
- Нельзя утверждать ops readiness (backup/restore/RPO/RTO/retention/runbook) без D-013 evidence.
- Нельзя утверждать case-access security for endpoints without D-011.
- Нельзя утверждать, что synthetic temp-SQLite evidence эквивалентна production Postgres/real-case evidence.

## 7. Итог по acceptance

- **BUILD_ONLY internal contour:** CONDITIONAL PASS.
- **Any exposure / shared env / production wiring / SHADOW:** FAIL/BLOCKED (by D-011/D-013/D-014 and no-exposure policy).
- **A/B/C / quality claims:** NOT IN SCOPE / BLOCKED (D-012; no real metrics).

Evidence is sufficient to keep CKB as isolated BUILD_ONLY internal code path with tested publish/read/rollback/reconcile mechanics on synthetic data. Evidence is not sufficient to promote beyond that boundary.