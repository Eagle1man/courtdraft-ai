# CKB GATE 3 — Evidence (independent, read-only)

Date: 2026-12-06  
Scope: independent acceptance evidence for GATE 3 (code-closure P0-A..P0-G) per `CKB_GATE2_DECISION.md`.  
Mode: read-only. No product code changed. No git writes. No network.

## 1) Sources reviewed

- `docs/architecture/CKB_GATE2_DECISION.md` (GATE2 = PASS design; code-closure is GATE3)
- `docs/testing/CKB_GATE_EVIDENCE_MATRIX.md` (SUBAGENT 28 read-only matrix; no runs)
- `docs/testing/CKB_ACCEPTANCE_PLAN.md` (SUBAGENT 21 plan; no execution claims)
- `docs/security/CKB_GATE3_SECURITY_REVIEW.md` (post-fix independent review; CONDITIONAL PASS for BUILD_ONLY, NO exposure)
- Current CKB code/tests (read-only inspection): `backend/app/models/ckb.py`, `backend/app/db/ckb_repository.py`, `backend/app/services/ckb/*`, `backend/app/api/routes/case_knowledge.py`, `backend/app/config.py`, `backend/app/main.py`, `backend/alembic/versions/20261206_1200_c0b000000001_ckb_storage.py`, `backend/tests/test_ckb_*.py`, `scripts/ckb_benchmark.py`, `scripts/migration_smoke.py`.

## 2) Executed commands (exact) and results

Working dir for backend commands: `D:\courtdraft-ai-t1079\backend` (unless noted).  
Interpreter: `D:\courtdraft-ai\backend\.venv\Scripts\python.exe` (as requested).

| # | Command | Result | Evidence / notes |
|---|---|---|---|
| C1 | `git status --short` (repo root `D:\courtdraft-ai-t1079`) | **PASS (captured)** | Output: `?? docs/operations/CKB_GATE3_OPS_REVIEW.md` and `?? docs/security/CKB_GATE3_SECURITY_REVIEW.md` (untracked only; no tracked modifications shown). |
| C2 | Targeted CKB suite (requested form): `pytest tests/test_ckb_*.py -q` | **FAILED (shell glob form)** | PowerShell did not expand `tests/test_ckb_*.py` for pytest; pytest returned `ERROR: file or directory not found: tests/test_ckb_*.py`, exit code 4. |
| C2a | Targeted CKB suite (equivalent explicit files): `python -m pytest tests/test_ckb_adapter.py tests/test_ckb_benchmark.py tests/test_ckb_flags.py tests/test_ckb_gold_manifest.py tests/test_ckb_pipeline.py tests/test_ckb_pipeline_gaps.py tests/test_ckb_portability.py tests/test_ckb_storage.py tests/test_ckb_wiki.py --tb=no -q` | **FAIL (1 failed in suite run) / FLAKE SUSPECT** | Background suite run completed with: `..............................F....................................      [100%]` then `FAILED tests/test_ckb_benchmark.py::test_ckb_projection_provider_rejects_cross_case_projection` (short test summary), exit code 1. Total dots = 69 => 68 passed, 1 failed (by count). Isolated rerun of that single test passed: `tests/test_ckb_benchmark.py::test_ckb_projection_provider_rejects_cross_case_projection PASSED [100%]`, `1 passed in 2.41s`, exit 0. Conclusion: not a clean PASS; possible order-dependence/flaky test or environment sensitivity. |
| C3 | `python -m pytest -q -p no:warnings` (full backend suite) | **NOT RUN** | Not executed in this session after targeted suite flake + mypy background load + 8GB memory pressure. No full-regression evidence. |
| C4 | `python -m ruff check app tests alembic` (backend cwd) | **FAIL** | Exit code 1. Ruff reported `Found 67 errors` (tail shown: includes `F841` in `tests/test_ckb_security.py:468` unused `doc`; also earlier errors observed in `app/services/ckb/budget.py`: `UP035`, `N818`, `SIM108`, `E501` etc.). `--statistics` attempt crashed with Windows paging/memory error (`OSError: [WinError 1455]`) under concurrent load, so full categorized breakdown not captured. |
| C5 | `python -m mypy app` (backend cwd) | **PASS** | Exit 0. Output: `Success: no issues found in 418 source files`. |
| C6 | `python scripts/migration_smoke.py` (from backend cwd, wrong relative path) | **FAIL (invocation error)** | `can't open file 'D:\courtdraft-ai-t1079\backend\scripts\migration_smoke.py'` (exit 2). Invocation mistake, not migration failure. |
| C6a | `python scripts/migration_smoke.py` (repo root `D:\courtdraft-ai-t1079`) | **PASS** | Exit 0. Output included: `alembic heads` -> `c0b000000001 (head)`, `upgrade head` through `c0b000000001, ckb storage tables`, `alembic check` -> `No new upgrade operations detected`, `downgrade base` through initial schema, final `SMOKE OK: миграции применяются, graph/head консистентны, drift не обнаружен.` |
| C7 | Benchmark smoke: `python scripts/ckb_benchmark.py --manifest backend/tests/fixtures/ckb/manifest_smoke.json --mode A --rag-results backend/tests/fixtures/ckb/provider_results_smoke_rag.json --print-normalized` (repo root) | **PASS (smoke only)** | Exit 0. Produced normalized JSON with `status: ok`, candidate_ids `["doc-f:s9"]`, `errors: []`. This is harness smoke on fixture data only; not a quality/benchmark claim. |
| C8 | Production wiring check: `rg -n "case_knowledge|from app.services.ckb|CkbQueryService|run_ckb_build|CaseKnowledge" backend/app/main.py backend/app/services/draft_service.py backend/app/api/routes/core.py backend/app/orchestrator backend/app/agents backend/app/rag` | **PASS (no matches)** | No matches (exit 1 from rg = no match). No CKB wiring in main/draft_service/core routes/orchestrator/agents/rag. |
| C9 | CKB surface check: `rg -n "case_knowledge|ckb" backend/app/main.py backend/app/config.py backend/app/api/routes -g "*.py"` | **PASS with expected scope** | Matches only in `backend/app/config.py` (`case_knowledge_wiki_enabled=False`, `case_knowledge_wiki_mode=CaseKnowledgeWikiMode.OFF`) and `backend/app/api/routes/case_knowledge.py` (CKB router module). No match in `main.py`. No CKB route mounting evidence. |
| C10 | Draft/RAG/agents/orchestrator import check: `rg -n "from app.services.ckb|import ckb" backend/app/services/draft_service.py backend/app/rag backend/app/agents backend/app/orchestrator` | **PASS (no matches)** | No matches. |

## 3) P0-A..P0-G matrix (GATE 3 code-closure)

Status legend: PASS / PARTIAL / FAIL / UNKNOWN. PASS is used only where execution/evidence supports it for the stated scope.

| P0 | Status | Evidence (commands/tests/code) | Gate impact | Blockers / notes |
|---|---|---|---|---|
| P0-A Persisted `ckb_document_versions`/`ckb_canonical_texts`, migration, repository, fail-closed missing hash/page map | **PARTIAL** | Code exists: `backend/app/models/ckb.py` (version/canonical models), `backend/app/db/ckb_repository.py`, migration `backend/alembic/versions/20261206_1200_c0b000000001_ckb_storage.py`. Migration smoke (C6a) passed on clean SQLite: upgrade to head incl. `c0b000000001`, check no drift, downgrade base OK. Targeted storage tests included in C2a run (overall suite had 1 unrelated-looking benchmark failure; storage-specific pass not isolated in this report). Security review reports P0-A PASS for BUILD_ONLY slice. | Supports BUILD_ONLY GATE3 closure partially. | Not enough to claim full GATE3 PASS alone: full pytest not run; targeted suite not clean (1 failure in suite run). No explicit runtime proof shown here for every fail-closed missing hash/page-map path beyond existing tests/code review. |
| P0-B Canonical builder/page map/offset verifier, no `text.find` fallback for verified anchors, mismatch/ambiguous tests | **PARTIAL** | Code exists: `backend/app/services/ckb/canonical_text.py`, `backend/app/services/ckb/source_verifier.py`. Security review cites fail-closed verifier and no `text.find` in CKB services. Pipeline/gap tests included in C2a. | Supports BUILD_ONLY closure partially. | No dedicated rg in this run for `text.find` inside CKB services (time/budget); security review did it earlier. Full suite not run. Cannot independently mark PASS without my own grep+clean suite. |
| P0-C Bridge/mapping table, one SSOT per entity, no dual-write | **PARTIAL** | Model/migration include `CkbLegacyMapping` (per code inventory / security review). CKB services are isolated; wiring checks C8/C10 show no draft/RAG/agent/orchestrator imports. | Supports BUILD_ONLY closure partially. | No runtime dual-write test executed by me; no repository-level mapping test isolated. Mapping/backfill contract remains implementation-sensitive. |
| P0-D Publish protocol / crash-point / unique CURRENT / lock / reconciliation | **PARTIAL** | Code exists: `backend/app/services/ckb/publisher.py`, `wiki_materializer.py`, `query_service.py`; migration defines CKB tables. C2a included `test_ckb_wiki.py` but suite was not clean due one benchmark failure; wiki-specific result not isolated. Migration smoke confirms schema upgrade/downgrade path. Security review reports publish gate/rollback/crash-point tests passed in their run. | Critical for GATE3/GATE4 boundary. | This session did not produce a clean targeted-suite PASS. No reconciliation tool/runbook evidence. D-013 ops gaps remain. Cannot claim PASS. |
| P0-E Case-scope + deny-by-default guard for all CKB paths; generic render not used | **PARTIAL (BUILD_ONLY no-exposure) / FAIL for exposure readiness** | CKB route exists but not mounted (C8/C9). Config defaults OFF (`case_knowledge_wiki_enabled=False`, `case_knowledge_wiki_mode=OFF`, C9). Route module contains deny-by-default guard/factory (inspected by prior review; not behavior-tested by me end-to-end). Query/repo are case-scoped by design per security review. No CKB usage in generic render/core routes found (C8). | Safe enough only while unmounted/internal. **Not acceptable for SHADOW/MANUAL_PREVIEW/shared exposure.** | D-011 unresolved (no principal/case authz contract for endpoints/CLI/jobs). Route authz not independently exercised here. Generic `/api/documents/render` remains platform risk (unchanged), but no CKB wiring found. |
| P0-F Config default OFF, router not mounted, runtime guard | **PARTIAL** | C9 confirms config defaults OFF and mode OFF. C8/C9 confirm no `main.py` wiring. Route factory defaults deny-by-default (`allow_endpoints=False` per code inspection). | Positive for "no accidental exposure by wiring". | Runtime guard behavior not independently executed by me in this session; full suite not run. Mypy is green (C5) but does not prove runtime guard behavior. Therefore not PASS, only PARTIAL. |
| P0-G No auto-truth/auto-merge/auto-resolve; unresolved questions block publish; exact-key merge only; UNDETERMINED default | **PARTIAL** | Security review cites UNDETERMINED defaults, publish gate blocking unresolved questions/conflicts/non-verified anchors, exact-key/append-only decisions. Pipeline/wiki/gap tests were in C2a but suite was not clean overall. | Required for BUILD_ONLY safety semantics. | No clean independent test PASS in this run (suite had 1 failing test). Policy decisions D-003/D-005/D-006/D-007/D-008/D-010 remain owner-blocked for beyond-conservative behavior. |

## 4) GATE 3 decision (evidence-bound)

**GATE 3 (code-closure P0-A..P0-G): FAIL / NOT PROVEN (independent evidence).**

Reasoning (strict):
- Required by user: do not mark PASS without execution.
- Targeted CKB suite execution was **not clean**: suite run produced 1 failure (`test_ckb_projection_provider_rejects_cross_case_projection`), isolated rerun passed => flake/order-dependence risk; no clean rerun of full targeted suite captured.
- Full `pytest -q -p no:warnings` **NOT RUN**.
- `ruff check app tests alembic` **FAIL** (67 errors reported).
- `mypy app` **PASS** (exit 0, `Success: no issues found in 418 source files`).
- Migration smoke **PASS** (C6a).
- Benchmark smoke A **PASS** (fixture smoke only).
- No production wiring found in main/draft_service/rag/agents/orchestrator/core routes (C8-C10).

This is weaker than the prior security review's "CONDITIONAL PASS for BUILD_ONLY (internal, no exposure)" because this independent run did not reproduce clean green quality gates.

## 5) What is closed for BUILD_ONLY (evidence-supported)

- **Schema/migration path for CKB storage exists and migrates on clean SQLite** (C6a PASS, includes `c0b000000001 ckb storage tables`, upgrade/check/downgrade smoke OK).
- **No production wiring/mounting detected** in `main.py`, `draft_service.py`, core routes, orchestrator, agents, RAG (C8-C10 PASS).
- **CKB config flags present and default OFF** (`case_knowledge_wiki_enabled=False`, `case_knowledge_wiki_mode=OFF`) (C9 PASS).
- **Benchmark harness smoke (mode A, fixture inputs) runs** (C7 PASS). Smoke only.
- **CKB route module is isolated** (exists but not mounted; no wiring evidence).

## 6) Explicitly BLOCKED / NOT CLOSED

Blocked by owner decisions / readiness (per GATE2 decision + security/ops reviews):
- **D-011 BLOCKED**: any endpoint/CLI/job exposure requiring case authz/roles/audit contract. SHADOW/MANUAL_PREVIEW/shared exposure **NOT ALLOWED**.
- **D-013 BLOCKED**: production-like ops, worker topology, backup/restore, retention, RPO/RTO, reconciliation runbook.
- **D-014 BLOCKED**: any non-single-user/shared/LAN exposure before isolation hardening.
- **D-015 remains prohibited**: Markdown as source of truth / auto-publish unresolved facts.
- **D-012 BLOCKED for claims**: no frozen gold/adjudication manifest for credible A/B/C claims.

Not closed by this evidence run:
- Full regression suite not run.
- Ruff not green (67 errors).
- Targeted CKB suite not clean (1 failure in suite run; isolated rerun passed).

## 7) What MUST NOT be claimed

- Do **not** claim "GATE 3 PASS".
- Do **not** claim "production ready" or "safe to expose".
- Do **not** claim "A/B/C quality improvement", "CKB better than RAG", or any benchmark credibility claim.
- Do **not** claim SHADOW/MANUAL_PREVIEW readiness.
- Do **not** claim cross-case isolation is fully proven for endpoint exposure (D-011 unresolved; no mounted authz proof).
- Do **not** claim full regression/typing/lint cleanliness.

## 8) Minimal next actions to obtain real GATE 3 evidence

1. Re-run targeted CKB suite until clean and capture full summary (`N passed, 0 failed`) and confirm no flake for `test_ckb_projection_provider_rejects_cross_case_projection` (run suite 2-3 times or with random order if plugin available).
2. Run full `pytest -q -p no:warnings` and capture exit/summary.
3. Fix or triage ruff 67 errors (separate CKB-vs-baseline ownership) and rerun `ruff check app tests alembic`.
4. Mypy `app` is already green in this run (C5); keep it green after fixes.
5. Run migration smoke from repo root as standard command (already PASS once here).
6. Keep CKB unmounted/OFF; do not expose endpoints until D-011/D-013/D-014 closed.
