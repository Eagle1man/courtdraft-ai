# V15 Degraded Mode Audit (embeddings / LLM)

Дата: 2026-05-20 (read-only аудит, код не менялся)

## Контекст / требование

`AGENTS.md:62-63`:
> Система обязана стартовать при отсутствии модели эмбеддингов, сообщая: `Embedding provider unavailable. System is running in degraded/mock mode.`

Дополнительно: `AGENTS.md:56-58` — переключение режимов только через `.env`, агент работает через `LLMProvider` / `EmbeddingProvider`, прямой вызов `ollama`/`httpx` к модели в агенте запрещён. `AGENTS.md:225-235` — DoD: `/api/health` не хуже DEGRADED по необязательным.

Ограничение аудита: только чтение/grep + один короткий прогон `pytest tests/test_api_health.py tests/test_embeddings.py -q` (50 passed). Приложение на реальных моделях не поднималось, полный pytest не запускался.

## 1) Фактическая реализация (старт / провайдер / health)

| Аспект | Реализация (file:line) | Наблюдение |
|---|---|---|
| Выбор embedding-провайдера | `backend/app/embeddings/__init__.py:22-41` (`build_embedding_provider`) | По `settings.embedding_provider` создаётся `MockEmbeddingProvider` (`mock`) или `LocalEmbeddingProvider` (`local`); для `local` только конструируется объект, сетевых вызовов/исключений нет. Неизвестное значение фактически не обрабатывается отдельно (возврат mock, `:41`). |
| Дефолты конфига | `backend/app/config.py:308-313` | `embedding_provider=EmbeddingProviderName.MOCK` (`:309`), `embedding_model="bge-m3"` (`:311`), `embeddings_optional=True` (`:313`). Для LLM: `llm_provider=MOCK` (`:174`), `ollama_enabled=False` (`:178`). |
| Старт приложения | `backend/app/main.py:133-259` (`lifespan`) | При старте: `ensure_dirs`, `check_local_only`, попытка подключения БД (`db.connect`), `ensure_schema`, проверка drift, recovery jobs. Проверки/инициализации embedding-провайдера при старте **нет**. Исключение embedding-провайдера старт не блокирует. |
| Логирование статуса провайдеров на старте | `backend/app/main.py:250-257` | Логируется только `env/llm/embeddings` из настроек (`cfg.llm_provider.value`, `cfg.embedding_provider.value`) и сообщение о MOCK-режиме при `not cfg.is_real_mode`. Сообщение `Embedding provider unavailable...` при старте **не логируется**. |
| Health-проверка embeddings | `backend/app/services/health_service.py:147-174` (`_check_embeddings`) | Создаёт провайдер через `build_embedding_provider(cfg)` (`:149`), для mock возвращает `MOCK` (`:151-157`). Для non-mock вызывает `await provider.health()` (`:159`); при успехе — `OK` (`:160-166`). При неуспехе: `state = NOT_REQUIRED if cfg.embeddings_optional else UNAVAILABLE` (`:167`), `detail=f"{cfg.embedding_model} недоступна; degraded/mock mode"` (`:171`), `required=not cfg.embeddings_optional` (`:172`). |
| Агрегация общего статуса health | `backend/app/services/health_service.py:316-327` | `DEGRADED` ставится только если есть `UNAVAILABLE` с `required=True` (`:316-323`). `ERROR` — при `state==ERROR` (`:320-321`). Иначе `OK` (`:325`). |
| Runtime-смысл LocalEmbeddingProvider | `backend/app/embeddings/local.py:57-173` | Статус по умолчанию `UNAVAILABLE` (`:77`). `health()` помечает READY/UNAVAILABLE по `/api/tags` Ollama (`:118-145`). `embed()` при ошибке помечает UNAVAILABLE и бросает `EmbeddingsUnavailableError(... "Система стартует в degraded/mock mode." ...)` (`:147-190`). Лог точной фразы AGENTS пишет только при переходе READY->UNAVAILABLE в `_mark()` (`:165-173`). |
| Fallback-провайдер | `backend/app/embeddings/local.py:193-229` (`HashEmbeddingProvider`) | Детерминированный hash-fallback, `status=UNAVAILABLE`, `health()=False` (`:206-217`). Используется только `get_healthy_embedding_provider()` (`__init__.py:49-74`), который в коде приложения не вызывается (grep: определение только в `embeddings/__init__.py:49`). |

## 2) Сигнал деградации (лог / health / UI/API)

| Канал | Что видно | file:line | Вердикт |
|---|---|---|---|
| Лог при старте | Только `llm=... embeddings=...` и info о MOCK-режиме; нет проверки embeddings и нет сообщения `Embedding provider unavailable...` | `backend/app/main.py:250-257` | **Не виден** (для недоступных local embeddings на старте). |
| Лог в runtime (LocalEmbeddingProvider) | Точная строка логируется warning-ом только при переходе состояния `READY -> UNAVAILABLE` внутри `_mark()` | `backend/app/embeddings/local.py:165-173` | **Условно виден** (только после перехода; не на старте; не при первом уже-недоступном состоянии). |
| Лог в runtime (get_healthy_embedding_provider) | Логирует точную строку и возвращает `HashEmbeddingProvider` при `embeddings_optional=true` | `backend/app/embeddings/__init__.py:64-69` | **Мёртвый путь**: функция не используется в `backend/app` (кроме определения). |
| `/api/health` | Для non-mock недоступного провайдера компонент `Embeddings` = `NOT_REQUIRED` при дефолте `embeddings_optional=true`; detail содержит `"...; degraded/mock mode"`; required=false | `backend/app/services/health_service.py:147-174` | **Частично виден**: текст в detail есть, но общий статус обычно остаётся `OK` (см. агрегацию `:316-327`), а не `DEGRADED`. |
| `/api/health` при `embeddings_optional=false` | Компонент `Embeddings` = `UNAVAILABLE`, required=true => общий статус `DEGRADED` | `backend/app/services/health_service.py:167-174`, `:316-327` | **Виден как DEGRADED** (но только при явной строгой настройке). |
| `/api/info` | Отдаёт `embedding_provider` = имя провайдера из настроек (`mock`/`local`) | `backend/app/services/health_service.py:344-363`, `backend/app/api/routes/system.py:57-61` | **Не показывает деградацию** (только конфиг-имя, не фактическую доступность). |
| UI / ответы API по поиску/цитатам | Индексация ловит ошибку embeddings, пишет warning в результат ingestion (`warnings`) и логирует `warning`; vector search при unavailable embeddings возвращает пусто / `dense.method=unavailable` | `backend/app/ingestion/pipeline.py:346-358`, `:387-392`; `backend/app/services/section_retrieval.py:136-154`, `:384-395` | **Нет явного пользовательского признака "degraded/mock mode"** в API контрактах поиска/черновика; деградация проявляется как отсутствие индекса/пустой dense retrieval/предупреждения ingestion. |

## 3) Fallback: нет ли молчаливой подмены реальных эмбеддингов

| Сценарий | Факт (file:line) | Риск молчаливой подмены |
|---|---|---|
| `build_embedding_provider(local)` | Возвращает реальный `LocalEmbeddingProvider` | **Нет подмены на mock/hash**. |
| `get_embedding_provider()` используется в ingestion/worker/retrieval | `backend/app/ingestion/pipeline.py:24,78,408`; `backend/app/services/case_evidence_worker.py:23,79`; `backend/app/services/case_evidence_ingestion.py:31,318,486`; `backend/app/services/section_retrieval.py:132-155` | Используется реальный провайдер (или mock по конфигу), не hash-fallback. |
| Ошибка embed в ingestion | Исключение ловится, добавляется warning `"Эмбеддинги не построены..."`, возвращается `indexed=0` | **Не молчаливо** для вызывающего ingest (warning в результате), но **нет точной AGENTS-фразы** и нет глобального health-сигнала в этом пути. |
| Local embed unavailable | Бросает `EmbeddingsUnavailableError` и помечает статус UNAVAILABLE | Явная ошибка в месте вызова; не silent mock. |
| Dense retrieval при unavailable provider | Возвращает `[]` / `dense.method="unavailable"` | Деградация тихая для пользователя API (без AGENTS-фразы/флага в ответе), но это не подмена на mock-векторы. |
| `get_healthy_embedding_provider()` | При optional+unavailable логирует точную фразу и возвращает `HashEmbeddingProvider` | Был бы явный fallback, но путь не подключён. |

## 4) Тесты на сценарий деградации embeddings

Наблюдение по grep (`backend/tests`): есть тесты на unavailable-ветки (retrieval/indexing/embeddings unit), но **нет** теста на требование AGENTS «старт без эмбеддингов -> health DEGRADED, сообщение присутствует».

| Существующий тест | Что покрывает | file:line | Пробел относительно требования |
|---|---|---|---|
| `test_missing_postgres_is_degraded_not_error` | Health при недоступной БД допускает `DEGRADED/OK` | `backend/tests/test_api_health.py:109-112` | Не про embeddings и не проверяет сообщение. |
| `test_llm_is_mock_in_development` / `test_info_reports_mock_mode` | MOCK по умолчанию | `backend/tests/test_api_health.py:96-107,114-119` | Не проверяет local embeddings unavailable. |
| `test_starts_unavailable` / `test_health_false_when_service_down` / `test_status_unavailable` | `LocalEmbeddingProvider`/`HashEmbeddingProvider` состояние | `backend/tests/test_embeddings.py:80-89,161-166` | Unit-level, нет `/api/health`, нет старта app, нет проверки текста AGENTS. |
| `test_dense_retrieval_unavailable_provider_degrades_without_exception` | Dense retrieval деградирует без исключения | `backend/tests/test_section_retrieval.py:349-382` | Проверяет retrieval-контракт, не health/startup/сообщение. |

Нужный минимальный тест (без написания кода сейчас):
- `backend/tests/test_api_health.py`: новый async-тест, например `test_unavailable_local_embeddings_report_degraded_and_message`.
- Setup: `create_app(Settings(_env_file=None, app_env=AppEnv.DEVELOPMENT, llm_provider=LLMProviderName.MOCK, embedding_provider=EmbeddingProviderName.LOCAL, embeddings_optional=False, ollama_enabled=False))` (или аналог с `embeddings_optional=True`, если продуктово решим, что это тоже должно быть DEGRADED — но тогда тест должен зафиксировать выбранный контракт).
- Monkeypatch: `app.services.health_service.build_embedding_provider` (или провайдер) вернуть объект, чей `health()` -> `False`, `name='local'`, `dimension=...`.
- Assert: `GET /api/health` => `status == "DEGRADED"` (или ожидаемый статус по контракту), в компоненте `Embeddings` есть `state`, `required` по сценарию, и `detail`/`warnings` содержит `Embedding provider unavailable. System is running in degraded/mock mode.` (точная фраза из AGENTS) либо эквивалентный явный сигнал; отдельно проверить, что приложение стартовало (ответ 200 от health).
- Опционально второй тест: при `embeddings_optional=True` зафиксировать, должен ли общий статус быть `DEGRADED` или `OK` + явный warning (сейчас будет `OK`/NOT_REQUIRED — это нужно осознанно утвердить).

## 5) Контракт `/api/health`

| Контракт | Факт (file:line) | Соответствие |
|---|---|---|
| Статусы | `HealthResponse.status`: `"OK | DEGRADED | ERROR"` | `backend/app/schemas/health.py:35-47` | Есть 3 статуса. |
| Состояния компонентов | `ComponentState`: `OK/MOCK/NOT REQUIRED/UNAVAILABLE/ERROR` | `backend/app/schemas/health.py:18-25` | Детализировано сверх OK/DEGRADED/FAIL. |
| Обязательные/необязательные | У компонентов есть `required: bool` (`ComponentHealth.required`) | `backend/app/schemas/health.py:28-33` | Да. |
| Агрегация | `ERROR` при любой ERROR; `DEGRADED` при required+UNAVAILABLE; иначе `OK` | `backend/app/services/health_service.py:316-327` | Соответствует идее «не хуже DEGRADED по необязательным» для UNAVAILABLE+required. |
| Embeddings optional | При unavailable: `NOT_REQUIRED` если optional, иначе `UNAVAILABLE`; detail содержит `degraded/mock mode` | `backend/app/services/health_service.py:167-174` | Контракт реализован, но default optional=true ослабляет видимость (общий статус может быть OK). |
| DB | Недоступная БД -> `UNAVAILABLE`, required=True | `backend/app/services/health_service.py:236-265` | DB считается обязательной. |
| LLM/Ollama | Зависит от provider/mode; mock -> `MOCK required=false`; Ollama unavailable в runtime -> `UNAVAILABLE required=true` | `backend/app/services/health_service.py:66-145` | Есть разделение required/not required. |
| Readiness endpoint | `/api/ready` возвращает 503 при `ERROR` или schema drift | `backend/app/api/routes/system.py:64-89` | Отдельный readiness есть. |

## 6) LLM-провайдер: fallback / cloud

| Аспект | Факт (file:line) | Риск |
|---|---|---|
| Выбор провайдера | `build_llm_provider()` поддерживает `ollama`, `openai`, иначе mock | `backend/app/llm/__init__.py:24-111` | Явная фабрика. |
| Ollama выбран, но `ollama_enabled=false` | Возвращает `MockLLMProvider()` без лога | `backend/app/llm/__init__.py:47-49` | **Молчаливый fallback в mock** (хотя класс конфигурации неконсистентен). |
| OpenAI выбран, но `allow_cloud_llm=false` | Лог warning + возврат mock | `backend/app/llm/__init__.py:66-73` | Не silent; cloud запрещён по умолчанию. |
| OpenAI выбран, но нет ключа | Лог warning + возврат mock | `backend/app/llm/__init__.py:74-79` | Не silent; fallback в mock. |
| Cloud guard в конфиге | `allow_cloud_llm: bool = False` + комментарий о local-only/default-off | `backend/app/config.py:217-225` | Cloud не включается молча. |
| Health для LLM | mock -> `MOCK`; openai/ollama unavailable -> `UNAVAILABLE`/`MOCK` в зависимости от required | `backend/app/services/health_service.py:66-129` | Сигнал есть, но зависит от режима. |
| Прямой cloud fallback на другой провайдер | Не обнаружен; OpenAI только при явном `LLM_PROVIDER=openai` и флаге | `backend/app/llm/__init__.py:66-109` | Признаков скрытого cloud-fallback нет. |

## Итоговая оценка

| Требование | Вердикт | Комментарий |
|---|---|---|
| Стартует при отсутствии модели эмбеддингов | **Соответствует (по коду/архитектуре)** | Конструктор local embeddings и startup не делают обязательный embedding health-check; фабрика не падает (`embeddings/__init__.py:22-41`, `main.py:133-259`). |
| Сообщает точной фразой `Embedding provider unavailable. System is running in degraded/mock mode.` | **Частично** | Точная фраза есть в коде (`embeddings/__init__.py:66-68`, `embeddings/local.py:170`) и близкий текст в health detail (`health_service.py:171`), но она не гарантированно логируется при старте/первом обнаружении unavailable; путь с логом в `get_healthy_embedding_provider()` не используется. |
| Сигнал виден в health/UI | **Частично** | В `/api/health` detail компонента содержит `degraded/mock mode` (`health_service.py:171`), но при дефолте `embeddings_optional=true` компонент становится `NOT_REQUIRED` и общий статус остаётся `OK` (`:167-174`, `:316-327`). В `/api/info` и пользовательских API нет явного флага деградации. |
| Нет молчаливой подмены реальных эмбеддингов mock-эмбеддингами | **В основном соответствует** | Реальный local провайдер не заменяется на mock/hash в рабочих путях; ошибки дают warning/исключение/пустой dense retrieval (`ingestion/pipeline.py:346-358`, `section_retrieval.py:136-154`). Hash fallback существует, но подключён только к неиспользуемой функции (`embeddings/__init__.py:49-74`). |
| Тест на «старт без эмбеддингов -> health DEGRADED, сообщение присутствует» | **Не соответствует (пробел)** | Прямого теста нет; есть только косвенные unit/интеграционные тесты. |

Общий вердикт: **частично соответствует**.

## Минимальные шаги до соответствия (без реализации в этом аудите)

1. **Сделать сигнал детерминированным при старте/первой проверке** (`backend/app/main.py` или `backend/app/services/health_service.py` / `backend/app/embeddings/local.py`): при `embedding_provider=local` выполнять явный health-check на старте или при первом health-сборе и логировать точную фразу AGENTS один раз, когда провайдер unavailable.
2. **Уточнить/зафиксировать health-контракт для default-конфига** (`backend/app/services/health_service.py`, `backend/app/config.py`, тесты): решить, должен ли недоступный local embeddings при `embeddings_optional=true` давать общий `DEGRADED` (а не `OK` + `NOT_REQUIRED`) или оставаться необязательным; затем привести `state/required/status` и UI/`/api/info` к одному явному сигналу.
3. **Добавить тест контракта** (`backend/tests/test_api_health.py`): сценарий «local embeddings unavailable -> приложение отвечает, health показывает согласованный degraded-сигнал, присутствует точная фраза/явный warning». Дополнительно можно покрыть, что путь fallback не подменяет local на mock молча (`backend/tests/test_embeddings.py`).

## Решение по общему health.status (2026-12-10)

- При `embedding_provider=local`, недоступной модели эмбеддингов и `embeddings_optional=true` приложение стартует; на старте пишется warning `Embedding provider unavailable. System is running in degraded/mock mode.`.
- В `/api/health` компонент `Embeddings` отображается как `UNAVAILABLE` с `required=false` и detail, содержащим тот же текст degraded/mock mode. Это делает деградацию явно видимой без скрытого fallback на mock/hash.
- Общий `health.status` **намеренно не меняется** только из-за недоступности опционального компонента embeddings (остаётся `OK`, если остальные обязательные компоненты в порядке). Текущее правило агрегации в `health_service.py` (`DEGRADED` только для `UNAVAILABLE` + `required=true`) сохраняется.
- Изменение семантики (например, переводить общий статус в `DEGRADED` при optional embeddings) потребует отдельного решения владельца и отдельного обновления контрактов/тестов.
