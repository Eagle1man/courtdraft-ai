# CourtDraft AI — текущая архитектура (кратко)

Актуально на 2026-12-05. Основано на коде репозитория (`backend/app/*`, `docs/architecture.md`, `README.md`).

## 1. Назначение

- Локальная система подготовки **проекта** судебного акта по материалам дела.
- Финальное решение принимает человек; система не утверждает акт и не должна выдумывать факты/нормы/практику.
- DEV: CPU-only, 8 GB RAM, MOCK-провайдеры. Runtime: RTX 3050 + локальная модель через Ollama.

## 2. Точки входа и API

- Backend: FastAPI, `backend/app/main.py` (`create_app()`, lifespan, health/error handling, static).
- UI: `frontend/` раздаётся как статика на `/app` (если есть `frontend/index.html`), `/` → `/app/`; CORS из настроек, GZip, `Cache-Control: no-store` для статики.
- Роутеры (`backend/app/api/routes/`): `system`/`core`/`cases`/`drafts`/`claims`/`facts`/`passport`/`speech`/`demo`/`auth`/`audit`/`masking`/`feedback`/`distillation`/`criminal`/`agents`/`hitl` (часть подключается условно по профилю и флагам).
- Auth/rate limit: `app/auth/rbac.py` (`AUTH_MODE=off|local`, JWT principal), `app/ratelimit.py` (slowapi, 429).

## 3. Слои

`API routes -> services -> agents / draft_orchestrator / verification / rag / llm / db`

- `app/api/` — HTTP-контракты, фоновые job’ы генерации.
- `app/services/` — прикладная оркестрация (`case_service.py`, `draft_service.py`, export/gap services).
- `app/agents/` — сбор evidence pack и генерация draft (`evidence_pack.py`, `draft_agent.py`, pipeline).
- `app/draft_orchestrator/` — router/repair/cross-section/plan/audit-модули draft-контура.
- `app/verification/` — rule-based проверки (`engine.py`, source integrity, legal/claims/deadlines и др.).
- `app/rag/` + `app/embeddings/` + `app/corpus/` — retrieval/контекст норм и материалов.
- `app/llm/` — интерфейс провайдера и реализации (`mock`, `ollama`, `openai` provider), routing/budget/metrics.
- `app/db/` + `app/models/` — SQLAlchemy async, репозитории, bootstrap/Alembic.

## 4. Конфигурация и режимы

- Конфиг: `backend/app/config.py` (pydantic-settings, `.env`).
- LLM/embeddings: `LLM_PROVIDER=mock|ollama|openai`, `EMBEDDING_PROVIDER=mock|local`.
- Режимы: `APP_ENV=development|runtime`, `PRODUCT_PROFILE=civil|criminal`, `AUTH_MODE=off|local`.
- Хранилище/индекс: `DATABASE_URL` (пусто в DEV → SQLite `data/cases/courtdraft.db`; либо PostgreSQL), `QDRANT_MODE=memory|local|server`.
- Принцип: бизнес-логика вызывает только провайдерные интерфейсы; переключение mock/real делается конфигом, без прямых вызовов Ollama из агентов.

## 5. Runtime-путь генерации проекта (draft)

Фактический основной путь (judgment):

1. **API** (`api/routes/drafts.py`): `POST /cases/{id}/draft` создаёт/запускает job (фон) или выполняет синхронно (`wait=true`), назначает модель через router.
2. **Сбор контекста** (`services/draft_service.py`): строит `EvidencePack`, подмешивает ответы на gaps, сохраняет pack/audit, применяет law context (вне транзакции).
3. **Preflight** (`answer_contract/draft_preflight.py`): `DRAFT_PREFLIGHT` даёт `READY / READY_WITH_GAPS / BLOCKED`; `BLOCKED` останавливает генерацию, блокировки секций передаются в генератор.
4. **Генерация секций** (`agents/draft_agent.py`): `route_sections()` решает `RULES / MODEL / SKIP`; rules-секции собираются детерминированно, model-секции генерируются LLM с бюджетами/статусами; для `EMPTY_OUTPUT`/`OUTPUT_TRUNCATED` запускается локальный repair (`draft_orchestrator/repair.py`, лимит попыток).
5. **Проверка** (`verification/engine.py`): rule-based verification; проверяются ссылки/цитаты/guardrails (в т.ч. существование документа из citation).
6. **Аудит/метрики** (`services/draft_service.py`, `draft_orchestrator/document_audit.py`, `llm/run_metrics.py`): best-effort cross-section/source/claim audit и запись JSON run metrics в `storage_dir/run_metrics`; ошибки аудита не ломают генерацию.
7. **Сборка/сохранение**: draft + version + verification сохраняются в БД; API отдаёт draft/versions, поддерживает правки/suggest/apply/export.
8. **Экспорт** (`api/routes/drafts.py`, `services/export_docx.py`): DOCX только после export-gate.

Отдельные ветки: claim-документы идут через `drafting/claim_draft.py`; multi-agent/harness пути подключаются условно по настройкам.

## 6. Данные и хранение

- БД: SQLAlchemy async + Alembic (`app/db/session.py`, `app/db/repositories.py`, `app/models/entities.py`, `backend/alembic/`).
- Документы/дела/артефакты: `data/cases/` (включая originals/storage), шаблоны `data/templates/`, демо `data/demo/`.
- Служебные данные: audit log `data/audit/audit.jsonl`, трассы `data/runs/`, метрики прогонов `storage_dir/run_metrics/`, локальный Qdrant `data/qdrant/` (для `local` режима).
- Секреты/дела не коммитятся (`.env`, данные дел вне git).

## 7. Запуск, проверка, тесты

- Установка/запуск/проверка: `scripts/install.ps1`, `scripts/start.ps1`, `scripts/health.ps1`, `scripts/stop.ps1`.
- Backend команды: `cd backend; .venv\Scripts\python.exe -m pytest`; `.\.venv\Scripts\ruff.exe check app tests`; `.\.venv\Scripts\mypy.exe app`.
- Compose: `docker-compose.yml` есть (postgres/qdrant/backend/frontend), но для текущей DEV-машины основной путь — локальные скрипты.

## 8. Текущее состояние и ограничения

- Реализован каркас продукта и draft-контур (preflight/router/repair/verification/audit/metrics) с тестами; часть механизмов подключена как best-effort/частично.
- Частично/не до конца замкнуто: `section_plan` как единый runtime state-machine не является основным путём; claim-level source integrity проверяется не на всех утверждениях сгенерированного текста.
- Качество генерации на реальной локальной модели не подтверждено E2E в этом контуре (нужны прогоны на Ollama/RTX 3050 и сравнение метрик).
- Ограничения продукта: local-only, только проект (не акт), обязательная проверка человеком, нет облачных LLM/embedding API; система не готова к работе с реальными делами как защищённый production-контур.
