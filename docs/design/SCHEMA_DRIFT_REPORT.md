# Schema Drift Report (Phase 1A baseline)

> **Обновление после отчёта:** baseline реализован ревизиями
> `c0d1e2f3a4b5` (`drafts.document_kind`) и `8c79e5eefc4b` (17 таблиц + колонки
> `cases/jobs`). `alembic upgrade head`, `alembic check` и `downgrade base`
> проходят на SQLite. Детали — `docs/design/PHASE_1A_REPORT.md`.

Дата: 2026-12-05  
Статус: read-only аудит (код/миграции не менялись)

## Область проверки

Проверены:
- `backend/app/models/entities.py` (ORM, `Base.metadata`)
- `backend/app/models/__init__.py`, `backend/app/models/hardware.py` (модели данных; hardware — dataclass, не ORM-таблица)
- `backend/app/db/case_evidence.py` (репозитории trace/legal таблиц)
- `backend/app/db/session.py`, `backend/app/db/bootstrap.py` (create_all / drift-check / Alembic hint)
- `backend/alembic/env.py`
- `backend/alembic/versions/*.py` (все ревизии)
- `docs/design/DATABASE_MIGRATION_PLAN.md`
- `docs/design/CASE_INTELLIGENCE_DATA_MODEL.md`

Интроспекция ORM выполнена локально (read-only): `from app.models.entities import Base; Base.metadata.tables` (35 таблиц). Внешние БД не подключались, файлы проекта не менялись.

## 1. Список ORM-таблиц и покрытие Alembic

Легенда покрытия: **Да** — таблица/ключевая структура создаётся миграцией(ями) Alembic; **Частично** — таблица есть в Alembic, но есть расхождения колонок/индексов/ограничений с ORM; **Нет** — `create_table` в Alembic отсутствует.

| ORM-таблица (`__tablename__`) | ORM-класс | create_table в Alembic | Покрытие |
|---|---|---|---|
| `audit_entries` | `AuditEntry` | `20261007_1810_0c875f68a577_initial_schema.py` | Да |
| `auth_events` | `AuthEvent` | не найдено | Нет |
| `case_amount_items` | `CaseAmountItem` | не найдено | Нет |
| `case_analyses` | `CaseAnalysis` | `20261007_1810_..._initial_schema.py` | Да |
| `case_deviations` | `CaseDeviation` | `9c2f1a7d4b60_passport_and_deviations.py` | Частично |
| `case_documents` | `CaseDocument` | `20261007_1810_..._initial_schema.py` | Да |
| `case_evidence_spans` | `CaseEvidenceSpan` | не найдено | Нет |
| `case_fact_registries` | `CaseFactRegistry` | `20261106_1200_c3f81a5b7d02_case_fact_registries.py` | Да |
| `case_facts` | `CaseFact` | не найдено | Нет |
| `case_passports` | `CasePassport` | `9c2f1a7d4b60_passport_and_deviations.py` | Частично |
| `cases` | `Case` | `20261007_1810_..._initial_schema.py` (+ alter-миграции) | Частично |
| `court_decisions` | `CourtDecision` | `20261007_1810_..._initial_schema.py` | Да |
| `document_chunks` | `DocumentChunk` | `20261007_1810_..._initial_schema.py` | Да |
| `document_ingestion_jobs` | `DocumentIngestionJob` | не найдено | Нет |
| `document_manifests` | `DocumentManifest` | не найдено | Нет |
| `document_pages` | `DocumentPage` | не найдено | Нет |
| `document_processing_steps` | `DocumentProcessingStep` | не найдено | Нет |
| `document_spans` | `DocumentSpan` | не найдено | Нет |
| `draft_gap_answers` | `DraftGapAnswer` | не найдено | Нет |
| `draft_versions` | `DraftVersion` | `20261007_1810_..._initial_schema.py` | Да |
| `drafts` | `Draft` | `20261007_1810_..._initial_schema.py` (+ alter-миграции) | Частично |
| `evidence_items` | `EvidenceItem` | `20261007_1810_..._initial_schema.py` | Да |
| `feedback` | `Feedback` | не найдено | Нет |
| `feedback_samples` | `FeedbackSample` | `20261007_1810_..._initial_schema.py` | Да |
| `jobs` | `Job` | `20261104_1200_d4f1a7c93b20_jobs_table.py` (+ alter-миграции) | Частично |
| `judgment_templates` | `JudgmentTemplate` | `20261007_1810_..._initial_schema.py` | Да |
| `law_documents` | `LawDocument` | `20261007_1810_..._initial_schema.py` | Да |
| `legal_acts` | `LegalAct` | не найдено | Нет |
| `legal_editions` | `LegalEdition` | не найдено | Нет |
| `legal_provisions` | `LegalProvision` | не найдено | Нет |
| `legal_source_snapshots` | `LegalSourceSnapshot` | не найдено | Нет |
| `participants` | `Participant` | `20261007_1810_..._initial_schema.py` | Да |
| `user_sessions` | `UserSession` | не найдено | Нет |
| `users` | `User` | не найдено | Нет |
| `verifications` | `Verification` | `20261007_1810_..._initial_schema.py` (+ alter) | Да |

Итого: 35 ORM-таблиц. Покрыты create_table в Alembic: 18. Частично покрыты (есть create_table, но есть дрифт): 5 (`cases`, `drafts`, `jobs`, `case_passports`, `case_deviations`). Отсутствуют в Alembic: 17.

## 2. Отсутствующие/частичные таблицы: колонки/индексы/FK/уникальности

### 2.1 Таблицы, полностью отсутствующие в Alembic (нет create_table)

| Таблица | Колонки (ORM) | FK (ORM) | Индексы/уникальности (ORM) | Риск |
|---|---|---|---|---|
| `auth_events` | id UUID PK, user_id UUID NULL, username VARCHAR(150), event_type VARCHAR(60), success BOOL, ip VARCHAR(64), detail JSON, created_at/updated_at | `user_id -> users.id ON DELETE SET NULL` | `ix_auth_events_user_id` | Нет таблицы на чистой Alembic-БД; auth-аудит сломается. |
| `case_amount_items` | id UUID PK, case_id UUID NOT NULL, value_minor_units INT, currency VARCHAR(3), amount_type VARCHAR(60), source_role VARCHAR(60), claimant_id UUID NULL, period_from/to DATE NULL, included_in_total_id UUID NULL, status VARCHAR(30), evidence_span_ids JSON, legal_basis JSON, metadata_json JSON, created/updated | `case_id -> cases.id CASCADE`; `included_in_total_id -> case_amount_items.id SET NULL` | `ix_case_amount_items_case_id` | Trace/legal данные сумм не сохранятся на Alembic-БД. |
| `case_evidence_spans` | id UUID PK, case_id UUID, document_id UUID NULL, manifest_id UUID NULL, page_id UUID NULL, span_id UUID NULL, chunk_id UUID NULL, source_ref VARCHAR(500), page_number INT NULL, page_label VARCHAR(100), char_start/end INT NULL, quote TEXT, text_hash VARCHAR(64), extraction_method VARCHAR(40), confidence FLOAT NULL, status VARCHAR(30), metadata_json JSON, created/updated | `case_id->cases CASCADE`; `document_id->case_documents SET NULL`; `manifest_id->document_manifests SET NULL`; `page_id->document_pages SET NULL`; `span_id->document_spans SET NULL`; `chunk_id->document_chunks SET NULL` | `ix_case_evidence_spans_case_id` | Ключевая trace-таблица Phase 1 отсутствует в миграциях. |
| `case_facts` | id UUID PK, case_id UUID, fact_type VARCHAR(80), normalized_value JSON, party_role VARCHAR(40) NULL, event_date DATE NULL, status VARCHAR(30), confidence FLOAT NULL, source VARCHAR(40), evidence_span_ids JSON, legacy_source JSON, metadata_json JSON, created/updated | `case_id -> cases.id CASCADE` | `ix_case_facts_case_id` | Канонические факты не сохранятся на Alembic-БД. |
| `document_ingestion_jobs` | id UUID PK, case_id UUID, manifest_id UUID NULL, scope VARCHAR(30), step VARCHAR(80), status VARCHAR(30), attempts INT, max_attempts INT, lease_owner VARCHAR(160), lease_until DT NULL, started_at/finished_at DT NULL, error TEXT, payload JSON, result JSON, created/updated | `case_id->cases CASCADE`; `manifest_id->document_manifests CASCADE` | `ix_document_ingestion_jobs_case_id` | Очередь ingestion не работает на Alembic-БД. |
| `document_manifests` | id UUID PK, case_id UUID, original_filename VARCHAR(500), stored_filename VARCHAR(500), storage_path TEXT, media_type VARCHAR(150), source_hash VARCHAR(64), file_size INT, status VARCHAR(30), is_duplicate BOOL, document_version INT, metadata_json JSON, case_document_id UUID NULL, page_count INT NULL, extractor_version VARCHAR(80), ocr_version VARCHAR(80), embedding_model VARCHAR(160) NULL, error TEXT, created/updated | `case_id->cases CASCADE`; `case_document_id->case_documents SET NULL` | `ix_document_manifests_case_id`, `ix_document_manifests_source_hash` | Базовая trace-таблица отсутствует. |
| `document_pages` | id UUID PK, case_id UUID, manifest_id UUID, case_document_id UUID NULL, page_number INT, page_label VARCHAR(100), text TEXT, text_hash VARCHAR(64), extraction_method VARCHAR(40), ocr_confidence FLOAT NULL, needs_review BOOL, metadata_json JSON, created/updated | `case_id->cases CASCADE`; `manifest_id->document_manifests CASCADE`; `case_document_id->case_documents SET NULL` | `ix_document_pages_case_id` | Страницы/текстовая привязка отсутствуют. |
| `document_processing_steps` | id UUID PK, job_id UUID, manifest_id UUID NULL, step VARCHAR(80), status VARCHAR(30), attempt INT, started_at/finished_at DT NULL, error TEXT, details JSON, created/updated | `job_id->document_ingestion_jobs CASCADE`; `manifest_id->document_manifests SET NULL` | индексов нет (только PK) | История шагов ingestion отсутствует. |
| `document_spans` | id UUID PK, case_id UUID, manifest_id UUID, case_document_id UUID NULL, page_id UUID NULL, chunk_index INT NULL, page_number INT NULL, page_label VARCHAR(100), char_start/end INT NULL, bbox JSON NULL, quote TEXT, text_hash VARCHAR(64), extractor_version VARCHAR(80), metadata_json JSON, created/updated | `case_id->cases CASCADE`; `manifest_id->document_manifests CASCADE`; `case_document_id->case_documents SET NULL`; `page_id->document_pages SET NULL` | `ix_document_spans_case_id` | Span-уровень provenance отсутствует. |
| `draft_gap_answers` | id UUID PK, draft_id UUID, gap_id VARCHAR(80), answer VARCHAR(4000), created/updated | `draft_id->drafts CASCADE` | `ix_draft_gap_answers_draft_id` | Ответы на gap-вопросы не сохранятся на Alembic-БД. |
| `feedback` | id UUID PK, case_id UUID NULL, draft_id UUID NULL, draft_version INT, rating INT, verdict VARCHAR(20), section_name VARCHAR(200), comment TEXT, author_role VARCHAR(30), author_name VARCHAR(200), model_name VARCHAR(100), draft_text TEXT, is_anonymized BOOL, created/updated | `case_id->cases SET NULL`; `draft_id->drafts SET NULL` | `ix_feedback_draft_id`, `ix_feedback_author_role`, `ix_feedback_case_id`, `ix_feedback_verdict` | Новый feedback не сохраняется (в Alembic есть только `feedback_samples`). |
| `legal_acts` | id UUID PK, act_id VARCHAR(160) UNIQUE, jurisdiction VARCHAR(20), act_type VARCHAR(40), code VARCHAR(40), act_number VARCHAR(100), act_date DATE NULL, title TEXT, source_metadata JSON, created/updated | нет | `ix_legal_acts_code`, unique `act_id` | Legal registry отсутствует. |
| `legal_editions` | id UUID PK, provision_id UUID, edition_id VARCHAR(200) UNIQUE, effective_from/to DATE NULL, consolidation_status VARCHAR(60), source_status VARCHAR(60), history_available BOOL, source_name VARCHAR(200), source_url TEXT, source_artifact_sha256 VARCHAR(64), retrieved_at DT, extractor_version VARCHAR(80), record_hash VARCHAR(64), limitations JSON, metadata JSON, created/updated | `provision_id->legal_provisions CASCADE` | `ix_legal_editions_provision_id`, unique `edition_id` | Редакции норм отсутствуют. |
| `legal_provisions` | id UUID PK, act_id UUID, provision_id VARCHAR(200) UNIQUE, article VARCHAR(80), part/point/paragraph VARCHAR NULL, text TEXT, text_hash VARCHAR(64), metadata JSON, created/updated | `act_id->legal_acts CASCADE` | `ix_legal_provisions_act_id`, unique `provision_id` | Нормы отсутствуют. |
| `legal_source_snapshots` | id UUID PK, snapshot_id VARCHAR(160) UNIQUE, provider VARCHAR(80), retrieved_at DT, manifest_hash VARCHAR(64), coverage_stats JSON, limitations JSON, metadata JSON, created/updated | нет | unique `snapshot_id` | Снимки legal-источников отсутствуют. |
| `user_sessions` | id UUID PK, user_id UUID, token_hash VARCHAR(64) UNIQUE, csrf_token VARCHAR(120), expires_at DT, revoked_at DT NULL, ip VARCHAR(64), user_agent VARCHAR(300), created/updated | `user_id->users.id CASCADE` | `ix_user_sessions_user_id`, unique `token_hash` | Сессии auth не сохранятся. |
| `users` | id UUID PK, username VARCHAR(150) UNIQUE, display_name VARCHAR(200), role VARCHAR(40), password_hash TEXT, is_active BOOL, created/updated | нет | unique index `ix_users_username` | Пользователи auth не сохранятся. |

### 2.2 Таблицы, частично покрытые Alembic

| Таблица | Что есть в Alembic | Что есть в ORM, но не покрыто/расходится | Риск |
|---|---|---|---|
| `cases` | Создана в `0c875f68a577`; `student_code` добавлен в `9b3e64d1c7aa`; `is_archived` добавлен в `c71d5aa40e63`. | В ORM есть `filing_date DATE NULL` (`entities.py`, `Case.filing_date`) — миграции добавления не найдено. В ORM есть `owner_id UUID NULL FK users.id ON DELETE SET NULL` + `ix_cases_owner_id` — миграции не найдено. | На Alembic-БД возможны ошибки чтения/записи `cases.filing_date`/`owner_id` при ORM-запросах. `owner_id` также зависит от отсутствующей таблицы `users`. |
| `drafts` | Создана в `0c875f68a577`; `document_kind` добавлен в `c0d1e2f3a4b5`; `9c2f1a7d4b60` создаёт unique index `uq_drafts_case_kind(case_id, document_kind)` и делает UPDATE по `template_name`. | В ORM задекларирован только индекс `ix_drafts_document_kind` (non-unique) и нет `UniqueConstraint/unique index` на `(case_id, document_kind)` (`entities.py`, `Draft.__table_args__` отсутствует). | Дрифт метаданных: миграция создаёт уникальность, которой нет в ORM-модели. Возможны неожиданные UniqueViolation при insert или расхождение автогенерации Alembic. |
| `jobs` | Создана в `d4f1a7c93b20`; `attempts` добавлен в `a1c7f3e9d240`; `kind` + `ix_jobs_kind` добавлен в `c3f81a5b7d02`. | В ORM есть `payload JSON NOT NULL default={}` (`entities.py`, `Job.payload`) — миграции добавления не найдено. | На Alembic-БД запись/чтение job payload может падать (`no such column` / отсутствующее поле). |
| `case_passports` | Создана в `9c2f1a7d4b60` (колонки: case_id, schema_id, mode, status, payload, issues, source, timestamps; `uq_case_passports_case` unique(case_id); `ix_case_passports_case`). | ORM (`CasePassport`) объявляет `case_id` как unique + index (`ix_case_passports_case_id`, unique) и отдельный `ix_case_passports_status`; имена/состав индексов/ограничений расходятся с миграцией. | Функционально близко, но есть schema drift по именам/индексам (autogenerate шум, возможные отличия в проверках/ожиданиях). |
| `case_deviations` | Создана в `9c2f1a7d4b60` (`ix_case_deviations_case`). | ORM ожидает `ix_case_deviations_case_id` (имя индекса по convention/column naming отличается). | Мягкий drift имён индексов. |

## 3. Trace/legal таблицы (отдельно)

Требуемый фокус: `document_manifests`, `document_pages`, `document_spans`, `case_evidence_spans`, `case_facts`, `case_amount_items`, `legal_*`.

| Таблица | ORM | Alembic create_table | Статус | Что не покрыто |
|---|---|---|---|---|
| `document_manifests` | есть (`DocumentManifest`) | не найдено | Нет | Вся таблица: колонки, FK (`cases`, `case_documents`), индексы `ix_document_manifests_case_id`, `ix_document_manifests_source_hash`. |
| `document_pages` | есть (`DocumentPage`) | не найдено | Нет | Вся таблица: FK (`cases`, `document_manifests`, `case_documents`), индекс `ix_document_pages_case_id`. |
| `document_spans` | есть (`DocumentSpan`) | не найдено | Нет | Вся таблица: FK (`cases`, `document_manifests`, `case_documents`, `document_pages`), индекс `ix_document_spans_case_id`. |
| `case_evidence_spans` | есть (`CaseEvidenceSpan`) | не найдено | Нет | Вся таблица: FK на cases/case_documents/document_manifests/document_pages/document_spans/document_chunks, индекс `ix_case_evidence_spans_case_id`. |
| `case_facts` | есть (`CaseFact`) | не найдено | Нет | Вся таблица: FK (`cases`), индекс `ix_case_facts_case_id`, JSON-поля. |
| `case_amount_items` | есть (`CaseAmountItem`) | не найдено | Нет | Вся таблица: FK (`cases`, self `included_in_total_id`), индекс `ix_case_amount_items_case_id`. |
| `legal_acts` | есть (`LegalAct`) | не найдено | Нет | Вся таблица: unique `act_id`, индекс `ix_legal_acts_code`. |
| `legal_provisions` | есть (`LegalProvision`) | не найдено | Нет | Вся таблица: FK (`legal_acts`), unique `provision_id`, индекс `ix_legal_provisions_act_id`. |
| `legal_editions` | есть (`LegalEdition`) | не найдено | Нет | Вся таблица: FK (`legal_provisions`), unique `edition_id`, индекс `ix_legal_editions_provision_id`. |
| `legal_source_snapshots` | есть (`LegalSourceSnapshot`) | не найдено | Нет | Вся таблица: unique `snapshot_id`. |

Дополнительно связанные trace-таблицы (не в списке, но блокируют тот же контур): `document_ingestion_jobs`, `document_processing_steps` — тоже отсутствуют в Alembic.

## 4. Таблицы в Alembic, но отсутствующие в ORM

По результату сравнения `create_table` в миграциях и `Base.metadata.tables`: **не найдено**.

Все таблицы, создаваемые миграциями (`cases`, `court_decisions`, `feedback_samples`, `judgment_templates`, `law_documents`, `audit_entries`, `case_analyses`, `case_documents`, `drafts`, `evidence_items`, `participants`, `document_chunks`, `draft_versions`, `verifications`, `jobs`, `case_fact_registries`, `case_passports`, `case_deviations`) присутствуют в ORM.

Примечание: исторически в Alembic создаётся `feedback_samples`, а в ORM есть и `feedback_samples`, и новая `feedback` (обратный случай: ORM есть, миграции нет).

## 5. Риск `create_all` vs Alembic

### Как устроено сейчас (факты кода)

- `backend/app/db/session.py`: `create_all()` делает `Base.metadata.create_all()`; docstring прямо говорит, что это тестовый/dev путь и что `create_all` не умеет мигрировать существующую схему.
- `backend/app/db/bootstrap.py`: `schema_needs_creation()` возвращает `True` только если таблиц вообще нет и нет `alembic_version`; если `alembic_version` есть — `create_all` пропускается. `check_schema_drift()` сравнивает только отсутствующие колонки в уже существующих таблицах (не ловит отсутствующие таблицы/индексы/FK/типы/уникальности/лишние объекты).
- `backend/alembic/env.py`: `target_metadata = Base.metadata`, `render_as_batch=is_sqlite(url)`, `compare_type=True`, URL берётся из `app.config` (`build_database_url`).

### Риск на чистой БД

- Если поднимать чистую БД через `alembic upgrade head`, будут созданы только таблицы/колонки, описанные миграциями. Отсутствующие в Alembic ORM-таблицы (trace/legal/auth/feedback/draft_gap_answers и др., см. раздел 1) **не будут созданы**. Любой код, обращающийся к ним (например репозитории в `backend/app/db/case_evidence.py`), упадёт с ошибкой отсутствующей таблицы/колонки.
- Если поднимать чистую БД через `create_all` (bootstrap/dev), будут созданы все ORM-таблицы сразу, но **без alembic_version**. Дальнейший `alembic upgrade head` на такой БД опасен: миграции попытаются `create_table`/`add_column` уже существующих объектов.

### Риск на существующей БД

- **DB создана Alembic ранее**: `alembic_version` есть, bootstrap `create_all` не запускает. Но ORM уже содержит таблицы/колонки, которых нет в миграциях (`cases.filing_date`, `cases.owner_id`, `jobs.payload`, `feedback`, `draft_gap_answers`, trace/legal/auth таблицы). Это даёт runtime-ошибки `no such column` / `no such table` при включении соответствующих путей.
- **DB создана `create_all`**: таблицы могут соответствовать ORM, но история Alembic отсутствует/не синхронизирована. `check_schema_drift()` может не показать проблему (он проверяет только missing columns в существующих таблицах). Попытка "просто применить миграции" приведёт к конфликтам DDL.
- **Смешанный случай** (часть таблиц от Alembic, часть догнаны вручную/`create_all`): высокий риск неидемпотентных падений миграций и скрытого дрейфа индексов/ограничений (`case_passports`, `drafts` unique index).

## 6. Предлагаемый baseline-порядок (Phase 1A -> Phase 1B)

Цель: сделать Alembic единственным источником истины для схемы, без ломки существующих dev/SQLite данных.

### Порядок

1. **Зафиксировать baseline (без destructive операций)**:
   - Классифицировать окружения: `alembic-only`, `create_all-only`, `mixed`.
   - Для `alembic-only` существующих БД: довести миграциями до ORM.
   - Для `create_all-only` БД: **не** запускать `upgrade head` вслепую; использовать `alembic stamp` только после подтверждения, что структура соответствует конкретной ревизии.
2. **M1.001 (P0, trace ingestion)**: `document_manifests`, `document_ingestion_jobs`, `document_processing_steps`, `document_pages`, `document_spans` (FK/индексы как в ORM).
3. **M1.002 (P0, trace evidence/facts)**: `case_evidence_spans`, `case_facts`, `case_amount_items`.
4. **M1.003 (P1, legal registry)**: `legal_acts`, `legal_provisions`, `legal_editions`, `legal_source_snapshots`.
5. **M1.004 (P0/P1, reconciliation)**: additive-миграции для дрифта существующих таблиц:
   - `cases.filing_date`, `cases.owner_id` + `ix_cases_owner_id` + FK -> `users.id` (с учётом порядка создания `users`).
   - `jobs.payload`.
   - `drafts`: привести уникальность `(case_id, document_kind)` к одному контракту (ORM + миграция).
   - `case_passports`/`case_deviations`: выровнять имена индексов/уникальностей с ORM (или наоборот) через batch-миграцию.
   - auth/runtime таблицы, отсутствующие в Alembic: `users`, `user_sessions`, `auth_events`, `draft_gap_answers`, `feedback` (решение о включении по фактическому runtime-контуру).
6. **Только после M1.001-M1.004**: Phase 1B migrations из `DATABASE_MIGRATION_PLAN.md` (case_analysis_packages/party_positions/events/disputes/contradictions/claims/links).

### Что можно stamp, что нельзя

| Сценарий | Можно `alembic stamp`? | Условие |
|---|---|---|
| Чистая БД без таблиц | Нет | Нужно `alembic upgrade head` после появления полного baseline. |
| Существующая БД, созданная Alembic, на ревизии `9c2f1a7d4b60` (head по коду) | Да (как факт текущей ревизии) | Только если фактически применены все 9 ревизий цепочки. |
| Существующая БД, созданная `create_all` и полностью совпадающая с текущим ORM | Условно (опасно) | Только после ручной проверки схемы и осознанного выбора целевой ревизии; перед этим нужен отдельный baseline-решение. Слепой stamp на `head` без reconciliation-мов создаст ложную историю. |
| Существующая БД с частичным/неизвестным дрейфом | Нет | Сначала schema diff/preflight, затем additive reconciliation миграции. |

**Нельзя:** stamp-ить неизвестную/`create_all` БД до head без доказанного соответствия; нельзя делать destructive downgrade/drop для выравнивания; нельзя использовать `create_all` как замену Alembic в окружении с миграционной историей.

## 7. Команды проверки (без разрушительных операций)

Команды ниже — для диагностики/планирования. Не выполнять на production без бэкапа; destructive-команды (`downgrade base`, drop) не использовать.

```powershell
# 1) Граф ревизий и heads (локально, без БД)
cd D:\courtdraft-ai-t1079\backend
$env:PYTHONPATH='D:\courtdraft-ai-t1079\backend'
python -c "from alembic.config import Config; from alembic.script import ScriptDirectory; s=ScriptDirectory.from_config(Config('alembic.ini')); print('heads=', s.get_heads()); print('bases=', s.get_bases())"

# 2) Текущая ревизия БД (read-only)
python -m alembic current

# 3) История
python -m alembic history --verbose

# 4) SQL-план upgrade без применения (offline SQL output)
python -m alembic upgrade head --sql > ..\artifacts\alembic_upgrade_head.sql

# 5) Проверка ORM metadata (read-only)
python -c "from app.models.entities import Base; print(len(Base.metadata.tables)); print(sorted(Base.metadata.tables))"

# 6) Проверка соответствия таблиц ORM vs ожидаемых Alembic-таблиц (read-only скрипт/интерактив)
# Сравнить Base.metadata.tables с таблицами после upgrade на чистой временной SQLite-копии вне проекта.

# 7) Тесты/линт (после будущих изменений схемы, не в этом аудите)
cd D:\courtdraft-ai-t1079\backend
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\ruff.exe check app tests
.\.venv\Scripts\mypy.exe app
```

Запрещённые/опасные для baseline-выравнивания действия (не выполнять без отдельного решения): `alembic downgrade base`, удаление `alembic_version`, ручной `drop table`, запуск `create_all` поверх мигрированной БД, `stamp head` на неизвестной схеме.

## 8. Итоговая таблица P0/P1/P2

| Приоритет | Проблема | Факт/путь | Блокирует Phase 1B | Рекомендация |
|---|---|---|---|---|
| P0 | Trace ingestion таблицы отсутствуют в Alembic | ORM: `document_manifests/pages/spans/ingestion_jobs/processing_steps` в `backend/app/models/entities.py`; миграции create_table не найдены | Да | Добавить M1.001. Без этого trace-контур Phase 1 не поднимется на Alembic-БД. |
| P0 | Trace evidence/fact таблицы отсутствуют в Alembic | ORM: `case_evidence_spans`, `case_facts`, `case_amount_items`; миграции create_table не найдены | Да | Добавить M1.002. Блокирует provenance/fact-linking/claim registry. |
| P0 | Дрифт колонок в уже мигрированных таблицах | `cases.filing_date`, `cases.owner_id` есть в ORM, нет в миграциях; `jobs.payload` есть в ORM, нет в миграциях | Да (частично) | Additive reconciliation миграции до Phase 1B. Иначе ORM-запросы падают на Alembic-БД. |
| P0 | `create_all`/Alembic дают расходящиеся состояния | `backend/app/db/bootstrap.py` + `session.py` + `alembic/env.py` | Да | Зафиксировать единый bootstrap-путь: Alembic для schema, `create_all` только для изолированных тестов/явного dev-режима с понятным stamp-процессом. |
| P1 | Legal registry отсутствует в Alembic | ORM: `legal_acts/provisions/editions/source_snapshots`; миграций нет | Частично | Нужен M1.003 до включения legal registry/edition-aware проверки. |
| P1 | Auth/runtime таблицы отсутствуют в Alembic | ORM: `users`, `user_sessions`, `auth_events`; миграций нет | Частично | Добавить в reconciliation, если auth включается в целевом контуре. |
| P1 | `feedback`/`draft_gap_answers` отсутствуют в Alembic | ORM есть; в миграциях только `feedback_samples` | Частично | Добавить таблицы или явно зафиксировать как неиспользуемые в Phase 1B. |
| P1 | Дрифт индексов/уникальностей `drafts`/`case_passports`/`case_deviations` | `9c2f1a7d4b60` создаёт `uq_drafts_case_kind`, но ORM его не объявляет; имена индексов passport/deviation расходятся | Нет (но риск) | Выровнять ORM и миграции до автогенерации следующих ревизий. |
| P2 | `check_schema_drift()` ловит не все классы дрейфа | `backend/app/db/bootstrap.py` проверяет только missing columns в существующих таблицах | Нет | После baseline расширить проверку (missing tables/indexes/FKs) или полагаться на Alembic preflight. |
| P2 | Исторический шум кодировки комментариев в старых миграциях/моделях | Наблюдается в выводе некоторых файлов в PowerShell/чтении | Нет | Не блокирует схему; не трогать в Phase 1A, чтобы не смешивать смысловые изменения. |

## 9. Что блокирует Phase 1B

Phase 1B (case_analysis_packages/party_positions/events/disputes/contradictions/claims/links по `DATABASE_MIGRATION_PLAN.md`) **нельзя безопасно начинать** до закрытия P0:

1. Нет Alembic-baseline для trace-таблиц, на которые будут ссылаться Phase 1B сущности (`case_evidence_spans`, `document_spans`, `case_facts`, `case_amount_items`).
2. Есть дрифт уже существующих мигрированных таблиц (`cases.filing_date/owner_id`, `jobs.payload`) — новые миграции будут строиться на нестабильной базе.
3. Не определён безопасный путь для `create_all`-созданных БД (stamp/reconciliation policy).
4. Для legal-ссылок из Phase 1B (`case_claim_legal_refs` и т.п.) нужен согласованный статус `legal_*` таблиц (минимум решение: мигрировать в M1.003 или явно отложить с зависимостью).

Можно начинать Phase 1B только после: M1.001 + M1.002 + reconciliation по `cases/jobs` + зафиксированного stamp/preflight правила для существующих БД.
