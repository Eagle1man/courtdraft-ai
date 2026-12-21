# CKB Markdown Search Feasibility (read-only audit)

## 1) Краткий результат
- **CONFIRMED:** текущий production-path retrieval в CourtDraft — это не "поиск по Markdown", а (а) RAG по Qdrant/BM25 для law/case chunks (`backend/app/rag/*`, `backend/app/orchestrator/tools.py`, `backend/app/ingestion/pipeline.py`) и (б) section-level retrieval по структурированному `trace_context` (spans/facts/amounts) с in-memory BM25 + optional dense search по Qdrant `case_documents` (`backend/app/services/section_retrieval.py`). EvidencePack/verification опираются на структурированные поля и provenance (`backend/app/agents/evidence_pack.py`, `backend/app/drafting/evidence_context.py`, `backend/app/verification/*`).
- **CONFIRMED:** готового Markdown/Wiki renderer/export/snapshot механизма для case knowledge в backend нет. Есть только DOCX export (`backend/app/services/export_docx.py`), JSON-serializable Case Analysis Package (`backend/app/services/case_analysis_package.py`) и `to_markdown()` для gold/agreement отчётов (`backend/app/gold/metrics.py`, `backend/app/gold/agreement.py`), что не является case wiki.
- **CONFIRMED (по ТЗ + коду):** замена production RAG на Markdown Wiki search сейчас недопустима. ТЗ фиксирует DB как source of truth и Markdown Wiki как derived/materialized view (`COURTDRAFT_CASE_KNOWLEDGE_WIKI_OPENCODE_SPEC.md`, разделы 1.3, 5, 7.7-7.8, 12, 15). В коде нет CKB snapshot/manifest/query service, нет provenance-контракта для Markdown-страниц и нет shadow evaluation harness для CKB.
- **Возможный допустимый формат (HYPOTHESIS, только после gate):** Markdown/Wiki может быть только derived-индексом/провайдером кандидатов (`SHADOW`/`MANUAL_PREVIEW`) с обязательной обратной ссылкой на DB IDs и source spans; финальный EvidencePack/citation должен подтверждаться исходным span в БД/каноническом тексте.
- **Прямой ответ на вопрос о запуске субагентов на реализацию Markdown-поиска сейчас:** **НЕТ, запускать параллельную реализацию нельзя**. Можно запускать только read-only/дизайн-аудит субагентов. Реализация допустима только после прохождения минимальных артефактов и GATE (см. раздел 9).

## 2) Изученные файлы (основные)
- ТЗ: `C:\Users\diorl\AppData\Local\Temp\opencode\uploads\27d7d991-97b1-4f2c-b35b-747fa83bf052\COURTDRAFT_CASE_KNOWLEDGE_WIKI_OPENCODE_SPEC.md` (разделы 1.3, 3.2, 5, 7.7-7.8, 12, 15; также 6/8/9/11/16 для контрактов).
- RAG/retrieval: `backend/app/rag/__init__.py`, `backend/app/rag/shared.py`, `backend/app/rag/store.py`, `backend/app/rag/retrieval.py`, `backend/app/rag/laws.py`, `backend/app/services/section_retrieval.py`, `backend/app/orchestrator/tools.py`, `backend/app/ingestion/pipeline.py`, `backend/app/masking/reindex.py`.
- Evidence/trace: `backend/app/agents/evidence_pack.py`, `backend/app/drafting/evidence_context.py`, `backend/app/services/case_trace_context.py`, `backend/app/services/case_evidence_trace.py`, `backend/app/services/case_analysis_package.py`, `backend/app/services/case_evidence_ingestion.py`, `backend/app/db/case_evidence.py` (поиск), `backend/app/models/entities.py` (поиск по evidence/span/fact/amount models).
- Verification: `backend/app/verification/engine.py`, `backend/app/verification/source_span_resolver.py`, `backend/app/verification/source_integrity.py`, `backend/app/verification/evidence_integrity.py`, `backend/app/verification/contracts.py`.
- Export/render/snapshot признаки: `backend/app/services/export_docx.py`, `backend/app/gold/metrics.py`, `backend/app/gold/agreement.py`, поиск `markdown|wiki|snapshot|to_markdown` по `backend/app`.

## 3) Изменённые файлы
- Только этот отчёт: `docs/audit/CKB_MARKDOWN_SEARCH_FEASIBILITY.md`.

## 4) Команды/результаты (read-only)
- `Get-Content <spec> -TotalCount 400` / `Select-Object -Skip ...` — подтверждены ограничения ТЗ: Markdown Wiki не source of truth, CKB не заменяет RAG, DB source of truth, shadow-only сравнение, local-only (spec разделы 0-3,5,7.7-7.9,12,15).
- `rg -n "get_retriever|Retriever\(|BM25Index\(|VectorStore\(|CollectionName" backend/app --glob "*.py"` — подтверждены точки использования RAG/BM25/vector store.
- `rg -n "build_evidence_context|EvidenceContextPack|retrieve_section_trace" backend/app --glob "*.py"` — подтверждён section retrieval и evidence context контракт.
- `rg -n "markdown|wiki|snapshot|export_md|to_markdown" backend/app --glob "*.py"` — case wiki markdown не найден; snapshot/to_markdown относятся к legal snapshots/gold/distillation отчётам.
- `Get-Content` по перечисленным файлам — подтверждены фактические реализации.

## 5) Анализ по пунктам задачи

### 5.1 Как сейчас устроены RAG/BM25/vector retrieval и EvidencePack
**CONFIRMED**
- `backend/app/rag/store.py`: `CollectionName` фиксирует 3 коллекции (`legal_laws`, `legal_cases`, `case_documents`). `VectorStore` поддерживает `memory/local/server` Qdrant, `ensure_collection`, `upsert`, `search` с payload-фильтрами (`case_id`, `document_type`, `court`, `category`, `effective_on`, `document_id`), `delete_by_case`, `scroll_payloads`. Payload хранит `chunk_id/document_id/case_id/filename/document_type/page/paragraph/character_start/character_end/text/court/category/effective_*` (`SearchFilters`, `upsert`).
- `backend/app/rag/retrieval.py`: `tokenize()` + стоп-слова RU/EN, in-memory `BM25Index` (upsert/add_many/search с фильтрами), `reciprocal_rank_fusion`, `Retriever.search()` = dense embedding query + `VectorStore.search()` + BM25 search + RRF + optional rerank (`build_rerank_provider`, `rerank_results`). `index_bm25_from_store()` загружает payloads из Qdrant в BM25.
- `backend/app/rag/shared.py`: singleton `get_store/get_retriever`; retriever при создании индексирует BM25 из `CollectionName.LAWS.value` (не documents).
- `backend/app/rag/laws.py`: индексирует нормы в `legal_laws`, ищет через dense+RRF с BM25 retriever.
- `backend/app/orchestrator/tools.py`: `search_corpus()` использует `get_retriever().search()` по `case_documents` (default), возвращает `text` и `prompt_text` после `guard_input`; это tool-level retrieval, не markdown.
- `backend/app/ingestion/pipeline.py`: ingestion извлекает текст, chunk'ает, сохраняет `DocumentChunk` в DB, эмбеддит и upsert'ит в Qdrant `case_documents`; delete by case перед переиндексацией.
- `backend/app/services/section_retrieval.py`: section retrieval строит запрос из секции/pack, делает BM25 по `trace_context.evidence_spans` и `trace_context.facts` in-memory; опционально dense search по Qdrant `case_documents` с фильтром `case_id`; fusion через `_fuse_id_lists`; выбирает spans/facts/amounts. Это текущий механизм подбора trace-aware контекста для draft секций (`agents/draft_agent.py`, `harnesses/capabilities/c02_retrieval.py` по rg).
- `backend/app/agents/evidence_pack.py`: EvidencePack собирает items из документов/чанков/категорий с citation (`source_document`, page), amounts/dates/documents text, trace_context; используется как prompt-facing evidence container.
- `backend/app/drafting/evidence_context.py`: `build_evidence_context()` валидирует case_id, обязательные IDs (`fact_id/evidence_id/document_id`), source_span, дедуп, warnings; `context_allows_citation()` запрещает цитирование вне контекста.
- `backend/app/services/case_trace_context.py`: строит trace context из DB `CaseEvidenceSpan/CaseFact/CaseAmountItem` (IDs, page, char_start/end, chunk_id, quote, text_hash, evidence links, amount conflicts/provenance). Это DB-derived provenance слой.
- `backend/app/verification/source_span_resolver.py`: детерминированно резолвит quote в source text (exact/normalized, offsets, confidence, ambiguous reasons). `verification/engine.py` и др. verification-модули проверяют цитаты/числа/источники/оценку доказательств на основе EvidencePack/документов/правил.

**Вывод:** "RAG" в коде неоднороден: есть общий vector/BM25 retriever (в основном law/corpus tool) и есть фактический draft-critical retrieval по trace_context + case_documents. Markdown search не участвует.

### 5.2 Есть ли уже Markdown/HTML renderer, export или snapshot-механизм, что можно переиспользовать
**CONFIRMED**
- `backend/app/services/export_docx.py`: DOCX renderer (`export_docx`) с форматированием; не Markdown, не wiki snapshot.
- `backend/app/services/case_analysis_package.py`: детерминированный JSON-пакет с секциями (`documents/evidence/facts/events/...`), валидацией ссылок/provenance/case_id; можно переиспользовать как источник структурированных данных для будущей materialization (HYPOTHESIS), но это не Markdown и не индекс.
- `backend/app/gold/metrics.py`, `backend/app/gold/agreement.py`: `to_markdown()` для отчётов оценки/согласования; полезно только как паттерн рендера отчёта.
- `backend/app/verification/legal_audit.py`, `backend/app/verification/norm_linter.py`, `backend/app/db/case_evidence.py`: "snapshot" относится к legal source snapshots/metadata, не к case wiki snapshot.
- Поиск `markdown|wiki|snapshot|export_md|to_markdown` по backend не дал case-wiki markdown renderer/snapshot store.

**Что нельзя переиспользовать как CKB wiki:** DOCX export (теряет machine-readable anchors/provenance), gold markdown reports (не case data contract).

### 5.3 Что нужно, чтобы поиск по Markdown не терял provenance
**CONFIRMED требования ТЗ / HYPOTHESIS по реализации**
- Обязательные стабильные ID в каждом wiki-объекте: `case_id`, `document_id`, `document_version_id`, `source_span_id/evidence_id`, `assertion_id/event_id/entity_id/...`, `wiki_build_id/version_id` (spec 6.1-6.3, 6.9).
- Каждый факт/утверждение в Markdown должен иметь machine-readable ссылки на source spans (`source_evidence_ids`, page/paragraph/char_start/char_end/quote_exact) и статус верификации; записи без source span не могут быть `SOURCE_VERIFIED` (spec 6.3-6.4, 7.2).
- Manifest/snapshot: версия wiki, build_id, перечень входных document versions, checksums, время сборки, статус build, immutable snapshot path (spec 6.9, 7.7, 11.1, 13, 14).
- Backlinks: из Markdown assertion/event -> evidence IDs/source spans -> document/version; из search hit -> wiki page + anchor + source span IDs (spec 8.1, 5.1).
- Версионирование: published immutable snapshots, `CURRENT` pointer только после успешной валидации; старые версии не перезаписывать in-place (spec 7.7-7.9).
- Для CourtDraft это означает: Markdown search index хранит не только текст, но и `case_id`, `wiki_version_id`, `page_path`, `anchor_id`, `assertion_id/event_id`, `evidence_span_ids[]`, `document_id`, `page_number`, `char_start/end`, `source_hash/document_version_id`, `checksum` (HYPOTHESIS, но вытекает из spec 6/8/11).

### 5.4 Какой индекс допустим локально (lexical/BM25/SQLite FTS/existing vector store/гибрид)
**HYPOTHESIS (опции), с ограничениями CONFIRMED из ТЗ/AGENTS**

| Вариант | Плюсы | Минусы/риски | Offline/local |
|---|---|---|---|
| In-memory BM25 по Markdown (как `rag/retrieval.py`/`section_retrieval.py`) | Простая локальная реализация, детерминированность, нет внешних сервисов | Нужна перестройка индекса на процесс/снапшот; риск рассинхрона с wiki version; плохо для большого корпуса без контроля памяти | Допустим локально |
| SQLite FTS5 по materialized Markdown/derived index records | Персистентный локальный индекс, быстрый lexical lookup, атомарность с DB возможна при аккуратной схеме; проще case isolation фильтром `case_id` | Нужен контракт схемы/миграции; FTS индексирует текст, но provenance нужно хранить отдельными колонками; возможен drift если обновлять не транзакционно | Допустим локально (SQLite уже используется) |
| Existing Qdrant vector store (`case_documents`) | Уже есть инфраструктура, case_id filter, payload с chunk/document/page/offset metadata | Текущий payload ориентирован на chunks, не на wiki assertions/pages; semantic match не даёт provenance без строгого source mapping; нужен embedding provider (может быть unavailable в mock/degraded) | Локально, но зависит от local Qdrant/embeddings mode |
| Гибрид (lexical по Markdown/FTS + existing dense/vector по chunks/spans) | Лучше recall/precision; можно использовать Markdown как navigation layer, а evidence брать из DB spans | Сложнее дедуп/скоринг/объяснимость; высокий риск двойного source of truth; нельзя включать в production без evaluation gate | Локально возможно, но только shadow |

**Ограничения:** никаких облачных embedding/LLM API (AGENTS, spec 2.1). Индекс должен быть derived и пересобираемым из DB snapshot (spec 1.3, 5.1, 7.7).

### 5.5 Как из Markdown-хита восстановить исходный source span и не выдать пересказ за цитату
**CONFIRMED/HYPOTHESIS**
- Markdown-хит сам по себе не доказательство. Нужен lookup по `evidence_id/source_span_id` в DB (`case_evidence_spans`/span repo) или в snapshot manifest (spec 6.3, 7.8, 11.3). 
- Восстановление: `wiki hit -> anchor/assertion_id -> evidence_span_ids[] -> DB span/document_version -> canonical text/page map -> char_start/end/quote_exact` (spec 5.1, 6.3, 8.1). 
- Перед показом/цитированием проверять инвариант `source[start:end] == quote_exact` или детерминированный resolver (`backend/app/verification/source_span_resolver.py` уже умеет exact/normalized locate с confidence/reason/candidates). Нормализованный матч допустим только как locator с явным статусом, не как "точная цитата" без подтверждения.
- Любой summary/пересказ из Markdown маркировать как derived text; цитатой считать только поле, восстановленное из source span/canonical text. Для prompt/use в draft использовать существующий контракт `EvidenceContextItem/Pack` (`backend/app/drafting/evidence_context.py`) с реальными IDs и source_span.
- Если span не резолвится/не найден/не принадлежит case/version — fail closed (`UNVERIFIED_SPAN`/NEEDS_REVIEW), не подставлять текст из Markdown (spec 6.3, 7.4, 7.8).

### 5.6 Как обеспечить case isolation и read-only (нельзя писать в опубликованный snapshot)
**CONFIRMED требования + HYPOTHESIS реализация**
- Case isolation: каждый query/index record обязан нести `case_id`; фильтрация по `case_id` обязательна до ранжирования/выдачи (аналогично `SearchFilters.case_id` в `rag/store.py` и section retrieval dense filter). Cross-case access запрещён (spec 2.4, 7.8, 11.5, 16.2).
- Read-only snapshot: query service читает только опубликованный snapshot/manifest (`CURRENT` или явный `wiki_version_id`) и не пишет в wiki (spec 7.7-7.8, 11.3). Публикация через staging+validation+atomic pointer switch; без in-place overwrite (spec 7.7, 14).
- Файловая защита: фиксированный root, запрет path traversal, whitelist имён, отдельные права read-only на published dir (HYPOTHESIS; согласуется с spec 2.3/2.4/4.4).
- Любые audit/log записи писать в отдельный audit store, не в snapshot файлы (spec 11.5, 16.5).

### 5.7 Риски
**CONFIRMED/HYPOTHESIS**
- Markdown становится вторым source of truth / drift с DB (spec 1.3, 5.1, 12.1).
- Потеря структурированных полей (amount minor units, dates, roles, conflict dimensions, validity windows, evidence links) при плоском markdown-only индексе.
- Устаревший/неполный/частично собранный snapshot (`PARTIAL/FAILED`) даёт ложную полноту (spec 13-14).
- Конфликты/supersession потеряются, если индексировать только "последний текст" без статусов (spec 6.6-6.7).
- Дубли/over-merge/under-merge событий и фактов исказят recall/precision (spec 6.5, 7.5).
- Prompt injection через содержимое документов, попавшее в markdown (spec 2.3, 8.2) — нельзя отдавать raw markdown как инструкции.
- Разная доступность страниц/битые ссылки/невалидные anchors приведут к "citation exists in wiki but not in source".
- Переиндексация может нарушить reproducibility без versioned manifests/checksums.
- Производительность/8GB RAM: перестройка больших in-memory индексов опасна; нужен бюджет (spec 13).

### 5.8 Границы: что должно остаться в БД, что может быть derived-индексом, что нельзя без GATE 2
**CONFIRMED (ТЗ)**
- В БД (source of truth): documents/versions, canonical text/page map refs, evidence spans, assertions/facts, events/entities, conflicts, questions/gaps, provenance, verification statuses, build manifests, audit/run records (spec 5.1, 6.1-6.9, 7.4-7.7).
- Может быть derived: versioned Markdown Wiki snapshot, search index (BM25/FTS/vector) построенный из DB snapshot, materialized navigation pages, query cache без authoritative статуса (spec 5.1, 7.7-7.8, 11.3).
- Нельзя без отдельного архитектурного gate: менять domain schema без data contract; подключать CKB в draft/generation prompts/orchestrator; использовать Markdown как authoritative store; делать auto-publish/auto-merge без validation; включать ACTIVE режим (spec 4.4 gate, 6 intro, 7.5-7.6, 12.1-12.3).

### 5.9 Протокол сравнения A/B/C без изменения production path и evaluator
**CONFIRMED по ТЗ + HYPOTHESIS по метрикам исполнения**

**Режимы (spec 15.1):**
- A — Existing RAG/current retrieval + existing EvidencePack (baseline, production path unchanged).
- B — CKB/Markdown-Wiki only (только read-only query/shadow provider, не production).
- C — Existing RAG + CKB (объединённый candidate context, с provenance/дедуп/приоритетом source spans).

**Правила эксперимента (CONFIRMED):**
- Не менять production Draft Pipeline, router, preflight, evaluator, DRAFT_STRUCTURED_OUTPUT_ENABLED/flags поведения (spec 2.2, 12.3).
- CKB работает в `BUILD_ONLY`/`SHADOW`/`MANUAL_PREVIEW` только; `ACTIVE` запрещён (spec 12.1).
- Не менять LLM/prompts/temperatures/output budgets/evaluator/test split между режимами (spec 15.1).
- Логировать case/task/wiki_version/RAG result/CKB result/selected evidence IDs/missed gold IDs/latency/tokens/errors (spec 11.5, 13).

**Что сравнивать:**
- Retrieval/evidence metrics из spec 15.3: Document Coverage, Source Span Accuracy, Assertion Precision/Recall, Cross-document Recall, Event Linking P/R, Conflict Preservation, False Conflict Rate, Supersession Accuracy, Gap Detection P/R, Citation Precision/Recall, Query Grounding, Wiki Consistency, Incremental Update Correctness, Query/Build Latency.
- Draft impact отдельно и только observational: не считать улучшением CKB, если `draft_coverage=0%` не меняется; end-to-end запускать на существующем pipeline без правок evaluator (spec 15.5).

**Gold set (spec 15.4):** разметка на уровне fact mention / assertion / unique event / source span; train/dev/test splits; gold по source spans и IDs документов; adjudication; запрет auto-generated labels как gold; отдельный учет unique events vs mentions.

**Минимальный практический протокол (HYPOTHESIS):** фиксированный набор кейсов/вопросов из gold set; одинаковый top-k/budget; для каждого запроса сохранять top-N кандидатов A/B/C с evidence IDs и source spans; ручная adjudication missed/false evidence; отчёт в `docs/evaluation/CKB_EVALUATION_REPORT.md`.

### 5.10 Рекомендация
**Рекомендация: DEFERRED для реализации поиска по Markdown; replacement запрещён. Допустим только additional/shadow provider после gate.**

- **Replacement текущего RAG:** **NO (CONFIRMED запрет ТЗ).** Причины: нет CKB data contract/manifest/snapshot/query service; Markdown потеряет provenance/structured fields; текущий draft path зависит от trace_context/EvidencePack/verification; ТЗ прямо запрещает менять production RAG/generation/orchestrator/evaluator до доказанного улучшения (spec 1.3, 2.2, 12.1-12.3, 15.5).
- **Additional provider (shadow):** **MAYBE, только после GATE 2/архитектурного gate и BUILD_ONLY/SHADOW инфраструктуры.** Допустимо, если Markdown индекс derived from DB snapshot, содержит case_id+version+IDs+source span refs, query read-only, case-isolated, и результаты идут только в сравнение/preview.
- **Deferred now (текущее состояние):** **YES.** Сейчас можно делать только аудит/контракты/протокол оценки.

## 6) Можно ли уже сейчас запускать параллельных субагентов на реализацию Markdown-поиска?
**Нет. Нельзя.**

Причины (CONFIRMED):
- Нет утверждённого CKB data contract и snapshot/manifest формата (spec 4.4, 6, 7.7).
- Нет реализованной materialized Markdown Wiki и read-only query service (в коде отсутствуют).
- Нет согласованного feature-flag/mode интеграции (`BUILD_ONLY/SHADOW`) для CKB (текущие flags в коде не покрывают CKB wiki mode).
- Нет gold set/protocol/harness для A/B/C сравнения (spec 15.2-15.5).
- Любая параллельная "реализация" сейчас с высокой вероятностью нарушит запреты: тронет production retrieval/orchestrator/evaluator или создаст второй source of truth.

## 7) Минимальные артефакты/GATE, которые должны быть пройдены до реализации
**Минимум до начала кода (read-only/design gate):**
1. `docs/audit/CKB_REPOSITORY_RECONNAISSANCE.md` (есть контекст в ТЗ; фактически нужен подтверждённый актуальный отчёт) + provenance/retrieval/fact-event audits (SUBAGENT 0-5 по ТЗ).
2. `docs/architecture/CASE_KNOWLEDGE_WIKI_ARCHITECTURE.md` и `docs/architecture/CASE_KNOWLEDGE_DATA_CONTRACT.md` (SUBAGENT 6) — утвердить ID, snapshot/manifest, source span links, read-only query API.
3. `docs/evaluation/CKB_BASELINE_AND_GOLDSET.md` — baseline A и gold set/adjudication.
4. `docs/security/CKB_SECURITY_REVIEW.md` (или минимум audit-пункты) — case isolation, path traversal, prompt injection, read-only snapshot.
5. Архитектурный gate (spec 4.4): согласованы domain schema, package boundaries, file ownership, execution path; режим только `OFF/BUILD_ONLY/SHADOW`.

**Минимум перед любым shadow indexing code merge:**
- feature flag + mode (`CASE_KNOWLEDGE_WIKI_ENABLED`, `CASE_KNOWLEDGE_WIKI_MODE`) без изменения default production behavior;
- immutable snapshot + manifest + checksum validation;
- DB->Markdown materializer с provenance anchors;
- read-only query service с `case_id`/`wiki_version_id` фильтром;
- deterministic tests на provenance resolution, case isolation, broken links, stale snapshot rejection;
- evaluation harness для A/B/C без изменения evaluator.

**GATE 2 / активное использование:** запрещено этим ТЗ в рамках текущей фазы; даже shadow provider нельзя продвигать в generation/orchestrator без доказанного улучшения retrieval metrics и отдельного решения.

## 8) Риски/UNKNOWN
- **UNKNOWN:** есть ли вне `backend/app` экспериментальные скрипты materialization case wiki (поиск ограничен backend/app; в docs/audit присутствуют другие отчёты, но не реализация wiki). 
- **UNKNOWN:** фактическая полнота полей в `CaseEvidenceSpan/CaseFact/CaseAmountItem` для всех источников (видны модели/использование, но не проверялась БД/миграции в этом проходе).
- **HYPOTHESIS:** SQLite FTS5 будет самым простым локальным lexical индексом для Markdown/derived records, но только если индекс хранит provenance колонки и пересобирается из versioned snapshot; иначе лучше in-memory BM25 на маленьком объёме.
- **HYPOTHESIS:** существующий Qdrant `case_documents` можно использовать как dense-компонент гибрида C, но только по case-filtered chunks и с обязательным маппингом обратно в DB source spans/evidence IDs.
- **CONFIRMED риск:** текущий `get_retriever()` индексирует BM25 только для `legal_laws` при инициализации (`rag/shared.py`), поэтому "заменить RAG одним markdown-поиском" без понимания реальных путей использования легко сломает law retrieval и не затронет section trace retrieval, где реально нужен контекст дела.
