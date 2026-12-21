# CKB DB Portability Audit (SQLite/PostgreSQL)

Дата: 2026-12-06  
Scope: read-only аудит CKB storage-слоя (ORM + Alembic + runtime DB config).  
Изменения в рамках задачи: только этот отчёт и `backend/tests/test_ckb_portability.py`.

## Источники (проверено)

- Data contract: `docs/architecture/CASE_KNOWLEDGE_DATA_CONTRACT.md` (§2.3, §2.4, §12, §12A).
- Storage audit: `docs/audit/CKB_STORAGE_AUDIT.md`.
- ORM: `backend/app/models/ckb.py`.
- Миграция: `backend/alembic/versions/20261206_1200_c0b000000001_ckb_storage.py`.
- DB runtime: `backend/app/db/session.py`.
- Alembic env: `backend/alembic/env.py`.
- Существующие CKB tests: `backend/tests/test_ckb_storage.py`.

## 1) Типы и контракт переносимости (§2.4)

| Требование | Факт | Статус |
|---|---|---|
| UUID PK/FK, не SERIAL/BIGSERIAL | Во всех `ckb_*` PK/FK используется `Uuid` (`mapped_column(Uuid, ...)` / `sa.Uuid()` в миграции). SERIAL/BIGSERIAL отсутствуют. | OK |
| JSON, не JSONB | ORM использует `JSON`; миграция использует `sa.JSON()`. `JSONB` не найден. | OK |
| Enum как String, не native Enum | В ORM статус/типовые поля — `Mapped[str]` + `String(...)`, значения ограничены `StrEnum` в Python. В миграции — `sa.String(...)`, `sa.Enum`/`postgresql.ENUM` нет. | OK |
| DateTime(timezone=True) | Все datetime-поля в ORM и миграции объявлены как `DateTime(timezone=True)`. | OK |
| Boolean / Float / Text | Используются стандартные `Boolean`/`Float`/`Text`/`Integer` (portable SQLAlchemy types). | OK |
| Server defaults | `created_at`/`updated_at` в миграции: `server_default=sa.text("(CURRENT_TIMESTAMP)")`, nullable=False. Это совместимо с SQLite и PostgreSQL. | OK (см. риск timezone ниже) |

Статическая проверка зафиксирована тестом `test_ckb_models_use_portable_types_only`.

## 2) Partial unique index `is_current` (publish pointer)

Миграция создаёт уникальный partial index:

- name: `uq_ckb_wiki_versions_case_current_published`
- columns: `(case_id)`
- unique: `True`
- `sqlite_where=sa.text("is_current = 1 AND publication_status = 'published'")`
- `postgresql_where=sa.text("is_current = true AND publication_status = 'published'")`

Наблюдения:

- Для SQLite условие корректно (`1`), для PostgreSQL — boolean literal (`true`) (нужное различие синтаксиса).
- Индекс создаётся через `batch_alter_table` (безопасно для SQLite-режима Alembic).
- В ORM индекс объявлен с тем же именем/колонками и `sqlite_where`/`postgresql_where` (метаданные согласованы с миграцией).

Поведение подтверждено на SQLite файловой БД тестом `test_partial_unique_current_published_index_sqlite`:
- допускается один `current+published` на case;
- допускается `current+published` в другом case;
- допускается `published` с `is_current=False` в том же case;
- допускается `is_current=True` при `publication_status != published`;
- вторая строка `current+published` для того же case даёт `IntegrityError`.

## 3) FK / cascade / PRAGMA

- Все CKB-таблицы имеют `case_id -> cases.id ON DELETE CASCADE`.
- Связи на документы/версии/builds/утверждения/события используют `CASCADE` или `SET NULL` в соответствии с контрактом/моделью (история/ссылки не должны ломать удаление кейса; некоторые ссылки обнуляются).
- `app/db/session.py` включает `PRAGMA foreign_keys=ON` для SQLite на connect (`_configure_sqlite`). Это важно: без PRAGMA SQLite не enforcing FK/cascade.
- Тест `test_fk_enforced_and_cascade_delete_on_sqlite` подтверждает: FK violation на несуществующий `case_id` и cascade delete case -> CKB rows работают при включённом PRAGMA.

Ограничение (фактическое): DB-level FK не предотвращает cross-case ссылку вида "существующий document_version из case A привязан к case B" сама по себе, если оба ID существуют (это проверяет существование ID, а не принадлежность case). Контракт §2.2 требует app-level fail-closed проверку; в коде это обеспечивается `CkbRepository` (покрыто `backend/tests/test_ckb_storage.py::test_cross_case_link_rejected`). Портируемость этого правила = портируемость кода репозитория; DB не даёт полной гарантии.

## 4) Batch migration / Alembic

- `alembic/env.py` использует `render_as_batch=is_sqlite(url)` и `compare_type=True` для offline/online.
- CKB-миграция использует `op.batch_alter_table(...)` для индексов (совместимо с SQLite ALTER TABLE ограничениями).
- `downgrade()` удаляет CKB-таблицы в обратном порядке зависимостей (FK-safe порядок).

## 5) JSON round-trip

Проверено на SQLite (файловая БД): вложенные dict/list структуры в JSON-полях (`page_map_json`) сохраняются и читаются обратно без потери структуры (`test_json_round_trip_and_timezone_behavior`).

Риск PostgreSQL: тип тот же (`JSON`, не JSONB), поэтому семантика ближе к SQLite; но драйвер/кодеки PG могут отличаться по представлению (например, порядок ключей/тип datetime в JSON). Для CKB сейчас в JSON кладутся детерминированные структуры (dict/list/строки/числа/bool/null) — безопасный поднабор.

## 6) Timezone behavior

- Контракт/AGENTS требуют `DateTime(timezone=True)`.
- ORM и миграция это соблюдают.
- `session.py` и проектный паттерн используют aware UTC (`datetime.now(UTC)` в тестах/репо-коде).

Наблюдение на SQLite: SQLite не имеет нативного TZ-aware datetime типа; SQLAlchemy сохраняет значение, но при чтении tzinfo может быть утрачен (наивный datetime). Тест фиксирует инвариант по моменту времени (сравнение после нормализации к UTC), а не по наличию tzinfo в возвращённом объекте.

Postgres риск: `timestamptz` хранит момент времени, но не исходный offset; отображение зависит от сессии/драйвера. Это нормально, если сравнивать по instant/UTC.

## 7) Что проверено тестами

`backend/tests/test_ckb_portability.py`:

1. `test_ckb_models_use_portable_types_only` — статический аудит типов ORM.
2. `test_ckb_migration_is_batch_safe_and_has_partial_index` — статический аудит миграции (batch, sqlite/postgres where, no JSONB/native Enum, downgrade).
3. `test_metadata_create_all_on_sqlite_file_db` — `Base.metadata.create_all` на файловой SQLite, наличие всех CKB таблиц.
4. `test_json_round_trip_and_timezone_behavior` — JSON round-trip + временной инвариант UTC.
5. `test_partial_unique_current_published_index_sqlite` — partial unique index semantics на SQLite.
6. `test_fk_enforced_and_cascade_delete_on_sqlite` — PRAGMA FK + cascade.
7. `test_cross_case_document_fk_integrity` — DB-level FK ловит несуществующие ссылки (граница ответственности DB vs repo).
8. `test_alembic_migration_upgrade_downgrade_smoke_script` — запуск существующего `scripts/migration_smoke.py` (upgrade head + downgrade base на temp SQLite).

## 8) Postgres-only риски (не проверялись, DSN отсутствует)

| Риск | Почему не поймали на SQLite | Что проверить при наличии Postgres DSN |
|---|---|---|
| Partial unique index с boolean literal | SQLite принимает `is_current = 1`; PG требует boolean `true` (в миграции учтено, но не прогнано). | `alembic upgrade head` на пустой PG; вставка двух `is_current=true,published` для одного case -> ожидаемый unique violation. |
| Реальный тип `timestamptz` и tz-aware round-trip | SQLite не имеет `timestamptz`. | Вставка aware datetime с offset, чтение обратно, сравнение instant; проверка `timezone('utc', col)`. |
| JSON vs JSONB поведение | В проекте используется JSON (portable), но PG driver может отличаться по decoding. | Round-trip вложенных JSON, NULL, Unicode, большие payload. |
| Именование/длина default constraint/index names | В текущей CKB-миграции имена заданы явно; риск низкий. | `upgrade head` на PG + `alembic check`. |
| Lock/transaction semantics | SQLite single-writer + WAL/busy_timeout; PG MVCC/row locks. | Конкурентный publish (два процесса) на PG; убедиться, что partial unique index + app-level lock дают ожидаемый конфликт. |
| FK enforcement по умолчанию | В PG FK включены всегда, в SQLite нужны PRAGMA. | Smoke: FK violation/cascade на PG (должно работать без PRAGMA). |
| `server_default CURRENT_TIMESTAMP` типизация | На PG `CURRENT_TIMESTAMP` возвращает timestamptz; на SQLite строковое/динамическое поведение. | Проверить default через raw SQL insert без created_at/updated_at. |

## 9) Команды для проверки при появлении Postgres DSN

```powershell
$env:SMOKE_DATABASE_URL = "postgresql+asyncpg://USER:PASSWORD@HOST:5432/courtdraft_smoke"
cd D:\courtdraft-ai-t1079
.\backend\.venv\Scripts\python.exe .\scripts\migration_smoke.py   # только если адаптировать под PG/отдельный smoke
.\backend\.venv\Scripts\python.exe .\scripts\postgres_smoke.py --upgrade --confirm-empty-db
```

Минимальный ручной CKB-focused smoke на PG (после upgrade): создать case/document/version/wiki_version, проверить unique current partial index, FK cascade, JSON round-trip, timestamptz.

## 10) Итог

- По статическому аудиту CKB storage соответствует portability-правилам проекта (Uuid/JSON/String/DateTime(tz)/batch/без JSONB/native Enum/SERIAL).
- На SQLite (файловая БД) подтверждены metadata create, JSON round-trip, partial unique index semantics, FK/cascade при включённом PRAGMA, и общий Alembic upgrade/downgrade smoke.
- PostgreSQL runtime не проверялся (DSN отсутствует) — это остаётся внешним UNKNOWN, но риски и команда проверки перечислены.
