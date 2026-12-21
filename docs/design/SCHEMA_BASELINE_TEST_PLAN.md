# SCHEMA_BASELINE_TEST_PLAN (Phase 1A)

> **Обновление:** отсутствовавшая ревизия `c0d1e2f3a4b5` восстановлена,
> baseline-ревизия `8c79e5eefc4b` реализована. `alembic upgrade head`,
> `alembic check` и `downgrade base` проходят на SQLite. Детали —
> `docs/design/PHASE_1A_REPORT.md`.

Статус: план проверки (design-only). Код/миграции/тесты не менялись.
Дата: 2026-12-05.

## 0. Основание (факты)

- Alembic env: `backend/alembic/env.py` — URL берётся из `app.config`/`build_database_url()` (не из `alembic.ini`), `render_as_batch=is_sqlite(url)`, `compare_type=True`, offline/online режимы.
- Версии миграций: `backend/alembic/versions/` (8 файлов).
- DB runtime: `backend/app/db/session.py` — SQLite/Postgres, для SQLite включены `PRAGMA foreign_keys=ON`, `journal_mode=WAL`, `synchronous=NORMAL`, `busy_timeout=60000`, `BEGIN IMMEDIATE`.
- Bootstrap: `backend/app/db/bootstrap.py` — `create_all` только для пустой БД без `alembic_version`; drift-check по отсутствующим колонкам (`inspect()`); подсказка `MIGRATE_HINT` жёстко содержит `stamp 4a19f2c7e8b1`.
- Тестовый паттерн DB: `backend/tests/test_database.py` — временный файл SQLite (`tmp_path / "test.db"`), `create_engine_and_session(...)`, `create_all()`, затем `drop_all()`; pytest-asyncio `asyncio_mode = "auto"`.
- Конфиг тестов: `backend/pyproject.toml` (`pytest>=8.3`, `pytest-asyncio>=0.24`, `--strict-markers`, маркеры `integration/e2e/mock`).
- Ограничения/риски local-only/PII: `docs/audit/LOCAL_ONLY_AUDIT.md`.
- Целевой порядок миграций Phase 1+: `docs/design/DATABASE_MIGRATION_PLAN.md`.

Не найдено: отдельные тесты Alembic-миграций (`upgrade/downgrade/alembic check`) в `backend/tests/`. В `backend/tests/conftest.py` нет фикстур для Alembic/миграций (поиск по `alembic|engine|tmp_path|db` не дал совпадений).

## 1. Текущий Alembic-граф

### 1.1 Ревизии (по статическому анализу `revision`/`down_revision`)

| Файл | Revision | Down revision | Кратко |
|---|---|---|---|
| `backend/alembic/versions/20261007_1810_0c875f68a577_initial_schema.py` | `0c875f68a577` | `None` (base) | Базовая схема |
| `backend/alembic/versions/20261008_1520_4a19f2c7e8b1_verification_sections_checked.py` | `4a19f2c7e8b1` | `0c875f68a577` | `verifications.sections_checked` |
| `backend/alembic/versions/20261103_1200_9b3e64d1c7aa_case_student_code.py` | `9b3e64d1c7aa` | `4a19f2c7e8b1` | `cases.student_code` + index |
| `backend/alembic/versions/20261103_1300_c71d5aa40e63_case_is_archived.py` | `c71d5aa40e63` | `9b3e64d1c7aa` | `cases.is_archived` + index + data update |
| `backend/alembic/versions/20261104_1200_d4f1a7c93b20_jobs_table.py` | `d4f1a7c93b20` | `c71d5aa40e63` | таблица `jobs` |
| `backend/alembic/versions/20261105_0900_a1c7f3e9d240_job_attempts.py` | `a1c7f3e9d240` | `d4f1a7c93b20` | `jobs.attempts` |
| `backend/alembic/versions/20261106_1200_c3f81a5b7d02_case_fact_registries.py` | `c3f81a5b7d02` | `a1c7f3e9d240` | `case_fact_registries` + `jobs.kind` |
| `backend/alembic/versions/9c2f1a7d4b60_passport_and_deviations.py` | `9c2f1a7d4b60` | `c0d1e2f3a4b5` (**не найден в каталоге**) | `case_passports`, `case_deviations`, update/index по `drafts.document_kind` |

Итого: 8 файлов ревизий.

### 1.2 Состояние графа (P0)

- Линейная цепочка, видимая в каталоге: `0c875f68a577 -> 4a19f2c7e8b1 -> 9b3e64d1c7aa -> c71d5aa40e63 -> d4f1a7c93b20 -> a1c7f3e9d240 -> c3f81a5b7d02`.
- `9c2f1a7d4b60` ссылается на `down_revision = c0d1e2f3a4b5`, но файл с `revision == c0d1e2f3a4b5` в `backend/alembic/versions/` не найден.
- Следствие (по статическому анализу): граф невалиден/неполон для этой ревизии; возможны ошибки разрешения графа (`alembic upgrade head/history/heads` нужно подтвердить фактическим запуском перед Phase 1A). Нельзя считать `c3f81a5b7d02` подтверждённым единственным head без фактической проверки.
- Дополнительный риск связности: `9c2f1a7d4b60` делает `UPDATE drafts SET document_kind = ...` и создаёт `uq_drafts_case_kind` по `drafts(case_id, document_kind)`, но колонка `document_kind` не создаётся в видимых ревизиях 0c875f68a577..c3f81a5b7d02; в ORM она есть (`backend/app/models/entities.py`, `class Draft`, `document_kind`). Это усиливает гипотезу о пропущенной ревизии `c0d1e2f3a4b5`.

### 1.3 Таблицы, покрытые миграциями (факт)

Покрыты миграциями (создание/изменение):
- initial (`0c875f68a577`): `cases`, `court_decisions`, `feedback_samples`, `judgment_templates`, `law_documents`, `audit_entries`, `case_analyses`, `case_documents`, `drafts`, `evidence_items`, `participants`, `document_chunks`, `draft_versions`, `verifications`.
- `4a19f2c7e8b1`: изменение `verifications` (добавлена `sections_checked`).
- `9b3e64d1c7aa`: изменение `cases` (`student_code`).
- `c71d5aa40e63`: изменение `cases` (`is_archived` + data update).
- `d4f1a7c93b20`: `jobs`.
- `a1c7f3e9d240`: изменение `jobs` (`attempts`).
- `c3f81a5b7d02`: `case_fact_registries`, изменение `jobs` (`kind`).
- `9c2f1a7d4b60` (граф сломан): `case_passports`, `case_deviations`, изменение `drafts` (data update + unique index `uq_drafts_case_kind`).

### 1.4 ORM-таблицы без подтверждённого покрытия миграциями (drift-risk)

По `backend/app/models/entities.py` (`__tablename__`) объявлены 35 таблиц. Отсутствуют в видимых migration `upgrade()` (или покрытие не подтверждено из-за сломанного графа):

- `feedback` (есть ORM, в initial есть только `feedback_samples`).
- `draft_gap_answers`.
- `users`, `user_sessions`, `auth_events`.
- `document_manifests`, `document_ingestion_jobs`, `document_processing_steps`, `document_pages`, `document_spans`.
- `case_evidence_spans`, `case_facts`, `case_amount_items`.
- `legal_acts`, `legal_provisions`, `legal_editions`, `legal_source_snapshots`.
- `case_passports`, `case_deviations` — миграция есть, но недостижима из-за missing down_revision.
- Возможный drift колонок: `drafts.document_kind` (ORM есть, создание в видимой цепочке не найдено).

Вывод: подтверждается риск schema drift, уже зафиксированный в `docs/design/DATABASE_MIGRATION_PLAN.md` (раздел 0).

## 2. Тест-матрица Phase 1A (baseline)

Цель: зафиксировать фактическое состояние и безопасно подготовить reconciliation-миграции. Тесты выполнять на изолированных БД/копиях.

### 2.1 Матрица

| ID | Сценарий | Подготовка | Действие | Ожидаемый результат | Pass/Fail |
|---|---|---|---|---|---|
| B-01 | Alembic graph sanity | Чистое рабочее дерево; не менять файлы | `alembic heads`, `alembic history`, `alembic show` | Граф разрешается; heads/база определены однозначно. При текущем состоянии ожидаемо FAIL из-за missing `c0d1e2f3a4b5` (это фиксируется как baseline-баг). | PASS если граф валиден и head(ы) объяснимы; FAIL если missing revision/неразрешимый граф без зафиксированного решения. |
| B-02 | Upgrade на пустой SQLite | Пустой temp-файл БД, `DATABASE_URL=sqlite+aiosqlite:///...` | `alembic upgrade head` | Схема создаётся до реального head. Все таблицы/индексы из достижимых миграций существуют. | PASS если upgrade завершился и smoke-запросы проходят; FAIL при ошибке графа/SQL/отсутствующих таблицах. |
| B-03 | Upgrade на legacy fixture (dev create_all-стиль) | Создать fixture SQLite с данными через ORM/`create_all` (минимум `cases`, `case_documents`, `evidence_items`, `case_fact_registries`/legacy факт-данные, где возможно) **без** `alembic_version` | Зафиксировать содержимое; выполнить контролируемый preflight; затем применить согласованную стратегию миграции (не в этом плане реализации) | Данные не потеряны; миграция не падает молча; конфликт `table already exists` диагностируется/устраняется планово. | PASS если данные сохранены и итоговая схема соответствует ожиданию; FAIL при потере данных/необъяснимом падении. |
| B-04 | Upgrade на legacy fixture с Alembic stamp | БД с legacy данными и корректной `alembic_version` (только после подтверждения правильной ревизии) | `alembic upgrade head` | Применяются только недостающие ревизии; существующие данные сохранены. | PASS если upgrade идемпотентен по данным и схема консистентна. |
| B-05 | Downgrade -1 (последняя достижимая ревизия) | Отдельная temp-БД после успешного `upgrade head` | `alembic downgrade -1` | Откатывается ровно одна ревизия; схема/данные в ожидаемом состоянии. | PASS если downgrade успешен и последствия соответствуют ревизии. |
| B-06 | Downgrade base (только на тестовой БД) | Отдельная temp-БД после успешного `upgrade head` | `alembic downgrade base` | Все достижимые миграции откатываются; таблицы удаляются согласно downgrade. | PASS если откат полный и без ошибок; FAIL если необратимые шаги/ошибки. |
| B-07 | Повторный upgrade после downgrade | БД после B-05/B-06 | `alembic upgrade head` повторно | Повторное применение успешно; схема идентична B-02. | PASS если повторный upgrade успешен. |
| B-08 | Idempotence / повторный `upgrade head` | БД уже на head | `alembic upgrade head` ещё раз | No-op без ошибок и без побочных изменений данных. | PASS если команда успешна и данные неизменны. |
| B-09 | FK/PRAGMA smoke (SQLite) | БД после upgrade | SQL smoke: проверка `PRAGMA foreign_keys`, попытка нарушения FK, каскадное удаление | FK включены (`session.py`), нарушение FK отклоняется, каскад работает. | PASS при ожидаемом поведении FK/cascade. |
| B-10 | ORM smoke по критичным таблицам | БД после upgrade | CRUD smoke через SQLAlchemy/репозитории на существующих таблицах (`cases`, `case_documents`, `evidence_items`, `jobs`, `case_fact_registries`, `case_passports/case_deviations` если в графе) | Insert/select/update/delete работают; JSON/UUID/DateTime(tz) читаются. | PASS если smoke зелёный. |

### 2.2 Ожидаемые baseline-результаты на текущем состоянии репозитория

- B-01: **ожидаемый FAIL/блокер** до исправления графа (missing `c0d1e2f3a4b5`, ссылка из `9c2f1a7d4b60`).
- B-02..B-10: полный прогон **не подтверждён** в этом read-only аудите (миграции не запускались). Фактический результат должен быть записан в отчёт выполнения Phase 1A.
- Любой успех B-02 на цепочке до `c3f81a5b7d02` не означает покрытие ORM-схемы: остаётся drift по trace/legal/auth/gap/passport таблицам/колонкам.

## 3. Проверка drift (что доступно / что добавить)

### 3.1 Доступно сейчас (факт)

- `backend/app/db/bootstrap.py::check_schema_drift()` — сравнивает колонки ORM (`Base.metadata.tables`) с фактическими колонками через `inspect()`; возвращает отсутствующие колонки в существующих таблицах.
  - Ограничение: не проверяет отсутствующие таблицы (пропускает их), не сравнивает индексы/типы/FK/nullable/default/unique, не сверяет Alembic revision.
- `backend/app/db/bootstrap.py::schema_needs_creation()` — проверяет наличие `alembic_version` и пустоту БД.
- `backend/alembic/env.py` — `compare_type=True`, `render_as_batch=is_sqlite(url)`.
- Alembic CLI доступен как зависимость (`backend/pyproject.toml`: `alembic>=1.14`).

### 3.2 Рекомендуемые проверки drift (Phase 1A)

| Проверка | Что ловит | Статус в проекте | Как использовать |
|---|---|---|---|
| `alembic current` / `alembic heads` / `alembic history` | Несовпадение ревизии БД и кода, multiple heads, missing revisions | CLI доступен; теста нет | Запускать на копии dev/runtime БД перед upgrade. |
| `alembic upgrade head --sql` (offline SQL) на SQLite/Postgres URL | Ошибки генерации SQL/графа без применения | CLI доступен; теста нет | Smoke на пустом URL/контексте; не заменяет реальный upgrade. |
| `alembic check` | Diff автогенерации (модели vs миграции) | Команда Alembic обычно доступна, но проектный тест/скрипт **не найден** | Добавить как проверку после reconciliation; учитывать ложноположительные шумы — фиксировать результат вручную. |
| `inspect()` таблицы/колонки/индексы/FK (`sqlalchemy.inspect`) | Отсутствующие таблицы/колонки/индексы/FK | Частично есть (`check_schema_drift`) | Расширить тестом: сравнить `Base.metadata` и фактическую схему после `upgrade head`. |
| Сравнение metadata после upgrade (`Base.metadata` vs DB) | Schema drift после миграций | **Не найдено** | Нужен тест в Phase 1A: после `upgrade head` проверить отсутствие missing tables/columns. |
| `compare_metadata` / autogenerate context (программно) | Различия metadata и БД | **Не найдено** в тестах | Использовать осторожно; для CI/локального gate предпочесть `alembic check` + явные assert’ы по критичным таблицам. |

### 3.3 Минимальный обязательный drift-check для Phase 1A

1. Фактический граф Alembic валиден (`heads/history/current`).
2. После `upgrade head` в пустой SQLite существуют все ORM-таблицы, которые Phase 1A считает обязательными (или явно задокументированы исключения).
3. `check_schema_drift()` возвращает пустой список.
4. Отдельная проверка отсутствующих таблиц (дополнение к текущему drift-check, который ловит только колонки).
5. Для Postgres — тот же набор smoke-проверок на копии/пустой БД.

## 4. Postgres-проверка

### 4.1 Что обязательно

- `upgrade head` на пустой Postgres (чистая схема).
- `upgrade head` на копии/снимке production-like данных (если есть). Реальный production snapshot в репозитории **не найден**.
- Проверка FK/уникальностей/индексов (`information_schema`, `pg_indexes`) для таблиц, затронутых миграциями.
- Проверка типов: UUID, `DateTime(timezone=True)`, JSON, Boolean/Integer/String/Text без Postgres-only типов.
- Smoke CRUD на ORM для ключевых таблиц.
- Проверка `alembic current/heads` и отсутствие drift после upgrade.

### 4.2 Риски

- SQLite проходит, Postgres падает на DDL/ограничениях/типах/транзакциях.
- Исторические миграции с data update (`c71d5aa40e63`, `9c2f1a7d4b60`) ведут себя по-разному на реальных объёмах/блокировках.
- Несовпадение реальной runtime-схемы (если ранее использовался `create_all`) с Alembic-историей.
- Нельзя проверять destructive downgrade на production-like данных вне изолированной копии.

### 4.3 Как не ломать dev SQLite

- Не использовать runtime `DATABASE_URL` из `.env` для тестов миграций; всегда передавать временный SQLite URL.
- Для Postgres-проверок использовать отдельный тестовый DSN/контейнер/БД; не указывать путь к `storage/courtdraft.db`.
- Тесты миграций запускать на копии файла БД (`Copy-Item`) или на новом temp-файле.
- Не запускать `downgrade base`/`drop` на dev-базе.
- Не смешивать `create_all` и `alembic upgrade` в одной и той же тестовой БД без явного сценария (это отдельный legacy-fixture кейс B-03/B-04).

## 5. Fixtures

### 5.1 Минимальные fixtures для Phase 1A

| Fixture | Назначение | Состав данных (минимум) | PII-правила |
|---|---|---|---|
| `empty_sqlite_db` | B-02/B-05/B-06/B-07/B-08 | Пустой temp SQLite файл | Без данных |
| `legacy_case_fixture` | B-03/B-04/B-10 | 1 `case` (синтетический), 1-2 `case_documents`, 1 `evidence_item`, 1 `draft` + 1 `draft_version` (если применимо), 1 `case_fact_registry` payload/summary | Только синтетические/обезличенные значения (`TEST-*`, `Суд`, `Иванов Иван Иванович (пример)`), без реальных дел/документов |
| `alembic_versioned_fixture` | B-04 | Копия legacy fixture + корректная `alembic_version` | Как выше |
| `postgres_empty` | Postgres smoke | Пустая схема в отдельной БД | Без данных |
| `postgres_snapshot_copy` | Pre-runtime проверка | Копия snapshot/staging dump | Только анонимизированный snapshot; реальные материалы дел не использовать |

### 5.2 Правила PII/безопасности для fixtures

- Не копировать `data/storage`, реальные `*.db`, `audit.jsonl`, originals/masking артефакты в тестовые fixtures.
- Не использовать реальные номера дел, ФИО, адреса, телефоны, номера документов.
- Текстовые payload/JSON в fixtures заполнять нейтральными синтетическими строками.
- Для snapshot Postgres использовать только заранее обезличенную копию; если копия не обезличена — тест не запускать.

## 6. Команды (PowerShell) и критерии pass/fail

> Команды ниже — для Phase 1A выполнения. В этом read-only плане они не запускались.

### 6.1 Подготовка (изолированная SQLite копия/пустая БД)

```powershell
cd D:\courtdraft-ai-t1079\backend
$tmp = New-Item -ItemType Directory -Force -Path "$env:TEMP\courtdraft-schema-baseline"
$db = Join-Path $tmp.FullName "baseline.db"
$env:DATABASE_URL = "sqlite+aiosqlite:///$($db -replace '\\','/')"
```

Pass: переменная указывает на temp-файл, не на `data/storage/courtdraft.db`.

### 6.2 Граф и ревизии

```powershell
cd D:\courtdraft-ai-t1079\backend
.venv\Scripts\python.exe -m alembic heads
.venv\Scripts\python.exe -m alembic history --verbose
.venv\Scripts\python.exe -m alembic current
```

Pass: команды завершаются успешно; heads определены; missing revisions отсутствуют.
Fail (текущий ожидаемый риск): ошибка из-за `c0d1e2f3a4b5`.

### 6.3 Upgrade с нуля (SQLite)

```powershell
cd D:\courtdraft-ai-t1079\backend
Remove-Item Env:\DATABASE_URL -ErrorAction SilentlyContinue
$tmp = New-Item -ItemType Directory -Force -Path "$env:TEMP\courtdraft-schema-baseline"
$db = Join-Path $tmp.FullName "empty-upgrade.db"
if (Test-Path $db) { Remove-Item $db -Force }
$env:DATABASE_URL = "sqlite+aiosqlite:///$($db -replace '\\','/')"
.venv\Scripts\python.exe -m alembic upgrade head
.venv\Scripts\python.exe -m alembic current
```

Pass: exit code 0, `current == head`.
Fail: любая SQL/graph ошибка.

### 6.4 Smoke-проверка таблиц/колонок (SQLite, после upgrade)

```powershell
cd D:\courtdraft-ai-t1079\backend
@'
import asyncio, os
from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import create_async_engine

async def main():
    engine = create_async_engine(os.environ["DATABASE_URL"], future=True)
    async with engine.connect() as conn:
        tables = await conn.run_sync(lambda sync: inspect(sync).get_table_names())
        print("tables:", len(tables))
        print("alembic_version" in tables)
        print("cases" in tables)
        res = await conn.execute(text("SELECT version_num FROM alembic_version"))
        print(res.fetchall())
    await engine.dispose()

asyncio.run(main())
'@ | Set-Content "$env:TEMP\courtdraft_schema_smoke.py" -Encoding UTF8
.venv\Scripts\python.exe "$env:TEMP\courtdraft_schema_smoke.py"
```

Pass: `alembic_version` есть, ожидаемые таблицы есть, версия читается.

### 6.5 Downgrade/повторный upgrade (только temp-БД)

```powershell
cd D:\courtdraft-ai-t1079\backend
.venv\Scripts\python.exe -m alembic downgrade -1
.venv\Scripts\python.exe -m alembic current
.venv\Scripts\python.exe -m alembic upgrade head
.venv\Scripts\python.exe -m alembic current
```

Pass: оба шага успешны, финальный `current == head`.

### 6.6 Legacy fixture (копия/изолированная БД, без PII)

```powershell
cd D:\courtdraft-ai-t1079\backend
$tmp = New-Item -ItemType Directory -Force -Path "$env:TEMP\courtdraft-schema-baseline"
$legacy = Join-Path $tmp.FullName "legacy-fixture.db"
Copy-Item <PATH_TO_SYNTHETIC_FIXTURE_DB> $legacy -Force
$env:DATABASE_URL = "sqlite+aiosqlite:///$($legacy -replace '\\','/')"
.venv\Scripts\python.exe -m alembic current
.venv\Scripts\python.exe -m alembic upgrade head
```

Pass: данные сохранены, upgrade завершён.
Fail: потеря данных, `table already exists` без согласованного preflight-плана, ошибка FK/индекса.

Примечание: путь `<PATH_TO_SYNTHETIC_FIXTURE_DB>` должен указывать на синтетическую fixture-копию, не на реальную dev/production БД.

### 6.7 Postgres (изолированный DSN)

```powershell
cd D:\courtdraft-ai-t1079\backend
$env:DATABASE_URL = "postgresql+asyncpg://<user>:<password>@<host>:<port>/<test_db>"
.venv\Scripts\python.exe -m alembic upgrade head
.venv\Scripts\python.exe -m alembic current
.venv\Scripts\python.exe -m alembic downgrade -1
.venv\Scripts\python.exe -m alembic upgrade head
```

Pass: команды успешны на тестовой Postgres БД; schema smoke пройден.
Fail: диалектные ошибки DDL/FK/индексов/типов.

## 7. Rollback-проверка и ограничения

- Обязательно проверять `downgrade -1` только на temp/test БД после успешного `upgrade head`.
- `downgrade base` — только на отдельной пустой/тестовой БД; не на dev-файле с нужными данными и не на runtime-копии без backup.
- Перед любым ручным применением на runtime Postgres: dump/backup + запись `alembic current`.
- Для миграций с data update (`c71d5aa40e63`, `9c2f1a7d4b60`) rollback-проверка должна включать проверку данных до/после (не только DDL).
- Если схема уже использовалась данными после additive migration, предпочтителен rollback кода (feature flags off), а не `alembic downgrade` (согласовано с `docs/design/DATABASE_MIGRATION_PLAN.md`).
- Ограничение текущего состояния: downgrade/upgrade нельзя считать проверенными до починки missing revision `c0d1e2f3a4b5`.

## 8. Что нельзя делать (destructive) и как изолировать тестовую БД

### Нельзя делать

- Не запускать `alembic downgrade`, `drop_all`, `DROP TABLE`, ручной `DELETE` на `data/storage/courtdraft.db` или на любой runtime/production-like БД.
- Не использовать реальные материалы дел, реальные audit/masking артефакты, реальные персональные данные в fixture.
- Не применять `alembic stamp` на непроверенной БД (особенно с учётом устаревшей подсказки в `backend/app/db/bootstrap.py`, `MIGRATE_HINT` указывает на `4a19f2c7e8b1`).
- Не "чинить" граф миграций правкой истории на уже применённой БД без backup и зафиксированного плана.
- Не запускать миграции против неочищенного `DATABASE_URL` из `.env`.

### Как изолировать

- Для SQLite: всегда новый файл в `%TEMP%` или явная копия fixture (`Copy-Item`) перед каждым destructive-сценарием.
- Для Postgres: отдельная БД/схема/контейнер с одноразовым DSN; никакого общего DSN с dev/runtime.
- Перед каждым сценарием печатать/логировать целевой DSN (без пароля) и `alembic current`.
- После сценария удалять только temp-файлы теста.

## 9. Итоговый чек-лист Phase 1A

- [ ] Подтверждён фактический Alembic-граф (`heads/history/current`) на чистом окружении; missing revision `c0d1e2f3a4b5` либо устранён, либо задокументирован как блокер.
- [ ] Определён и зафиксирован реальный head (или согласованные multiple heads) для репозитория.
- [ ] `upgrade head` проходит на пустой SQLite temp-БД.
- [ ] `upgrade head` проверен на legacy fixture (synthetic, без PII) с сохранением данных.
- [ ] Проверены `downgrade -1` и повторный `upgrade head` на temp SQLite.
- [ ] `downgrade base` проверен только на отдельной пустой тестовой БД (если граф поддерживает).
- [ ] Выполнен drift-check: `check_schema_drift()` пустой + проверка отсутствующих таблиц/критичных индексов/FK.
- [ ] Зафиксирован отчёт по ORM-таблицам, отсутствующим в Alembic (trace/legal/auth/gap/feedback/passport/document_kind drift).
- [ ] Postgres smoke (`upgrade head`, smoke CRUD/FK/индексы) выполнен на изолированной тестовой БД.
- [ ] Зафиксированы ограничения rollback/data-migration и обновлены риски в плане Phase 1B перед реализацией.
