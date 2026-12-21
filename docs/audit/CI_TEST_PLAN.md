# CI/TEST PLAN (CourtDraft AI)

## 1. Текущее состояние CI: что есть, чего нет

**Что есть (факты по путям):**
- Конфигурация тестов/линта/типов в `backend/pyproject.toml`:
  - `requires-python = ">=3.12"`; `[tool.pytest.ini_options]` `asyncio_mode = "auto"`, `asyncio_default_fixture_loop_scope = "function"`, `testpaths = ["tests"]`, `python_files = ["test_*.py"]`, `addopts = "-q --strict-markers"`, маркеры: `integration`, `e2e`, `mock` (`backend/pyproject.toml:127-137`).
  - Ruff: `target-version = "py312"`, `line-length = 100`, select E/W/F/I/N/UP/B/C4/SIM/ASYNC/S, игноры `S101`, `B008`; `tests/**` имеет per-file-ignores `S`, `E501` (`backend/pyproject.toml:76-102`).
  - Mypy: `python_version = "3.12"`, `strict = true`, `exclude = ["alembic/", ".venv/"]` и overrides для внешних модулей (`backend/pyproject.toml:104-125`).
- Общие настройки тестов: `backend/tests/conftest.py` выставляет `LICENSE_REQUIRED=false` (`backend/tests/conftest.py:1-9`).
- Тесты: каталог `backend/tests/` содержит `test_*.py` (по аудитным данным `docs/audit/TEST_COVERAGE_AUDIT.md`: 289 файлов, ~40.7k строк; фактический список файлов есть в репозитории, например `backend/tests/test_api_health.py`, `backend/tests/test_drafts.py`, `backend/tests/test_database.py` и др.). Маркеры `@pytest.mark.(integration|e2e|mock)` в `backend/tests/test_*.py` **не используются** (по данным `docs/audit/TEST_COVERAGE_AUDIT.md`, раздел 1.2).
- Локальные команды (задокументированы): `AGENTS.md` (раздел «Команды») и `backend/pyproject.toml`/процессы проекта:
  - `cd backend; .venv\Scripts\python.exe -m pytest` (или `.\.venv\Scripts\python.exe -m pytest` в контексте backend, см. ниже про PowerShell);
  - `cd backend; .venv\Scripts\ruff.exe check app tests`;
  - `cd backend; .venv\Scripts\mypy.exe app` (`AGENTS.md:74-81`, также примеры в `docs/audit/TEST_COVERAGE_AUDIT.md`, `docs/audit/INTEGRATION_RISKS.md`, ТЗ §25).
- Скрипты (`scripts/`, фактически присутствуют): `scripts/install.ps1`, `scripts/start.ps1`, `scripts/stop.ps1`, `scripts/health.ps1`, `scripts/start-demo.ps1`, `scripts/watch_and_import.ps1`, `scripts/run_corpus_import.ps1`, `scripts/run_civil_profile.ps1`, `scripts/run_criminal_profile.ps1`, `scripts/publish-site.ps1`, `scripts/lib.ps1` (`AGENTS.md:64-71` перечисляет также `scripts/demo.ps1` в тексте; в файловой системе `scripts/demo.ps1` **не найдено** по результатам проверки в аудитном контексте/списке скриптов — фактически отсутствует).
- Документация по проверкам/рискам: `docs/audit/TEST_COVERAGE_AUDIT.md`, `docs/audit/INTEGRATION_RISKS.md`, `docs/DRAFT_E2E_RUNBOOK.md` (упоминается в `docs/audit/TEST_COVERAGE_AUDIT.md`).

**Чего нет (факты):**
- Каталог/файлы CI: `.github/workflows/*` **не найдены** (проверка в репозитории: отсутствуют workflow-файлы для pytest/ruff/mypy; по `docs/audit/TEST_COVERAGE_AUDIT.md` в `.github/workflows/` только `pages.yml`).
- Нет CI-workflow, выполняющего `pytest` / `ruff check app tests` / `mypy app` в GitHub Actions (на основе отсутствия соответствующих файлов в `.github/workflows/*`).
- Нет формализованного использования маркеров `integration`/`e2e`/`mock` в тестах (см. раздел 3).
- Нет автоматизированного real E2E (Ollama/GPU/RTX 3050) в CI; описан только ручной `docs/DRAFT_E2E_RUNBOOK.md` (`docs/audit/TEST_COVERAGE_AUDIT.md`).
- Нет зафиксированного CI-gate для benchmark/gold/ablation по §20–21 ТЗ (отсутствуют артефакты/раннеры как обязательный gate в репозитории; см. `docs/audit/TEST_COVERAGE_AUDIT.md`).

## 2. Целевой pipeline: lint → type → unit → integration (SQLite) → e2e mock → regression; Postgres/Qdrant отдельно

Целевой порядок шагов (рекомендуемый для локального и CI прогонов):

1. **lint** — статический анализ кода и тестов по правилам проекта.
2. **type** — строгая проверка типов.
3. **unit** — быстрые юнит/контрактные тесты без внешних сервисов (в т.ч. мок/ин-мемори), по умолчанию на SQLite/in-memory контурах, где это уже реализовано в тестах.
4. **integration (SQLite)** — интеграционные тесты, использующие локальные файловые/встроенные хранилища (например, SQLite-файл через `aiosqlite`, Qdrant in-memory), **без** поднятия Postgres/Qdrant как отдельных сервисов.
5. **e2e mock** — сквозные сценарии в MOCK-режиме (без внешних LLM/embedding сервисов), по смыслу `e2e`/mock-контуров из ТЗ §25 и существующих mock-E2E тестов (например, `backend/tests/test_draft_e2e_mock.py` по описанию в `docs/audit/TEST_COVERAGE_AUDIT.md`).
6. **regression** — обязательный прогон существующих тестов/проверок перед слиянием/релизом фазы (совокупно).

**Postgres/Qdrant отдельно (вне основного быстрого gate):**
- Тесты/проверки, требующие PostgreSQL и/или Qdrant как внешних сервисов, маркируются `integration` (смысл маркера задан в `backend/pyproject.toml`: «Требует PostgreSQL/Qdrant») и запускаются **отдельным job/stage** (nightly, manual, или по label/dispatch), а не на каждом коммите, если это дорого/нестабильно в окружении разработчика.
- Это согласуется с требованиями ТЗ §25 (integration/regression/e2e уровни) и рисками из `docs/audit/INTEGRATION_RISKS.md` (отсутствие CI, необходимость контролировать внешние зависимости).

**Команды (ориентир, по факту в репозитории):**
- Внутри `backend/` (PowerShell/Windows-среда разработки по `AGENTS.md`):
  - `python -m pytest` (или полный путь через venv, см. раздел 4);
  - `ruff.exe check app tests` (или `python -m ruff check app tests`);
  - `mypy.exe app` (или `python -m mypy app`), строго `strict=true` в `backend/pyproject.toml`.
- ТЗ §25 (регрессия, пример):  
  `cd backend; .venv\Scripts\python.exe -m pytest; .\.venv\Scripts\ruff.exe check app tests; .\.venv\Scripts\mypy.exe app` (адаптировать под фактическую структуру/ОС).

## 3. Как использовать маркеры integration/e2e/mock, чтобы не гонять тяжёлое на каждом коммите

**Текущее состояние (факт):**
- Маркеры объявлены в `backend/pyproject.toml:133-137`: `integration: требует PostgreSQL/Qdrant`, `e2e: полный проход pipeline`, `mock: работает только в MOCK-режиме`.
- В коде тестов `backend/tests/test_*.py` использование `@pytest.mark.integration|e2e|mock` **не найдено** (по `docs/audit/TEST_COVERAGE_AUDIT.md`). При этом `addopts = "-q --strict-markers"` включает строгую проверку маркеров.

**Целевое использование (рекомендация для внедрения):**
- `mock`: тесты, которые **должны** выполняться только в MOCK-режиме (или гарантированно не требуют реальных LLM/embedding/внешних сетевых вызовов). Использовать для быстрых smoke и части e2e mock-сценариев.
- `integration`: тесты, требующие PostgreSQL/Qdrant или других внешних сервисов, либо длительных интеграционных контуров (включая те, что в будущем будут помечены явно). Запускать отдельно от быстрого PR-gate.
- `e2e`: полные сквозные прогоны (по ТЗ §25: от загрузки документов до shadow comparison/human review в автоматизируемой части) — как правило, не на каждом коммите, а по расписанию/ручному запуску/перед релизом.

**Практика отбора запусков (чтобы не гонять тяжёлое на каждом коммите):**
- **Каждый коммит/PR (быстрый gate):** запуск без тяжёлых маркеров, например:
  - `pytest -q -m "not integration and not e2e"` (после добавления маркировки в тесты).
  - Плюс `ruff check app tests`, `mypy app` (всегда в gate, если они быстрые и стабильные).
- **Ночной/плановый прогон:** `pytest -q -m integration` (с поднятыми/доступными PostgreSQL/Qdrant по профилю окружения).
- **Перед релизом/фазой:** `pytest -q -m e2e` и/или полный `pytest -q` по согласованной матрице (с учётом ресурсов: CPU-only 8 GB / RTX 3050 — см. `AGENTS.md`).
- **Явный запуск mock-only:** `pytest -q -m mock` (когда нужно проверить поведение в MOCK-режиме отдельно).

**Важно:** до фактического добавления декораторов `@pytest.mark.*` в тесты селективный запуск по этим маркерам не даёт ожидаемого эффекта; маркировку нужно вводить постепенно и согласованно (см. риски в `docs/audit/TEST_COVERAGE_AUDIT.md`, раздел 2.2).

## 4. Windows/PowerShell особенности (UTF-8 BOM, команды)

- **Кодировка `.ps1`:** скрипты в `scripts/` должны сохраняться в **UTF-8 с BOM**. PowerShell 5.1 без BOM может интерпретировать кириллицу как ANSI и ломать парсинг (`AGENTS.md:82-89`, «Ловушки PowerShell»: `AGENTS.md:201-213`).
- **Комментарии в PowerShell:** `"""..."""` внутри функции не является комментарием и может попадать в поток вывода; использовать `#` (`AGENTS.md:205-207`).
- **Встроенные переменные:** не присваивать `$pid` (только чтение); в проектных скриптах использовать иные имена, например `$processId` (см. упоминание в `AGENTS.md:208-210`).
- **Вложенные кавычки:** сложные однострочники `python -c "..."` с вложенными кавычками/SQL/JSON нежелательны; проверки запускать файлом скрипта (`AGENTS.md:210-212`).
- **Команды в backend (примерный шаблон):**
  - Из корня репозитория: `cd backend` затем запуск через venv, например `.\.venv\Scripts\python.exe -m pytest`, `.\.venv\Scripts\ruff.exe check app tests`, `.\.venv\Scripts\mypy.exe app` (формы из `AGENTS.md:74-81` и ТЗ §25). В зависимости от текущей рабочей директории путь к venv может быть `backend\.venv\...` или `.\.venv\...` внутри `backend/`.
- **Скрипты установки/запуска:** `scripts/install.ps1`, `scripts/start.ps1`, `scripts/stop.ps1`, `scripts/health.ps1` (и другие из `scripts/`) — запускать в PowerShell из корня репозитория по соглашениям проекта (`AGENTS.md:64-71`). Обратите внимание: `scripts/demo.ps1` в тексте `AGENTS.md` упомянут, но файла **не найдено** в `scripts/` (фактически отсутствует); альтернативы в репозитории: `scripts/start-demo.ps1` (по списку `scripts/*`).
- **Режимы/окружение:** переключение MOCK/REAL только через `.env`; не внедрять `if mock:` в агентах (`AGENTS.md:39-60`). Для тестов в CI нужно явно задавать переменные окружения (в т.ч. `LICENSE_REQUIRED` может быть выставлен тестами через `backend/tests/conftest.py`, но в CI-контуре лучше фиксировать явно при необходимости).

## 5. Кэш зависимостей, таймауты, артефакты тестов/метрик

**Кэш зависимостей (рекомендации):**
- Python-зависимости backend: кэшировать по `backend/pyproject.toml` (и lock-файлу, если появится). Установка dev-зависимостей: `pip install -e ".[dev]"` в контексте `backend/` (см. `[project.optional-dependencies].dev` в `backend/pyproject.toml:59-66`).
- Системные/внешние компоненты (OCR/Tesseract, модели Ollama, Qdrant/Postgres) **не кэшировать** как «зависимости Python» в обычном pip-кэше; для них нужны отдельные шаги подготовки окружения (вне быстрого CI gate).
- Node/фронтенд (если есть тесты/сборка фронта в будущем): кэш по `frontend/package.json`/lock — не описано в текущих backend-командах `AGENTS.md`, но учитывать при расширении CI.

**Таймауты (рекомендации):**
- **lint (ruff):** короткий таймаут (порядка минут), fail-fast.
- **type (mypy --strict):** умеренный таймаут; учитывать `backend/pyproject.toml` strict-настройки и overrides.
- **unit (pytest, без integration/e2e):** таймаут job на уровне CI (например, 10–20 минут) в зависимости от набора; текущий объём тестов большой (`docs/audit/TEST_COVERAGE_AUDIT.md`), поэтому важно использовать селекцию маркеров (раздел 3).
- **integration (SQLite/in-memory) и e2e mock:** отдельные таймауты (длиннее), запуск не на каждый коммит.
- **integration с PostgreSQL/Qdrant:** отдельный job с увеличенным таймаутом и явной подготовкой сервисов.
- Примечание: явные значения таймаутов в репозитории **не зафиксированы** в workflow (workflow отсутствуют); значения выше — рекомендации к целевому CI.

**Артефакты тестов/метрик:**
- Сохранять при падении: логи stdout/stderr шагов, отчёты pytest (при включении `--junitxml`/coverage в будущем), дампы конфигурации (`docker compose config` — если применимо, см. `AGENTS.md` DoD).
- Существующие артефакты/отчёты в репозитории (для справки, не CI-автомат): `artifacts/` (например, `artifacts/eval/*`, `artifacts/v5/v6/v7`, `artifacts/claim_quality/*`), `docs/DRAFT_GENERATION_BENCHMARK.md`, `docs/ACCEPTANCE_CHECKLIST_17.md`, `docs/EVAL_V5_RESULTS.md` и др. (`docs/audit/TEST_COVERAGE_AUDIT.md`). CI не должен публиковать чувствительные данные дел; следовать `AGENTS.md` (логировать идентификаторы/статусы, не тексты документов).
- Для benchmark/gold/ablation (§20–21 ТЗ) артефакты должны сохраняться в `artifacts/` с фиксированной метаданной (модель, prompt, параметры, retrieval, dataset version, seed, hardware/runtime, версия кода) — требуется до формализации (см. `docs/audit/TEST_COVERAGE_AUDIT.md`, раздел 3).

## 6. Обязательные gate для Phase 2–11

**Из ТЗ §25 (факт, `writing-block (19).md`, раздел 25):**
- **Unit tests (обязательные категории для новых компонентов):** `SourceSpanResolver`, `EvidenceIntegrityValidator`, `Event identity`, `Fact Registry`, `Dispute Analyzer`, `Contradiction Detector`, `Map-Reduce`, `Package validation`, `Canonical Judgment Schema`.
- **Integration tests (обязательные цепочки):** документ → OCR → Evidence Registry; документ → Fact Extraction → Fact Registry; Evidence Registry → Dispute Analyzer; Event Registry → Contradiction Detector; Map-Reduce → Unified Case Representation; Case Analysis Package → Shadow Draft Pipeline.
- **Regression tests:** обязательно повторять существующие тесты командами (адаптировать под фактическую структуру/ОС):  
  `cd backend; .venv\Scripts\python.exe -m pytest; .\.venv\Scripts\ruff.exe check app tests; .\.venv\Scripts\mypy.exe app`.
- **E2E tests (полный сценарий):** Upload case documents → Document processing → Evidence extraction → Case analysis → Dispute analysis → Contradiction detection → Unified Case Representation → Shadow comparison → Human review. Отдельно проверить, что текущая генерация проекта судебного документа работает как раньше.

**Из `AGENTS.md` (Definition of Done, фазовый gate):**
- Для завершения фазы: тесты проходят; ошибки исправлены, не заглушены; импорты чистые; API отвечает (`/api/health` не хуже DEGRADED по необязательным); `docker compose config` валиден, если compose есть в фазе; документация обновлена; `git diff` проверен (`AGENTS.md:155-166`).

**Из `docs/audit/INTEGRATION_RISKS.md` (приоритетные проверки перед Phase 1 / до интеграции):**
- Зафиксировать runtime-контракт draft pipeline и контрактные тесты на обход preflight/gate для новых entrypoints (`docs/audit/INTEGRATION_RISKS.md`).
- Контракты данных Phase 1/2 с обязательным provenance (`document_id`, `page/paragraph/char_span`, `quote`) и тесты на это.
- Ввести/соблюдать feature flags для новых слоёв (off by default) при интеграции (`docs/audit/INTEGRATION_RISKS.md`).
- CI smoke-gate: ruff, mypy, pytest (минимум mock/unit + SQLite/in-memory) как минимум до активной интеграции Phase 2–11 (`docs/audit/INTEGRATION_RISKS.md`).

**Практический минимальный gate перед merge в ветку фазы (рекомендация):**
- `ruff check app tests` (в `backend/`);
- `mypy app` (в `backend/`, strict);
- `pytest -q` по выбранной матрице (как минимум unit/mock + SQLite/in-memory контуры, без тяжёлых внешних сервисов), при этом не запускать неопределённые тяжёлые наборы до введения маркировки — см. раздел 3.

## 7. Что нельзя ломать (локальный dev без Docker)

- **Запуск без Docker для разработки:** проект ориентирован на разработку на CPU-only ноутбуке 8 GB; система должна стартовать в деградированном/мок-режиме при отсутствии части компонентов (см. `AGENTS.md`: режимы MOCK/REAL, поведение при отсутствии embedding provider). Локальный dev должен работать по сценариям из `AGENTS.md`/`README.md` без обязательного Docker, если не требуется явно для конкретной фазы.
- **Команды и скрипты локального контура:** не удалять/не ломать рабочие команды: `scripts/install.ps1`, `scripts/start.ps1`, `scripts/stop.ps1`, `scripts/health.ps1` и существующие `scripts/*` (кроме осознанных изменений в рамках фазы). Не добавлять обязательную зависимость от Docker в базовый dev-flow без отдельного решения.
- **Переключение режимов только через `.env`:** не вносить `if mock:` в агенты; провайдеры только через `LLMProvider`/`EmbeddingProvider` (`AGENTS.md:39-60`).
- **БД-совместимость:** код должен оставаться переносимым между SQLite и PostgreSQL (запрещённые PostgreSQL-специфичные приёмы в моделях/миграциях по `AGENTS.md`: JSONB→JSON, SERIAL/BIGSERIAL ограничения, нативный Enum→String+Pydantic и т.д.). Тесты на SQLite (в т.ч. файловый SQLite в `backend/tests/test_database.py`) не должны ломаться (`docs/audit/TEST_COVERAGE_AUDIT.md`).
- **API/health базовый контракт:** `/api/health` должен оставаться отвечающим в рамках ожидаемого поведения (не хуже DEGRADED по необязательным компонентам) — часть DoD (`AGENTS.md:155-166`).
- **Отсутствие облачных LLM/embedding API:** любые изменения CI/тестов не должны вводить обязательные вызовы облачных сервисов (`AGENTS.md:129`, `docs/audit/INTEGRATION_RISKS.md` про local-only/PII).
- **Безопасность/PII и локальность:** не логировать содержимое документов, не требовать отправки данных наружу; тестовые фикстуры не должны превращаться в утечку ПДн (`AGENTS.md:133-143`).

## 8. Минимальный CI MVP и полный

### 8.1. Минимальный CI MVP (быстрый gate на каждый PR/коммит)
**Цель:** ловить регрессии lint/type и базовые тесты без внешних сервисов.

Рекомендуемый состав (факты/контекст из репозитория):
- **Окружение:** Ubuntu/Windows runner — предпочтительно Windows для максимального соответствия PowerShell-скриптам; альтернативно Linux с адаптацией команд (но проект ориентирован на PowerShell/Windows workflow в `AGENTS.md`). Если runner Linux, команды venv/пути адаптировать явно.
- **Шаги:**
  1. Checkout.
  2. Установка Python (>=3.12, см. `backend/pyproject.toml:4,11`).
  3. Кэш pip по `backend/pyproject.toml`.
  4. `cd backend && pip install -e ".[dev]"` (зависимости из `backend/pyproject.toml`).
  5. `ruff check app tests` (`backend/pyproject.toml`).
  6. `mypy app` (`backend/pyproject.toml`, strict).
  7. `pytest -q -m "not integration and not e2e"` **после** внедрения маркировки тестов; до этого — `pytest -q` только если принят риск запуска всего набора (учесть объём ~289 файлов, `docs/audit/TEST_COVERAGE_AUDIT.md`), либо временно ограничить выборкой ключевых smoke-тестов (по согласованию).
- **Переменные окружения (минимум):** `LICENSE_REQUIRED=false` (как в `backend/tests/conftest.py`) и базовые настройки MOCK/локального режима при необходимости; не требовать PostgreSQL/Qdrant/Ollama.
- **Артефакты:** при падении — логи шагов; опционально JUnit XML отчёт pytest.

**Ограничения MVP:** не покрывает интеграции с PostgreSQL/Qdrant, не покрывает real E2E, не покрывает полный e2e mock-матрицу без маркировки.

### 8.2. Полный CI (расширенный)
**Цель:** покрыть уровни из ТЗ §25 и риски интеграции.

Рекомендуемый состав:
- **MVP gate** (всегда) + дополнительные job’ы:
  - **integration (SQLite/in-memory):** `pytest -q -m integration` или по выборке тестов, не требующих внешних сервисов (после явной маркировки). Включает контуры с файловым SQLite/Qdrant in-memory, где применимо (по примерам из `docs/audit/TEST_COVERAGE_AUDIT.md`: `test_database.py`, `test_rag.py`).
  - **integration (PostgreSQL/Qdrant):** отдельный job со сервисами (Postgres, Qdrant) или self-hosted runner; запускается nightly или по триггеру (label/manual). Требует явной маркировки тестов (`integration`).
  - **e2e mock:** `pytest -q -m e2e` и/или отдельные сценарии mock-E2E (включая `test_draft_e2e_mock.py`-подобные, после маркировки), без внешних LLM/embedding.
  - **e2e real (ручной/отдельный контур):** не в обычном CI; запуск по `docs/DRAFT_E2E_RUNBOOK.md` на целевой машине (RTX 3050) с сохранением отчётов в `artifacts/` вручную/по процедуре.
- **Regression (по ТЗ §25):** обязательный прогон `pytest`, `ruff check app tests`, `mypy app` на релевантных ветках/перед merge фазы (команды адаптировать под ОС/структуру).
- **Дополнительно (по мере готовности):** прогон контрактных тестов для новых компонентов Phase 2–11 (SourceSpanResolver, EvidenceIntegrityValidator, Event/Fact/Dispute/Contradiction/Map-Reduce/Package/Canonical Judgment Schema и цепочек из ТЗ §25) как часть unit/integration/e2e наборов; benchmark/gold/ablation gates только после появления формальных артефактов и раннеров (`docs/audit/TEST_COVERAGE_AUDIT.md`, разделы 3–5).

**Примечание по текущим ограничениям:** до появления workflow-файлов в `.github/workflows/*` и до введения маркировки тестов любые CI-автоматизации остаются только планом; фактическое состояние — «не найдено» (`docs/audit/TEST_COVERAGE_AUDIT.md`, `docs/audit/INTEGRATION_RISKS.md`).