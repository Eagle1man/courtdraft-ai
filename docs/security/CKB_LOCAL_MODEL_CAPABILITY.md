# CKB: Local model/runtime capability (read-only)

Дата: 2026-12-06  
Область: `backend/app/llm/*`, `backend/app/model_routing/*`, `backend/app/config.py`, `.env.example`, `scripts/health.ps1`, `scripts/probe_section.py` (+ смежный embedding runtime для offline-контекста).  
Ограничение: только анализ, без изменений кода, без git/сети, без полного pytest.

## Статус фактов

- `CONFIRMED` — подтверждено кодом/конфигом в этом репозитории.
- `HYPOTHESIS` — вероятный вывод по коду, но не проверенный запуском на целевой машине.
- `UNKNOWN` — нельзя подтвердить статически/в рамках read-only без запуска.

## 1) Реально реализованные локальные провайдеры

| Компонент | Реализация | Доказательство | Статус |
|---|---|---|---|
| LLM provider `mock` | Детерминированная заглушка, всегда доступна, помечает ответ `is_mock=True` | `backend/app/llm/mock.py:44-116`, `backend/app/llm/base.py:82-95` | CONFIRMED |
| LLM provider `ollama` | Локальный HTTP-клиент Ollama `/api/chat`, `/api/tags` | `backend/app/llm/ollama_provider.py:42-205` | CONFIRMED |
| LLM provider `openai` | OpenAI-compatible HTTP `/chat/completions` (ZvenoAI/DeepSeek по умолчанию в конфиге), не локальный по смыслу | `backend/app/llm/openai_provider.py:48-152`, `backend/app/llm/openai_provider.py:200-249`, `backend/app/config.py:178-210` | CONFIRMED |
| "openai-local" как отдельный провайдер | Не реализован; есть только `mock|ollama|openai` | `backend/app/config.py:23-28`, `backend/app/llm/__init__.py:39-88` | CONFIRMED |
| Embedding provider `mock` | Детерминированные векторы без модели | `backend/app/embeddings/mock.py` (класс `MockEmbeddingProvider`, см. строки 18-80) | CONFIRMED |
| Embedding provider `local` | Локальные эмбеддинги через Ollama-совместимый HTTP endpoint; при недоступности возможен hash-fallback при `EMBEDDINGS_OPTIONAL=true` | `backend/app/embeddings/__init__.py:28-78`, `backend/app/embeddings/local.py:35-95` | CONFIRMED |

Фабрика LLM (`build_llm_provider`) выбирает провайдер только по настройкам и не делает прямых вызовов модели в агентах: `ollama` создаётся только при `LLM_PROVIDER=ollama` и `OLLAMA_ENABLED=true`, иначе возвращается mock; `openai` создаётся только при `ALLOW_CLOUD_LLM=true` и наличии `OPENAI_API_KEY`, иначе fallback в mock с warning (`backend/app/llm/__init__.py:23-88`).

## 2) Модели и параметры по умолчанию

### LLM (config defaults)

- `LLM_PROVIDER=mock`, `APP_ENV=development`, `OLLAMA_ENABLED=false` (`backend/app/config.py:113`, `150-156`, `.env.example:23-24`, `54-59`).
- Ollama: `base_url=http://host.docker.internal:11434` (кодовый default), `model=qwen2.5:1.5b`, `timeout=120s`, `num_ctx=8192`, `temperature=0.0`, `top_k=1`, `top_p=1.0`, `repeat_penalty=1.0` (`backend/app/config.py:155-176`).
- `.env.example` для runtime показывает `OLLAMA_BASE_URL=http://127.0.0.1:11434`, `OLLAMA_MODEL=qwen3.5:4b` (`.env.example:59-79`) — это шаблон, не runtime-факт текущей машины.
- OpenAI-compatible defaults: `base_url=https://api.zveno.ai/v1`, `model=deepseek/deepseek-v4-flash-0731`, `timeout=120`, `max_tokens=700`, `temperature=0.1`, `retries=2`, `transport_retries=-1` (наследует retries), `empty_retry_budget=1`, `reasoning_effort=none`, `model_auto=true`, `model_filter=deepseek` (`backend/app/config.py:185-210`).
- Cloud gate/budget: `ALLOW_CLOUD_LLM=false`, `CLOUD_BUDGET_RUB=0.0` в config default (`backend/app/config.py:185`, `438`); `.env.example` задаёт пример `CLOUD_BUDGET_RUB=10` (`.env.example:70`, `106-108`).

### Маршрутизация/роли

- Модельные маршруты задач (TaskKind): `section_draft`, `section_retry`, `facts_extraction` (`backend/app/model_routing/registry.py:35-38`).
- Разрешение модели: env `MODEL_ROUTE_<TASK>` > `model_route_*` из settings > `facts_model` для extraction > `ollama_model` (`backend/app/model_routing/registry.py:49-71`, config поля `backend/app/config.py:228-247`).
- Отдельный quota-router для сильной/слабой модели существует как настройки (`model_routing_enabled/strong_model/weak_model/strong_model_quota`) (`backend/app/config.py:212-220`), но фактическая логика применения в LLM-слое здесь не подтверждалась (за пределами этого read-only среза). `UNKNOWN` по месту применения в пайплайне.

### Embeddings/runtime

- Embedding defaults: `EMBEDDING_PROVIDER=mock`, `EMBEDDING_DIM=1024`, `EMBEDDING_MODEL=bge-m3`, `EMBEDDINGS_OPTIONAL=true` (`backend/app/config.py:150-303`, `.env.example:55-155`).

## 3) Structured output / JSON schema / repair / finish_reason / token limits

### Ollama (`backend/app/llm/ollama_provider.py`)

- JSON schema: если `request.json_schema` — непустой dict, передаётся в `payload["format"]` (native Ollama structured format). Если schema некорректна/пустая, fallback на `"json"`. Если `json_mode=true`, тоже `"json"` (`75-95`, `147-150`).
- Structured output enforcement: опирается на Ollama `format`; дополнительной локальной JSON-schema валидации в провайдере нет. `generate_json()` парсит JSON из текста и при ошибке пытается извлечь fenced ` ```json ... ``` `; при неуспехе возвращает `default/{}` (не бросает) (`217-253`).
- Repair: есть сетевой/форматный fallback при HTTP ошибке для schema-format (повтор с `format="json"`) (`163-183`). Семантического repair ответа нет.
- Reasoning: `think` управляется `request.reasoning` (по умолчанию False) (`131-146`). Маркеры `<think>...</think>` очищаются из текста (`20-39`, `200`).
- Finish reason: берётся из `done_reason` Ollama (`214`).
- Token/контекст лимиты: `num_ctx` задаётся опцией; `max_tokens` запроса маппится в `num_predict`; `keep_alive="30m"` (`97-129`). `temperature/top_k/top_p/repeat_penalty` конфигурируемы; при `temperature>0` top_k принудительно 0 (`97-117`).

### OpenAI-compatible (`backend/app/llm/openai_provider.py`)

- JSON schema: native JSON-schema параметр не используется. При `json_schema` провайдер добавляет system message "Верни только валидный JSON..." и включает `response_format={"type":"json_object"}`; `json_mode` тоже включает `json_object` (`160-199`).
- Repair/retry: есть retry для временных HTTP/transport ошибок (`RETRYABLE_STATUS`, `transport_retries`, backoff) (`36`, `200-248`). Есть отдельный budget повторов для пустого ответа после length (`empty_retry_budget`, повтор с удвоенным `max_tokens` до `EMPTY_RETRY_CAP=2000`, принудительно `reasoning_effort="none"`) (`343-374`).
- JSON parse: `generate_json()` включает `json_mode`, при parse ошибке пытается fenced JSON; при `LLMPrivacyError` пробрасывает, при других `LLMError` возвращает default (`385-410`, `445-454`).
- Finish reason: берётся из `choices[0].finish_reason` (`250-266`, `382`).
- Token/контекст лимиты: используется `max(request.max_tokens or _max_tokens, _max_tokens)` как нижняя граница (не позволяет задать меньше configured floor через request) (`322-329`); пустой length-ответ может поднять лимит до 2000 (`343-356`).
- Reasoning: передаётся `reasoning_effort`; если `request.reasoning is False` — принудительно `"none"` (`193-198`).

### Общий контракт/метрики

- Контракт ответа содержит `text/usage/model/provider/is_mock/latency_ms/finish_reason` (`backend/app/llm/base.py:82-95`).
- Классификация завершения: `EMPTY_OUTPUT`, `OUTPUT_TRUNCATED` (`length|max_tokens|max_output_tokens`), `GENERATION_ERROR`, `GENERATED` (`backend/app/llm/generation_status.py:13-61`).
- `output_budget.py` даёт task-based бюджеты/`resolve_max_tokens` (`FACT_EXTRACTION..DRAFT_FULL`) (`backend/app/llm/output_budget.py:16-124`), но прямое подключение к провайдерам в этом срезе не видно — `HYPOTHESIS`, что применяется выше по пайплайну.

## 4) Ограничения контекста/памяти/CPU/GPU и offline-режим

- Контекст по умолчанию ограничен `OLLAMA_NUM_CTX=8192` (комментарий: компромисс под RTX 3050/KV-cache) (`backend/app/config.py:159-176`, `.env.example:71-79`).
- `context_budget.py` предоставляет расчёт доступного input-бюджета (`context_window - reserved_output - safety_margin`) и детерминированный отбор фрагментов; токены оцениваются эвристически `ceil(len/3)` если tokenizer не передан (`backend/app/llm/context_budget.py:10-134`). Это оценка, не точный токенизатор модели.
- Preflight (`python -m app.llm.preflight`) проверяет: режим/provider, `OLLAMA_ENABLED`, доступность Ollama `/api/tags`, наличие модели, память/VRAM (через `nvidia-smi`), опциональный probe-запрос (`backend/app/llm/preflight.py:89-452`). 
- Памятная проверка: FAIL только если модель не влезает в общую память/VRAM с запасом; если влезает в RAM но tight — WARN; VRAM учитывается (`backend/app/llm/preflight.py:327-406`).
- Probe делает реальный короткий generate к Ollama (`max_tokens=32`, `reasoning=False`) и считает пустой ответ ошибкой (`backend/app/llm/preflight.py:177-206`, `420-430`).
- Offline: для Ollama путь локальный при локальном `base_url` (по умолчанию localhost в `.env.example`; в коде default host.docker.internal). Для OpenAI внешний endpoint по умолчанию и сетевой вызов; блокируется без `ALLOW_CLOUD_LLM=true` или без ключа (`backend/app/llm/__init__.py:55-75`, `backend/app/config.py:185-210`). 
- `health.ps1` сам по себе не проверяет модельную сеть напрямую; он читает `/api/health` backend и показывает режим из `.env` (`scripts/health.ps1:30-108`).

## 5) Реализуемость CKB task types текущим runtime

Оценка основана на интерфейсе провайдеров/конфига, без запуска моделей (качество не измерялось).

| CKB task type | Реализуемость текущим runtime | Основание | Статус |
|---|---|---|---|
| `extract` / facts extraction | Технически реализуемо (LLM JSON + schema/prompting) | Есть `generate_json()`, JSON mode/schema path, task route `FACTS_EXTRACTION`, config flags `facts_*`/`answer_contract_enabled` | CONFIRMED (интерфейс) / HYPOTHESIS (качество) |
| `gaps` | Частично реализуемо как LLM/логическая задача; выделенного runtime-контракта в `llm/*` нет | Нет отдельного task kind; можно только через общий generate/generate_json | HYPOTHESIS |
| `verify` | Частично реализуемо | Есть verification-related конфиги/метрики (`claim_support_rate`, source integrity в run_metrics) и generation statuses; но LLM-провайдер только транспорт, не верификатор | HYPOTHESIS |
| `classify` | Реализуемо как LLM-задача | `LLMRole.CLASSIFICATION` существует; провайдер принимает role/structured output | CONFIRMED (интерфейс) |
| `relations` | Частично реализуемо | Нет специального runtime/task route; возможно через JSON schema/prompting | HYPOTHESIS |
| `conflict` | Частично реализуемо | Нет выделенного контракта в llm/model_routing; только общий LLM вызов | HYPOTHESIS |
| `summary` / generation | Реализуемо | `LLMRole.GENERATION`, draft routes/budgets/status metrics присутствуют | CONFIRMED (интерфейс) |

Ограничение: для локального CPU-only режима реальная выполнимость больших/строгих JSON-задач зависит от выбранной Ollama-модели и ресурсов (`UNKNOWN` без прогона на целевой машине).

## 6) Как измерять токены/латентность/стоимость локально

- На уровне одного LLM-ответа: `LLMResponse.usage.prompt_tokens/completion_tokens/total_tokens`, `latency_ms`, `finish_reason`, `model/provider/is_mock` (`backend/app/llm/base.py:73-95`).
- Ollama: токены берутся из `prompt_eval_count`/`eval_count` ответа Ollama; latency измеряется стеночным временем вокруг запроса (`backend/app/llm/ollama_provider.py:97-215`).
- OpenAI-compatible: usage берётся из `response.usage`; latency стеночная; стоимость считается локально по ценам модели (`_cost`, `spent_rub`, budget gate) (`backend/app/llm/openai_provider.py:268-342`, `375-383`).
- Для OpenAI есть локальный price router/cache по `/v1/models` (`backend/app/llm/model_router.py:47-200`); это влияет на расчёт стоимости, но требует сетевого доступа к провайдеру.
- Для прогонов генерации: `run_metrics.py` пишет JSON-артефакт с агрегированными метриками (без текстов документов) атомарно (`backend/app/llm/run_metrics.py:121-182`); `generation_metrics.py` считает rates/n-a (`backend/app/llm/generation_metrics.py:119-205`).
- `probe_section.py` печатает latency/tokens/finish_reason/причину отказа для одного сырого section-запроса (`scripts/probe_section.py:110-131`) — практичный локальный диагностический инструмент.

## 7) Сетевые зависимости и как доказать отсутствие внешних вызовов

### Потенциальные сетевые зависимости (по коду)

- Ollama provider: HTTP POST/GET к `base_url` (`/api/chat`, `/api/tags`) (`backend/app/llm/ollama_provider.py:151-205`). Локальность зависит от `OLLAMA_BASE_URL`.
- OpenAI provider: HTTP POST `/chat/completions`, GET `/models` к `base_url` (`backend/app/llm/openai_provider.py:209-243`, `413-443`).
- OpenAI model router: `urllib.request.urlopen` к `{base_url}/models` для цен/моделей (`backend/app/llm/model_router.py:146-166`).
- Preflight: GET `{ollama_base_url}/api/tags` и probe generate (значит тоже Ollama HTTP) (`backend/app/llm/preflight.py:89-206`).
- Embedding local provider: HTTP к Ollama base URL (см. `backend/app/embeddings/local.py`, `backend/app/embeddings/__init__.py:37-47`).

### Что блокирует/уменьшает внешние вызовы

- OpenAI облако блокируется по умолчанию: `allow_cloud_llm=False` => фабрика возвращает mock вместо OpenAI (`backend/app/llm/__init__.py:55-63`, `backend/app/config.py:185`).
- Нет ключа => OpenAI mock fallback (`backend/app/llm/__init__.py:64-69`).
- Для чисто локального контура нужно `LLM_PROVIDER=ollama|mock`, `OLLAMA_BASE_URL` на localhost/локальный хост, не включать OpenAI (`.env.example:54-86`).
- `health.ps1` не делает внешних LLM-вызовов сам, только локальный HTTP к backend `/api/health` (`scripts/health.ps1:30-64`).

### Как доказать отсутствие внешних вызовов (практика, без выполнения здесь)

1. Конфигурационный аудит: зафиксировать `LLM_PROVIDER!=openai` или `ALLOW_CLOUD_LLM=false`, пустой `OPENAI_API_KEY`, `OLLAMA_BASE_URL=http://127.0.0.1:11434` (`backend/app/config.py`, `.env`/env).
2. Кодовый контроль: убедиться, что фабрика берёт mock/ollama ветку (`backend/app/llm/__init__.py`).
3. Сетевой мониторинг на машине прогона (вне этого read-only): фильтр по процессу python/ollama на внешние адреса; ожидание только loopback/локальный порт 11434.
4. Логи/трассы HTTP-клиента: отсутствие запросов к `api.zveno.ai`/внешним base_url; для OpenAI кода они были бы на `/chat/completions` и `/models`.
5. Негативный контроль: с `ALLOW_CLOUD_LLM=false` и `LLM_PROVIDER=openai` провайдер должен деградировать в mock (по коду), что исключает внешние LLM-запросы.

`UNKNOWN`: фактический сетевой профиль не подтверждён захватом трафика в этой сессии (сеть/запуск не выполнялись).

## Риски / пробелы

- **R1 (конфиг-дрейф):** default `OLLAMA_BASE_URL` в коде (`host.docker.internal`) отличается от `.env.example` (`127.0.0.1`) — риск неверного адреса в разных средах (`backend/app/config.py:156`, `.env.example:61`).
- **R2 (ложная «локальность»):** `openai` provider формально есть в том же интерфейсе и по умолчанию указывает на внешний URL; защита есть (`ALLOW_CLOUD_LLM`/key), но конфиг-ошибка может привести к попытке внешнего вызова (`backend/app/config.py:185-191`, `backend/app/llm/__init__.py:55-75`).
- **R3 (лимит токенов OpenAI floor):** OpenAI provider принудительно поднимает `max_tokens` до `self._max_tokens` (`backend/app/openai_provider.py:322-329`), что может неожиданно увеличить стоимость/латентность.
- **R4 (JSON schema не нативна для OpenAI):** schema передаётся текстом в system message + `json_object`, а не строгой schema-валидацией API (`backend/app/llm/openai_provider.py:166-199`) — риск невалидной структуры.
- **R5 (Ollama schema fallback):** при ошибке schema-format есть fallback на `json` (`backend/app/llm/ollama_provider.py:170-183`) — выше шанс структурного дрейфа.
- **R6 (observability ограничена):** нет явного локального учёта стоимости для Ollama (только tokens/latency), а для OpenAI стоимость оценочная по прайсу/usage (`backend/app/llm/openai_provider.py:299-342`).
- **R7 (качество CKB-задач UNKNOWN):** реализуемость `gaps/relations/conflict/verify` как CKB task types на текущей 4B/1.5B локальной модели не подтверждена прогонами.

## UNKNOWN / что не подтверждено

- Фактически установленные модели Ollama на машине и их доступность (`ollama list`/`/api/tags` не вызывались).
- Реальная latency/tokens на целевом CPU-only 8GB и RTX 3050 для CKB задач.
- Качество structured JSON для конкретных CKB схем (extract/relations/conflict/verify) на текущей модели.
- Реальный сетевой egress (без захвата трафика/запуска).
- Применение `output_budget.py` и model quota routing (`strong/weak_model_quota`) в конечном pipeline (в этом срезе подтверждён только интерфейс/конфиг).

## Изученные файлы

- `backend/app/config.py`
- `backend/app/llm/__init__.py`
- `backend/app/llm/base.py`
- `backend/app/llm/mock.py`
- `backend/app/llm/ollama_provider.py`
- `backend/app/llm/openai_provider.py`
- `backend/app/llm/model_router.py`
- `backend/app/llm/context_budget.py`
- `backend/app/llm/output_budget.py`
- `backend/app/llm/preflight.py`
- `backend/app/llm/generation_metrics.py`
- `backend/app/llm/run_metrics.py`
- `backend/app/llm/generation_status.py`
- `backend/app/model_routing/registry.py`
- `backend/app/embeddings/__init__.py`
- `backend/app/embeddings/base.py`
- `backend/app/embeddings/local.py`
- `backend/app/embeddings/mock.py`
- `.env.example`
- `scripts/health.ps1`
- `scripts/probe_section.py`

## Команды / результаты (только инспекция)

- `Get-ChildItem -Path D:\courtdraft-ai-t1079\backend\app\llm -Recurse -File` — получен список файлов LLM-слоя (включая кэш `__pycache__`).
- `Get-ChildItem -Path D:\courtdraft-ai-t1079\backend\app\model_routing -Recurse -File` — получен список файлов model_routing.
- `Get-ChildItem -Path D:\courtdraft-ai-t1079\scripts -File` — получен список скриптов.
- Чтение файлов через `read`/`python -c ... Path(...).read_text(...)` (PowerShell `Get-Content` давал mojibake; использован UTF-8 read). 
- Тесты/pytest/линтеры/сеть: **не запускались** (по ограничению задачи).
