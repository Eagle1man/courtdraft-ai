# EGRESS_GAP_REPORT (local-only follow-up)

Дата: 2026-12-05 (локальная read-only сессия).  
Область: сетевые/внешние точки, fail-closed блокировки, gaps strict local-only.  
Ограничения: код/конфиги/тесты не менялись; создан только этот файл; без git и без сети.

## Источники (факты)

- Предыдущий аудит: `docs/audit/LOCAL_ONLY_AUDIT.md`.
- FAV/egress: `backend/app/fav/egress.py`, `backend/app/fav/startup.py`, `backend/app/fav/privacy.py`, `backend/app/fav/__init__.py` (есть), `backend/app/fav/audit.py` — **не найдено** (подтверждено LOCAL_ONLY_AUDIT и отсутствием в `backend/app/fav/`).
- LLM/embeddings/RAG: `backend/app/llm/__init__.py`, `backend/app/llm/openai_provider.py`, `backend/app/llm/ollama_provider.py`, `backend/app/llm/model_router.py`, `backend/app/llm/preflight.py`, `backend/app/embeddings/base.py`, `backend/app/embeddings/local.py`, `backend/app/embeddings/__init__.py`, `backend/app/rag/store.py`.
- Конфиг/вход: `backend/app/config.py`, `.env.example`, `backend/app/main.py`.
- Доп. сетевые точки (обнаружены поиском по `httpx/urllib/QdrantClient`): `backend/app/corpus/official.py`, `backend/app/ingestion/llm_guard.py`, `backend/app/rerank/provider.py`, `backend/app/harnesses/adapters/ollama.py`, `backend/app/passport_ai/llmclient.py`.
- Сервисы из запроса: `backend/app/services/legal_sources.py`, `backend/app/services/legal_corpus.py`, `backend/app/services/court_practice.py` — сетевых вызовов **не найдено** (локальные файлы/SQLite/JSON/BM25).
- ТЗ: `docs/Итог-ТЗ-и-график-CourtDraft-AI.docx` присутствует, но docx не читается текстом в этой сессии; разделы 17/22/26 использованы через ссылки/цитаты в `docs/audit/LOCAL_ONLY_AUDIT.md` и через код/конфиг (прямое чтение разделов ТЗ — ограничение отчёта).

## 1. Полный список сетевых/внешних точек

| # | Точка (путь) | URL/адрес | Режим/протокол | Флаг/условие включения | Кто вызывает / когда |
|---|---|---|---|---|---|
| 1 | `backend/app/llm/openai_provider.py` (`_one_call`, `_client`) | `{openai_base_url}/chat/completions` (дефолт `https://api.zveno.ai/v1`, `config.py`) | Исходящий HTTPS POST (httpx) | `LLM_PROVIDER=openai` + `ALLOW_CLOUD_LLM=true` + `OPENAI_API_KEY` непустой (`llm/__init__.py`); startup блокирует `llm_provider=openai` (`fav/startup.py`) | `OpenAIProvider.generate()` при генерации; payload проверяется `assert_external_safe(...)` до отправки и ответ тоже проверяется; бюджет `cloud_budget_rub`/`_check_budget`. |
| 2 | `backend/app/llm/openai_provider.py` (`health`) | `{openai_base_url}/models` | Исходящий HTTPS GET (httpx) | Те же условия, что #1 (провайдер создан) | `OpenAIProvider.health()`. |
| 3 | `backend/app/llm/model_router.py` (`_request_models`, `candidates`, `pick`) | `{base_url}/models` (base_url передаётся из OpenAIProvider, дефолт OpenAI base) | Исходящий HTTP(S) GET через `urllib.request.urlopen` | Когда создан OpenAIProvider с `model_auto=true` и вызывается выбор модели (`OpenAIProvider._choose_model()` -> `ModelRouter.pick/candidates`) | При `generate()`/`health()` логике выбора модели; ошибки сети ловятся, используется fallback (`logger.warning`), но сам запрос уже attempted. |
| 4 | `backend/app/llm/ollama_provider.py` (`generate`) | `{ollama_base_url}/api/chat` (дефолт `http://host.docker.internal:11434` в config) | Исходящий HTTP POST (httpx) | `LLM_PROVIDER=ollama` и `OLLAMA_ENABLED=true` (`llm/__init__.py`); startup проверяет локальность URL только при `ollama_enabled=true` | Генерация/JSON-генерация через Ollama. |
| 5 | `backend/app/llm/ollama_provider.py` (`health`) | `{ollama_base_url}/api/tags` | Исходящий HTTP GET (httpx) | Те же, что #4 | Проверка доступности модели. |
| 6 | `backend/app/llm/preflight.py` (`fetch_ollama_tags`, `default_probe` -> `OllamaProvider`) | `{ollama_base_url}/api/tags`, опционально `/api/chat` через `OllamaProvider` | Исходящий HTTP GET/POST (httpx) | Ручной запуск preflight (`python -m app.llm.preflight`, `run_preflight`); не часть `main.py` startup | Диагностика REAL-режима; probe только с `--probe`. Нет egress-проверки URL. |
| 7 | `backend/app/embeddings/local.py` (`_embed_batch`) | `{base_url}/api/embed` (base_url = `cfg.ollama_base_url`) | Исходящий HTTP POST (httpx) | `EMBEDDING_PROVIDER=local` (`embeddings/__init__.py`) при embed | Построение эмбеддингов. |
| 8 | `backend/app/embeddings/local.py` (`health`) | `{base_url}/api/tags` | Исходящий HTTP GET (httpx) | `EMBEDDING_PROVIDER=local` при health/get_healthy_embedding_provider | Проверка наличия модели эмбеддингов. |
| 9 | `backend/app/rag/store.py` (`VectorStore.from_settings`, QdrantClient) | `qdrant_url` (дефолт `http://localhost:6333`) при `QDRANT_MODE=server`; локальный путь при `local`; `:memory:` при `memory` | HTTP(S) к Qdrant server (qdrant-client) / локальный FS / память | `QDRANT_MODE=server` включает сетевой клиент; `local/memory` не сетевые | Любые операции store: ensure/upsert/search/delete/scroll/stats/health. |
| 10 | `backend/app/corpus/official.py` (`PortalClient.json`, `_http_get`, `fetch_codes`) | `http://actual.pravo.gov.ru:8000/api/ebpi/*` (константы `API`, `ALLOWED_HOST`) | Исходящий HTTP GET через `urllib.request.urlopen` | Вызов функций загрузки (`fetch_codes`/ручной сценарий). Прямых вызовов в `backend/app` **не найдено** (только определения) | Загрузка сведённых редакций кодексов с official portal; есть own host/path checks (`check_url`, redirect host check), лимит запросов, задержка. |
| 11 | `backend/app/ingestion/llm_guard.py` (`classify_text`) | `{base_url}/api/chat` (дефолт `http://127.0.0.1:11434`) | Исходящий HTTP POST (httpx) | Явный вызов классификатора (модуль/скрипт/эксперимент); в startup/main не подключён | Классификация инъекций локальной LLM через Ollama; нет egress-проверки. |
| 12 | `backend/app/rerank/provider.py` (`OllamaYesNoReranker._one/score`) | `{base_url}/api/generate` (base_url из `cfg.ollama_base_url`) | Исходящий HTTP POST (httpx) | `RERANK_ENABLED=true` и построен provider (`build_rerank_provider`) | Rerank кандидатов поиска; нет egress-проверки URL. |
| 13 | `backend/app/harnesses/adapters/ollama.py` (`_post_chat`, `_get`, `_post`, `probe_ollama_model_sync`, `measure_profile_budget_sync`) | `{base}/api/chat`, `{base}/api/tags`, `{base}/api/show` (дефолт `OLLAMA_BASE_URL` env или `http://127.0.0.1:11434`) | Исходящий HTTP POST/GET (httpx + urllib) | Использование harness adapter/probe/measurement; не wired в `main.py` startup | Вызовы модели/проб Ollama; нет egress-проверки URL. |
| 14 | `backend/app/passport_ai/llmclient.py` (`OpenAICompatAdapter._provider`) | `{base_url}` через создаваемый `OpenAIProvider` (в итоге `/chat/completions`, `/models`) | Исходящий HTTP(S) через OpenAIProvider/httpx/urllib (косвенно) | Использование passport_ai режима `host/openai/auto` и реально созданного OpenAIProvider; политика облака берётся из settings (`build_llm_provider`) | Прямых raw HTTP вызовов нет, но есть отдельная точка сборки облачного/ollama провайдера с внешним base_url. |
| 15 | `backend/app/main.py` (CORS middleware) | `allow_origins=cfg.cors_origin_list` (дефолт `http://localhost:3000`) | Не исходящий egress; входящий cross-origin доступ | Всегда при старте приложения | Расширяет поверхность доступа браузера; не проверяет local-only. |
| 16 | `backend/app/config.py` / `.env.example` (конфигурационные URL) | `ollama_base_url`, `openai_base_url`, `qdrant_url`, `cors_origins`, `OLLAMA_BASE_URL` env (harness) | Конфигурация потенциальных адресов | При чтении настроек/создании клиентов | Источник конфигурируемых внешних адресов. |

Не найдено: прямых сетевых вызовов в `backend/app/services/legal_sources.py`, `legal_corpus.py`, `court_practice.py`; прямых вызовов `corpus/official.py` внутри `backend/app`; использования `socket` для исходящих соединений (только `gethostname()` в `case_evidence_worker.py`).

## 2. Что уже блокируется fail-closed, а что нет

### Уже блокируется / ограничивается

- **Startup fail-closed (частично):** `backend/app/main.py` вызывает `check_local_only(cfg)` до БД/схемы. `backend/app/fav/startup.py` запрещает `llm_provider` не из `{mock, ollama}` и `embedding_provider` не из `{mock, local}` -> при `openai` старт падает `LocalOnlyViolation`.
- **Ollama URL на старте (условно):** при `ollama_enabled=true` `startup.check_local_only()` проверяет `ollama_base_url` через `fav.egress.assert_local_url()` (`fav/egress.py` fail-closed: схема http/https, без userinfo, host локальный/private/local-suffix).
- **OpenAI factory guard:** `llm/__init__.py` возвращает `MockLLMProvider` если `LLM_PROVIDER=openai` без `ALLOW_CLOUD_LLM=true` или без `OPENAI_API_KEY`; предупреждение в лог. Это не startup-fail-closed, а деградация в MOCK.
- **PII-gate перед облаком:** `OpenAIProvider.generate/_one_call` вызывает `assert_external_safe(...)` (и на вход, и на ответ); при PII/ошибке маскирования -> `LLMPrivacyError/MaskingError`.
- **Бюджет облака:** `OpenAIProvider` проверяет `cloud_budget_rub` перед вызовом (`_check_budget`).
- **Official corpus ограничен по хосту/пути:** `corpus/official.py` разрешает только `http/https`, host `actual.pravo.gov.ru`, path prefix `/api/ebpi/`, проверяет redirect host, лимитирует запросы/темп. Это fail-closed для "не тот URL", но **не local-only**.

### Не блокируется fail-closed (gaps)

- **QDRANT_URL / `QDRANT_MODE=server`:** `rag/store.py` создаёт `QdrantClient(url=cfg.qdrant_url, ...)` без `assert_local_url` и без startup-проверки. Внешний endpoint возможен при конфиг-ошибке.
- **Embedding local URL:** `embeddings/local.py` использует `cfg.ollama_base_url` без egress-проверки. `startup` проверяет `ollama_base_url` только если `ollama_enabled=true`; сценарий `ollama_enabled=false` + `EMBEDDING_PROVIDER=local` + внешний URL не блокируется на старте.
- **CORS origins:** `main.py` берёт `cfg.cors_origin_list` без проверки локальности. `.env.example`/`config.py` комментируют local-only, но enforcement отсутствует.
- **`corpus/official.py` (внешний официальный портал):** есть host allowlist на `actual.pravo.gov.ru`, но это внешний egress; не проходит через `fav.egress` и не блокируется local-only политикой. Если модуль будет вызван в strict local-only окружении, он попытается выйти в сеть.
- **`model_router` urllib:** использует `urllib.request.urlopen` напрямую, без egress guard, без общего HTTP wrapper, без привязки к local-only policy. Даже при наличии OpenAIProvider-контролей URL не валидируется.
- **Rerank / llm_guard / preflight / harness ollama adapter:** все принимают base_url и делают HTTP без `assert_local_url()`. По умолчанию локальные, но конфиг/параметр может увести наружу.
- **`openai_base_url` валидация отсутствует:** startup не проверяет URL OpenAI; он только запрещает provider `openai`. Это защищает текущий runtime, но не защищает будущие/внутренние call paths, если блокировка provider будет ослаблена.
- **Нет централизованного deny/allow на уровне HTTP клиентов:** `fav.egress` используется только в startup для Ollama URL; остальные httpx/urllib/qdrant клиенты не обёрнуты.

## 3. Gap-анализ (риск / минимальное исправление / тест)

| Gap | Риск | Минимальное исправление | Тест |
|---|---|---|---|
| Qdrant server URL не валидируется (`rag/store.py`, `config.qdrant_url`) | Утечка метаданных/векторов/текста payload в внешний Qdrant при `QDRANT_MODE=server` | В `startup.check_local_only()` при `qdrant_mode==server` вызывать `assert_local_url(settings.qdrant_url)`; дополнительно guard в `VectorStore.from_settings()` перед созданием клиента | Unit: `qdrant_mode=server + https://example.com` -> `LocalOnlyViolation`/`EgressDenied`; `http://localhost:6333` и `http://127.0.0.1:6333` -> OK. Integration: startup fails fast. |
| Local embeddings URL не валидируется при `ollama_enabled=false` (`embeddings/local.py`, `embeddings/__init__.py`, `startup.py`) | Embeddings уходят на внешний endpoint даже когда Ollama LLM выключен | В startup: если `embedding_provider==local`, проверять `settings.ollama_base_url` (или отдельный embedding base_url, если появится) всегда; в `LocalEmbeddingProvider` fail-closed перед первым запросом через `assert_local_base_url` | Unit: `ollama_enabled=false, embedding_provider=local, ollama_base_url=https://api.example.com` -> startup reject. Existing local cases unchanged. |
| CORS origins не валидируются (`main.py`, `config.py`) | Случайное разрешение внешнего origin ослабляет local-only поверхность доступа (не egress данных, но риск CSRF/браузерного доступа) | Валидировать каждый origin в startup: `http(s)://localhost/127.0.0.1/[::1]` (или явный allowlist local hosts); пустой/невалидный -> fail-closed в strict режиме | Unit: `CORS_ORIGINS=https://evil.example` -> reject; `http://localhost:3000,http://127.0.0.1:3000` -> OK. |
| `corpus/official.py` делает внешний HTTP к `actual.pravo.gov.ru` | Нарушение strict local-only при запуске импорта/обновления корпуса; неожиданный egress | Явный gate: требовать opt-in флаг (например `ALLOW_OFFICIAL_CORPUS_FETCH=false` по умолчанию) + проверка через egress policy/allowlist mode; в strict local-only режиме запрещать. Либо вынести в отдельный offline/maintenance скрипт с явным подтверждением | Unit: по умолчанию fetch запрещён; при разрешённом флаге разрешён только allowlisted host/path. Test on redirect to other host already exists conceptually; добавить regression. |
| `model_router` использует raw `urllib` без egress guard (`llm/model_router.py`) | Обход централизованной политики; возможный внешний запрос даже при будущих изменениях provider guards | Перед `_request_models` проверять `assert_local_base_url(self._base_url)` (или общий policy check); в strict local-only разрешать только local base_url. Для cloud-mode проверка должна быть явной и отдельной | Unit: external base_url + local-only policy -> deny before `urlopen`; local base_url -> allow. Mock `urlopen` to assert not called on deny. |
| `OpenAIProvider` не проверяет base_url на local-only (`openai_provider.py`) | Если кто-то ослабит startup/provider guard, ключ уйдёт во внешний endpoint | В конструкторе/перед запросом проверять URL policy: в local-only profile только локальный URL (обычно N/A, т.к. openai запрещён); в любом случае нормализовать и логировать только host без ключа | Unit: non-local URL with local-only profile denied; existing mock-disabled behavior unchanged. |
| Ollama/embedding/rerank/llm_guard/preflight/harness принимают URL без guard (`ollama_provider.py`, `embeddings/local.py`, `rerank/provider.py`, `ingestion/llm_guard.py`, `llm/preflight.py`, `harnesses/adapters/ollama.py`) | Конфиг-дрейф/ручной вызов может отправить prompts/документы на внешний хост | Добавить единый helper `assert_local_service_url(url, purpose=...)` и вызывать в конструкторах/перед первым запросом этих клиентов | Unit per module: external URL rejected before HTTP call; localhost/127.0.0.1/host.docker.internal? (см. policy) accepted. |
| Двойная политика (`startup` запрещает openai, но фабрика/провайдеры поддерживают cloud) | Операционная путаница, ложные ожидания от `ALLOW_CLOUD_LLM`; риск случайного обхода при рефакторе | Зафиксировать один контракт: strict local-only профиль = облачные провайдеры/внешние URL недоступны вообще; cloud-контур вынести под отдельный явно небезопасный профиль/сборку | Contract tests: startup + factory + provider agree on same matrix; `.env.example`/docs synced. |
| Нет централизованного egress wrapper для httpx/urllib/qdrant | Точечные проверки легко пропустить при новых интеграциях | Ввести тонкий wrapper (`safe_httpx_client`, `safe_urlopen`, `safe_qdrant_client`) или обязательный preflight assert в фабриках всех клиентов | Static grep test/guardrail: запрет raw `urlopen`/`httpx.AsyncClient(` вне allowlisted safe module; unit tests for wrapper. |
| Нет runtime-аудита deny events (egress/PII block) | Сложно доказать, что блокировки сработали; риск молчаливых регрессий | Логировать structured security event без PII (action=`egress_denied`, host, component, reason) в audit chain/лог | Unit: denied URL creates audit/log event with no payload/text. |

## 4. Проверка strict local-only: какие startup-проверки добавить

Минимальный набор для `check_local_only()` (fail-closed, до инициализации клиентов):

1. **LLM provider**: оставить запрет не-локальных (`mock/ollama`) как есть.
2. **Embedding provider**: оставить запрет не-локальных (`mock/local`) как есть.
3. **Ollama/base URL для LLM**: если `llm_provider==ollama` или `ollama_enabled==true` — `assert_local_url(ollama_base_url)`.
4. **URL для embeddings**: если `embedding_provider==local` — `assert_local_url(ollama_base_url)` (или выделенный `embedding_base_url`) независимо от `ollama_enabled`.
5. **Rerank URL**: если `rerank_enabled==true` — `assert_local_url(ollama_base_url)` (или отдельный rerank URL).
6. **Qdrant**:
   - `qdrant_mode==server` -> `assert_local_url(qdrant_url)`;
   - `qdrant_mode==local` -> путь разрешён только внутри workspace/data (без сетевого URL);
   - `qdrant_mode==memory` -> без URL.
7. **OpenAI/cloud knobs в strict mode**: если профиль strict local-only, то `allow_cloud_llm` должен быть `false`, `openai_api_key` пустой/игнорируемый, `llm_provider!=openai`; при нарушении fail-closed (сейчас частично покрыто).
8. **CORS**: каждый origin из `cors_origin_list` парсится и проверяется на localhost/127.0.0.1/::1; иначе fail-closed.
9. **Official corpus fetch**: если есть флаг/конфиг для внешнего корпуса, в strict local-only он должен быть выключен; при включении требовать явный non-local profile.
10. **Harness env URLs**: если harness включён, валидировать `OLLAMA_BASE_URL`/base_url профиля как локальный.

Дополнительно (не startup, но нужно для strict): guard в точках создания клиентов (`VectorStore.from_settings`, `LocalEmbeddingProvider`, `OllamaYesNoReranker`, `model_router`, `OpenAIProvider`, `corpus.official.check_url` + local-only policy).

## 5. Что нельзя делать (чтобы не сломать локальный контур)

- Нельзя блокировать `http://localhost`, `http://127.0.0.1`, `http://[::1]` и допустимые локальные порты Ollama/Qdrant (`11434`, `6333` и т.п.).
- Нельзя ломать `QDRANT_MODE=local` (файловый путь, без сети) и `QDRANT_MODE=memory`; проверка URL должна применяться только к `server`.
- Нельзя запрещать локальные private/LAN адреса, если они используются для локального Ollama в Docker/host bridge (`host.docker.internal` разрешается текущим DNS/host поведением отдельно; текущий `is_local_host` его не считает локальным по имени — это важно учитывать при ужесточении).
- Нельзя менять поведение Ollama local provider (таймауты/повторы/формат) при добавлении egress-проверки; проверка только до/при инициализации запроса.
- Нельзя удалять деградацию в MOCK/hash fallback (`embeddings_optional`, factory fallbacks), т.к. проект должен стартовать без модели/без GPU.
- Нельзя включать облачный контур "по умолчанию" через рефакторинг factory/startup; дефолты должны оставаться local-only/MOCK-safe.
- Нельзя логировать содержимое документов/prompts/ключи при добавлении security-аудита.

## 6. Приоритеты P0/P1 и критерии закрытия

### P0 (блокирует strict local-only)

| ID | Gap | Критерий закрытия |
|---|---|---|
| P0-1 | `QDRANT_MODE=server` принимает внешний URL | Startup и `VectorStore.from_settings()` fail-closed на non-local URL; unit/integration тесты зелёные; локальные `localhost/127.0.0.1` проходят. |
| P0-2 | Local embedding URL не проверяется при `ollama_enabled=false` | Startup отклоняет non-local embedding base URL независимо от `ollama_enabled`; `LocalEmbeddingProvider` не делает HTTP до non-local адреса. |
| P0-3 | `model_router` raw urllib без egress guard | Перед сетевым вызовом есть policy check; non-local URL не вызывает `urlopen`; поведение fallback при разрешённом local URL сохраняется. |
| P0-4 | Нет централизованной политики для всех HTTP клиентов (httpx/urllib/qdrant) | Все обнаруженные egress-точки используют guard/wrapper; есть регрессионный тест/grep-gate на raw network primitives вне безопасных модулей. |

### P1 (усиление и снижение риска путаницы)

| ID | Gap | Критерий закрытия |
|---|---|---|
| P1-1 | CORS origins не local-only валидированы | Startup валидирует origins; non-local origin fail-closed; дефолт localhost остаётся рабочим. |
| P1-2 | `corpus/official.py` внешний egress без explicit policy | Модуль запрещён в strict local-only по умолчанию; разрешение только явным флагом/maintenance режимом с allowlist и аудитом события. |
| P1-3 | Противоречие cloud-конфига и startup (`ALLOW_CLOUD_LLM`, `openai_*`) | Единый контракт задокументирован и enforced: настройки/логи/health не вводят в заблуждение; тестовая матрица конфигов покрывает режимы. |
| P1-4 | Нет security audit событий на deny | При egress deny/PII block пишется событие без PII (компонент, host/класс URL, причина); тест проверяет отсутствие payload. |

## Краткое резюме

- Текущий runtime уже частично fail-closed: `main.py` вызывает `check_local_only()`, а startup запрещает cloud LLM/embedding providers и проверяет `ollama_base_url` только когда `ollama_enabled=true` (`backend/app/main.py`, `backend/app/fav/startup.py`, `backend/app/fav/egress.py`).
- Главные реальные/потенциальные egress gaps: `QDRANT_MODE=server` URL не проверяется (`rag/store.py`), local embedding URL не проверяется при `ollama_enabled=false` (`embeddings/local.py` + `startup.py`), `model_router` ходит наружу через raw `urllib` без guard (`llm/model_router.py`), CORS не валидируется как local-only (`main.py`/`config.py`).
- `corpus/official.py` — отдельный внешний, но ограниченный по host/path fetcher (`actual.pravo.gov.ru:/api/ebpi`); по смыслу это не local-only и должен быть явно gated в strict режиме.
- Сетевых вызовов в `services/legal_sources.py`, `services/legal_corpus.py`, `services/court_practice.py` не найдено. `backend/app/fav/audit.py` не найдено.