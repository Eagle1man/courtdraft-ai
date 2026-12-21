# Политика rollout/миграций БД (Phase 1A+, design/policy)

Дата: 2026-12-05  
Статус: policy-only (без изменений кода/миграций/тестов).  
Область: SQLite (dev) и PostgreSQL (runtime), Alembic + legacy `create_all`.

Источники фактов: `docs/design/PHASE_1A_REPORT.md`, `docs/design/DATABASE_MIGRATION_PLAN.md`, `docs/design/SCHEMA_DRIFT_REPORT.md`, `backend/app/db/bootstrap.py`, `backend/app/db/session.py`, `backend/alembic/env.py`, `docs/audit/LOCAL_ONLY_AUDIT.md`.

## 1. Разделение ответственности: `create_all` и Alembic

| Механизм | Роль | Когда допустим | Когда запрещён |
|---|---|---|---|
| `create_all` (`app.db.session.create_all`, вызывается из `app.db.bootstrap.ensure_schema`) | Быстрый bootstrap пустой локальной БД для dev/test/первого запуска без Alembic-истории | Только если БД пустая **и** таблицы `alembic_version` нет (`bootstrap.schema_needs_creation()` возвращает `True`) | На непустой БД; на БД с `alembic_version`; как способ «догнать» схему после изменения ORM; в runtime/Postgres как замена миграции |
| Alembic (`alembic upgrade/downgrade/stamp/current`) | Единственный источник истины для эволюции схемы | Любая существующая/production-like БД; любая БД, где уже есть `alembic_version`; любая БД, которая должна пережить обновление кода | Нельзя подменять ручным DDL без миграции; нельзя «чинить» расхождение правкой `alembic_version` без preflight |

Фактическое поведение кода (на дату политики):
- `bootstrap.ensure_schema()` вызывает `create_all` только при `schema_needs_creation() == True`.
- `schema_needs_creation()` возвращает `False`, если есть `alembic_version` или если есть любые таблицы.
- `bootstrap.check_schema_drift()` сообщает только о **недостающих колонках в уже существующих таблицах** (не о недостающих таблицах/индексах/FK/типах). Отсутствие drift-report не означает соответствие схемы.
- `alembic/env.py` берёт URL из `app.config.build_database_url()` (или override `sqlalchemy.url`), включает `render_as_batch=is_sqlite(url)` и `compare_type=True`.

Следствие: после первого `create_all` БД не имеет Alembic-истории. Дальнейшие изменения ORM **не** будут применены автоматически. Для такой БД обязателен контролируемый переход на Alembic (раздел 3).

## 2. Как определить состояние БД (preflight-диагностика)

Выполнять до любого `upgrade/stamp/downgrade`. Фиксировать вывод в артефакте rollout (файл/журнал тикета).

### 2.1 Команды

```powershell
cd D:\courtdraft-ai-t1079\backend
$env:PYTHONPATH='D:\courtdraft-ai-t1079\backend'

# 1) Какой URL реально используется (секреты не печатать в тикет)
python -c "from app.config import get_settings; from app.db.session import build_database_url, describe_url; s=get_settings(); print(describe_url(build_database_url(s)))"

# 2) Alembic heads/current/history
python -m alembic heads
python -m alembic current
python -m alembic history --verbose | Select-Object -First 40

# 3) Фактические таблицы/колонки (read-only inspect)
python - <<'PY'
import asyncio
from sqlalchemy import inspect
from app.db.session import build_database_url, create_engine_and_session
from app.config import get_settings
from app.models.entities import Base

async def main():
    s=get_settings()
    async with create_engine_and_session(s) as (engine, _):
        def _r(conn):
            insp=inspect(conn)
            tables=sorted(insp.get_table_names())
            print('tables_count=', len(tables))
            print('has_alembic_version=', 'alembic_version' in tables)
            missing_tables=sorted(set(Base.metadata.tables)-set(tables))
            extra_tables=sorted(set(tables)-set(Base.metadata.tables)-{'alembic_version'})
            print('missing_tables=', missing_tables)
            print('extra_tables=', extra_tables)
            # колонки для существующих таблиц ORM
            missing_cols=[]
            for t in sorted(set(Base.metadata.tables) & set(tables)):
                actual={c['name'] for c in insp.get_columns(t)}
                for c in Base.metadata.tables[t].columns:
                    if c.name not in actual:
                        missing_cols.append(f'{t}.{c.name}')
            print('missing_columns=', missing_cols)
        async with engine.connect() as conn:
            await conn.run_sync(_r)
asyncio.run(main())
PY
```

Примечание: для PowerShell here-doc выше может не работать; альтернативно сохранить проверку во временный `.py` под `$env:TEMP\opencode\` и запустить `python <file>` (не использовать `python -c` с вложенными кавычками/SQL).

### 2.2 Классификация состояния

| Состояние | Признаки | Действие |
|---|---|---|
| **A. Пустая БД** | таблиц нет / только служебные пустые артефакты отсутствуют; `alembic_version` нет | Dev: допустим `ensure_schema()`/`create_all` **или** сразу `alembic upgrade head` (предпочтительно для среды, которая будет мигрироваться). Runtime/Postgres: только `alembic upgrade head`. |
| **B. Alembic-managed, актуальная** | `alembic_version` есть, `alembic current` = `head` (`8c79e5eefc4b` на дату отчёта), missing tables/columns пусто | Миграция не нужна. Перед релизом: `alembic check` (ожидание: no new upgrade operations). |
| **C. Alembic-managed, отстаёт** | `alembic_version` есть, current != head | Backup -> `alembic upgrade head` -> post-check. |
| **D. Create-all-only (без Alembic)** | `alembic_version` нет, таблицы есть, набор таблиц близок к ORM | **Не** делать `upgrade head` вслепую. Только по процедуре раздела 3 (backup + inspect + stamp на проверенную ревизию + upgrade). |
| **E. Drift/смешанное/неизвестное** | `alembic_version` отсутствует/неожидан, есть лишние/недостающие таблицы или колонки, есть ручные изменения, частично применённые таблицы | Остановить rollout. Не stamp. Снять schema diff, сделать backup, согласовать ручную reconciliation/additive migration. |

## 3. Политика для существующей create-all БД

Это самый рискованный сценарий (см. R6 в `LOCAL_ONLY_AUDIT.md`, раздел 5 в `SCHEMA_DRIFT_REPORT.md`).

### 3.1 Обязательные предварительные условия

1. Полный backup (раздел 5).
2. Зафиксирован фактический список таблиц/колонок (`inspect()`).
3. Подтверждено, что приложение остановлено (нет писателей в БД).
4. Подтверждена целевая ревизия stamp по факту схемы, а не «по текущему head».

### 3.2 Когда `stamp` разрешён

`alembic stamp <revision>` разрешён только если одновременно:
- `alembic_version` отсутствует;
- фактическая схема **проверенно** соответствует выбранной ревизии (по таблицам/колонкам/индексам/ограничениям, релевантным этой ревизии);
- ревизия выбрана по результату inspect, а не по умолчанию;
- после stamp планируется немедленный `alembic upgrade head` (если head выше).

Практический ориентир по текущей истории (проверять фактом, не копировать слепо):
- если схема соответствует состоянию до Phase 1A drift-fix (есть `drafts.document_kind` и связанные с 9c2... изменения, но нет таблиц/колонок из `8c79e5eefc4b`) — возможен stamp `9c2f1a7d4b60`, затем `upgrade head`;
- если схема уже соответствует head — stamp `8c79e5eefc4b`;
- если схема соответствует только очень старому baseline — stamp соответствующей ревизии только после ручной верификации цепочки.

### 3.3 Когда `stamp` запрещён

- Любой неизвестный/ручной drift (лишние/недостающие колонки, несовпадающие индексы/FK/типы).
- Частично созданные таблицы из новой миграции.
- Несовпадение `cases/drafts/jobs` с ожидаемой ревизией (известные drift-точки: `cases.filing_date`, `cases.owner_id`, `jobs.payload`, `drafts.uq_drafts_case_kind`).
- «Просто поставить head, чтобы прошло» — запрещено.
- БД с данными production-ценности без backup.
- Если есть `alembic_version`, но он не соответствует фактической схеме (сначала расследование).

### 3.4 Процедура (create-all-only DB)

1. Backup.
2. Preflight (раздел 2), сохранить вывод.
3. Определить ревизию соответствия (`target_revision`).
4. `python -m alembic stamp <target_revision>`.
5. `python -m alembic current` — должен показать `<target_revision>`.
6. `python -m alembic upgrade head`.
7. Post-check (раздел 9).
8. Запустить `check_schema_drift()`/health и smoke-тесты.

Pass: `current == head`, критичные таблицы/колонки на месте, приложение стартует, health не хуже DEGRADED по необязательным компонентам.  
Fail: любая ошибка миграции, missing columns/tables, несовпадение current/head, ошибки FK/unique.

## 4. Политика для чистой БД и для PostgreSQL

### 4.1 Чистая SQLite (dev)

- Предпочтительно: `python -m alembic upgrade head` (создаёт схему с историей).
- Допустимо: запуск приложения на пустой БД, где `ensure_schema()` выполнит `create_all` (dev-удобство). Но такая БД должна считаться **неподготовленной к Alembic-upgrade** до выполнения процедуры раздела 3.
- Для CI/проверки миграций использовать Alembic, а не только `create_all`.

### 4.2 Чистая PostgreSQL

- Только Alembic: `python -m alembic upgrade head`.
- `create_all` не использовать как штатный путь.
- Перед первым upgrade убедиться, что URL указывает на правильную БД/схему (`describe_url`, `alembic current`).

### 4.3 Существующая PostgreSQL

- Только backup + `alembic upgrade head` по порядку ревизий.
- Никакого `stamp` без inspect-доказательства соответствия схемы.
- Для destructive/данных-мигрирующих изменений — отдельное окно, dry-run на копии, явный план rollback.

## 5. Preflight-чеклист, backup, rollback, запрет destructive

### 5.1 Preflight-чеклист (go/no-go)

- [ ] Определён тип БД и точный URL (`describe_url`, без секретов в тикете).
- [ ] Снят `alembic heads/current/history`.
- [ ] Снят `inspect()` снимок: таблицы, missing tables/columns относительно ORM.
- [ ] Классифицировано состояние (A–E, раздел 2).
- [ ] Сделан backup и проверена возможность восстановления.
- [ ] Остановлены писатели/приложение/фоновые jobs.
- [ ] Подтверждён режим: SQLite dev или Postgres runtime.
- [ ] Подтверждено, что миграция additive/non-destructive; если нет — отдельное согласование.
- [ ] Для SQLite подтверждено наличие места на диске (копия файла + WAL/SHM).
- [ ] Есть команда rollback и критерии fail.

No-go, если любой пункт не выполнен.

### 5.2 Backup

SQLite (файловая БД):
- Остановить приложение.
- Скопировать файл БД и рядом лежащие `-wal`/`-shm` (если есть) в `C:\Users\diorl\AppData\Local\Temp\opencode\courtdraft-db-backups\<timestamp>\`.
- Проверить, что копия не нулевая и открывается read-only.

PostgreSQL:
- `pg_dump` в custom/sql формате до миграции (вне репозитория, без секретов в логах).
- Зафиксировать версию сервера, имя БД, ревизию Alembic.

### 5.3 Rollback

- **Штатный rollback**: восстановление из backup (предпочтительно для production-like данных).
- **Alembic downgrade**: только для проверенных additive-миграций и только на один шаг (`alembic downgrade -1`) при подтверждённой обратимости; после downgrade выполнить post-check.
- `alembic downgrade base` — только на пустой/тестовой БД или когда потеря схемы допустима и есть backup.
- Нельзя использовать downgrade как способ «починить» упавшую data-migration без анализа.

### 5.4 Запрет destructive

Запрещено без отдельного согласования и backup+dry-run:
- `drop table`, `drop column`, удаление индексов/ограничений с потерей данных;
- переписывание данных без backfill-маркировки и idempotency;
- `stamp head` на несовпадающей схеме;
- ручной `DELETE/UPDATE` в production-данных «чтобы миграция прошла»;
- очистка `alembic_version` вручную;
- использование `create_all` для «ремонта» существующей БД.

## 6. Feature flags (default off) и порядок отката

Источник: `DATABASE_MIGRATION_PLAN.md` (Phase 1+). Новые флаги добавляются только через `Settings` + `.env.example` + документацию (см. LOCAL_ONLY_AUDIT A5).

| Флаг | Default | Назначение |
|---|---:|---|
| `CASE_INTELLIGENCE_ENABLED` | `false` | Включает чтение/использование Case Intelligence |
| `CASE_INTELLIGENCE_SHADOW_MODE` | `true` | Shadow-режим: считать, но не влиять на основной draft pipeline |
| `EVIDENCE_REGISTRY_V2_ENABLED` | `false` | Новый evidence registry |
| `FACT_REGISTRY_V2_ENABLED` | `false` | Новый fact registry |
| `EVENT_REGISTRY_ENABLED` | `false` | Реестр событий |
| `DISPUTE_ANALYZER_ENABLED` | `false` | Анализ споров |
| `CONTRADICTION_DETECTOR_ENABLED` | `false` | Детектор противоречий |
| `CLAIM_REGISTRY_ENABLED` | `false` | Реестр требований |

Правила:
- По умолчанию всё выключено; shadow не должен влиять на итоговый draft.
- Включение — по одному флагу, с наблюдением и возможностью отката.
- Для функций, влияющих на PII/egress/внешние вызовы, перед включением требуется local-only проверка.

Порядок отката (runtime):
1. Выключить функциональные флаги (`*_ENABLED=false`), оставить/вернуть `CASE_INTELLIGENCE_SHADOW_MODE=true` или полностью выключить shadow.
2. Перезапустить приложение/воркеры, убедиться, что новый код не читает новые таблицы.
3. Остановить фоновые ingestion/analysis jobs.
4. Если проблема в данных/миграции — остановить запись, восстановить backup.
5. Только после восстановления и проверки выполнять `alembic downgrade -1` (если он заранее признан безопасным для этой миграции). При сомнении — не downgrade, а восстановление backup.

## 7. Postgres smoke: как проверять без Docker / с внешней БД

Ограничение: Docker может отсутствовать (локальная среда разработки). Реальный Postgres smoke не эмулировать SQLite-успехом.

### 7.1 Без Docker, но есть внешняя/уже поднятая PostgreSQL (предпочтительно)

1. Получить отдельную тестовую БД/схему (не production).
2. В `.env`/переменных окружения указать `DATABASE_URL=postgresql+asyncpg://...` (секреты не коммитить).
3. Выполнить:
   ```powershell
   cd D:\courtdraft-ai-t1079\backend
   $env:PYTHONPATH='D:\courtdraft-ai-t1079\backend'
   python -m alembic upgrade head
   python -m alembic current
   python -m alembic check
   ```
4. Запустить минимальный smoke приложения (`/api/health`, базовый CRUD сценарий) против этой БД.
5. Проверить FK/индексы/типы (см. SQL ниже) и timezone/UUID/JSON поведение.

### 7.2 Без Docker и без внешней PostgreSQL

- Статус Postgres smoke: **N/A (не выполнено)** — явно фиксировать в отчёте.
- Не заменять формулировкой «SQLite прошёл, значит Postgres тоже».
- Обязательная компенсация перед runtime-релизом: прогон на реальной PostgreSQL (CI job, staging, или выделенная БД).

### 7.3 Минимальные проверки Postgres (read-only)

```sql
-- таблицы
select table_name from information_schema.tables where table_schema='public' order by 1;
-- alembic
select version_num from alembic_version;
-- индексы
select tablename, indexname from pg_indexes where schemaname='public' order by 1,2;
-- внешние ключи
select tc.table_name, kcu.column_name, ccu.table_name as foreign_table, ccu.column_name as foreign_column
from information_schema.table_constraints tc
join information_schema.key_column_usage kcu on tc.constraint_name=kcu.constraint_name and tc.table_schema=kcu.table_schema
join information_schema.constraint_column_usage ccu on ccu.constraint_name=tc.constraint_name and ccu.table_schema=tc.table_schema
where tc.constraint_type='FOREIGN KEY' and tc.table_schema='public'
order by 1,2;
```

## 8. Инциденты

### 8.1 Schema drift

Признаки: `check_schema_drift()` сообщает missing columns; `alembic check` показывает diff; `inspect()` видит missing/extra tables/columns; runtime ошибки `no such column/table`.

Действия:
1. Остановить rollout/деплой.
2. Снять backup.
3. Сохранить `alembic current`, `heads`, вывод `inspect()`, ошибку приложения.
4. Классифицировать: «create-all-only», «отставшая Alembic-БД», «ручной drift», «частичная миграция».
5. Не выполнять `stamp head` при неизвестном drift.
6. Для create-all-only — только раздел 3. Для ручного drift — ручная reconciliation через additive Alembic-миграцию или восстановление эталонной схемы.

Критерий закрытия: `current==head`, `alembic check` чистый, `inspect()` без missing tables/columns, smoke пройден.

### 8.2 Failed migration

Признаки: ненулевой exit code `alembic upgrade`, частично применённая схема, ошибка SQL/constraint.

Действия:
1. Не запускать повторный `upgrade head` вслепую.
2. Сохранить полный лог ошибки и SQL-контекст.
3. Проверить `alembic current` и фактическую схему (`inspect()`).
4. Оценить транзакционность шага (SQLite DDL ограничен; Postgres обычно транзакционен, но зависит от операции).
5. Если есть частичное состояние — восстановить backup (предпочтительно) или выполнить точечную ручную reconciliation под контролем.
6. Исправлять только через новую/исправленную миграцию в коде (в рамках отдельной задачи), не «подкручивая» боевую БД вручную.

Критерий закрытия: БД восстановлена до согласованного состояния; причина зафиксирована; повторный прогон на копии успешен.

### 8.3 Locked SQLite

Признаки: `database is locked`, долгие ожидания записи.

Действия:
1. Убедиться, что нет второго процесса приложения/теста/CLI, держащего БД.
2. Проверить, что используется ожидаемый файл БД (`describe_url`).
3. Не убивать процессы деструктивно без понимания контекста; дождаться завершения или корректно остановить сервис.
4. Проверить наличие `-wal/-shm` и что backup снимается после остановки писателей.
5. Повторить миграцию только после освобождения lock.

Профилактика: перед миграцией остановить сервис; не запускать параллельные writers; учитывать, что SQLite — single-writer (см. `session.py`: WAL + busy_timeout).

## 9. Команды и критерии pass/fail

### 9.1 Стандартный набор команд (SQLite, локально)

```powershell
cd D:\courtdraft-ai-t1079\backend
$env:PYTHONPATH='D:\courtdraft-ai-t1079\backend'

python -m alembic heads
python -m alembic current
python -m alembic upgrade head
python -m alembic current
python -m alembic check
python -m alembic downgrade -1
python -m alembic upgrade head
```

### 9.2 Набор для Postgres (внешняя БД)

```powershell
cd D:\courtdraft-ai-t1079\backend
$env:PYTHONPATH='D:\courtdraft-ai-t1079\backend'
$env:DATABASE_URL='postgresql+asyncpg://USER:PASSWORD@HOST:5432/DBNAME'

python -m alembic heads
python -m alembic current
python -m alembic upgrade head
python -m alembic current
python -m alembic check
```

`downgrade` на Postgres выполнять только на тестовой копии и только для миграций с подтверждённой обратимостью.

### 9.3 Критерии pass/fail

| Проверка | Pass | Fail |
|---|---|---|
| `alembic heads` | ровно 1 head (`8c79e5eefc4b` на дату baseline) | несколько heads / неожиданный head |
| `alembic current` до upgrade (управляемая БД) | ревизия известна и объяснима | пусто при непустой БД без плана stamp; неизвестная ревизия |
| `alembic upgrade head` | exit code 0, нет SQL/constraint ошибок | любой traceback/ненулевой exit code |
| `alembic current` после upgrade | `8c79e5eefc4b (head)` или актуальный документированный head | не head / пусто |
| `alembic check` | `No new upgrade operations detected` | обнаружен diff/autogenerate операции |
| `inspect()` таблицы/колонки | missing tables/columns пусто относительно ORM | есть missing/критичный drift |
| `downgrade -1` + `upgrade head` (тест/копия) | оба шага успешны, схема восстановлена | ошибка downgrade/upgrade, потеря данных/схемы |
| Health/app smoke | `/api/health` отвечает, нет `no such table/column`, обязательные компоненты OK | 500/ошибки схемы/недоступна БД |
| Postgres smoke | выполнен на реальной PostgreSQL | помечен N/A без подмены SQLite-результатом |

## 10. Явные запреты (кратко)

- Не использовать `create_all` как механизм обновления существующей БД.
- Не делать `alembic stamp head` без inspect-подтверждения.
- Не чинить миграцию ручным DDL в обход Alembic.
- Не запускать миграцию без backup.
- Не выполнять destructive-операции без отдельного согласования.
- Не считать dev-SQLite smoke доказательством готовности PostgreSQL.
- Не включать Case Intelligence флаги по умолчанию; rollout только через feature flags и откат.
