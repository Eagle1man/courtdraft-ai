# FACT_TRACE_INTEGRATION_PLAN — интеграция SourceSpanResolver / EvidenceIntegrityValidator в fact trace (Phase 2B)

Дата: 2026-12-05  
Статус: design-only (без изменения кода/миграций в этом документе)  
Основание: `PHASE_2A_REPORT.md`, `EVIDENCE_REGISTRY_SCHEMA.md`, `EVENT_IDENTITY_RULES.md`, код `fact_service.py`, `case_evidence_trace.py`, `case_evidence_ingestion.py`, `fact_extractor.py`, `extraction/schemas.py`, `source_span_resolver.py`, `evidence_integrity.py`.

## 0. Текущее состояние (факт по коду)

- `app.services.fact_service.save_registry()` (`save_registry`) сохраняет snapshot `FactRegistry` в БД (`FactRegistryRepository.add`) и затем best-effort вызывает `app.services.case_evidence_trace.dual_write_fact_registry(session, case_id, registry)`. Ошибка dual-write логируется и не ломает сохранение snapshot.
- `app.services.fact_service.run_fact_job()` / `_run()` оркестрирует извлечение: загружает `CaseData` (`load_case_data`), строит registry (`extract_case_registry`), сохраняет через `save_registry()` в отдельной `session_scope(db.factory)`. Поведение job-state/error handling уже фиксировано.
- `app.extraction.fact_extractor.build_registry()` создаёт `extraction.schemas.CaseFact` со `source = _locate(quote, chunks, document_id)` и статусом `FactStatus.SOURCE_MATCHED` если quote найден в chunk text, иначе `FactStatus.UNSUPPORTED`. `_locate()` возвращает только `SourceRef(document_id/page/paragraph/quote)` без offsets/char_start/end/span_id.
- `app.services.case_evidence_trace.dual_write_fact_registry()`:
  - gated by `_trace_enabled(settings)` (`case_ingest_enabled or legal_verification_enabled`);
  - строит строки через `_fact_rows_from_registry()`; для фактов ставит `evidence_span_ids=[]`, `legacy_source` из `fact.source`, `status/confidence` копируются из extraction fact;
  - пишет через `CaseFactRepository.replace_for_case_source(case_id, "fact_registry", fact_rows)` и `CaseAmountItemRepository.replace_for_case_source(..., "fact_registry", amount_rows)`;
  - вызывает `reconcile_case_amounts()` (тоже пишет trace-facts с `source=amount_reconciliation`).
- `dual_write_evidence_pack()` создаёт `CaseEvidenceSpan` из `EvidencePack`, пытается связать с ingestion span через `_match_ingestion_span()` и `_build_ingestion_link_index()`; это текущий лучший мост к `DocumentSpan/DocumentPage/DocumentManifest`.
- `dual_write_ingestion_spans()` пишет `CaseEvidenceSpan` с `source=ingestion_span`, `manifest_id/page_id/span_id/quote/text_hash`.
- `CaseEvidenceIngestionService` (`case_evidence_ingestion.py`) сохраняет `DocumentPage`/`DocumentSpan` (offsets/versions metadata), dual-write ingestion spans best-effort; commit-границы уже есть в ingestion flow.
- В БД/ORM есть `CaseFact.evidence_span_ids` (JSON list) и `CaseEvidenceSpan`; модели/репозитория `case_fact_evidence_links` в коде нет (в design есть). `evidence_links.py` отсутствует.
- `SourceSpanResolver.resolve_span()` и `EvidenceIntegrityValidator.validate_fragment()` уже реализованы, pure/deterministic, fail-closed.

Это означает: текущий trace пишет факты, но не подтверждает provenance по offsets/versioned text и не заполняет реальные evidence links.

## 1. Где именно вызывать SourceSpanResolver и EvidenceIntegrityValidator

### 1.1 Основная точка интеграции (Phase 2B, runtime)

**Файл/функция:** `backend/app/services/case_evidence_trace.py`  
**Новая внутренняя функция (план):** `resolve_fact_evidence_links(session, case_id, registry, *, settings=None) -> dict[str, Any]`.

**Вызывать из:** `dual_write_fact_registry()` после построения `_fact_rows_from_registry()` и до/вместе с формированием финальных fact rows для `CaseFactRepository.replace_for_case_source(...)`, но только за feature flag (см. п.4).

Почему здесь:
- функция уже является точкой dual-write extraction facts -> trace;
- есть доступ к `case_id`, extraction registry, session и существующим trace spans/pages;
- не требует менять публичный API роутов/джобов;
- сохраняется best-effort контракт `save_registry()`.

### 1.2 Вспомогательные точки (только чтение/подготовка контекста)

**Файл/функция:** `backend/app/services/case_evidence_trace.py`
- использовать существующий `_build_ingestion_link_index(session, case_id)` для доступа к `DocumentManifest`/`DocumentSpan` по `case_document_id`;
- добавить helper для загрузки `DocumentPage` текста по `manifest_id/page_number/page_id` (read-only выборка) — использовать в resolver.

**Файл/функция:** `backend/app/services/fact_service.py`
- **не** вызывать resolver/validator напрямую из `run_fact_job()`/`extract_case_registry()`.
- оставить вызов `dual_write_fact_registry()` как единственную точку dual-write; при необходимости передавать settings/flags уже существующим путём.
- допустимое изменение Phase 2B: расширить логирование результата dual-write (counts/conflicts/review_required), но не менять семантику успеха сохранения `FactRegistry`.

### 1.3 Где НЕ вызывать

- Не в `app/extraction/fact_extractor.py` / `build_registry()`: extraction слой не должен ходить в БД/версии документов.
- Не в `app/verification/engine.py` legacy path.
- Не в ingestion write path (`CaseEvidenceIngestionService`) для фактов; ingestion отвечает за страницы/спаны/manifest.
- Не в API-роутерах.

### 1.4 Порядок вызовов внутри `resolve_fact_evidence_links()`

Для каждого extraction fact (`registry.facts`) с `source.quote`:
1. Нормализовать вход: quote/page/paragraph/document_id из `ExtractionFact.source`.
2. Найти candidate source text (`DocumentPage.text` по case_document_id+page_number; fallback — `DocumentSpan.quote/text` контекст не использовать как page source, fallback только на отсутствие source).
3. Вызвать `SourceSpanResolver.resolve_span(source_text=page_text_or_doc_text, quote=quote, page_text=..., page_number=..., search_from=0)`.
4. Если resolver вернул `found=true` и есть конкретный span/offset — собрать `FragmentInput` и вызвать `EvidenceIntegrityValidator.validate_fragment(...)` с `source_text` и `source_version` (из manifest/page hash/version metadata).
5. По результату определить:
   - evidence link candidate (`case_evidence_spans`/span ids),
   - `verification_status` для trace fact,
   - `review_reason`/diagnostics в metadata.
6. Если resolver ambiguous/not_found/empty/source unavailable — **не подтверждать**, пометить review/unsupported по правилу (п.5).

## 2. Как заполнять `CaseFact.evidence_span_ids` и новые `case_fact_evidence_links` без дублирования

### 2.1 Каноническое представление на Phase 2B

- Канонический ID evidence для факта: `CaseEvidenceSpan.id` (UUID строкой в JSON/list, как сейчас).
- `CaseFact.evidence_span_ids` остаётся денормализованным кэшем для быстрого чтения/совместимости.
- `case_fact_evidence_links` (новая таблица, Phase 1B/2B migration) становится канонической many-to-many связью, когда таблица доступна.

### 2.2 Алгоритм заполнения (без дублей)

Внутри одной обработки case/fact source (`fact_registry`):
1. Собрать кандидаты ссылок как tuple-ключ: `(fact_key, evidence_span_id, link_role)`.
2. `fact_key` на Phase 2B делать детерминированным:
   - если у extraction fact есть стабильный `fact_id` — использовать его как часть natural key в metadata и для match;
   - но факты в trace перезаписываются по source (`replace_for_case_source`), поэтому после upsert фактов использовать фактический `case_facts.id` вставленной строки.
3. Дедуп до записи: `dict`/`set` по ключу `(fact_id, evidence_span_id, link_role)`.
4. Дедуп в БД: unique index/constraint `(fact_id, evidence_span_id, link_role)` (как в design).
5. Запись выполнять replace-семантикой в границах case+source:
   - удалить/пересоздать links только для фактов этого case и `source='fact_registry'` (или для fact_ids затронутого replace-набора);
   - не трогать links reconciliation/manual facts.

### 2.3 Как заполнять `evidence_span_ids`

- После дедупа кандидатов сформировать `evidence_span_ids = sorted(unique_span_ids_as_str)`.
- Писать только IDs реально найденных/валидированных `CaseEvidenceSpan` записей.
- Если кандидат только из extraction quote без resolved span -> `evidence_span_ids=[]`.
- При наличии link-table писать и `evidence_span_ids`, и rows link-table в одной транзакции.

### 2.4 Разрешение quote -> CaseEvidenceSpan

Приоритет matching:
1. `CaseEvidenceSpan` уже связанный с ingestion `span_id/page_id` и тем же `document_id/page_number` + точный/normalized match quote через `SourceSpanResolver`.
2. `CaseEvidenceSpan` из `source=evidence_pack` с тем же `source_ref/page_number` и совпадающим quote/hash (существующий `_match_ingestion_span`-подход как fallback).
3. Если не найдено — не создавать «фантомный» evidence span в Phase 2B; вернуть unresolved.

Это избегает дублей spans: resolver не создаёт новые `CaseEvidenceSpan`, а только выбирает существующие.

## 3. Legacy `FactRegistry` / dual-write и совместимость

### 3.1 Что не ломаем

- `fact_registries` snapshot (таблица/модель `FactRegistry`) остаётся source-of-truth для текущего UI/совместимости.
- `fact_service.save_registry()` продолжает писать snapshot первым делом.
- `run_fact_job()` контракт (job states, ошибки, summary) не меняется.
- `dual_write_fact_registry()` остаётся best-effort и не должен делать сохранение snapshot неуспешным.
- `reconcile_case_amounts()` продолжает работать как сейчас (source=`amount_reconciliation`).

### 3.2 Как совместить

- Новый resolver/linking включается только флагом (п.4).
- При выключенном флаге поведение остаётся текущим: `evidence_span_ids=[]`, статусы берутся из extraction.
- При включённом флаге:
  - для `source=fact_registry` facts заполняем `evidence_span_ids`/link metadata;
  - `legacy_source` сохраняем как сейчас (обратно совместимо);
  - добавляем диагностические поля в `metadata_json` (например `provenance_resolution`, `resolver_reason`, `validator_status`, `source_version`) без удаления старых ключей.
- Не менять формат `FactRegistry.payload` (CaseRegistry snapshot) в Phase 2B.

## 4. Feature flag(и), default off, поведение при выключении

### 4.1 Флаги (предложение для Phase 2B)

Добавить в `Settings` (design; реализация в Phase 2B, default off):
- `fact_trace_resolver_enabled: bool = False` — включает quote->span resolution + integrity validation + заполнение links.
- `fact_trace_link_table_enabled: bool = False` — включает запись в `case_fact_evidence_links` (после миграции). Если таблицы нет/флаг off, писать только `CaseFact.evidence_span_ids`.

Существующий `_trace_enabled()` оставить как gate для самого dual-write trace (`case_ingest_enabled or legal_verification_enabled`), чтобы не менять текущее поведение Stage 1.2.

### 4.2 Матрица поведения

- `_trace_enabled() == False`: dual-write фактов не выполняется (как сейчас). Resolver/validator не вызываются.
- `_trace_enabled() == True`, `fact_trace_resolver_enabled == False`: текущий dual-write (facts/amounts/reconcile), `evidence_span_ids=[]`.
- `_trace_enabled() == True`, `fact_trace_resolver_enabled == True`, `fact_trace_link_table_enabled == False`: resolver/validator работают, `CaseFact.evidence_span_ids` заполняются, link-table не трогается.
- Все true: заполняются и `evidence_span_ids`, и `case_fact_evidence_links`.

### 4.3 Fail-safe при выключении/ошибке флага

- Любая ошибка resolver/validator/linking логируется и не блокирует запись `FactRegistry` snapshot.
- При ошибке в resolver path для конкретного факта: факт остаётся в trace с `evidence_span_ids=[]` и status `needs_review`/`unsupported` (по правилу п.5), но весь batch фактов не теряется.

## 5. Ошибки / ambiguous / review_required: не блокировать импорт, но не подтверждать без источника

### 5.1 Правила статусов (trace fact)

Исходный extraction status (`extraction.schemas.FactStatus`) учитывать, но не повышать доверие без проверки.

Рекомендуемое отображение в trace (`CaseFact.status` / будущий `verification_status`):

| Ситуация | Resolver/Validator | Trace status | evidence_span_ids / links | Блокировка импорта |
|---|---|---|---|---|
| Quote найден, exact, validator VALID/exact, source_version ok | exact + valid | `source_matched` (или `verified` только если policy Phase 2B явно разрешает auto-verify; безопаснее `source_matched`) | заполнять | нет |
| Quote найден normalized, validator VALID/normalized | normalized | `needs_review` | можно сохранить candidate link + metadata `match_mode=normalized`, но не подтверждать | нет |
| Несколько кандидатов | ambiguous | `needs_review` | не заполнять (или только candidates в metadata, не в links) | нет |
| Quote не найден | not_found | `needs_review` (если extraction дал факт) / `unsupported` (если факта по сути нет источника) | пусто | нет |
| Empty quote/source missing | empty/source_unavailable | `source_unavailable` или `needs_review` (в зависимости от наличия quote) | пусто | нет |
| Offset/version/hash mismatch | validator fail | `needs_review` | пусто | нет |
| Исключение в проверке одного факта | exception | `needs_review` | пусто | нет |

Важно: **никогда не ставить `verified` без успешной provenance-проверки**. Для Phase 2B безопасный максимум для auto-path — `source_matched` при exact+валидном source.

### 5.2 Поведение пайплайна

- Импорт/извлечение фактов не блокируется: `FactRegistry` snapshot сохраняется.
- Dual-write trace сохраняет факты с пониженным статусом и diagnostic metadata.
- Конфликты/ambiguous попадают в review-контур (через status/metadata; отдельный UI вне scope).

## 6. Транзакции / commit, идемпотентность, backfill

### 6.1 Транзакции

- `fact_service.save_registry()` уже вызывается внутри session scope (`_run()` использует `session_scope(db.factory)`).
- Dual-write trace (включая resolver/linking) должен использовать ту же `AsyncSession`, без внутренних `commit()`.
- В `dual_write_fact_registry()` допустимы `flush()` только там, где уже используются репозитории/текущий паттерн; финальный commit остаётся владельцем session scope.
- Ошибки resolver/linking не должны откатывать snapshot: поэтому в `save_registry()` оставить best-effort обёртку; внутри неё можно использовать `SAVEPOINT`/вложенную транзакцию (Phase 2B реализация) чтобы сбой trace не портил внешнюю транзакцию snapshot.

### 6.2 Идемпотентность

- `CaseFact`/`CaseAmountItem` для `fact_registry` уже replace-by-source (`replace_for_case_source`).
- Reconciliation facts уже replace-by-source (`amount_reconciliation`).
- Link-table записи для fact_registry должны быть replace- scoped:
  - удалить links по fact_ids, принадлежащим case и source=`fact_registry` (или по старому набору перед replace), затем вставить заново;
  - либо upsert по unique `(fact_id, evidence_span_id, link_role)`.
- Resolver должен быть детерминированным: одинаковый вход + тот же source text/version => тот же результат.
- Повторный запуск `run_fact_job`/backfill не должен плодить дубли facts/links/amount items.

### 6.3 Backfill

Phase 2B backfill (отдельная команда/скрипт, не runtime auto):
- Вход: `case_id` или батч cases с `FactRegistry` snapshot / trace facts.
- Шаги: загрузить последний `FactRegistry.payload` -> построить `CaseRegistry` -> запустить `resolve_fact_evidence_links()`/dual-write в dry-run или write mode.
- Режимы: `dry-run` (только отчёт), `apply`.
- Идемпотентность: только replace scoped by case+source.
- Логировать метрики: facts_total, facts_with_quote, resolved_exact, normalized, ambiguous, not_found, links_written, source_unavailable.

## 7. Тесты integration (mock/SQLite) и regression

### 7.1 Integration (SQLite, mock providers)

Новые тесты (Phase 2B):
- `test_fact_trace_resolver_fills_evidence_span_ids_exact_match`
  - подготовить manifest/page/span/case_evidence_span + extraction fact quote;
  - вызвать `dual_write_fact_registry()` при включённом флаге;
  - проверить `CaseFact.evidence_span_ids` содержит ожидаемый span id, status=`source_matched` (или согласованный).
- `test_fact_trace_resolver_ambiguous_sets_needs_review_no_links`
  - два кандидата в тексте/спанах -> `needs_review`, links пусты.
- `test_fact_trace_resolver_not_found_does_not_block_fact_import`
  - quote отсутствует -> trace fact сохранён, status не verified, `evidence_span_ids=[]`.
- `test_fact_trace_resolver_source_unavailable_sets_review`
  - нет page/source text -> `source_unavailable`/`needs_review`, без exception наружу.
- `test_fact_trace_resolver_normalized_match_not_auto_verified`
  - только normalized match -> `needs_review`, не `verified`.
- `test_fact_trace_link_table_no_duplicates_on_rerun` (после миграции link-table)
  - два запуска -> одинаковое количество links/ids.
- `test_save_registry_snapshot_persists_when_trace_resolution_fails`
  - сломать resolver path monkeypatch -> `FactRegistry` snapshot сохранён, ошибка залогирована.

### 7.2 Unit (точечные)

- `test_trace_enabled_flags_matrix` (новая функция gate для resolver/link-table).
- `test_fact_rows_keep_legacy_source_and_metadata_on_resolution`.
- `test_resolver_candidate_selection_prefers_same_document_page`.

### 7.3 Regression (обязательно прогнать)

Существующие тесты, которые нельзя сломать:
- `backend/tests/test_fact_extraction.py`
- `backend/tests/test_fact_registry_api.py` (если есть/затронут контракт API)
- `backend/tests/test_case_facts.py`
- `backend/tests/test_case_evidence_trace.py`
- `backend/tests/test_case_evidence_ingestion.py`
- `backend/tests/test_evidence_validation.py`
- `backend/tests/test_source_span_resolver.py`
- `backend/tests/test_evidence_integrity.py`

Дополнительно после Phase 2B: `pytest`, `ruff check app tests`, `mypy app`.

## 8. Точные файлы/функции для Phase 2B и порядок изменений

### 8.1 Файлы (минимальный набор)

1. `backend/app/config.py`
   - добавить флаги `fact_trace_resolver_enabled`, `fact_trace_link_table_enabled` (default false).
2. `backend/app/services/case_evidence_trace.py`
   - добавить resolver/validator integration helpers;
   - расширить `dual_write_fact_registry()` (или выделить `dual_write_fact_registry_with_resolution()` с внутренним вызовом);
   - не менять внешнее поведение при флагах off.
3. `backend/app/services/fact_service.py`
   - оставить `save_registry()` best-effort, улучшить observability (лог/результат), не менять контракт snapshot-first.
4. `backend/app/db/case_evidence.py`
   - при реализации link-table: добавить `CaseFactEvidenceLinkRepository` (replace/upsert scoped).
5. `backend/app/models/entities.py` (только если Phase 1B миграция уже принята в плане выполнения)
   - модель `CaseFactEvidenceLink` + индексы/unique.
6. `backend/alembic/versions/*_case_fact_evidence_links.py` (миграция, отдельный шаг)
   - link-table и индексы.
7. `backend/tests/test_case_evidence_trace.py` (+ при необходимости новый `test_case_fact_trace_resolution.py`)
   - интеграционные сценарии resolver/validator/linking.

Не менять в Phase 2B: extraction prompts/schemas contract, legacy EvidencePack pipeline, verification engine draft path.

### 8.2 Порядок изменений (безопасный)

1. **Config/flags**: добавить флаги default off, без изменения поведения.
2. **Trace helpers (pure-ish orchestration)**: реализовать выбор source text/candidate span + вызовы `SourceSpanResolver` и `EvidenceIntegrityValidator` в `case_evidence_trace.py`.
3. **Fact dual-write wiring**: встроить helper в `dual_write_fact_registry()` под `fact_trace_resolver_enabled`.
4. **Link persistence**: сначала только `CaseFact.evidence_span_ids`; затем (если миграция готова) link-table под `fact_trace_link_table_enabled`.
5. **Observability**: structured logs/return counters (`resolved_exact`, `ambiguous`, `not_found`, `review_required`).
6. **Tests**: unit + integration SQLite/mock + regression.
7. **Backfill script/command** (последним): dry-run/apply.

### 8.3 Точки вызова (итог)

- Вызов resolver: `case_evidence_trace.resolve_fact_evidence_links()` (новая) <- `case_evidence_trace.dual_write_fact_registry()`.
- Вызов validator: там же, только после успешного/кандидатного resolve.
- Вызов из runtime pipeline: `fact_service.save_registry()` -> `dual_write_fact_registry()` (как сейчас).

## 9. Риски

- **Ложное подтверждение (критично):** normalized match может быть принят как verified. Митигация: normalized => `needs_review`, auto-verify только exact + validator VALID + version match.
- **Неверный матч цитаты на не тот span/document:** особенно при повторяющихся коротких цитатах. Митигация: prefer same document/page, использовать offsets/context, ambiguous => review, не линковать.
- **Отсутствие source text/version:** offsets нельзя проверить честно. Митигация: `SOURCE_UNAVAILABLE`/`needs_review`, не подтверждать.
- **Дрейф схемы/флагов:** `_trace_enabled()` сейчас смешивает ingest/legal flags. Митигация: отдельный `fact_trace_resolver_enabled` default off, сохранить backward compat.
- **Дубли ссылок:** повторный dual-write/backfill. Митигация: replace scoped + unique constraint + детерминированные ключи.
- **Слом legacy поведения:** snapshot/UI/job state завязаны на текущий flow. Митигация: snapshot-first, best-effort trace, savepoint, regression tests.
- **Производительность на SQLite:** поиск кандидатов по всем spans/pages case. Митигация: индексы по `case_id/document_id/page_number`, ограничение кандидатов по document/page, batch processing.
- **Несовместимость JSON-list evidence_span_ids с будущим link-table:** временная двойная запись. Митигация: считать link-table каноном после миграции, `evidence_span_ids` поддерживать как кеш до отдельного этапа.

## Критерий готовности Phase 2B (для этого плана)

- Resolver/validator вызываются только в trace dual-write path под feature flag (default off).
- При включении флага факты не импортируются как подтверждённые без provenance-проверки.
- Legacy `FactRegistry` snapshot и job-поведение не меняются.
- Повторный прогон не создаёт дублей facts/links.
- Есть integration + regression тесты на exact/normalized/ambiguous/not_found/source_unavailable.
