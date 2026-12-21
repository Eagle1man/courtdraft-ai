# PostgreSQL Compatibility Audit

Дата: 2026-12-05.  
Режим: read-only аудит (код/миграции/БД не менялись).  
Область: `backend/app/models/entities.py`, `backend/alembic/versions/*.py`, `backend/app/db/session.py`, `backend/alembic/env.py`, `scripts/postgres_smoke.py`, design/audit docs.

Связанные артефакты:
- `docs/design/PHASE_1A_REPORT.md` (baseline reconciliation, SQLite-проверки пройдены; Postgres smoke не выполнялся).
- `docs/design/DATABASE_MIGRATION_PLAN.md` (правила портируемости и план миграций).
- `docs/design/DB_ROLLOUT_POLICY.md` (preflight/stamp/rollback/postgres smoke policy).
- `docs/audit/LOCAL_ONLY_AUDIT.md` (риски local-only/DB drift, замечания по Qdrant URL / bootstrap drift).

## 1. Итог (executive summary)

- **Критичных PostgreSQL-несовместимых конструкций в ORM/миграциях не найдено**: нет `JSONB`, native `Enum`, `SERIAL/BIGSERIAL`, `ARRAY`, dialect-specific SQL в DDL миграций, partial indexes.
- **Схема в целом переносима**: используются `Uuid`, `JSON`, `String/Text`, `DateTime(timezone=True)`, `Date`, `Boolean`, `Integer`, `Float`, FK с `ondelete`, batch-операции.
- **Основные риски для реального Postgres smoke** — не в «явно непереносимых типах», а в поведении по умолчанию/окружению: строковые server_default для JSON (`'{}'`), смешение `CURRENT_TIMESTAMP` и `func.now()`, фактическая проверка FK/индексов/unique на PG, порядок/наличие `alembic_version` в существующих БД, drift между `create_all`-базами и Alembic-историей.
- **Готовность к smoke**: высокий шанс прохождения на пустой изолированной PostgreSQL БД при `alembic upgrade head`; на непустой/существующей БД нужен preflight по `DB_ROLLOUT_POLICY.md`.

## 2. Инвентарь миграций (полный)

Источник: `backend/alembic/versions/*.py` (12 файлов).

| # | Revision | Down revision | Файл | Суть | Портируемость |
|---|---|---|---|---|---|
| 1 | `0c875f68a577` | `None` | `20261007_1810_0c875f68a577_initial_schema.py` | Initial schema: cases, participants, case_documents, document_chunks, case_analyses, evidence_items, drafts, draft_versions, verifications, law_documents, court_decisions, judgment_templates, feedback_samples, audit_entries. Индексы/FK/unique. | Portable (есть PG-sensitive моменты, см. раздел 4). |
| 2 | `4a19f2c7e8b1` | `0c875f68a577` | `20261008_1520_4a19f2c7e8b1_verification_sections_checked.py` | `verifications.sections_checked` Integer NOT NULL server_default `"0"`. | Portable. |
| 3 | `9b3e64d1c7aa` | `4a19f2c7e8b1` | `20261103_1200_9b3e64d1c7aa_case_student_code.py` | `cases.student_code` + index. | Portable. |
| 4 | `c71d5aa40e63` | `9b3e64d1c7aa` | `20261103_1300_c71d5aa40e63_case_is_archived.py` | `cases.is_archived` Boolean NOT NULL server_default `sa.false()` + index; data `UPDATE cases SET is_archived = true`. | Portable (data update детерминирован, но семантически широкий). |
| 5 | `d4f1a7c93b20` | `c71d5aa40e63` | `20261104_1200_d4f1a7c93b20_jobs_table.py` | Таблица `jobs` (state/result/error/timestamps), индексы. | Portable. |
| 6 | `a1c7f3e9d240` | `d4f1a7c93b20` | `20261105_0900_a1c7f3e9d240_job_attempts.py` | `jobs.attempts` Integer NOT NULL server_default `"0"`. | Portable. |
| 7 | `c3f81a5b7d02` | `a1c7f3e9d240` | `20261106_1200_c3f81a5b7d02_case_fact_registries.py` | Таблица `case_fact_registries`; `jobs.kind` + index. | Portable. |
| 8 | `c0d1e2f3a4b5` | `c3f81a5b7d02` | `20261106_1300_c0d1e2f3a4b5_draft_document_kind.py` | `drafts.document_kind` + index. | Portable. |
| 9 | `9c2f1a7d4b60` | `c0d1e2f3a4b5` | `9c2f1a7d4b60_passport_and_deviations.py` | `case_passports`, `case_deviations`; data update drafts kind; unique index `uq_drafts_case_kind`. | Portable, но есть naming/ordering нюансы (см. раздел 4). |
| 10 | `8c79e5eefc4b` | `9c2f1a7d4b60` | `20261205_1704_8c79e5eefc4b_baseline_missing_orm_tables.py` | Baseline reconciliation: trace/legal/auth/gap/feedback tables + reconciliation columns/indexes/FK for cases/jobs/case_passports/case_deviations. | Portable по типам; самый объёмный для smoke. |
| 11 | `b2d4e6f8a1c3` | `8c79e5eefc4b` | `20261205_1800_b2d4e6f8a1c3_case_fact_amount_evidence_links.py` | Link tables `case_fact_evidence_links`, `case_amount_evidence_links` + unique constraints/indexes. | Portable. |
| 12 | `684b915dc527` | `b2d4e6f8a1c3` | `20261205_1846_684b915dc527_case_events_registry.py` | `event_type_profiles`, `case_events`, `case_event_mentions`, `case_event_merge_log`, `case_event_identity_decisions` + indexes/FKs. | Portable, но индексно-нагруженная миграция. |

Граф: линейный, один head (`684b915dc527`). Ветка не разветвляется.

Наблюдение: файл `9c2f1a7d4b60_passport_and_deviations.py` выбивается из паттерна именования (без timestamp prefix). На Alembic graph это не влияет, но ухудшает читаемость истории.

## 3. Классификация конструкций: portable / SQLite-specific / Postgres-sensitive

### 3.1 Portable (ожидаемо ок для SQLite и PostgreSQL)

| Конструкция | Где видно | Оценка |
|---|---|---|
| `sa.Uuid()` для PK/FK | Все миграции; ORM `Uuid` (`entities.py`) | Переносимо. В PG — native UUID, в SQLite — CHAR(32)/BLOB-представление по SQLAlchemy backend. |
| `sa.String(...)`, `sa.Text()` | Все таблицы | Переносимо. |
| `sa.Integer()`, `sa.Float()` | counters/confidence/amounts | Переносимо. |
| `sa.Boolean()` + `sa.false()` default | `cases.is_archived`, флаги manifest/facts/events | Переносимо. |
| `sa.Date()`, `sa.DateTime(timezone=True)` | даты событий/дел, timestamps, lease/retrieved_at/expires_at | Переносимо. На PG даст `date`/`timestamptz`. |
| `sa.JSON()` | payload/metadata/issues/attributes/list fields | Переносимо на уровне SQLAlchemy/Alembic. Не JSONB — соответствует правилу проекта. |
| FK с `ondelete=CASCADE/SET NULL` | Все связи | Переносимо. Нужна runtime-проверка фактического поведения в PG (в SQLite зависит от PRAGMA). |
| `UniqueConstraint` / unique index | `case_analysis` unique case_id, `law_documents`/legal tables, link tables, event_type_profiles | Переносимо. |
| `op.batch_alter_table(...)` | Почти все alter-миграции; baseline reconciliation | Переносимо. Для PG не обязательно, но безопасно. Для SQLite необходимо (и включено в `env.py`). |
| `server_default=sa.func.now()` | jobs, case_fact_registries, case_passports/case_deviations | Переносимо (SQLAlchemy транслирует в now()/CURRENT_TIMESTAMP по диалекту). |
| Простые data updates `op.execute("UPDATE ...")` | `c71d5aa40e63`, `9c2f1a7d4b60` | Переносимо (plain SQL). |

### 3.2 SQLite-specific / SQLite-aware (не блокер для PG, но важный контекст)

| Конструкция | Где видно | Комментарий |
|---|---|---|
| `render_as_batch=is_sqlite(url)` | `backend/alembic/env.py` | Правильно для SQLite ALTER TABLE. На PG batch не мешает. |
| `PRAGMA foreign_keys/WAL/synchronous/busy_timeout` + `BEGIN IMMEDIATE` | `backend/app/db/session.py::_configure_sqlite` | Включается только для SQLite (`if is_sqlite(url)`). На PG не выполняется. |
| SQLite fallback DSN (`sqlite+aiosqlite:///...`) | `session.build_database_url()` | Может скрыть отсутствие Postgres-конфига в dev. Для smoke нужно явно задавать Postgres DSN. |
| `connect_args={"timeout": 60}` только для SQLite | `session.create_engine_and_session()` | Для PG используются pool args; это нормально, но smoke-скрипт использует свой engine. |

### 3.3 Postgres-sensitive (не ошибки, но точки smoke-проверки)

| Конструкция | Где видно | Риск/что проверить |
|---|---|---|
| `server_default=sa.text('(CURRENT_TIMESTAMP)')` | Initial schema, baseline, link tables, event registry | Обычно переносимо на PG. Проверить, что колонки получают timestamptz default и сравнимы с ORM ожиданиями. |
| Смешение `sa.text('(CURRENT_TIMESTAMP)')` и `sa.func.now()` | Initial/baseline/event используют `CURRENT_TIMESTAMP`; jobs/fact_registries/passports используют `func.now()` | Нефункциональный риск консистентности стиля. На PG оба ок; лучше подтвердить одинаковый тип default. |
| `server_default='{}'` для JSON-колонки | `jobs.payload` в `c3f81a5b7d02`/`8c79e5eefc4b` (add column) | Потенциально чувствительно: строковый literal для JSON. На PG обычно приводится, но это нужно явно проверить insert/select/default. |
| `server_default='0'` для Integer NOT NULL | `verifications.sections_checked`, `cases.student_code` пустая строка, `jobs.attempts` | Переносимо, но строковая форма default для int — стиль, который стоит подтвердить на PG. |
| `Integer` PK autoincrement (`audit_entries.id`) | Initial schema | В PG будет sequence/identity semantics; в SQLite — INTEGER PRIMARY KEY autoincrement. ORM ожидает int PK — ок, но поведение генерации id отличается. |
| `op.f('...')` в batch drop/create indexes/constraints | Baseline migration | Зависит от naming convention metadata. В проекте convention не задана явно в `Base`; Alembic использует `op.f(...)` из автогенерации. На реальной PG нужно проверить, что имена совпадают. |
| `op.drop_constraint(..., type_='unique')` в batch (case_passports) | Baseline migration | На SQLite batch пересоздаёт таблицу; на PG выполнится прямой DROP CONSTRAINT. Нужно подтвердить имя ограничения в PG. |
| Много индексов на event tables (двойные single/composite) | `684b915dc527_case_events_registry.py` | Не несовместимость, но риск времени миграции/блокировок на непустой PG. Для пустой smoke-базы ок. |
| `UniqueConstraint` имя длиной до ~46 символов | link tables / event_type_profiles | Ниже лимита PG 63 — ок. |
| Отсутствие server_default для многих JSON NOT NULL колонок | `case_passports.payload/issues`, `case_deviations.payload`, многие metadata_json | Не PG-специфично, но insert без ORM default упадёт и на PG, и на SQLite. Smoke должен вставлять через ORM. |

## 4. Проверка по типам и конструкциям (по запросу)

### 4.1 JSON / JSONB

- **ORM**: `JSON` везде (`Mapped[dict[str, Any]] = mapped_column(JSON, ...)`, `list[Any] = mapped_column(JSON, ...)`). `JSONB` не используется.
- **Миграции**: `sa.JSON()` везде.
- **Postgres risk**: низкий/средний. JSON поддерживается; JSONB не требуется. Опасение только в server_default `'{}'` (строка) для JSON колонки `jobs.payload`.

### 4.2 UUID

- **ORM**: `Uuid` (SQLAlchemy). PK/FK используют `Uuid`.
- **Миграции**: `sa.Uuid()`.
- **Postgres risk**: низкий. На PG должен быть `uuid`. Нужно smoke-проверить, что FK join и сравнение работают без cast-ошибок.

### 4.3 DateTime / timezone

- **ORM**: `DateTime(timezone=True)` для всех timestamp полей (`created_at/updated_at`, `started_at/finished_at`, `expires_at`, `retrieved_at`, etc.).
- **Миграции**: `sa.DateTime(timezone=True)`.
- **Postgres risk**: низкий. Ожидается `timestamp with time zone`.
- **Смежный риск**: бизнес-логика не должна сравнивать naive/aware неконсистентно (в коде есть `datetime.now(tz=None)` в `_now()` helper, но поля моделей server-side/default now через SQLAlchemy/DB; smoke стоит проверить timezone-aware roundtrip).

### 4.4 Boolean

- **ORM**: `Boolean` с Python default/`sa.false()`.
- **Миграции**: `sa.Boolean()`, `server_default=sa.false()`.
- **Postgres risk**: низкий.

### 4.5 server_default

| Default | Примеры | PG оценка |
|---|---|---|
| `sa.text('(CURRENT_TIMESTAMP)')` | initial/baseline/event/link tables | OK, проверить тип timestamptz. |
| `sa.func.now()` | jobs, case_fact_registries, passports/deviations | OK. |
| `'0'` (строка) | sections_checked, attempts | Обычно OK (PG приведёт к int), но лучше подтвердить. |
| `''` (строка) | student_code, jobs.error/kind/verification_status | OK для varchar/text. |
| `'{}'` (строка) | jobs.payload JSON NOT NULL | **Smoke-test обязательно.** |
| `'draft'/'judgment'` | jobs.kind, drafts.document_kind | OK. |
| `sa.false()` | cases.is_archived | OK. |

### 4.6 Batch / Alembic env

- `env.py` настраивает `render_as_batch=is_sqlite(url)` и `compare_type=True` для offline/online.
- `run_migrations_online()` строит async engine через `create_async_engine(url, future=True, echo=get_settings().debug)`.
- **PG risk**: низкий. Важно, что URL берётся из `app.config.build_database_url()` (или alembic.ini override), поэтому smoke должен запускаться с корректным `DATABASE_URL/SMOKE_DATABASE_URL`.

### 4.7 Индексы / уникальности

- Индексы обычные B-Tree, имена явные.
- Unique: `case_analyses.case_id`, `case_passports.case_id` (после baseline — unique index `ix_case_passports_case_id`), `users.username`, `user_sessions.token_hash`, `legal_*` natural IDs, `event_type_profiles(event_type, version)`, link tables `(fact_id, evidence_span_id, link_role)` и `(amount_item_id, evidence_span_id, link_role)`.
- **Postgres-sensitive**: конфликт имён/существования constraint/index при drift-базах (особенно `case_passports`/`case_deviations` reconciliation в baseline).

### 4.8 FK

- Все FK указывают таблицу/колонки и `ondelete`.
- Есть self-FK (`case_amount_items.included_in_total_id`).
- Есть цепочки: manifests/pages/spans/evidence_spans/facts/amounts/links/events.
- **Postgres-sensitive**: порядок создания таблиц в миграциях корректный (зависимости создаются раньше ссылок). Smoke должен подтвердить FK metadata через `information_schema`.

## 5. Потенциальные проблемы (конкретно)

| ID | Проблема | Где | Severity | Почему важно | Как проверить |
|---|---|---|---|---|---|
| P1 | `server_default='{}'` для JSON колонки | `jobs.payload` (миграции `c3f81a5b7d02` / `8c79e5eefc4b`; ORM `server_default="{}"`) | Medium | На PG строковый literal может вести себя иначе при строгой типизации/другом драйвере. | Вставка строки в `jobs` без указания payload; `SELECT payload FROM jobs`. |
| P2 | Смешение `CURRENT_TIMESTAMP` и `func.now()` | initial/baseline/event vs jobs/fact_registries/passports | Low | Не ломает переносимость, но усложняет диагностику defaults. | Сравнить `column_default` в `information_schema.columns`. |
| P3 | Integer autoincrement PK (`audit_entries.id`) | initial migration + ORM | Low | Разная реализация sequence/identity между PG/SQLite. | Insert audit row, проверить автоинкремент. |
| P4 | Baseline reconciliation меняет индексы/constraints `case_passports/case_deviations` | `8c79e5eefc4b` + `9c2f1a7d4b60` | Medium | На БД с drift/ручными изменениями возможен конфликт имён при upgrade. | `alembic upgrade head` на пустой PG; на непустой — preflight inspect. |
| P5 | `op.f()` generated names в baseline downgrade/index ops | `8c79e5eefc4b` | Medium | Если реальное имя в PG отличается (из-за naming convention/history), downgrade/drop может не сработать. | Проверить имена индексов/constraints в `pg_indexes`/`pg_constraint`. |
| P6 | Data migration `UPDATE cases SET is_archived = true` | `c71d5aa40e63` | Low/Medium (data semantics) | На существующей непустой БД неожиданно архивирует все дела. Для пустой БД безвредно. | Перед upgrade на непустой БД считать `cases` и `is_archived`. |
| P7 | `op.execute` data update для drafts в `9c2f1a7d4b60` + затем unique index | `9c2f1a7d4b60` | Low | На чистой PG ок; на грязных данных возможен конфликт unique `(case_id, document_kind)`. | Pre-check дублей `SELECT case_id, document_kind, COUNT(*) ... HAVING COUNT(*)>1`. |
| P8 | Отсутствие server_default у части JSON NOT NULL колонок | ORM даёт Python default, миграции часто без server_default | Low | Raw SQL insert без ORM может упасть на PG/SQLite. | Smoke insert через ORM; raw insert не использовать. |
| P9 | `create_all`/Alembic drift путь | `db/bootstrap.py`, policy docs | High (операционный) | create-all DB без корректного stamp может привести к невалидному upgrade. | Строго следовать `DB_ROLLOUT_POLICY.md`; preflight inspect. |
| P10 | Local Postgres не настроен/не проверялся в этом окружении | `PHASE_1A_REPORT.md`, `LOCAL_ONLY_AUDIT.md` | High (блокер smoke) | Факт отсутствия прогона: совместимость подтверждена статически, не runtime. | Выполнить `scripts/postgres_smoke.py` на изолированной PG. |
| P11 | `scripts/postgres_smoke.py` использует `create_async_engine` без SSL/PG-specific connect args | `scripts/postgres_smoke.py` | Low | Для некоторых managed PG может потребоваться SSL/params; скрипт минималистичный. | При необходимости запускать с DSN, включающим нужные параметры. |
| P12 | `render_as_batch` влияет на Alembic autogenerate/DDL стиль | `alembic/env.py` | Low | Не ломает PG, но batch создаёт временные таблицы на SQLite; на PG это лишняя сложность только в отдельных сценариях. | Наблюдать логи `alembic upgrade head`. |

## 6. Полный список таблиц / миграций для smoke

### 6.1 Миграции (ожидаемый порядок)

1. `0c875f68a577` — initial_schema
2. `4a19f2c7e8b1` — verification_sections_checked
3. `9b3e64d1c7aa` — case_student_code
4. `c71d5aa40e63` — case_is_archived
5. `d4f1a7c93b20` — jobs_table
6. `a1c7f3e9d240` — job_attempts
7. `c3f81a5b7d02` — case_fact_registries
8. `c0d1e2f3a4b5` — draft_document_kind
9. `9c2f1a7d4b60` — passport_and_deviations
10. `8c79e5eefc4b` — baseline_missing_orm_tables
11. `b2d4e6f8a1c3` — case_fact_amount_evidence_links
12. `684b915dc527` — case_events_registry (head)

### 6.2 Таблицы ORM (ожидаются после `upgrade head`)

Всего ORM-таблиц: **35** (`Base.metadata.tables`).

| Группа | Таблицы |
|---|---|
| Case core | `cases`, `participants`, `case_documents`, `document_chunks`, `case_analyses`, `evidence_items`, `drafts`, `draft_versions`, `verifications`, `case_fact_registries`, `draft_gap_answers`, `case_passports`, `case_deviations` |
| Ingestion/trace | `document_manifests`, `document_ingestion_jobs`, `document_processing_steps`, `document_pages`, `document_spans`, `case_evidence_spans` |
| Facts/amounts/links | `case_facts`, `case_amount_items`, `case_fact_evidence_links`, `case_amount_evidence_links` |
| Legal | `law_documents`, `court_decisions`, `judgment_templates`, `legal_acts`, `legal_provisions`, `legal_editions`, `legal_source_snapshots` |
| Auth/audit/feedback/jobs | `users`, `user_sessions`, `auth_events`, `feedback_samples`, `feedback`, `audit_entries`, `jobs` |
| Events | `case_events`, `case_event_mentions`, `event_type_profiles`, `case_event_identity_decisions`, `case_event_merge_log` |

Служебная таблица Alembic: `alembic_version` (ожидается в мигрированной БД, не ORM).

### 6.3 Минимальный smoke-набор (приоритет)

Если времени мало, сначала проверять:

1. **Миграционный smoke**: `alembic upgrade head` на пустой PG.
2. **Revision smoke**: `alembic current` == head, `alembic heads` == 1.
3. **Schema smoke**: наличие 35 ORM таблиц + `alembic_version`.
4. **Sensitive defaults smoke**: `jobs.payload` default `'{}'`, timestamps timezone-aware, boolean defaults.
5. **FK/index smoke**: trace/link tables (`document_*`, `case_evidence_spans`, `case_facts`, `case_amount_items`, link tables, event tables).
6. **ORM roundtrip smoke**: insert/select minimal rows через SQLAlchemy (без PII).

## 7. Команды postgres smoke / проверки (read-only по умолчанию)

> Не выполнять в этой сессии автоматически; команды для изолированной PostgreSQL тестовой БД.

### 7.1 Готовый скрипт (предпочтительно)

Файл: `scripts/postgres_smoke.py` (уже есть в репозитории).

PowerShell (из корня репо):

```powershell
$env:SMOKE_DATABASE_URL = "postgresql+asyncpg://USER:PASSWORD@HOST:5432/courtdraft_smoke"
.\backend\.venv\Scripts\python.exe .\scripts\postgres_smoke.py
```

Что делает скрипт (read-only по умолчанию):
- отказывается работать с SQLite DSN;
- маскирует DSN в выводе;
- проверяет `alembic heads/current/check`;
- читает schema через SQLAlchemy inspect (`tables/columns/indexes/FKs`);
- сверяет ORM-таблицы/колонки;
- отдельно проверяет trace/link таблицы;
- печатает только имена объектов, без данных строк.

Опционально (не read-only, только пустая изолированная БД, с явным подтверждением):

```powershell
$env:SMOKE_DATABASE_URL = "postgresql+asyncpg://USER:PASSWORD@HOST:5432/courtdraft_smoke_empty"
.\backend\.venv\Scripts\python.exe .\scripts\postgres_smoke.py --upgrade --confirm-empty-db
```

### 7.2 Ручные Alembic команды (для изолированной PG)

```powershell
cd D:\courtdraft-ai-t1079\backend
$env:PYTHONPATH='D:\courtdraft-ai-t1079\backend'
$env:DATABASE_URL='postgresql+asyncpg://USER:PASSWORD@HOST:5432/courtdraft_smoke'

python -m alembic heads
python -m alembic current
python -m alembic upgrade head
python -m alembic current
python -m alembic check
```

Критерии:
- `heads` = один head (`684b915dc527`).
- после `upgrade head` текущая ревизия = head.
- `alembic check` => `No new upgrade operations detected`.

`downgrade` на PG выполнять только на отдельной пустой тестовой БД после backup/согласования (не на общей dev/прод-подобной базе).

### 7.3 Read-only SQL проверки (PostgreSQL)

```sql
-- 1) Ревизия Alembic
SELECT version_num FROM alembic_version;

-- 2) Наличие таблиц (сравнить с ORM списком)
SELECT table_name
FROM information_schema.tables
WHERE table_schema = 'public'
ORDER BY table_name;

-- 3) Типы критичных колонок
SELECT table_name, column_name, data_type, udt_name, is_nullable, column_default
FROM information_schema.columns
WHERE table_schema = 'public'
  AND (
    (table_name = 'jobs' AND column_name IN ('payload', 'state', 'attempts', 'created_at'))
    OR (table_name = 'cases' AND column_name IN ('id', 'owner_id', 'is_archived', 'filing_date', 'created_at'))
    OR (table_name = 'case_fact_evidence_links' AND column_name IN ('fact_id', 'evidence_span_id', 'link_role'))
    OR (table_name = 'case_amount_evidence_links' AND column_name IN ('amount_item_id', 'evidence_span_id', 'link_role'))
    OR (table_name = 'case_events' AND column_name IN ('primary_date', 'attributes_json', 'created_at'))
    OR (table_name = 'case_event_mentions' AND column_name IN ('factual_action_date', 'normalization_json', 'raw_payload'))
    OR (table_name = 'audit_entries' AND column_name = 'id')
  )
ORDER BY table_name, column_name;

-- 4) PK/FK
SELECT tc.table_name, tc.constraint_type, kcu.column_name,
       ccu.table_name AS foreign_table_name, ccu.column_name AS foreign_column_name
FROM information_schema.table_constraints tc
JOIN information_schema.key_column_usage kcu
  ON tc.constraint_name = kcu.constraint_name AND tc.table_schema = kcu.table_schema
LEFT JOIN information_schema.constraint_column_usage ccu
  ON ccu.constraint_name = tc.constraint_name AND ccu.table_schema = tc.table_schema
WHERE tc.table_schema = 'public'
  AND tc.constraint_type IN ('PRIMARY KEY', 'FOREIGN KEY')
ORDER BY tc.table_name, tc.constraint_type, kcu.column_name;

-- 5) Индексы/уникальности
SELECT tablename, indexname, indexdef
FROM pg_indexes
WHERE schemaname = 'public'
ORDER BY tablename, indexname;

-- 6) Проверка длинных/конфликтных имён (ручной просмотр)
SELECT indexname, length(indexname) AS len
FROM pg_indexes
WHERE schemaname = 'public' AND length(indexname) > 60
ORDER BY len DESC, indexname;

-- 7) JSON default для jobs.payload (ожидаемо есть default, тип совместим)
SELECT column_default
FROM information_schema.columns
WHERE table_schema='public' AND table_name='jobs' AND column_name='payload';
```

### 7.4 Минимальный ORM smoke (вставка/чтение, без PII) — только на изолированной тестовой БД

```powershell
cd D:\courtdraft-ai-t1079\backend
$env:PYTHONPATH='D:\courtdraft-ai-t1079\backend'
$env:DATABASE_URL='postgresql+asyncpg://USER:PASSWORD@HOST:5432/courtdraft_smoke'
python - <<'PY'
import asyncio, uuid
from sqlalchemy import text
from app.db.session import create_engine_and_session
from app.models.entities import Case, JobRecord

async def main():
    async with create_engine_and_session() as (engine, Session):
        async with Session() as db:
            case = Case(case_number='SMOKE-1', court_name='SMOKE', case_type='civil')
            db.add(case)
            await db.flush()
            job = JobRecord(id=uuid.uuid4(), case_id=case.id)
            db.add(job)
            await db.commit()
            case_id = case.id
            job_id = job.id
        async with Session() as db:
            payload = (await db.execute(text("select payload::text from jobs where id = :id"), {'id': str(job_id)})).scalar_one()
            print('payload=', payload)
        async with engine.begin() as conn:
            await conn.execute(text('delete from jobs where id = :id'), {'id': str(job_id)})
            await conn.execute(text('delete from cases where id = :id'), {'id': str(case_id)})

asyncio.run(main())
PY
```

Примечание: этот snippet пишет/удаляет только тестовые строки `SMOKE-1` в изолированной БД; в строго read-only прогоне его не запускать.

## 8. Риски / блокеры / критерии pass-fail

### 8.1 Риски

| Риск | Severity | Блокер? | Комментарий |
|---|---|---|---|
| Нет фактического Postgres smoke в текущем окружении | High | Да, для заявления "Postgres совместим" | Статический аудит не заменяет runtime. |
| Drift create_all-баз без stamp | High | Да, для upgrade на существующих БД | Может сломать `upgrade head`. |
| `jobs.payload` JSON server_default `'{}'` | Medium | Нет (пока) | Требует smoke-подтверждения. |
| Baseline reconciliation индексов/constraint имён (`case_passports/case_deviations`) | Medium | Для непустых/дрейфовых БД | На пустой PG ожидаемо ок. |
| Data migration `cases.is_archived=true` | Medium | Для непустых БД с реальными данными | Семантический риск данных, не диалекта. |
| Дубли `(case_id, document_kind)` до unique index | Medium | Для непустых БД | Может уронить `9c2f1a7d4b60`/upgrade цепочку на грязных данных. |
| Отсутствие явной DB naming convention в metadata | Low/Medium | Нет | Усложняет предсказуемость `op.f()` имён в будущих миграциях. |

### 8.2 Блокеры перед production/runtime Postgres rollout

1. Не выполнен `alembic upgrade head` на реальном PostgreSQL.
2. Не подтверждён `alembic check` на PostgreSQL после upgrade.
3. Не подтверждены FK/unique/index имена и типы колонок (`information_schema`/`pg_indexes`).
4. Не проверен ORM roundtrip (UUID/JSON/DateTime tz/Boolean defaults).
5. Для непустых БД нет preflight отчёта по drift (`alembic current`, inspect missing/extra tables/columns).

### 8.3 Критерии pass/fail

**PASS (smoke):**
- `scripts/postgres_smoke.py` завершился кодом 0 на изолированной PG.
- `alembic heads` показывает 1 head (`684b915dc527`).
- `alembic current` после upgrade = head.
- `alembic check` не показывает diff.
- Все 35 ORM таблиц существуют; `alembic_version` существует.
- Нет missing columns относительно ORM.
- FK/индексы/unique для trace/link/event таблиц присутствуют.
- `jobs.payload` default/insert работает; timestamps имеют timezone-aware тип.

**FAIL:**
- Любая ошибка `alembic upgrade head`.
- Несовпадение current/head.
- Missing tables/columns или неожиданные drift-объекты, влияющие на ORM.
- Ошибки вставки из-за default/типа (`payload`, UUID, datetime tz, boolean/int defaults).
- Отсутствуют FK/unique, нужные для целостности (`case_fact_evidence_links`, `case_amount_evidence_links`, event identity/profile constraints).

## 9. Что нельзя менять без benchmark/совместимости

1. **Типы PK/FK (`Uuid`) и формат хранения идентификаторов** — влияет на все таблицы, API, существующие данные, индексы и внешние интеграции.
2. **`DateTime(timezone=True)` -> naive datetime** — ломает семантику времени и сравнение событий (особенно event/fact даты/времена).
3. **`JSON` -> `JSONB` / обратные замены** — требует отдельной миграции, проверки запросов/индексов/поведения драйвера и совместимости SQLite dev.
4. **Переименование таблиц/колонок (`metadata_json` <-> `metadata`, etc.)** — ломает ORM mapping, миграции, репозитории, тесты.
5. **Семантику FK `ondelete`** — меняет каскадное удаление и безопасность данных.
6. **Unique/index состав для evidence links и event identity** — может изменить дедупликацию/целостность и производительность.
7. **Стратегию bootstrap (`create_all` только для пустых non-alembic DB)** — риск drift и порчи существующих окружений.
8. **Data migrations с массовым UPDATE** (пример: `is_archived=true`) — только после анализа данных и бэкапа.
9. **Batch-режим Alembic для SQLite** (`render_as_batch`) — нельзя убирать без альтернативы для SQLite ALTER TABLE.
10. **Любые оптимизации индексов на event/trace таблицах** — только после benchmark на Postgres с объёмом, близким к реальному (иначе можно ухудшить write-path ingestion).

## 10. Рекомендуемый порядок фактической проверки (когда будет доступен Postgres)

1. Preflight по `docs/design/DB_ROLLOUT_POLICY.md` (определить класс БД A-E).
2. На пустой изолированной PG: `scripts/postgres_smoke.py --upgrade --confirm-empty-db`.
3. На той же БД: повторный read-only запуск `scripts/postgres_smoke.py` (без upgrade).
4. Выполнить SQL checks из раздела 7.3 (типы/defaults/FK/indexes).
5. При необходимости выполнить минимальный ORM roundtrip (раздел 7.4) только на изолированной БД.
6. Зафиксировать результат в phase/report с evidence (команды, exit codes, без секретов/PII).
