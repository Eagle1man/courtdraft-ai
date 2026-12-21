# Phase 2B Report — Runtime Integration of Evidence Links

Дата: 2026-12-05. Режим: интеграция provenance-связей в trace/fact/ingestion.
Всё новое поведение за флагами, default off. Основной draft pipeline не менялся.

## 1. Цель

Подключить Phase 2A-модули и link-таблицы к runtime:
связать факты/суммы с `CaseEvidenceSpan`, проверять целостность при ingestion,
дать идемпотентный backfill и миграцию. Не подтверждать факты без источника.

## 2. Изученные файлы

- `docs/design/FACT_TRACE_INTEGRATION_PLAN.md`, `LINK_TABLES_MIGRATION_PLAN.md`,
  `PHASE_2B_IMPLEMENTATION_PLAN.md`
- `backend/app/services/case_evidence_trace.py`, `case_evidence_ingestion.py`,
  `fact_service.py`
- `backend/app/models/entities.py`, `db/case_evidence.py`
- `backend/app/verification/source_span_resolver.py`, `evidence_integrity.py`
- `backend/app/services/evidence_links.py`, `evidence_link_builder.py`

## 3. Реально обнаруженные механизмы

- `CaseFact.evidence_span_ids` в dual-write был пустым.
- `case_fact_evidence_links` не существовало.
- `SourceSpanResolver`/`EvidenceIntegrityValidator` были изолированными модулями.
- `fact_service.save_registry` не передавал settings в trace dual-write.
- Ingestion не валидировал offsets/quote/hash.

## 4. Изменённые файлы

- `backend/app/config.py`, `.env.example` — 4 флага Phase 2B, default False.
- `backend/app/services/case_evidence_trace.py` — `resolve_fact_evidence_links`,
  вызов из `dual_write_fact_registry`, `links_created`, очистка stale links.
- `backend/app/services/fact_service.py` — `_maybe_link_facts_to_evidence`,
  передача `settings`, context; ошибки не ломают save.
- `backend/app/services/case_evidence_ingestion.py` — integrity/version metadata,
  статусы `SOURCE_VERIFIED`/`REVIEW_REQUIRED`/`SOURCE_UNAVAILABLE`.
- `backend/alembic/versions/20261205_1800_b2d4e6f8a1c3_case_fact_amount_evidence_links.py`.
- `scripts/backfill_evidence_links.py`.
- Тесты: `test_trace_evidence_links.py`, `test_fact_service_trace_linking.py`,
  `test_case_evidence_ingestion_integrity.py`, `test_evidence_links_integration.py`,
  `test_backfill_evidence_links.py`.

## 5. Новые компоненты

- Миграция `b2d4e6f8a1c3`: `case_fact_evidence_links`,
  `case_amount_evidence_links` (FK/unique/indexes, CASCADE).
- Trace-линковка: exact → `exact`; normalized → `unverified`; ambiguous/not_found
  → без ссылки; stale/orphan links очищаются.
- Ingestion integrity: `source_version` = sha256(source)+document version+text hash;
  валидация каждого span; ошибки изолированы.
- Backfill CLI: `--dry-run` (default), `--apply`, `--case-id`, `--limit`,
  `--batch-size`; ID-match приоритет, quote-fallback только при уникальном
  кандидате; ambiguous/not_found пропускаются.
- 4 флага: `case_fact_evidence_linking_enabled`,
  `case_evidence_integrity_enabled`, `case_evidence_backfill_enabled`,
  `case_evidence_versioning_enabled`.

## 6. Изменения схемы БД

- Добавлены только additive link-таблицы; `case_facts`/`case_amount_items` не менялись.
- `downgrade -1` удаляет только link-таблицы, данные фактов/сумм сохраняются.
- Backfill не является частью миграции; запускается отдельно.

## 7. Тесты

- Полный `pytest` — **100%**, без падений.
- `ruff check app tests alembic` — All checks passed.
- `ruff check scripts/backfill_evidence_links.py scripts/postgres_smoke.py` — All checks passed.
- `mypy app` — Success, **384 files**.
- `python scripts/migration_smoke.py` — **SMOKE OK** (включая link-миграцию).
- `postgres_smoke.py` без DSN — корректный `SKIPPED`, exit 2.
- Новые targeted: trace 6, fact_service 3, ingestion integrity 4, integration 7,
  backfill 4.

## 8. Результаты тестов

Все проверки зелёные. Link-миграция: `upgrade head`, `alembic check`,
`downgrade -1` проходят на SQLite.

## 9. Benchmark

`n/a` — интеграция детерминированная, без LLM. Производительность на больших
делах не измерялась.

## 10. Проблемы

1. **Postgres smoke не выполнен** (нет изолированной БД).
2. **Normalized links** создаются как `unverified`, не `exact`; это осознанно.
3. **Quote-fallback backfill** ограничен уникальным кандидатом; ambiguous
   пропускается.
4. **Только `fact_registry`** автоматически линкуется; legacy `EvidenceItem` —
   отдельный слой.
5. **Ingestion integrity** применяется после dual-write; при падении самого
   dual-write статусы не проставляются.

## 11. Нерешённые вопросы

- Нужна ли автоматическая линковка `fact_registry` без quote (только по ID)?
- Как отображать `unverified` links в UI/human review.
- Нужен ли backfill для amount items (сейчас только facts).
- Как проверять Postgres в текущей среде.
- Нужно ли включать флаги в dev по умолчанию для тестового стенда.

## 12. Риски

| Риск | Уровень | Контроль |
|---|---|---|
| Ложная link-связь | средний | exact-only auto, normalized unverified, ambiguous skip |
| Стал stale links | средний | очистка orphan links, replace semantics |
| SQLite FK/cascade | средний | тесты + PRAGMA; Postgres smoke pending |
| Нагрузка backfill | средний | dry-run default, batch, limit |
| Включение флагов в production | высокий | default off, включать по одному |

## 13. Rollback

1. Выключить 4 флага Phase 2B.
2. Остановить backfill/jobs.
3. `alembic downgrade -1` только если link-таблицы не используются.
4. Legacy `CaseFact.evidence_span_ids`/JSON и snapshot остаются.

## 14. Статус приёмки

- **Phase 2B: реализовано и протестировано.**
- **Runtime: за флагами default off.**
- **Postgres: не подтверждён.**
- **Основной draft pipeline: не изменён.**
- **Следующий шаг:** Event Registry (Phase 3) или включение Phase 2B на тестовом стенде.
