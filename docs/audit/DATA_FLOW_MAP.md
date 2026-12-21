# DATA_FLOW_MAP — RAG / корпус / эмбеддинги / provenance (Phase 0, A3)

Дата: 2026-04-04 (audit, read-only). Код не менялся.

Источники фактов (код): `backend/app/rag/*`, `backend/app/embeddings/*`, `backend/app/corpus/*`, `backend/app/services/legal_corpus.py`, `legal_snapshot.py`, `legal_sources.py`, `court_practice.py`, `backend/app/pageindex/*`, `backend/app/services/section_retrieval.py`, `case_trace_context.py`, `backend/app/storage/*`, `backend/app/ingestion/chunking.py`, `pipeline.py`, `backend/app/services/case_evidence_ingestion.py`, `case_evidence_worker.py`, `backend/app/config.py`, `backend/app/services/draft_service.py`, `backend/app/agents/draft_agent.py`, `backend/app/harnesses/capabilities/c02_retrieval.py`.
ТЗ: `C:\Users\diorl\AppData\Local\Temp\opencode\uploads\ffa675e6-fb72-4320-b307-da766b15b746\writing-block (19).md` (§2, §9, §10, §18).

Ограничение аудита: часть русских строк в исходниках отображалась с повреждённой кодировкой при чтении через PowerShell (наблюдение терминала), поэтому смысл некоторых комментариев не цитируется дословно; факты ниже основаны на идентификаторах, сигнатурах, структуре данных и исполняемой логике.

## 1) Фактический путь: ingestion → chunks → index → retrieval → context → LLM

### A. Документы дела (case documents) — фактический контур

1. **Ingestion / extract / chunk** (`backend/app/ingestion/pipeline.py`, `ingest_document`):
   - вход: байты файла, `case_id`, `filename`;
   - дедуп по SHA-256 в рамках дела (`DocumentRepository.find_by_sha256`);
   - извлечение текста: `extract_text(...)`;
   - optional injection guard (`scan_text` из `app.ingestion.injection_guard`) при `cfg.injection_guard_enabled` — при превышении порога пишет warning/metadata и не исполняет инструкции из документа;
   - определение типа документа (`document_type` или `guess_document_type`);
   - сохранение оригинала в локальное хранилище: `storage.case_files.save_original(cfg, case_id, sha256, filename, data)` (ошибка storage не роняет ingestion, пишет warning);
   - сохранение `CaseDocument` в БД (`DocumentRepository.add`);
   - чанкинг: `chunk_text(extracted.text, document_id=str(document.id), pages=extracted.pages, settings=cfg)` (`backend/app/ingestion/chunking.py`).

2. **Chunk model / provenance в чанке** (`backend/app/ingestion/chunking.py`, `Chunk`):
   - поля: `index`, `text`, `document_id`, `page`, `paragraph`, `character_start`, `character_end`, `section`, `anchor`;
   - `anchor = f"{document_id}:{index}"` (используется как `chunk_id`);
   - чанкинг строит блоки с учётом страниц/заголовков (`build_blocks`, `split_pages`), режет по `CHUNK_SIZE`/`CHUNK_OVERLAP` (`config`: `chunk_size=800`, `chunk_overlap=120`), сохраняет section/header в тексте чанка.

3. **Persist chunks в БД** (`pipeline._index_chunks` вызывается после commit документа; но перед этим chunk rows сохраняются через `DocumentRepository.replace_chunks`):
   - `DocumentChunk` хранит `document_id`, `case_id`, `chunk_index`, `text`, `page`, `paragraph`, `character_start`, `character_end`, `anchor`.

4. **Index (embeddings + vector store)** (`backend/app/ingestion/pipeline.py`, `_index_chunks`):
   - коллекция фиксирована: `CollectionName.DOCUMENTS` (`case_documents`);
   - тексты чанков батчами `settings.embedding_batch_size` эмбеддятся через `EmbeddingProvider.embed`;
   - формируется `Embedding` с provenance: `chunk_id=chunk.anchor`, `document_id`, `filename`, `document_type`, `page`, `paragraph`, `character_start`, `character_end`, `text[:4000]`;
   - запись: `vector_store = store or get_store(settings); vector_store.upsert(collection, embeddings_out)`;
   - деградация: ошибки embedding/upsert не падают ingestion целиком, добавляют warning; документ/чанки в БД уже сохранены.

5. **Reindex**:
   - `pipeline.reindex_case(...)`: удаляет vectors дела `delete_by_case(DOCUMENTS, case_id)`, пересобирает чанки из `document.text` (без pages из БД — `pages=[]`), replace chunks в БД, заново индексирует.
   - `case_evidence_worker.py` / `case_evidence_ingestion.py` — отдельный worker/сервис case-evidence ingestion (этап 1.1): использует `get_embedding_provider`, `chunk_text`, `IngestionResult/_index_chunks`; поддерживает job/steps/heartbeat/retry (`enqueue_upload/register_upload/claim_job/...`, `run_worker`). Полный data-flow этого контура в этом отчёте не реконструирован построчно (файл большой), но точки входа/зависимости подтверждены.

6. **Retrieval (документы дела / section retrieval)** (`backend/app/services/section_retrieval.py`):
   - вход: `section_key`, `section`, `pack`, `trace_context` (spans/facts/amount_ledger из case trace context);
   - строит query: `build_section_query()` из name/purpose/prompt_hint + ограниченного числа evidence-item texts из pack.
   - BM25 по **всем** span candidates и fact candidates (локальный `BM25Index` из `app.rag.retrieval`): `_bm25_retrieve_ids(...)`.
   - Dense (опционально, async): `_dense_retrieve_span_ids()` эмбеддит query через `get_embedding_provider()`, ищет в `VectorStore` коллекции `CollectionName.DOCUMENTS` с фильтром `SearchFilters(case_id=...)`; при unavailable provider/ошибке возвращает пусто.
   - Fusion: локальный RRF (`_fuse_id_lists`, k=60).
   - Выбор: top spans по fused ids (с fallback на BM25/первые spans), facts по типу секции + link bonus + BM25 rank, amounts по типу/конфликту/trace/link.
   - Возвращает `evidence_spans/facts/amount_items` + метаданные retrieval (`method=bm25_all_spans_facts` или `hybrid_bm25_embeddings_rrf`).
   - Sync wrapper `retrieve_section_trace()` — только BM25 (без async embedding I/O).

7. **Context для LLM (draft)**:
   - `backend/app/agents/draft_agent.py` (по grep): использует `retrieve_section_trace` / `retrieve_section_trace_async` для секционного контекста.
   - `backend/app/harnesses/capabilities/c02_retrieval.py`: capability вызывает async/sync section retrieval.
   - `backend/app/services/draft_service.py`: получает law-context через `law_context_for_case(...)` и `materials_law_context(...)` и передаёт в draft pipeline (точная сборка prompt — вне этого отчёта, но связь подтверждена).

### B. Правовой контекст (laws) — фактический контур

1. **Источник данных для law chunks/index**: `rag.laws.index_laws()` принимает готовые `LawChunk` и пишет в `CollectionName.LAWS` (`legal_laws`) через `store.upsert()` после `embedder.embed()` (batch). Автоматический ingestion законов в индекс из файлов в просканированном коде не подтверждён; есть функция индексации и поиска.

2. **Retrieval законов** (`backend/app/rag/laws.py`, `backend/app/rag/retrieval.py`):
   - `search_laws()`: dense-search по `VectorStore.search(CollectionName.LAWS, ...)`, optional rerank (`build_rerank_provider`/`rerank_results`).
   - `hybrid_law_search()`: пытается использовать общий `Retriever` (`get_retriever`) для hybrid (dense + BM25 + RRF, optional rerank) поверх collection LAWS; fallback на dense `search_laws()` есть в `law_context_for_case()`.
   - `get_retriever()` (`rag.shared`) создаёт singleton `Retriever(store, embedder, cfg)` и вызывает `retriever.index_bm25_from_store(CollectionName.LAWS.value)` при первом создании (BM25 строится из payload Qdrant collection).

3. **Context для LLM по законам** (`rag.laws.law_context_for_case`):
   - если есть query: при `cfg.rag_laws_enabled` пытается vector/hybrid поиск (`hybrid_law_search` -> fallback `search_laws`) и форматирует `format_law_context()` (provenance header = `cite(result)` = filename/page/paragraph из embedding payload);
   - при пустом результате и наличии `filters.effective_on` делает повторный поиск без фильтра даты и помечает блоки заметкой о несоответствии даты (fallback-логика в коде);
   - если RAG не дал блоков и `legal_verification_enabled` включён: fallback на локальный snapshot/registry через `LocalLegalAdapter.search_provisions_sync()` (без векторного RAG), формирует блоки с provenance-тагом;
   - если `legal_verification_enabled`, обогащает блоки `_legal_provenance_note()` (resolve через `LocalLegalAdapter` + `_resolve_law_provenance()`), не перезаписывает уже аннотированные.
   - `materials_law_context()` — детерминированный контекст из текста материалов (`extract_material_laws()` regex по цитатам статей/кодов), без vector RAG; при включённой legal verification добавляет provenance/edition status и title из локального адаптера.

## 2) Где хранятся chunks/эмбеддинги/корпус, какие режимы

### Хранение

| Сущность | Где хранится | Код/подтверждение |
|---|---|---|
| Оригиналы документов дела | Файловая система `<storage_dir>/originals/<case_id>/<sha256[:12]>_<safe_name>` | `backend/app/storage/case_files.py` (`save_original`, `originals_root`) |
| Метаданные документа | БД, таблица/модель `CaseDocument` (через `DocumentRepository`) | `ingestion/pipeline.py`, `app/db/cases.py` (импорт) |
| Текстовые chunks документа | БД, `DocumentChunk` (`replace_chunks`) | `ingestion/pipeline.py` |
| Векторные embeddings chunks дела | Qdrant collection `case_documents` (`CollectionName.DOCUMENTS`) | `rag/store.py`, `ingestion/pipeline.py` |
| Векторные embeddings законов | Qdrant collection `legal_laws` (`CollectionName.LAWS`) | `rag/store.py`, `rag/laws.py` |
| Коллекция дел/прецедентов (объявлена) | Qdrant collection `legal_cases` (`CollectionName.CASES`) | `rag/store.py` (константа есть; запись/поиск в просканированном RAG-коде не подтверждены) |
| Локальный реестр норм (файловый) | `data/laws/*.json` (через `Settings.laws_dir`) | `services/legal_sources.py` (`LocalLawRegistryAdapter`), `services/legal_snapshot.py` |
| Импортированный legal snapshot/corpus в БД | таблицы `legal_acts`, `legal_provisions`, `legal_editions`, `legal_source_snapshots` | `services/legal_corpus.py`, `services/legal_snapshot.py`, `services/legal_sources.py` (DB adapter) |
| Нормализованный snapshot на диске (источник импорта) | `<snapshot-dir>/manifest.json` + `provisions.jsonl` | `services/legal_corpus.py` (`read_normalized_snapshot`, `iter_normalized_provisions`) |
| KB court-practice corpus (локальный JSONL) | `backend/data/laws/kb-documents/documents.jsonl` (путь относительно `ROOT=parents[3]`) | `services/court_practice.py` (`DOCS_PATH`, `search_court_practice`) |
| Corpus build output (offline pipeline) | выходные файлы в `output_dir` (`rag/laws.jsonl`, `rag/practice.jsonl`, `provenance.jsonl`, `manifest.json`, registry...) | `corpus/pipeline.py` (`build_corpus`, `write_corpus`) |

### Режимы

| Компонент | Режимы / настройки | Поведение |
|---|---|---|
| Embeddings provider | `EMBEDDING_PROVIDER=mock|local` (`config.EmbeddingProviderName`) | `mock`: `MockEmbeddingProvider` (детерминированный hash-вектор). `local`: `LocalEmbeddingProvider` через Ollama `/api/embed`, health-check `/api/tags`; при недоступности статус UNAVAILABLE, ошибки -> `EmbeddingsUnavailableError` (`embeddings/local.py`, `embeddings/__init__.py`) |
| Embeddings fallback | `EMBEDDINGS_OPTIONAL` (исп. в `get_healthy_embedding_provider`) | Если local недоступен и optional=true — `HashEmbeddingProvider` (degraded). Если optional=false — RuntimeError. (`embeddings/__init__.py`) |
| Qdrant store | `QDRANT_MODE=memory|local|server` (`config.QdrantMode`) | `server`: `QdrantClient(url=...)`; `local`: `QdrantClient(path=...)` под `qdrant_path` (mkdir); `memory`: `QdrantClient(":memory:")` (`rag/store.py`) |
| LLM (не RAG, но влияет на контур) | `LLM_PROVIDER=mock|ollama` (`config`) | В RAG напрямую не используется; retrieval использует embedding provider. |
| RAG laws | `rag_laws_enabled` (default false), `rag_laws_top_k`, `rag_laws_context_chars` | Включает vector/hybrid law search в `law_context_for_case` (`rag/laws.py`) |
| Section retrieval dense | runtime: попытка dense всегда в async path; зависит от доступности embedding provider/Qdrant/case_id | При ошибке/UNAVAILABLE падает в BM25-only (`section_retrieval.py`) |

Факт ограничения из кода: `VectorStore` singleton (`rag.shared.get_store`) с lock; комментарий прямо указывает на риск блокировки файла local Qdrant при параллельном доступе.

## 3) Provenance (source/span/page) — где обеспечивается и где теряется

### Обеспечивается

- **Chunking**: `Chunk` несёт `document_id/page/paragraph/character_start/character_end/section/anchor`; citation форматируется как `стр. N, section` (`ingestion/chunking.py`).
- **DB chunks**: `DocumentChunk` сохраняет page/paragraph/char offsets/anchor (`ingestion/pipeline.py`).
- **Vector payload (case documents)**: `VectorStore.upsert()` пишет payload с `chunk_id, document_id, case_id, filename, document_type, page, paragraph, character_start, character_end, text, court, category, effective_from/effective_to` (`rag/store.py`).
- **Retrieval result**: `SearchResult.embedding` содержит provenance-поля; `rag.laws.cite()` формирует цитату из filename/page/paragraph; `format_law_context()` добавляет header+text.
- **Section retrieval** работает по `trace_context.evidence_spans/facts/amount_items` (из `CaseEvidenceSpan/Fact/AmountItem` БД) — `case_trace_context.py` сохраняет span_id, manifest/document/page/char offsets/chunk_id/text_hash/quote/source metadata. Это отдельный trace-provenance контур, не Qdrant.
- **Legal provenance/edition**: `LocalLegalAdapter/DbLocalSnapshotAdapter/EditionResolver` (`services/legal_sources.py`) возвращают source_status/consolidation_status/history_available/snapshot/manifest/hash/limitations; `rag.laws._format_provenance_tag()` добавляет явный тег `[legal_provenance: ... edition_verified=...]` только при строгих условиях.
- **Corpus build** (`corpus/*`): модели `Provenance/NormRecord/PracticeRecord`, `provenance.jsonl`, manifest с sha256 файлов/outputs, dedupe, license basis; official fetcher фиксирует source URL/hash/locator (`corpus/official.py`).

### Теряется / риски потери

- **Reindex case** (`pipeline.reindex_case`) пересобирает чанки из `document.text` с `pages=[]` (комментарий: страницы не восстановлены из БД) => page provenance может деградировать при reindex.
- **BM25 index in-memory** (`rag.retrieval.BM25Index`) хранит не все provenance поля (нет char offsets/section/anchor metadata кроме базовых полей Document); результаты BM25 возвращают только часть provenance.
- **Dense search results** из Qdrant возвращают payload, но `SearchResult.embedding.vector` очищается (`vector=[]`) — это не потеря provenance, но потеря вектора в результате.
- **`materials_law_context()`** даёт ссылки на нормы, извлечённые regex-ом из текста материалов, но не привязывает к конкретному span/странице документа (только сам факт цитаты в материалах + provenance статуса нормы из локального источника).
- **`format_law_context()`** обрезает текст блока (`max_chars`), но сохраняет header/cite; возможна потеря полного контекста нормы.
- **Section retrieval dense** ищет по Qdrant chunk payload и маппит по `chunk_id/span_id`; при несовпадении ключей возможен пропуск match (код пытается учитывать `chunk_id` и `span_id`).
- **Court practice corpus** (`services/court_practice.py`) возвращает passage + doc metadata/sha256, но без page/char offsets внутри исходного документа (passage обрезается до `max_chars`).
- **PageIndex** (`pageindex/*`) хранит `locator` (line/block/root) и quote, но это отдельный in-memory индекс по переданным Document объектам; не связан с Qdrant/DB ingestion pipeline.

## 4) Локальность: нет ли внешних API

### Локально по факту

- Qdrant: local/memory/server URL из конфига; по умолчанию `memory`, server default `http://localhost:6333` (`config.py`, `rag/store.py`).
- Embeddings local: HTTP к `ollama_base_url` (default `http://host.docker.internal:11434`) — локальный/локально-доступный сервис, не облачный API (`embeddings/local.py`).
- Legal snapshot/registry/corpus: локальные файлы/SQLite (`legal_sources.py`, `legal_snapshot.py`, `legal_corpus.py`, `court_practice.py`).
- Storage originals: локальная FS (`storage/case_files.py`).

### Внешние/сетевые риски (по коду, важно для режима)

- `backend/app/corpus/official.py` содержит HTTP fetcher к `actual.pravo.gov.ru` (`API=http://actual.pravo.gov.ru:8000/api/ebpi/`, `urllib.request`) с ограничениями host/path/max_requests/delay. Это **не RAG runtime путь**, а offline corpus fetch/import инструмент (`corpus/official.py`). Для strict local-only runtime его использование должно быть запрещено политикой/процессом; в коде сетевой код присутствует.
- `LocalEmbeddingProvider` обращается к Ollama endpoint; это внешний процесс, но не облачный провайдер. При отсутствии модели/provider — degraded/mock/fallback по конфигу.

Не найдено в просканированных RAG/embeddings/corpus/service файлах: вызовов OpenAI/иных облачных LLM/embedding API. (Проверка была выборочной по именам/структуре; полный security scan не выполнялся.)

## 5) Соответствие ТЗ §9–10 и пробелы

### §10 (Local Retrieval и доказательный поиск) — частичное соответствие

Фактически есть:
- BM25 (`rag/retrieval.BM25Index`, также локальный BM25 в `section_retrieval.py`, `court_practice.py`).
- Dense retrieval через embeddings + Qdrant (`VectorStore.search`, `Retriever.search`).
- Metadata filtering в Qdrant (`SearchFilters`, `build_filter`: case_id/document_id/document_type/court/category/effective_on).
- Hybrid dense+BM25+RRF (`Retriever.search`, `rrf`).
- Optional reranker (`app.rerank.provider/service`, используется в `Retriever` и `search_laws`).
- Candidate/fusion limit separation (`candidates` vs `limit` в `Retriever.search`).
- Section retrieval строит candidate spans/facts/amounts и возвращает retrieval metadata.
- Provenance в payload/trace context частично присутствует.

Пробелы/расхождения с §10:
- **Нет полного контура “Entity Search / Graph Expansion” в runtime retrieval**. Есть `graphrag_enabled` флаг в config, но в просканированном RAG path не найдено использования для retrieval. (не найдено доказательство реализации graph expansion).
- **Evidence Validation после retrieval** как отдельный обязательный шаг §10.1 не виден в `rag/*`/`section_retrieval.py` (есть verification pipeline в проекте, но не как часть retrieval result contract §10.1).
- **Candidate Evidence Pool с метриками recall/precision** (§10.3) не реализован как артефакт/контракт в этом контуре; `section_retrieval` возвращает отобранные spans/facts/amounts, но не формализованный pool+метрики.
- **Структурные chunks 3 типов (paragraph/sentence/structural)** (§10.2) частично: chunking paragraph/block+heading aware, но не sentence-level и не формальный structural schema с offsets contract под §10.2.
- **Единый RetrievalResult контракт §10.4** (evidence_id/fact_id/retrieval_method/page/char_start/char_end/quote/trace_id) не совпадает с фактическим `rag.retrieval.SearchResult`/`RetrievalResult` (там chunk/document/score/method counts, без trace_id/evidence_id/fact_id).

### §9 (Canonical Judgment Schema) — не реализовано в этом контуре

- В `rag/corpus/pageindex/embeddings/services` просканированных файлах не найдено `Judgment` canonical schema / extraction pipeline / judgment_sections storage / cited_cases/cited_norms/source_spans как единого контракта §9.1.
- `corpus/*` строит corpus records (norm/practice) для RAG/registry, но это не canonical judgment schema по судебному акту с полями §9.1.
- `court_practice.py` индексирует passages из локального JSONL (secondary context), без нормализованной judgment schema.

### §18 (DB и Storage) — частичное соответствие на уровне данных

Фактически есть:
- локальное хранение originals (`storage/case_files.py`), Qdrant data path (`qdrant_path`), case_document/chunk tables, legal_* tables/snapshot import, case evidence trace tables (используются через repos).
- Alembic/migrations в проекте существуют (упоминаются в AGENTS/status), но в этом аудите не проверялись.

Пробелы относительно §18:
- не найдено в этом контуре сущностей/таблиц под `judgments/judgment_sections/case_analysis_packages/case_analysis_versions/claim_evidence_links/analysis_artifacts` и т.п. (не подтверждено; требуется отдельный аудит `app/models/db/migrations`).

### Candidate pool / legal corpus / court practice normalization

- **Candidate pool (§10.3)**: формального объекта нет. Ближайшее — section retrieval возвращает выбранные spans/facts/amounts и статистику кандидатов (`span_candidates/fact_candidates/amount_candidates`), но без pool API/метрик качества.
- **Legal corpus (§2/§9.3/§10)**: есть два разных слоя: (1) нормализованный legal snapshot import в SQL (`services/legal_corpus.py`, `legal_snapshot.py`) с provenance/limitations/source_status/consolidation_status; (2) offline corpus builder для RAG/registry (`corpus/pipeline.py`) с provenance/manifest/dedupe/license checks. Они не сведены в единый runtime “legal knowledge corpus service” с canonical schema.
- **Court practice normalization**: `corpus/models.py` имеет `PracticeRecord` (text/court/case_ref/date/kind/provenance/pii tokens) для corpus build; runtime `court_practice.py` работает поверх `kb-documents/documents.jsonl` passages и BM25 без canonical judgment structure.

## 6) Риски для Phase 6/9

1. **Два параллельных “корпусных” контура без единого контракта**: `services/legal_corpus.py` + `legal_snapshot.py` (DB snapshot/editions/provenance) и `corpus/pipeline.py` (RAG/registry build). Риск рассинхронизации источников, статусов verified/unverified и путей импорта.
2. **Provenance неоднороден**: case-doc Qdrant payload содержит page/char offsets, но law context часто опирается на citation из filename/page/paragraph и/или snapshot provenance tags; court practice даёт только passage+doc hash без offsets.
3. **BM25 для законов зависит от payload в Qdrant** (`get_retriever()` индексирует BM25 из store при создании singleton). При пустом/недоступном store или смене режима возможен скрытый fallback на dense-only/пустой контекст.
4. **Singleton store/retriever + local Qdrant file mode**: риск блокировок/устаревшего in-memory BM25 после обновления индекса; `reset_retriever/reset_store` есть, но использование должно быть дисциплинированным.
5. **Reindex теряет page metadata** (`pages=[]`) — ухудшает цитируемость и доказательность.
6. **Section retrieval dense зависит от embedding provider и case_id фильтра**; в degraded/mock режиме качество retrieval меняется, но контракт ответа внешне похож (нужна явная метрика/флаг в UI/verification).
7. **`corpus/official.py` содержит сетевой fetcher к внешнему хосту** (хотя и ограниченный). Для strict local-only продукта это процессный риск: нельзя использовать в runtime/без явного offline режима.
8. **Нет canonical judgment schema / evidence graph / candidate pool metrics из §9–§10** — Phase 6/9 (case intelligence, map-reduce, доказательный поиск) потребуют нового слоя, а не только донастройки текущего RAG.
9. **Коллекция `legal_cases` объявлена, но фактический write/read контур не подтверждён** — риск ложного ожидания, что practice retrieval уже идёт через Qdrant.

## Краткое резюме

- Фактический production-like контур сегодня: **ingestion документа → chunking с offsets → DocumentChunk в БД → embeddings → Qdrant `case_documents`**; retrieval для черновика в основном идёт через **section retrieval по trace_context (BM25 + optional dense/RRF)** и отдельно через **law context** (vector/hybrid RAG по `legal_laws` + fallback на материалы/локальный legal snapshot).
- Provenance для case chunks в основном сохранён (page/paragraph/char offsets/anchor/chunk_id), но есть точки деградации (reindex без pages, усечение текста, неоднородные контракты).
- Законодательный/корпусный слой раздвоен (DB legal snapshot + corpus build pipeline + court_practice JSONL BM25), canonical judgment schema и candidate-pool/evidence-validation контракт из ТЗ §9–§10 не реализованы.
- Внешний API в runtime RAG не найден; сетевой код есть в offline `corpus/official.py` (actual.pravo.gov.ru) и локальный HTTP к Ollama для embeddings.