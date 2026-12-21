# Runtime Enablement Plan — Phase 2B / Phase 3 (тестовый стенд)

Дата: 2026-12-05  
Статус: план включения (без изменений кода/миграций/конфига production).  
Область: контролируемое включение Phase 2B (provenance links + integrity + backfill) и Phase 3 (Event Registry) в режиме shadow/изолированного прогона на тестовом стенде.

Источники: `PHASE_2B_REPORT.md`, `PHASE_2B_DRYRUN_REPORT.md`, `PHASE_3_REPORT.md`, `FEATURE_FLAGS.md`, `DB_ROLLOUT_POLICY.md`, `backend/app/config.py`, `docs/audit/TZ_COVERAGE.md`, `scripts/migration_smoke.py`, `scripts/backfill_evidence_links.py`, `scripts/seed_phase2b_stand.py`.

## 1. Предусловия

### 1.1 Общие (go/no-go)

| Предусловие | Проверка | Pass | Fail / действие |
|---|---|---|---|
| Backup БД | Снять backup до любых миграций/включений (раздел 5 `DB_ROLLOUT_POLICY.md`) | Есть проверяемая копия, приложение остановлено | No-go: не мигрировать, не включать флаги |
| Контур стенда изолирован | Отдельная БД/каталог данных; не `data/cases/courtdraft.db` production/dev с реальными делами | URL указывает на тестовую БД; в логах/команде виден ожидаемый `DATABASE_URL` | No-go: риск порчи/утечки данных |
| Нет писателей | Backend/workers/jobs остановлены | Процессов, пишущих в БД, нет | Остановить сервис; SQLite lock = инцидент |
| Код/миграции соответствуют отчётам | `git status`/`git diff` не требуются агентом; оператор подтверждает сборку Phase 2B/3 | Тесты/линтер из отчётов зелёные на этой ревизии | No-go до воспроизведения зелёного baseline |
| Local-only | `.env` не включает cloud/remote | `LLM_PROVIDER!=openai`, `ALLOW_CLOUD_LLM=false`, `LEGAL_REMOTE_MCP_ENABLED=false`, `LEGAL_GARANT_ENABLED=false` | Fail-closed: исправить конфиг |
| PII-политика | Стендовые данные синтетические или обезличенные | Нет реальных ФИО/адресов/номеров дел в тест-наборе и логах | No-go до обезличивания (п.45 ТЗ) |

### 1.2 БД: миграции и head

Целевая Alembic-цепочка для Phase 2B/3 (факт из отчётов):
- Phase 2B link-таблицы: `20261205_1800_b2d4e6f8a1c3_case_fact_amount_evidence_links.py` (`down_revision` = baseline Phase 1A head).
- Phase 3 Event Registry: `20261205_1846_684b915dc527_case_events_registry.py` (`down_revision` = `b2d4e6f8a1c3`).

Команды preflight (PowerShell, из `backend/`):

```powershell
cd D:\courtdraft-ai-t1079\backend
$env:PYTHONPATH='D:\courtdraft-ai-t1079\backend'
python -m alembic heads
python -m alembic current
python -m alembic history --verbose | Select-Object -First 60
```

Критерии:
- `alembic heads` — один head, ожидаемо `684b915dc527` (Phase 3) на данной ревизии.
- `alembic current` — известная ревизия; для существующей create-all БД см. раздел 3 `DB_ROLLOUT_POLICY.md` (backup + inspect + stamp только на подтверждённую ревизию, не `stamp head` вслепую).
- Перед upgrade: backup сделан.

Применение на тестовой БД:

```powershell
python -m alembic upgrade head
python -m alembic current
python -m alembic check
```

Pass: `current == head`, `alembic check` = `No new upgrade operations detected`.

### 1.3 SQLite / PostgreSQL

| Контур | Политика | Статус/ограничение |
|---|---|---|
| SQLite (dev/стенд) | Допустим для dry-run/backfill/integration smoke по процедуре; перед миграцией остановить писателей; учитывать WAL/lock | Phase 2B dry-run проверен на временной SQLite (`PHASE_2B_DRYRUN_REPORT.md`). Migration smoke SQLite — OK. |
| PostgreSQL (runtime-like) | Обязателен перед production/runtime rollout; только отдельная тестовая БД; только `alembic upgrade head`, без `create_all` | **Postgres smoke не выполнен** (Phase 2B/3 отчёты, TZ coverage). Не подменять успехом SQLite. |

Минимальный Postgres smoke (внешняя тестовая БД, без Docker-обязательства):

```powershell
cd D:\courtdraft-ai-t1079\backend
$env:PYTHONPATH='D:\courtdraft-ai-t1079\backend'
$env:DATABASE_URL='postgresql+asyncpg://USER:PASSWORD@HOST:5432/DBNAME'  # тестовая БД
python -m alembic upgrade head
python -m alembic current
python -m alembic check
```

Post-check SQL (read-only): наличие `alembic_version`, `case_fact_evidence_links`, `case_amount_evidence_links`, 5 Event-таблиц, FK/индексов (см. `DB_ROLLOUT_POLICY.md` §7.3).

### 1.4 Seed стенда

Для Phase 2B использовать только синтетический сидер:

```powershell
$py = 'C:\Users\diorl\AppData\Local\Programs\Python\Python314\python.exe'
$env:PYTHONPATH='D:\courtdraft-ai-t1079\backend'
& $py .\scripts\seed_phase2b_stand.py --db-path $env:TEMP\phase2b_stand_manual\stand.db --force
```

Ожидание: JSON summary с `case_number=STAND-2B-001`, 4 spans, 4 facts (id_match, quote_exact, quote_ambiguous, missing_span_id). Данные PII-safe.

Для Phase 3 отдельного runtime seed-скрипта нет; проверка выполняется pytest/интеграционными тестами на изолированной БД (см. шаг 4).

## 2. Порядок включения

Строгий порядок: **один шаг — одно изменение — наблюдение — решение go/no-go**. Не включать несколько новых capability одновременно (FEATURE_FLAGS §7.3).

| Шаг | Что включаем | Режим | Влияет на draft? |
|---:|---|---|---|
| 0 | Baseline / миграции / smoke | read-only + migration на тестовой БД | Нет |
| 1 | Phase 2B linking | флаг ON, только тестовый стенд | Нет (additive dual-write/link tables) |
| 2 | Phase 2B integrity | флаг ON после шага 1 | Нет, но ingestion trace помечает `REVIEW_REQUIRED`/`SOURCE_UNAVAILABLE` |
| 3 | Phase 2B versioning (опционально) | флаг ON после шага 2 | Нет (metadata) |
| 4 | Phase 2B backfill | ручной CLI, dry-run затем apply | Нет (пишет только link-таблицы) |
| 5 | Event Registry shadow | только изолированный прогон тестов/сервисных вызовов; без runtime hook | Нет (Phase 3 не подключён к draft runtime) |

> Phase 3 не имеет runtime feature flag в `config.py` (`event_registry_enabled` отсутствует; подтверждено `PHASE_3_REPORT.md` и `config.py`). Поэтому «включение» Phase 3 на стенде = запуск контролируемых тестов/скриптовых сценариев на тестовой БД, а не переключение env-флага в работающем backend.

## 3. Шаги включения (флаг / команда / метрики / rollback)

### Шаг 0 — Baseline

- **Флаги:** все Phase 2B OFF (`case_fact_evidence_linking_enabled=false`, `case_evidence_integrity_enabled=false`, `case_evidence_backfill_enabled=false`, `case_evidence_versioning_enabled=false`).
- **Команды:**
  ```powershell
  cd D:\courtdraft-ai-t1079\backend
  $env:PYTHONPATH='D:\courtdraft-ai-t1079\backend'
  python -m pytest -q
  .\venv\Scripts\ruff.exe check app tests alembic
  .\venv\Scripts\mypy.exe app
  python ..\scripts\migration_smoke.py
  ```
- **Ожидаемые метрики/логи:** pytest 100% pass; ruff/mypy clean; migration smoke `SMOKE OK`; `/api/health` не хуже DEGRADED по необязательным компонентам.
- **Rollback:** не требуется (read-only). При падении baseline — не продолжать.

### Шаг 1 — Phase 2B linking (fact -> evidence span)

- **Флаг:** `CASE_FACT_EVIDENCE_LINKING_ENABLED=true` (единственный новый флаг на этом шаге).
- **Команда/действие:**
  1. В `.env` тестового стенда: `CASE_FACT_EVIDENCE_LINKING_ENABLED=true`.
  2. Перезапустить backend.
  3. Прогнать контролируемый сценарий извлечения фактов на тестовом деле (существующий flow с fact registry), затем проверить link-таблицу.
- **Проверка (read-only SQL на тестовой БД):**
  - появились строки в `case_fact_evidence_links` только для фактов с однозначным/нормализованным совпадением;
  - `quote_match_status` = `exact` или `unverified` (normalized) — как в `PHASE_2B_REPORT.md`;
  - для ambiguous/not_found ссылок нет.
- **Ожидаемые метрики/логи:** отсутствие ошибок в логах fact_service/trace; `links_created` растёт; нет роста ошибок draft pipeline. Тест-ориентир: `tests/test_trace_evidence_links.py`, `tests/test_fact_service_trace_linking.py`.
- **Rollback:** `CASE_FACT_EVIDENCE_LINKING_ENABLED=false`, перезапуск. Новые link-строки остаются в БД, но не создаются; legacy `CaseFact.evidence_span_ids`/JSON не затронуты. Данные link-таблицы не удалять без backup.

### Шаг 2 — Phase 2B integrity

- **Флаг:** `CASE_EVIDENCE_INTEGRITY_ENABLED=true` (при уже включённом шаге 1 или отдельно, но включать по одному).
- **Команда/действие:**
  1. В `.env`: `CASE_EVIDENCE_INTEGRITY_ENABLED=true`.
  2. Перезапустить backend.
  3. Прогнать ingestion тестового дела/документа.
- **Ожидаемые метрики/логи:** trace-строки получают статусы `SOURCE_VERIFIED` / `REVIEW_REQUIRED` / `SOURCE_UNAVAILABLE` согласно валидации; ошибки integrity изолированы (не валят ingestion). Тест-ориентир: `tests/test_case_evidence_ingestion_integrity.py`.
- **Деградация (ожидаемая/контролируемая):** часть span помечена `REVIEW_REQUIRED` при несовпадении quote/offset/hash — это не падение, а сигнал проверки.
- **Rollback:** `CASE_EVIDENCE_INTEGRITY_ENABLED=false`, перезапуск. Уже проставленные статусы остаются как audit-след; новые не вычисляются.

### Шаг 3 — Phase 2B versioning (опционально)

- **Флаг:** `CASE_EVIDENCE_VERSIONING_ENABLED=true`.
- **Команда/действие:** включить флаг, перезапустить, прогнать ingestion.
- **Ожидаемые метрики/логи:** у trace-строк заполняется `source_version`/version metadata (sha256 source + document version + text hash). Тест-ориентир: покрыт в ingestion/integration тестах Phase 2B.
- **Rollback:** `CASE_EVIDENCE_VERSIONING_ENABLED=false`, перезапуск. Существующие metadata остаются.

### Шаг 4 — Backfill (dry-run -> apply)

- **Флаг-политика:** `CASE_EVIDENCE_BACKfill_ENABLED=true` только на время контролируемого запуска backfill на стенде; после завершения вернуть `false`. (Имя по `config.py`: `case_evidence_backfill_enabled`.)
- **Команды (тестовая БД, сначала dry-run):**
  ```powershell
  $py = 'C:\Users\diorl\AppData\Local\Programs\Python\Python314\python.exe'
  $env:PYTHONPATH='D:\courtdraft-ai-t1079\backend'
  $env:DATABASE_URL='sqlite+aiosqlite:///C:/Users/diorl/AppData/Local/Temp/phase2b_stand_manual/stand.db'  # пример
  $caseId = '<case_id>'

  # Dry-run (по умолчанию безопасный)
  & $py .\scripts\backfill_evidence_links.py --dry-run --case-id $caseId --limit 100

  # Apply только после review dry-run summary
  & $py .\scripts\backfill_evidence_links.py --apply --case-id $caseId --limit 100

  # Повторный apply — проверка идемпотентности
  & $py .\scripts\backfill_evidence_links.py --apply --case-id $caseId --limit 100
  ```
- **Ожидаемые метрики/логи (по факту dry-run стенда):**
  - dry-run: `mode=dry-run`, `dry-run: no DB writes/commits will be performed`, `errors=0`, `linked_new` показывает кандидатов, но БД не меняется.
  - apply: `linked_new > 0` только для ожидаемых связей, `ambiguous/unresolved/not_found` видны в counters/reasons.
  - повторный apply: `linked_new=0`, `skipped_existing` = ранее созданные, набор связей не меняется.
- **Rollback:** до apply — нет (dry-run). После apply — выключить флаги Phase 2B, остановить backfill; при необходимости восстановить БД из backup. Автоматического удаления созданных links нет; `alembic downgrade -1` удалит link-таблицы только если принято решение потерять link-данные (после backup).
- **Ограничения:** скрипт печатает summary как Python-dict repr (не JSON); quote-fallback только для уникального кандидата; ambiguous/missing пропускаются (fail-closed).

### Шаг 5 — Event Registry shadow (Phase 3)

- **Флаг:** отдельного `EVENT_REGISTRY_ENABLED` в `config.py` **нет** (Phase 3 report). Не добавлять флаг в рамках этого плана.
- **Команда/действие (изолированный shadow-прогон):**
  ```powershell
  cd D:\courtdraft-ai-t1079\backend
  $env:PYTHONPATH='D:\courtdraft-ai-t1079\backend'
  python -m pytest tests/test_event_identity.py tests/test_event_registry.py tests/test_event_fixtures.py tests/test_event_identity_integration.py -v
  python ..\scripts\migration_smoke.py
  ```
  При необходимости ручного smoke — только отдельный скрипт/pytest на тестовой БД, вызывающий `EventRegistryService` напрямую; не подключать к draft endpoint.
- **Ожидаемые метрики/логи:** 59 targeted тестов зелёные (12+9+31+7 по отчёту), migration smoke OK, `alembic check` без diff. Нет записей в Event-таблицах от основного draft pipeline.
- **Критерий shadow:** Event-таблицы могут заполняться только контролируемым тестовым/скриптовым запуском; основной draft/verification/export не читает и не меняет результат из-за Event-слоя.
- **Rollback:** не запускать Event-сценарии; при необходимости `alembic downgrade -1` удаляет только Event-таблицы (после link-миграции учитывать порядок ревизий) и только после backup. Код Phase 3 не затрагивает draft pipeline.

## 4. Критерии pass/fail и деградация

### 4.1 Pass (для перехода к следующему шагу)

- Preflight пройден, backup есть, БД тестовая.
- `alembic current == head`, `alembic check` чистый.
- Целевые тесты шага зелёные; полный `pytest` не хуже baseline.
- Dry-run backfill: `errors=0`, нет записей в link-таблице.
- Apply backfill: `errors=0`, созданы только ожидаемые связи, повторный apply идёмпотентен.
- Нет ошибок/исключений в логах основного draft pipeline.
- Никаких PII в логах/артефактах стенда.

### 4.2 Fail (стоп)

- Любая ошибка миграции / несовпадение `current` и `head`.
- `errors > 0` в backfill summary.
- Dry-run создал строки в `case_fact_evidence_links`.
- Повторный apply увеличил число связей или изменил набор.
- Появились дубли/конфликты уникальности, кроме ожидаемого skip.
- Draft pipeline начал падать/менять статус после включения флага.
- Признаки non-local egress или использование реальных персональных данных.

### 4.3 Что считать деградацией (не авария, но требует review)

| Сигнал | Почему деградация | Действие |
|---|---|---|
| `unresolved > 0`, `ambiguous > 0`, `not_found > 0` при backfill | Ожидаемое fail-closed поведение; часть фактов не связана | Зафиксировать причины (`reasons`), не форсировать линковку |
| `REVIEW_REQUIRED` / `SOURCE_UNAVAILABLE` при integrity | Источник/offset/quote не подтверждён | Разбор кейса; не подтверждать факт автоматически |
| `linked_new` меньше числа фактов с quote | Нормально при ambiguous/missing/неуникальном кандидате | Проверить выборку вручную |
| Предупреждения по missing Postgres smoke | Неполная уверенность для runtime | Не считать стенд production-ready |
| Event identity возвращает `REVIEW`/`NO_MERGE` | Защитное поведение против over-merge | Ожидаемо; ручной review до merge |
| Длинный прогон на CPU | Ограничение среды 8 GB / CPU | Уменьшить `--limit/--batch-size`, запускать вне пиков |

## 5. Что не включать в production и почему

| Не включать | Почему |
|---|---|
| Любые Phase 2B флаги по умолчанию для всех дел | Default OFF по ТЗ/FEATURE_FLAGS; нужен пилот на тестовой БД и наблюдение. |
| `CASE_EVIDENCE_BACKFILL_ENABLED=true` постоянно | Backfill — ручная/контролируемая операция; постоянное включение создаёт риск неконтролируемых запусков. |
| Массовый apply backfill без dry-run и без backup | Может создать неверные/неожиданные links; dry-run обязателен. |
| Backfill на реальной БД без изоляции case/limit | Нагрузка и риск неконтролируемых изменений. |
| Event Registry в draft runtime | Phase 3 не интегрирован в runtime, нет UI review/merge/split, нет feature flag в config, есть риск over-merge/provenance gaps. |
| Auto-merge событий без anchors / без review | Запрещено правилами Phase 3: событие без provenance/якорей не подтверждается. |
| Включение всех Phase 2B флагов одновременно на первом пилоте | Нарушает правило «одна capability за раз»; усложняет rollback. |
| `alembic downgrade` на production без backup/оценки потери данных | Downgrade link/event таблиц удаляет данные этих таблиц. |
| PostgreSQL rollout без реального Postgres smoke | SQLite smoke не эквивалентен Postgres (типы/FK/индексы/поведение). |
| Любой cloud/remote LLM/legal source (`openai`, `ALLOW_CLOUD_LLM`, remote MCP/Garant) | Нарушение local-only (ТЗ п.44, startup guard, EGRESS_GAP_REPORT). |
| Экспериментальные флаги (`CRAM/DECISION_MODEL/MULTI_HYPOTHESIS/PLATO_KEY_*`) | Эксперименты, default off, запрещены в production runtime. |

## 6. Чек-лист оператора

- [ ] Подтвердить, что БД тестовая; записать `DATABASE_URL`/путь к файлу.
- [ ] Остановить backend/workers; убедиться, что нет писателей.
- [ ] Сделать backup БД (SQLite: файл + WAL/SHM; Postgres: `pg_dump`).
- [ ] Проверить local-only env: `ALLOW_CLOUD_LLM=false`, `LLM_PROVIDER!=openai`.
- [ ] Выполнить preflight: `alembic heads/current/history`, inspect состояния.
- [ ] Выполнить `alembic upgrade head` на тестовой БД; проверить `current==head`, `alembic check`.
- [ ] Прогнать baseline: `pytest`, `ruff`, `mypy`, `migration_smoke.py`.
- [ ] Подготовить PII-safe seed (`seed_phase2b_stand.py`) или согласованный тестовый набор.
- [ ] Включить только `CASE_FACT_EVIDENCE_LINKING_ENABLED=true`; перезапустить; проверить логи/связи.
- [ ] Включить только `CASE_EVIDENCE_INTEGRITY_ENABLED=true`; перезапустить; проверить статусы.
- [ ] (Опционально) Включить `CASE_EVIDENCE_VERSIONING_ENABLED=true`.
- [ ] Включить `CASE_EVIDENCE_BACKFILL_ENABLED=true` только на окно backfill.
- [ ] Запустить backfill `--dry-run --case-id ... --limit ...`; сохранить summary.
- [ ] Проверить dry-run: `errors=0`, link-таблица не изменилась.
- [ ] Запустить backfill `--apply ...`; сохранить summary.
- [ ] Запустить повторный `--apply ...`; убедиться в идемпотентности.
- [ ] Выключить `CASE_EVIDENCE_BACKFILL_ENABLED=false`.
- [ ] Прогнать Event targeted pytest (shadow-проверка); убедиться, что draft runtime не затронут.
- [ ] Зафиксировать результаты (команды, summary, counts, ошибки, решение go/no-go).
- [ ] При инциденте: выключить флаги, остановить сервис, восстановить backup.

## 7. Риски

| Риск | Уровень | Проявление | Контроль / откат |
|---|---|---|---|
| PII в данных/логах | высокий | Реальные ФИО/адреса/документы в стенде или логах | Только синтетические/обезличенные данные; не логировать содержимое документов; проверка артефактов перед передачей |
| Stale/неверные links | средний | Факт связан не с тем span; устаревшие links после повторной обработки | Exact-only auto, normalized=`unverified`, очистка orphan/stale links, review ambiguous/unresolved |
| Over-merge событий (Phase 3) | высокий | Разные события слиты в одно | Phase 3 не в runtime; auto только при anchors; blockers; audit merge/split; manual review |
| Under-merge / дубли событий | средний | Одно событие размножено | Identity key, review queue, ручной merge (только контролируемо) |
| Потеря provenance | высокий | Событие/факт без источника | Fail-closed: mention/fact без подтверждённого span не считать подтверждённым |
| CPU/RAM перегрузка (8 GB, CPU-only) | средний | Долгий backfill/ingest, swap, таймауты | Малые batch/limit, один процесс, запуск по одному делу, остановка при деградации |
| SQLite lock / частичная запись | средний | `database is locked`, незавершённый backfill | Остановить писателей, один запуск, backup до apply, retry после освобождения lock |
| Postgres несовместимость | высокий для runtime | Ошибка FK/типов/индексов на Postgres | Не объявлять runtime-ready без Postgres smoke; прогон на отдельной Postgres БД |
| Миграция на неверной БД | высокий | Повреждение рабочей БД | Проверка `describe_url`/`DATABASE_URL`, backup, запрет работы на `data/cases/courtdraft.db` |
| Необратимый downgrade данных | средний | Потеря link/event таблиц | Сначала выключить флаги; downgrade только после backup и решения о потере данных |

## 8. Следующие шаги после успешного включения

1. Получить Postgres smoke на отдельной тестовой PostgreSQL (upgrade head/current/check + минимальный CRUD/health + FK/index checks).
2. Зафиксировать фактические summary backfill на репрезентативном обезличенном кейсе (dry-run/apply/re-apply).
3. Добавить операционный feature flag/guard для Event Registry до любого runtime hook (сейчас флага в config нет).
4. Спроектировать runtime adapter Event Registry -> Fact/Dispute/Contradiction (без изменения draft pipeline по умолчанию).
5. Определить UI/операторский поток для review `unverified`/`ambiguous` links и merge/split событий.
6. Подготовить отдельный план включения в ограниченный pilot (один флаг, один кейс, метрики, rollback), но не production.
7. Обновить `TZ_COVERAGE.md`/phase report только после получения артефактов Postgres smoke и pilot-результатов (в отдельной задаче).
