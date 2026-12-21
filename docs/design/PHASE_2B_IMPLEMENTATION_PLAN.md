# PHASE 2B — Implementation Plan (Fact↔Evidence linking + provenance integration)

Дата: 2026-12-05. Статус: план (без кода/миграций). Основание: `PHASE_2A_REPORT.md`, `EVIDENCE_REGISTRY_SCHEMA.md`, `EVENT_IDENTITY_RULES.md`, `PHASE_1_RECONCILIATION.md`, ТЗ §3/§4/§16.

## 0. Цель и границы

Цель Phase 2B — подключить проверяемые provenance-примитивы Phase 2A к trace/fact ingestion без изменения основного draft pipeline и без изменения смысла legacy-контуров.

В scope Phase 2B:
- каноническая линковка `CaseFact`/`CaseAmountItem` -> `CaseEvidenceSpan` через link-таблицы;
- разрешение quote/offset/span при dual-write fact registry и ingestion spans;
- заполнение `source_version`/integrity metadata для evidence spans (аддитивно);
- backfill существующих trace-данных;
- feature flags (default off), тесты, rollback.

Вне scope Phase 2B (не делать в этой фазе):
- Event/Dispute/Contradiction модели и identity merge (Phase 3+);
- Claim Registry / UCR / DraftClaim runtime (Phase 5+);
- изменение основного draft pipeline, EvidencePack builder API, `/api/*` контракты;
- автоматическое подтверждение факта/события без источника;
- удаление/переименование legacy таблиц/полей (`case_facts.status`, `evidence_span_ids`, `FactRegistry`, `EvidenceItem`, `CaseAnalysis`);
- PostgreSQL-only типы/индексы/SQL-операторы.

Зависимости/входы:
- Phase 2A модули есть: `backend/app/verification/source_span_resolver.py`, `backend/app/verification/evidence_integrity.py`, `backend/app/services/document_versions.py`, `backend/app/services/page_anchor.py`.
- Документы `FACT_TRACE_INTEGRATION_PLAN.md` и `LINK_TABLES_MIGRATION_PLAN.md` в `docs/design/` на момент плана **отсутствуют**; этот документ задаёт implementation-план Phase 2B и должен быть согласован с ними до начала кодирования.

## 1. Точный порядок работ

Порядок фиксированный. Следующий шаг начинается только после gate предыдущего.

| Шаг | Что делаем | Gate / выход |
|---|---|---|
| 2B.0 Preflight | Зафиксировать baseline: `alembic current/head`, schema drift check, существующие тесты trace/fact/ingestion, перечень feature flags. Подтвердить, что Phase 1B baseline принято (по `PHASE_1_RECONCILIATION.md` риск P0 закрыт или явно задокументирован). | Baseline записан в PR/отчёт; нет неучтённого drift. |
| 2B.1 Модели (ORM) | Добавить аддитивные модели link-таблиц и (минимально) поля версии/verification для evidence trace. Не удалять legacy поля. | Модели импортируются, `mypy`/ruff clean, unit schema tests pass. |
| 2B.2 Миграция | Одна reversible Alembic migration (или согласованный пакет по D5) для link-таблиц + аддитивных колонок + индексов. SQLite batch mode. | `upgrade -> downgrade -> upgrade` на SQLite smoke; Postgres smoke на изолированной БД. |
| 2B.3 Репозитории/сервисный слой | Реализовать репозитории link-таблиц, resolver/integrity adapter service, deterministic source-version builder. | Unit tests на idempotent insert/replace/lookup. |
| 2B.4 Интеграция trace/fact/ingestion | Подключить resolver/integrity в dual-write пути за feature flags. Legacy путь сохраняется при выключенных флагах. | Integration tests: legacy unchanged off; links/evidence statuses on. |
| 2B.5 Backfill | Идемпотентный backfill существующих `case_evidence_spans/case_facts/case_amount_items` в link-таблицы и source_version metadata. | Повторный запуск не создаёт дублей; отчёт counts/ambiguous/unresolved. |
| 2B.6 Тесты/регрессия | Unit + integration + regression + SQLite/Postgres smoke. | Все обязательные тесты зелёные; migration smoke OK. |
| 2B.7 Флаги/rollout | Включение только в dev/shadow, default off. Документация статуса/метрик. | Feature flags задокументированы; rollback проверен. |

## 2. Изменяемые файлы / функции / классы (без кода)

### 2.1 Новые файлы (план)

| Файл | Назначение |
|---|---|
| `backend/alembic/versions/<rev>_phase2b_fact_evidence_links.py` | Аддитивная migration для link-таблиц и минимальных provenance-полей. |
| `backend/app/services/evidence_linking.py` | Сервис интеграции: resolve quote->span, validate integrity, build link rows, compute verification_status/source_version. |
| `backend/app/db/case_fact_links.py` (или расширение `case_evidence.py`) | Репозитории `CaseFactEvidenceLinkRepository`, `CaseAmountEvidenceLinkRepository` (+ при необходимости `CaseFactAmountLinkRepository`). |
| `backend/tests/test_evidence_linking_service.py` | Unit: resolver+validator orchestration, status mapping, fail-closed. |
| `backend/tests/test_case_fact_evidence_links.py` | Integration: CRUD/replace/idempotency/FK/cascade. |
| `backend/tests/test_fact_trace_provenance_integration.py` | Integration: dual-write fact registry пишет links, не ломает legacy. |
| `backend/tests/test_ingestion_trace_provenance_integration.py` | Integration: ingestion spans получают source_version/verification metadata по flag. |
| `backend/tests/test_phase2b_backfill_idempotent.py` | Backfill: повторный запуск без дублей. |
| `docs/design/PHASE_2B_REPORT.md` (после реализации) | Факт выполнения, метрики, риски, rollback. |

### 2.2 Существующие файлы (планируемые изменения)

| Файл | Точки изменения | Что изменить |
|---|---|---|
| `backend/app/models/entities.py` | `CaseEvidenceSpan`, `CaseFact`, `CaseAmountItem`; новые ORM-классы link-таблиц | Аддитивно: `source_version`, `verification_status`/mirror, `quote_sha256`/`normalization_version` (минимум через поля или metadata contract, но лучше явные nullable поля по D1), `resolution_error/review_reason` при необходимости. Добавить `CaseFactEvidenceLink`, `CaseAmountEvidenceLink`. Не менять существующие PK/FK/legacy поля. |
| `backend/app/db/case_evidence.py` | `CaseEvidenceSpanRepository`, `CaseFactRepository`, `CaseAmountItemRepository` | Добавить методы выборки для backfill (`list_for_case`, по source/manifest), upsert-safe replace для link rows, методы получения spans by document/manifest/source_ref/page/text_hash. Не менять семантику существующих `replace_for_case_source` без feature flag. |
| `backend/app/services/case_evidence_trace.py` | `_fact_rows_from_registry`, `dual_write_fact_registry`, `dual_write_ingestion_spans`, `dual_write_evidence_pack`, `_match_ingestion_span`, `_build_ingestion_link_index` | Подключить `evidence_linking` service за flag: для fact registry резолвить `legacy_source.quote/page/paragraph` в `CaseEvidenceSpan` и писать `case_fact_evidence_links`; для amount items писать `case_amount_evidence_links`; для ingestion spans вычислять/фиксировать `source_version` и verification candidate (`EXTRACTED`/`REVIEW_REQUIRED`/`SOURCE_UNAVAILABLE`) через `EvidenceIntegrityValidator`/`PageAnchorResolver` только где есть versioned text. Legacy JSON `evidence_span_ids` заполнять зеркально. При `flag off` поведение как сейчас. |
| `backend/app/services/fact_service.py` | `save_registry()` (вызов dual-write) | Прокидывать настройки/контекст для provenance linking; логировать structured counters (links created, unresolved, ambiguous). Не менять порядок чтение→извлечение→запись вне транзакции. |
| `backend/app/services/case_evidence_ingestion.py` | блок finalize (строки около 738-820), `_version_metadata()` | Передавать version context (`source_hash`, `document_version`, `extractor_version`, `normalization_version`) в dual-write; не повышать статус выше `EXTRACTED` автоматически без exact check. Сохранить существующую best-effort защиту (`suppress(Exception)`) только для legacy off-mode; в on-mode ошибки линковки должны приводить к review status/metric, не к silent data corruption. |
| `backend/app/validation/evidence.py` | `normalize()/verify_quote()` | Не менять алгоритм без версии; при необходимости только переиспользовать как reference. Каноническая нормализация для Phase 2B — через `SourceSpanResolver` (`norm_v1`). |
| `backend/app/verification/source_integrity.py` | `assert_quote_present()` | Не менять в Phase 2B; использовать новый `evidence_linking`/integrity path для trace. |
| `backend/app/config.py` | Settings | Добавить feature flags (default off) и лимиты backfill/batch. |
| `backend/app/db/repositories.py` / API schemas (только при необходимости) | — | Не менять публичные контракты. Если нужен read-only endpoint для debug, вынести в Phase 2C/отдельный тикет. |
| `backend/tests/test_case_facts.py`, `backend/tests/test_fact_extraction.py` | существующие тесты | Не ломать. Добавить новые тесты рядом, не переписывать смысл legacy assertions. |

### 2.3 Функции/классы, которые будут затронуты

Существующие:
- `case_evidence_trace._trace_enabled()`
- `case_evidence_trace._fact_rows_from_registry()`
- `case_evidence_trace._amount_items_from_pack()` / amount rows from registry path
- `case_evidence_trace._build_ingestion_link_index()`
- `case_evidence_trace._match_ingestion_span()`
- `case_evidence_trace.dual_write_evidence_pack()`
- `case_evidence_trace.dual_write_fact_registry()`
- `case_evidence_trace.dual_write_ingestion_spans()`
- `case_evidence_trace.reconcile_case_amounts()` (только совместимость: не менять бизнес-смысл)
- `fact_service.save_registry()`
- `fact_service.run_fact_job()` / `_run()` (только контекст/логирование, без изменения порядка)
- `CaseEvidenceIngestionService._build_page_rows()`
- `CaseEvidenceIngestionService._build_span_rows()`
- `CaseEvidenceIngestionService.ingest_registered_document()` (finalize block)
- `CaseEvidenceSpanRepository.add_many()/replace_for_case()/delete_for_case_source()/list_for_case()`
- `CaseFactRepository.replace_for_case_source()/list_for_case()`
- `CaseAmountItemRepository.replace_for_case_source()/list_for_case()`

Новые (план):
- `CaseFactEvidenceLinkRepository.replace_for_case_source()` / `upsert_many()` / `list_for_case()` / `list_for_fact()`
- `CaseAmountEvidenceLinkRepository.replace_for_case_source()` / `upsert_many()` / `list_for_case()`
- `EvidenceLinkingService.resolve_fact_evidence_links(...)`
- `EvidenceLinkingService.resolve_amount_evidence_links(...)`
- `EvidenceLinkingService.build_source_version(...)`
- `EvidenceLinkingService.validate_span_candidate(...)`
- `EvidenceLinkingService.backfill_case_links(...)` (или отдельный `scripts/` job)

## 3. Feature flags и default

Все новые флаги — в `backend/app/config.py`, default `False`, читаются через `get_settings()`; прямых env-check в бизнес-логике не плодить.

| Flag | Default | Назначение | Rollout |
|---|---:|---|---|
| `case_fact_evidence_linking_enabled` | `False` | Включает запись link-таблиц fact/amount -> evidence span. | dev -> shadow -> selected cases. |
| `case_evidence_integrity_enabled` | `False` | Включает `SourceSpanResolver`/`EvidenceIntegrityValidator` при dual-write ingestion/fact trace. | dev only после тестов. |
| `case_evidence_backfill_enabled` | `False` | Разрешает запуск backfill job/CLI. | manual only. |
| `case_evidence_versioning_enabled` | `False` | Пишет `source_version`/version metadata в trace rows. | dev/shadow. |
| `case_fact_legacy_evidence_ids_mirror_enabled` | `True` (после появления link-таблицы) | Дублирует IDs в legacy `evidence_span_ids` JSON для совместимости. | оставить on до Phase 11. |

Правила:
- При `case_fact_evidence_linking_enabled=False` не писать link-таблицы и не менять legacy dual-write.
- При `case_evidence_integrity_enabled=False` не выполнять strict resolve; spans/facts остаются `EXTRACTED` как сейчас.
- Никакой auto-verify/auto-confirm бизнес-факта: максимум `SOURCE_VERIFIED` для evidence span при exact match; fact `verification_status` не повышать выше `source_matched` без отдельного правила Phase 2C+.
- Флаги не меняют основной draft pipeline.

## 4. Тесты

### 4.1 Unit

- `test_evidence_linking_service.py`
  - exact quote+page -> resolved span, `match_mode=exact`, candidate `SOURCE_VERIFIED`.
  - normalized-only -> `REVIEW_REQUIRED`, не `SOURCE_VERIFIED`.
  - ambiguous -> `REVIEW_REQUIRED` + reason `ambiguous`.
  - missing source text/version -> `SOURCE_UNAVAILABLE`.
  - empty quote -> fail-closed (`REVIEW_REQUIRED`/`unsupported` по контракту), no crash.
  - fact source without quote -> fact получает `needs_review`/no link, legacy row не теряется.
- `test_source_span_resolver.py` / `test_evidence_integrity.py` / `test_page_anchor.py` / `test_document_versions.py` — существующие Phase 2A тесты должны остаться зелёными.
- `test_case_evidence_trace.py` (новые кейсы)
  - `_fact_rows_from_registry()` сохраняет legacy_source и готовит link candidates.
  - dual-write с выключенным флагом не вызывает resolver/не пишет links.
  - dual-write с включенным флагом пишет mirror `evidence_span_ids`.

### 4.2 Integration (SQLite)

- `test_case_fact_evidence_links.py`
  - create link fact->span, amount->span.
  - cascade delete case/fact/span.
  - unique constraint/idempotent upsert (no duplicates).
  - list by case/fact/span.
- `test_fact_trace_provenance_integration.py`
  - `dual_write_fact_registry()` при наличии matching ingestion span создаёт `case_fact_evidence_links`.
  - при отсутствии match link не создаётся, факт остаётся traceable с `needs_review`/legacy_source.
  - повторный запуск replace не плодит дубли.
  - reconciliation facts (`amount_reconciliation`) не требуют evidence links, но не ломают link pipeline.
- `test_ingestion_trace_provenance_integration.py`
  - ingestion сохраняет `DocumentSpan`/`CaseEvidenceSpan` как раньше.
  - при включенном versioning пишет `source_version`/metadata version.
  - при отсутствии offsets/quote mismatch статус evidence не повышается.
- `test_phase2b_backfill_idempotent.py`
  - старые факты без links получают links при однозначном match.
  - неоднозначные/без источника помечаются review, не автоподтверждаются.
  - второй прогон: 0 новых дублей, стабильные counts.

### 4.3 Regression

Обязательные существующие тесты:
- `backend/tests/test_case_facts.py`
- `backend/tests/test_fact_extraction.py`
- `backend/tests/test_evidence_validation.py`
- `backend/tests/test_case_evidence_api.py`
- `backend/tests/test_case_ingestion.py` / `test_case_ingestion_jobs.py` (если затронут ingestion path)
- `backend/tests/test_migration_smoke.py` или `scripts/migration_smoke.py`

Регрессия поведения:
- `/api/cases/*` и draft pipeline не меняют контракты.
- `FactRegistry.payload` snapshot по-прежнему сохраняется.
- legacy `evidence_span_ids` JSON остаётся заполненным (mirror) при включенном compat flag.
- `amount_reconciliation` не создаёт fake evidence links.

### 4.4 SQLite / Postgres

SQLite (обязательно в CI/dev):
- полный `pytest`.
- migration smoke: temp DB, `upgrade -> downgrade -> upgrade`.
- backfill test на file-based SQLite.

Postgres (обязательно до rollout на runtime):
- migration smoke на изолированной схеме/БД.
- integration subset: fact links, ingestion trace, backfill idempotency.
- проверка FK/cascade и uniqueness behaviour.

## 5. Backfill и идемпотентность

### 5.1 Источники backfill

- `case_evidence_spans` (source=`ingestion_span`, `evidence_pack`) — канонические evidence rows.
- `case_facts` (source=`fact_registry`, `amount_reconciliation`, др.) — legacy/trace факты.
- `case_amount_items` — денежные позиции.
- `document_spans`/`document_pages`/`document_manifests` — для восстановления source_version/page anchors.

### 5.2 Правила backfill

1. Обрабатывать по `case_id` батчами (например 100-500 cases / 1000 rows), с логом прогресса.
2. Идемпотентный ключ link-таблицы: `(case_id, fact_id, evidence_span_id, link_role)` unique.
3. Перед insert делать deterministic lookup; повторный запуск пропускает existing.
4. Для фактов использовать `legacy_source.quote + page/paragraph/source_ref` только как hint; link создавать только при однозначном match.
5. Если match ambiguous/absent/source unavailable — не создавать link, писать счётчик и review reason в metadata/отчёт backfill.
6. `evidence_span_ids` JSON обновлять mirror-режимом (union, sorted unique) только при compat flag.
7. Не удалять и не переписывать `FactRegistry.payload`, `legacy_source`, `normalized_value`.
8. Backfill запускается отдельной командой/job под `case_evidence_backfill_enabled=True`; не запускать автоматически при старте приложения.

### 5.3 Отчёт backfill

Сохранять machine-readable отчёт (JSON/log): `cases_scanned`, `facts_scanned`, `facts_linked`, `facts_unresolved`, `facts_ambiguous`, `amounts_linked`, `evidence_rows_updated`, `duplicates_skipped`, `errors`.

## 6. Rollback

### 6.1 Код/флаговый rollback (основной)

1. Выключить `case_fact_evidence_linking_enabled`, `case_evidence_integrity_enabled`, `case_evidence_backfill_enabled`, `case_evidence_versioning_enabled`.
2. Оставить `case_fact_legacy_evidence_ids_mirror_enabled=True`.
3. Перезапустить сервис; legacy dual-write продолжает работать как до Phase 2B.
4. Не удалять данные link-таблиц автоматически (для forensic/audit).

### 6.2 Миграционный rollback

- Только если нужно полностью откатить схему Phase 2B: `alembic downgrade -1` (или ревизия пакета).
- До downgrade убедиться, что новые флаги выключены и нет активных backfill jobs.
- Downgrade допустим, потому что изменения аддитивные (новые таблицы/nullable колонки/индексы).
- После downgrade legacy `case_facts.evidence_span_ids` и `FactRegistry` остаются источником совместимости.

### 6.3 Что нельзя делать при rollback

- Не удалять `case_facts`, `case_amount_items`, `case_evidence_spans`, `document_spans`.
- Не чистить `FactRegistry.payload`.
- Не запускать автоматический «fix» данных без отчёта.

## 7. Зависимости от Phase 1B / Event / Dispute

| Зависимость | Статус | Влияние на 2B |
|---|---|---|
| Phase 1B schema baseline / drift reconciliation | обязательный gate | Без чистого baseline Alembic/create_all нельзя безопасно добавлять migration. |
| Link-table migration packet (D5 M2.001 / LINK_TABLES_MIGRATION_PLAN) | обязательный для кода 2B | 2B код линковки опирается на `case_fact_evidence_links`/`case_amount_evidence_links`. |
| Phase 2A provenance modules | выполнено | Используются как библиотечные компоненты. |
| FACT_TRACE_INTEGRATION_PLAN.md | отсутствует | Нужно согласовать точные точки интеграции и ownership полей перед кодом. |
| Event models / identity | не блокирует 2B | 2B не создаёт events; только оставляет provenance hooks (`event_id` не требуется в этой фазе). |
| Dispute/Contradiction | не блокирует 2B | 2B поставляет evidence links, которые будут входом для Phase 4/5. |
| Claim Registry / CAP | не блокирует 2B | 2B не меняет draft/claim runtime. |

## 8. Риски и критерии pass/fail

### 8.1 Риски

| Риск | Уровень | Контроль |
|---|---|---|
| Неверная авто-линковка факта к span | высокий | exact-first, ambiguous->review, no link better than wrong link. |
| Молчаливое подавление ошибок (`suppress(Exception)`) скрывает деградацию | высокий | в on-mode писать structured metrics/audit и review status; в off-mode сохранить legacy best-effort. |
| Schema drift между ORM и Alembic | высокий | preflight + migration smoke + SQLite/Postgres tests. |
| Дубли link rows при повторном dual-write/backfill | средний | unique key + idempotent upsert/replace. |
| Расхождение JSON `evidence_span_ids` и link-table | средний | link-table canonical, JSON mirror, consistency test. |
| Производительность backfill на SQLite | средний | батчи, индексы, отдельный manual job. |
| Нормализованный match даст ложное подтверждение | средний | normalized never becomes auto-verified. |
| Слом legacy fact extraction/draft flow | высокий | feature flags off by default, regression suite, no API changes. |

### 8.2 Pass criteria

Phase 2B считается завершённой только если:
- migration smoke проходит на SQLite (`upgrade/downgrade/upgrade`) и на изолированной Postgres;
- новые link-таблицы создаются и используются при включенном flag;
- `dual_write_fact_registry()` создаёт evidence links для однозначных quote->span случаев;
- неоднозначные/неразрешённые случаи не автоподтверждаются и получают review/unresolved статус/причину;
- legacy `test_case_facts.py`, `test_fact_extraction.py`, `test_evidence_validation.py` зелёные;
- повторный backfill/dual-write идемпотентен (без дублей);
- основной draft pipeline не изменён.

### 8.3 Fail criteria (стоп-факторы)

- любой auto-merge/auto-confirm факта без evidence;
- линковка создаётся при ambiguous match без review;
- migration ломает существующие trace tables на SQLite;
- legacy draft/facts API регрессирует;
- backfill создаёт дубли или меняет смысл `FactRegistry.payload`.

## 9. Что нельзя делать

- Не ломать legacy: `CaseEvidenceSpan`, `CaseFact`, `CaseAmountItem`, `FactRegistry`, EvidencePack, `case_evidence_trace` dual-write off-mode.
- Не удалять и не переименовывать существующие колонки/таблицы в Phase 2B.
- Не делать автоподтверждение факта/события/спора без источника.
- Не повышать статус до `VERIFIED/SOURCE_VERIFIED/HUMAN_VERIFIED` при отсутствии exact provenance check (для human — только человек).
- Не привязывать факт к evidence по «похожему» тексту без однозначного результата; ambiguous = review.
- Не выдумывать offsets/page/bbox/source_version.
- Не менять основной draft pipeline, prompts, claim generation, или UI.
- Не добавлять PostgreSQL-only типы/операторы.
- Не запускать backfill автоматически на старте.

## 10. Краткое резюме

- Phase 2B интегрирует Phase 2A provenance-модули в существующий trace/fact ingestion, но только за feature flags и без изменений draft pipeline.
- Каноническая цель фазы: `CaseFact/CaseAmountItem -> CaseEvidenceSpan` через link-таблицы + проверяемый source span/version; legacy JSON `evidence_span_ids` остаётся mirror для совместимости.
- Порядок работ жёсткий: preflight/baseline -> модели -> миграция -> репозитории/сервис -> интеграция dual-write -> backfill -> тесты/регрессия -> rollout.
- Ключевые точки кода: `case_evidence_trace.py` (dual-write/resolve), `fact_service.py` (контекст/сохранение), `case_evidence_ingestion.py` (finalize/source_version), `models/entities.py` + `db/case_evidence.py` (аддитивные модели/репозитории).
- Безопасность по умолчанию: default off, exact-first, ambiguous/missing -> review, no auto-confirm, идемпотентный backfill, rollback через flags и reversible migration.
