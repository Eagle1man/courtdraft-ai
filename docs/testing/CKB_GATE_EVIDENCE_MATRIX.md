# CKB GATE Evidence Matrix (read-only)

> **Superseded matrix.** Current document: `docs/testing/CKB_GATE3_DECISION.md`.


Дата: 2026-12-06  
Составитель: SUBAGENT 28 (read-only).  
Разрешённый артефакт: только этот файл.

## 0. Scope / источники / ограничения evidence

Проверено (read-only):
- Spec refs в репозитории: `docs/ACCEPTANCE_CHECKLIST_17.md` (§17, внешний ТЗ `writing-block (18).md`), `docs/benchmarks/BENCHMARK_PLAN.md` (§20/§21/§25, внешний ТЗ `writing-block (19).md`), `docs/DRAFT_PROMPT_EVAL_REPORT.md` (§17/P0), `docs/DRAFT_GENERATION_BENCHMARK.md` (§17). **Самих файлов spec `writing-block (18/19).md` в репозитории нет** — статус по §17/§21 ниже опирается на in-repo прокси-документы.
- GATE2 decision: `docs/architecture/CKB_GATE2_DECISION.md`.
- Synthesis: `docs/audit/CKB_AUDIT_SYNTHESIS.md`.
- Architecture/data contract: `docs/architecture/CASE_KNOWLEDGE_WIKI_ARCHITECTURE.md`, `docs/architecture/CASE_KNOWLEDGE_DATA_CONTRACT.md`, `docs/architecture/CKB_ARCHITECTURE_REVIEW.md`.
- Audit/ops/security/testing/benchmark: `docs/audit/CKB_*`, `docs/security/CKB_*`, `docs/operations/CKB_OPERATIONS_AUDIT.md`, `docs/testing/CKB_TEST_GAP_AUDIT.md`, `docs/evaluation/CKB_*`, `docs/benchmarks/BENCHMARK_PLAN.md`.
- Code/tests/fixtures/storage/benchmark (факт наличия): `backend/app/models/ckb.py`, `backend/app/db/ckb_repository.py`, `backend/app/services/ckb/*`, `backend/app/api/routes/case_knowledge.py`, `backend/alembic/versions/20261206_1200_c0b000000001_ckb_storage.py`, `backend/tests/test_ckb_*.py`, `backend/tests/fixtures/ckb/*`, `scripts/ckb_benchmark.py`.

Ограничения:
- Тесты/линтер/mypy/runtime команды **не запускались** (read-only ограничение субагента; запуск должен сделать координатор).
- PASS не выставляется без подтверждённого evidence (код/док/артефакт есть, но рабочесть не подтверждена прогоном => PARTIAL/UNKNOWN, не PASS).
- `UNKNOWN` используется где нет определения gate, нет артефакта, нет прогона или нет внешнего spec.

## 1. Матрица GATE 0–7

| Gate | Criterion | Status | Evidence (path/command) | Missing artifact / gap | Owner |
|---|---|---|---|---|---|
| GATE 0 | Baseline зафиксирован; CKB-кода нет/не затронут; ветка/тесты/линтер зафиксированы; можно начинать read-only аудит. | PARTIAL | `docs/audit/CKB_BASELINE.md` (решение PASS для перехода к аудиту). Baseline commit `ac717eb`. Факт наличия CKB-кода сейчас: `backend/app/models/ckb.py`, `backend/app/services/ckb/`, `backend/app/api/routes/case_knowledge.py`, `backend/app/db/ckb_repository.py`, `backend/alembic/versions/20261206_1200_c0b000000001_ckb_storage.py` (наблюдение 2026-12-06). | Независимое подтверждение baseline-прогонов (pytest/ruff/mypy/git status) на текущем HEAD; baseline doc фиксирует состояние на 2026-12-06, но не текущий post-implementation drift. | Coordinator / QA |
| GATE 1 | Аудит завершён: 20 отчётов, риски с `path:line`, CONFIRMED/HYPOTHESIS/UNKNOWN, blockers для GATE2, product code/data/config не менялись в рамках аудита. | PARTIAL | `docs/audit/CKB_AUDIT_SYNTHESIS.md` ("GATE 1 — PASS" по отчётам). Существуют 20+ CKB audit docs в `docs/audit/`, `docs/security/`, `docs/evaluation/`, `docs/operations/`, `docs/testing/`, `docs/architecture/CKB_ARCHITECTURE_REVIEW.md`. | Независимая проверка полноты 20 отчётов по чеклисту GATE1 + проверка `git status/diff` на момент аудита (исторически) и что synthesis не противоречит code reality сейчас. | Coordinator (review) |
| GATE 2 | Architecture freeze (design): DB SSOT, Markdown derived, mode/flags, P0-A..G amendments, data contract, publication protocol, file ownership, A/B/C protocol, no production replacement. | PARTIAL | `docs/architecture/CKB_GATE2_DECISION.md` = "GATE 2 — PASS (design), с обязательными условиями". `docs/architecture/CASE_KNOWLEDGE_WIKI_ARCHITECTURE.md`, `docs/architecture/CASE_KNOWLEDGE_DATA_CONTRACT.md`, `docs/architecture/CKB_ARCHITECTURE_REVIEW.md` (CONDITIONAL PASS). | GATE2 PASS только design-only; code-closure P0-A..G не подтверждён (см. раздел 2). Owner decisions D-004..D-013 NEEDS_OWNER, D-014/D-015 BLOCKED (`CKB_GATE2_DECISION.md`). | Architecture owner / Product+Legal+Security |
| GATE 3 | Code-closure P0 (из GATE2): P0-A..P0-G закрыты кодом/миграциями/тестами; targeted+full regression зелёные; ruff/mypy зелёные; product path не изменён при OFF. | FAIL (not closed) | Код/артефакты присутствуют: `backend/app/models/ckb.py`, `backend/app/db/ckb_repository.py`, `backend/alembic/versions/20261206_1200_c0b000000001_ckb_storage.py`, `backend/app/services/ckb/{canonical_text,source_verifier,publisher,build_pipeline,wiki_materializer,query_service,consolidator,gap_resolver}.py`, `backend/app/api/routes/case_knowledge.py`, `backend/tests/test_ckb_{storage,pipeline,pipeline_gaps,wiki,benchmark}.py`, `scripts/ckb_benchmark.py`. Но критерии GATE3 из `CKB_GATE2_DECISION.md` не подтверждены прогонами. P0-F/P0-E риск: нет `case_knowledge*` флага в `backend/app/config.py` и нет CKB wiring в `backend/app/main.py` (grep), при этом route файл существует. | Прогоны: pytest/ruff/mypy; доказательство fail-closed P0-A/B/D/E/G; proof product path unchanged when OFF; proof route not mounted/default OFF guard. | SUBAGENT 7/8/9/10/11/12 + Coordinator |
| GATE 4 | Операционная готовность build/indexing контура (определение в репо не найдено). | BLOCKED | `docs/operations/CKB_OPERATIONS_AUDIT.md` §7: "определения GATE 4/7 в репозитории не найдены (`rg "GATE 4|GATE 7"` пуст)"; даёт gap-анализ. `docs/security/CKB_LOCAL_MODEL_CAPABILITY.md`, `docs/audit/CKB_PERFORMANCE_BUDGET_AUDIT.md` существуют (evidence inputs), но gate criteria/acceptance не формализованы. | Формальное определение GATE4; runbook/backup/restore/worker topology для CKB; измерения build latency/tokens/memory; reproducible build/index command evidence. | Ops owner + Coordinator |
| GATE 5 | Формальное определение отсутствует в проверенных docs. | UNKNOWN | Не найдено явного GATE5 definition в `docs/architecture/CKB_GATE2_DECISION.md`, `docs/audit/CKB_WORKPLAN.md`, `docs/audit/CKB_AUDIT_SYNTHESIS.md`, `docs/operations/CKB_OPERATIONS_AUDIT.md`. | Gate definition, criteria, owner, evidence artifacts. | Coordinator / Product owner |
| GATE 6 | Формальное определение отсутствует в проверенных docs. | UNKNOWN | Не найдено явного GATE6 definition в проверенных CKB gate docs (см. GATE5). | Gate definition, criteria, owner, evidence artifacts. | Coordinator / Product owner |
| GATE 7 | Backup/restore/recovery readiness (определение в репо не найдено). | BLOCKED | `docs/operations/CKB_OPERATIONS_AUDIT.md` §7: GATE4/7 definitions not found; §2-6 фиксируют отсутствие backup/restore/runbook/retention/CURRENT reconciliation для CKB. | Формальное определение GATE7; backup scope (DB+originals+CKB snapshots/manifests/index metadata); restore drill; RPO/RTO; retention; orphan cleanup; checksum/CURRENT mismatch procedure. | Ops owner + Security owner |

## 2. P0-A..P0-G code-closure (GATE 3 focus)

| P0 | Criterion (GATE2/GATE3) | Status | Evidence (path/command) | Missing artifact / gap | Owner |
|---|---|---|---|---|---|
| P0-A | Persisted `ckb_document_versions`/`ckb_canonical_texts`, migration, repository, fail-closed при missing hash/page map. | PARTIAL | Модель: `backend/app/models/ckb.py` (`CkbDocumentVersion`, `CkbCanonicalText`). Миграция: `backend/alembic/versions/20261206_1200_c0b000000001_ckb_storage.py`. Repo: `backend/app/db/ckb_repository.py`. Tests exist: `backend/tests/test_ckb_storage.py`. | Не подтверждено прогоном: migration up/down, fail-closed on missing hash/page map, repository behavior on real DB, SQLite/Postgres batch safety. | SUBAGENT 7 |
| P0-B | Canonical builder/page map/offset verifier, no `text.find` fallback для verified anchors, tests на mismatch/ambiguous. | PARTIAL | Code: `backend/app/services/ckb/canonical_text.py`, `backend/app/services/ckb/source_verifier.py`. Tests: `backend/tests/test_ckb_pipeline.py` (name suggests coverage), `test_ckb_pipeline_gaps.py`. | Не подтверждено содержимое тестов/прогон; нужен явный evidence, что `text.find`/cursor fallback не даёт verified anchor и что mismatch/ambiguous fail-closed. | SUBAGENT 8 / 11 |
| P0-C | Bridge/mapping table, один SSOT на сущность, no dual-write. | PARTIAL | Model: `CkbLegacyMapping` in `backend/app/models/ckb.py`. Contract matrix: `CASE_KNOWLEDGE_DATA_CONTRACT.md` §12A. | Нет evidence runtime/code-path запрета dual-write; нет migration/backfill mapping job evidence; repository/service usage не проверен. | SUBAGENT 7 / 8 |
| P0-D | Publish protocol/crash-point tests/unique CURRENT/lock/reconciliation. | PARTIAL | Code: `backend/app/services/ckb/publisher.py`, `wiki_materializer.py`, `query_service.py`. Model fields: `CkbWikiVersion.is_current/publication_status/current_pointer/content_checksum_json` in `backend/app/models/ckb.py`. | Не подтверждены: atomic publish order, lock/idempotency, unique CURRENT enforcement in DB/migration, crash-point tests, reconciliation on startup. No test named crash/reconcile found by filename pattern. | SUBAGENT 9 / 7 |
| P0-E | Case-scope + deny-by-default guard для всех CKB путей; generic render не используется. | FAIL (evidence gap / risk) | Route file exists: `backend/app/api/routes/case_knowledge.py`. Known risk baseline: `backend/app/auth/access.py` guard unused in case routes; generic `/api/documents/render` ungated (`CKB_GATE2_DECISION.md`, architecture review, security audit references). | Нет evidence, что `case_knowledge.py` применяет deny-by-default authz/case-scope; нет wiring guard review; нет test for 403/case isolation. Generic render risk remains until checked. | SUBAGENT 9 / 12 / Security owner |
| P0-F | Config default OFF, router not mounted, runtime guard. | FAIL (contract not evidenced) | `backend/app/config.py` search for `case_knowledge|ckb|wiki` = no matches. `backend/app/main.py` search for `case_knowledge|ckb` = no matches. Route file exists but not wired (by grep evidence). | Отсутствует явный feature flag `CASE_KNOWLEDGE_WIKI_ENABLED=false` default и mode gate per contract; отсутствие wiring не эквивалентно fail-closed runtime guard для direct service/job usage. | SUBAGENT 9 / Coordinator (config/main ownership) |
| P0-G | Tests на `UNDETERMINED`, no auto-approval, exact-key merge only, conflicts unresolved, questions block publish. | PARTIAL | Model defaults: `CkbTruthStatus.UNDETERMINED`, `CkbReviewStatus.PENDING`, `CkbConflictResolutionStatus.UNRESOLVED` in `backend/app/models/ckb.py`. Tests exist: `test_ckb_pipeline.py`, `test_ckb_pipeline_gaps.py`, `test_ckb_wiki.py`. | Не подтверждено прогоном/содержанием, что tests покрывают все P0-G инварианты (no auto-approval, exact-key merge only, conflicts unresolved, questions block publish). | SUBAGENT 8 / 11 |

## 3. Security / Ops evidence

| Area | Criterion | Status | Evidence (path/command) | Missing artifact / gap | Owner |
|---|---|---|---|---|---|
| Security: case isolation | CKB paths enforce case-scope + deny-by-default; no cross-case reads/writes. | BLOCKED | Baseline risk: `backend/app/auth/access.py` (`can_access_case`) unused in case routes (`CKB_SECURITY_AUDIT.md`, `CKB_ARCHITECTURE_REVIEW.md` G-006/P0-E, `CKB_AUDIT_SYNTHESIS.md`). New `backend/app/api/routes/case_knowledge.py` exists but guard not evidenced. | Code review evidence + tests for allowed/denied case access; authz policy decision D-011/D-014. | Security owner / SUBAGENT 9 |
| Security: generic render bypass | CKB publish/export/preview не использует ungated `/api/documents/render`. | PARTIAL | Risk CONFIRMED historically: `backend/app/api/routes/core.py:86-113` uses `export_docx` without export gate (`CKB_ARCHITECTURE_REVIEW.md`, `CKB_SECURITY_AUDIT.md`). CKB-specific usage not evidenced. | Audit proving no CKB code path calls generic render; if any path exists, remove/guard. | SUBAGENT 9 / 12 |
| Security: injection/data-only | Prompt injection fixtures/guards, markdown/HTML/URL sanitization, no external fetch/tool exec from docs. | UNKNOWN | Docs exist: `docs/security/CKB_SECURITY_AUDIT.md`, `docs/security/CKB_PROMPT_INJECTION_TEST_PLAN.md`, `docs/audit/CKB_WIKI_RENDERING_AUDIT.md`. | Actual tests/fixtures execution evidence; sanitizer implementation evidence; PII/log redaction tests. | Security owner / SUBAGENT 12 |
| Security: local-only / no cloud | No cloud LLM/embedding/API in CKB path. | PARTIAL | Design constraint stated in `CKB_GATE2_DECISION.md` / architecture. Existing repo rule in `AGENTS.md` (local only). No CKB runtime wiring evidenced. | Static scan evidence for new CKB code (`rg "httpx|openai|anthropic|requests" backend/app/services/ckb backend/app/api/routes/case_knowledge.py`). | Security owner |
| Ops: backup/restore/runbook | Backup scope, restore drill, RPO/RTO, runbook for CKB. | BLOCKED | `docs/operations/CKB_OPERATIONS_AUDIT.md` §2-7: no backup/restore/runbook/log rotation/CURRENT/checksum verification/orphan cleanup for CKB. | Runbook, backup scripts/scope, restore drill report, RPO/RTO decision (D-013). | Ops owner / SUBAGENT 12 |
| Ops: publication/current integrity | Atomic CURRENT switch, checksum verify, reconciliation, orphan cleanup. | UNKNOWN | Design in `CASE_KNOWLEDGE_WIKI_ARCHITECTURE.md` §2A P0-D / data contract §10.3. Code exists: `backend/app/services/ckb/publisher.py`. | Crash-point/reconciliation tests, operational procedure, checksum verification command evidence. | SUBAGENT 9 / Ops owner |
| Ops: worker topology / leases | Separate/clear worker contract, heartbeat/lease/retry/idempotency for CKB build. | BLOCKED | `docs/operations/CKB_OPERATIONS_AUDIT.md` (no CKB worker). Existing case-evidence worker exists (`backend/app/services/case_evidence_worker.py`) but no CKB build worker evidenced. | Worker implementation/decision D-013, lease/retry metrics, startup recovery runbook. | Ops owner / SUBAGENT 7/8 |
| Ops: observability/PII logs | Metadata-only logs, correlation IDs, no raw doc text/PII. | UNKNOWN | Constraint stated in architecture/security docs. | Log field audit, tests/sampling of CKB log output. | SUBAGENT 12 / Security owner |

## 4. Benchmark evidence

| Area | Criterion | Status | Evidence (path/command) | Missing artifact / gap | Owner |
|---|---|---|---|---|---|
| Benchmark harness skeleton (GATE2 allowed) | Skeleton exists, no credibility claims, no production evaluator change. | PARTIAL | Code: `scripts/ckb_benchmark.py` (MANIFEST/RESULT v0, deterministic merge, fail-closed). Fixtures: `backend/tests/fixtures/ckb/manifest_smoke.json`, `provider_results_smoke_ckb.json`, `provider_results_smoke_rag.json`. Test: `backend/tests/test_ckb_benchmark.py`. | Прогон теста/скрипта не подтверждён в этой сессии; нужно подтвердить no production evaluator/gold changes. | SUBAGENT 11 |
| A/B/C protocol (design) | A=RAG baseline, B=CKB-only shadow, C=RAG+CKB sidecar; no prod replacement. | PARTIAL | `CASE_KNOWLEDGE_WIKI_ARCHITECTURE.md` §7, `CKB_GATE2_DECISION.md` §1/§2, `docs/benchmarks/BENCHMARK_PLAN.md` §3.2, `docs/evaluation/CKB_BENCHMARK_HARNESS_AUDIT.md`. | Runnable end-to-end A/B/C on fixed manifest with saved raw artifacts; no C wiring into production. | SUBAGENT 11 / 10 |
| Gold/adjudication/manifest reproducibility | Frozen manifest (case/question IDs, hashes, versions, split, model/prompt/config/seed/code rev), adjudication owner/process. | BLOCKED | `docs/evaluation/CKB_EVALUATION_AUDIT.md`, `docs/evaluation/CKB_BENCHMARK_HARNESS_AUDIT.md`, `CKB_GATE2_DECISION.md` D-012 NEEDS_OWNER. Current fixtures are smoke only (`backend/tests/fixtures/ckb/*`). | Real CKB gold set, adjudication protocol/owner, PII-safe dataset, leakage controls, reproducibility manifest fields beyond smoke. | Eval owner + Legal/domain owner |
| §21 ablation matrix (A–H) | Fixed matrix, one variable per run, recorded params/results. | BLOCKED | §21 referenced by `docs/benchmarks/BENCHMARK_PLAN.md` (external spec). No ablation runner/artifacts in repo evidence (`docs/audit/TEST_COVERAGE_AUDIT.md` notes no ablation runner found). | Ablation runner, frozen config matrix A-H, saved run artifacts, code revision capture. | Eval owner / SUBAGENT 11 |
| Benchmark claims | Any CKB > RAG / quality claim. | BLOCKED | `CKB_GATE2_DECISION.md`: "benchmark credibility claims до D-012" запрещены. D-012 NEEDS_OWNER. | Independent run evidence + owner-approved gold/adjudication + reproducibility pack. | Coordinator / Eval owner |

## 5. Product regression / mode safety (OFF / BUILD_ONLY / SHADOW)

| Mode / area | Criterion | Status | Evidence (path/command) | Missing artifact / gap | Owner |
|---|---|---|---|---|---|
| OFF (default) | CKB disabled by default; no router mounted; no runtime side effects; product path unchanged. | FAIL (contract not fully evidenced) | Positive: no CKB wiring in `backend/app/main.py` (grep), no CKB config flag in `backend/app/config.py` (grep). Negative: route exists `backend/app/api/routes/case_knowledge.py`; no explicit `CASE_KNOWLEDGE_WIKI_ENABLED=false` default/mode enum in config; no runtime fail-closed guard evidenced. | Add/confirm config flag default OFF + runtime guard + test proving OFF behavior; ensure route cannot be mounted accidentally. | SUBAGENT 9 / Coordinator |
| BUILD_ONLY | Internal build path allowed after GATE2 for isolated pipeline; no public endpoints/shared exposure; no production wiring. | PARTIAL | Allowed by `CKB_GATE2_DECISION.md` §2/§3 (with constraints). Build pipeline code exists: `backend/app/services/ckb/build_pipeline.py`. | Evidence build can run isolated without touching draft/RAG/prod routes; no endpoint exposure; job/worker contract. | SUBAGENT 8 / 7 / 12 |
| SHADOW | Shadow read-only/benchmark only; no production draft replacement; candidate evidence/context marked. | BLOCKED | GATE2 allows shadow only after constraints; D-013 blocks production-like shadow ops; D-011 blocks SHADOW/MANUAL_PREVIEW shared exposure. No adapter wiring into `DraftService` evidenced (good). | D-011/D-013 decisions; authz/case isolation; isolated shadow adapter + no-op proof in prod path. | SUBAGENT 10 / Security/Ops owner |
| MANUAL_PREVIEW | Read-only human preview, no production replacement. | BLOCKED | `CKB_GATE2_DECISION.md` D-011 blocks shared/LAN and SHADOW/MANUAL_PREVIEW exposure. | D-011/D-014 closure, case-scope authz, gated UI/endpoint design. | Product/Security owner |
| ACTIVE | Must not be enabled. | PASS (no evidence of ACTIVE enablement) | `CKB_GATE2_DECISION.md` prohibits ACTIVE. No `ACTIVE` mode/config wiring found in `backend/app/config.py` / `backend/app/main.py` grep; no CKB router wiring. | Keep blocked; add regression test asserting ACTIVE cannot be selected. | Coordinator / SUBAGENT 9 |
| Product draft/RAG path unchanged | No replacement of RAG/DraftService/prompts/preflight/evaluator/`DRAFT_STRUCTURED_OUTPUT_ENABLED`. | UNKNOWN | No wiring evidence found in config/main; but no regression run proving unchanged behavior. `DRAFT_STRUCTURED_OUTPUT_ENABLED` default remains in config (historical), unrelated to CKB. | Regression suite run + targeted grep/import graph check for CKB imports in draft/RAG paths. | Coordinator / QA |

## 6. §17 / §21 proxy status (in-repo evidence only)

| Spec ref | Criterion (proxy) | Status | Evidence (path/command) | Missing artifact / gap | Owner |
|---|---|---|---|---|---|
| §17 P0 (external, proxy) | Устранено молчаливое усечение / classification / routing / eval-product sync (draft-generation scope). | PARTIAL | `docs/ACCEPTANCE_CHECKLIST_17.md` (overall P0/P1/P2 = PARTIAL), `docs/DRAFT_PROMPT_EVAL_REPORT.md`, `docs/DRAFT_GENERATION_BENCHMARK.md`, `docs/DRAFT_PREFLIGHT_FIX_REPORT.md`, `docs/DRAFT_ORCHESTRATOR_REPORT.md`. | Original §17 spec text absent in repo; independent run evidence; many items remain partial per checklist. | Draft/runtime owner |
| §17 P1/P2 (external, proxy) | Quality/observability/LoRA decision items. | PARTIAL / UNKNOWN | `docs/ACCEPTANCE_CHECKLIST_17.md` marks P1/P2 partial; `docs/DRAFT_LORA_DECISION.md` exists. | Original §17 text; runtime measurements; LoRA training evidence (not in scope). | Draft/runtime owner |
| §21 (external, proxy) | Ablation A-H matrix with fixed params and one-variable changes. | BLOCKED | `docs/benchmarks/BENCHMARK_PLAN.md` §3.2 references §21 A-H; `docs/audit/TEST_COVERAGE_AUDIT.md` says no ablation runner/artifacts found. | Original §21 text in repo; ablation runner; recorded runs/artifacts. | Eval owner |

## 7. Blockers (prioritized)

| ID | Severity | Blocker | Why it blocks | Evidence |
|---|---|---|---|---|
| B-001 | P0 | GATE3 code-closure not proven | CKB code exists but P0-A..G not verified by tests/ruff/mypy/runtime; cannot claim safe implementation. | `docs/architecture/CKB_GATE2_DECISION.md` §4; existing `backend/tests/test_ckb_*.py` not executed here. |
| B-002 | P0 | P0-F flag/default OFF contract missing in config | No `case_knowledge_wiki_enabled/mode` in `backend/app/config.py`; no runtime fail-closed guard evidenced; route file exists. | `backend/app/config.py` grep no CKB; `backend/app/main.py` no CKB; `backend/app/api/routes/case_knowledge.py` exists. |
| B-003 | P0 | P0-E case isolation/authz not evidenced for CKB route | Case routes historically lack enforced access guard; new CKB route needs deny-by-default proof. | `backend/app/auth/access.py:11`; `CKB_SECURITY_AUDIT.md`; `CKB_ARCHITECTURE_REVIEW.md` G-006. |
| B-004 | P0 | P0-D publish atomicity/reconciliation not evidenced | CURRENT/DB atomicity, lock, crash recovery, unique current require tests/proof. | `backend/app/services/ckb/publisher.py` exists; no crash-point/reconcile test evidence found. |
| B-005 | P1 | GATE4/GATE7 undefined | Ops readiness cannot be accepted against undefined gate. | `docs/operations/CKB_OPERATIONS_AUDIT.md` §7. |
| B-006 | P1 | Backup/restore/runbook/retention missing | Production-like/shadow ops and recovery unsafe. | `docs/operations/CKB_OPERATIONS_AUDIT.md` §§2-7. |
| B-007 | P1 | Benchmark credibility blocked (D-012) | No CKB gold/adjudication/reproducible A/B/C evidence; claims forbidden. | `CKB_GATE2_DECISION.md` D-012; smoke fixtures only in `backend/tests/fixtures/ckb/`. |
| B-008 | P1 | D-011/D-013/D-014 block exposure | Shared/LAN, SHADOW/MANUAL_PREVIEW, production-like ops blocked. | `CKB_GATE2_DECISION.md` §3. |
| B-009 | P2 | External specs §17/§21 absent in repo | Matrix uses proxy docs; cannot confirm exact acceptance text. | `docs/ACCEPTANCE_CHECKLIST_17.md`, `docs/benchmarks/BENCHMARK_PLAN.md` reference external upload paths. |

## 8. Commands coordinator must run independently

Запускать из `D:\courtdraft-ai-t1079` (PowerShell). Не выполнять из этого read-only аудита.

```powershell
# 0) Repo/state evidence
git status --short
git rev-parse --short HEAD
git log --oneline -n 5

# 1) CKB surface inventory (confirm no unintended wiring)
rg -n "case_knowledge|CKB_WIKI|ckb_" backend/app/main.py backend/app/config.py backend/app/api/routes backend/app/services backend/app/models backend/app/db
rg -n "router\.include_router|case_knowledge" backend/app/main.py backend/app/api/routes

# 2) P0-F / OFF gate checks
rg -n "case_knowledge_wiki_enabled|case_knowledge_wiki_mode|ACTIVE|BUILD_ONLY|SHADOW|MANUAL_PREVIEW" backend/app/config.py backend/app/main.py backend/app/services/ckb backend/app/api/routes/case_knowledge.py

# 3) P0-E case-scope/authz checks
rg -n "can_access_case|get_current_user|require_roles|case_id" backend/app/api/routes/case_knowledge.py backend/app/services/ckb
rg -n "def can_access_case|export_docx|/api/documents/render" backend/app/auth/access.py backend/app/api/routes/core.py

# 4) Targeted CKB tests (minimum)
cd backend
.\.venv\Scripts\python.exe -m pytest -q tests/test_ckb_storage.py tests/test_ckb_pipeline.py tests/test_ckb_pipeline_gaps.py tests/test_ckb_wiki.py tests/test_ckb_benchmark.py

# 5) Full regression (required for GATE3 claim)
.\.venv\Scripts\python.exe -m pytest -q

# 6) Static quality gates
.\.venv\Scripts\ruff.exe check app tests
.\.venv\Scripts\mypy.exe app

# 7) Migration evidence (on clean test DB)
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m alembic downgrade -1
.\.venv\Scripts\python.exe -m alembic upgrade head

# 8) Benchmark skeleton smoke (no credibility claim)
cd ..
.\backend\.venv\Scripts\python.exe scripts/ckb_benchmark.py --manifest backend/tests/fixtures/ckb/manifest_smoke.json --mode A --rag-results backend/tests/fixtures/ckb/provider_results_smoke_rag.json --print-normalized
.\backend\.venv\Scripts\python.exe scripts/ckb_benchmark.py --manifest backend/tests/fixtures/ckb/manifest_smoke.json --mode B --ckb-results backend/tests/fixtures/ckb/provider_results_smoke_ckb.json --print-normalized
.\backend\.venv\Scripts\python.exe scripts/ckb_benchmark.py --manifest backend/tests/fixtures/ckb/manifest_smoke.json --mode C --rag-results backend/tests/fixtures/ckb/provider_results_smoke_rag.json --ckb-results backend/tests/fixtures/ckb/provider_results_smoke_ckb.json --print-normalized

# 9) P0-D/P0-B focused evidence (manual review + targeted tests if added)
rg -n "text\.find|fallback|ambiguous|mismatch|quote_sha256|canonical_text" backend/app/services/ckb/canonical_text.py backend/app/services/ckb/source_verifier.py
rg -n "CURRENT|publish|reconcil|checksum|idempot|lock|is_current" backend/app/services/ckb/publisher.py backend/app/models/ckb.py backend/app/db/ckb_repository.py

# 10) Security/local-only quick scan
rg -n "httpx\.|requests\.|openai|anthropic|cloud|https?://" backend/app/services/ckb backend/app/api/routes/case_knowledge.py backend/app/models/ckb.py
```

## 9. UNKNOWN / evidence gaps

- UNKNOWN: исходные тексты spec §17 (`writing-block (18).md`) и §21 (`writing-block (19).md`) отсутствуют в репозитории; использованы proxy-документы.
- UNKNOWN: фактический результат `pytest/ruff/mypy/alembic upgrade` для текущего состояния (команды не запускались).
- UNKNOWN: содержимое и фактическое покрытие `backend/tests/test_ckb_*.py` (файлы есть, assertions не проверялись выполнением).
- UNKNOWN: есть ли runtime guard/fail-closed в `backend/app/api/routes/case_knowledge.py` и `backend/app/services/ckb/*` (только наличие файлов подтверждено).
- UNKNOWN: P0-D crash-point/idempotency/reconciliation реально реализованы и покрыты тестами.
- UNKNOWN: P0-B полностью исключает `text.find`/cursor fallback для verified anchors на всех путях (нужен code review + tests run).
- UNKNOWN: есть ли CKB worker/topology/lease implementation вне найденных файлов.
- UNKNOWN: GATE 5/GATE 6 определения/критерии.
- UNKNOWN: backup/restore/RPO/RTO факты для CKB (docs говорят об отсутствии).
- UNKNOWN: gold/adjudication dataset for CKB A/B/C (только smoke fixtures).
- UNKNOWN: product regression proof (draft/RAG path unchanged when OFF) на текущем HEAD.

## 10. Итог (кратко)

- GATE0: PARTIAL (baseline doc есть, но текущее состояние уже содержит CKB code).
- GATE1: PARTIAL (synthesis заявляет PASS; независимая проверка не выполнялась).
- GATE2: PARTIAL (design PASS по decision; code-closure/owner decisions pending).
- GATE3: FAIL (not closed) — P0-A..G code evidence есть частично, но closure не доказан; P0-E/P0-F имеют явные contract gaps.
- GATE4: BLOCKED (не определён формально + ops gaps).
- GATE5: UNKNOWN.
- GATE6: UNKNOWN.
- GATE7: BLOCKED (не определён формально + backup/restore gaps).