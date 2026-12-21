# Архитектура CourtDraft AI

Актуальный срез архитектуры: 2026-12-13 (ветка `feat/fav-eir`); статусная синхронизация документа — 2026-12-17 (`main`, HEAD `40032a1`) с дополнением 2026-12-19 (`feat/fav-eir`, коммиты `d45db5c`, `44a512e`, `92b1552`; см. `docs/PROJECT_STATUS.md` §10, `docs/OFFICIAL_NORMS_SYNC.md` и `docs/HANDOFF.md`). Граница актуальности этого документа: дальнейшие коммиты ветки `feat/fav-eir` см. `git log` до `af94aa1` (HEAD на 2026-12-20); история ниже не переписывается. Описание модулей ниже отражает фактический код на срезе; новые функции, не подтверждённые в репозитории/отчётах, не добавлялись.

## 0. Граница продукта

Система формирует **проект** судебного акта, а не готовое решение. Никакого
автоутверждения в коде нет: финальное действие остаётся за человеком.

Допустимый результат при нехватке основания — явная пометка
`ТРЕБУЕТ ПРОВЕРКИ СПЕЦИАЛИСТОМ`, а не выдуманный факт, норма, практика,
дата или процессуальное событие.

Политика качества/приёмки: `claims_allowed=false` до подтверждённого human-gold
(см. `docs/GOLD_ADJUDICATION.md`, `backend/scripts/gold_adjudicate.py`).

## 1. Карта конвейера (факт)

Подготовка дела → карточки/этапы → нормы (RAG) → практика (импорт + аналитика
судьи) → проект → верификация → человек.

| Этап | Что делает | Основные модули/файлы | Интерфейс |
|---|---|---|---|
| Подготовка дела | Дело, документы, разбор, паспорт/факты, события | `app/api/routes/cases.py`, `documents.py`, `facts.py`, `case_knowledge.py`; `app/services/case_service.py`, `document_limit.py`, `case_evidence_ingestion.py`; `app/ingestion/*` | API `/api/cases/*` |
| Карточки/этапы | Карточки дела (draft/review/confirmed/rejected/linked), граф связей, очередь проверки; автосборка карточек из EvidencePack; лестница этапов в UI | `app/api/routes/cards.py`, `app/cards/*` (`service.py`, `schemas.py`, `autobuild.py`), `app/models/entities.py` (`CaseCard`); `frontend/pipeline.*` | `/api/cards/*`, `/api/cards/autobuild`, `/app/pipeline.html` |
| Нормы (RAG) | Поиск правового контекста, фильтр редакции по дате (`as_of`), provenance-маркер проверки; импорт корпуса норм | `app/rag/laws.py`, `retrieval.py`, `store.py`, `shared.py`; `app/services/legal_corpus.py`, `norm_as_of.py`; `backend/scripts/import_laws.py` | используется draft/агентами и API; CLI импорта/индекса |
| Практика | Импорт проверяемых актов, поиск практики, аналитика по суду/судье; безопасная очистка текста практики перед RAG/UI | `backend/scripts/import_practice.py`; `app/rag/practice.py`, `judge_stats.py`, `safe_text.py`; `app/api/routes/practice.py`; `frontend/practice.*` | CLI импорта, `/api/practice/judge`, `/app/practice.html` |
| Проект | Сбор пакета/контекста и генерация проекта по шаблону (rules+model по секциям); автопаспорт из иска при отсутствии паспорта | `app/services/draft_service.py`, `app/agents/draft_agent.py`, `app/answer_contract/draft_preflight.py`, `app/draft_orchestrator/router.py`, `app/drafting/*` (`passport_from_claim.py`, `claim_draft.py`, `requirements.py`), `data/templates/*` | `/api/cases/*/draft*` |
| Верификация | Проверки чисел/норм/персон/источников, оценка доказательств и замечания для человека | `app/verification/*` (`engine.py`, `evidence_assessment.py`, `resol_checks.py`, `laws.py`, `persons.py` и др.) | `/api/cases/*/verify`, часть draft-ответа |
| Человек | Чтение проекта/замечаний, правка, подтверждение карточек/решений | frontend + API карточек/драфтов | `/app/*`, `/app/pipeline.html` |

### 1.1 Поток «иск → паспорт → нормы → проект → проверка → человек»

```text
Иск/документы дела
  -> извлечение паспорта из иска (если паспорт не загружен отдельно)
     [человек проверяет извлечённые поля; автопаспорт помечен как требующий проверки]
  -> правовое обоснование из норм иска + подбор норм (RAG, as_of при наличии)
     [человек проверяет состав/редакцию норм]
  -> сбор контекста и генерация проекта (draft, rules+model)
  -> верификация (числа/нормы/персоны/источники/оценка доказательств)
     [человек читает замечания и решает, что править]
  -> правка/подтверждение карточек и финальное решение
     [ТОЛЬКО человек утверждает/подписывает; система не утверждает автоматически]
```

## 2. Контуры А и Б, exchange-протокол, хранение

**Контур А** — основная система CourtDraft (дела, карточки, RAG, проект,
проверка). **Контур Б** — отдельный модуль `correspondent/` (сбор норм и
практики без контекста конкретного дела).

Граница: в задание контуру Б уходят только реквизиты норм, фильтры и
терминологический `focus`; материалы дела (ФИО, номера дел, суммы, реквизиты
эпизодов, тексты документов) не передаются. Это проверяется моделями и
санитайзером корреспондента (`correspondent/models.py`,
`correspondent/sanitizer.py`).

Exchange-протокол (файловый, офлайн): каталог обмена с подкаталогами
`tasks/`, `results/`, `receipts/` (и отчёты nightly в `reports/`).
Файлы задания/результата — канонический JSON + отсоединённая подпись
HMAC-SHA256 (`*.sig`). Подпись проверяется до разбора JSON
(`correspondent/exchange.py`). Ключ берётся из
`CORRESPONDENT_EXCHANGE_KEY` (не хранится в репозитории).

| Что | Где | Примечание |
|---|---|---|
| Задание контуру Б (`TaskV2`) | `<exchange>/tasks/<task_id>.json` + `.sig` | режим `case`/`package`, `no_case_context=true` |
| Результат/манифест (`Manifest`) | `<exchange>/results/*.json` + `.sig` | счётчики, misses, captcha_blocked, refs |
| Пакет знаний (`KnowledgeBundle`) | `<exchange>/results/*.knowledge.json` + `.sig` | тексты норм/практики/шаблоны решений для импорта; практика может нести `case_no` (номер дела) как реквизит источника |
| Квитанция (`Receipt`) | `<exchange>/receipts/<task_id>.json` | служебное состояние, без HMAC |
| Отчёт nightly | `<exchange>/reports/nightly-*.json` | локальный отчёт прогона |
| Очередь/БД корреспондента | локальный файл в каталоге корреспондента (CLI) | не материалы дела |
| Основная БД CourtDraft | `DATABASE_URL` (SQLite по умолчанию / PostgreSQL) | дела, документы, карточки, драфты, аудит |
| Векторный индекс | Qdrant `memory`/локальный путь/сервер по `.env` | нормы/практика/фрагменты |
| Импорт практики | JSON/JSONL или `*.knowledge.json` | только проверяемые источники, дедуп, dry-run/report |

Мост контура А: `backend/scripts/correspondent_bridge.py` (build-task из норм
или `--card-ids`, send, receive, status; `receive --ingest` — импорт практики
в RAG, при недоступном Qdrant честный zero-import). Ночной прогон:
`correspondent/nightly.py` (cooldown по нормам, обработчик по умолчанию stub,
сеть не вызывается).

Служебные модули контура Б (факт): `correspondent/harvest.py` (сбор публичной
практики адаптерами в knowledge-пакет), `correspondent/readiness.py` (проверка
готовности без сети; для сетевого режима требует явный ACK
`CORRESPONDENT_NETWORK_ACK=yes`), `correspondent/retention.py` (ротация
exchange: удаление старых терминальных записей, dry-run/keep-days).

## 3. MOCK / REAL и degraded-режим

Переключение — только через `.env` (код агентов не ветвится по mock/real).

```env
# разработка (CPU, 8 GB)
LLM_PROVIDER=mock
EMBEDDING_PROVIDER=mock
OLLAMA_ENABLED=false
APP_ENV=development

# запуск с моделью
LLM_PROVIDER=ollama
EMBEDDING_PROVIDER=local
OLLAMA_ENABLED=true
OLLAMA_MODEL=qwen3.5:4b
APP_ENV=runtime
```

Правила:
- бизнес-логика работает через `LLMProvider` / `EmbeddingProvider`, не через
  прямой вызов Ollama/HTTP в агентах;
- `QDRANT_MODE=memory` используется для локальной разработки без сервера;
- при `EMBEDDINGS_OPTIONAL=true` недоступность embedding-провайдера не валит
  старт: health сообщает degraded/mock-режим (`Embedding provider unavailable.
  System is running in degraded/mock mode.`);
- при `EMBEDDINGS_OPTIONAL=false` недоступный обязательный компонент даёт
  `DEGRADED`/ошибку по политике health.
- для локального embedding-провайдера можно включить дисковый SQLite-кэш
  (`EMBEDDING_CACHE_PATH` / `embedding_cache_path`); по умолчанию не задан
  (кэш выключен), чтобы не менять поведение существующих стендов/тестов.

## 4. Слои и границы

```text
Frontend (статический /app: index, pipeline, practice)
   -> FastAPI (app/api/routes/*)
      -> Services (app/services/*, app/cards/*)
         -> Agents / Draft / Verification (app/agents/*, app/drafting/*, app/verification/*)
            -> Providers (app/llm/*, app/embeddings/*)
            -> Data/RAG (app/db/*, app/models/*, app/rag/*, app/ingestion/*)
```

Ключевые границы:
- провайдеры выбираются фабриками (`app/llm/factory.py`, `app/embeddings/*`);
- health различает `OK` / `DEGRADED` / `ERROR` и обязательность компонента для
  текущего режима (`app/services/health_service.py`);
- SQLAlchemy-модели переносимы между SQLite и PostgreSQL: `JSON`, UUID/Integer,
  строки вместо нативного Enum, `DateTime(timezone=True)`.
- `numpy` и `lxml` объявлены явными зависимостями `pyproject.toml`, потому что
  импортируются на уровне роутеров (`app/api/routes/speech.py`,
  `app/masking/docx.py`), а не только транзитивно.

## 5. Модуль → файлы → тесты (существующие)

Таблица отражает фактически присутствующие модули/тесты; это не полный список
всех тестов репозитория.

| Модуль | Файлы (основные) | Тесты (примеры) |
|---|---|---|
| Конфиг/health/старт | `app/config.py`, `app/main.py`, `app/services/health_service.py`, `app/api/routes/system.py` | `tests/test_config_model.py`, `test_api_health.py`, `test_env_config.py`, `test_no_path_leakage.py` |
| БД/модели/миграции | `app/db/*`, `app/models/*`, `alembic/*` | `tests/test_database.py`, `test_migrations.py`, `test_migration_roundtrip.py` |
| Дела/документы/ingestion | `app/api/routes/cases.py`, `documents.py`; `app/services/case_service.py`, `case_evidence_ingestion.py`; `app/ingestion/*` | `tests/test_api_cases.py`, `test_case_service.py`, `test_ingestion.py`, `test_chunking.py`, `test_extraction.py` |
| Паспорт из иска (авто) | `app/drafting/passport_from_claim.py`, интеграция в `app/drafting/claim_draft.py` | `tests/test_passport_from_claim.py`, `tests/test_claim_legal_basis.py` |
| Карточки дела/граф | `app/api/routes/cards.py`, `app/cards/*`, `app/models/entities.py` | `tests/test_cards_api.py`, `test_cards_service.py`, `test_case_card.py` |
| Автосборка карточек из EvidencePack | `app/cards/autobuild.py`, маршрут `POST /api/cards/autobuild` в `app/api/routes/cards.py`, `CardService.autobuild_from_pack()` | `tests/test_cards_api.py`, `tests/test_cards_service.py` (покрытие автосборки по факту тестов карточек) |
| Пакет анализа дела (UCR) | `app/services/case_analysis_package.py` | `tests/test_case_analysis_package.py` |
| RAG нормы/поиск | `app/rag/laws.py`, `retrieval.py`, `store.py`, `shared.py` | `tests/test_rag_law_as_of.py`, `test_retrieval.py`, `test_rag_store.py`, `test_section_retrieval.py` |
| Импорт норм и индексация | `backend/scripts/import_laws.py`, `backend/scripts/rebuild_laws_index.py`, `backend/scripts/eval_law_retrieval.py` | покрытие CLI/валидаторами и smoke-проверками (отдельного pytest-модуля импорта норм в `backend/tests` нет) |
| Практика/аналитика судьи | `app/rag/practice.py`, `app/rag/judge_stats.py`, `app/api/routes/practice.py`, `scripts/import_practice.py` | `tests/test_judge_practice.py` (+ CLI `import_practice` покрыт кодом/валидаторами; smoke — через dry-run) |
| Безопасный текст практики | `app/rag/safe_text.py` | `tests/test_safe_text.py` |
| Draft/оркестрация | `app/services/draft_service.py`, `app/agents/draft_agent.py`, `app/answer_contract/*`, `app/draft_orchestrator/*` | `tests/test_draft_preflight.py`, `test_draft_service_e2e.py`, `test_draft_agent_operative.py`, `test_section_router.py` |
| Верификация | `app/verification/*` | `tests/test_verification.py`, `test_persons.py`, `test_norm_chain_verifier.py`, `test_source_integrity.py`, `test_resol_no_id_dedupe.py`, `test_fee_edition_date.py`, `test_evidence_assessment.py` |
| Экспорт DOCX / гейт выгрузки | `app/services/export_gate.py`, `app/api/routes/drafts.py` | `tests/test_export_gate.py`, `tests/test_drafts.py` |
| Защита логов от ПДн | логирование в `app/{ingestion,storage,api,services,extraction,rag}` | `tests/test_logging_pii_guard.py` (статический AST-разбор вызовов logger) |
| Criminal contour (отдельный) | `app/api/routes/criminal.py`, `app/criminal/*`, `data/templates/criminal_*` | `tests/test_criminal.py`, `test_criminal_templates.py`, `test_deadlines_criminal.py`, `test_acceptance_criminal.py` |
| Корреспондент (контур Б) | `correspondent/*.py`, `correspondent/adapters/*`, `scripts/correspondent_bridge.py` | `correspondent/tests/*`, `tests/test_correspondent_bridge.py` |
| Gold/adjudication | `scripts/gold_adjudicate.py`, `docs/GOLD_ADJUDICATION.md` | `tests/test_gold_adjudicate.py` |
| Frontend карта/практика | `frontend/pipeline.*`, `frontend/practice.*`, `frontend/app.js` | контрактные/ручные smoke-сценарии; backend-контракт покрыт API-тестами |
| Контракты API / кодировка | `tests/test_openapi_contracts.py`, `docs/API_CONTRACTS.md`; `tests/test_encoding_guard.py`, `docs/ENCODING.md` | `tests/test_openapi_contracts.py`, `tests/test_encoding_guard.py` |

## 6. Важные фактические детали

### 6.1 Данные и переносимость

- PostgreSQL — целевой runtime; SQLite допустим для разработки/тестов.
- В моделях избегаются PostgreSQL-only типы (`JSONB`, native `ENUM`, `SERIAL`).
- Внешние ключи и batch-миграции учитывают ограничения SQLite.

### 6.2 RAG норм и дата редакции

- `app/rag/laws.py` принимает `as_of` для выбора редакции.
- Если редакция на дату не подтверждена, provenance помечается как
  `requires_specialist_review=true` с причиной
  `norm_edition_not_confirmed_for_event_date`; «текущая» редакция молча не
  подставляется.
- Автоподстановка `as_of` в `DraftService` не подключена (ограничение остаётся).
- Разбор ссылок на нормы (`app/law/norm_ref.py`) понимает падежные и полные
  названия кодексов («Гражданского процессуального кодекса», «семейного
  кодекса») и сводит их к кодам (`ГПК`, `ГК`, `СК`); порядок шаблонов
  учитывает, что «ГПК» не должен совпасть с «ГК».
- Импорт корпуса норм выполняется отдельно скриптом `backend/scripts/import_laws.py`
  (offline, strict: allowlist кодов/источников, проверка дат/HTML/injection, дедуп,
  атомарная запись JSONL, отчёт без текстов норм). Построение/проверка индекса —
  отдельные CLI (`rebuild_laws_index.py`, `eval_law_retrieval.py`,
  `import_laws.py`, `law_coverage.py`), не часть runtime API.

### 6.3 Draft pipeline: что подключено

Подключено в runtime:
- preflight (`app/answer_contract/draft_preflight.py`) через `DraftService`/API;
  блокирующий `PREFLIGHT_BLOCKED` не подменяется успешной генерацией и
  проверяется отдельно от verification;
- маршрутизация секций (`app/draft_orchestrator/router.py`) в `draft_agent`;
- контекстный бюджет/лимиты/классификация генерации (`app/llm/context_budget.py`,
  `output_budget.py`, `generation_status.py`);
- генерация через `LLMProvider` + rules-секции;
- verification после генерации;
- гейт выгрузки DOCX (`app/services/export_gate.py`) в маршруте
  `POST /api/drafts/{draft_id}/export-docx`.

Есть как модули, но не подключено в runtime draft-контура:
- `app/draft_orchestrator/repair.py`;
- `app/draft_orchestrator/cross_section.py`/`document_audit.py` как отдельный этап;
- `app/verification/source_integrity.py` как самостоятельный этап в `DraftService`;
- `app/llm/generation_metrics.py`, `app/draft_orchestrator/section_plan.py`.

### 6.4 Паспорт из иска и правовое обоснование

- `app/drafting/passport_from_claim.py` детерминированно извлекает паспортные
  данные из текста иска (стороны, суд, предмет, цена, дата подачи, договор,
  требования, правовое основание) только по явно найденным фрагментам; пробелы
  помечаются как `ТРЕБУЕТ ПРОВЕРКИ СПЕЦИАЛИСТОМ`, значения не придумываются.
- `extract_passport_from_claim()` возвращает источники полей/фрагменты и
  `completeness_report()`; `to_claim_data()` формирует данные для конструктора
  иска с пометкой автосборки.
- Правовое обоснование из иска извлекается как ссылки на нормы (`legal_basis`)
  с фрагментом и `document_id`; применение нормы остаётся предметом проверки
  специалиста.
- Интеграция: `app/drafting/claim_draft.py` при отсутствии паспорта пытается
  собрать автопаспорт из документа, похожего на иск (`find_claim_document`);
  отчёт сохраняется в `auto_passport_from_claim` и требует проверки человеком.

### 6.5 Verification: пошлина, идентификаторы, оценка доказательств

- Редакция госпошлины выбирается по дате подачи/рассмотрения (явная дата из
  дела/метаданных проверки, напр. `filing_date`); при отсутствии даты проверка
  редакции пошлины не делает вывод (честный пропуск, без угадывания). Логика
  в `app/verification/engine.py` / `resol_checks.py` / `state_fee.py`.
- `RESOL_NO_ID` (идентификаторы сторон в резолютивной части): для организаций/
  ИП отсутствие ИНН/ОГРН помечается; для физлиц замечание поднимается в узком
  случае однофамильцев (риск смешения), с дедупликацией срабатываний.
- Оценка доказательств: `app/verification/evidence_assessment.py` проверяет
  признаки оценки по ст. 67 ГПК РФ (относимость, допустимость, достоверность,
  достаточность по совокупности), ловит подмену позиции стороны доказательством
  и отсутствие оценки заключения эксперта наравне с другими доказательствами
  (ч. 3 ст. 86 ГПК РФ). Модуль не выносит судебную оценку, а формирует вопросы/
  таблицу покрытия критериев. `DraftAgent` добавляет инструкцию по оценке
  доказательств в промпт секций; `VerificationEngine` включает результат в
  `assessment`/issues отчёта.
- Проверки сумм в резолютивной части (`app/verification/resol_checks.py`):
  `RESOL_AWARD_EXCEEDS_CLAIM` — взыскано по существу больше цены иска;
  `RESOL_TOTAL_MISMATCH` — строка «Всего» не сходится с суммой пунктов
  (с расходами или без них). Цена иска берётся из явной строки «цена иска»,
  а если её нет — из суммы требований просительной части
  (`app/drafting/requirements.py`); пошлина, издержки, моральный вред и штраф
  в цену иска не входят. При подтверждённом частичном возврате займа
  требованием считается остаток долга, а не первоначальная сумма.
- Утверждения по материалам (`app/verification/claims.py`): суммы и даты
  ищутся в документах дела. Ссылка на источник несёт `document_id`,
  `page_number` (только когда страница определяется однозначно) и
  `provenance_complete`; цитата без `document_id` не даёт статус `SUPPORTED`
  и помечается для проверки. Даты сравниваются в нормализованной форме:
  `12.07.2025` совпадает с «12 июля 2025 года». Даты нормативных актов
  (законы, постановления, редакции) из проверки по материалам исключаются —
  их проверяет корпус норм. Если `event_date` не извлечён в нормализованных
  фактах, `case_trace_context` может взять дату из цитаты доказательства/факта
  или из упоминания события в тексте (fallback для проверки, не подтверждение
  факта человеком).
- Привязка статьи к кодексу (`app/verification/legal_refs.py`, разбор в
  `_laws_in` из `app/verification/engine.py`): код берётся из явного токена
  («ст. 807 ГК РФ»), а если его нет — из ближайшего предшествующего кодекса в
  том же предложении/абзаце. Глобального дефолта нет: ссылку с неразрешимым
  кодексом не привязывают к произвольному. Это устранило дефект, когда в
  перечислении «…статьи 807, 809, 810, а также ГПК…» статьи ГК уходили в ГПК,
  а статьи ГПК оставались без кода.
- Реестр редакций норм (`app/services/norm_editions.py`,
  `data/law_editions/registry.json`): `lookup()` возвращает запись только при
  `confirmed=true`, явном источнике (`name` + `url_or_id`) и попадании даты в
  `effective_from/effective_to`. Пустой реестр ничего не подтверждает, поэтому
  `NORM_EDITION_UNVERIFIED` сохраняется по умолчанию. Реестр фиксирует ручное
  подтверждение и не является юридической проверкой (`docs/law_editions.md`).
- Провенанс цитат секций (`app/drafting/citation_contract.py`,
  `enrich_section_citations_from_claims`): `document_id/page/paragraph`
  переносятся из `claims[].evidence[]` только при однозначном совпадении,
  заполненные поля не перезаписываются, новые цитаты не создаются. Подключено
  в structured-output пути под флагом `draft_structured_output_enabled`
  (по умолчанию выключен), поэтому без включения флага citations остаются
  строками — провенанс тогда только в `claims[].evidence[]`.

### 6.6 Карточки, автосборка и UI

- `pipeline.html/js` — карта конвейера/лестница этапов по данным `/api/cards`.
- `practice.html/js` — просмотр аналитики практики судьи (`/api/practice/judge`).
- `POST /api/cards/autobuild` (`app/api/routes/cards.py`) строит карточки из
  `EvidencePack` детерминированно (`app/cards/autobuild.py`): только payload'ы
  из уже извлечённых фактов, source_refs с привязкой к документу/странице/якорю/
  цитате; сохранение через `CardService.autobuild_from_pack()`. OCR/ASR не
  запускает, LLM не использует.
- UI и API не содержат действия «утвердить решение»; подтверждение карточек —
  рабочее действие с проверками (источники/needs_check/подтверждённые основания).

### 6.7 Практика и безопасность текста

- `app/rag/safe_text.py` нейтрализует активную разметку/управляющие символы
  (Markdown/HTML/опасные URI/невидимые символы) перед попаданием непроверенного
  текста практики в prompt или аналитический payload; содержимое не
  переписывается «по смыслу», а очищается консервативно.
- Импорт практики (`scripts/import_practice.py`) принимает только записи с
  проверяемым источником; неполные/неофициальные без подтверждения отклоняются.

### 6.8 Корреспондент: harvest, readiness, retention

- `correspondent/harvest.py` — сбор публичной практики адаптерами контура Б в
  knowledge-пакет exchange (без сети адаптеры возвращают disabled; живая сеть
  только через явный сетевой режим с ограничениями fetcher/allowlist).
- `correspondent/readiness.py` — машинно-читаемая проверка готовности (без сети).
  Для сетевого режима требует явное подтверждение `CORRESPONDENT_NETWORK_ACK=yes`;
  значение ключа exchange в отчёт не попадает.
- `correspondent/retention.py` — ротация exchange: удаляет только старые
  терминальные записи (done/failed/expired) по `keep_days`/порогам, поддерживает
  dry-run; активные/свежие записи не трогает.
- Пакет знаний (`bundle.py`) может нести `case_no` (номер дела) как реквизит
  практики/источника; передача материалов конкретного дела в задание контуру Б
  по-прежнему запрещена границей §2.

### 6.9 Контракты и кодировка

- `tests/test_openapi_contracts.py` фиксирует OpenAPI-контракты; описание и
  правила обновления — `docs/API_CONTRACTS.md`.
- `tests/test_encoding_guard.py` — страж кодировки (BOM/CRLF/моджибейк/U+FFFD и
  повреждённые маркеры) для ключевых текстовых артефактов; правила —
  `docs/ENCODING.md`.

### 6.10 Criminal contour

Отдельный выключенный по умолчанию контур (`CRIMINAL_ENABLED=false`).
Маршрут анализа не заменяет гражданский draft и не выносит решений о виновности.
Подробности: `docs/criminal/ARCHITECTURE.md`, `docs/criminal/LEGAL_LIMITS.md`.

### 6.11 Финальная выгрузка DOCX

`app/services/export_gate.py` разделяет режимы по праву выгрузки, а не по
содержимому файла:

- `mode=draft` не блокируется: это рабочая копия с юридическим
  предупреждением в самом документе;
- `mode=final` требует `verification.status=PASS`, отсутствия CRITICAL и HIGH,
  неподтверждённых утверждений, блокирующих пробелов, свежего отчёта проверки
  (не `stale`) и статуса проекта `ACCEPTED` (проект принят человеком);
- при отказе — HTTP 409, `{"detail": {"code": "final_export_blocked",
  "reasons": [...]}}` (до пяти причин по-русски); файл не формируется.

### 6.12 Установочный комплект и Docker (локальная поставка)

- В `installer/` есть сборка Windows-комплекта «Помощник в суде» 1.1.0
  (`installer/build.ps1`, `installer/README.md`): Inno Setup + portable ZIP,
  embeddable Python, runtime/backend/frontend/corpus/scripts. `license.lic` и
  реальные материалы дел в комплект не входят.
- Docker-развёртывание для локальной проверки описано в `docs/DEPLOY_DOCKER.md`
  (`docker-compose.yml`, Dockerfile backend/frontend). Это не production-контур.
  Чек-лист приёмки установщика — `docs/INSTALL_ACCEPTANCE.md`.
- `installer/build.ps1` копирует в `stage/backend/data` справочник норм
  (`data/laws/*.json`) и реестр редакций (`data/law_editions/registry.json`);
  без этого установленное приложение не находило статьи и не подтверждало
  редакции.

### 6.13 Официальные редакции норм

- `backend/scripts/sync_official_editions.py` — read-only синхронизация с
  официальным API `actual.pravo.gov.ru` (`/api/ebpi/`): ГК ч. 1–4, ГПК, СК,
  НК ч. 1–2; выбор официальной полной редакции на дату `--as-of` или
  актуальной; JSONL + manifest вне git; запись в реестр только по явному
  `--confirm-official`.
- `backend/data/law_editions/registry.json` — подтверждённые записи
  (`NormEditionRecord`: code, article, edition_label, effective_from/to,
  source, confirmed/confirmed_at). Данные, а не юридическое заключение:
  подтверждение оператора относится к свеке с официальным API.
- `LawRegistry.load(..., editions_registry_path=...)` применяет реестр:
  подтверждённая статья существует, `edition_verified=True`, периоды
  действия проверяются в `Norm.is_in_force(as_of)` (несколько редакций —
  несколько периодов). Подключено в `verification/engine.py` и
  `services/legal_sources.py`; путь `LAW_EDITIONS_REGISTRY_PATH`.
- Дата редакции по-прежнему обязательна: при неразрешённой дате события/
  подачи проверка остаётся fail-closed (`NORM_EDITION_UNVERIFIED`).
  `case_trace_context.py` разбирает числовые и русские даты, не выбирает
  дату при конфликте дат во фрагменте, передаёт `filing_date` дела в
  `procedural_dates`.
- При загрузке корпуса законов (`backend/app/corpus/_load_corpus`) проверенная
  запись имеет приоритет над непроверенной (если для одной нормы есть обе) —
  это правило загрузки корпуса, а не юридическое подтверждение редакции.
- Пакет для юридической приёмки реестра заказчиком: `docs/LEGAL_ACCEPTANCE_PACKAGE.md`
  (сводка, выборка ключевых норм, пустая форма решения; подпись/решение
  остаются за заказчиком).

## 7. Ограничения и незавершённое (честно)

- Production-готовность не заявлена: нет полноценной authz/аудита
  действий пользователя/шифрования данных на диске/закрытых ops-процессов.
- Корпус норм/практики может быть неполным; импорт практики принимает только
  записи с проверяемым источником и отклоняет неполные/неофициальные без
  подтверждения.
- Gold-приёмка уголовных дефектов требует human-gold; до него
  `claims_allowed=false`.
- Качество поиска норм измерено для лексического BM25
  (`scripts/eval_law_retrieval.py`, `artifacts/retrieval_eval.json`) и для dense-режима
  на Kaggle GPU (2026-12-17, `BAAI/bge-m3`, sentence-transformers, Tesla T4,
  corpus 2820 / chunks 5961 / sample 300 / seed 42, тот же протокол): recall@1 0.670,
  recall@5 0.897, recall@10 0.930, MRR 0.765 против BM25 0.393 / 0.627 / 0.707 / 0.489
  (см. [`docs/DENSE_EVAL_RESULTS.md`](./DENSE_EVAL_RESULTS.md),
  `artifacts/retrieval_eval_dense_gpu.json`). Оговорки: корпус official-unverified
  (не подтверждённые редакции), self-retrieval по title, не human-gold; числа зависят
  от железа/версий библиотек. На CPU-стенде полный dense-прогон нецелесообразен
  (попытка 2026-12-16/17: ~3–4 мин на первый батч, оценка ~9–12 часов на корпус,
  остановлен; см. `docs/e2e_stand_v2_update_2026-12-17.md`). При mock/недоступном
  провайдере `scripts/eval_law_retrieval_dense.py` завершается отказом (exit 2) и
  метрик не пишет, чтобы mock-эмбеддинги не выдавались за семантический поиск.
- Официальные постатейные источники редакций ГК/ГПК и источник СК РФ не
  подтверждены: реестр редакций (`data/law_editions/registry.json`) пуст, и
  вписать туда записи без источника нельзя.
- E2E на RTX 3050 — тестовый стенд, не production (см. `docs/VM_E2E_STATUS.md`):
  корпус норм на стенде неполный (нет части ГК/ГПК), сборка ВМ местами отстаёт
  от репозитория; локальные файлы нельзя заливать целиком без merge/бэкапа.
- Автопаспорт из иска и извлечённое правовое обоснование — вспомогательные
  детерминированные подсказки: они требуют проверки человеком и не заменяют
  полноценный паспорт/юридическую квалификацию.
- Автосборка карточек строит черновые карточки из уже извлечённого EvidencePack;
  она не выполняет OCR/ASR и не подтверждает факты/нормы сама.
- Оценка доказательств в отчёте verification — проверка наличия критериев/рисков
  формулировок, а не судебная оценка доказательств.
- Автоподстановка `as_of` в `DraftService` не подключена; дата редакции пошлины
  берётся только из явной даты подачи/рассмотрения, а не из произвольных дат текста.
- `DRAFT_STRUCTURED_OUTPUT_ENABLED` на тестовом стенде v2 не включался (значение
  по умолчанию `false`); локально набор тестов со значением `true` проходил,
  но на стенде новой генерацией с реальной моделью это не проверялось.
- Публичная демонстрация/публикация материалов дела запрещена правилами
  проекта; демо-данные должны быть синтетическими или безопасно подготовленными.

## 8. Историческая справка

Разделы о ранних фазах, experiment/v6/v7 и пошаговой эволюции сохранены в
git-истории и предыдущих ревизиях документа. Этот файл фиксирует фактическую
архитектуру на срезе выше; при расхождении с кодом приоритет у кода и тестов.

## 9. Модуль-сборщик материалов (collector)

Оба модуля (collector, evidence) не меняют главный инвариант: система готовит проект, человек проверяет.

Отдельный offline-модуль для сбора материалов на другой машине (collector-машина), чтобы локальная машина CourtDraft не подтягивала источники неконтролируемо. Передаётся только обезличенный `request.json` (без ПДн и без материалов дела); фактические файлы собираются и упаковываются на стороне сборщика.

Формат пакета:

```text
<package>/
  request.json      # обезличенный запрос (schema_version, request_id, items[])
  manifest.json     # манифест пакета (package_id, request_id, items[])
  files/            # собранные файлы
```

CLI (`backend/scripts/collector_package.py`): `init-request`, `init-package`, `add`, `fetch`, `verify`, `stage-import`.

- `init-request` создаёт шаблон `request.json` (только `item_id/kind/query`, без ПДн).
- `init-package` создаёт каталог пакета (`files/`, `manifest.json`) и копирует `request.json`.
- `add` фиксирует результат по пункту запроса: `collected` (копирует файл в `files/`, считает SHA-256, записывает `source_url/retrieved_at/content_type`, ставит `verified=false`) или `not_found`/`skipped`.
- `fetch` скачивает материал только по `https`-URL из allowlist хостов (по умолчанию `pravo.gov.ru`, `publication.pravo.gov.ru`, `vsrf.ru`; расширяется `--allow-host`), сохраняет файл в `files/` и записывает метаданные в manifest (`verified=false`, требуется проверка специалистом). Другие источники/схемы отклоняются.
- `verify` проверяет целостность и происхождение: соответствие `request_id`, наличие пунктов в `request.json`, безопасность имени файла, допустимое расширение, наличие файла, совпадение SHA-256, `source_url` из allowlist.
- `stage-import` выполняет `verify` и только затем копирует `manifest.json`, `request.json` и собранные файлы в локальный inbox (`data/collector/inbox/<package_id>` по умолчанию), формируя `import_report.json` со статусом `staged`. Автоиндексации/автоимпорта в дело нет; использование — после ручной проверки.

Ограничения: скрипт не обходит антибот/капчу; сетевой доступ есть только у команды `fetch` и только в рамках allowlist.

## 10. Модуль улик (evidence)

Модуль для индексации и поиска фрагментов доказательств по делу. Единица индекса — фрагмент с обязательной привязкой к источнику и таймкоду: `source_path` + `sha256`, для `video`/`audio` обязателен `start_ms` (опционально `end_ms`), для страниц/кадров — `page_or_frame`; формируется `source_ref` (`#t=...ms` / `#p=...`).

API (локальный контур дела):
- `POST /api/cases/{case_id}/evidence/index` — upsert фрагментов индекса (`items[]`, для каждого обязателен `vector`).
- `POST /api/cases/{case_id}/evidence/search` — поиск по вектору запроса (`vector`, `top_k`) в пределах дела.

Хранение MVP: локальный JSON-индекс `data/evidence/<case_id>.json` (payload фрагмента + вектор). Реализация: `app/evidence/models.py` (контракт фрагмента/валидация), `app/evidence/index.py` (upsert + cosine-search), `app/api/routes/evidence.py` (API).

Ограничения MVP: нет автонарезки/автосегментации медиа, нет реального мультимодального эмбеддера (векторы передаёт вызывающая сторона), поиск векторный по заранее подготовленным фрагментам; найденный фрагмент — кандидат для проверки специалистом, а не подтверждённый факт.
