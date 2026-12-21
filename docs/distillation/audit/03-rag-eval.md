# Поиск, доказательства и оценка

## Эмбеддинги

- **Интерфейс/контракт**: `backend/app/embeddings/base.py` — `EmbeddingStatus` (StrEnum: `READY/UNAVAILABLE/MOCK`), `Embedding` (Pydantic: `vector`, `chunk_id`, `document_id`, provenance `filename/document_type/page/paragraph/character_start/character_end/text/score`, метаданные фильтрации `court/category/effective_from/effective_to`), `EmbeddingProvider` (Protocol, runtime_checkable): `name`, `status`, `dimension`, `embed(texts)`, `health()`.
- **Mock-провайдер**: `backend/app/embeddings/mock.py` — `MockEmbeddingProvider.__init__(dimension=1024)`, `status` возвращает `MOCK`, `embed()` строит векторы через `_vector_for()`. Детерминированный хэш-проекционный вектор (SHA-256 по фрагментам текста, sign bit, L2-нормализация, `feature_count = max(8, min(64, len(normalized)//24))`), без семантики; `health()` всегда `True`.
- **Local-провайдер**: `backend/app/embeddings/local.py` — `LocalEmbeddingProvider.__init__(base_url, model, dimension=1024, timeout_sec=60, batch_size=16)`. `embed()` батчит и вызывает `_embed_batch()`; `_embed_batch()` делает POST `${base_url}/api/embed` (`model`, `input`), retry при `TimeoutException/KeyError` (`_EMBED_RETRIES=2`, `_RETRY_DELAY_SEC=1.0`), при HTTP-ошибке/невалидном ответе помечает `UNAVAILABLE` и бросает `EmbeddingsUnavailableError`. `_fit_dimension()` обрезает/дополняет нулями до `dimension`. `health()` проверяет `/api/tags`, сравнивает имя модели по base name. `_mark()` логирует переход в degraded/mock mode.
- **Fallback hash**: `backend/app/embeddings/local.py` — `HashEmbeddingProvider` (`name="hash-fallback"`, `status=UNAVAILABLE`, `health()=False`, `embed()` строит простой sha256-вектор). Используется как резерв при недоступной local-модели.
- **Фабрика/выбор**: `backend/app/embeddings/__init__.py` — `build_embedding_provider()` выбирает `MockEmbeddingProvider` или `LocalEmbeddingProvider` по `Settings.embedding_provider`; local не проверяется на старте. `get_embedding_provider()` — singleton через `@lru_cache(maxsize=1)`. `get_healthy_embedding_provider()` для mock/hash-fallback возвращает как есть; для local вызывает `health()`, при недоступности и `embeddings_optional=true` возвращает `HashEmbeddingProvider`, иначе `RuntimeError`. `reset_embedding_provider_cache()` очищает lru_cache.
- **Кэш эмбеддингов**: кэша векторов/результатов `embed()` **НЕТ** (по коду `app/embeddings/*`). Есть только кэш экземпляра провайдера (`lru_cache` в `backend/app/embeddings/__init__.py:get_embedding_provider/reset_embedding_provider_cache`).
- **Настройки** (подтверждено в `backend/app/config.py`): `embedding_dim=1024` (L300), `embedding_batch_size=16` (L459); провайдер выбирается через `embedding_provider` (используется в factory, определение поля в полном config **НЕ ПРОВЕРЕНО** в этом отчёте построчно).

## BM25 и гибридный поиск

- **BM25 индекс**: `backend/app/rag/retrieval.py` — `BM25Index`.
  - Параметры Okapi: `_K1=1.5`, `_B=0.75`.
  - Хранение в памяти: `_docs`, `_tokens`, `_freqs`, `_df`, `_avg_len`; `__len__`.
  - Индексация: `add()`, `add_many()`, `_upsert()` (при повторном `chunk_id` снимает старый DF-вклад), `_recompute_avg_len()`.
  - Токенизация: `tokenize()` — regex `[а-яёa-z0-9]+`, lower, стоп-слова `_STOPWORDS`, длина > 1.
  - Поиск: `search(query, limit=10, filters=None)` считает BM25 score с IDF-сглаживанием `log(1 + (N-df+0.5)/(df+0.5))`, нормой длины; фильтрует через `_matches_filters()`; сортировка `(-score, chunk_id)`; возвращает `SearchResult` с `Embedding(vector=[], ..., text=...)`, `score`, `collection="bm25"`.
  - Фильтры BM25: `_matches_filters()` поддерживает `case_id`, `document_type`, `court`, `category`, `effective_on` (требует `effective_from` и проверяет `effective_to`), `document_id`; семантика совпадает с dense-фильтрами по комментарию.
- **Dense store/Qdrant**: `backend/app/rag/store.py` — `CollectionName` (`legal_laws`, `legal_cases`, `case_documents`), `SearchFilters`, `SearchResult`, `IndexStats`, `VectorStore`.
  - `VectorStore.from_settings()` поддерживает `server/local/memory` Qdrant; `ensure_collection()` создаёт коллекцию COSINE с `dimension`; `upsert()` пишет payload/provenance, `chunk_id` -> UUID через `_point_id()`, текст payload обрезается до 4000; `scroll_payloads()` читает payload без векторов; `search()` делает `query_points` с `build_filter()`; `delete_by_case()`, `stats()`, `health()`, `close()`.
  - `build_filter()` строит must/must_not по метаданным и `DatetimeRange` для `effective_on`.
- **Гибридный Retriever**: `backend/app/rag/retrieval.py` — `Retriever`.
  - `__init__(store, embeddings, settings)`, хранит `_bm25 = BM25Index()`.
  - BM25 операции: `index_for_bm25()`, `reset_bm25()`, `bm25_size`, `index_bm25_from_store(collection)` читает payload из `VectorStore.scroll_payloads()` и строит `Document`.
  - `search(query, collection=DOCUMENTS, limit=None, candidates=None, filters=None)`: берёт `top_k=retrieval_top_k`, `top_n=retrieval_candidates`; получает dense-векторы `embeddings.embed([query])`, ищет dense через `store.search(..., limit=top_n, filters)`; ищет BM25 `bm25.search(..., limit=top_n, filters)`; если списков нет — `method="none"`; иначе RRF (`k=settings.rrf_k`), опционально rerank (`build_rerank_provider`, `rerank_results`, обрезка до top_k, `method += "+rerank"`). Возвращает `RetrievalResult(results, dense_count, sparse_count, method)`.
- **RRF**: `backend/app/rag/retrieval.py` — `reciprocal_rank_fusion(rankings, k=60, limit=10)`. Объединяет по рангам, score `1/(k+rank+1)`, учитывает совпадение chunk в нескольких списках; tie-break: `(-score, -contributions, chunk_id)`. Возвращает `SearchResult` с fused score.
- **Общий singleton store/retriever**: `backend/app/rag/shared.py` — `get_store()`, `reset_store()`, `close_store()`, `get_retriever()`, `reset_retriever()`. `get_retriever()` создаёт `Retriever` с `build_embedding_provider()` и индексирует BM25 из `CollectionName.LAWS` через `index_bm25_from_store()` (один раз на процесс). RLock для защиты от двойного открытия файлового Qdrant.
- **Настройки поиска** (подтверждено в `backend/app/config.py`): `retrieval_top_k=10` (L341), `retrieval_candidates=50` (L342), `rrf_k=60` (L343).

## Reranking

- **Протокол/фабрика**: `backend/app/rerank/provider.py` — `RerankProvider` Protocol (`score(query, documents)->list[float]`), `build_rerank_provider(settings)` возвращает `None` если `rerank_enabled` false, иначе `OllamaYesNoReranker`.
- **Ollama yes/no reranker**: `backend/app/rerank/provider.py` — `OllamaYesNoReranker`.
  - Конструктор: `base_url`, `model`, `timeout_sec=120`, `concurrency=4` (Semaphore).
  - `_prompt()` оборачивает документ через `app.harnesses.input_guard.guard_input(..., mode="wrap")`, ограничивает query/doc длину.
  - `_one()` вызывает `/api/generate` (`stream=false`, `logprobs=true`, `top_logprobs=20`, `temperature=0`, `num_predict=1`), извлекает logprobs через `_first_logprob()`, классифицирует токены `_token_yes()` (`ДА/Д/YES/...`, `НЕТ/НЕ/Н/NO/...`), score = `sigmoid(yes-no)`; fallback на текстовый ответ.
  - `score()` параллелит документы через `asyncio.gather`.
- **Сервис переранжирования**: `backend/app/rerank/service.py` — `rerank_results(query, results, provider, candidates=30, max_chars=800)`. Ранжирует первые `candidates`, хвост оставляет; при исключении или несовпадении длины scores возвращает исходный порядок; успешный результат помечает `collection=f"{item.collection}+rerank"` и ставит `score=float(score)`.
- **Интеграция в retrieval**: `Retriever.search()` в `backend/app/rag/retrieval.py` вызывает rerank только при наличии provider; `fusion_limit=max(top_k, min(top_n, rerank_candidates))`, после rerank обрезает до `top_k`.
- **Настройки** (`backend/app/config.py`): `rerank_enabled=False`, `rerank_model="qwen2.5:1.5b"`, `rerank_candidates=30`, `rerank_max_chars=800`, `rerank_timeout_sec=120`.

## Evidence pack

- **Основные структуры**: `backend/app/agents/evidence_pack.py`.
  - `EvidenceItem`: `category`, `text`, `source_document`, `source_type`, `page`, `chunk_anchor`, `amounts`, `order`; `citation` property; `to_dict()`.
  - `EvidencePack`: метаданные дела (`case_number/court_name/category/filing_date/jurisdiction`), `items`, `participants`, `amounts`, `dates`, `gaps`, `documents` (полные тексты), `court_from_docs`, `case_number_from_docs`, `law_context`, `context_budget`, `trace_context`; методы `by_category`, `categories_present`, `text_for`, `to_dict`, `summary`.
- **Формирование пакета**: `build_evidence_pack(case_number, court_name, category, documents, *, case_type="", filing_date=None, settings=None)`.
  - Берёт `draft_context_chars` из settings в `context_budget`.
  - Для каждого документа: сохраняет полный текст в `pack.documents`, извлекает суммы/даты (`extract_money`, `extract_dates`), участников по паттернам в первых 600 символах, определяет заголовки первых строк.
  - Разбивка на фразы: `_sentences()` нормализует переносы, split по пунктуации/абзацам, склеивает обрывы `_continues_after()` и копейки `_kopecks_follows()`; фильтрует короткие фразы, но оставляет критические (`_carries_critical_data()`).
  - Фильтрация: заголовки документа, `_strip_heading()`, служебные строки `_servile()`.
  - Классификация: `_classify()` по типу документа и содержимому; `RESPONSE` преимущественно `objections/legal_position`; требования через `looks_like_claim`.
  - Провенанс/страница: `_page_for_offset(document, position)` ищет чанк по `character_start/end`; если чанков нет — `None`. `chunk_anchor=f"{document.id}"`.
  - Лимиты/порядок: фиксированный порядок категорий; `PER_DOCUMENT_LIMIT=6` на документ в категорию; `sentence[:500]`; `amounts/dates[:20]`.
  - Извлекает реквизиты из материалов: `court_from_materials()`, `case_number_from_materials()`.
  - Заполняет `gaps` при отсутствии `legal_position/established_facts/amounts`.
- **Откуда берётся page**: `build_evidence_pack()` вычисляет `position=text.find(sentence, search_from)` и вызывает `_page_for_offset()`; `_page_for_offset()` читает `document.chunks` (`DocumentChunk.character_start/end/page`) из ORM-объекта. Фоллбек — `None`, не `page_count`.
- **Шаблоны/юрисдикция**: `load_template(settings, name=DEFAULT_TEMPLATE)`, `template_name_for_case(case_type)` (`civil_judgment` default, `arbitration_judgment`, criminal -> `DraftTemplateUnsupportedError`).
- **Связанный модуль PageIndex**: `backend/app/pageindex/*` — локальный иерархический поиск по дереву документа без эмбеддингов/облака. `index.build_tree/build_index()` строит узлы по заголовкам/блокам; `search.search_sync()` детерминированный лексический скоринг; `search.search()` опционально просит LLM переранжировать только предложенные узлы. Используется в коде: `backend/app/civil/pageindex.py` (`documents_from_pack`, `search_civil`), вызывается из `backend/app/agents/pipeline.py` (импорт `search_civil`, шаг `pageindex.search`, сохраняет `pageindex_hits`); также упоминается в `backend/app/civil/sgr.py`, `backend/scripts/compare_retrieval.py`, тестах `tests/test_pageindex.py`, `tests/test_civil_sgr.py`. Это не vector RAG store, а отдельный локальный поисковый механизм.

## Существующие метрики

- **Relevance score (детерминированные функции)**: `backend/scripts/relevance/score.py`.
  - Покрытие факта: `fact_covered()` — числа обязательны при наличии (>=50% чисел) + общие stems; без чисел >=40% stems. `numbers()`, `words()`, `stems()` (первые 5 букв), стоп-слова.
  - Нормы: `parse_norm()`, `norm_covered()` требует номер статьи и кодекс отдельным словом.
  - Достижимость: `reachable_facts(case,pool)` — факт достижим, если есть хотя бы в одной выдержке пула; recall считается только по достижимым.
  - Метрики дела: `grade(case, selected, pool=...)` возвращает `CaseMetrics`: `facts_total`, `facts_reachable`, `facts_covered`, `recall`, `norm_total`, `norm_hit`, `norm_recall`, `quotes`, `relevant`, `precision`.
  - Агрегация: `summarize()` среднее по делам; `average_summaries()`.
  - Базлайны: `first_baseline()`, `random_baseline(seed)`.
  - Режимы пула: `MODE_STRATIFIED="strat"`, `MODE_PRODUCTION="prod"`; `prepare_case()` маскирует через `CaseVault`, нарезает `_stratified()` или `build_excerpts()` (prod алиасы на `app.criminal.excerpts` defaults), unmask только валидных выдержек, возвращает `PreparedCase` с `pool/leaks`.
  - CLI `main()`: считает first/random baselines по режимам, пишет JSON отчёт.
- **Relevance run eval (прогон модели)**: `backend/scripts/relevance/run_eval.py`.
  - Строит Ollama provider через `build_llm_provider`/Settings override (`_provider`), проверяет `provider.health()`.
  - Для каждого дела: `prepare_case(..., mode=MODE_STRATIFIED, limit=POOL_LIMIT=48)`, пропускает при leaks; `_request()` формирует LLMRequest с `EXCERPT_SCHEMA`; `evaluate_case()` вызывает модель, `resolve_selection()` разбирает выбор, unmask выбранных цитат, считает `grade()`.
  - Отчёт: summary + baselines `first`/`random` (по тем же пулам), per-case rows, skipped; пишет JSON.
  - Метрики в отчёте run_eval: те же recall/norm_recall/precision/facts covered/reachable + problems/skipped; нет latency/cost/IR метрик ранжирования.
- **README relevance**: `backend/scripts/relevance/README.md` подтверждает назначение, ограничения (лексическая метрика, суммы/даты не отдельные метрики, precision мягкая, сигнал для юриста).
- **VFS/MFR/стадий**: в relevance eval (`backend/scripts/relevance/score.py`, `run_eval.py`) **НЕТ** метрик VFS/MFR/over_merge/stage recall. Они есть в другом контуре FAV: `backend/app/fav/metrics.py` — `StageRecall` (`candidate/selected/end_to_end/facts_total`), `stage_recall()`, `MergeQuality` (`vfs`, `mfr`, `over_merge`, `under_merge`), `merge_quality()`, `cluster_loss()`, `vfs()` (нормированная Variation of Information). Тесты: `backend/tests/test_fav_metrics.py` и др. файлы `test_fav_*` используют `vfs/mfr/over_merge`.

## Точки интеграции для Evaluation Harness

- **Контракт эмбеддингов**: `app.embeddings.base.EmbeddingProvider` / `Embedding` — единая точка подмены mock/local/future providers; фабрика `app.embeddings.get_embedding_provider/get_healthy_embedding_provider`.
- **Индекс/поиск**: `app.rag.store.VectorStore` (upsert/search/scroll_payloads/stats/health), `app.rag.retrieval.Retriever.search()` возвращает `RetrievalResult` с `dense_count/sparse_count/method/results`. Можно измерять retrieval на уровне `Retriever` или отдельно BM25/dense.
- **Rerank hook**: `app.rerank.provider.build_rerank_provider` + `app.rerank.service.rerank_results`; включается настройкой `rerank_enabled` и не меняет интерфейс `Retriever.search()`.
- **Evidence pack**: `app.agents.evidence_pack.build_evidence_pack()` детерминированно строит пакет из `CaseDocument`; выход `EvidencePack.items/documents/gaps/amounts/dates` можно оценивать на полноту/провенанс/категоризацию.
- **PageIndex**: `app.pageindex.search.search_sync/search` и обёртка `app.civil.pageindex.search_civil` дают альтернативный локальный retrieval по дереву; можно сравнивать с RAG (`scripts/compare_retrieval.py` уже существует, но его текущие метрики/полнота **НЕ ПРОВЕРЕНО** детально).
- **Relevance harness**: `scripts/relevance/score.py` — чистые метрики и подготовка пула (`prepare_case`, `grade`, `reachable_facts`, baselines); `scripts/relevance/run_eval.py` — LLM eval loop. Это естественная точка расширения для новых метрик harness (при условии сохранения детерминизма/PII-ограничений).
- **FAV metrics**: `app.fav.metrics.stage_recall/merge_quality/vfs` — готовые метрики этапов/склейки, но они не подключены к relevance eval; потенциальная интеграция зависит от появления gold-разбиений/этапных артефактов.

## Риски

- **BM25 in-memory и перестроение**: `BM25Index` хранится в памяти и строится заново; `shared.get_retriever()` индексирует только `CollectionName.LAWS` из payload Qdrant. Для других коллекций/дел BM25-покрытие зависит от явной индексации — риск расхождения между dense и sparse.
- **Нет кэша эмбеддингов**: повторные `embed()` будут повторно вызывать провайдер; на local/Ollama это стоимость/latency, на mock — меньшая проблема.
- **Dimension/контракт**: `LocalEmbeddingProvider._fit_dimension()` обрезает/дополняет нулями при несовпадении размерности — маскирует несовместимость модели и индекса.
- **Rerank fail-open**: `rerank_results()` при ошибке возвращает исходный RRF порядок; это устойчивость, но может скрывать деградацию качества rerank.
- **Evidence pack эвристики**: классификация по ключевым словам/regex (`_classify`, `_servile`, `_sentences`) может терять или неверно категоризировать факты; page может быть `None` при отсутствии чанков; суммы/даты/участники извлекаются regex, не моделью.
- **Relevance метрика лексическая**: `score.py` явно ограничен stems/числами/кодексами; синонимы/пересказ могут не засчитываться. Precision мягкая (любая полезная выдержка).
- **PII/данные**: `run_eval.py`/`prepare_case()` используют `CaseVault` маскирование и пропускают leaks; но benchmark/тексты локальные и не должны коммититься (согласно README). Любой harness должен сохранять это свойство.
- **VFS/MFR/stage не в eval retrieval/relevance**: метрики склейки/стадий есть в FAV, но не интегрированы в `scripts/relevance`; сравнение качества end-to-end retrieval/selection по этим метрикам сейчас не обеспечено.
- **PageIndex vs RAG**: есть два разных механизма поиска (vector+BM25 RAG и локальный PageIndex tree search). Их роли/метрики сравнения частично разведены; риск путаницы в evaluation harness без явного слоя сценариев.

## НЕ ПРОВЕРЕНО

- `backend/app/rag/laws.py` — файл присутствует, содержимое не прочитано детально.
- Полный `backend/app/config.py` (все поля/дефолты) — подтверждены только отдельные настройки поиска/rerank/embedding/qdrant через grep.
- Реальное использование `Retriever` для `case_documents/legal_cases` в runtime-пайплайнах (кроме сигнатур/общего кода) — не трассировалось по всем вызовам.
- Полная семантика `app.criminal.excerpts.build_excerpts/resolve_selection/EXCERPT_SCHEMA` и `CaseVault.mask/unmask` — использованы relevance scripts, но реализация не читалась.
- `backend/scripts/compare_retrieval.py` и `backend/scripts/relevance/build_benchmark.py` — присутствуют, но не проанализированы подробно.
- Фактическое качество/покрытие тестами для перечисленных модулей, прохождение test suite/linters — не запускалось (аудит только чтением).
- Наличие/отсутствие VFS/MFR/over_merge/stage метрик вне найденных мест (`scripts/relevance`, `app/fav`, `tests/test_fav_*`) — проверка делалась grep по backend, но семантическая полнота по всему репозиторию/внешним артефактам не гарантируется.
