# Phase 1 Report — Data Model Design

Дата: 2026-12-05. Режим: design-only, без изменений кода/конфигов/тестов/миграций.
Исполнители: 5 субагентов `opencode-go/iceman-contributor-free` + оркестратор.

## 1. Цель

Спроектировать канонический слой Case Intelligence так, чтобы Phase 2–11
реализовывали одну согласованную модель, а не три разных Evidence/Fact/Dispute.
Зафиксировать схемы, статусы, provenance, связи, порядок миграций и границы
совместимости с legacy draft pipeline.

## 2. Изученные файлы

Design-артефакты:

- `docs/design/EVIDENCE_REGISTRY_SCHEMA.md` (D1)
- `docs/design/EVENT_IDENTITY_RULES.md` (D2)
- `docs/design/DISPUTE_MODEL.md` (D3)
- `docs/design/CASE_ANALYSIS_PACKAGE.md` (D4)
- `docs/design/CASE_INTELLIGENCE_DATA_MODEL.md`, `DATABASE_MIGRATION_PLAN.md` (D5)
- `docs/design/PHASE_1_RECONCILIATION.md` (оркестратор)

Основа: `docs/audit/*` (Phase 0), `backend/app/models/entities.py`,
`db/case_evidence.py`, `services/case_evidence_*`, `fact_service.py`,
`extraction/*`, `verification/*`, `draft_orchestrator/*`, `alembic/*`, `config.py`,
ТЗ §3–18, §23–29.

## 3. Реально обнаруженные механизмы

- Канонический trace-слой уже существует: `DocumentManifest/Page/Span`,
  `CaseEvidenceSpan`, `CaseFact`, `CaseAmountItem`.
- Legacy-слой (`EvidencePack`, `EvidenceItem`, `FactRegistry`, `CaseAnalysis`)
  остаётся адаптером; удаление не планируется.
- `CaseFact.evidence_span_ids` в схеме есть, но dual-write пишет пустой список —
  P0-разрыв provenance.
- Нет Event/EventMention/PartyPosition/Dispute/Contradiction/UCR/CaseClaims.
- `verify_draft` не проверяет quote/offset/span; claim-level registry отсутствует.
- В Alembic нет ревизий для уже существующих trace/legal ORM-таблиц — P0 drift.

## 4. Изменённые файлы

Только документация:

- `docs/design/*.md` — 6 design-документов + reconciliation.
- `docs/audit/TZ_COVERAGE.md` — обновление статусов (при необходимости).
- Код, конфиги, тесты, миграции не изменялись.

## 5. Новые компоненты

Design-контракты (без реализации):

- `SourceSpanResolver`, `EvidenceIntegrityValidator`, `DocumentVersionRegistry`,
  `PageAnchorResolver`.
- Event Registry: `case_events`, `case_event_mentions`, `event_type_profiles`,
  `case_event_identity_decisions`, `case_event_merge_log`.
- Dispute/Contradiction: `case_party_positions`, `case_disputes`,
  `case_contradictions` + link-таблицы.
- UCR: `case_analysis_packages`.
- Claim Registry: `case_claims` (`DraftClaim`) + `case_claim_facts`,
  `case_claim_evidence`, `case_claim_legal_refs`.
- Fact links: `case_fact_evidence_links`, `case_fact_event_links`,
  `case_fact_amount_links`, `case_amount_evidence_links`.

## 6. Изменения схемы БД

В Phase 1 кода/миграций нет. Зафиксирован план:

- **Phase 1A (P0):** schema baseline / drift reconciliation. Сначала привести
  Alembic в соответствие с уже существующими ORM-таблицами trace/legal-слоя.
- **Phase 1B:** additive-таблицы Case Intelligence.
- **Phase 2:** provenance hardening: `case_fact_evidence_links` /
  `case_amount_evidence_links` — первый шаг, затем факты/события/споры.
- Переносимые типы: `Uuid/JSON/String/Text/DateTime(timezone=True)/Date/Boolean/Int/Float`.
- Запрет: `JSONB`, `SERIAL`, native Enum.
- SQLite: Alembic `render_as_batch`, индексы/FK/ondelete.
- Backfill из legacy — идемпотентный, без потери provenance.
- Feature flags новых модулей — default off.

## 7. Тесты

Phase 1 — design-only; новых тестов нет. Baseline Phase 0 на неизменённом коде:
`pytest` 100%, `ruff` All checks passed, `mypy` Success (378 files).
Для Phase 2 зафиксированы тест-планы в каждом design-документе:

- provenance `source_text[start:end] == quote`;
- fact без evidence не подтверждён;
- event vs mention, over/under-merge;
- dispute без ссылок запрещён;
- contradiction без двух источников запрещён;
- CAP schema/ID resolution/versioning;
- shadow no-change E2E;
- миграции upgrade/downgrade на SQLite/Postgres.

## 8. Результаты тестов

`n/a` для design-only. Baseline остаётся зелёным; код не менялся.

## 9. Benchmark

`n/a`. Benchmark/gold/ablation — отдельный трек (Phase B/§20–21), начиная с
Phase 2. В Phase 1 только зафиксированы метрики и тест-планы.

## 10. Проблемы

1. **Alembic drift (P0):** модели trace/legal есть, ревизий нет. Новые миграции
   нельзя добавлять до baseline.
2. **Fact↔Evidence link (P0):** JSON `evidence_span_ids` пуст при dual-write;
   нужен resolver + link-table.
3. **Claim Registry (P0):** нет `case_claims` и claim→source трассировки.
4. **Event/Dispute/Contradiction (P0):** моделей нет; design готов.
5. **UCR (P0):** нет `CaseAnalysisPackage`; design готов.
6. **Legacy/canonical:** два Document-слоя (`CaseDocument`/`DocumentManifest`) —
   нужен sync и явный канон.
7. **Local-only:** незакрытые egress-точки (Qdrant server, embedding URL, CORS).
8. **Benchmark/CI:** нет gold dataset, baseline A–E, ablation A–H, CI.

## 11. Нерешённые вопросы

- Фактический `alembic current`/`inspect()` на dev SQLite и runtime Postgres.
- Точные индексы/уникальности для link-таблиц и `case_events.identity_key`.
- Схема backfill `evidence_span_ids` из legacy `FactRegistry`/`EvidenceItem`.
- Нужен ли отдельный `case_claim_sources` или достаточно `case_claim_*` links.
- Формат хранения CAP payload: JSON-колонка vs отдельные таблицы (выбран JSON +
  version/hash/status, но нужен финальный review).
- Кто и на каких данных размечает mini-gold для Dispute/Contradiction.

## 12. Риски

| Риск | Уровень | Контроль |
|---|---|---|
| Alembic drift при новых миграциях | высокий | Phase 1A baseline + upgrade на пустой БД |
| Три схемы fact-evidence | высокий | reconciliation: `case_fact_evidence_links` — канон |
| Потеря provenance при backfill | высокий | идемпотентный backfill + тесты quote/offset |
| Регрессия draft pipeline | высокий | Phase 2 не меняет основной путь; shadow позже |
| Перегруз CPU/RAM/VRAM | средний | лимиты/батчи/отдельные bench |
| «Готово на бумаге» | средний | gate: реализация + тесты + отчёт |

## 13. Rollback

Phase 1 не меняет код/БД. Rollback: удалить `docs/design/*`, если дизайн
пересматривается. Риска для runtime нет.

## 14. Статус приёмки

- **Phase 1: выполнена (design).** 6 design-документов + reconciliation.
- **Phase 1A (schema baseline):** не начата; обязательна до Phase 1B.
- **Phase 2:** не начата.
- **Основной draft pipeline:** не изменён.
- **Следующий gate:** Phase 1A — сверить Alembic с ORM, затем Phase 1B/2
  реализация Evidence link + Fact extension.
