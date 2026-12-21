# Phase 2B Enablement Checklist (test stand)

Дата: 2026-12-05  
Статус: checklist для включения Phase 2B на **тестовом стенде** (не production runtime по умолчанию).

Связанные документы:
- `docs/design/PHASE_2B_IMPLEMENTATION_PLAN.md`
- `docs/design/PHASE_2B_DRYRUN_REPORT.md`
- `docs/design/DB_ROLLOUT_POLICY.md`
- `docs/design/PHASE_2B_REPORT.md`

Скрипт preflight: `scripts/phase2b_enable_check.py` (не трогает проектную БД, использует временные SQLite-файлы).

## 1. Область и ограничения

- Phase 2B включает только provenance/linking слой (`fact/amount -> evidence span`) и связанную integrity/versioning логику.
- Draft pipeline не меняется.
- По умолчанию все флаги Phase 2B выключены.
- На production-like PostgreSQL без backup/dry-run/sign-off включение не выполнять.

## 2. Флаги Phase 2B (default OFF)

Все 4 флага должны быть `false` до enablement:

| Флаг | Назначение | Default |
|---|---|---:|
| `CASE_FACT_EVIDENCE_LINKING_ENABLED` | dual-write/linking фактов к evidence spans | `false` |
| `CASE_EVIDENCE_INTEGRITY_ENABLED` | integrity-check/verification при ingestion/trace | `false` |
| `CASE_EVIDENCE_BACKFILL_ENABLED` | разрешает backfill/job сценарии для существующих данных | `false` |
| `CASE_EVIDENCE_VERSIONING_ENABLED` | запись version metadata в trace/ingestion | `false` |

Проверка: `python scripts/phase2b_enable_check.py` (пункт "Phase 2B flags default off").

## 3. Preflight (до любого enablement)

Выполнять на машине разработчика/оператора в отдельном окне, без изменения проектной БД.

1. **Backup (обязательно для тестового стенда с данными).**
   - SQLite: копия файла БД + `-wal/-shm` при наличии, после остановки пишущих процессов.
   - PostgreSQL: `pg_dump` (custom/sql) до миграции; зафиксировать время, хост, имя БД, ревизию.
2. **Проверка кода/миграций локально (temp DB):**
   ```powershell
   python scripts/phase2b_enable_check.py
   ```
   Ожидание: все обязательные пункты `PASS`; `Postgres DSN smoke` может быть `SKIP`, если DSN не задан.
3. **Проверка на целевом тестовом стенде (Postgres):**
   - Подтвердить целевой `DATABASE_URL`/DSN (без вывода секретов в лог).
   - Выполнить по `docs/design/DB_ROLLOUT_POLICY.md`:
     - `python -m alembic heads`
     - `python -m alembic current`
     - backup
     - `python -m alembic upgrade head`
     - `python -m alembic current`
     - `python -m alembic check`
4. **Dry-run backfill на копии/тестовом стенде (без записи):**
   ```powershell
   python scripts/backfill_evidence_links.py --dry-run --case-id <CASE_UUID> --limit 100
   ```
   Для локального прогона без проектной БД использовать временный стенд:
   ```powershell
   python scripts/seed_phase2b_stand.py --db-path $env:TEMP\phase2b_stand\stand.db --force
   $env:DATABASE_URL='sqlite+aiosqlite:///C:/.../phase2b_stand.db'
   python scripts/backfill_evidence_links.py --dry-run --case-id <CASE_ID_FROM_SEED_JSON> --limit 100
   ```
5. **Проверка, что dry-run не писал в БД:** количество строк в `case_fact_evidence_links`/`case_amount_evidence_links` до и после dry-run одинаковое.

## 4. Порядок включения флагов (тестовый стенд)

Включать по одному, после проверки предыдущего шага. Перед каждым шагом — снимок метрик/логов и backup (для Postgres).

| Шаг | Флаг | Что включаем | Критерий перехода дальше |
|---:|---|---|---|
| 0 | все Phase 2B | Все `false` | Preflight PASS, backup готов |
| 1 | `CASE_EVIDENCE_VERSIONING_ENABLED=true` | Только version metadata (минимальный риск) | Нет ошибок ingestion/trace, данные читаются |
| 2 | `CASE_EVIDENCE_INTEGRITY_ENABLED=true` | Integrity-check/verification в dual-write пути | Нет роста ошибок, статусы `SOURCE_VERIFIED/REVIEW_REQUIRED/SOURCE_UNAVAILABLE` ожидаемы |
| 3 | `CASE_FACT_EVIDENCE_LINKING_ENABLED=true` | Dual-write/linking для новых фактов | Новые links создаются, stale/orphan cleanup не ломает save |
| 4 | `CASE_EVIDENCE_BACKFILL_ENABLED=true` | Backfill существующих данных (только контролируемый запуск) | Dry-run на целевом стенде понятен, apply даёт ожидаемый summary |

Правила:
- Не включать шаг 4 раньше шагов 1-3.
- Не включать одновременно на нескольких стендах без отдельного прогона.
- При любой аномалии остановить включение и перейти к rollback.

## 5. Dry-run и apply backfill (контролируемо)

1. Сначала только dry-run:
   ```powershell
   python scripts/backfill_evidence_links.py --dry-run --case-id <CASE_UUID> --limit 100
   ```
2. Проверить summary: `errors=0`, понять `ambiguous/unresolved/missing_span_ids`.
3. Apply только после review dry-run:
   ```powershell
   python scripts/backfill_evidence_links.py --apply --case-id <CASE_UUID> --limit 100
   ```
4. Повторный apply (идемпотентность): ожидать `linked_new=0`, рост `skipped_existing`.

Запрещено:
- запуск apply без dry-run;
- запуск на production без backup и согласованного окна.

## 6. Критерии готовности к enablement на тестовом стенде

PASS, если выполнено всё:

- [ ] `python scripts/phase2b_enable_check.py` вернул exit code 0.
- [ ] Все 4 Phase 2B флага по умолчанию `false`.
- [ ] Alembic head один, `alembic check` не показывает drift.
- [ ] Link-таблицы существуют: `case_fact_evidence_links`, `case_amount_evidence_links`.
- [ ] Dry-run backfill на temp/тестовом стенде завершился успешно и не создал записей.
- [ ] Для Postgres стенда выполнен preflight по `DB_ROLLOUT_POLICY.md` (backup + upgrade/check).
- [ ] Понимание результатов dry-run: ambiguous/unresolved разобраны или приняты как ручной review.

NO-GO, если:

- есть несколько Alembic heads;
- `alembic check` показывает drift;
- отсутствуют link-таблицы;
- dry-run пишет в БД или завершается ошибкой;
- нет backup для стенда с данными;
- DSN/стенд не подтверждён (в этом случае только SKIP, не enablement).

## 7. Rollback

### Быстрый rollback (runtime)

1. Выключить флаги в обратном порядке:
   - `CASE_EVIDENCE_BACKFILL_ENABLED=false`
   - `CASE_FACT_EVIDENCE_LINKING_ENABLED=false`
   - `CASE_EVIDENCE_INTEGRITY_ENABLED=false`
   - `CASE_EVIDENCE_VERSIONING_ENABLED=false`
2. Остановить backfill/jobs.
3. Проверить, что новые записи не создаются.

### Rollback схемы (только при необходимости)

1. Убедиться, что есть backup.
2. На тестовом стенде: `python -m alembic downgrade -1` (откатывает только link-таблицы Phase 2B).
3. Проверить `alembic current` и отсутствие link-таблиц.
4. Для production-like среды предпочитать восстановление из backup, а не ручные правки.

## 8. Артефакты evidence (что сохранить)

- Вывод `scripts/phase2b_enable_check.py`.
- Вывод `alembic heads/current/check`.
- JSON/логи dry-run и apply backfill (без PII).
- Идентификатор backup и время выполнения.
- Итоговое решение GO/NO-GO с причиной.
