# CKB GATE 3 Security Review (post-fix, independent)

Дата: 2026-12-06  
Режим: read-only code review + targeted tests/lint/type checks. Без правок кода/миграций/данных.

## Verdict

**GATE 3: CONDITIONAL PASS для BUILD_ONLY (internal, no exposure).**

Обоснование: предыдущие code-blockers P0-F/P0-G/P0-D (route guard, publish gate, rollback helper, crash-point tests) закрыты в коде и подтверждены таргетными тестами. P0-A/B/C подтверждены в BUILD_ONLY slice (canonical/versioned storage, fail-closed verifier без `text.find`, legacy mappings, case-scoped repo/query). Production wiring отсутствует.

**НЕ PASS для SHADOW/MANUAL_PREVIEW/any endpoint exposure.** Блокеры остаются: D-011 (case authz for endpoints/CLI/jobs), D-013 (ops topology/backup/restore/retention/runbook), D-014 (no shared/LAN before isolation hardening). Также остаются ops/reconciliation gaps (GATE 4/7).

## Scope / Evidence

Прочитано:
- `docs/security/CKB_SECURITY_REVIEW.md` (previous NO-GO)
- `docs/architecture/CKB_GATE2_DECISION.md`
- `docs/architecture/CASE_KNOWLEDGE_WIKI_ARCHITECTURE.md`
- `docs/architecture/CASE_KNOWLEDGE_DATA_CONTRACT.md`
- `backend/app/services/ckb/*`
- `backend/app/api/routes/case_knowledge.py`
- `backend/app/config.py`
- `backend/app/main.py`
- `backend/app/models/ckb.py`
- `backend/app/db/ckb_repository.py`
- `backend/alembic/versions/20261206_1200_c0b000000001_ckb_storage.py`
- `backend/tests/test_ckb_*.py`

## Previous Findings — Status

| Prev ID | Finding | Status | Evidence |
|---|---|---|---|
| CKB-SEC-001 | No case isolation/authz on CKB endpoints; unsafe if mounted | **PARTIALLY CLOSED (BUILD_ONLY) / BLOCKED for exposure** | Router still has no principal/`can_access_case` (`backend/app/api/routes/case_knowledge.py:141-204`) but is deny-by-default and not mounted (`main.py` no CKB router). Data layer is case-scoped: repo methods filter by `case_id` (`backend/app/db/ckb_repository.py` case-scoped selects/`_get_case_scoped`), query service requires case_id and blocks staging/cross-case mismatch (`backend/app/services/ckb/query_service.py:52-133`). D-011 unresolved => endpoint authz not implemented by design. |
| CKB-SEC-002 | P0-F config/guard broken (`_deny_unless_explicitly_allowed` undefined, no Settings flags) | **CLOSED** | Settings has explicit flags default OFF (`backend/app/config.py:395-401`): `case_knowledge_wiki_enabled=False`, `case_knowledge_wiki_mode=CaseKnowledgeWikiMode.OFF`, enum has no ACTIVE (`config.py:96-103`). Route uses `_make_guard` dependency, rejects when not explicitly allowed or flag/mode not enabled, blocks ACTIVE (`case_knowledge.py:37-66`, `149-204`). Test `test_case_knowledge_router_factory_deny_by_default` passes. |
| CKB-SEC-003 | Publish atomicity/rollback/reconciliation incomplete; missing rollback_current_pointer | **MOSTLY CLOSED (code/tests) / PARTIAL ops** | `rollback_current_pointer()` exists and is used (`publisher.py:161-169`, `377-386`). Publisher: staging + checksum verify + atomic CURRENT rename + read-back verify + idempotent path + file lock/idempotency key (`publisher.py:245-446`). Publish candidate enforces case scope and unique current transition (`db/ckb_repository.py:260-307`), migration has unique partial index for current published (`alembic/versions/20261206_1200_c0b000000001_ckb_storage.py:245-253`). Crash-point tests pass (`test_publish_crash_points_*`, `test_publish_after_commit_reconciliation_detects_mismatch`). Remaining: filesystem lock only (not DB lock), no full reconciliation/repair tool, previous_version_id not explicitly set on publish candidate (current logic supersedes others but does not assign previous_version_id). |
| CKB-SEC-004 | Publish gate missing for unresolved questions/conflicts/non-verified anchors | **CLOSED** | `evaluate_publish_gate()` blocks open/deferred questions, unresolved contradictions, non-verified spans, truth_status != UNDETERMINED (`publisher.py:57-82`). `publish_rendered()` enforces gate by default and requires snapshot (`publisher.py:336-343`). Test `test_publish_gate_blocks_unresolved_question_and_unverified_anchor` passes. |
| CKB-SEC-005 | Router broken/unsafe contract | **CLOSED for deny-by-default / PARTIAL for future exposure** | Undefined guard removed; route handlers no longer call missing function. All endpoints behind router dependency guard and factory defaults `allow_endpoints=False` (`case_knowledge.py:141-204`). Router still not mounted. |
| CKB-SEC-006 | Generic render bypass | **UNCHANGED / NOT A CKB WIRING BUG** | `/api/documents/render` still generic (`backend/app/api/routes/core.py:86-113`) but CKB code/routes do not use it; rg shows no CKB usage. Remains a platform risk for future CKB export design. |
| CKB-SEC-007 | PII/logging posture | **ACCEPTABLE FOR BUILD_ONLY / PARTIAL** | CKB services/repo/models contain no document-text logging; publisher logs only rollback warning (`publisher.py:384`). No CKB audit events added (also no CKB endpoints mounted). Future exposure needs explicit audit schema (IDs/counts/hashes only). |
| CKB-SEC-008 | Canonicalization boundary narrower than full design | **ACCEPTABLE FOR BUILD_ONLY / PARTIAL** | Canonical builder/verifier deterministic and fail-closed (`canonical_text.py:84-141`, `source_verifier.py:41-107`). Build pipeline uses canonical hash/version and verified spans (`build_pipeline.py:287-349, 351-447`). No `text.find` in CKB services. Raw immutable source blob chain still upstream-dependent (DocumentPage text). |
| CKB-SEC-009 | Benchmark limitations | **ACCEPTABLE** | Benchmark skeleton remains fail-closed/local-fixture oriented (`scripts/ckb_benchmark.py`), tests pass. No real-metric claims. |
| CKB-SEC-010 | Injection/render safety in materializer | **CLOSED FOR CURRENT SCOPE** | Materializer sanitizes/blocks active content; wiki tests pass. No LLM extractor in current slice. |

## P0 Status (GATE 3)

| P0 | Status | Evidence / Notes |
|---|---|---|
| P0-A Persisted version/canonical text SSOT | **PASS (BUILD_ONLY slice)** | CKB version/canonical models + migration + repo upsert/read; pipeline creates/reuses versions by source/canonical hash (`models/ckb.py:101-173`, `alembic/versions/20261206_1200_c0b000000001_ckb_storage.py:27-125`, `db/ckb_repository.py:95-158`, `build_pipeline.py:287-349`). |
| P0-B Fail-closed anchor verification, no text.find fallback | **PASS** | Verifier recomputes quote/hash from canonical offsets only; mismatch/ambiguous/stale/out-of-bounds => non-verified (`source_verifier.py:41-107`). Pipeline marks verified only on verified result (`build_pipeline.py:351-447`). `rg` found no `text.find` in CKB services. Tests pass. |
| P0-C Legacy bridge mapping / no dual truth | **PASS (BUILD_ONLY slice)** | Legacy mapping model/table and repository methods present (`models/ckb.py` mapping entity, migration `ckb_legacy_mappings`). Build pipeline creates projection mappings for spans/assertions/events/mentions (`build_pipeline.py:325-347`, `595-647`, `717-739`, `791-813`, `857-879`). No writes to legacy tables in CKB services. |
| P0-D Atomic publish/CURRENT uniqueness/rollback basics | **PASS (code/test) with ops caveat** | Atomic rename + read-back verify + rollback_current_pointer + idempotent publish path + unique current DB index (`publisher.py:245-446`, `alembic ...245-253`, `db/ckb_repository.py:260-307`). Crash-point tests pass. Caveat: FS lock is local only; no reconciliation tool/startup procedure. |
| P0-E Case isolation/authz | **PASS for BUILD_ONLY no-exposure; BLOCKED for endpoint exposure (D-011)** | No mounted endpoints. Data access case-scoped (`repo`/`query_service`). No principal/case authz in route by design (D-011 unresolved). |
| P0-F Default OFF / no ACTIVE / no wiring | **PASS** | Settings default off (`config.py:395-401`), enum excludes ACTIVE (`config.py:96-103`), route deny-by-default (`case_knowledge.py:37-66`, `141-204`), no main wiring (`main.py` router includes only existing routers). |
| P0-G No auto-truth/merge/resolve/publish unsafe | **PASS (BUILD_ONLY slice)** | Truth status enum UNDETERMINED (`models/ckb.py:72-74`), pipeline sets UNDETERMINED (`build_pipeline.py:677-705`), consolidator/gap resolver create questions/conflict review (exact-key/append-only decisions) (`consolidator.py`, `gap_resolver.py`), publish gate blocks unresolved questions/conflicts/non-verified spans/invalid truth (`publisher.py:57-82`, `336-343`). |

## No-Wiring / Safety Checks

- `backend/app/main.py` has no case_knowledge import/include.
- `rg` for CKB wiring in `main.py`, `draft_service.py`, core routes, orchestrator, agents, RAG returned no matches.
- `rg` in `backend/app` shows CKB references only in CKB modules, CKB config fields, and case_knowledge router module.
- Generic `/api/documents/render` remains unrelated to CKB and not referenced by CKB.

## Remaining Blockers (must stay explicit)

- **D-011 BLOCKED:** case-scope authz/roles/audit contract for CKB endpoints/CLI/jobs before any mount or shared exposure.
- **D-013 BLOCKED:** worker topology, backup/restore, retention, RPO/RTO, reconciliation runbook.
- **D-014 BLOCKED:** no shared/LAN/non-single-user exposure before isolation hardening.
- **GATE 4/7 BLOCKED:** ops readiness/recovery not closed.
- **Minor code caveat (non-blocking for unmounted BUILD_ONLY):** publish uses filesystem lock only; `publish_wiki_version_candidate()` does not set `previous_version_id` explicitly.

## Can BUILD_ONLY / shadow-prep start?

- **BUILD_ONLY internal development/validation:** YES (conditional), with no endpoint mount, no shared/LAN, no production RAG/draft wiring, no publish reliance without ops runbook.
- **Shadow-prep (code/eval scaffolding, offline fixtures):** YES, limited.
- **Shadow runtime / manual preview exposure / shared environment:** NO (blocked by D-011/D-013/D-014).

## Commands / Results

Executed from `D:\courtdraft-ai-t1079\backend` unless noted.

1. Targeted tests (requested interpreter):
   - `& 'D:\courtdraft-ai\backend\.venv\Scripts\python.exe' -m pytest tests/test_ckb_benchmark.py tests/test_ckb_pipeline.py tests/test_ckb_pipeline_gaps.py tests/test_ckb_storage.py tests/test_ckb_wiki.py -vv`
   - Result: **27 passed in 21.48s**.

2. Ruff:
   - `& 'D:\courtdraft-ai\backend\.venv\Scripts\python.exe' -m ruff check app/services/ckb app/api/routes/case_knowledge.py app/models/ckb.py app/db/ckb_repository.py tests/test_ckb_benchmark.py tests/test_ckb_pipeline.py tests/test_ckb_pipeline_gaps.py tests/test_ckb_storage.py tests/test_ckb_wiki.py`
   - Result: **All checks passed**.

3. Mypy:
   - `& 'D:\courtdraft-ai\backend\.venv\Scripts\python.exe' -m mypy app/services/ckb app/api/routes/case_knowledge.py app/models/ckb.py app/db/ckb_repository.py`
   - Result: **Success: no issues found in 13 source files**.

4. Wiring checks:
   - `rg -n "case_knowledge|from app.services.ckb|CkbQueryService|run_ckb_build" backend/app/main.py backend/app/services/draft_service.py backend/app/api/routes/core.py backend/app/orchestrator backend/app/agents backend/app/rag` (repo root)
   - Result: **no matches**.
   - `rg -n "case_knowledge|ckb" backend/app --glob "*.py"`
   - Result: matches only inside CKB modules + config fields + case_knowledge router module.

5. Additional evidence checks:
   - `rg -n "text\.find\(|\.find\(" backend/app/services/ckb/source_verifier.py backend/app/services/ckb/canonical_text.py backend/app/services/ckb/build_pipeline.py` → no matches.
   - inspected `publish_wiki_version_candidate()` and publisher lock/gate/rollback code.

## Risks / UNKNOWN

- **UNKNOWN:** Full migration smoke on current branch DB states was not run (only CKB-targeted tests/lint/mypy/inspection). `scripts/migration_smoke.py` exists but was not executed.
- **UNKNOWN:** Concurrent multi-process publish behavior beyond local file lock (filesystem lock is not distributed/DB-enforced).
- **UNKNOWN:** Real performance on 8GB CPU-only corpus.
- **RISK:** If router is mounted without D-011 authz, case data exposure remains possible (currently mitigated by no mount + deny-by-default guard).
- **RISK:** No reconciliation tool for DB/FS pointer mismatch; read path fails closed but operator recovery is undefined.
- **RISK:** Generic `/api/documents/render` remains a future bypass footgun if reused for CKB exports.
