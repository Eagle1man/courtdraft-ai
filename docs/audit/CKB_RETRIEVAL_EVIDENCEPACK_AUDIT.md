# Аудит retrieval и EvidencePack (CourtDraft AI)

Дата: 2026-06-12 (по окружению агента)
Область: read-only аудит пути вопроса/задачи до retriever, построения candidate pool и EvidencePack, связи с Fact/Evidence Registry, метрик и безопасных точек подключения CKB.

## Статус фактов

- `CONFIRMED` — подтверждено кодом с ссылкой.
- `HYPOTHESIS` — правдоподобный вывод, но не доказан выполнением/тестом.
- `UNKNOWN` — нельзя подтвердить по изученным файлам.

## 1) Схема текущего пути (as-is)

### 1.1 API -> retriever (корпусный поиск)

`CONFIRMED` Путь поискового запроса:
1. HTTP endpoint `POST /api/search` принимает `SearchIn(query, top_k)` и вызывает `search_corpus(...)` (`backend/app/api/routes/core.py:28-31`, `:60-84`).
2. `search_corpus(...)` берёт singleton retriever через `get_retriever(cfg)`, вызывает `retriever.search(query, collection=DOCUMENTS, limit=top_k, filters=filters)` и оборачивает результаты в `CorpusHit` с guard-инъекционной очисткой (`backend/app/orchestrator/tools.py:100-127`).
3. `get_retriever()` создаёт/кэширует `VectorStore` + embedding provider + `Retriever`, затем один раз индексирует BM25 **только из коллекции LAWS** через `retriever.index_bm25_from_store(CollectionName.LAWS.value)` (`backend/app/rag/shared.py:24-90`).
4. `Retriever.search()` делает dense-поиск в Qdrant (`VectorStore.search`) по эмбеддингу запроса, делает BM25-поиск по in-memory `BM25Index`, объединяет через RRF, опционально rerank, возвращает `RetrievalResult` (`backend/app/rag/retrieval.py:296-417`).
5. `VectorStore.search()` строит Qdrant filter (`case_id/document_id/document_type/court/category/effective_on`) и выполняет `query_points(..., with_payload=True)` (`backend/app/rag/store.py:305-353`, `:387-444`).

`CONFIRMED` Другой production-путь retriever: RAG норм права использует `get_retriever()`/`Retriever.search()` и/или `store.search()` (`backend/app/rag/laws.py:113-183`, `:424-520`).

`CONFIRMED` Отдельный путь «поиска» для секций драфта: не через `Retriever.search()`, а через `retrieve_section_trace(_async)` над `trace_context` (spans/facts/amounts) (`backend/app/services/section_retrieval.py:233-435`, вызовы в `backend/app/agents/draft_agent.py:427-445`, `:1608-1635`; `backend/app/harnesses/capabilities/c02_retrieval.py:60-107`).

### 1.2 API -> EvidencePack (драфт/проверка)

`CONFIRMED` Путь построения EvidencePack:
1. Draft endpoint вызывает сервис драфта (`backend/app/api/routes/drafts.py` использует DraftService; endpoint evidence: `:1290-1335`).
2. `DraftService.build_pack()` загружает дело и **все документы дела** из БД (`CaseRepository.get`, `DocumentRepository.list_by_case`) и строит pack детерминированно: `build_evidence_pack(...)` (`backend/app/services/draft_service.py:78-107`).
3. `build_evidence_pack()` проходит по `CaseDocument.text`, извлекает деньги/даты/участников/номера/суд по regex, нарезает предложения, классифицирует по категориям, дедуплицирует по лимиту `PER_DOCUMENT_LIMIT=6` на документ/категорию, сортирует по порядку категорий; retrieval/Qdrant не используется (`backend/app/agents/evidence_pack.py:418-560` для extract/classify helpers, `:635-842` для сборки, `:536`, `:635`).
4. `DraftService.apply_law_context()` добавляет law-context в pack (вне DB-транзакции по комментарию) (`backend/app/services/draft_service.py:109-116`).
5. Перед генерацией `DraftService` загружает trace context из БД (`load_case_trace_context`) и прикладывает trace summary в `pack.law_context`; при наличии кладёт `pack.trace_context = trace_context` (`backend/app/services/draft_service.py:372-419`).
6. Draft agent строит prompt секции из `pack.text_for(category)` + full texts + law_context + trace-секции; trace секция берётся из precomputed `section_retrieval` или локально через `retrieve_section_trace` (`backend/app/agents/draft_agent.py:362-445`).

`CONFIRMED` EvidencePack — не векторный candidate pool, а детерминированная извлечённая сводка по всем документам дела. Векторный retrieval используется отдельно (корпусный поиск/нормы/section trace dense).

## 2) Candidate pool, ranking, top-k, filters, дедуп

### 2.1 Корпусный retriever (`app/rag/retrieval.py`, `app/rag/store.py`)

`CONFIRMED`
- Dense candidate pool: Qdrant `query_points` по одной коллекции, `limit=candidates` (по умолчанию `retrieval_candidates`, default 50), filter из `SearchFilters` (`rag/retrieval.py:368-386`, `config.py:341-343`, `rag/store.py:305-353`).
- Sparse candidate pool: in-memory BM25Index по всем документам, загруженным в индекс, с тем же `limit=candidates` и фильтрами (`rag/retrieval.py:145-207`, `:384-386`).
- Fusion: RRF `score += 1/(k+rank+1)`, сортировка по fused score, затем по числу вкладов, затем по chunk_id; дедуп по `chunk_id` (`rag/retrieval.py:245-294`).
- Final top-k: после RRF берётся `fusion_limit` (`top_k` или max(top_k,min(top_n,rerank_candidates)) при rerank), после rerank обрезается до `top_k` (`rag/retrieval.py:391-410`).
- Filters: `case_id`, `document_id`, `document_type`, `court`, `category`, `effective_on` (range effective_from <= date и NOT effective_to < date) (`rag/store.py:49-68`, `:392-435`).
- BM25 фильтры применяются линейно в Python теми же полями (`rag/retrieval.py:209-231`).

`CONFIRMED` Дедупликация есть только на уровне chunk_id в RRF. Дедуп по документу/источнику/тексту/near-duplicate отсутствует.

### 2.2 Section retrieval (`app/services/section_retrieval.py`)

`CONFIRMED`
- Candidate pool: все spans/facts/amounts из `trace_context` (не Qdrant corpus напрямую) (`section_retrieval.py:245-273`, `:364-386`).
- BM25: локальный `BM25Index` строится на лету по span texts и fact texts; top = `max(span_limit*3,30)` / `max(fact_limit*3,20)` (`:113-123`, `:273-279`, `:387-392`).
- Dense (async only): эмбеддинг запроса через `get_embedding_provider()`, поиск в `VectorStore.from_settings()` по `CollectionName.DOCUMENTS` с `filters=SearchFilters(case_id=...)`, top = `max(span_limit*3,30)` (`:125-160`, `:280-296`).
- Fusion: собственный `_fuse_id_lists` (RRF-подобный, без contribution tie-break и без score объекта) (`:162-176`, `:291-296`).
- Selection: spans по fused ids с fallback на BM25/первые spans; facts по type+link+BM25 bonus; amounts по type/conflict/trace/link bonus (`:298-349`, `:178-231`).
- Sync wrapper `retrieve_section_trace()` всегда BM25-only, dense помечен `skipped_sync` (`:352-435`).

### 2.3 EvidencePack candidate pool

`CONFIRMED` Candidate pool = все `CaseDocument` дела из БД, затем все предложения после sentence split/normalization; выборка — rule-based classifier + per-document quota, не retrieval (`draft_service.py:90-107`, `evidence_pack.py:656-842`).

## 3) Связь с Fact Registry / Evidence Registry

`CONFIRMED`
- Fact extraction: `extract_case_registry()` загружает case+documents, режет тексты на `TextChunk` по `max_chars` (default 2500) с overlap 200, вызывает LLM/heuristic extractor, сохраняет `CaseRegistry` (`backend/app/services/fact_service.py:59-186`, `:204-268`).
- Evidence linking после fact extraction: `_maybe_link_facts_to_evidence()` пытается привязать факты к evidence spans (`fact_service.py:189-202`).
- Link builder/planner: `build_links()` сопоставляет fact quote и evidence quote (`exact_quote`/`normalized_quote`/fallback), считает confidence (`backend/app/services/evidence_link_builder.py:35-176`).
- Persisted links: `replace_fact_links()`/`link_fact_to_evidence()` работают с `CaseFactEvidenceLink` и `EvidenceSpan`, нормализуют role/match_status (`backend/app/services/evidence_links.py:26-271`).
- Case evidence ingestion строит/обновляет evidence spans/pages/manifests в БД (большой сервис, `backend/app/services/case_evidence_ingestion.py`; функции build span/page rows, ingest/finalize, link-oriented storage). Это источник traceable spans, а не retrieval index.
- Trace context loader собирает spans/facts/amount ledger из репозиториев и формирует provenance/conflict summary (`backend/app/services/case_trace_context.py:1-160`).
- `dual_write_evidence_pack` / trace services существуют (`backend/app/services/case_evidence_trace.py:39-795`) и используются при сохранении pack (`draft_service.py:204-223`) — мост между EvidencePack и trace-слоем.

`HYPOTHESIS` В текущем продукте «истина для верификации» смещена в trace/fact/amount registry, а EvidencePack — удобная компактная проекция + человекочитаемый контекст. Это следует из того, что verifier/draft получают `trace_context`, а section retrieval работает по trace_context, но окончательно не доказывает все потребители.

## 4) Порядок построения EvidencePack и потребители

`CONFIRMED` Порядок `build_evidence_pack()` (`evidence_pack.py:656-842`):
1. Инициализация pack (метаданные дела, jurisdiction, context_budget).
2. Для каждого документа с непустым текстом: сохранить полный текст в `pack.documents`; извлечь суммы/даты/участников; пройти по предложениям; отфильтровать headings/служебные строки/дубли; классифицировать предложение в категорию; добавить `(document, sentence, page, order)`.
3. Сформировать `pack.items` по фиксированному порядку категорий (`claims`, `objections`, `evidence`, `protocol_findings`, `established_facts`, `legal_position`, `disputed_facts`) с лимитом 6 на документ/категорию.
4. Обрезать amounts/dates до 20.
5. Вычислить `court_from_docs`/`case_number_from_docs` по плоскому тексту документов.
6. Добавить gaps (нет legal_position/established_facts/amounts).

`CONFIRMED` Потребители EvidencePack (по прямым ссылкам): `draft_service.py`, `agents/pipeline.py`, `agents/draft_agent.py`, `answer_contract/*`, `api/routes/drafts.py`, `drafting/*`, `verification/*`, `harnesses/*`, `orchestrator/*`, `exploration/*`, `graphrag.py`, `services/case_evidence_trace.py`, `civil/pageindex.py` (см. поиск по `EvidencePack|build_evidence_pack`).

## 5) Подтверждённые дефекты / риски

### D1 — BM25 для документного retriever не индексируется (High, CONFIRMED)
- Факт: `get_retriever()` индексирует BM25 только `CollectionName.LAWS.value` (`rag/shared.py:81-83`).
- Факт: `search_corpus()` по умолчанию ищет в `CollectionName.DOCUMENTS` (`orchestrator/tools.py:105-111`).
- Факт: `Retriever.search()` всегда пытается BM25 (`rag/retrieval.py:384-389`), но индекс пустой, если его не загрузили.
- Следствие: для `/api/search` по документам гибрид фактически деградирует в dense-only; качество keyword/exact-match поиска по номерам/датам/суммам зависит только от dense/rerank.
- Риск: пропуск значимых фрагментов с точными реквизитами (номера дел, суммы, даты, статьи) при слабом dense.

### D2 — `/api/search` не принимает case/document filters (Medium/High, CONFIRMED)
- Факт: endpoint принимает только `query/top_k` (`core.py:28-31`, `:60-65`).
- Факт: `search_corpus` умеет filters, но route их не пробрасывает (`orchestrator/tools.py:100-111`).
- Следствие: поиск идёт по всей коллекции DOCUMENTS без ограничения дела.
- Риск: нерелевантные результаты и потенциальная cross-case выдача фрагментов в пределах доступной коллекции (RBAC на роль есть, но case-scope нет).

### D3 — Section dense retrieval создаёт новый VectorStore на каждый async вызов (Medium, CONFIRMED)
- Факт: `section_retrieval._dense_retrieve_span_ids()` делает `VectorStore.from_settings(settings)` при каждом вызове (`section_retrieval.py:135-147`), без закрытия.
- Факт: основной retriever использует shared store (`rag/shared.py:36-63`).
- Следствие: лишние клиенты/соединения/локальные handles; поведение может отличаться от shared store lifecycle.
- Риск: утечки ресурсов и нестабильность на длинных прогонах/батчах.

### D4 — Несогласованный retrieval stack в section retrieval (Medium, CONFIRMED)
- Факт: своя RRF-реализация (`_fuse_id_lists`) вместо `reciprocal_rank_fusion` (`section_retrieval.py:162-176`, `rag/retrieval.py:245-294`).
- Факт: dense использует raw Qdrant score и не использует rerank/общие настройки кандидатов из `Retriever` (`section_retrieval.py:125-160`).
- Факт: синхронный путь всегда BM25-only (`section_retrieval.py:352-435`).
- Следствие: результаты section retrieval не сопоставимы с corpus retriever и могут отличаться по ранжированию/качеству.

### D5 — EvidencePack может пропускать значимые источники без retrieval-сигнала (Medium, CONFIRMED)
- Факт: pack строится по всем документам, но выбирает только предложения, прошедшие классификацию, с лимитом 6 на документ/категорию и truncation 500 символов (`evidence_pack.py:656-842`).
- Факт: нет ранжирования по релевантности вопросу/секции, нет семантического поиска, нет покрытия по «обязательным реквизитам» кроме gaps по трём категориям/amounts (`:831-841`).
- Риск: важный фрагмент не попадёт в items, если классификатор не распознал категорию, лимит исчерпан, или текст не sentence-friendly. Для больших дел это вероятнее (в коде есть комментарий о 1241→4255).

### D6 — Наблюдаемость retrieval ограничена, ошибок dense часто скрыты (Low/Medium, CONFIRMED)
- Факт: section dense ловит broad exceptions и возвращает `[]`/`unavailable` (`section_retrieval.py:150-160`, `:280-296`).
- Факт: VectorStore.search при ошибке логирует warning и возвращает пустой список (`rag/store.py:324-327`).
- Следствие: деградация в BM25/пустой результат может быть незаметна в продуктовой метрике.

### D7 — Риск рассинхронизации chunk_id/span_id при dense section retrieval (Medium, HYPOTHESIS)
- Факт: dense возвращает `hit.chunk_id`, затем код пытается сопоставить его с `span_id/evidence_span_id/chunk_id` в trace spans (`section_retrieval.py:298-322`).
- HYPOTHESIS: если IDs в Qdrant payload/trace не совпадают по формату, dense hits будут отбрасываться молча.
- Как проверить: трассировка реального case с включённым dense и сравнением `hit.chunk_id` vs span keys.

## 6) Существующие retrieval-метрики и корректность

`CONFIRMED` В `backend/app` не найдено реализации retrieval-метрик (`mrr/ndcg/recall@/precision@`) кроме упоминания в docstring mock-эмбеддинга (`backend/app/embeddings/mock.py:6`).

`CONFIRMED` В коде нет исполняемого evaluator для retriever (файл `backend/app/rag/eval.py` отсутствует; поиск по app не дал метрик).

`UNKNOWN` Есть ли внешние скрипты/ноутбуки оценки вне `backend/app` — не проверялось глубоко; в рамках задачи подтверждён только app-код и docs/audit.

`HYPOTHESIS` Формально корректность метрик оценить нельзя, потому что формулы/код метрик в продуктовой кодовой базе не обнаружены. Любая заявленная Recall@5/MRR сейчас не подтверждается исполняемым кодом в `app/rag`.

## 7) Можно ли подключить CKB как дополнительный provider без изменения production path

`CONFIRMED` Технически безопасная схема возможна только как additive/shadow path:
- Corpus retrieval уже абстрагирован через `Retriever`/`VectorStore`/embedding provider interfaces и отдельный tool `search_corpus` (`rag/retrieval.py`, `rag/store.py`, `rag/shared.py`, `orchestrator/tools.py`).
- Section retrieval уже отделён от основного `Retriever` и работает на trace_context (`services/section_retrieval.py`).

`HYPOTHESIS (безопасный дизайн)` CKB можно подключить без изменения production path, если:
1. Не менять существующий `get_retriever()`/`Retriever.search()` поведение по умолчанию.
2. Добавить отдельный CKB adapter/service (новый модуль) с тем же выходным контрактом (`chunk_id/span_id/document_id/score/provenance`).
3. Вызывать его только в shadow/eval harness или за feature flag, выключенным по умолчанию.
4. Сравнивать результаты offline/side-by-side, не подмешивая в draft/verify.

`CONFIRMED` Ограничение текущей архитектуры: singleton `get_retriever()` жёстко собирает один store+один embedder+один BM25 индекс (`rag/shared.py:65-90`), поэтому «подключить provider» в существующий объект без правки production wiring нельзя; нужен отдельный параллельный путь.

## 8) Безопасные точки интеграции CKB (adapter/shadow/candidate)

`CONFIRMED` Кандидаты точек (без изменения текущего поведения):
1. **Shadow рядом с `/api/search`/tool layer**: новый endpoint или internal-only tool, который вызывает CKB adapter и возвращает нормализованные hits; production `/api/search` остаётся на `search_corpus()`.
2. **Shadow в section retrieval**: параллельный `retrieve_section_trace_ckb_shadow()` / harness capability, принимающий тот же `section_key/pack/trace_context` и пишущий артефакт сравнения; текущие `retrieve_section_trace*` не менять.
3. **Offline candidate generator**: batch-скрипт/benchmark harness, который читает trace_context или case docs и сохраняет JSONL кандидатов CKB.
4. **RRF merge outside production**: использовать существующую идею RRF только в экспериментальном скрипте/новом адаптере, не в `Retriever.search()`.

`CONFIRMED` Небезопасные точки (не делать в shadow-пилоте): менять `get_retriever()`, `Retriever.search()`, `build_evidence_pack()`, draft prompt assembly, verification logic.

## 9) План сравнения A/B/C без изменения product retriever

`HYPOTHESIS` План (offline/shadow):

- **A (baseline)**: текущий путь.
  - Corpus: `search_corpus`/`Retriever.search` (dense+BM25(LAWS-only индекс)+RRF+optional rerank).
  - Section: `retrieve_section_trace_async` (BM25 spans/facts + optional dense spans from Qdrant) или sync BM25-only.
  - EvidencePack: rule-based `build_evidence_pack`.
- **B (CKB shadow)**: CKB adapter получает тот же запрос/section query + case scope + trace/docs; отдаёт candidates с provenance (`doc_id/span_id/page/score/source=ckb`).
- **C (CKB hybrid shadow)**: offline merge A+B через RRF/взвешивание в отдельном evaluator; production не трогать.

Метрики сравнения (предложение, т.к. кода метрик нет):
- Recall@k / Precision@k / MRR / nDCG по размеченным релевантным span_ids/doc_ids.
- Coverage: доля обязательных фактов/сумм/дат/участников, попавших в top-k.
- Provenance completeness: % кандидатов с валидным `document_id/span_id/page`.
- Case isolation: % кандидатов вне `case_id`.
- Latency p50/p95, error/degradation rate.
- Для EvidencePack: overlap с золотыми цитатами и пропуск критических реквизитов.

Процедура:
1. Зафиксировать датасет запросов/секций (case_id, query/section_key, expected evidence spans/docs).
2. Прогнать A на frozen snapshot.
3. Прогнать B тем же runner-ом.
4. Построить C offline.
5. Сравнить отчётом JSON/MD; только после приёмки решать про feature flag.

## 10) UNKNOWN / ограничения аудита

- `UNKNOWN` Полный runtime-путь индексации case documents в Qdrant (ingestion -> embedding -> upsert collection) не раскрыт до конца; видно, что retriever/search ожидает коллекцию DOCUMENTS и chunk payload с case_id/document_id/text.
- `UNKNOWN` Реальное соответствие `chunk_id` из Qdrant и `span_id/evidence_span_id` в trace_context на production данных (важно для D7).
- `UNKNOWN` Есть ли внешние evaluation scripts/ноутбуки для retrieval-метрик вне `backend/app`.
- `UNKNOWN` Полная семантика `apply_law_context()` (в файле просмотрено начало; может влиять на candidate context для draft).
- `UNKNOWN` Как именно dual_write/resolve links используются во всех сценариях пересборки (код большой; подтверждены только ключевые точки входа).

## Итог (кратко)

- Корпусный retriever есть и рабочий по коду: `/api/search -> tools.search_corpus -> get_retriever -> Retriever.search (dense+BM25+RRF+optional rerank)`.
- Но BM25 preloading в singleton ограничен LAWS, тогда как default search идёт по DOCUMENTS; это главный подтверждённый разрыв hybrid-поиска.
- EvidencePack не retrieval-based: он строится из всех документов дела rule-based extraction и используется как базовый контекст, а trace/section retrieval — отдельный механизм по trace registry.
- CKB безопасно подключать только shadow/adapter параллельно, не трогая `get_retriever`, `Retriever.search`, `build_evidence_pack`, draft/verification.
