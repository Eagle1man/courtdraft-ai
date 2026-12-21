# LLM и провайдеры

## Что существует

### 1. Интерфейс и типы (`backend/app/llm/base.py`)
- `LLMRole(StrEnum)`: `EXTRACTION`, `CLASSIFICATION`, `REASONING`, `GENERATION` (`base.py:19-30`).
- `LLMMessage(BaseModel)`: `role`, `content` (`base.py:33-37`).
- `LLMRequest(BaseModel)`: `messages`, `role`, `temperature`, `max_tokens`, `json_mode`, `json_schema`, `reasoning`, `stop`, `metadata` (`base.py:40-70`).
- `LLMUsage(BaseModel)`: `prompt_tokens`, `completion_tokens`, `total_tokens` property (`base.py:73-81`).
- `LLMResponse(BaseModel)`: `text`, `usage`, `model`, `provider`, `is_mock`, `latency_ms`, `finish_reason` (`base.py:84-95`).
- Исключения: `LLMError(RuntimeError)` (`base.py:98-104`), `LLMPrivacyError(LLMError)` (`base.py:107-108`).
- Протокол `LLMProvider(Protocol, runtime_checkable)`: `name`, `async generate(request)`, `async generate_json(request, *, default=None)`, `async health()` (`base.py:111-139`). Контракт: бизнес-логика работает через интерфейс, не знает реализацию.

### 2. Реализации провайдеров (`backend/app/llm/`)

#### Mock (`backend/app/llm/mock.py`)
- Класс `MockLLMProvider`, `name = "mock"` (`mock.py:44-58`).
- Детерминированный: стабильный хэш `_stable_hash` на SHA-256 (`mock.py:38-42`), оценка токенов `_estimate_tokens` (`mock.py:29-36`).
- `generate()` возвращает `LLMResponse(is_mock=True, model="mock-llm-v0")`, поддерживает искусственную задержку `latency_ms` (`mock.py:59-85`).
- `generate_json()` пытается разобрать JSON/угадывает форму по подсказкам в промпте, fallback на `default` (`mock.py:87-108`).
- `health()` всегда `True` (`mock.py:110-112`).

#### Ollama (`backend/app/llm/ollama_provider.py`)
- Класс `OllamaProvider`, `name = "ollama"` (`ollama_provider.py:38-47`).
- Транспорт: `httpx.AsyncClient`, прямой HTTP к Ollama API, пакет `ollama` не импортируется (`ollama_provider.py:15,39-44,128-139`).
- Endpoint: `POST {base_url}/api/chat`, `stream=False` (`ollama_provider.py:126-132`).
- Параметры: `base_url`, `model`, `timeout_sec=120`, `num_ctx=8192`, `temperature=0.0`, `top_k=1`, `top_p=1.0`, `repeat_penalty=1.0` (`ollama_provider.py:48-67`).
- В запросе: `options.keep_alive="30m"`, `think` выключен по умолчанию (`request.reasoning` управляет), `format="json"` или `format=json_schema` при structured output (`ollama_provider.py:79-125`).
- Timeout/retry: таймаут через `httpx.AsyncClient(timeout=self._timeout)`; при `TimeoutException/HTTPStatusError/HTTPError` бросает `LLMError` (`ollama_provider.py:128-138`). **Встроенных retry нет**.
- `generate_json()` ставит `json_mode=True`, при `LLMError` возвращает `default`, парсит JSON из текста/```json``` блока (`ollama_provider.py:156-184`).
- `health()` делает `GET /api/tags`, проверяет наличие модели по точному имени или базовому имени без тега (`ollama_provider.py:186-201`).
- Очистка reasoning marks: `_clean_reasoning_marks()` удаляет `<think>...</think>` (`ollama_provider.py:22-35`).

#### OpenAI-compatible (`backend/app/llm/openai_provider.py`)
- Класс `OpenAIProvider`, `name = "openai"` (`openai_provider.py:49-52`).
- OpenAI-совместимый `/chat/completions`; предназначен для ZvenoAI/DeepSeek Flash (docstring `openai_provider.py:1-18`).
- Параметры: `base_url`, `api_key`, `model`, `model_auto`, `model_filter`, `expected_out_tokens`, `timeout_sec`, `max_tokens`, `temperature`, `retries`, `retry_delay`, `reasoning_effort`, `price_in/out/cache`, `price_ttl_sec`, `budget_rub`, `transport_retries`, `empty_retry_budget`, `transport` (`openai_provider.py:53-109`).
- Автовыбор модели: `ModelRouter` из `app.llm.model_router` (`openai_provider.py:31,103-109,123-144`), выбирает самую дешёвую модель по оценке входа/выхода.
- HTTP: `httpx.AsyncClient`, `POST {base_url}/chat/completions` (`openai_provider.py:148-152,209-230`).
- Retry: `RETRYABLE_STATUS={408,425,429,500,502,503,504}`, транспортные повторы `transport_retries` с backoff `retry_delay*(attempt+1)` (`openai_provider.py:36,214-248`). Отдельный бюджет на пустой ответ при `finish_reason=="length"`: `empty_retry_budget`, удвоение `max_tokens` до `EMPTY_RETRY_CAP=2000`, принудительный `reasoning_effort="none"` (`openai_provider.py:343-367`).
- Budget/token accounting: считает стоимость `_cost()` по `ModelPrice`; `_check_budget()` до вызова; накапливает `_spent_rub` по фактическому `usage` из ответа API; свойства `spent_rub`, `budget_rub` (`openai_provider.py:280-336,354-362`). Учёт в памяти экземпляра, не персистентный.
- Privacy guard: `assert_external_safe` из `app.masking` на исходящие сообщения/payload и на ответ модели; при нарушении `LLMPrivacyError` (`openai_provider.py:32,203-208,316-319,338-341,363-366`).
- `generate_json()` включает `json_mode`, парсит JSON/fenced block; при `LLMError` возвращает `default`, `LLMPrivacyError` пробрасывает (`openai_provider.py:385-410`).
- `health()`: `GET /models`, проверяет наличие конкретной модели или flash-модели по фильтру (`openai_provider.py:412-442`).

### 3. Фабрика/выбор провайдера (`backend/app/llm/__init__.py`)
- `build_llm_provider(settings=None, *, model=None) -> LLMProvider` (`__init__.py:21-92`).
- `LLM_PROVIDER=ollama` + `OLLAMA_ENABLED=false` => возвращает `MockLLMProvider()` (degraded, не падение) (`__init__.py:36-39`).
- `LLM_PROVIDER=openai`: требует `ALLOW_CLOUD_LLM=true` и `OPENAI_API_KEY`; иначе warning + `MockLLMProvider()` (`__init__.py:51-64`).
- Иначе `MockLLMProvider()` (`__init__.py:92`).
- `get_llm_provider()` — singleton с `@lru_cache(maxsize=1)`; `reset_llm_provider_cache()` сбрасывает кэш (`__init__.py:95-103`).

### 4. Preflight (`backend/app/llm/preflight.py`)
- `run_preflight(settings, *, fetch_tags=None, memory=system_memory_gb, gpu=gpu_memory_gb, probe=None) -> PreflightReport` (`preflight.py:230-431`).
- Проверки: `provider`, `ollama_enabled`, `ollama` (связь/HTTP статус), `model` в реестре `/api/tags`, `memory` (RAM/VRAM через `nvidia-smi`), `embeddings` warning при `EMBEDDING_PROVIDER=local`, опциональный `answer` probe (`preflight.py:242-429`).
- `gpu_memory_gb()` вызывает `nvidia-smi --query-gpu=memory.total,memory.free` (`preflight.py:96-134`).
- `system_memory_gb()` — Windows `GlobalMemoryStatusEx` / POSIX `sysconf` (`preflight.py:137-174`).
- `default_probe()` делает реальный короткий запрос через `OllamaProvider.generate()` (`preflight.py:177-206`).
- CLI: `python -m app.llm.preflight`, флаг `--probe` (`preflight.py:434-452`).

### 5. Model routing / cache / quota (`backend/app/model_routing/`)

#### Registry маршрутов задач (`model_routing/registry.py`)
- `TaskKind(StrEnum)`: `SECTION_DRAFT`, `SECTION_RETRY`, `FACTS_EXTRACTION` (`registry.py:26-38`).
- `resolve_route(task, settings) -> ModelRoute`: приоритет `MODEL_ROUTE_<TASK>` env > `model_route_<task>` в settings > `facts_model` для `FACTS_EXTRACTION` > `settings.ollama_model` (`registry.py:49-70`).
- `routes_snapshot()` для диагностики (`registry.py:73-82`).

#### Квота сильной/слабой модели (`model_routing/quota.py`)
- `ModelRouter` (имя совпадает по смыслу с роутером, но другой класс/модуль) назначает модель на дело по квоте (`quota.py:47-135`).
- Использует `AuditRepository`, пишет `model.assigned.strong/weak`, держит `_ASSIGN_LOCK = asyncio.Lock()`; читает существующее назначение из аудита (`quota.py:27-135`).
- Это маршрутизация модели по кейсу/квоте, не LLM provider abstraction.

#### Кэш ответов (`model_routing/cache.py`)
- `ResponseCache`: in-memory LRU + optional SQLite persistence (`cache.py:45-248`).
- Ключ: SHA-256 по задаче/provider/model/role/temperature/max_tokens/json_mode/reasoning/stop/messages; `metadata` не входит (`cache.py:96-120`).
- `generate(provider, request, task)` возвращает кэшированный `LLMResponse.model_copy(deep=True)` или вызывает `provider.generate()` и сохраняет копию (`cache.py:190-220`).
- Статистика: hits/misses/hit_ratio/hit_avg_ms/miss_avg_ms/entries (`cache.py:229-238`).
- Singleton по `(ttl,max_entries,path)` через `get_response_cache(settings)`, `reset_response_cache()` (`cache.py:251-278`).

### 6. LLM router выбора модели OpenAI (`backend/app/llm/model_router.py`)
- `ModelRouter` (другой класс, другой модуль, чем `model_routing/quota.py`) загружает `/models`, фильтрует DeepSeek Flash, выбирает минимальную стоимость по `tokens_in/tokens_out` (`llm/model_router.py:48-200`).
- Кэш цен с TTL, `threading.Lock`, сетевые ошибки не роняют сервис; fallback на конфигные цены (`llm/model_router.py:63-108,120-147`).
- Использует `urllib.request`, не httpx (`llm/model_router.py:25,147-162`).

### 7. Passport AI LLM client (`backend/app/passport_ai/llmclient.py`)
- Отдельный протокол `LLMClient(Protocol)`: `name`, `async generate_json(system, user)` (`llmclient.py:18-26`). Не тот же интерфейс, что `app.llm.base.LLMProvider`.
- `FakeLLM` — безопасный default, возвращает заранее заданный JSON (`llmclient.py:45-55`).
- `OpenAICompat` — прямой `httpx.AsyncClient.post` на `{base_url}/chat/completions`, `response_format=json_object`, таймаут по умолчанию 120s, проверка `assert_external_safe` на вход/выход (`llmclient.py:58-107`).
- `HostAdapter` оборачивает существующий `app.llm` provider: строит `LLMRequest`, вызывает `await asyncio.to_thread(self.provider.generate, request)` (`llmclient.py:110-134`).
- `make_llm(mode=None)` выбирает режим по `PASSPORT_LLM_MODE`/аргументу: `mock/fake` -> `FakeLLM`; `auto/host` -> `HostAdapter(build_llm_provider(get_settings()))`; иначе OpenAICompat по `PASSPORT_LLM_BASE_URL/OPENAI_BASE_URL`; fallback `FakeLLM` (`llmclient.py:137-164`).

### 8. Конфигурация (`backend/app/config.py`, `.env.example`)
- `LLMProviderName`: `mock|ollama|openai` (`config.py:23-29`). Default: `llm_provider=MOCK` (`config.py:151`).
- Ollama defaults: `ollama_enabled=False`, `ollama_base_url="http://host.docker.internal:11434"`, `ollama_model="qwen2.5:1.5b"`, `ollama_timeout_sec=120`, `ollama_num_ctx=8192`, `ollama_temperature=0.0`, `ollama_top_k=1`, `ollama_top_p=1.0`, `ollama_repeat_penalty=1.0` (`config.py:155-176`).
- OpenAI defaults: `allow_cloud_llm=False`, `openai_base_url="https://api.zveno.ai/v1"`, `openai_api_key=""`, `openai_model="deepseek/deepseek-v4-flash-0731"`, `openai_model_auto=True`, `openai_model_filter="deepseek"`, `openai_timeout_sec=120`, `openai_max_tokens=700`, `openai_temperature=0.1`, `openai_retries=2`, `openai_transport_retries=-1`, `openai_empty_retry_budget=1`, `openai_retry_delay=0.6`, `openai_reasoning_effort="none"`, цены/TTL, `cloud_budget_rub=0.0` (`config.py:178-210,417`).
- Routing/cache: `model_routing_enabled`, `strong_model`, `weak_model`, `strong_model_quota`, `model_route_*`, `response_cache_*` (`config.py:212-289`).
- `.env.example`: `LLM_PROVIDER=mock`, `OLLAMA_ENABLED=false`, `OLLAMA_BASE_URL=http://127.0.0.1:11434`, `OLLAMA_MODEL=qwen3.5:4b`, `ALLOW_CLOUD_LLM=false`, `OPENAI_*` заполнены заглушками/без ключа, `CLOUD_BUDGET_RUB=10` (`.env.example:54-108,132-136`).

### 9. Hardware/model recommendation (`backend/app/models/hardware.py`)
- `HardwareProfile`: `ram_gb`, `cpu_cores`, `disk_free_gb`, `gpu_name`, `vram_gb`, `has_internet` (`models/hardware.py:13-20`).
- `Recommendation`: `fast_model`, `quality_model`, `api_model`, `notes` (`models/hardware.py:23-28`).
- `recommend(profile)` — эвристические рекомендации моделей по RAM/VRAM/disk/internet; константы `qwen2.5:1.5b/7b/14b/32b`, `auto:deepseek-flash` (`models/hardware.py:31-109`).
- Это рекомендация выбора модели, не runtime hardware preflight и не детекция железа.

## Чего нет

- **TeacherProvider/Teacher Orchestrator из ТЗ distillation (раздел 3, PHASE 2)**: в коде нет `TeacherProvider` интерфейса distillation, batch generation orchestrator, метаданных teacher job, data policy enforcement для Teacher. Искал в `backend/app/llm`, `backend/app/model_routing`, `backend/app/passport_ai`, по ключевым именам в `backend/app` — прямых реализаций Teacher distillation не найдено.
- **Training Hardware Preflight по ТЗ 7.4**: нет проверки CUDA/версии CUDA/совместимости библиотек/размера обучаемых весов/ожидаемой нагрузки обучения. Есть только `app.llm.preflight` (Ollama/model/RAM/VRAM/probe) и `app.models.hardware.recommend` (эвристика).
- **Единый token/budget accounting слой**: сквозного учёта токенов/стоимости по всем провайдерам нет. У `OpenAIProvider` есть `_spent_rub`/budget в памяти экземпляра; у `OllamaProvider` и `MockLLMProvider` только `LLMUsage` в ответе, без накопления бюджета.
- **Batch API для LLM**: в `LLMProvider` нет batch-метода; `OpenAIProvider`/`OllamaProvider` выполняют одиночные запросы. В `model_routing/cache.py` batch тоже нет.
- **Streaming**: `OllamaProvider` явно отправляет `"stream": False` (`ollama_provider.py:103`); интерфейс `LLMProvider.generate` возвращает полный `LLMResponse`, streaming-метода нет. `OpenAIProvider` тоже не реализует streaming.
- **Общий retry/backoff в базовом интерфейсе**: retry реализован внутри `OpenAIProvider`; `OllamaProvider` retry не делает.
- **Отдельный пакет `backend/app/hardware/`**: не найден (`glob backend/app/hardware/**/*`, `ls backend/app/hardware` — отсутствие). Есть `backend/app/models/hardware.py`.

## Фактическая модель и режим

- Режим по умолчанию в коде: `LLM_PROVIDER=mock`, `EMBEDDING_PROVIDER=mock`, `OLLAMA_ENABLED=false` (`config.py:151-156`).
- Модель Ollama по умолчанию в коде: `qwen2.5:1.5b`, base URL `http://host.docker.internal:11434` (`config.py:156-157`).
- Модель Ollama в `.env.example`: `qwen3.5:4b`, `OLLAMA_BASE_URL=http://127.0.0.1:11434`, `LLM_PROVIDER=mock`, `OLLAMA_ENABLED=false` (`.env.example:54,62`).
- OpenAI в коде по умолчанию: `allow_cloud_llm=False`, модель `deepseek/deepseek-v4-flash-0731`, auto-select включён, budget `cloud_budget_rub=0.0` (`config.py:185-210,417`). В `.env.example` `ALLOW_CLOUD_LLM=false`, `OPENAI_MODEL=deepseek/deepseek-v4-flash-0731`, `CLOUD_BUDGET_RUB=10` (`.env.example:70,86,108`).
- Фабрика блокирует облако без `ALLOW_CLOUD_LLM=true` и без `OPENAI_API_KEY`, возвращая MOCK с warning (`llm/__init__.py:51-64`).

## Точки интеграции для Teacher

- **Основная точка абстракции**: `app.llm.base.LLMProvider` + `LLMRequest/LLMResponse/LLMMessage/LLMRole` (`llm/base.py`). Teacher-провайдер distillation можно реализовать как ещё один provider, но текущий контракт ориентирован на `generate/generate_json/health`, без batch/cost-estimate/metadata API, которые описаны в ТЗ 3.2.
- **Фабрика**: `app.llm.build_llm_provider`/`get_llm_provider` (`llm/__init__.py`) — централизованный выбор provider; сейчас знает только `mock/ollama/openai`. Для Teacher нужен явный расширяемый путь (конфиг + фабрика), иначе придётся нарушать текущую схему.
- **Конфигурация**: `app.config.Settings` содержит LLM/Ollama/OpenAI/routing/cache/budget поля (`config.py:151-289,417`). Под Teacher по ТЗ 3.3/3.4 нужны отдельные `distillation.teacher.*`, `generation.*`, `budget.*`, `teacher_data_policy.*` — их в Settings нет.
- **Response cache/task routing**: `model_routing.cache.ResponseCache.generate()` принимает любой `LLMProvider` (`model_routing/cache.py:190-220`); `model_routing.registry.resolve_route()` даёт task->model mapping (`model_routing/registry.py:49-82`). Это возможные точки повторного использования, но они завязаны на текущие task kinds и модельные поля Ollama.
- **Passport AI**: имеет собственный `LLMClient` протокол и `make_llm()` (`passport_ai/llmclient.py`). Интеграция Teacher сюда потребует отдельного адаптера или унификации контрактов.

## Риски

- **Два разных LLM контракта**: `app.llm.base.LLMProvider` (async generate/generate_json) и `app.passport_ai.llmclient.LLMClient` (async generate_json(system,user)). `HostAdapter` вызывает `await asyncio.to_thread(self.provider.generate, request)` (`passport_ai/llmclient.py:133-134`), но `LLMProvider.generate` в текущих реализациях async — есть риск некорректного вызова/возврата coroutine object. Требует проверочного запуска перед использованием.
- **Имя `ModelRouter` дублируется**: `app.llm.model_router.ModelRouter` (выбор дешёвой OpenAI модели) и `app.model_routing.quota.ModelRouter` (квота strong/weak по делу). Это повышает риск неправильного импорта/интеграции.
- **Облачная политика реализована только в фабрике OpenAI ветки**: `build_llm_provider` запрещает облако без `ALLOW_CLOUD_LLM` и ключа (`llm/__init__.py:51-64`), но `passport_ai.llmclient.OpenAICompat` может быть создан напрямую по env (`PASSPORT_LLM_BASE_URL/OPENAI_*`) через `make_llm()` (`passport_ai/llmclient.py:157-164`) — нужен аудит фактических путей использования перед включением Teacher/external API.
- **Budget не персистентный и не глобальный**: `OpenAIProvider._spent_rub` хранится в экземпляре (`openai_provider.py:89-90,280-284`); при нескольких экземплярах/процессах лимит не общий. Для distillation budget control по ТЗ 3.3 этого недостаточно.
- **Нет batch/retry/cost-estimate контракта для Teacher**: ТЗ 3.2 требует `estimate_cost/get_model_metadata`, 3.3/PHASE 2 — batch generation, retries, budget control; текущий `LLMProvider` этого не предоставляет.
- **Preflight не покрывает training hardware preflight из ТЗ 7.4**: текущий preflight проверяет Ollama/RAM/VRAM/ответ модели (`llm/preflight.py`), но не CUDA version, совместимость библиотек, trainable weights, training load.

## НЕ ПРОВЕРЕНО

- Фактическое runtime-использование `passport_ai.llmclient.HostAdapter` с async `LLMProvider` (читал код, но не запускал тесты/сценарий).
- Наличие других LLM-клиентов вне `backend/app/llm`, `backend/app/model_routing`, `backend/app/passport_ai` (проверял целевые каталоги задачи и точечные поиски; полный обход всего репозитория на все возможные вызовы LLM не делал).
- Реальное поведение OpenAI-compatible endpoint ZvenoAI/DeepSeek в текущем окружении (ключи/сеть не проверялись; политика репозитория и задача запрещают внешние вызовы).
- Соответствие `.env` на машине значениям `.env.example`/defaults (файл `.env` не читал, он может содержать секреты; использовал только `.env.example` и `config.py`).
- Наличие/состояние `docs/distillation/audit/` до записи (каталог создавался записью отчёта).
