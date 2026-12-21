# Phase 2A Report — Provenance Modules & Hardening

Дата: 2026-12-05. Режим: новые изолированные модули и hardening; основной draft
pipeline не менялся.

## 1. Цель

Реализовать проверяемые примитивы provenance до интеграции в runtime:
поиск цитаты в источнике, проверку целостности фрагмента, версионирование
документа, маппинг offset→page. Плюс закрыть инфраструктурные пробелы:
migration smoke, CI, политика rollout, provenance-fixtures.

## 2. Изученные файлы

- `docs/design/EVIDENCE_REGISTRY_SCHEMA.md`, `PHASE_1A_REPORT.md`
- `backend/app/models/entities.py` (`DocumentPage`, `DocumentSpan`, `CaseEvidenceSpan`)
- `backend/app/validation/evidence.py`, `verification/source_integrity.py`
- `backend/app/ingestion/chunking.py`
- `backend/app/db/bootstrap.py`, `alembic/env.py`
- ТЗ §3.3–3.4.

## 3. Реально обнаруженные механизмы

- Нет единого модуля поиска цитаты с подтверждёнными offsets.
- `source_integrity.py` проверяет quote, но не является resolver/validator с
  версией источника.
- Версионирование документа не выделено в отдельный контракт.
- Маппинг offset→page отсутствует как самостоятельный слой.
- Нет migration smoke, CI и формальной rollout-политики.

## 4. Изменённые файлы

Только новые файлы (существующие модели/миграции/`__init__.py` не менялись):

- `backend/app/verification/source_span_resolver.py`
- `backend/app/verification/evidence_integrity.py`
- `backend/app/services/document_versions.py`
- `backend/app/services/page_anchor.py`
- `backend/tests/test_source_span_resolver.py`
- `backend/tests/test_evidence_integrity.py`
- `backend/tests/test_document_versions.py`
- `backend/tests/test_page_anchor.py`
- `backend/tests/fixtures/provenance/cases.json`
- `backend/tests/test_provenance_fixtures.py`
- `scripts/migration_smoke.py`
- `.github/workflows/ci.yml`
- `docs/design/DB_ROLLOUT_POLICY.md`

## 5. Новые компоненты

### SourceSpanResolver

- `resolve_span(source_text, quote, *, page_text, page_number, search_from)`.
- Exact: `haystack[start:end] == quote`.
- Normalized: пробелы/NBSP/кавычки/ё/casefold; offsets указывают на исходный текст.
- Ambiguous: только уникальные неперекрывающиеся вхождения; exact+normalized
  одного диапазона не дублируются.
- Причины: `exact_match`, `normalized_match`, `ambiguous_*`, `not_found`,
  `empty_quote`, `empty_source_text`, `search_from_out_of_range`.

### EvidenceIntegrityValidator

- `validate_fragment(FragmentInput, source_text, source_version, expected_version)`.
- Статусы: `VALID/MISMATCH/OUT_OF_RANGE/VERSION_MISMATCH/SOURCE_UNAVAILABLE/EMPTY_QUOTE`.
- Проверяет границы, exact/normalized quote, hash, версию; fail-closed.
- Предлагает статус EvidenceFragment, но не пишет в БД.

### DocumentVersionRegistry

- `DocumentVersion` + `register/latest/resolve/is_stale/versions`.
- `source_hash` (sha256 исходника) и `text_hash` (sha256 нормализованного текста)
  разделены.
- Идемпотентность по source/text/parser/ocr/normalization; stale detection.
- In-memory, без БД.

### PageAnchorResolver

- `resolve_page_anchor` / `resolve_page_anchors`.
- Offset→page/paragraph anchors, multi-page, gaps/empty pages, явные ошибки.
- Offsets не выдумываются: при противоречиях `unresolved/partial` + reason.

### Инфраструктура

- `scripts/migration_smoke.py` — temp SQLite, `upgrade/current/check/downgrade`,
  один head, cleanup; `--keep` для отладки.
- `.github/workflows/ci.yml` — ruff/mypy/pytest + migration smoke, mock/dev env.
- `DB_ROLLOUT_POLICY.md` — create_all vs Alembic, stamp/backup/rollback/Postgres.
- Provenance fixtures — 8 PII-safe кейсов: exact, normalized, ambiguous, bad
  offset, empty quote, ё, multi-page.

## 6. Изменения схемы БД

Нет. Модули не пишут в БД; миграции не менялись.

## 7. Тесты

- `pytest` (полный) — 100%, без падений.
- `ruff check app tests alembic` — All checks passed.
- `ruff check scripts/migration_smoke.py` — All checks passed.
- `mypy app` — Success, 382 files.
- `python scripts/migration_smoke.py` — `SMOKE OK` (один head, upgrade/check/downgrade).
- `.github/workflows/ci.yml` — YAML валиден, jobs: `lint-type-test`, `migration-smoke`.

## 8. Результаты тестов

Все проверки зелёные. Новые тесты: resolver 17, integrity 12, versions 8,
page anchor 16, provenance fixtures 21.

## 9. Benchmark

`n/a` — модули детерминированные, без LLM/DB. Производительность на реальных
объёмах не измерялась.

## 10. Проблемы

1. **Модули не подключены к runtime.** Это Phase 2B: ingestion/fact service,
   `CaseEvidenceSpan`, `case_fact_evidence_links`.
2. **Postgres smoke** baseline/модулей не выполнен.
3. **SourceSpanResolver page offsets** локальны `page_text`; глобальный offset
   должен маппить вызывающий слой.
4. **DocumentVersionRegistry in-memory** — персистентность/БД не реализованы.
5. **Нет link-таблицы** `case_fact_evidence_links` и backfill.

## 11. Нерешённые вопросы

- Где именно вызывать resolver/validator: ingestion или fact trace?
- Как хранить `source_version`/`text_hash` в `CaseEvidenceSpan` без миграции?
- Нужна ли отдельная таблица версий документа или достаточно `DocumentManifest`.
- Как обрабатывать ambiguous при автоматической линковке: review или отбраковка.
- Какой порог normalized-match допустим для юридически значимых цитат.

## 12. Риски

| Риск | Уровень | Контроль |
|---|---|---|
| Не подключено к runtime | высокий | Phase 2B интеграция + тесты |
| Ambiguous/loose normalized match | средний | exact приоритет, review для normalized |
| Page offsets vs global offsets | средний | явный контракт вызывающего слоя |
| In-memory versions теряются | средний | персистентность в Phase 2B |
| Postgres-отличия | средний | smoke на изолированной БД |

## 13. Rollback

Все изменения — новые файлы. Rollback: удалить новые модули/тесты/скрипт/CI/
policy; runtime не затронут. Миграции не менялись.

## 14. Статус приёмки

- **Phase 2A: реализовано и протестировано.**
- **Интеграция в runtime: не выполнена** (Phase 2B).
- **Основной draft pipeline: не изменён.**
- **Следующий шаг:** Phase 1B/2B — link-таблицы, подключение resolver/validator,
  факты с evidence links, затем Dispute/Contradiction.
