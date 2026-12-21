# CKB — GATE 4 Decision

Дата: 2026-12-06  
Основание:
`docs/testing/CKB_GATE4_ACCEPTANCE_REVIEW.md`,
`docs/testing/CKB_GATE4_OPS_SECURITY_REVIEW.md`,
`docs/testing/CKB_GATE4_PLAN.md`,
`docs/testing/CKB_GATE3_DECISION.md`.

## 1. Вердикт

**CONDITIONAL PASS для internal/local BUILD_ONLY.**

Разрешён только изолированный локальный контур:

- synthetic/temp SQLite + FS;
- build → validate → publish → CURRENT/manifest/checksum → read-only query;
- rollback/reconcile в detect-режиме;
- backup/restore dry-run;
- CKB health/diagnostics;
- shadow EvidencePack candidate на synthetic данных.

**FAIL / BLOCKED для:**

- mounted endpoints;
- SHADOW / MANUAL_PREVIEW runtime;
- shared/LAN;
- `ACTIVE`;
- production-like ops;
- любых A/B/C quality claims.

## 2. Evidence

- Acceptance review: targeted E2E/publish/query/reconcile suite — **43 passed**.
- Ops/security review: targeted security/access/offline/backup/health suite —
  **53 passed, 1 skipped**.
- `migration_smoke.py` — **SMOKE OK**.
- Benchmark smoke A/B/C — **exit 0**, `real_metrics_claimed=false`.
- Production wiring в `main.py`, DraftService, RAG, agents, orchestrator,
  evaluator — не найдено.
- Router не смонтирован; flags default OFF; `ACTIVE` отсутствует.

Полный backend suite после всех CKB-модулей: **exit 0**; `ruff` — clean;
`mypy app` — 421 файл без ошибок; `migration_smoke.py` — SMOKE OK.
Найденный ранее flake в cross-case publish concurrency исправлен race-safe
case path; повторные прогоны стабильны.

## 3. Что доказано

- P0-D publish: staging, checksum, atomic CURRENT, read-back, rollback,
  idempotency, crash-point tests, unique CURRENT.
- P0-G: unresolved questions/conflicts и non-verified anchors блокируют publish.
- Cross-case query/adapters deny; staging path недоступен.
- Local publish concurrency: один CURRENT, второй publish fail-closed.
- Backup/restore dry-run: checksums, path traversal rejection, no destructive
  default.
- Health/reconciliation: fail-closed на schema/CURRENT/manifest/checksum
  mismatch.
- Offline/no-egress: CKB scope без сетевых/облачных зависимостей.
- Access policy module реализован, но не подключён к router.

## 4. Блокеры

1. **D-011:** authz/principal/case-access не подключены к endpoints/CLI/jobs.
   Router должен оставаться unmounted.
2. **D-013:** нет production backup/restore drill, retention, RPO/RTO,
   operator runbook и repair workflow.
3. **D-014:** shared/LAN exposure запрещён.
4. **Distributed lock:** publish lock — локальный FS, не multi-host.
5. **Operator reconciliation:** detect есть, автоматизированного repair/runbook
   нет.
6. **Budget enforcement:** модуль есть, но не интегрирован в pipeline/query/
   publisher.
7. **Observability runtime:** ledger/design есть, wiring в CKB stage path не
   завершён.
8. **Postgres/real-case:** не проверены.
9. **D-012:** реальный gold/adjudication отсутствует; benchmark claims
   запрещены.

## 5. Следующий допустимый шаг

Только internal BUILD_ONLY hardening:

- интеграция access policy в router за флагом, но **без mount**;
- budget enforcement в build/query/publish;
- observability event emission в CKB stages;
- DB-level publish gate внутри publisher;
- operator reconciliation runbook/CLI (detect + controlled repair);
- backup/restore drill на temp;
- Postgres smoke при появлении DSN;
- полный regression + evidence report.

Запрещено: включать CKB в production path, монтировать router, публиковать
пользовательские previews, заявлять SHADOW/ACTIVE readiness или качество A/B/C.
