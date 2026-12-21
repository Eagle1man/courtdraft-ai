# LOCAL_ONLY_AUDIT (Phase 0, пакет A5)

Дата аудита: 2026-12-05 (локальная сессия).  
Область: local-only/сеть, БД/миграции, PII/логи/аудит-артефакты, feature flags.  
Ограничения: read-only аудит; изменения только в этом файле; без git и без сети.

## Источники (факты)

- Конфиг/окружение: `backend/app/config.py`, `.env.example`.
- БД: `backend/app/db/session.py`, `backend/app/db/bootstrap.py`, `backend/app/db/repositories.py`, `backend/app/db/case_evidence.py`, `backend/alembic/env.py`, `backend/alembic/versions/*` (просмотрены `20261007_1810_0c875f68a577_initial_schema.py`, `9c2f1a7d4b60_passport_and_deviations.py` + состав каталога).
- Маскирование/PII: `backend/app/masking/__init__.py`, `service.py`, `detector.py`, `models.py`, `audit.py`, `text.py`, `docx.py`, `pdf.py`.
- FAV/egress: `backend/app/fav/__init__.py`, `privacy.py`, `egress.py`, `startup.py` (файл `backend/app/fav/audit.py` не найден).
- LLM: `backend/app/llm/base.py`, `__init__.py`, `openai_provider.py`, `ollama_provider.py`, `model_router.py` (`backend/app/llm/router.py` не найден; есть `model_router.py`).
- RAG/эмбеддинги: `backend/app/rag/store.py`, `backend/app/embeddings/local.py`, `backend/app/embeddings/__init__.py`.
- Вход приложения/CORS: `backend/app/main.py`, `backend/app/api/routes/system.py`, `backend/app/api/routes/audit.py`.
- Метрики/аудит: `backend/app/llm/run_metrics.py`, `backend/app/audit/chain.py`.
- ТЗ: разделы 17, 18, 22, 24, 26 — текст в исходном файле частично с повреждённой кодировкой, но заголовки/часть правил читаемы.

## 1. Сетевые/облачные вызовы LLM/embedding и блокировки

| Место | Тип вызова | Когда возможен | Блокировка/ограничение | Факт |
|---|---|---|---|---|
| `backend/app/llm/openai_provider.py` (`_one_call`, `health`, `httpx.AsyncClient`) | HTTP(S) к `{openai_base_url}/chat/completions`, `/models` (по умолчанию `https://api.zveno.ai/v1`, `config.py`) | При использовании `OpenAIProvider` (`generate`/`generate_json`/`health`) | 1) Фабрика `backend/app/llm/__init__.py`: при `LLM_PROVIDER=openai` без `ALLOW_CLOUD_LLM=true` или без `OPENAI_API_KEY` возвращает `MockLLMProvider` + warning. 2) `app.fav.startup.check_local_only()` разрешает только `mock/ollama` для LLM (`_LOCAL_LLM_PROVIDERS`), иначе `LocalOnlyViolation`; `main.py` вызывает проверку на старте. 3) Перед отправкой payload делается `assert_external_safe(...)` (PII-гейт), при срабатывании `LLMPrivacyError`. 4) Бюджет `cloud_budget_rub`/`_check_budget`. | Код внешнего вызова есть; runtime-старт с `openai` блокируется startup-проверкой даже при ключе/флаге. |
| `backend/app/llm/model_router.py` (`_request_models`, `urllib.request.urlopen`) | HTTP(S) к `{base_url}/models` | При выборе модели в `OpenAIProvider._choose_model()` / `candidates()` (когда `model_auto=true`) | Нет egress-проверки URL; ошибки сети ловятся, используется fallback (`logger.warning`, возврат cached/empty). Фактически зависит от того же OpenAI-контура. | Потенциальный внешний egress через urllib (не httpx). |
| `backend/app/llm/ollama_provider.py` (`generate`, `health`, `httpx`) | HTTP к `{ollama_base_url}/api/chat`, `/api/tags` | При `LLM_PROVIDER=ollama` и `OLLAMA_ENABLED=true` | `check_local_only()` при `ollama_enabled` требует локальный URL (`fav.egress.assert_local_url`); иначе старт падает `LocalOnlyViolation`. Фабрика возвращает Mock при `ollama`+`ollama_enabled=false`. | Локальный по намерению, но доверяет конфигу; проверка URL только при `ollama_enabled`. |
| `backend/app/embeddings/local.py` (`_embed_batch`, `health`, `httpx`) | HTTP к `{base_url}/api/embed`, `/api/tags` (base_url из настроек) | При `EMBEDDING_PROVIDER=local` при embed/health | `build_embedding_provider()` создаёт local провайдер без сетевого старта. `get_healthy_embedding_provider()` деградирует в `HashEmbeddingProvider` при недоступности и `EMBEDDINGS_OPTIONAL=true`. `check_local_only()` разрешает provider `local`, но **не валидирует URL эмбеддингов** (валидирует только `ollama_base_url` при `ollama_enabled`). | Есть риск нелокального URL при ошибочной конфигурации (не покрыто startup-проверкой). |
| `backend/app/rag/store.py` (`QdrantClient`) | Сеть при `QDRANT_MODE=server` (`qdrant_url`), локальный файл при `local`, память при `memory` | При операциях индекса/поиска | Нет проверки `qdrant_url` на local-only в `check_local_only()`/`fav.egress`. Ошибки поиска/upsert логируются и деградируют (возврат пустых результатов/0). | Потенциальный внешний endpoint для векторной БД в server-режиме не блокируется startup-гейтом. |
| `backend/app/main.py` CORS (`CORSMiddleware`) | Не исходящий вызов, но разрешает cross-origin доступ | Всегда | `allow_origins=cfg.cors_origin_list` (из `CORS_ORIGINS`), без проверки «только localhost». Комментарий в коде/конфиге заявляет local-only. | Не egress, но контроль поверхности доступа конфигурационный. |

Не найдено в просмотренных файлах: прямых облачных SDK/вызовов кроме OpenAI-совместимого HTTP-контура; отдельных сетевых вызовов в `masking/*` не видно (PDF OCR использует локальные библиотеки/Tesseract путь).

## 2. Local-only enforcement (что есть / чего нет)

**Есть:**
- Startup-гейт `backend/app/main.py` -> `app.fav.startup.check_local_only(cfg)` до подключения БД/схемы; fail-closed через `LocalOnlyViolation`.
- `app.fav.startup.check_local_only()`: запрещает LLM provider не из `{mock, ollama}`; запрещает embedding provider не из `{mock, local}`; при `ollama_enabled` проверяет `ollama_base_url` через `assert_local_url`.
- `app.fav.egress`: разрешает только `http/https`, без userinfo, только localhost/private/local-suffix адреса (`is_local_host/is_local_url/assert_local_*`).
- OpenAI-контур дополнительно защищён конфигом: `allow_cloud_llm` по умолчанию `False` (`config.py`, `.env.example`), `openai_api_key` пустой; фабрика возвращает MOCK.
- OpenAI-контур имеет PII-гейт перед внешней отправкой (`assert_external_safe`) и бюджет (`CLOUD_BUDGET_RUB`/лимит в провайдере).

**Не проверено/не enforced:**
- `QDRANT_URL` не проходит local-only валидацию (может быть внешним при `QDRANT_MODE=server`).
- `embedding` local использует `ollama_base_url`, но startup проверяет этот URL только если `ollama_enabled=true`; сценарий `ollama_enabled=false` + `EMBEDDING_PROVIDER=local` + внешний URL не отлавливается startup-гейтом.
- `check_local_only()` не проверяет `LLM_PROVIDER=openai` отдельно по URL/allow_cloud_llm — он просто запрещает provider `openai` целиком. Это блокирует облако, но расходится с наличием конфиг-флагов `ALLOW_CLOUD_LLM/OPENAI_*` (мертвый/запрещённый runtime-путь).
- `CORS_ORIGINS` не валидируются как локальные адреса (только комментарии в `.env.example`/`config.py`).
- Нет централизованного egress-прокси/denylist на уровне HTTP-клиентов; `fav.egress` используется точечно (только startup для Ollama URL).
- Не проверялось фактическое поведение зависимостей вне кода (например, сетевое поведение библиотек) — только статический аудит кода.

## 3. БД: SQLite/Postgres, переносимость типов, миграции, batch, PRAGMA

**Поддержка диалектов:**
- `backend/app/db/session.py`: `build_database_url()` выбирает явный `DATABASE_URL`, иначе в dev с дефолтным/не настроенным Postgres (`_looks_unconfigured`) использует `sqlite+aiosqlite:///{storage_dir}/courtdraft.db`; иначе собирает PostgreSQL URL из `POSTGRES_*`.
- `create_engine_and_session()`: для SQLite задаёт `connect_args.timeout=60`; для Postgres — `pool_size/max_overflow/pool_recycle/pool_pre_ping`. `expire_on_commit=False`, `autoflush=False`.
- `backend/app/main.py`: БД подключается мягко; при успехе `ensure_schema()` + проверка drift (`check_schema_drift()`), затем обработка прерванных jobs.

**PRAGMA/SQLite особенности:**
- `session._configure_sqlite()`: `PRAGMA foreign_keys=ON`, `journal_mode=WAL`, `synchronous=NORMAL`, `busy_timeout=60000`; `isolation_level=None` и `BEGIN IMMEDIATE` через событие `begin` (защита от "database is locked").

**Миграции/Alembic:**
- `backend/alembic/env.py`: URL берётся из `build_database_url(get_settings())` (или alembic.ini override), `render_as_batch=is_sqlite(url)`, `compare_type=True` для offline/online.
- `backend/app/db/bootstrap.py`: `create_all()` только для пустой БД и только если нет `alembic_version`; при наличии alembic не трогает схему. Есть drift-check отсутствующих колонок и подсказка `MIGRATE_HINT` (в т.ч. `stamp 4a19f2c7e8b1` + `upgrade head`).

**Портируемость типов (наблюдаемое):**
- В просмотренных миграциях используются `sa.Uuid()`, `sa.String(...)`, `sa.Text()`, `sa.Boolean()`, `sa.DateTime(timezone=True)`, `sa.Date()`, `sa.JSON()`; batch-индексы через `op.batch_alter_table`.
- В `9c2f1a7d4b60...` также используются `sa.JSON()`, `server_default=sa.func.now()`, FK/индексы — без PostgreSQL-специфичных типов в просмотренном фрагменте.
- Полный аудит всех 10 migration-файлов на 100% предметов не выполнялся; выборочно подтверждено соответствие заявленному подходу (SQLite batch/portable types).

**Риски БД:**
- `bootstrap.MIGRATE_HINT` жёстко содержит конкретную ревизию (`4a19f2c7e8b1`) — риск устаревшей инструкции при дальнейших миграциях (`backend/app/db/bootstrap.py`).
- При drift приложение логирует ошибку, но `ensure_schema()`/старт не блокируют запуск (degraded-поведение); реальные ошибки проявятся на запросах.
- Репозитории используют SQLAlchemy ORM/`select/delete/update`; есть места с загрузкой и фильтрацией JSON-поля в Python для портируемости (`case_evidence.py`: комментарий о непортируемости JSON-фильтра SQLite/Postgres).

## 4. PII: маскирование, логи, что попадает в audit/run metrics

**Маскирование/обнаружение PII:**
- `backend/app/masking/*`: детектор regex для ФИО/телефона/email/адреса/даты рождения/паспорта/СНИЛС/ИНН/счёта/карты/номера дела/РПО и т.п. (`detector.py`). Публичные находки (`models.PIIFinding`) не содержат сырое значение, только токен/отпечаток/позицию/контекст-маску.
- `mask_text()` (`text.py`) заменяет PII стабильными токенами, делает повторную проверку residual и при остатке бросает `MaskingError` (fail-closed). `assert_external_safe()` запрещает внешнюю отправку при обнаружении PII (в т.ч. после «подтверждения человеком» — метаданные не отключают проверку).
- `service.py`: хранит артефакты маскирования в `storage_dir/masking/<case_id>/<run_id>/` (`report.json` + маскированный файл); перед сохранением проверяет `safe`, подтверждение, preview token (HMAC от secret), покрытие всех finding IDs.
- `documents/docx/pdf/text` пути: маскирование DOCX/PDF делает замену в структурах/координатах и повторную проверку остаточных PII (`docx.py`, `pdf.py`); PDF при проблемах OCR/координат fail-closed.
- `masking/audit.py`: сканирует текст/JSON-поля БД и файлы в `originals/masking/documents` на остаточный PII; в отчёт пишет только fingerprint/категорию/локацию; при ошибке чтения файла добавляет finding `<НЕ ПРОВЕРЕНО>` (`unaudited_file`).

**PII в LLM-контуре:**
- `OpenAIProvider.generate()`: перед запросом проверяет сериализованный payload `assert_external_safe`; при пустом/небезопасном ответе тоже проверяет ответ. Это защита от отправки PII в облачный контур (но сам контур по архитектуре должен быть заблокирован local-only).
- `OllamaProvider`/локальные embeddings не имеют аналогичного PII-гейта в коде провайдера (они считаются локальными по конфигу/политике).

**Логи:**
- Просмотренные модули логируют статусы/ошибки/идентификаторы/режимы (`main.py`, `db/session.py`, `rag/store.py`, `embeddings/local.py`, `llm/*`). Явного логирования содержимого документов в просмотренных файлах не найдено.
- Риск: `logger.exception`/`exc_info` может включить текст исключений сторонних библиотек (зависит от исключения). В `main.py` ответ клиенту скрывает детали при `debug=false`, но в логах traceback пишется.

**Audit / run metrics:**
- Append-only аудит: `backend/app/audit/chain.py` пишет JSONL с полями `seq/ts/actor/role/action/case_id/run_id/status/prev_hash/hash`; содержимого документов нет, есть только идентификаторы/статусы/метаданные действия. Файл по умолчанию `data/audit/audit.jsonl` (`config.py`).
- API чтения аудита: `backend/app/api/routes/audit.py` (`/api/audit`, admin-only зависимость) читает файл, фильтрует по actor/case_id, опционально проверяет цепочку.
- DB-аудит: `AuditRepository.log()` (`db/repositories.py`) сохраняет `action/case_id/actor/details`; комментарий прямо запрещает класть содержимое документов в details, но технической санитизации/allowlist в репозитории нет (риск зависит от вызывающего кода).
- Run metrics: `backend/app/llm/run_metrics.py` сохраняет агрегаты (`статусы секций, длины, флаги citations, numerator/denominator/notes`) в JSON; текст документов/секций не пишет (только `chars` и метаданные). Путь run-метрик/артефактов связан с `runs_dir` (`config.py`), сам модуль пишет туда, куда его вызовут.

## 5. Существующие флаги и как добавить новые по ТЗ §24 без поломки

**Уже есть (config/env):**
- Режимы/провайдеры: `APP_ENV`, `LLM_PROVIDER`, `EMBEDDING_PROVIDER`, `OLLAMA_ENABLED`, `ALLOW_CLOUD_LLM` (`config.py`, `.env.example`).
- Контур/безопасность: `AUTH_MODE`, `SESSION_SECRET`, JWT/CSRF/rate-limit/bootstrap/audit path, `LICENSE_REQUIRED`.
- Функциональные/эксплуатационные: `CRIMINAL_ENABLED`, `ANSWER_CONTRACT_ENABLED`, `RAG_LAWS_ENABLED`, `HITL_ENABLED`, `ORCHESTRATOR_ENABLED`, `MULTI_AGENT_ENABLED`, `RERANK_ENABLED`, `GRAPHRAG_ENABLED`, `CASE_INGEST_ENABLED`, `LEGAL_*`, `RESPONSE_CACHE_ENABLED`, `JOB_RESUME_ENABLED`, `OCR_ENABLED`, `INJECTION_GUARD_ENABLED` и др.
- Профиль поставки: `PRODUCT_PROFILE=civil|criminal` (влияет на подключаемые роутеры в `main.py`).

**Как добавить новые флаги по ТЗ §24 безопасно (с учётом текущей схемы):**
1. Добавить поля в `backend/app/config.py` (`Settings`) со значениями по умолчанию, совпадающими с ТЗ/безопасным режимом (в §24 указаны `*_ENABLED=false`, `CASE_INTELLIGENCE_SHADOW_MODE=true`).
2. Добавить те же переменные в `.env.example` с теми же дефолтами и коротким комментарием (источник истины для окружений — уже так используется).
3. Не включать флаг неявно: читать только через `Settings`/`get_settings()`; не хардкодить в бизнес-логике/агентах.
4. Подключать новый контур за явной проверкой флага в точке сборки/вызова (аналогично `hitl_enabled`, `orchestrator_enabled`, `product_profile/criminal_enabled` в `backend/app/main.py`).
5. Для режимов совместимости/риска предусмотреть отдельный shadow-флаг (как в §24) и гарантировать, что shadow-путь не меняет основной ответ/статус.
6. При добавлении флага, влияющего на сеть/PII/хранилище, одновременно обновить local-only проверки (`app/fav/startup.py`, при необходимости `fav/egress`) и документацию.
7. Добавить тесты на дефолт (выключено), на включение, и на отсутствие регрессии старого пути (особенно A25/существующие сценарии, как указано в комментариях конфига).

## 6. Риски и конкретные файлы для Phase 1/8

### Риски (подтверждённые кодом)

- **R1. Противоречие "облако выключено, но код и конфиг есть"**: OpenAI провайдер и model router могут делать внешние HTTP-вызовы (`backend/app/llm/openai_provider.py`, `backend/app/llm/model_router.py`), при этом startup запрещает `openai` вообще (`backend/app/fav/startup.py`). Риск путаницы конфигурации и ложных ожиданий от `ALLOW_CLOUD_LLM`.
- **R2. Неполный local-only enforcement**: проверяется только `ollama_base_url` при `ollama_enabled`; не проверяются `qdrant_url` (`QDRANT_MODE=server`) и URL для local embeddings при `ollama_enabled=false` (`backend/app/fav/startup.py`, `backend/app/rag/store.py`, `backend/app/embeddings/local.py`).
- **R3. CORS не валидируется как local-only** (`backend/app/config.py`, `backend/app/main.py`, `.env.example`) — можно случайно разрешить внешний origin.
- **R4. PII в details аудита зависит от дисциплины вызывающего кода**: `AuditRepository.log()` принимает произвольные `details` без фильтрации (`backend/app/db/repositories.py`).
- **R5. Traceback в логах при ошибках** (`backend/app/main.py`) может содержать чувствительные строки исключений; ответ клиенту sanitised только при `debug=false`.
- **R6. Drift миграций обнаруживается, но не блокирует старт**; `MIGRATE_HINT` содержит зашитую ревизию (`backend/app/db/bootstrap.py`) — риск неверной инструкции.
- **R7. Model router делает сетевой запрос через `urllib` (другой код-путь, чем httpx) без egress-guard** (`backend/app/llm/model_router.py`).

### Файлы для Phase 1/8 (приоритет)

**Phase 1 (local-only/hardening, конфиг, блокировки):**
- `backend/app/fav/startup.py` — расширить проверку на все внешние адреса/провайдеры (qdrant/openai/embeddings/cors policy decision).
- `backend/app/fav/egress.py` — единая точка deny/allow для URL.
- `backend/app/llm/__init__.py`, `backend/app/llm/openai_provider.py`, `backend/app/llm/model_router.py` — привести поведение к одному контракту (либо полностью удалить/жёстко заблокировать cloud path, либо явно gate-нуть все URL через egress).
- `backend/app/embeddings/__init__.py`, `backend/app/embeddings/local.py` — проверка локальности base_url / fail-closed.
- `backend/app/rag/store.py` — проверка `qdrant_url` для `server` режима или явный запрет non-local.
- `backend/app/config.py`, `.env.example`, `backend/app/main.py` — согласовать флаги/комментарии/фактическое поведение.
- `backend/app/api/routes/system.py` (и/или health service) — отражать реальный статус local-only enforcement.

**Phase 8 (PII/audit/logging/операционная прозрачность):**
- `backend/app/masking/service.py`, `backend/app/masking/audit.py`, `backend/app/masking/text.py` — единая политика отчётов/артефактов/retention.
- `backend/app/audit/chain.py`, `backend/app/api/routes/audit.py` — аудит-события безопасности (deny egress, PII block) без PII.
- `backend/app/db/repositories.py` (`AuditRepository.log`) — ограничение/санитизация `details` (allowlist ключей/маскирование).
- `backend/app/llm/run_metrics.py` — сохранить принцип "только метрики, без текста"; при расширении не добавлять payload с документами.
- `backend/app/main.py` — политика логирования исключений/traceback для режимов debug/prod-like.

## Краткое резюме

- Основной runtime-контур сейчас фактически local-only по LLM/embeddings за счёт startup-гейта (`mock/ollama` + local embeddings) и фабрик с деградацией в MOCK/fallback (`backend/app/fav/startup.py`, `backend/app/llm/__init__.py`, `backend/app/embeddings/__init__.py`).
- В коде присутствует облачный OpenAI-совместимый путь (`openai_provider.py`, `model_router.py`) с PII-гейтом и бюджетом, но он конфликтует с startup local-only политикой (старт с `openai` запрещён).
- Egress-проверка есть, но точечная: URL Ollama проверяется, Qdrant server URL и embedding URL в некоторых конфигурациях — нет.
- БД спроектирована переносимо (SQLite/Postgres, batch в Alembic, PRAGMA для SQLite, портируемые типы в просмотренных миграциях).
- PII-контур в masking силён (fail-closed, отчёты без сырых значений), но дисциплина по `AuditRepository.details` и содержимому логов исключений остаётся зоной риска (требует контрактных ограничений в вызывающем коде/централизованной санитизации).
