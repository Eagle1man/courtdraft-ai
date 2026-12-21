# CKB — GATE 3 Decision

Дата: 2026-12-06  
Основание: `docs/security/CKB_GATE3_SECURITY_REVIEW.md`,
`docs/operations/CKB_GATE3_OPS_REVIEW.md`,
`docs/testing/CKB_GATE_EVIDENCE_MATRIX.md`,
`docs/testing/CKB_ACCEPTANCE_PLAN.md`.

## 1. Вердикт

**GATE 3 — CONDITIONAL PASS for BUILD_ONLY (internal, no exposure).**

Разрешён только изолированный внутренний контур:

- DB-only build/validate;
- canonical text/version SSOT;
- source verification;
- deterministic projection/consolidation;
- локальные тесты materializer/publisher на temp-каталогах;
- CKB-модули не подключены к production.

**Не разрешено:**

- монтирование CKB router;
- любые пользовательские endpoints/CLI exposure;
- SHADOW / MANUAL_PREVIEW;
- shared/LAN;
- production wiring в DraftService/RAG/orchestrator/prompts/preflight/evaluator;
- `ACTIVE`.

## 2. P0 status

| P0 | Статус | Основание |
|---|---|---|
| P0-A persisted version/canonical text | PASS (BUILD_ONLY) | модели, миграция, repo, build_pipeline; migration smoke OK |
| P0-B exact offsets / fail-closed | PASS | canonical_text/source_verifier; нет `text.find` для verified; tests |
| P0-C bridge/no dual truth | PASS (BUILD_ONLY) | `ckb_legacy_mappings`, one-way projection, no writes в legacy |
| P0-D publish atomicity/rollback | PASS (code+targeted), ops caveat | staging/checksum/atomic CURRENT/read-back/rollback/lock; crash-point tests |
| P0-E case isolation/authz | PASS для internal no-exposure; BLOCKED для endpoints | case-scoped repo/query; router deny-by-default и не смонтирован; D-011 открыт |
| P0-F default OFF/no ACTIVE/no wiring | PASS | config flags, enum без ACTIVE, router не смонтирован, tests |
| P0-G no auto-truth/merge/resolve/publish | PASS (BUILD_ONLY) | truthful defaults, publish gate, unresolved questions/conflicts блокируют publish |

## 3. Проверки

- Targeted CKB suite: **27 passed** (re-review).
- Полный backend suite: **exit 0** (координатор).
- `ruff check app tests alembic`: **All checks passed**.
- `mypy app`: **411 source files, no issues**.
- `migration_smoke.py`: **SMOKE OK**.
- Benchmark smoke A/B/C: **exit 0**, `real_metrics_claimed=false`.
- Production wiring: `main.py`, DraftService, RAG, agents, orchestrator, evaluator — **не найдено**.

## 4. Остаточные блокеры

1. **D-011 / P0-E:** нет полноценного principal/case-access guard для endpoints.
   Router остаётся не смонтированным.
2. **D-013 / ops:** нет DB-distributed publish lock, operator reconciliation tool,
   backup/restore, retention, RPO/RTO, worker topology.
3. **D-012:** нет real gold/adjudication; A/B/C claims запрещены.
4. **GATE 4/5/6/7:** не закрыты. Publish/query exposure, shadow, benchmark
   credibility и production-like ops остаются заблокированными.
5. **FS lock:** локальный file-lock, не multi-process/cluster guarantee.
6. **Generic render:** `/api/documents/render` остаётся потенциальным bypass —
   для CKB запрещён.

## 5. Что разрешено следующим шагом

Только internal BUILD_ONLY подготовка:

- acceptance evidence и negative tests;
- backfill dry-run на synthetic legacy case;
- performance smoke;
- adapter/benchmark integration на synthetic данных;
- reconciliation tool design/implementation в CKB-only файлах;
- docs consistency.

Запрещено: включать CKB в product path, монтировать router, публиковать
пользовательские previews, заявлять A/B/C quality.

## 6. Следующий gate

**GATE 4** потребует:

- DB-level publish gate/reconciliation;
- operator runbook и recovery tests;
- read-only query tests на published snapshot;
- backup/restore или явное D-013-решение;
- отсутствие exposures до D-011;
- отдельного acceptance evidence без self-attestation.
