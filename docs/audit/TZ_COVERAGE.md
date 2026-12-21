# TZ Coverage Matrix — CourtDraft AI

Статус: Phase 0 (аудит). Матрица ведётся оркестратором; обновляется после каждой
фазы. «100%» ставится только когда критерий подтверждён артефактом и тестом.

## Легенда

- `planned` — запланировано, работы нет.
- `audit` — идёт аудит/сбор фактов.
- `implemented` — код/схема есть, не проверено.
- `tested` — есть тест и он проходит.
- `audited` — аудит завершён, артефакт есть, проверок кода ещё нет.
- `designed` — design-документ согласован, реализация/тесты ещё впереди.
- `integrated` — подключено к runtime за флагом, регрессия зелёная.
- `blocked` — есть внешняя зависимость/недостающие данные.

## Критерии приёмки §28

| # | Критерий | Фаза | Артефакт | Тест/проверка | Статус |
|---:|---|---|---|---|---|
| 1 | Существующая архитектура полностью исследована | 0 | `docs/audit/*` | 7 файлов + `PHASE_0_REPORT.md` | audited |
| 2 | Evidence Registry работает на реальных тестовых документах | 2 | `docs/design/EVIDENCE_REGISTRY_SCHEMA.md`, registry | integration OCR→registry | designed |
| 3 | Каждый EvidenceFragment имеет проверяемый provenance | 2 | `SourceSpanResolver`, `EvidenceIntegrityValidator` | `source_text[start:end] == quote` | designed |
| 4 | Fact Registry отделён от Evidence Registry | 3 | `CaseFact` + evidence links | fact без evidence не подтверждён | designed |
| 5 | Event Registry отделяет события от упоминаний | 3 | `Event`, `EventMention` | event != mention | designed |
| 6 | Работают формальные правила Event Identity | 3 | `EVENT_IDENTITY_RULES.md` | over/under-merge tests | designed |
| 7 | Dispute Analyzer формирует карту спорных обстоятельств | 4 | `DISPUTE_MODEL.md`, analyzer | dispute links tests | designed |
| 8 | Contradiction Detector выявляет проверяемые противоречия | 5 | contradiction model/rules | true/false positive tests | designed |
| 9 | Map-Reduce обрабатывает большие комплекты документов | 6 | map/reduce modules | large-case + resume tests | designed |
| 10 | Reduce не теряет связи с источниками | 6 | reduce/merge | provenance chain assertions | designed |
| 11 | Unified Case Representation собирается и версионируется | 7 | `CaseAnalysisPackage` | schema/version tests | designed |
| 12 | Canonical Judgment Schema работает на тестовых актах | 9 | canonical schema | corpus tests | designed |
| 13 | Новые компоненты имеют benchmark | B/все | `docs/benchmarks/*` | baseline/ablation | planned |
| 14 | Все изменения проходят regression tests | все | — | `pytest`/`ruff`/`mypy` | tested (baseline) |
| 15 | Shadow Mode не меняет текущую генерацию | 8 | shadow runner | E2E identity test | designed |
| 16 | Экспериментальные модели отделены от production | 10 | `experiments/*` | import boundary test | planned |
| 17 | Система остаётся local-only | C/все | `LOCAL_ONLY_AUDIT.md` | egress audit + tests | audited |
| 18 | Предусмотрено полное отключение новых модулей | все | feature flags | flags default off tests | designed |
| 19 | Есть документированный rollback | все | `PHASE_X_REPORT.md` | rollback checklist | designed |
| 20 | Человек сохраняет полный контроль над проектом акта | все | UI/API/export gates | human-review tests | designed |

## Ключевые gap'ы, выявленные в Phase 0

### Evidence/Fact/Event (A2)

- Evidence/Fact существуют в двух слоях: legacy (`EvidencePack`/`EvidenceItem`) и
  trace (`DocumentSpan`/`CaseEvidenceSpan`/`CaseFact`). Нужен единый контракт.
- `CaseFact.evidence_span_ids` есть в схеме, но dual-write пишет пустой список —
  P0-разрыв provenance.
- Нет Event/EventMention/EventTypeProfile, PartyPosition/Dispute, UCR/CaseAnalysisPackage,
  DraftClaim/claim-level registry.
- Contradiction есть только как формальные проверки, нет сущности по §6.

### RAG/корпус (A3)

- Ingestion → chunks → Qdrant → retrieval → context работает, provenance частично
  есть в chunk payload и trace spans.
- Нет canonical judgment schema/извлечения (§9), нет полного retrieval-контракта §10.
- `corpus/official.py` содержит offline HTTP-fetcher к `actual.pravo.gov.ru` — риск
  для strict local-only, требует проверки/изоляции.
- `reindex_case` пересобирает с `pages=[]` — возможна потеря page provenance.

### Source integrity / claim support (A4)

- Основной enforced-контур: `verification/engine.py::verify_draft()` + сохранение
  `VerificationReport`; проверяет rule-based несоответствия и существование
  filename-like citation-документов, но не quote/offset/span.
- `source_integrity.py` умеет quote и claim support, но в runtime используется
  ограниченно: `_record_run_audit_and_metrics` вызывает `check_source_integrity`
  с `quote=""`, `audit_document()` — best-effort с `citations=[]`.
- `claims.py`, `proof.py`, `legal_audit.py` есть, но не встроены как единый
  fail-closed gate в `verify_draft`/статус генерации.
- Нет Claim Registry §16.2 и сквозной привязки claim → evidence/fact/legal source.
- Цитаты draft — строки-имена документов, без page/offset/version.

### Local-only/БД/PII (A5)

- Startup `check_local_only()` fail-closed; LLM только `mock|ollama`, embeddings
  `mock|local`; OpenAI блокируется без `ALLOW_CLOUD_LLM`.
- Не покрыты egress-гейтом: `QDRANT_URL` в server mode, URL embeddings при
  `ollama_enabled=false`, CORS origins.
- БД переносимая (SQLite/Postgres, batch, PRAGMA), миграции используют portable types.
- PII/audit/run metrics в основном безопасны, но `AuditRepository.log(details)` без
  централизованной санитизации.

### Тесты/риски (A6)

- 289 файлов тестов, 40661 строка; unit/mock/ASGI/in-memory покрытие хорошее.
- Маркеры `integration/e2e/mock` не используются; CI для pytest/ruff/mypy нет.
- Нет gold dataset §20.1, полного baseline A-E, ablation A-H, run-metrics контура.
- Риск: два оркестратора (`orchestrator/*` и `draft_orchestrator/*`) без единого
  runtime-контракта.
- Риск: новый entrypoint может обойти draft preflight/gate.

## Phase 0 deliverables

| Файл | Пакет | Статус |
|---|---|---|
| `CURRENT_RUNTIME_MAP.md` | A1 | готово |
| `MODULE_INVENTORY.md` | A2 | готово |
| `DATA_FLOW_MAP.md` | A3 | готово |
| `SOURCE_INTEGRITY_AUDIT.md` | A4 | готово |
| `LOCAL_ONLY_AUDIT.md` | A5 | готово |
| `TEST_COVERAGE_AUDIT.md` | A6 | готово |
| `INTEGRATION_RISKS.md` | A6 | готово |

## Phase 1 design deliverables

| Файл | Пакет | Статус |
|---|---|---|
| `EVIDENCE_REGISTRY_SCHEMA.md` | D1 | готово |
| `EVENT_IDENTITY_RULES.md` | D2 | готово |
| `DISPUTE_MODEL.md` | D3 | готово |
| `CASE_ANALYSIS_PACKAGE.md` | D4 | готово |
| `CASE_INTELLIGENCE_DATA_MODEL.md` | D5 | готово |
| `DATABASE_MIGRATION_PLAN.md` | D5 | готово |
| `PHASE_1_RECONCILIATION.md` | оркестратор | готово |
| `PHASE_1_REPORT.md` | оркестратор | готово |

**Gate Phase 1:** design согласован; реализация не начиналась.

## Phase 1A baseline deliverables

| Файл | Статус |
|---|---|
| `backend/alembic/versions/20261106_1300_c0d1e2f3a4b5_draft_document_kind.py` | готово |
| `backend/alembic/versions/20261205_1704_8c79e5eefc4b_baseline_missing_orm_tables.py` | готово |
| `docs/design/PHASE_1A_REPORT.md` | готово |
| `docs/design/SCHEMA_DRIFT_REPORT.md` | готово |
| `docs/design/SCHEMA_BASELINE_TEST_PLAN.md` | готово |

Проверено на SQLite: `upgrade head`, `alembic check`, `downgrade base`; `pytest` 100%,
`ruff`/`mypy` зелёные. Postgres smoke — не выполнен.

**Следующий шаг:** Phase 1B/2 — новые таблицы Case Intelligence и Fact-Evidence links.

## Phase 2A provenance deliverables

| Файл | Статус |
|---|---|
| `backend/app/verification/source_span_resolver.py` | реализовано + тесты |
| `backend/app/verification/evidence_integrity.py` | реализовано + тесты |
| `backend/app/services/document_versions.py` | реализовано + тесты |
| `backend/app/services/page_anchor.py` | реализовано + тесты |
| `backend/tests/fixtures/provenance/cases.json` | готово |
| `scripts/migration_smoke.py` | готово, SMOKE OK |
| `.github/workflows/ci.yml` | готово |
| `docs/design/DB_ROLLOUT_POLICY.md` | готово |

Модули **не подключены к runtime**; это Phase 2B. Полный `pytest` — 100%,
`ruff`/`mypy` — зелёные, migration smoke — OK.

## Phase 2B runtime deliverables

| Файл | Статус |
|---|---|
| `backend/alembic/versions/20261205_1800_b2d4e6f8a1c3_case_fact_amount_evidence_links.py` | готово, upgrade/check/downgrade |
| `backend/app/services/case_evidence_trace.py` | link-интеграция за флагом |
| `backend/app/services/fact_service.py` | settings/context + helper |
| `backend/app/services/case_evidence_ingestion.py` | integrity/version за флагом |
| `backend/app/config.py`, `.env.example` | 4 флага default off |
| `scripts/backfill_evidence_links.py` | dry-run/apply |
| `docs/design/PHASE_2B_REPORT.md` | готово |

Полный `pytest` — 100%, `ruff`/`mypy` — зелёные, migration smoke — OK.
Postgres smoke — не выполнен. Dry-run стенд: `PHASE_2B_DRYRUN_REPORT.md`
(4 facts, dry-run не пишет, apply создаёт 2 связи, повтор идемпотентен).

## Phase 3 Event Registry deliverables

| Файл | Статус |
|---|---|
| `backend/app/models/entities.py` (Event-модели) | готово |
| `backend/alembic/versions/20261205_1846_684b915dc527_case_events_registry.py` | готово, upgrade/check/downgrade |
| `backend/app/db/case_evidence.py` (Event-репозитории) | готово |
| `backend/app/services/event_identity.py` | готово + 12 тестов |
| `backend/app/services/event_registry.py` | готово + 9 тестов |
| `backend/tests/fixtures/events/cases.json` | готово + 31 тест |
| `backend/tests/test_event_identity_integration.py` | готово + 7 тестов |
| `docs/design/PHASE_3_REPORT.md` | готово |

Event-слой **не подключён к draft runtime**. Полный `pytest` — 100%,
`ruff`/`mypy` — зелёные, migration smoke — OK. Postgres smoke — pending.

## Gate перед Phase 2

1. Phase 0 audit принят, противоречий по DB/provenance не осталось.
2. Phase 1 design согласован: единая схема Evidence/Fact/Event/Dispute/CAP.
3. Phase 1A baseline выполнен на SQLite; Postgres smoke обязателен перед runtime.
4. Зафиксирован точный список миграций Phase 1B/2 и порядок link-таблиц.
5. Phase 2 не меняет основной draft pipeline; новые флаги default off.
6. Есть тест-план: provenance, fact-evidence links, migrations, regression.
7. Для существующих create_all-БД определена политика backup/stamp до `upgrade head`.
