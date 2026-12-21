# CourtDraft AI — бриф фактического состояния проекта (для внешней модели)

Дата документа: 2026-12-09  
Git HEAD (на момент подготовки): `98ee20c565879278682c266c1deb8850237fdf7e` (2026-12-09, `git rev-parse HEAD` / `git log -1 --date=short`)  
Целевой читатель: внешняя модель-аналитик/архитектор, не имеющая доступа к репозиторию.  
Целевой файл: `docs/PROJECT_RELEASE_AND_PATENT_BRIEF.md`.

---

## 0. Как читать этот документ

- **Роль читателя:** внешняя модель-аналитик/архитектор. Задача — оценить путь к состоянию, при котором возможна ограниченная эксплуатация после закрытия P0/P1, и направления для патентования; текущая готовность к эксплуатации не заявляется.
- **Правила чтения:** документ содержит только проверенные факты из репозитория на указанную дату. Неизвестное, непроверенное или зависящее от внешней среды помечено как `ТРЕБУЕТ ПРОВЕРКИ`.
- **Не додумывать:** отсутствие упоминания функции означает «не подтверждено этим документом», а не «отсутствует». Любые выводы о качестве/безопасности/готовности допустимы только с опорой на приведённые источники.
- **Это не обещания и не план релиза владельца.** Матрица готовности и roadmap — аналитическая оценка по фактам репозитория; приоритеты и решения по эксплуатации принимает владелец (раздел 14).
- **Юридическая оговорка:** документ не является юридическим заключением, патентной заявкой или инструкцией по эксплуатации в production. Раздел 13 — техническая подготовка к разговору с патентным поверенным.

---

## 1. Что это за продукт

CourtDraft AI — локальная (local-only) система подготовки **проекта** судебного акта по материалам гражданского дела и протоколу судебного заседания. Система извлекает факты/доказательства из документов, формирует черновик по секциям, проверяет цитаты и помечает неподтверждённое; финальное решение принимает человек.

**Главный принцип продукта:** «ИИ готовит проект. Человек проверяет и принимает решение.» (источники: `AGENTS.md`, `README.md`).

**Ключевые режимы/ограничения:** local-only, без облачных LLM/embedding API (`AGENTS.md`: запрет п.44; `.env.example`: `ALLOW_CLOUD_LLM=false`, комментарий «никаких облачных LLM/embedding API»; `README.md`: локальная работа на своём компьютере). Система не должна выносить готовый судебный акт и не должна утверждать решение автоматически.

---

## 2. Пользовательский сценарий end-to-end

Сценарий ниже описан по коду/документации (фактические точки входа в скобках). Полный проход на реальной RTX 3050 в этом окружении не выполнялся (`ТРЕБУЕТ ПРОВЕРКИ`).

1. **Запуск/проверка.** Оператор запускает backend (`scripts/start.ps1`, uvicorn `app.main:app` на `127.0.0.1:8000`) и при наличии UI открывает frontend (`frontend/index.html`, статический JS; README также упоминает Vite dev `:3000` — фактический dev-flow фронта `ТРЕБУЕТ ПРОВЕРКИ`). Проверка: `scripts/health.ps1` / `GET /api/health` (`backend/app/api/routes/system.py`, `backend/app/services/health_service.py`).
2. **Создание дела и загрузка материалов.** API: `backend/app/api/routes/cases.py` (+ схемы `backend/app/schemas/*`, сервисы `case_service.py`, `document_limit.py`, `storage/*`). Файлы сохраняются локально (`.env.example`: `STORAGE_DIR`, `DOCUMENTS_DIR`).
3. **Ingestion/извлечение фактов и evidence.** Парсинг/чанкинг/извлечение: `backend/app/ingestion/*`, `backend/app/services/case_evidence_ingestion.py`, `evidence_link_builder.py`, `source_span_resolver.py` и др. Результат — сущности дела/evidence/facts/spans в БД (`backend/app/models/entities.py`, `backend/app/db/*`).
4. **Подготовка проекта акта.** Draft: `backend/app/api/routes/drafts.py` -> `backend/app/services/draft_service.py` -> `backend/app/agents/draft_agent.py`. Preflight проверяет evidence/coverage/law context и может блокировать генерацию (`backend/app/answer_contract/draft_preflight.py`, `docs/architecture.md` 5e). Роутер секций RULES/MODEL/SKIP: `backend/app/draft_orchestrator/router.py`.
5. **Проверки/верификация.** `backend/app/verification/*` (claims, source/evidence integrity, legal refs, norms, numbers, leakage, gaps и др.). Неподтверждённое должно становиться gap/маркером `ТРЕБУЕТ ПРОВЕРКИ` (AGENTS.md). Фактическое поведение на реальных прогонах — `ТРЕБУЕТ ПРОВЕРКИ`.
6. **Проверка человеком.** Пользователь читает проект, gaps, цитаты/источники, принимает решение, правит текст. Система не утверждает акт автоматически (`AGENTS.md`, README).
7. **Экспорт.** DOCX export: `backend/app/services/export_docx.py`, route в `drafts.py` (`/export/docx` по README/коду). Формирование финального юридически значимого документа — действие человека.

---

## 3. Архитектура (фактические компоненты)

### 3.1 Компоненты и пути

| Компонент | Фактический путь(и) | Назначение (по коду/докам) |
|---|---|---|
| API (FastAPI) | `backend/app/main.py`, `backend/app/api/routes/*.py` | HTTP API. 18 route-модулей (кроме `__init__`): `agents,audit,auth,case_knowledge,cases,claims,core,criminal,demo,distillation,drafts,facts,feedback,hitl,masking,passport,speech,system`. |
| Сервисы | `backend/app/services/` (35 py-файлов) | Кейсы, ingestion jobs, evidence links, draft service, export, verification helpers, CKB и др. |
| LLM-провайдеры | `backend/app/llm/base.py`, `mock.py`, `ollama_provider.py`, `openai_provider.py`, `model_router.py`, `context_budget.py`, `output_budget.py`, `generation_status.py`, `generation_metrics.py` | Абстракция LLM; mock/ollama/openai; бюджеты/статусы. |
| Embeddings/RAG | `backend/app/rag/` (`chunker.py`, `retriever.py`, `store.py`, `hybrid.py`, `bm25.py`, `legal_refs.py`, `embedding_provider.py`), `backend/app/embeddings/` | Чанкинг, гибридный retrieval, store, эмбеддинги. |
| Ingestion | `backend/app/ingestion/` (`parser.py`, `chunker.py`, `facts.py`, `case_aggregator.py`) | Разбор документов, чанки, извлечение фактов. |
| Verification | `backend/app/verification/` (rules + checks) | Детерминированные/правиловые проверки черновика и данных. |
| Draft orchestration | `backend/app/agents/draft_agent.py`, `backend/app/draft_orchestrator/*`, `backend/app/answer_contract/draft_preflight.py`, `backend/app/drafting/*` | Preflight, router RULES/MODEL/SKIP, генерация секций, сборка, аудит (часть не подключена в runtime — см. 3.3). |
| Модели/БД | `backend/app/models/entities.py`, `ckb.py`, `hardware.py`; `backend/app/db/*`; `backend/alembic/` (14 миграций) | SQLAlchemy модели, репозитории, миграции. |
| Storage | `backend/app/storage/paths.py`, `backend/app/services/export_docx.py`, `data/*` | Локальные файлы дел/демо/аудита/ранов. |
| Frontend | `frontend/index.html`, `app.js`, `styles.css`, `masking.js`, `passport.js` | Статический UI (без `package.json`). |
| Скрипты | `scripts/*.ps1`, `scripts/*.py`, `scripts/kaggle/*`, `scripts/relevance/*` | start/stop/health/install, eval/diagnostics, kaggle bundle/runner, CKB backup/restore/benchmark. |
| Конфиг | `backend/app/config.py`, `.env.example`, `docker-compose.yml` | Настройки, режимы mock/real, local-only параметры. |

### 3.2 ASCII-схема (упрощённо)

```text
[User/Operator]
   |  (browser/UI или API)
   v
[Frontend static UI] --HTTP--> [FastAPI app/main.py + api/routes/*]
                                      |
                                      +--> [services/*] (case/draft/export/jobs/ckb)
                                      |      |
                                      |      +--> [ingestion/*] -> [DB entities + local storage]
                                      |      +--> [rag/* + embeddings/*] -> [Qdrant memory/server or local]
                                      |      +--> [draft_agent + draft_orchestrator + answer_contract]
                                      |      |      |
                                      |      |      +--> [LLM provider: mock | ollama | openai*]
                                      |      |      +--> [verification/* rules/checks]
                                      |      +--> [audit/logs/data/runs]
                                      |
                                      +--> [DB: SQLite (dev default) or PostgreSQL]
                                      +--> [Local FS: data/cases, data/audit, data/runs]
```

`*` `openai_provider.py` и `LLM_PROVIDER=openai` присутствуют в коде/конфиге (`backend/app/llm/openai_provider.py`, `.env.example`), но AGENTS.md запрещает облачные LLM/embedding API; фактическое использование в релизном контуре — `ТРЕБУЕТ ПРОВЕРКИ` / должно быть исключено политикой.

### 3.3 Что mock, что реально

| Область | Факт | Статус доказанности |
|---|---|---|
| Переключение режимов | Только через `.env` (`LLM_PROVIDER`, `EMBEDDING_PROVIDER`, `OLLAMA_ENABLED`, `APP_ENV` и др.). | Подтверждено `.env.example`, `AGENTS.md`, `backend/app/config.py`. |
| Mock режим | `MockLLMProvider` / mock embeddings. | Подтверждено кодом `backend/app/llm/mock.py`, `backend/app/rag/embedding_provider.py` (по структуре), тестами. |
| Ollama/локальная модель | `OllamaProvider` есть; `.env.example` содержит runtime-профиль для RTX 3050 (`qwen3.5:4b`). | Код/конфиг подтверждены; реальный прогон на RTX 3050 в этом окружении `ТРЕБУЕТ ПРОВЕРКИ`. |
| Embeddings local | `EMBEDDING_PROVIDER=local`, `EMBEDDINGS_OPTIONAL=true` по `.env.example`. | Конфиг подтверждён; наличие/качество модели на целевой машине `ТРЕБУЕТ ПРОВЕРКИ`. |
| Qdrant | `QDRANT_MODE=memory|server` (`.env.example`, `docker-compose.yml`). | Подтверждено конфигом; production-like server режим `ТРЕБУЕТ ПРОВЕРКИ`. |
| DB | SQLite по умолчанию для dev при пустом `DATABASE_URL`; PostgreSQL через `DATABASE_URL`/docker-compose. | Подтверждено `.env.example`, `docs/architecture.md`, `docker-compose.yml`. |
| Draft repair/cross-section/document_audit/source_integrity wiring | По `docs/architecture.md` (5e): repair/cross-section audit/source_integrity есть как код, но в runtime DraftService/verify_draft не подключены/частично не подключены. | Утверждение проекта в `docs/architecture.md`; точечная кодовая перепроверка wiring `ТРЕБУЕТ ПРОВЕРКИ`. |
| Cloud LLM | Код openai provider есть; политика local-only запрещает облако. | Риск конфигурации: `ТРЕБУЕТ ПРОВЕРКИ`. |
| CKB | Feature flag off, mode off; router существует, но CKB не в production path. | `.env.example`, `docs/testing/CKB_GATE4_DECISION.md`, `backend/app/api/routes/case_knowledge.py`. |
---

## 4. Что реализовано и подтверждено

Факт и подтверждение рядом. Неподтверждённое не выдаётся фактами в production.

| Компонент | Что есть (факт) | Чем подтверждено |
|---|---|---|
| Конфигурация/окружение | `.env.example`, `docker-compose.yml`, `backend/pyproject.toml`, скрипты start/stop/health/install. | Файлы в репо/`scripts/`; README. |
| Backend API | FastAPI app, 18 route-модулей, health endpoint. | `backend/app/main.py`, `backend/app/api/routes/*`, README. |
| Модель данных | SQLAlchemy модели (`entities.py`, `ckb.py`, `hardware.py`), 14 Alembic миграций. | `backend/app/models/*`, `backend/alembic/versions/*`. |
| LLM abstraction | `LLMProvider` + mock/ollama/openai, budgets/status/router. | `backend/app/llm/*`. |
| RAG/ingestion | chunker/retriever/store/hybrid/bm25/legal_refs + ingestion parser/chunker/facts/case_aggregator. | `backend/app/rag/*`, `backend/app/ingestion/*`. |
| Draft pipeline | preflight, router, draft agent, draft service, export docx. | `backend/app/answer_contract/draft_preflight.py`, `backend/app/draft_orchestrator/router.py`, `backend/app/agents/draft_agent.py`, `backend/app/services/draft_service.py`, `backend/app/services/export_docx.py`. |
| Verification | Набор правил/проверок (claims, evidence integrity, source span, legal refs, norms, numbers, leakage, gaps и др.). | `backend/app/verification/*` (36 py-файлов). |
| CKB (non-production) | Модели/репозитории/сервисы/route `case_knowledge.py`, feature flag off, GATE 4 decision. | `backend/app/models/ckb.py`, `backend/app/services/ckb/*`, `docs/testing/CKB_GATE4_DECISION.md`, `.env.example`. |
| Тесты (статический факт) | 385 файлов `backend/tests/test_*.py`, ~4003 тест-функции (приблизительно подсчёт по `def test_`). | Подсчитано скриптом по дереву `backend/tests` (2026-12-09). |
| Тесты (runtime collect) | `pytest --collect-only -q` завершается `ERROR tests/test_v7_diagnostics.py`; запуск с `--ignore=tests/test_v7_diagnostics.py` дал `Interrupted: 13 errors during collection` (CKB SQLAlchemy table already defined). Точный collect-count `требует проверки` в чистом окружении. | Команда в `backend/` (2026-12-09). |
| Encoding test | `python -m pytest tests/test_docs_encoding.py -q` — FAILED (`MemoryError`) на файле `docs/FULL_SOURCE_CODE.md` (~16 MB). | Зафиксирован запуск 2026-12-09. Не относится к продуктовым тестам. |
| Draft evaluation artifacts | v5/v6 postrun/compare, runbook/spec/preregistration, val contamination assessment. | `artifacts/kaggle/v15_output_v6/postrun.md`, `compare_v5_v6.md`, `docs/evaluation/V15_*`. |

### 4.1 Покрытие тестами по доменам (по именам файлов)

| Домен/зона | Кол-во файлов (по имени файла) | Примеры |
|---|---:|---|
| Draft | 19 | `test_draft_service_e2e.py`, `test_draft_preflight.py`, `test_draft_agent_operative.py`, `test_drafts_preflight_api.py` |
| Verification | 7 | `test_norm_chain_verifier.py`, `test_verification_law_forms.py`, `test_verify_draft_citations.py` |
| RAG | 7 | `test_rag.py`, `test_rag_laws.py`, `test_rag_filters.py` |
| CKB | 34 | `test_ckb_shadow_merge.py`, `test_ckb_merge_parity.py`, `test_ckb_security.py`, `test_ckb_e2e.py` |
| API | 10 | `test_api_health.py`, `test_api_cases.py`, `test_drafts_preflight_api.py` |
| Security-named | 1 | `test_ckb_security.py` (тема файла auth/access/rbac вокруг CKB) |
| Ingestion | 4 | `test_ingestion.py`, `test_case_evidence_ingestion_jobs.py` |
| Evidence | 15 | `test_evidence_integrity.py`, `test_evidence_links.py`, `test_source_span_resolver.py` |
| Eval/benchmark | 13 | `test_eval_v15_report.py`, `test_eval_harness.py`, `test_draft_scorer.py` |
| Norm chain | 1 | `test_norm_chain_verifier.py` |

Ограничение: классификация по имени эвристическая.

---

## 5. Экспериментальные данные draft (v5/v6)

Источники: `artifacts/kaggle/v15_output_v6/postrun.md`, `artifacts/kaggle/v15_output_v6/compare_v5_v6.md`, `docs/evaluation/V15_DRAFT_RESULT_V5.md`.

### 5.1 Что сравнивалось

- 9 draft-задач: 5 eval (`gold-case-2-101-2025-draft-01`, `lora-case-038/039/044/045`) + 4 val (`lora-case-033/034/035/037`). Val contamination не исключена; quality claims по val запрещены prereg (`V15_V6_PREREGISTRATION.md`).
- 5 режимов: `baseline`, `schema`, `schema_example`, `constrained`, `evidence_pack`.
- v6 прогон: Kaggle kernel `orel1986/courtdraft-drtulu-eval-v15`, Version 8, COMPLETE, артефакт в `artifacts/kaggle/v15_output_v6/`.

### 5.2 Сводные метрики машин (v6 postrun)

| Режим/arm | Verdict | Draft cov | Cov+cit | Fact hit | Citation precision | Halluc avg | JSON/Schema/Wrapper |
|---|---|---:|---:|---:|---:|---:|---:|
| baseline | FAIL | 16.67% | 16.67% | 16.67% | 60.87% (14/23) | 0.7561 | 92.68/90.24/100.00 |
| schema | PASS | 61.11% | 61.11% | 61.11% | 82.93% (34/41) | 0.5854 | 100/100/100 |
| schema_example | FAIL | 27.78% | 27.78% | 27.78% | 75.00% (24/32) | 0.3659 | 95.12/95.12/100 |
| constrained | PASS | 33.33% | 33.33% | 33.33% | 80.00% (28/35) | 0.5366 | 100/100/100 |
| evidence_pack | PASS | 33.33% | 33.33% | 33.33% | 80.00% (24/30) | 0.3659 | 97.56/97.56/100 |

Compare v5→v6 (`compare_v5_v6.md`): `overall_verdict=PASS`, 25/25 checks pass, 0 no_data, `changed_count=0` по 32 non-draft id для всех 5 режимов. Это означает отсутствие регрессии по guard/non-draft метрикам, а не качество ответов.

### 5.3 Наблюдения по кейсам

- `case-044`: strict coverage 0.5 в 4/5 режимов (baseline 0.0); в цитате из `01_claim` присутствуют и сумма долга `9 918,68 руб.`, и госпошлина `400 руб.` (это не подмена суммы). F2 — процессуальный факт (отказ от иска/протокол), он не подтянут, поэтому потолок 0.5.
- `case-045`: просадка 1.0 -> 0.0 в `constrained` и `evidence_pack`; baseline/schema сохранили 1.0.
- `gold-case-2-101-2025`: run_error/OOM из v5 не повторился (0 run_error). Strict coverage по режимам 0.0/1.0/0.5/0.5/0.0 (baseline/schema/schema_example/constrained/evidence_pack), качество неоднородное.
- Non-draft: 32/32 без регрессии answer/metrics.

### 5.4 Ограничения (не quality claims)

- `claims_allowed=false` (см. `V15_GOLD_ADJUDICATION_PROTOCOL.md`, `V15_CLAIMS_GUARD_CHECK.md`, V7 prereg).
- Draft gold/adjudication для 9 кейсов — `pending_human`.
- Val contamination: проверено по metadata, но очистка от повторяющихся (семья/типовые контексты) в данных UNVERIFIED (`docs/evaluation/V15_VAL_CONTAMINATION_ASSESSMENT.md`).
- Малый N (9 draft, 5 eval), неслепой просмотр по кейсам/режимам; устойчивость на большом пуле `требует проверки`.

---

## 6. CKB (Case Knowledge Base / Wiki) — кандидатный retrieval

- **Что это:** дополнительный candidate-provider retrieval для дел (DB-published snapshot + query + deterministic merge), не новый RAG. Markdown view — производное представление, не source of truth (`docs/architecture/CKB_ADDITIONAL_RETRIEVAL_PATH.md`, `docs/testing/CKB_GATE4_DECISION.md`).
- **Статус:** internal/local `BUILD_ONLY`, GATE 4 = `CONDITIONAL PASS` (`docs/testing/CKB_GATE4_DECISION.md`, 2026-12-06).
- **Feature flags:** `CASE_KNOWLEDGE_WIKI_ENABLED=false`, `CASE_KNOWLEDGE_WIKI_MODE=off`; `ACTIVE` запрещён (`.env.example`).
- **Закрытые merge-решения (D7):** 1A (legacy fallback deprecate->strict), 2A (layer-local приоритет + neutral code), 3 — конфликт `version_id` фиксируется явно в `merge_conflicts`/`metadata_conflicts` с сохранением provenance, merge продолжается; fail-closed только для cross-case/cross-question/некорректного payload, 4B (единообразный label `merged`, `sources` сохраняют provenance) — `docs/testing/CKB_MERGE_DECISIONS_OPTIONS.md`.
- **Ограничения:** `production_eligible=False` в shadow merge (факт/режим по CKB docs), router не mounted/не в production path, нет endpoint/SHADOW/MANUAL_PREVIEW runtime wiring, нет D-011 authz, нет ops backup/restore/retention/runbook (D-013), shared/LAN запрещён (D-014), нет real gold/adjudication (D-012).
- **Вывод:** CKB не влияет на production RAG/DraftService.

---

## 7. Безопасность и приватность

### 7.1 Подтверждённые ограничения

- Local-only по текущей конфигурации (`AGENTS.md`, `.env.example`, `README.md`).
- Персональные данные дел не должны попадать в git/логи/облако (`AGENTS.md`).
- `.env.example`: `PII_ANONYMIZE_DEMO=true`.
- Привязка локального сервера по умолчанию безопасная: `start.ps1` слушает `127.0.0.1:8000`; docker-compose публикует `127.0.0.1:8000:8000` (backend) и `127.0.0.1:3000:80` (frontend), Postgres/Qdrant не публикуются наружу — при внешнем доступе всё равно `требует проверки`.

### 7.2 Риски/долги

| Риск | Факт | Статус |
|---|---|---|
| A-01 Draft IDOR/authz | Draft-эндпоинты без явной principal/ownership guard; доступ по UUID (`docs/security/DRAFT_AUTHZ_REVIEW.md`). | **Critical, owner-approved risk accepted для local-only single-user MVP**. Риск материален при shared/LAN, multi-user, non-localhost API, туннеле/чужом устройстве. |
| A-02..A-08 | Прочие case-scoped/authz вопросы описаны в `DRAFT_AUTHZ_REVIEW.md`. | Не закрыты; актуальный статус смотреть после 2026-12-09 `требует проверки`. |
| PII в tracked artifacts/docs | `docs/security/V15_BUNDLE_PRIVACY_AUDIT.md`: в bundle/eval артефактах найдены ФИО/адрес/телефон/ИНН/дело; маскировка PII не применялась; tracked `artifacts/passport/*` и `artifacts/pii/*` содержат PII-like данные (demo/fixtures по факту). | Высокий риск утечки; перед шарингом необходима scrub/очистка. |
| Tracked `artifacts/passport/*` и runtime-зависимость | `backend/app/api/routes/passport.py:146-147` читает `artifacts/passport/passport_contract.json` и `field_map.json`, иначе HTTP 409; тесты в `scripts/passport_audit.py`/`passport_eval.py` тоже завязаны на них. Простой `git rm --cached` сломает runtime/тесты. | **P1 решение** (безопасность удаления из git?), не просто перемещение. Решение: выделить tracked-source (tracked, вне `artifacts/`) и generated-артефакт (untracked). |
| Секреты | `.env.example` содержит placeholders; `.env` в gitignore. Реальные секреты не подтверждались. | `требует проверки` секрет-сканером. |
| Debug/ошибки | `DEBUG=false` по умолчанию. | `требует проверки`. |

---

## 8. Ops/эксплуатация

Источник: `docs/ops/OPS_READINESS_PLAN.md`, `scripts/*`, `docker-compose.yml`.

### 8.1 Что есть

- Скрипты: `install.ps1`, `start.ps1`, `stop.ps1`, `health.ps1`, `check_site.py` и др. (95 скриптов/файлов в `scripts/` по подсчёту).
- Health-check: `/api/health`, `scripts/health.ps1`.
- Docker compose для postgres/qdrant/backend/frontend (`docker-compose.yml`).
- Логи backend перенаправляются в `.logs/` при запуске через `start.ps1`.

### 8.2 Чего нет / не подтверждено

- Автоматический backup/restore/retention/RPO/RTO/monitoring/alerting/rotation — операционно нет, не проверялся живым циклом (D-013). CKB backup/restore покрыты кодом для draft и помечены `D-013 NOT SOLVED` (см. OPS plan).
- Restore drill не проводился.
- Shared/LAN режим не подтверждается политикой (D-014).
- Production monitoring, SLO, incident/runbook — `требует проверки`.

### 8.3 Целевые RPO/RTO (плановые, не доказаны)

- RPO: <=24ч (ежедневный backup) / <=4ч при частом snapshot перед важным циклом.
- RTO: <=2ч (SQLite, на той машине) / <=4ч (Postgres/docker) / <=8ч (новая машина). Плановые, не SLA.

### 8.4 Минимальные ресурсы

- Разработка: CPU-only, 8 GB RAM, без GPU/Docker (по AGENTS/README/architecture).
- Целевой ML runtime: RTX 3050 на другой машине; реальный прогон здесь не подтверждён.
- Дисковая наблюдаемость: в `docs/architecture.md` фиксировался SSD C: свободно 1.2 GB? (историческая точка среза) — актуальность `требует проверки`.

---

## 9. Тестирование и качество

### 9.1 Факты

- Статически: 385 test files, ~4003 test functions (approx, по `def test_`).
- Runtime collect в текущем окружении нестабилен: `ERROR tests/test_v7_diagnostics.py`; после ignore — 13 CKB collection errors (`Table ... already defined`). Точный счёт `требует проверки` в чистом venv.
- `tests/test_docs_encoding.py` падает с `MemoryError` на `docs/FULL_SOURCE_CODE.md` (~16 MB).
- Полный прогон pytest/ruff/mypy в этой сессии не выполнялся.

### 9.2 Сильные стороны (по наличию тестов)

Draft, preflight, verification rules, evidence links/integrity, ingestion, RAG, CKB, API, auth/access, eval/reporting scripts, export, storage.

### 9.3 Ключевые пробелы (в первую очередь проверять)

| Пробел | Риск/факт |
|---|---|
| `verification/rules/norm_chain_verifier.py` | Прямой файл `backend/tests/test_norm_chain_verifier.py` (24 теста) и сервисные тесты в norm/edition; реальное покрытие свежим прогоном `требует проверки`. |
| `services/case_evidence_ingestion_jobs.py` | Прямой файл `backend/tests/test_case_evidence_ingestion_jobs.py` (11 тестов) и косвенное покрытие lifecycle/retry/cancel/recovery; e2e с реальной DB/worker `требует проверки`. |
| CKB collection conflict | `pytest --collect-only` даёт 13 ошибок `Table ... already defined` (после ignore v7_diagnostics). Стабильность test harness `требует проверки`. |
| Draft IDOR authz (A-01) | Нет явной проверки доступа на draft routes; риск принят owner для local-only single-user MVP (см. раздел 7). |
| Shared/LAN + authz | При выходе за localhost без authz риск доступа к материалам дела критичный. |
| E2E/runtime на RTX 3050 | Реальный Ollama/embeddings/Qdrant server прогон не подтверждён в этой сессии. |

См. также `docs/testing/TEST_COVERAGE_GAPS.md`.

---

## 10. Наблюдаемость и аудит

- Audit service и маршрут: `backend/app/services/audit_service.py`, `backend/app/api/routes/audit.py`.
- Логи/события через audit/logger механизмы (`backend/app/services/audit_logger.py` и др.).
- Health endpoint (`/api/health`) и `scripts/health.ps1`.
- Метрики generation/observability присутствуют в LLM/RAG коде (`generation_metrics.py`, status/trace-поля), но полнота production-наблюдаемости `требует проверки`.

---

## 11. AI supply chain (минимум для релиза)

Факт/наблюдение:

- Зависимости Python зафиксированы в `backend/pyproject.toml` (диапазоны версий, не lockfile с хэшами).
- Frontend — статический (без `package.json`).
- Docker images в compose без digest pin (`postgres:16`, `qdrant/qdrant:latest`, `nginx:alpine`).
- Модели/веса: локальные артефакты/пути (`data/lora_artifacts/...`, Ollama model name в `.env`), provenance/хэши моделей в репозитории не зафиксированы как release-gate.

Требует проверки/действия перед релизом:

- SBOM / lock / hashes для Python deps.
- Digest pinning для контейнеров.
- Происхождение и контроль версий модели/LoRA/эмбеддингов.
- Политика обновления и сканирования зависимостей.

---

## 12. Риски и ограничения

1. **Не legal decision system.** Только проект; человек проверяет и решает.
2. **Local-only/MVP допущения.** A-01 (draft IDOR) принят owner только для local-only single-user; shared/LAN/non-localhost — блокирующий риск.
3. **PII в tracked artifacts.** Есть demo/fixture и eval PII в `artifacts/*`/bundle; требуется scrub перед внешней передачей.
4. **Док-качество/eval ограничены.** Draft quality claims запрещены (claims_allowed=false), gold pending human, N малый.
5. **CKB non-production.** BUILD_ONLY, GATE 4 CONDITIONAL PASS, D-011..D-014 не закрыты для production.
6. **Окружение нестабильно для полного test collect.** CKB table conflict + v7_diagnostics + encoding MemoryError на большом файле.
7. **RTX 3050 реальный прогон не подтверждён здесь.** Нужна проверка на целевой машине.
8. **Supply chain не зафиксирован.** Нет lock/hash/digest/model provenance как release evidence.

---

## 13. План hardening / промышленный контур

Приоритеты P0/P1/P2 (сводно, без выдуманных дат):

| Приоритет | Что сделать | Зачем | Критерий готовности |
|---|---|---|---|
| P0 | Закрыть A-01 authz/ownership для draft routes (и проверить A-02..A-08) | Убрать IDOR при любом не-single-user доступе | Тесты на 401/403/404 cross-case + code review |
| P0 | Scrub tracked PII artifacts + развести tracked runtime-source и generated artifacts | Снизить риск утечки ПДн и не сломать runtime | Нет PII в tracked bundle; runtime/tests проходят без tracked artifacts/passport как dump |
| P0 | Стабилизировать test harness (CKB table conflict, v7_diagnostics, docs encoding large-file) | Надёжный CI/collect | `pytest --collect-only -q` стабилен; encoding test не OOM |
| P1 | Backup/restore drill, retention, RPO/RTO evidence (D-013) | Восстановимость | Протокол drill с фактическим RPO/RTO |
| P1 | AuthN/AuthZ модель для shared/LAN (D-014) или явный single-user guard | Безопасный режим доступа | Док+тесты+конфиг границы доверия |
| P1 | Supply chain: lock/SBOM, digest pinning, model provenance | Воспроизводимость/безопасность | Артефакты release evidence |
| P2 | Реальный RTX 3050 runtime smoke (ollama+embeddings+qdrant+draft) | Подтвердить целевой режим | Протокол прогона и health/draft smoke |
| P2 | Human gold adjudication + расширение eval пула | Разрешить quality claims осторожно | `claims_allowed` по протоколу, prereg соблюдён |

---

## 14. Patent / IP (осторожно)

**Внимание (публикация/раскрытие):** Не публиковать и не раскрывать публично (статьи, демо, репозитории, конференции) до консультации с патентным поверенным и подачи заявки: публичное раскрытие может уничтожить новизну. Это не юридическое заключение.

### 14.1 Что может быть предметом защиты (гипотезы, не правовое заключение)

- Композиция контура «локальный draft + обязательная проверка + source/evidence grounding + отказ от неподтверждённых фактов».
- Связка preflight/gap-detection с блокирующими вопросами до генерации.
- Механизм verification rules (claims/evidence/source span/norm/date/citation/consistency) как единый gate.
- Кандидатный CKB retrieval-path с provenance/conflict/fail-closed merge (если будет доведён и отделён от prior art).

### 14.2 Что НЕ заявлять как уникальное без проверки

- Сам факт RAG/LLM/юридического ассистента.
- Использование Qdrant/Ollama/FastAPI/SQLAlchemy/DOCX export.
- Любые «улучшения качества» без human-adjudicated evidence.
- Любые формулировки о соответствии закону/судебной практике как автоматическом результате.

### 14.3 Что нужно для патентной проработки

1. Поиск prior art (RU/EAEU/US/EPO, академика, продукты).
2. Фиксация конкретных технических признаков (не маркетинговых).
3. Дата/авторство/вклад (концепция, код, эксперименты, данные).
4. Отделить ноу-хау/коммерческую тайну от публикации.
5. Юридическая консультация профильного патентного поверенного.

---

## 15. Вопросы заказчику (критично)

Перечисленные ниже пункты блокируют решение о следующем шаге:

1. **Топ-5 целевых кейсов** (категория, суд, объём, нужен ли пакет документов).
2. Где и какими пользователями система будет запускаться в пилоте (один ПК / сервер / кабинет).
3. Какой режим по данным (персональные, ПДн, ограничения хранения/обезличивания, срок хранения, экспорт)?
4. Приемлемый риск 30/60/90 дней по security/quality: что блокирует пилот при неизменяемом статусе (local-only, single-user) и что можно в P1 после пилота.
5. Нужен ли ручной контур проверки до или после выдачи проекта (кто проверяет по чек-листу)?
6. Критичные метрики: время 1–2 страниц проекта, доля blocking gaps, доля ручных правок, допустимая цена ошибки/галлюцинации.
7. Бюджет инфраструктуры/железа/поддержки на пилот и после.
8. Есть ли требования заказчика по аудит-логам, ролям, SSO/VPN, резервному копированию, политике обновлений (включая модели, эмбеддинги, контейнеры)?

Важно для рамки: не обещать «готовый акт»; обещать не более чем: «подготовка проекта + проверка специалистом».

---

## 16. Приложения

### 16.1 Глоссарий

- **Draft/проект акта** — черновик судебного акта, который человек проверяет и утверждает.
- **Evidence/source span** — фрагмент источника с привязкой к документу/странице.
- **Preflight** — проверка достаточности данных перед генерацией draft.
- **RAG** — retrieval-augmented generation.
- **CKB** — Case Knowledge Base/Wiki, кандидатный retrieval-провайдер (не production).
- **IDOR** — insecure direct object reference.
- **D-011/D-012/D-013/D-014** — открытые решения/долги (authz, gold/adjudication, ops/backup, shared/LAN).

### 16.2 Список ключевых файлов

| Зона | Файлы |
|---|---|
| Политики/ограничения | `AGENTS.md`, `README.md`, `.env.example` |
| Архитектура | `docs/architecture.md`, `docs/architecture/CKB_ADDITIONAL_RETRIEVAL_PATH.md` |
| Backend entry/config | `backend/app/main.py`, `backend/app/config.py`, `backend/pyproject.toml` |
| API | `backend/app/api/routes/*.py` |
| Draft | `backend/app/services/draft_service.py`, `backend/app/agents/draft_agent.py`, `backend/app/answer_contract/draft_preflight.py`, `backend/app/draft_orchestrator/router.py` |
| Verification/legal | `backend/app/verification/*`, `backend/app/services/legal_sources.py`, `backend/app/services/norm_chain_verifier.py` |
| Data/DB | `backend/app/models/entities.py`, `backend/app/db/*`, `backend/alembic/versions/*` |
| CKB | `backend/app/services/ckb/*`, `backend/app/models/ckb.py`, `docs/testing/CKB_GATE4_DECISION.md` |
| Security/Ops | `docs/security/DRAFT_AUTHZ_REVIEW.md`, `docs/security/V15_BUNDLE_PRIVACY_AUDIT.md`, `docs/ops/OPS_READINESS_PLAN.md` |
| Testing | `docs/testing/TEST_COVERAGE_GAPS.md`, `docs/testing/CKB_HARNESS_REMEDIATION_PLAN.md`, `backend/tests/*` |
| Evaluation | `docs/evaluation/V15_DRAFT_RESULT_V5.md`, `V15_RUNBOOK_V6.md`, `V15_V6_PREREGISTRATION.md`, `V15_V7_EXPERIMENT_SPEC.md`, `V15_V7_P1_PREREGISTRATION.md`, `V15_CLAIMS_GUARD_CHECK.md`, `V15_GOLD_ADJUDICATION_PROTOCOL.md`, `V15_DEGRADED_MODE_AUDIT.md`, `V15_NORM_EDITION_SELECTION_AUDIT.md`, `V15_EVENT_DATE_SOURCE_DECISION.md`, `artifacts/kaggle/v15_output_v6/postrun.md` |

### 16.3 Базовые команды/проверки (из README/скриптов)

```powershell
.\scripts\install.ps1
.\scripts\start.ps1
.\scripts\stop.ps1
.\scripts\health.ps1
.\scripts\demo.ps1
```

```powershell
cd backend
.venv\Scripts\python.exe -m pytest
.venv\Scripts\ruff.exe check app tests
.venv\Scripts\mypy.exe app
.venv\Scripts\python.exe -m uvicorn app.main:app --port 8000
```

Ограничение: в текущей проверочной сессии `pytest --collect-only -q` дал ошибку collection (раздел 4) и точный collect-count в чистом окружении.

### 16.4 Известные дыры/блоки

- Часть пунктов не проходит точную оценку прямо здесь и не подтверждена runtime на RTX 3050.
- `docs/FULL_SOURCE_CODE.md` (~16 MB) не предназначен для загрузки целиком.
- README/документация содержат больше фактов, чем подтверждено кодовым прогоном; часть фактов проверена в UTF-8 без BOM.
- Любые claims качества по docs должны опираться на ссылки (wiring/статус в architecture.md) и помечать границы claims, где подтверждение не полное.
