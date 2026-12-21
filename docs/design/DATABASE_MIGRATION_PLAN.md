# Database Migration Plan (Phase 1, пакет D5)

Статус: проект (design-only). Код/миграции/тесты не менялись.
Дата: 2026-12-05.

## 0. Основание

- Текущие миграции: `backend/alembic/versions/*` (8 ревизий, последняя `c3f81a5b7d02_case_fact_registries.py`).
- Текущие модели: `backend/app/models/entities.py` (включая trace/legal сущности `DocumentManifest/Page/Span`, `CaseEvidenceSpan`, `CaseFact`, `CaseAmountItem`, `LegalAct/Provision/Edition/SourceSnapshot`, auth и др.).
- Репозитории: `backend/app/db/repositories.py`, `backend/app/db/case_evidence.py`.
- Alembic env: `backend/alembic/env.py` (`render_as_batch=is_sqlite(url)`, `compare_type=True`, URL из `app.config`).
- DB runtime: `backend/app/db/session.py` (SQLite/Postgres), bootstrap (`create_all` только для пустой БД без `alembic_version`).

**Важный факт (P0):** в текущих Alembic-ревизиях отсутствуют таблицы trace/legal слоя, которые уже есть в ORM-моделях (`document_manifests`, `document_pages`, `document_spans`, `case_evidence_spans`, `case_facts`, `case_amount_items`, `legal_*`, ingestion jobs/steps и часть поздних таблиц). Это означает риск schema drift между dev-`create_all` и Alembic-управляемыми БД. Phase 1 migration work должен начать с инвентаризации фактического состояния БД.

## 1. Принципы миграций (жёсткие)

1. **Только переносимые типы:** `Uuid`, `String`, `Text`, `Integer`, `Float`, `Boolean`, `Date`, `DateTime(timezone=True)`, `JSON`.
2. **Запрещено:** `JSONB`, `SERIAL/BIGSERIAL`, native PostgreSQL `Enum`, dialect-specific SQL в ORM-логике.
3. **SQLite batch обязателен** для изменений существующих таблиц (`op.batch_alter_table`) — уже включён в `env.py`, но в ревизиях всё равно использовать batch явно.
4. **FK и ondelete** задаются при создании таблиц; для SQLite runtime уже включён `PRAGMA foreign_keys=ON` (`session.py`).
5. **Индексы** создавать отдельными `op.create_index` / через batch; имена детерминированные (`ix_<table>_<cols>`, `uq_<table>_<cols>`).
6. **Никаких разрушительных изменений legacy** до завершения shadow/backfill и проверки обратимости.
7. **Новые фичи default off** (config flags), миграции данных — идемпотентные.

## 2. Порядок миграций по фазам

Ниже — целевой порядок. Номера ревизий условные; фактические ID задаются при реализации.

### Phase 1A — Schema baseline / drift reconciliation (P0)
Цель: привести Alembic-историю в соответствие с реально используемыми ORM-моделями.

- **M1.001_trace_ingestion_tables** (если отсутствуют в целевой БД): `document_manifests`, `document_ingestion_jobs`, `document_processing_steps`, `document_pages`, `document_spans`.
- **M1.002_trace_evidence_fact_tables**: `case_evidence_spans`, `case_facts`, `case_amount_items`.
- **M1.003_legal_registry_tables** (если отсутствуют): `legal_acts`, `legal_provisions`, `legal_editions`, `legal_source_snapshots`.
- **M1.004_missing_runtime_tables/cols reconciliation**: сверка моделей (`users/user_sessions/auth_events`, `draft_gap_answers`, `case_passports`, `case_deviations`, добавленные колонки в `cases/drafts/jobs/...`) с миграциями; только additive.
- Для каждой таблицы: PK UUID, FK, индексы, server_default `created_at/updated_at` где нужно для совместимости.

Риск: таблицы могли быть созданы `create_all` на dev SQLite. Миграции должны быть безопасны для «уже существует» сценария только через контролируемый preflight (не молчаливый try/except в upgrade).

### Phase 1B — Case Intelligence core (новые сущности, additive)
- **M1.010_case_analysis_packages**: `case_analysis_packages`.
- **M1.011_case_party_positions**: `case_party_positions` + link tables (`case_party_position_evidence_links`, `case_party_position_fact_links`).
- **M1.012_case_events_mentions**: `case_events`, `case_event_mentions`, `event_type_profiles`, `case_event_identity_decisions`, `case_event_merge_log`.
- **M1.013_case_disputes_links**: `case_disputes` + link tables (`case_dispute_position_links`, `case_dispute_fact_links`, `case_dispute_evidence_links`, `case_dispute_contradiction_links`).
- **M1.014_case_contradictions**: `case_contradictions`.
- **M1.015_case_claim_registry**: `case_claims` + link tables (`case_claim_facts`, `case_claim_evidence`, `case_claim_legal_refs`).
- **M1.016_fact_links**: `case_fact_evidence_links`, `case_fact_event_links`, `case_fact_amount_links` (до использования в Dispute/Contradiction).

### Phase 2 — Provenance hardening (additive)
- **M2.001_fact_evidence_links**: link tables `case_fact_evidence_links`, `case_amount_evidence_links` (переход от JSON `evidence_span_ids` к явным связям; JSON не удалять). Это первый шаг Phase 2: без него Dispute/Contradiction не могут опираться на факты.
- **M2.002_status_and_version_columns**: additive колонки для versioning (`source_version`/`verification_status`/`analysis_package_id` где нужно) через batch.
- **M2.003_indexes_for_resolution**: индексы для резолва offsets/hash/source.

### Phase 3+ (после Phase 1 дизайна/пилота)
- M3: backfill data migrations (отдельные ревизии/скрипты, идемпотентные).
- M4: ограничения/unique после очистки данных (например unique `(case_id, package_version)`, `(package_id, identity_key)`).
- M5: deprecation legacy read paths (без удаления таблиц).

## 3. Спецификация таблиц (Phase 1B, целевая)

Общий шаблон колонок:
- `id` UUID PK
- `case_id` UUID FK `cases.id` ON DELETE CASCADE, index
- доменные поля
- `metadata_json` JSON not null default `{}`
- `created_at` DateTime(tz) server_default now, not null
- `updated_at` DateTime(tz) server_default now, not null

### 3.1 case_analysis_packages
- `package_version` Integer not null
- `status` String(30) not null default `building`
- `source` String(40) not null default `shadow_v1`
- `pipeline_version` String(80) not null default `""`
- `input_hash` String(64) not null default `""`
- `fact_registry_id` UUID FK `case_fact_registries.id` ON DELETE SET NULL nullable
- `evidence_snapshot_hash` String(64) not null default `""`
- `summary` JSON not null default `{}`
- `quality_metrics` JSON not null default `{}`
- `limitations` JSON not null default `[]`
- `is_shadow` Boolean not null default `true`
- `built_by` String(40) not null default `system`
- `error` Text not null default `""`
- Индексы: `ix_case_analysis_packages_case_id`, `ix_case_analysis_packages_status`, unique `uq_case_analysis_packages_case_version(case_id, package_version)`.

### 3.2 case_party_positions
- `package_id` UUID FK `case_analysis_packages.id` ON DELETE CASCADE index
- `participant_name` String(300) default `""`
- `party_role` String(40) default `""`
- `position_type` String(40) not null
- `text` Text not null default `""`
- `normalized_text` Text not null default `""`
- `status` String(30) not null default `extracted`
- `confidence` Float nullable
- `source` String(40) not null default `""`
- `evidence_span_ids` JSON not null default `[]` (переходное)
- Индекс: `(package_id, party_role, position_type)`.

### 3.3 case_events / case_event_mentions
`case_events`:
- `package_id` FK CASCADE, `event_type` String(60), `title` String(300), `event_date` Date nullable, `date_from` Date nullable, `date_to` Date nullable, `date_precision` String(20), `actor` String(300), `object` String(300), `location` String(300), `status` String(30), `confidence` Float nullable, `identity_key` String(200), `attributes` JSON.
- Unique `(package_id, identity_key)` (после стабилизации ключа).

`case_event_mentions`:
- `package_id` FK CASCADE, `event_id` FK `case_events.id` CASCADE, `evidence_span_id` FK `case_evidence_spans.id` SET NULL, `document_span_id` FK `document_spans.id` SET NULL, `manifest_id` FK `document_manifests.id` SET NULL, `mentioned_date` Date nullable, `date_kind` String(30), `actor` String(300), `action` String(300), `object` String(300), `quote` Text, `confidence` Float nullable, `extraction_method` String(40), `status` String(30).
- Индексы: `event_id`, `evidence_span_id`, `(package_id, date_kind)`.

### 3.4 case_disputes + links
`case_disputes`:
- `package_id` FK CASCADE, `dispute_type` String(40), `subject` String(500), `description` Text, `status` String(40), `plaintiff_position_id` FK `case_party_positions.id` SET NULL, `defendant_position_id` FK `case_party_positions.id` SET NULL, `court_position` Text, `unresolved_questions` JSON default `[]`, `review_required` Boolean default false, `confidence` Float nullable.

Link tables (все с `id UUID PK`, timestamps, `case_id`, `package_id`/`dispute_id` FK CASCADE):
- `case_dispute_facts(dispute_id, fact_id FK case_facts SET NULL, role String(30))`
- `case_dispute_events(dispute_id, event_id FK case_events SET NULL, role String(30))`
- `case_dispute_evidence(dispute_id, evidence_span_id FK case_evidence_spans SET NULL, role String(30))`
- unique `(dispute_id, fact_id, role)` / аналоги.

### 3.5 case_contradictions
- `package_id` FK CASCADE
- `contradiction_type` String(40), `relation_type` String(40), `severity` String(20)
- `fact_id_a` FK `case_facts.id` SET NULL, `fact_id_b` FK `case_facts.id` SET NULL
- `evidence_span_id_a` FK `case_evidence_spans.id` SET NULL, `evidence_span_id_b` FK `case_evidence_spans.id` SET NULL
- `detection_method` String(40), `confidence` Float nullable
- `explanation` Text not null default `""`
- `status` String(30) not null default `detected`
- `review_required` Boolean not null default `true`
- Индексы: `(package_id, status)`, `(fact_id_a)`, `(fact_id_b)`.

### 3.6 case_claims + links
`case_claims`:
- `package_id` FK CASCADE nullable (pre-draft), `draft_id` FK `drafts.id` SET NULL nullable, `draft_version` Integer nullable
- `claim_kind` String(30), `text` Text, `normalized_text` Text
- `status` String(30) default `drafted`, `support_status` String(30) default `review_required`
- `source_section` String(120), `confidence` Float nullable, `review_required` Boolean default true

Links:
- `case_claim_facts(claim_id, fact_id, role)`
- `case_claim_evidence(claim_id, evidence_span_id, role)`
- `case_claim_legal_refs(claim_id, legal_provision_id FK legal_provisions SET NULL, legal_edition_id FK legal_editions SET NULL, law_document_id FK law_documents SET NULL, citation_text Text, relevance_note Text)`.

## 4. Backfill из legacy данных

Backfill выполняется отдельными идемпотентными задачами/скриптами (не в критическом пути startup), с feature flag.

### 4.1 FactRegistry / CaseFact / EvidenceItem -> canonical trace
1. **EvidenceItem -> CaseEvidenceSpan projection**: для каждого `evidence_items` создавать `case_evidence_spans` с `metadata_json.source='legacy_evidence_item'`, `metadata_json.legacy_evidence_item_id`, `status=review_required` если нет offsets.
2. **FactRegistry -> CaseFact enrichment**: читать последний (или все) `case_fact_registries`; для payload facts/amounts создавать/обновлять `case_facts`/`case_amount_items` только если нет эквивалента (`case_id+source+legacy_source.hash`).
3. **Evidence link resolution**: резолвить `legacy_source.page/quote/anchor` в `document_spans`/`document_chunks`; при успехе заполнять link-table/`evidence_span_ids`; при неуспехе не придумывать связь, ставить `review_required`.
4. **Amount reconciliation**: повторно запускать deterministic reconciliation (существующая логика) в режиме backfill.

### 4.2 CaseAnalysis -> CaseAnalysisPackage
1. Для дел с `case_analyses` создавать `case_analysis_packages` v1 (`source='migration'`, `is_shadow=true`, `summary.legacy_analysis=<json>`).
2. Маппить `claims/objections` в `case_party_positions` (best-effort, без LLM).
3. Маппить `disputed_facts/unresolved_questions` в `case_disputes` с `status=REVIEW_REQUIRED`.
4. Не удалять `case_analyses`.

### 4.3 Идемпотентность backfill
- Маркер в `metadata_json.backfill_key` / отдельная таблица `backfill_runs` (опционально).
- Уникальные бизнес-ключи для dedup.
- Повторный запуск не создаёт дубликаты и не затирает human-verified статусы.

## 5. Обратимость / rollback

### 5.1 Миграции схемы
- Каждая ревизия имеет `downgrade()`.
- Downgrade только для additive-таблиц/индексов/nullable-колонок, созданных в той же фазе.
- Не удалять legacy таблицы в downgrade/upgrade этой фазы.
- Перед применением в runtime-профиле: backup SQLite файла / Postgres dump.

### 5.2 Откат фич
- Feature flags off => код не читает новые таблицы.
- При ошибке backfill: остановить job, оставить legacy источником истины.
- При ошибке shadow-пакета: пометить `case_analysis_packages.status='failed'`, не влиять на draft generation.

### 5.3 Порядок rollback
1. Выключить флаги (`*_ENABLED=false`, shadow off/не использовать).
2. Остановить ingestion/analysis workers.
3. Откатить приложение на предыдущую версию.
4. Выполнить `alembic downgrade -1` только если новая схема не использовалась данными; иначе оставить схему и откатить только код (предпочтительно для additive migrations).

## 6. Feature flags (default off)

Добавлять только при реализации (Phase 1+), но план зафиксировать сейчас:

```env
CASE_INTELLIGENCE_ENABLED=false
CASE_INTELLIGENCE_SHADOW_MODE=true
EVIDENCE_REGISTRY_V2_ENABLED=false
FACT_REGISTRY_V2_ENABLED=false
EVENT_REGISTRY_ENABLED=false
DISPUTE_ANALYZER_ENABLED=false
CONTRADICTION_DETECTOR_ENABLED=false
CLAIM_REGISTRY_ENABLED=false
```

Правила:
- default off в `config.py` и `.env.example`.
- чтение только через `Settings`.
- shadow mode не меняет основной ответ draft pipeline.
- новый путь не может обходить существующий preflight/gate.

## 7. Тесты миграций (SQLite/Postgres)

### 7.1 SQLite (обязательно в CI/dev)
- `alembic upgrade head` на пустой SQLite.
- `alembic upgrade head` на SQLite с legacy данными (fixture с Case/CaseDocument/EvidenceItem/FactRegistry/CaseAnalysis).
- `alembic downgrade -1` / `base` (для безопасного диапазона) на тестовой БД.
- Smoke: ORM insert/select по новым таблицам.
- Проверка `PRAGMA foreign_keys=ON` и каскадного удаления.

### 7.2 Postgres (обязательно перед runtime-релизом)
- `upgrade head` на пустой Postgres.
- `upgrade head` на снимке production-like схемы.
- Проверка FK/индексов/уникальностей (`information_schema`, `pg_indexes`).
- Проверка timezones (`DateTime(timezone=True)`), UUID, JSON.

### 7.3 Drift/совместимость
- Тест сравнения metadata ORM и актуальной БД после `upgrade head` (нет missing columns/tables).
- Тест идемпотентности backfill (второй запуск = 0 новых дублей).
- Тест на отсутствие JSONB/SERIAL/native Enum в новых ревизиях (статическая проверка).

## 8. Проверки перед merge/применением

```powershell
cd backend
.venv\Scripts\python.exe -m pytest
.venv\Scripts\ruff.exe check app tests
.venv\Scripts\mypy.exe app
.venv\Scripts\python.exe -m alembic upgrade head
.venv\Scripts\python.exe -m alembic downgrade -1
.venv\Scripts\python.exe -m alembic upgrade head
```

Дополнительно: `git diff`, проверка `docs/`, отсутствие изменений runtime pipeline.

## 9. Риски и ограничения

| Риск | Уровень | Митигация |
|---|---|---|
| Schema drift (модели есть, Alembic-миграций нет) | высокий | Phase 1A reconciliation до новых сущностей; тест upgrade на пустой БД |
| Дублирующие сущности Document/Manifest | высокий | не создавать третью сущность; закрепить контракт `case_document_id` + backfill правила |
| Потеря provenance при backfill | высокий | no-fabrication: при неполном резолве `review_required`, не генерировать offsets |
| Долгие/неатомарные backfill на SQLite | средний | батчи, идемпотентность, отдельный job, resume marker |
| Блокировки SQLite при миграции/записи | средний | короткие транзакции, WAL уже включён, избегать тяжёлых data migrations в startup |
| Расхождение SQLite/Postgres поведения | средний | прогон обоих диалектов, переносимые типы, без JSON SQL-фильтров в коде |
| Неконсистентные статусы (строки) | средний | Pydantic/константы в коде, тесты валидаторов |
| Рост JSON-полей | низк/средн | лимиты, вынос больших артефактов в files/runs artifacts |
| Неправильный rollback данных | высокий | additive-only, backup перед применением, legacy остаётся источником истины |

Ограничение: текущая среда/аудит не подтверждает наличие Alembic-истории для trace/legal таблиц; перед созданием M1.001+ нужно выполнить фактическую сверку `alembic current`/`inspect()` на целевых БД (dev SQLite и runtime Postgres).
