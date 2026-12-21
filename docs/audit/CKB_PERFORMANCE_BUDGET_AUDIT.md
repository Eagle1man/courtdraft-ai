# CKB Performance / Budget Audit (read-only)

Дата: 2026-12-06  
Область: аудит существующих замеров latency/tokens/resources, текущих лимитов/таймаутов/бюджетов и пробелов для будущего benchmark CKB.  
Ограничения: read-only аудит кода/доков; полный pytest не запускался; сеть/git не использовались; бенчмарк-протокол не дублируется (см. существующие benchmark/evaluation docs).

## Статусы

- **CONFIRMED** — подтверждено кодом/доками с `path:line`.
- **HYPOTHESIS** — правдоподобный вывод для CKB, но в коде нет прямого CKB-механизма.
- **UNKNOWN** — нельзя подтвердить по текущему репозиторию/без запуска на целевом железе.

## 1) Какие метрики уже собираются и где хранятся

| Метрика | Где собирается | Где хранится/отдается | Статус |
|---|---|---|---|
| Latency LLM-вызова (`latency_ms`) | `LLMResponse.latency_ms` в базовом контракте; Ollama замеряет `time.perf_counter()` вокруг `/api/chat`; OpenAI — вокруг chat-completions. | Возвращается в `LLMResponse`; для draft section trace сохраняется в `DraftSectionTrace.latency_ms` и отдается API. Persist в DB для общей job latency не подтвержден. | CONFIRMED: `backend/app/llm/base.py:75-93`, `backend/app/llm/ollama_provider.py:182-189`, `backend/app/llm/openai_provider.py:381`, `backend/app/api/routes/drafts.py:208` |
| Token usage LLM (`prompt_tokens`, `completion_tokens`, `total`) | Базовый `LLMUsage`; Ollama берет `prompt_eval_count`/`eval_count`; OpenAI берет `usage.prompt_tokens/completion_tokens`. | В объекте ответа LLM. В harness trace usage копируется из `result.metrics["usage"]`. Отдельного persisted store для per-call token usage не найдено. | CONFIRMED: `backend/app/llm/base.py:74-81`, `backend/app/llm/ollama_provider.py:182-185`, `backend/app/llm/openai_provider.py:269-277`, `backend/app/harnesses/runtime.py:302-336` |
| Время выполнения harness capability (`duration_ms`, attempts, started/finished) | `HarnessRuntime.execute()` меряет `time.perf_counter()`, считает attempts/retry и формирует trace. | В `RuntimeExecution.trace` и в `CaseRuntimeState.model_execution_trace` при успешном/failed patch; in-memory `InMemoryStateStore` по умолчанию. | CONFIRMED: `backend/app/harnesses/runtime.py:113-199`, `backend/app/harnesses/runtime.py:302-347`, `backend/app/harnesses/state.py` (runtime state), `backend/app/harnesses/runtime.py:40-46` |
| Статус/время job (queued/running/done/failed, started/finished, ETA/progress) | In-memory `JobRegistry`/`Job`; recovery и API обновляют состояния. | In-memory registry (`jobs` singleton), периодический persist через `persist_job_state()` в DB; API отдает `queue_view` (position/eta/progress). | CONFIRMED: `backend/app/services/jobs.py:42-234`, `backend/app/services/job_state.py:23-35`, `backend/app/services/job_recovery.py:141-190`, `backend/app/services/job_recovery.py:220-351` |
| Draft generation quality/run metrics (completion/truncation/empty/citation/source/claim support) | `build_draft_run()` нормализует section outcomes; `compute_metrics()` считает rates. | JSON sidecar `write_run_metrics()` (`<run_id>.json`) в указанной out_dir; также markdown payload. Не является latency/token budget store. | CONFIRMED: `backend/app/llm/run_metrics.py:91-165`, `backend/app/llm/generation_metrics.py:56-229` |
| Verification/quality signals (source integrity, claim support, gates) | Verification pipeline / source integrity / claim support / harness gates. | В результатах verification/report и harness pipeline result (`gates/stages/summary`); часть агрегируется в run metrics. | CONFIRMED: `backend/app/harnesses/pipeline.py:58-175`, `backend/app/harnesses/pipeline.py:370-462`, `backend/app/llm/run_metrics.py:99-145` |
| Audit trail действий | `audit.chain.append()` пишет канонический JSONL с hash-chain. | JSONL файл (`settings.audit_log_path`), проверка целостности `verify()`. Содержит actor/action/status/case/run refs, не latency/tokens/CPU/RAM. | CONFIRMED: `backend/app/audit/chain.py:20-121`, `backend/app/config.py:120-124` |
| Run manifest (reproducibility metadata) | `build_manifest()` собирает run_id/kind/prompts/models/settings snapshot/input/output hashes/refs/env. | `write_manifest()` пишет `runs/<run_id>.json` и append в `index.jsonl`. Но вызовов `build_manifest/write_manifest` вне `run_manifest.py` не найдено. | CONFIRMED: `backend/app/harnesses/run_manifest.py:113-214`; отсутствие usage: `rg build_manifest|write_manifest backend/app` => только определения |
| Health/availability компонентов | `build_health()` проверяет DB/Qdrant/LLM/Ollama/embeddings/GPU. | `/api/health` ответ (`status`, components, warnings). Это availability/degradation, не performance budget. | CONFIRMED: `backend/app/services/health_service.py:278-346` |
| LLM probe / measured context & calibration | `probe_ollama_model_sync()` читает `/api/tags` и `/api/show`; `measure_profile_budget_sync()` делает calibration call и может посчитать `TokenBudget`. | Возвращает dict/`probe` result (stdout/вызывающий код); не пишет в БД/manifest автоматически. Есть CLI `scripts/probe_section.py` для ручного замера latency/tokens/finish_reason. | CONFIRMED: `backend/app/harnesses/adapters/ollama.py:233-379`, `scripts/probe_section.py:1-130` |

## 2) Как измерять build/query/verification latency, LLM calls, tokens, CPU/RAM/GPU, DB/Wiki size

### Уже есть (можно использовать как основу)

- **LLM latency/tokens/calls (частично):** `LLMResponse.latency_ms` + `LLMUsage.prompt_tokens/completion_tokens` уже есть для Ollama/OpenAI (`backend/app/llm/base.py:75-93`, `backend/app/llm/ollama_provider.py:182-189`, `backend/app/llm/openai_provider.py:269-381`). **CONFIRMED**.
- **Harness execution latency/attempts:** `HarnessRuntime` пишет `duration_ms`, `attempts`, `started_at/finished_at`, `usage`, `evidence_ref_count` в trace (`backend/app/harnesses/runtime.py:302-347`). **CONFIRMED**.
- **Calibration context/tokens:** `measure_profile_budget_sync()` измеряет `max_context_tokens` из `/api/show`, делает calibration call и возвращает `prompt_eval_count/eval_count/latency_ms/done_reason`; при наличии tokenizer считает `TokenBudget` (`backend/app/harnesses/adapters/ollama.py:302-379`). **CONFIRMED**.
- **Manual section probe:** `scripts/probe_section.py` печатает elapsed, chars, `finish_reason`, `prompt_tokens`, `completion_tokens` и сохраняет сырой вывод в `artifacts/probe-<section>.txt` (`scripts/probe_section.py:99-129`). **CONFIRMED**.
- **Health check script:** `scripts/health.ps1` проверяет `/api/health` и процессы/ports; не измеряет latency/ресурсы (`scripts/health.ps1:1-103`). **CONFIRMED**.

### Что нужно добавить/стандартизировать для CKB (рекомендации)

- **Build latency (ingest/index/CKB build):** оборачивать этапы ingest/parse/chunk/index/entity resolution единым таймером (`perf_counter`) и писать `started_at/finished_at/duration_ms/status` в manifest/DB job record. Сейчас есть job timestamps и ingest job lease/retry, но нет единой CKB build timeline метрики. **HYPOTHESIS** (метод), **CONFIRMED** (пробел).
- **Query latency:** логировать end-to-end latency запроса и разрез по стадиям retrieval/rerank/LLM/postprocess; сейчас есть только LLM latency и manual probe. **HYPOTHESIS**.
- **Verification latency:** аналогично — отдельный timer вокруг verification pipeline/gates; harness runtime уже дает pattern для capability latency. **HYPOTHESIS**.
- **LLM calls count:** инкрементировать счетчик на каждый adapter/provider call; в harness trace есть attempts, но общего агрегатора по run/case нет. **HYPOTHESIS**.
- **Input/output tokens:** агрегировать `LLMUsage` по run/case/stage; для Ollama использовать фактические `prompt_eval_count/eval_count`, для OpenAI `usage`. Для pre-count бюджета использовать tokenizer-aware `TokenBudget`/`measure_token_budget()` где tokenizer доступен. **CONFIRMED** (источники токенов), **HYPOTHESIS** (агрегация).
- **CPU/RAM:** снимать process RSS/CPU% и системные метрики сэмплером (например psutil) на старте/конце и периодически; в коде сборщика нет. **UNKNOWN** (в репо не реализовано).
- **GPU:** для RTX 3050 замерять VRAM/ utilization через NVML (`nvidia-smi`/pynvml) до/во время/после прогона; в коде только логическая проверка "GPU not required" в health. **CONFIRMED** (нет runtime GPU metrics), **HYPOTHESIS** (способ).
- **DB size:** для SQLite — размер файла БД + WAL/SHM; для Postgres — `pg_database_size`/табличные размеры. В коде есть только URL/health ping, не size. **HYPOTHESIS**.
- **Wiki/knowledge size:** фиксировать число документов/страниц/чанков/индексных записей/байт исходников и индексных артефактов (Qdrant/local storage dirs). Текущие близкие сигналы: лимит документов и ingest manifests/spans counts в ingestion service, но не метрика размера. **HYPOTHESIS**.

## 3) Текущие limits/timeouts/retry/budget в коде

| Область | Значение/поведение | Evidence | Статус |
|---|---|---|---|
| LLM Ollama timeout | `ollama_timeout_sec=120`; передается в `OllamaProvider`/adapter. | `backend/app/config.py:158`, `backend/app/llm/__init__.py:39-47`, `backend/app/harnesses/adapters/ollama.py:52-73` | CONFIRMED |
| LLM Ollama context/output defaults | `ollama_num_ctx=8192`; `draft_max_tokens=420`, `draft_max_tokens_retry=760`; `draft_context_chars=4000`. | `backend/app/config.py:163`, `backend/app/config.py:372-379` | CONFIRMED |
| Ollama keep-alive/retry behavior | `keep_alive="30m"`; запрос через `/api/chat`; timeout -> `LLMError("Ollama timeout...")`; HTTP/network ошибки маппятся в ошибки. Retry на уровне Ollama provider не видно. | `backend/app/llm/ollama_provider.py:52-149` | CONFIRMED |
| OpenAI timeout/max tokens/retries | `openai_timeout_sec=120`, `openai_max_tokens=700`, `openai_retries=2`, `openai_transport_retries=-1` (по умолчанию = retries), `openai_empty_retry_budget=1`, `openai_retry_delay=0.6`, `openai_reasoning_effort="none"`. | `backend/app/config.py:194-205`, `backend/app/llm/__init__.py:67-84` | CONFIRMED |
| OpenAI retry semantics | Ретраит транспортные ошибки/пустой ответ/`finish_reason=length` (с увеличением max_tokens до 2000 для length case); на исчерпании бросает `LLMError`. | `backend/app/llm/openai_provider.py:309-383` | CONFIRMED |
| Draft section context/token budget (runtime) | Draft context pack uses `draft_context_chars`; prompt/section generation uses `draft_max_tokens`/retry token. В docs зафиксирован budget-аудит generation context/output. | `backend/app/config.py:372-379`, `docs/GENERATION_BUDGET_REPORT.md:1-120` | CONFIRMED |
| Общие app limits/timeouts | `concurrency_limit=2`, `generation_max_concurrency=1`, `request_timeout_sec=300`, `max_upload_mb=50`. | `backend/app/config.py:400-404`, `backend/app/config.py:481-485`, `backend/app/config.py:495` | CONFIRMED |
| Job recovery/resume limits | `job_resume_enabled=True`, `job_resume_max_attempts=1`; recovery берет interrupted jobs, помечает failed при превышении attempts. | `backend/app/config.py:393-398`, `backend/app/services/job_recovery.py:1-35`, `backend/app/db/repositories.py:761-799` | CONFIRMED |
| Job queue behavior | In-memory registry capacity 200; eviction oldest; ETA/progress heuristic by median duration of recent finished jobs per kind. Не SLA/не budget enforcement. | `backend/app/services/jobs.py:108-234` | CONFIRMED |
| Case ingest limits/retry/backoff | `case_ingest_enabled` default false; `case_ingest_max_documents=500`, `case_ingest_workers=1`, `case_ingest_batch_size=10`, `case_ingest_retry_limit=3`, incremental/lexical/dense flags. Retry scheduling uses `max_attempts` from job/settings. | `backend/app/config.py:406-415`, `backend/app/services/case_evidence_ingestion.py:105-121`, `backend/app/services/case_evidence_ingestion.py:193-241`, `backend/app/services/case_evidence_ingestion.py:1111-1124` | CONFIRMED |
| Document limit enforcement | `ensure_document_limit(current, limit)` бросает `DocumentLimitExceededError` при `current >= limit`; `limit <= 0` отключает. | `backend/app/services/document_limit.py:1-41`, `backend/app/services/case_evidence_ingestion.py:105-119` | CONFIRMED |
| Harness token budget | `TokenBudget` считает `available_input_tokens = max_context - max_output - system - instructions - schema - safety_margin`; `measure_token_budget()` требует измеренный tokenizer и safety margin ratio; fail-closed на невалидных/неизмеримых данных. | `backend/app/harnesses/budgets.py:39-173`, `backend/app/harnesses/budgets.py:218-264` | CONFIRMED |
| Harness runtime retry/timeout semantics | `max_retries` default 1; retries only for `ModelAdapterError.retryable` and attempts <= max_retries; timeout adapter maps to retryable `TIMEOUT`. No wall-clock budget in runtime. | `backend/app/harnesses/runtime.py:48-61`, `backend/app/harnesses/runtime.py:113-160`, `backend/app/harnesses/adapters/base.py:31-60` | CONFIRMED |
| Harness profile/config limits | `harness_default_timeout_sec=120`, `harness_max_semantic_retries=1`, `harness_strict_json=True`, tracing/provenance flags. | `backend/app/config.py:446-455` | CONFIRMED |
| Legal/corpus-related limits | `legal_source_timeout_sec=10`, `legal_repo_timeout_sec=20` (config). Cloud budget field exists (`cloud_budget_rub`, default 0.0) but enforcement not traced in this audit. | `backend/app/config.py:438-444` | CONFIRMED (values), UNKNOWN (enforcement) |
| Health probe timeout | Ollama health probe in adapter uses timeout=5 for tags/show; provider health in services uses `asyncio.wait_for(..., timeout=3)`. | `backend/app/harnesses/adapters/ollama.py:233-282`, `backend/app/services/health_service.py:127-139` | CONFIRMED |
| Audit/logging limits | Audit log path configurable; verification API reads limited tail (`limit<=200` in chain read). No size-rotation policy found. | `backend/app/config.py:120-124`, `backend/app/audit/chain.py:101-109` | CONFIRMED |

## 4) Какие limits нужны CKB (docs, pages, batch, resolver iterations, calls, wall-clock, output size)

Ниже — рекомендуемые классы лимитов для CKB benchmark/контроля. Числа не предлагаются как финальные (без профиля данных/железа); нужны как явно конфигурируемые бюджеты.

| Класс лимита | Зачем для CKB | Наблюдение в текущем коде | Статус |
|---|---|---|---|
| Max docs per case / corpus | Ограничить стоимость ingest/index и сделать fail-closed на переполнении. | Есть `case_ingest_max_documents` + `ensure_document_limit()`. | CONFIRMED exists; HYPOTHESIS for CKB-specific tuning |
| Max pages per document / OCR pages | Ограничить OCR/парсинг стоимость на сканах. | Есть общий `ocr_max_pages=30`; CKB-specific page budget не выделен. | CONFIRMED generic; HYPOTHESIS for CKB |
| Max file size / upload bytes | Защита от больших/тяжелых документов. | Есть `max_upload_mb=50`. | CONFIRMED |
| Batch size / worker count | Контроль параллелизма и памяти при ingest/index. | Есть `case_ingest_batch_size`, `case_ingest_workers`, `generation_max_concurrency`, `concurrency_limit`. | CONFIRMED |
| Resolver iterations / max candidates / pairwise comparisons | Остановить entity/event resolution от квадратичного роста. | Явного resolver-iteration limit не найдено в audited harness/services. | UNKNOWN/HYPOTHESIS (gap) |
| LLM call budget (per case/run/stage) | Предсказуемая стоимость/латентность и защита от циклов retry. | Есть per-provider retry budgets; нет общего счетчика/лимита вызовов на run/case. | CONFIRMED retries; gap for total call budget |
| Input/output token budget (per call and per run) | Не превышать context/output window и контролировать стоимость. | Есть `TokenBudget`, `max_tokens/num_ctx`, Ollama/OpenAI usage. Нет per-run token cap/accounting. | CONFIRMED partial; gap for run-level cap |
| Wall-clock timeout (per stage/run) | Ограничить зависания ingest/query/verification. | Есть request/LLM/health timeouts; нет общего wall-clock budget для pipeline/CKB run. | CONFIRMED partial; gap |
| Output size limit (chars/tokens/items) | Ограничить размер draft/report/trace/manifest и стоимость downstream. | Есть token/output budgets для draft и некоторые truncation heuristics; нет общего size budget для CKB artifacts. | CONFIRMED partial; HYPOTHESIS |
| Index/storage growth budget (DB/vector/wiki bytes) | Контроль диска/индекса при CKB build. | Не найдено budget enforcement; health не сообщает размеры. | UNKNOWN/HYPOTHESIS (gap) |

## 5) Как фиксировать PARTIAL/FAILED при исчерпании бюджета

### Что уже есть

- **Harness capability status model:** `ok/partial/insufficient_evidence/conflict/failed` (`backend/app/harnesses/contracts.py:31-39`). **CONFIRMED**.
- **Harness runtime:** adapter/capability exceptions превращаются в `CapabilityResult(status=FAILED, ...)` с warnings/uncertainties; provenance validation failure также помечает FAILED и не коммитит state update как успешный результат (`backend/app/harnesses/runtime.py:133-177`). **CONFIRMED**.
- **Pipeline aggregation:** stage errors fail-safe в warnings/NEEDS_REVIEW; hard fails/gates дают `FAIL`; partial/warn дает `NEEDS_REVIEW` (`backend/app/harnesses/pipeline.py:79-462`, especially `_stage`, gates, final status). **CONFIRMED**.
- **Job-level failure:** timeout/exception при генерации помечает job FAILED и пишет error (`backend/app/services/job_recovery.py:184-190`, `backend/app/services/jobs.py:69-99`). **CONFIRMED**.
- **Ingest retry/failure:** при ошибке планируется retry до `max_attempts`, иначе job fails (`backend/app/services/case_evidence_ingestion.py:1111-1124`). **CONFIRMED**.
- **Document limit:** превышение лимита — явная ошибка `DocumentLimitExceededError` (fail-closed) (`backend/app/services/document_limit.py:22-41`). **CONFIRMED**.

### Рекомендация для CKB budget exhaustion (без выдумывания текущего поведения)

- При **мягком превышении бюджета** (часть данных обработана, но не всё): фиксировать `PARTIAL`/`needs_review` с machine-readable reason (`budget_exhausted`, какой бюджет, лимит, фактическое значение, stage). **HYPOTHESIS**.
- При **жестком превышении бюджета** (нельзя безопасно продолжать/нет минимально достаточного результата): фиксировать `FAILED` (или gate `fail`) с тем же reason и без promotion в "supported/verified". **HYPOTHESIS**.
- Всегда сохранять прогресс/артефакты до остановки (checkpoint) и последний успешный stage; это согласуется с существующим job recovery/checkpoint подходом, но CKB-специфичный контракт нужно добавить. **HYPOTHESIS**.

## 6) Что можно измерить на CPU-only и что требует GPU

| Измерение | CPU-only | Требует GPU/RTX 3050 | Статус |
|---|---|---|---|
| Build/query/verification wall-clock latency (end-to-end и по стадиям) | Да | Нет (GPU не обязателен для самого замера) | CONFIRMED/HYPOTHESIS |
| LLM call count, retries, errors, finish_reason | Да | Нет | CONFIRMED (частично уже есть) |
| Token usage (prompt/completion/eval counts) от провайдера | Да | Нет | CONFIRMED |
| Token pre-count через tokenizer/budget planner | Да, если tokenizer доступен локально | Нет | CONFIRMED |
| CPU utilization / process RSS / system RAM | Да | Нет | HYPOTHESIS (инструмент нужно добавить) |
| DB size (SQLite file / Postgres DB size) | Да | Нет | HYPOTHESIS |
| Corpus/wiki/index size (docs/pages/chunks/vector files) | Да | Нет | HYPOTHESIS |
| Реальная latency/throughput на целевой LLM inference под RTX 3050 | Можно частично на CPU, но нерепрезентативно | Да, для целевых цифр RTX 3050 | CONFIRMED by project context + HYPOTHESIS |
| GPU VRAM/SM utilization/power/temp во время inference | Нет | Да (NVML/nvidia-smi) | HYPOTHESIS |
| OCR/embedding throughput на GPU (если GPU backend включен) | CPU-only вариант возможен, но это другой режим | Да, для GPU-режима | HYPOTHESIS/UNKNOWN (зависит от фактического runtime) |

## 7) Пробелы и рекомендации для benchmark

### Подтвержденные пробелы

- **Run manifest не подключен:** `build_manifest()/write_manifest()` есть, но не используются в сервисах/API (`backend/app/harnesses/run_manifest.py:156-214`, `rg` по backend/app). **CONFIRMED**.
- **Нет единого persisted latency/token ledger для run/case/stage:** latency/tokens есть в LLM response и частично в harness trace, но нет агрегированного хранилища/схемы отчета. **CONFIRMED**.
- **Harness trace по умолчанию in-memory:** `HarnessRuntime` использует `InMemoryStateStore` по умолчанию (`backend/app/harnesses/runtime.py:40-46`). **CONFIRMED**.
- **Нет CPU/RAM/GPU sampling:** в коде нет сбора RSS/VRAM/utilization. **CONFIRMED**.
- **Нет budget enforcement для wall-clock/call-count/per-run token/output size/DB growth:** есть только точечные лимиты (timeouts, retries, doc limit, context chars, max_tokens). **CONFIRMED**.
- **CKB-specific benchmarks/датасеты не подтверждены в repo:** evaluation audit фиксирует отсутствие CKB gold/runner в текущем дереве (`docs/evaluation/CKB_EVALUATION_AUDIT.md:1-120`, `288-325`). **CONFIRMED**.

### Рекомендации (минимум для benchmark harness)

1. **Единый run record (manifest + metrics):** при каждом benchmark run писать manifest (уже есть код) + metrics JSON с run_id/case_id/profile/model_revision/config hash. **HYPOTHESIS**.
2. **Stage timers:** фиксировать `build_ingest`, `build_index`, `query_retrieval`, `query_llm`, `verification`, `total` с `started_at/finished_at/duration_ms/status`. **HYPOTHESIS**.
3. **Resource sampler:** периодический sampling CPU/RAM (+ GPU при наличии) с привязкой к run_id/stage. **HYPOTHESIS**.
4. **Budget contract:** явные бюджеты и fail-closed причины: `max_docs/pages/batch/resolver_iterations/llm_calls/wall_clock_ms/input_tokens/output_tokens/artifact_bytes`. **HYPOTHESIS**.
5. **Статусы:** `OK/PARTIAL/FAILED` (или mapping на текущие harness/job statuses) + `budget_exhausted` reason codes. **HYPOTHESIS**.
6. **CPU-only baseline first:** собрать baseline на CPU-only (latency/tokens/call counts/DB size) и отдельно GPU pass на RTX 3050 для throughput/VRAM. **HYPOTHESIS**.

## Риски

- **Смешение режимов mock/real дает нерепрезентативные метрики.** Mock providers/optional components могут проходить health, но не отражают реальную LLM latency/tokens. (CONFIRMED контекст: `health_service` MOCK states; config mock defaults.)
- **Нет per-run token/call aggregation:** легко недосчитать стоимость и сравнивать прогоны некорректно. (CONFIRMED gap.)
- **In-memory traces/jobs ограничены:** после рестарта/eviction теряется операционный контекст производительности. (CONFIRMED: in-memory registry/store.)
- **Таймауты есть, но wall-clock budget pipeline отсутствует:** долгие прогоны могут быть "медленно зелеными" без формального budget fail. (CONFIRMED.)
- **CKB-specific limits (resolver iterations, index growth, artifact size) не формализованы:** риск неконтролируемого роста времени/памяти/диска. (HYPOTHESIS.)

## UNKNOWN / что проверить при следующем проходе (без полного pytest)

- Фактическое место, где должны сохраняться CKB build/query/verification run records (DB table vs artifacts dir) — текущего CKB pipeline в коде не видно. **UNKNOWN**.
- Реальные размеры DB/wiki/index на репрезентативном кейсе (нужен замер на данных). **UNKNOWN**.
- Есть ли enforcement для `cloud_budget_rub`/storage quotas в runtime path. **UNKNOWN**.
- GPU-метрики на RTX 3050 (VRAM, utilization, latency under load) — требуют запуска на целевой машине. **UNKNOWN**.

## Команды / результаты (read-only)

- `Get-ChildItem -Path D:\courtdraft-ai-t1079\backend\app\harnesses -Recurse -File ...` — перечислены файлы harness (budgets/runtime/router/adapters/pipeline/evaluation/run_manifest и др.). Результат: OK.
- `Get-ChildItem ... backend/app/services`, `backend/app/audit` — перечислены сервисы и audit. Результат: OK.
- `Get-Content -Raw ...` для: `harnesses/budgets.py`, `runtime.py`, `router.py`, `adapters/base.py`, `adapters/ollama.py`, `run_manifest.py`, `contracts.py`, `pipeline.py`, `evaluation.py`, `services/jobs.py`, `services/job_state.py`, `services/job_recovery.py`, `services/document_limit.py`, `services/case_evidence_ingestion.py` (по grep), `services/health_service.py`, `services/draft_service.py` (частично), `llm/base.py`, `llm/ollama_provider.py`, `llm/openai_provider.py`, `llm/run_metrics.py`, `llm/generation_metrics.py`, `config.py`, `audit/chain.py`, `scripts/probe_section.py`, `scripts/health.ps1`, `docs/GENERATION_BUDGET_REPORT.md`, `docs/DRAFT_GENERATION_BENCHMARK.md` (начало), `docs/evaluation/CKB_EVALUATION_AUDIT.md` (начало). Результат: OK.
- `rg -n "..."` по config/services/llm/harness usage (`HarnessPipeline/run_manifest/build_manifest/write_manifest/num_ctx/timeout/max_tokens/budget/prompt_tokens/latency_ms`). Результат: OK; подтвердил отсутствие вызовов `build_manifest/write_manifest` вне `run_manifest.py`.
- Полный `pytest` **не запускался** (по ограничению задачи).

## Изменённые файлы

- `docs/audit/CKB_PERFORMANCE_BUDGET_AUDIT.md` (новый отчёт аудита).
