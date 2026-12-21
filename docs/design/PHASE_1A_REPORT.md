# Phase 1A Report — Schema Baseline / Drift Reconciliation

Дата: 2026-12-05. Режим: реализация миграционного baseline на SQLite; код приложения
не менялся, кроме ORM-выравнивания под существующие миграции.

## 1. Цель

Привести Alembic-историю в соответствие с ORM до добавления таблиц Case
Intelligence. Без этого `create_all` и Alembic давали разные схемы, а миграции
невозможно было накатывать на чистую БД.

## 2. Изученные файлы

- `docs/design/SCHEMA_DRIFT_REPORT.md`
- `docs/design/SCHEMA_BASELINE_TEST_PLAN.md`
- `docs/design/DATABASE_MIGRATION_PLAN.md`
- `backend/app/models/entities.py`
- `backend/alembic/env.py`, `backend/alembic/versions/*.py`
- `backend/app/db/bootstrap.py`, `session.py`

## 3. Реально обнаруженные механизмы

- ORM: 35 таблиц; Alembic: 8 ревизий до baseline.
- Граф был сломан: `9c2f1a7d4b60` ссылался на несуществующую
  `c0d1e2f3a4b5`; `drafts.document_kind` отсутствовал в миграциях.
- 17 ORM-таблиц отсутствовали в Alembic: trace/legal/auth/gap/feedback.
- Частичный drift: `cases.filing_date`, `cases.owner_id`, `jobs.payload`,
  `drafts.uq_drafts_case_kind`, индексы `case_passports/case_deviations`.

## 4. Изменённые файлы

- `backend/alembic/versions/20261106_1300_c0d1e2f3a4b5_draft_document_kind.py`
  — восстановленная ревизия: `drafts.document_kind` + индекс.
- `backend/alembic/versions/20261205_1704_8c79e5eefc4b_baseline_missing_orm_tables.py`
  — baseline: 17 таблиц + `cases.filing_date/owner_id`, `jobs.payload`,
  выравнивание индексов.
- `backend/app/models/entities.py`
  — `Case.is_archived` получил `index=True`;
  `Draft` получил уникальный индекс `uq_drafts_case_kind` (совместим с миграцией).

Код бизнес-логики, API, тесты и конфиги не менялись.

## 5. Новые компоненты

- Alembic baseline-ревизия `8c79e5eefc4b`.
- Восстановленная ревизия `c0d1e2f3a4b5`.

## 6. Изменения схемы БД

Добавлены отсутствовавшие таблицы:

- trace: `document_manifests`, `document_pages`, `document_spans`,
  `case_evidence_spans`, `case_facts`, `case_amount_items`,
  `document_ingestion_jobs`, `document_processing_steps`.
- legal: `legal_acts`, `legal_provisions`, `legal_editions`,
  `legal_source_snapshots`.
- auth/gap/feedback: `users`, `user_sessions`, `auth_events`,
  `draft_gap_answers`, `feedback`.
- колонки: `cases.filing_date`, `cases.owner_id` (+ FK/index),
  `jobs.payload`; выровнены индексы `case_passports`/`case_deviations`.

Типы переносимые: `Uuid`, `JSON`, `String`, `Text`, `DateTime(timezone=True)`,
`Date`, `Boolean`, `Integer`, `Float`. Без `JSONB/SERIAL/native Enum`.

## 7. Тесты

- `alembic upgrade head` на чистой временной SQLite — успешно.
- `alembic current` — `8c79e5eefc4b (head)`.
- `alembic check` — **No new upgrade operations detected**.
- `alembic downgrade base` — успешно.
- `pytest` — 100%, без падений.
- `ruff check app tests alembic` — All checks passed.
- `mypy app` — Success, 378 files.

## 8. Результаты тестов

Все проверки зелёные на SQLite. Postgres smoke не выполнялся (нет локального
Postgres в DEV); это остаётся обязательным перед runtime-релизом.

## 9. Benchmark

`n/a` для схемы. Время миграции на чистой SQLite — секунды; данных нет,
поэтому backfill не проверялся.

## 10. Проблемы

1. **Postgres не проверен:** baseline/типы/индексы нужно прогнать на изолированной
   Postgres-БД.
2. **Существующие create_all-БД:** для уже созданных без Alembic баз нужен
   preflight/stamp-политика; иначе `upgrade head` может конфликтовать с
   существующими таблицами.
3. **Индексные переименования** `case_passports/case_deviations` меняют имена
   индексов; данные не затрагиваются, но нужен backup.
4. **`drafts.uq_drafts_case_kind`** теперь и в ORM, и в миграции; проверить
   поведение на старых БД, где индекс уже есть.

## 11. Нерешённые вопросы

- Применять ли baseline к dev SQLite автоматически или через `alembic stamp`?
- Как обрабатывать существующие create_all-БД: `stamp` на 9c2 + baseline?
- Нужен ли отдельный `alembic check` в CI (после добавления CI).
- Как проверять Postgres в текущей среде без Docker (внешняя БД/CI).

## 12. Риски

| Риск | Уровень | Контроль |
|---|---|---|
| Конфликт baseline с существующей create_all-БД | высокий | backup + preflight `inspect()` + stamp policy |
| Postgres-отличия | средний | отдельный smoke на изолированной БД |
| Индексные переименования | низкий | downgrade проверен; данные не меняются |
| Скрытый drift после baseline | низкий | `alembic check` в CI |

## 13. Rollback

- `alembic downgrade base` на тестовой БД проходит.
- Baseline additive: таблицы/колонки можно откатить; данные не переносились.
- Для существующей БД перед применением — backup; откат кода и флага, затем
  `downgrade -1` только если данные baseline не использовались.

## 14. Статус приёмки

- **Phase 1A (SQLite): выполнена.**
- **Postgres smoke: не выполнен** — обязателен перед runtime.
- **Phase 1B: разблокирована** — можно добавлять таблицы Case Intelligence
  отдельной ревизией.
- **Основной draft pipeline: не изменён.**
