# Phase 3 Report — Event Registry

Дата: 2026-12-05. Режим: Event-слой реализован и протестирован; в draft runtime
не включён. Миграции additive.

## 1. Цель

Отделить событие от упоминания, реализовать формальные правила Event Identity,
audit merge/split и репозитории. Не подтверждать событие без источника и не
выполнять auto-merge без anchors.

## 2. Изученные файлы

- `docs/design/EVENT_IDENTITY_RULES.md`
- `docs/design/CASE_INTELLIGENCE_DATA_MODEL.md`
- `backend/app/models/entities.py`, `db/case_evidence.py`
- `backend/app/services/case_evidence_trace.py`
- ТЗ §4, §6, §23.

## 3. Реально обнаруженные механизмы

- Event/EventMention/EventTypeProfile отсутствовали.
- `CaseEvidenceSpan` был единственным источником provenance для фактов.
- Не было audit merge/split и identity decisions.
- `alembic check` выявил расхождение между design-миграцией и ORM; migration
  пересобрана autogenerate-ом под фактическую ORM-схему.

## 4. Изменённые файлы

- `backend/app/models/entities.py` — `CaseEvent`, `CaseEventMention`,
  `EventTypeProfile`, `CaseEventIdentityDecision`, `CaseEventMergeLog`.
- `backend/app/db/case_evidence.py` — Event-репозитории.
- `backend/app/services/event_identity.py` — нормализация, identity key,
  score, blockers, решения.
- `backend/app/services/event_registry.py` — add_mention, link, merge, split,
  audit.
- `backend/alembic/versions/20261205_1846_684b915dc527_case_events_registry.py`
  — миграция, down_revision `b2d4e6f8a1c3`.
- Тесты: `test_event_identity.py` (12), `test_event_registry.py` (9),
  `test_event_fixtures.py` (31), `test_event_identity_integration.py` (7).
- `backend/tests/fixtures/events/cases.json`.

## 5. Новые компоненты

- `CaseEvent`: каноническое событие; `CaseEventMention`: упоминание с provenance.
- `EventTypeProfile`: версионируемые правила типа события.
- `CaseEventIdentityDecision`: audit/explainability решения.
- `CaseEventMergeLog`: обратимый merge/split audit.
- `EventMentionInput`, `IdentityEvaluation`, `MentionRegistrationResult`.
- Решения: `AUTO_MERGE`, `REVIEW`, `NO_MERGE`, `MERGE_MANUAL`, `SPLIT`.
- Blockers: missing provenance/anchors, different case/types, conflicting
  dates/amounts/actors, incomparable date kinds.

## 6. Изменения схемы БД

- 5 additive-таблиц: `case_events`, `case_event_mentions`,
  `event_type_profiles`, `case_event_identity_decisions`,
  `case_event_merge_log`.
- Индексы по `case_id`, event_type/date/identity_key/status, FK mention/event.
- Downgrade удаляет только Event-таблицы.
- Дублирующая design-миграция `c3e5f7a9b2d4` удалена; оставлена одна
  autogenerate-ревизия `684b915dc527`, совпадающая с ORM.

## 7. Тесты

- Полный `pytest` — **100%**, без падений.
- `ruff check app tests alembic` — All checks passed.
- `mypy app` — Success, **386 files**.
- `migration_smoke` — **SMOKE OK** (включая Event-миграцию).
- Event targeted: identity 12, registry 9, fixtures 31, integration 7.
- `alembic check` — No new upgrade operations detected.

## 8. Результаты тестов

Все проверки зелёные. Event-миграция применяется/откатывается на SQLite.

## 9. Benchmark

`n/a` — Event-слой детерминированный, без LLM. Производительность на больших
комплектах не измерялась.

## 10. Проблемы

1. **Service не использует общий `event_identity` полностью:** registry имеет
   builtin fallback и пытается вызвать совместимые функции; нужен adapter.
2. **Нет runtime-интеграции** в draft/analysis; Event-слой пока отдельный.
3. **Нет UI** для review/merge/split.
4. **Postgres smoke** не выполнен.
5. **Feature flag** `event_registry_enabled` не добавлен; сервис вызывается явно.
6. **Merge/Split** не проверены на больших графах событий.

## 11. Нерешённые вопросы

- Как связывать Event с Fact/Dispute/Contradiction в runtime.
- Порог AUTO_MERGE и профили типов событий.
- Как отображать review/merge/split в Human Review UI.
- Нужен ли отдельный `case_event_evidence_links`.
- Как обрабатывать события без даты/суммы.

## 12. Риски

| Риск | Уровень | Контроль |
|---|---|---|
| Over-merge событий | высокий | blockers, auto только при anchors, audit |
| Under-merge/дубли | средний | review, identity key, ручной merge |
| Потеря provenance | высокий | mention без span -> review |
| Расхождение registry/identity API | средний | adapter + контрактные тесты |
| SQLite/Postgres миграции | средний | smoke SQLite; Postgres pending |

## 13. Rollback

- `alembic downgrade -1` удаляет Event-таблицы.
- Код Event-слоя новый; draft pipeline не зависит.
- При откате данные Event теряются; факты/evidence не затрагиваются.

## 14. Статус приёмки

- **Phase 3: реализовано и протестировано.**
- **Runtime-интеграция: не выполнена.**
- **Postgres: не подтверждён.**
- **Основной draft pipeline: не изменён.**
- **Следующий шаг:** связать Event с Fact/Dispute и добавить review UI.
