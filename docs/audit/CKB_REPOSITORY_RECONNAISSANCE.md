# CKB Repository Reconnaissance

_Документ восстановлен после порчи кодировки (mojibake/замена кириллицы на `?`)._
_Основание: пересчёт по репозиторию `D:\courtdraft-ai-t1079` (git HEAD `a90327d`, 2026-12-09). Числа получены скриптом (Python `glob/read_text`), не на глаз._

## Обновление от 2026-12-09 (что изменилось с первой разведки)

- CONFIRMED по `git log`: после первой разведки выполнен и закоммичен CKB harness, закрыты задачи D1-D8 (`c4765b8 CKB merge: закрыты дыры NaN/inf score и нормализации идентификаторов`; далее `e58408a` runtime-код v15-harness + манифест хешей; `a90327d` документ дизайна CKB gold-набора).
- CONFIRMED: внедрены фиксы P0-A..E (в т.ч. защита от `NaN/inf` в score и нормализация идентификаторов в merge/identity-контуре, см. коммит `c4765b8`).
- CONFIRMED: зафиксирован runtime-манифест v15 (`scripts/kaggle/v15_eval/runtime/MANIFEST.json`) и эталонный runtime-код v15-harness (`scripts/kaggle/v15_eval/runtime/`, hash-locked тестом `backend/tests/test_v15_runtime_manifest.py`).
- CONFIRMED: D7 parity закрыт на уровне harness/контрактов (см. `backend/tests/test_ckb_d7_eval_parity.py`, `backend/tests/test_ckb_harness_contract.py`).
- ВНИМАНИЕ: сам этот документ разведки на момент проверки оставался в повреждённой кодировке в репозитории; настоящее восстановление фиксирует фактическое состояние кода на 2026-12-09.

## 1) Краткий вердикт
- CONFIRMED: CourtDraft AI — FastAPI-сервис (`backend/app`) с минимальным UI (static), SQLAlchemy async БД (SQLite/Postgres), Qdrant (memory/local/server), локальными/мок LLM и embedding провайдерами. Точка входа API: `backend/app/main.py:create_app` / `app`.
- CONFIRMED: основной production-путь загрузки документа сегодня — legacy ingestion (`app/ingestion/pipeline.ingest_document`) + chunking + embedding + Qdrant upsert + сохранение `CaseDocument`/`DocumentChunk` в БД. Case Evidence ingestion (manifest/job/steps/pages/spans/trace) реализован, но включается только флагом `case_ingest_enabled` в upload-маршруте.
- CONFIRMED: EvidencePack — детерминированный in-memory снимок доказательств, собираемый из `CaseDocument.text` (`app/agents/evidence_pack.py`), материализуется в `EvidenceItem` и используется в Draft/verification/pipeline; trace dual-write из EvidencePack в `CaseEvidenceSpan/CaseAmountItem` есть как best-effort.
- CONFIRMED: Fact Extraction есть в двух контурах: (1) legacy `FactRegistry` (JSON snapshot в `case_fact_registries`) через `app/services/fact_service.py` + `app/extraction/*`; (2) traceable `CaseFact/CaseAmountItem` dual-write из registry/pack; link-resolution/amount reconcile/events/disputes/contradictions реализованы сервисами, но не все wired в единый обязательный путь.
- CONFIRMED: оркестрация/очереди: in-process asyncio registry для draft/facts jobs (`app/services/jobs.py`, `JobRecord` в БД, recovery при старте) и отдельный durable worker-loop для Case Evidence ingestion (`app/services/case_evidence_worker.py`, `DocumentIngestionJob` lease/retry/heartbeat).
- UNKNOWN/HYPOTHESIS: сквозной end-to-end контур Case Evidence trace -> extraction -> KG -> retrieval -> draft не является единственным обязательным runtime-путём; многие части feature-flagged/best-effort/dual-write.

## 2) Execution paths (основные сценарии)

### A. Legacy upload/ingestion (default)
`POST /api/cases/{case_id}/documents/upload` (`backend/app/api/routes/cases.py`, ветка при `case_ingest_enabled=false`, вызов около строки 565)
-> проверка дела/лимитов/формата/sha256
-> если `case_ingest_enabled=false`: `app.ingestion.pipeline.ingest_document` (стр. 63)
   -> `app.ingestion.extract.extract_text` (PDF/DOCX/TXT/MD/HTML/JSON, OCR fallback)
   -> injection scan (`app.ingestion.injection`) + optional guard
   -> `app.ingestion.chunking.chunk_text` (детерминированный chunking + provenance)
   -> save `CaseDocument` + `DocumentChunk` (`db.repositories.DocumentRepository`)
   -> embed (`app.embeddings.get_embedding_provider`) + upsert в Qdrant `case_documents` (`app.rag.store`/`rag.shared`, `_index_chunks` стр. 308)
   -> audit `document.ingested`
-> обновление карточки дела (`_refresh_case_card`)

### B. Case Evidence ingestion (flagged, additive)
`POST /api/cases/{case_id}/documents/upload` при `case_ingest_enabled=true` (`backend/app/api/routes/cases.py`, проверка около стр. 479)
-> `CaseEvidenceIngestionService.register_upload` (manifest dedup по `case_id+source_hash`, optional blob persist, create `DocumentIngestionJob`, стр. 148)
-> `ingest_registered_document` (stepwise, resumable/idempotent, стр. 452):
   save_original -> extract -> persist `CaseDocument/DocumentChunk/DocumentPage` -> index vectors -> finalize `DocumentSpan` + dual-write `CaseEvidenceSpan` (`case_evidence_trace.dual_write_ingestion_spans`)
-> audit `document.ingested_traced`

Отдельный durable worker-path: `app.services.case_evidence_worker.run_worker`
-> `claim_next/requeue_expired` (`DocumentIngestionJobRepository`) -> `process_job(data=None, blob ref, стр. 1035)` -> heartbeat loop -> retry/backoff/fail.

### C. Retrieval / context
`app.rag.retrieval.Retriever.search` (dense Qdrant + in-memory BM25 + RRF, optional rerank)
-> используется для legal/law context (`app.rag.laws.law_context_for_case` / materials law context) и других RAG-потоков.
`rag.shared.get_store/get_retriever` держит shared Qdrant client/retriever по процессу.

### D. Evidence -> Draft
`POST /api/cases/{id}/draft` / async job (`backend/app/api/routes/drafts.py` + `services/jobs.py`)
-> `DraftService.generate` (`app/services/draft_service.py`)
   -> `build_pack()` = `agents.evidence_pack.build_evidence_pack` из документов дела
   -> применяет ответы судьи/gaps
   -> commit; `apply_law_context()` (RAG laws + material norms)
   -> `save_pack()` сохраняет `EvidenceItem` и best-effort `case_evidence_trace.dual_write_evidence_pack`
   -> загружает trace context (`case_trace_context.load_case_trace_context`)
   -> генерация через `agents.draft_agent.generate_draft` или multi-agent pipeline
   -> verify (`verification.engine.verify_draft` / claim verifier)
   -> persist draft/version/verification + audit/metrics.

### E. Fact extraction (separate job/API)
`POST /api/cases/{id}/facts` (`backend/app/api/routes/facts.py`) -> background `services.fact_service.run_fact_job`
-> load case docs/chunks -> `extraction.fact_extractor.extract_facts`/merge -> `validation.evidence.verify_registry` + contradictions
-> save `FactRegistry` snapshot
-> best-effort dual-write trace facts/amounts (`case_evidence_trace.dual_write_fact_registry`)
-> optional linking to evidence spans (`resolve_fact_evidence_links`).

## 3) Важные директории и роли файлов

| Path | Role | Ключевые точки |
|---|---|---|
| `backend/app/main.py` | FastAPI app factory/lifespan, CORS, static UI mount, router wiring, startup DB/recovery | `create_app`, `app = create_app()`, lifespan |
| `backend/app/config.py` | единый источник env-настроек/feature flags/лимитов/путей | `class Settings` (157 полей), `get_settings()` |
| `backend/app/api/routes/*.py` | HTTP API (cases, drafts, facts, agents, claims, criminal, auth, system, etc.) | 18 модулей маршрутов (без `__init__`) |
| `backend/app/services/*` | бизнес-логика/оркестрация/фоновые задачи/trace/KG helpers | 34 модуля (без `__init__`) |
| `backend/app/ingestion/*` | извлечение текста, chunking, injection guard, legacy ingest | 13 модулей (без `__init__`) |
| `backend/app/rag/*` | Qdrant store, BM25+dense retrieval, laws indexing/context | `store.py`, `retrieval.py`, `laws.py`, `shared.py` |
| `backend/app/llm/*` | LLM protocol + provider factory/mock/ollama/openai | `base.py`, `__init__.py` |
| `backend/app/db/*` | SQLAlchemy session/bootstrap/repositories/case_evidence repos | `session.py`, `bootstrap.py`, `repositories.py`, `case_evidence.py` |
| `backend/app/models/entities.py` | ORM-модели домена и trace/KG/ingestion/legal/auth | 64 класса (включая mixin/base/enums) |
| `backend/alembic/*` | миграции/конфигурация Alembic | `env.py`, `versions/*` (14 версий) |
| `frontend/` | статический web UI (монтируется FastAPI `/app`) | mount в `main.py` |
| `scripts/` | install/start/health/demo/eval/build scripts (PowerShell/Python) | см. AGENTS/README/каталог scripts |
| `backend/tests/` | pytest suite + fixtures/data | 380 тестовых файлов `test_*.py` |

CLI/worker entrypoints (CONFIRMED):
- API: `python -m uvicorn app.main:app ...` (`backend/app/main.py:__main__`, `README.md`).
- Case Evidence worker: `backend/app/services/case_evidence_worker.py:main()` / argparse (`--once`, `--max-jobs` и др.).
- Scripts: `scripts/install.ps1`, `scripts/start.ps1`, `scripts/stop.ps1`, `scripts/health.ps1`, `scripts/demo.ps1`.

## 4) Ingestion / OCR / parsers

| Path | Role | Ключевые точки |
|---|---|---|
| `backend/app/ingestion/extract.py` | извлечение текста из PDF/DOCX/TXT/MD/HTML/JSON; эвристика типа документа; OCR fallback для PDF-сканов | `extract_text`, `guess_document_type`, `_apply_ocr` (609 строк) |
| `backend/app/ingestion/ocr.py` | локальный OCR (Tesseract default, OCRia optional) | используется из `extract.py` (`ocr_document`, `OcrUnavailableError`) |
| `backend/app/ingestion/chunking.py` | детерминированный chunking с provenance (page/paragraph/char offsets/section/anchor) | `Chunk`, `chunk_text`, `build_blocks` (442 строки) |
| `backend/app/ingestion/pipeline.py` | legacy end-to-end ingest: validate->sha256->extract->classify->save original->save doc/chunks->embed->Qdrant upsert->audit | `ingest_document`, `_index_chunks`, `reindex_case` (459 строк) |
| `backend/app/ingestion/injection.py` | поиск prompt-injection фраз в тексте | `find_injection` (pipeline/cases) |
| `backend/app/ingestion/injection_guard.py` | дополнительный semantic guard (flagged) | вызов в `pipeline.py` при `injection_guard_enabled` |
| `backend/app/ingestion/passport.py` | сбор/анализ паспортных фактов (draft flow) | используется в `draft_service.py` |

Особенности (CONFIRMED):
- Дедуп legacy: SHA256 по содержимому в пределах дела (`DocumentRepository.find_by_sha256(case_id=...)`).
- PDF scan OCR: если извлечено < `ocr_min_chars` и OCR включён, запускается OCR; учитываются лимиты/недоступность.
- Chunks сохраняются в БД и индексируются в Qdrant collection `case_documents`; ошибка индексации не ломает сохранение документа (warning).

## 5) Модель данных / БД / Alembic

### 5.1 DB/ORM
| Path | Role | Ключевые точки |
|---|---|---|
| `backend/app/db/session.py` | сбор DB URL (explicit/env/default sqlite in dev), async engine/session, sqlite pragmas, create_all/drop_all/check_connection | `build_database_url`, `create_engine_and_session`, `_configure_sqlite` |
| `backend/app/db/bootstrap.py` | создание схемы по моделям (если нет Alembic) + drift-check колонок | `ensure_schema`, `check_schema_drift` |
| `backend/app/db/repositories.py` | репозитории Case/Document/Chunk/Draft/Evidence/FactRegistry/Audit/Feedback/Jobs/Passport/Deviation | 875 строк |
| `backend/app/db/case_evidence.py` | репозитории manifest/jobs/steps/pages/spans и trace entities (facts/amounts/links/events/legal) | 917 строк, `claim_next` lease logic |
| `backend/alembic/env.py` | Alembic async env, URL из settings, batch mode for SQLite | `run_migrations_online`, `render_as_batch` |

### 5.2 Ключевые ORM-сущности (CONFIRMED по `models/entities.py`)
| Entity | Назначение | Примечание |
|---|---|---|
| `Case`, `Participant` | дело и участники | доменное ядро |
| `CaseDocument`, `DocumentChunk` | загруженный файл + индексируемые куски с provenance (page/paragraph/char_start/end/anchor) | есть `text`, `metadata_json`, `sha256` |
| `CaseAnalysis`, `EvidenceItem` | снимок дела (JSON) и материализованный Evidence Pack item | `DraftService.save_pack` пишет `EvidenceItem` |
| `Draft`, `DraftVersion`, `Verification` | черновик акта, версии, результат проверки | используется draft service flow |
| `FactRegistry` | snapshot legacy-извлечённых фактов (JSON payload/summary/status/model) | `FactRegistry` + `fact_service.save_registry` |
| `JobRecord` | персистентное состояние фоновых задач (draft/facts), attempts/payload/kind | `JobRecord`, `JobRepository` |
| `DocumentManifest/DocumentIngestionJob/DocumentProcessingStep/DocumentPage/DocumentSpan` | durable ingestion trace/queue/artifacts | используются `CaseEvidenceIngestionService` |
| `CaseEvidenceSpan/CaseFact/CaseAmountItem` | traceable evidence/facts/amount ledger | dual-write из `case_evidence_trace.py` |
| `CaseFactEvidenceLink/CaseAmountEvidenceLink` | связи факт/сумма -> evidence span | link repos/services |
| `CaseEvent/CaseEventMention/IdentityDecision/MergeLog` | event registry/mentions/identity/merge trace | сущности + event services |
| `CasePartyPosition/CaseDispute/CaseContradiction*` | KG-слой позиций/споров/противоречий и связей | сущности + dispute/contradiction services |
| `LegalAct/Provision/Edition/SourceSnapshot` | правовой слой источников/норм/редакций/snapshots | сущности + `rag/laws.py`/legal repos |

### 5.3 Миграции (CONFIRMED по каталогу)
`backend/alembic/versions/*` содержит 14 миграций (initial schema и последующие изменения для job attempts, fact registries, evidence links, events registry, disputes/contradictions, passport/deviations, baseline missing ORM tables и др.).

## 6) RAG / BM25 / vector search / filters

| Path | Role | Ключевые точки |
|---|---|---|
| `backend/app/rag/store.py` | Qdrant wrapper (memory/local/server), collections (`legal_laws`, `legal_cases`, `case_documents`), upsert/search/scroll/delete_by_case/filters | `VectorStore`, `CollectionName`, `SearchFilters`, `build_filter` (444 строки) |
| `backend/app/rag/retrieval.py` | Dense + in-memory BM25 + RRF fusion; optional rerank; BM25 index строится из store payloads | `BM25Index`, `Retriever.search`, `reciprocal_rank_fusion` (448 строк) |
| `backend/app/rag/shared.py` | singleton store/retriever на процесс (важно для local Qdrant lock) | `get_store`, `get_retriever` |
| `backend/app/rag/laws.py` | индексация/поиск/форматирование правовых норм, material-law context extraction | `index_law_chunks`, `search_laws`, `law_context_for_case` |

Фильтры/ограничения (CONFIRMED): `SearchFilters` поддерживает `case_id/document_id/document_type/court/category/effective_on`; для норм `effective_on` фильтруется по `effective_from/effective_to` (логика в store).

## 7) Fact Extraction / Evidence Registry / Knowledge Graph

| Path | Role | Ключевые точки |
|---|---|---|
| `backend/app/extraction/fact_extractor.py` | LLM/правила извлечения фактов в `CaseRegistry` (по сущностям/категориям) | используется в `fact_service.py` (576 строк) |
| `backend/app/extraction/schemas.py` | схемы extraction (`CaseRegistry`, statuses, etc.) | используется в `fact_service.py` |
| `backend/app/services/fact_service.py` | оркестрация fact extraction job: load case data -> extract/merge/verify -> save `FactRegistry` -> dual-write trace -> optional evidence linking | `run_fact_job`, `extract_case_registry`, `save_registry` (364 строки) |
| `backend/app/services/case_evidence_trace.py` | dual-write EvidencePack/FactRegistry в trace tables; resolve fact evidence links; amount reconcile; ingestion span dual-write | `dual_write_*`, `resolve_fact_evidence_links`, `reconcile_case_amounts` (811 строк) |
| `backend/app/services/evidence_links.py` | CRUD/replace link-записей fact/amount -> evidence span (проверка same-case) | `link_fact_to_evidence`, `replace_fact_links` |
| `backend/app/services/evidence_link_builder.py` | детерминированный подбор кандидатов связей факт->evidence (без ИИ/LLM) | `build_links`, `PlannedLink` |
| `backend/app/services/event_builder.py` | построение event mentions из фактов/trace (с provenance anchors) | `build_mention_report`, `build_and_register_mentions` |
| `backend/app/services/event_registry.py` | регистрация mentions/events, identity decisions, merge/split | `add_mention`, `merge_events`, `split_event` |
| `backend/app/services/event_identity.py` | нормализация и scoring идентичности событий | `normalize_event_mention`, `score_event_match` |
| `backend/app/services/dispute_analyzer.py` | построение споров из party positions (детерминированно) | `analyze_disputes` |
| `backend/app/services/contradiction_detector.py` | поиск противоречий (даты/суммы/статус/role refs) | `detect_contradictions` |
| `backend/app/services/case_analysis_package.py` | сборка/валидация case analysis package (KG snapshot structure) | `build_case_analysis_package`, `validate_package` |
| `backend/app/services/case_trace_context.py` | сбор trace context (spans/facts/amounts/conflicts) для draft/audit | `load_case_trace_context` |

Слоистость (CONFIRMED/HYPOTHESIS):
- CONFIRMED: legacy слой для совместимости = `FactRegistry.payload` (JSON) в БД; trace слой = `CaseFact/CaseAmountItem/CaseEvidenceSpan`.
- HYPOTHESIS: не весь KG/event/dispute pipeline гарантированно включён в основной draft path; часть функциональности доступна сервисами/тестами и требует явного вызова/интеграции.

## 8) EvidencePack и построение доказательств

| Path | Role | Ключевые точки |
|---|---|---|
| `backend/app/agents/evidence_pack.py` | формирование детерминированного EvidencePack из документов дела (цитаты, amounts/dates, gaps, docs text, jurisdiction hints) | `class EvidencePack`, `build_evidence_pack` (842 строки) |
| `backend/app/services/draft_service.py` | оркестрация: сбор/сохранение pack, применение law context, генерация draft+verify, dual-write trace | `build_pack/save_pack/generate` (1469 строк) |
| `backend/app/agents/draft_agent.py` | генерация текста проекта акта из данных EvidencePack | секционные билдеры (`_build_*_section(pack: EvidencePack)`) |
| `backend/app/agents/pipeline.py` | multi-agent pipeline генерации EvidencePack | `run_pipeline(..., pack: EvidencePack, ...)` |
| `backend/app/services/case_evidence_trace.py` | dual-write trace из EvidencePack (`CaseEvidenceSpan`, amount candidates) | `dual_write_evidence_pack` |
| `backend/app/api/routes/drafts.py` | API выдачи evidence pack (`/cases/{case_id}/evidence`) и запуска draft generation | `EvidencePackOut`, route `get_evidence` (1453 строки) |

Важно (CONFIRMED): текущий `EvidencePack` строится из `CaseDocument.text` (legacy view), а не напрямую из traceable spans/pages как единственного источника истины.

## 9) LLM adapter / inference / config

| Path | Role | Ключевые точки |
|---|---|---|
| `backend/app/llm/base.py` | Protocol/DTO для LLM (`LLMRequest/Response`, roles, JSON mode, schema) | `class LLMProvider(Protocol)` |
| `backend/app/llm/__init__.py` | фабрика провайдера по config (`mock/ollama/openai`), safety fallback на mock | `build_llm_provider`, `get_llm_provider` |
| `backend/app/llm/mock.py` | Mock provider (dev/test) | `MockLLMProvider` |
| `backend/app/llm/ollama_provider.py` | локальный Ollama provider | `OllamaProvider` |
| `backend/app/llm/openai_provider.py` | OpenAI-compatible provider (cloud gated) | `OpenAIProvider`, проверка `allow_cloud_llm` в коде |
| `backend/app/config.py` | настройки/дефолты/лимиты LLM, routing, budgets, timeouts | `llm_provider`, `ollama_*`, `openai_*`, `model_route_*` |
| `.env.example` | пример переменных окружения (без секретов) | синхронизировать с конфигом |

CONFIRMED guardrails: облачный OpenAI-путь запрещён без `ALLOW_CLOUD_LLM=true`; при некорректной конфигурации возможен fallback на mock.

## 10) Очереди / jobs / worker / orchestration

| Path | Role | Ключевые точки |
|---|---|---|
| `backend/app/services/jobs.py` | in-process async job registry (draft/facts kinds, queue ETA/progress), хранение состояния в памяти | `JobRegistry`, `jobs` singleton (237 строк) |
| `backend/app/services/job_state.py` | persist состояния job в БД (`JobRecord`) best-effort | `persist_job_state` |
| `backend/app/services/job_recovery.py` | recovery прерванных draft jobs после старта (resume/adopt/mark done/failed) | `resume_interrupted`, `resume_one` |
| `backend/app/services/fact_service.py` | фоновой запуск fact extraction job (semaphore=1) | `run_fact_job` |
| `backend/app/services/case_evidence_ingestion.py` | durable ingestion jobs/steps, dedup manifests, lease/retry/resume, bulk harness | `register_upload`, `process_job` (1535 строк) |
| `backend/app/services/case_evidence_worker.py` | отдельный worker-loop для ingestion jobs (heartbeat, claim, once/max-jobs) | `run_worker`, `main()` |
| `backend/app/api/routes/drafts.py` | запуск draft generation в background task и запись job state | использует `jobs`, `persist_job_state`, `run_generation` |
| `backend/app/api/routes/facts.py` | запуск fact extraction в background task | `background.add_task(run_fact_job, ...)` |
| `backend/app/main.py` | на старте подхватывает прерванные draft jobs (если включено) | lifespan: `claim_interrupted` + `resume_interrupted` task |

Ограничения (CONFIRMED): in-process registry не персистентен сам по себе; recovery опирается на БД записи; generation/facts выполняются асинхронно в процессе.

## 11) Тесты / fixtures / benchmarks / eval

| Path | Role | Примечание |
|---|---|---|
| `backend/tests/*.py` | pytest suite (API, ingestion, RAG, facts, events, disputes, contradictions, draft, verification, CKB harness и др.) | 380 файлов `test_*.py` (пересчёт) |
| `backend/tests/fixtures/` | тестовые фикстуры | присутствуют |
| `backend/tests/data/` | тестовые данные | присутствуют |
| `scripts/eval_*.py`, `scripts/*eval*.py` | eval/benchmark скрипты (draft, harness, deepseek, injection guard) | см. каталог `scripts/` |
| `scripts/reverify_artifacts.py`, `scripts/analyze_*` | анализ результатов/артефактов | см. каталог `scripts/` |

Примечание: полный прогон pytest в рамках этой разведки не выполнялся (только статический аудит и пересчёт).

## 12) Feature flags / конфигурационные рычаги (ключевые)

CONFIRMED в `backend/app/config.py` / `.env.example`:
- LLM/embeddings: `LLM_PROVIDER`, `EMBEDDING_PROVIDER`, `OLLAMA_*`, `OPENAI_*`, `ALLOW_CLOUD_LLM`.
- Storage/DB/Qdrant: `DATABASE_URL`/`POSTGRES_*`, `QDRANT_MODE/URL/PATH`, `STORAGE_DIR/*`.
- Ingestion/OCR: `OCR_*`, `MAX_UPLOAD_MB`, `CASE_INGEST_*` (flagged case evidence ingest).
- RAG: `CHUNK_SIZE/OVERLAP`, `RETRIEVAL_TOP_K/CANDIDATES`, `RERANK_*`, `RAG_LAWS_*`.
- Draft/jobs: `DRAFT_*`, `GENERATION_MAX_CONCURRENCY`, `JOB_RESUME_*`.
- Case Evidence trace/links: `CASE_FACT_EVIDENCE_LINKING_ENABLED`, `CASE_EVIDENCE_INTEGRITY_ENABLED`, `CASE_EVIDENCE_BACKFILL_ENABLED`, `CASE_EVIDENCE_VERSIONING_ENABLED`.
- Legal sources/verification: `LEGAL_*`, `CLOUD_BUDGET_RUB`.
- Auth/audit/rate limit: `AUTH_MODE`, JWT/session settings, `AUDIT_LOG_PATH`, `RATE_LIMIT_ENABLED`.
- Profiles: `PRODUCT_PROFILE=civil|criminal`.

## 13) Потенциально полезные точки, которые можно переиспользовать для CKB

CONFIRMED reuse candidates:
- Provenance primitives уже есть: `DocumentChunk` (page/paragraph/char offsets/anchor), `DocumentPage/DocumentSpan`, `CaseEvidenceSpan` + source/hash/version metadata.
- Durable ingestion substrate: `DocumentManifest` + `DocumentIngestionJob/Step` + worker loop/lease/retry (`case_evidence_ingestion.py`, `case_evidence_worker.py`, `db/case_evidence.py`).
- Fact/Evidence trace bridge: `case_evidence_trace.py` (dual-write pack/registry, span linking, amount reconcile, ingestion span dual-write).
- Evidence linking contracts/repos: `evidence_links.py`, `evidence_link_builder.py`, link tables.
- Event/KG building blocks: `event_builder.py`, `event_identity.py`, `event_registry.py`, `dispute_analyzer.py`, `contradiction_detector.py`, `case_analysis_package.py`.
- RAG infra: Qdrant store + BM25+dense retriever + law context formatting.
- API/job patterns: background jobs + DB-persisted job state/recovery.

## 14) Опасные зоны (для CKB)

CONFIRMED gaps/risks by code shape:
- Два параллельных ingestion-контура (legacy pipeline vs case_evidence_ingestion) и разная степень интеграции; единый канонический write-path для CKB не закреплён.
- Case Evidence path feature-flagged (`case_ingest_enabled`) и не является дефолтным для upload; orchestration через worker и API разделены.
- Dual-write trace/fact linking best-effort и часто не fail-closed (ошибки логируются, основной поток продолжается).
- `EvidencePack` строится из `CaseDocument.text` (legacy view), а не из traceable spans/pages как единственного источника.
- BM25 живёт в retriever in-memory; консистентность/восстановление с Qdrant состоянием зависит от runtime (`shared.py`).
- KG/entities (events/disputes/contradictions/positions) реализованы, но полнота подключения к основному draft path в прод-контуре не подтверждена этой разведкой.
- In-process job registry + DB record = гибрид; устойчивость после крашей ограничена для задач вне recovery-контура.

## 15) Риски / непонятные для дальнейшей интеграции

- UNKNOWN: какие именно части event/dispute/contradiction реально вызываются в production endpoints/workers (кроме доступности через сервисы/тесты).
- UNKNOWN: фактическое состояние схемы в конкретной рабочей БД (миграции есть, но runtime DB не инспектировалась).
- UNKNOWN: полнота/актуальность набора интеграционных тестов вокруг нового CKB harness в обычном CI-потоке (не запускались).
- UNKNOWN: есть ли внешний CLI/процесс, запускающий case_evidence worker в deployment-сценарии кроме ручного/скриптового запуска.
- RISK: локальная/проектная смесь старых и новых артефактов и ранее повреждённая кодировка в docs могла затруднять чтение статуса; проверять текстовые артефакты на UTF-8.
- RISK: local Qdrant file lock и singleton store/retriever требуют аккуратности при параллельных процессах.

## 16) Файлы/папки, которые стоит читать дальше для интеграции CKB

- Контур-оркестратор/агенты: `backend/app/agents/*`, `backend/app/verification/*`, `backend/app/llm/*` (соблюдать local-only/source-grounding/provider abstraction).
- Данные и схема: `backend/app/models/entities.py`, `backend/alembic/versions/*`, `backend/app/db/*` (совместимость SQLite/Postgres/trace).
- Ingestion/retrieval критичное: `backend/app/ingestion/pipeline.py`, `backend/app/ingestion/extract.py`, `backend/app/ingestion/chunking.py`, `backend/app/rag/*` (не ломать provenance и поиск).
- API границы: `backend/app/api/routes/*`, `backend/app/schemas/*` (совместимость/контракты).
- Runtime/config: `backend/app/config.py`, `.env.example`, `scripts/*`, `docker-compose.yml`, `deploy/*` (режимы запуска/флаги/local-only).
- Секреты/данные/артефакты: `.env`, `data/`, `storage/` (содержимое не читать, не копировать, не коммитить персональные данные).

## 17) Неподтверждённые гипотезы
- HYPOTHESIS: `case_evidence_ingestion` рассматривается как целевой путь для CKB, а legacy `ingestion/pipeline` останется совместимым слоем.
- HYPOTHESIS: Event/Dispute/Contradiction сервисы предназначены для будущего CKB/analysis package, но не все включены в основной пользовательский поток.
- UNKNOWN: единый канонический источник истины для итогового CKB (trace-таблицы vs legacy snapshot) уже окончательно выбран командой.