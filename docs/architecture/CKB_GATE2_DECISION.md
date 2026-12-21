# CKB — GATE 2 Decision

Дата: 2026-12-06  
Основание: `docs/architecture/CASE_KNOWLEDGE_WIKI_ARCHITECTURE.md`,
`docs/architecture/CASE_KNOWLEDGE_DATA_CONTRACT.md`,
`docs/architecture/CKB_ARCHITECTURE_REVIEW.md`,
`docs/audit/CKB_AUDIT_SYNTHESIS.md`.

## 1. Вердикт

**GATE 2 — PASS (design), с обязательными условиями.**

Утверждены как design baseline:

- DB — источник истины; Markdown — derived/materialized read-only view;
- режимы `OFF|BUILD_ONLY|SHADOW|MANUAL_PREVIEW`, default OFF, `ACTIVE` запрещён;
- компоненты и интерфейсы build/query/shadow adapter;
- P0-A…P0-G amendments;
- data contract: IDs, SourceSpan, Assertion, Event/Mention, Entity,
  Contradiction, Supersession, Question/Gap, build/version manifest;
- publication protocol и rollback;
- file ownership для SUBAGENT 7–12;
- benchmark A/B/C protocol без изменения evaluator.

GATE 2 **не утверждает** production-поведение, пользовательские endpoints,
публикацию в shared/LAN и benchmark-заявления.

## 2. Граница между GATE 2 и GATE 3

P0-A…P0-G закрыты **в документах**. Их code-closure (миграции, repository,
verifier, publish protocol, tests) — это критерии **GATE 3**, а не повторный
GATE 2. Иначе возникает deadlock: нельзя проектировать реализацию, не
реализуя её.

Разрешено после GATE 2:

- additive CKB schema и миграции в отдельных файлах;
- DB-only build pipeline в `BUILD_ONLY`;
- P0-A/B verifier и canonical text service;
- P0-C bridge/mapping;
- P0-F flag gate (default OFF);
- internal tests/fixtures;
- benchmark harness skeleton без публикации результатов.

Запрещено до соответствующих gate/owner decisions:

- `ACTIVE`, production wiring, замена RAG/DraftService/prompts/preflight/
  evaluator;
- пользовательские CKB endpoints и shared/LAN exposure до P0-E + D-011;
- benchmark credibility claims до D-012;
- production-like shadow ops до D-013;
- auto-merge/auto-truth/auto-resolve conflicts;
- Markdown как source of truth.

## 3. Owner decisions: решение координатора

| ID | Статус после GATE 2 | Что разрешено |
|---|---|---|
| D-001–D-003 | DECIDED | Обязательны для всех фаз. |
| D-004 | NEEDS_OWNER (legal taxonomy) | Для BUILD_ONLY разрешена **conservative assertion schema** из data contract; финальная юридическая таксономия — позже. |
| D-005 | NEEDS_OWNER | Только deterministic exact-key merge; никакого fuzzy/probabilistic. |
| D-006–D-008 | NEEDS_OWNER | Только conservative defaults: `truth_status=UNDETERMINED`, append-only, conflicts unresolved. |
| D-009 | NEEDS_OWNER | Только internal/technical wording; никаких user-visible missing-evidence claims. |
| D-010 | NEEDS_OWNER | Нет auto-approval/review promotion. |
| D-011 | NEEDS_OWNER | BUILD_ONLY/internal без endpoints; shared/LAN и SHADOW/MANUAL_PREVIEW блокированы. |
| D-012 | NEEDS_OWNER | Harness можно готовить; A/B/C claims запрещены. |
| D-013 | NEEDS_OWNER | Локальный BUILD_ONLY; production-like ops блокированы. |
| D-014 | BLOCKED | Любое non-single-user exposure запрещено. |
| D-015 | BLOCKED | Markdown-as-source и auto-publish unresolved facts запрещены. |

## 4. Что считается GATE 3 (code-closure P0)

GATE 3 PASS только если:

- [ ] P0-A: есть persisted `ckb_document_versions`/`ckb_canonical_texts`,
      миграция, repository, fail-closed при missing hash/page map.
- [ ] P0-B: canonical builder/page map/offset verifier, no `text.find`
      fallback для verified anchors, tests на mismatch/ambiguous.
- [ ] P0-C: bridge/mapping table, один SSOT на сущность, no dual-write.
- [ ] P0-D: publish protocol/crash-point tests/unique CURRENT/lock/
      reconciliation.
- [ ] P0-E: case-scope + deny-by-default guard для всех CKB путей; generic
      render не используется.
- [ ] P0-F: config default OFF, router not mounted, runtime guard.
- [ ] P0-G: tests на `UNDETERMINED`, no auto-approval, exact-key merge only,
      conflicts unresolved, questions block publish.
- [ ] targeted tests + полный regression suite зелёные;
- [ ] `ruff`/`mypy` зелёные;
- [ ] product path не изменён при OFF.

## 5. Владение файлами на волну C

| Роль | Разрешено | Запрещено |
|---|---|---|
| SUBAGENT 7 | `backend/app/models/ckb*.py`, `backend/app/db/ckb*.py`, новая Alembic revision, `backend/tests/test_ckb_storage*.py` | `services/draft_service.py`, `rag/*`, `drafting/*`, существующая migration history |
| SUBAGENT 8 | `backend/app/services/ckb/` (build/extract/gap/verify/consolidate), `backend/tests/test_ckb_pipeline*.py` | ORM schema files, router wiring, evaluator/gold |
| SUBAGENT 9 | `backend/app/services/ckb/wiki_materializer.py`, `publisher.py`, `query_service.py`, `backend/app/api/routes/case_knowledge.py`, `test_ckb_wiki*.py` | production draft/rag, existing routes, DB schema |
| SUBAGENT 10 | `backend/app/services/ckb/evidencepack_adapter.py`, `scripts/ckb_*`, `test_ckb_adapter*.py` | `agents/evidence_pack.py`, `draft_service.py`, orchestrator, prompts |
| SUBAGENT 11 | `backend/tests/test_ckb_benchmark*.py`, `backend/tests/fixtures/ckb/*`, `scripts/ckb_benchmark.py` | production logic, gold source-of-truth, evaluator formulas |
| SUBAGENT 12 | `docs/security/CKB_*`, `docs/operations/CKB_*`, CKB-only deploy/runbook scripts | unrelated app runtime, data migrations |

Правило: один файл — один владелец; общие DTO/интерфейсы меняются только
через обновление architecture/data contract.

## 6. Следующая волна

1. SUBAGENT 7 — storage/domain + migrations + P0-A/C closure.
2. SUBAGENT 11 — test/benchmark skeleton + P0-B/G test matrix (без claims).
3. После стабилизации storage interfaces — SUBAGENT 8 (pipeline).
4. После pipeline — SUBAGENT 9 (materializer/query), затем SUBAGENT 10
   (shadow adapter).
5. SUBAGENT 12 — security/ops review перед любым shadow exposure.
