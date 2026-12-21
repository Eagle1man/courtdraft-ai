# Аудит тестового покрытия (Phase 0, пакет A6)

Дата аудита: 2026-12-05 (по контексту сессии).  
Область: `backend/tests/`, `backend/pyproject.toml`, `scripts/`, `artifacts/`, `.github/workflows/`, документы `docs/DRAFT_P0_P1_FINAL_REPORT.md`, `docs/ACCEPTANCE_CHECKLIST_17.md`, `docs/DRAFT_E2E_RUNBOOK.md`, ТЗ `C:\Users\diorl\AppData\Local\Temp\opencode\uploads\ffa675e6-fb72-4320-b307-da766b15b746\writing-block (19).md` (разделы 20, 21, 25).  
Ограничение: read-only аудит; код/конфиги/тесты не менялись.

## 1. Фактическая картина тестов

### 1.1. Объём

- Тестовых файлов `backend/tests/test_*.py`: **289**.
- Суммарный объём тестов: **40661 строка** (подсчёт по `backend/tests/test_*.py`).
- Дополнительно в `backend/tests/`: `conftest.py` (минимальный, выставляет `LICENSE_REQUIRED=false`), `corpus_fixtures.py`, `resol_corpus.py`, `fixtures/` (в т.ч. `case_2-101-2025/`, `requirements_benchmark.json`).
- В `backend/tests/` присутствуют каталоги `__pycache__/` (служебные артефакты; не тесты).

Команда подсчёта (PowerShell): `Get-ChildItem backend\tests\test_*.py | Measure-Object` + построчный подсчёт.

### 1.2. Конфигурация pytest/линтера/типов (`backend/pyproject.toml`)

- Pytest: `testpaths=["tests"]`, `python_files=["test_*.py"]`, `asyncio_mode="auto"`, `asyncio_default_fixture_loop_scope="function"`, `addopts="-q --strict-markers"`.
- Зарегистрированные маркеры: `integration` («Требует PostgreSQL/Qdrant»), `e2e` («Полный проход pipeline»), `mock` («работает только в MOCK-режиме»).
- Фактическое использование маркеров в `backend/tests/test_*.py`: **не найдено** (поиск `@pytest.mark.(integration|e2e|mock)` не дал совпадений).
- Ruff: `target-version=py312`, `line-length=100`, `select` включает E/W/F/I/N/UP/B/C4/SIM/ASYNC/S; тесты имеют `per-file-ignores` `tests/** = ["S", "E501"]`.
- Mypy: `strict=true`, `disallow_untyped_defs=true`, `exclude=["alembic/", ".venv/"]`.

### 1.3. Покрытие по слоям (запрошенные слои)

| Слой | Файлы (примеры/состав) | Наблюдение по объёму/характеру |
|---|---|---|
| Agents | `test_agents.py` (564), `test_draft_agent_operative.py` (222), `test_claim_draft.py` (303), `test_evidence_*` (`test_evidence_assessment.py` 172, `test_evidence_head.py` 83, `test_evidence_spread.py` 103, `test_evidence_validation.py` 149), `test_claim_*` (серия), `test_passport_ai.py` (427), `test_exploration.py` (198) и др. | Крупный слой; есть проверки извлечения денег/дат, draft-агента, evidence/claim/passport. `test_agents.py` — mock-провайдер/извлечение/сборка промпта (`build_section_prompt`, `_postprocess`, `DraftResult/SectionDraft`). |
| Verification | `test_verification_contracts.py` (144), `test_verification_law_forms.py` (79), `test_verify_draft_citations.py` (115), `test_verify_draft_artifact.py` (147), `test_source_integrity.py` (161), `test_claim_support` не найден отдельным файлом (claim support покрывается в source_integrity/audit-контексте), `test_deterministic_checks.py` (87), `test_cross_section.py` (253), `test_document_audit.py` (202), `test_numeric_guard.py` (67), `test_date_guard.py` (79), `test_forbidden_refs.py` (151), `test_masking_*` (серия) и др. | Есть unit/model-контракты (`Claim/CheckResult/decide_status/staleness` в `test_verification_contracts.py`), проверка цитат/артефактов, source integrity, cross-section. По docs P0/P1 claim-level support интегрирован частично (см. риски). |
| draft_orchestrator | `test_draft_orchestrator_models.py` (206), `test_draft_preflight.py` (236), `test_preflight_enforcement.py` (153), `test_draft_e2e_mock.py` (170), `test_draft_control_scenarios.py` (342), `test_draft_scorer.py` (249), `test_draft_separation.py` (13), `test_section_plan.py` (244), `test_section_repair.py` (171), `test_section_router.py` (153), `test_cross_section.py` (253), `test_document_audit.py` (202), `test_generation_metrics.py` (347), `test_run_metrics.py` (162), `test_template_blockers.py` (191), `test_local_repair_wiring.py` (264), `test_router_integration.py` (230) | Хорошее покрытие моделей/контрактов/правил (preflight, plan/router/repair/cross-section/audit/metrics) на mock/unit уровне. Отдельного `test_draft_orchestrator_*.py` кроме `models` нет; функции оркестратора покрыты тематическими тестами. |
| RAG | `test_rag.py` (403), `test_rag_filters.py` (277), `test_rag_laws.py` (147), `test_relevance_*` (`test_relevance_score.py` 107, `test_relevance_stages.py` 103, `test_relevance_parity.py` 105, `test_relevance_loss_report.py` 148), `test_bm25_idempotent.py` (65), `test_chunk_offsets.py` (74), `test_embeddings.py` (205), `test_rerank.py` (102), `test_candidate_pool.py` (135), `test_build_corpus_rag.py` (48) | Есть unit/in-memory тесты (в `test_rag.py` используется `QdrantClient(":memory:")`, mock embeddings). Покрыты токенизация/BM25/фильтры/стадии релевантности. |
| DB | `test_database.py` (423), `test_idempotency.py` (41), `test_audit_chain.py` (44), `test_job_queue.py` (158), `test_document_audit.py` (202, cross-layer), `test_case_card.py` (41), `test_case_facts.py` (175), `test_gold_*`/storage-related частично | `test_database.py` поднимает async SQLAlchemy на файловом SQLite (`sqlite+aiosqlite:///{tmp}/test.db`, `create_all/drop_all`) — интеграционный тест БД-слоя без PostgreSQL. Маркер `integration` не проставлен. |
| API | `test_api_health.py` (154), `test_api_cases.py` (540), `test_api_archived_cases.py` (106), `test_api_feedback.py` (117), `test_api_m5.py` (188), `test_api_distillation.py` (165), `test_drafts.py` (1587), `test_drafts_preflight_api.py` (178), `test_orchestrator_api.py` (109), `test_gold_cases_api.py` (83), `test_answer_contract.py` (112) | API тесты используют ASGI/httpx-клиент (`test_api_health.py` — `ASGITransport` + `AsyncClient`, app через `create_app(Settings(...))`). `test_drafts.py` — самый крупный файл (1587 строк), покрывает draft API/сценарии. |

### 1.4. Другие важные слои (для контекста рисков)

- Orchestrator (graph/service/runtime): `test_orchestrator_state.py` (113), `test_orchestrator_service.py` (63), `test_orchestrator_tools.py` (116), `test_orchestrator_graph.py` (186), `test_orchestrator_integration.py` (296), `test_orchestrator_e2e.py` (113), `test_orchestrator_api.py` (109).
- Ingestion/OCR/masking: `test_ingestion.py` (444), `test_ocr_*`, `test_masking_*` (большая серия), `test_anonymisation.py` (91).
- Distillation/FAV/corpus/eval/scripts: многочисленные серии (`test_distillation_*`, `test_fav_*`, `test_corpus_*`, `test_eval_*`, `test_kaggle_eval_tools.py` и др.).

## 2. Покрытие по типам (unit / integration / E2E / mock) и пробелы

### 2.1. Что есть фактически

- **Unit/model/contract**: широко представлены (модели pydantic, чистые функции, guard/validation, scorer/router/repair/cross-section/source-integrity/preflight/context/output/generation status).
- **Integration-like (локальные)**: SQLite async DB (`test_database.py`), Qdrant in-memory (`test_rag.py`), ASGI API тесты (`test_api_health.py`, и др. по шаблону), orchestrator integration tests (`test_orchestrator_integration.py`).
- **E2E/mock**: есть `backend/tests/test_draft_e2e_mock.py` (полный проход `draft_preflight -> template_blockers -> generate_draft` на `MockLLMProvider` без сети/GPU) и `test_draft_control_scenarios.py` (контрольные сценарии на mock/моделях).
- **E2E real (UI/LLM/GPU/Ollama)**: автоматизированного прогона в репозитории не обнаружено; есть ручной runbook `docs/DRAFT_E2E_RUNBOOK.md`.

### 2.2. Несоответствия маркировки

- Маркеры `integration/e2e/mock` объявлены в `backend/pyproject.toml`, но не используются в тестах (поиск не нашёл).
- Из-за `--strict-markers` добавить маркеры можно, но сейчас селективный запуск `-m integration/e2e/mock` практически бесполезен.

### 2.3. Чего нет / недостаточно для Phase 2-11 (по ТЗ раздел 25)

ТЗ §25 ожидает: unit (SourceSpanResolver, EvidenceIntegrityValidator, Event identity, Fact Registry, Dispute Analyzer, Contradiction Detector, Map-Reduce, Package validation, Canonical Judgment Schema), integration (цепочки Document processing→Evidence Registry→Fact Extraction→Dispute/Contradiction→Unified Case Representation→Shadow Draft Pipeline), regression (pytest/ruff/mypy), E2E (upload→...→human review), shadow comparison.

Факт по репозиторию:
- Тестов/модулей с именами **SourceSpanResolver**, **EvidenceIntegrityValidator**, **EventIdentity/Event Registry (case-intelligence)**, **FactRegistry (case-intelligence)**, **DisputeAnalyzer**, **ContradictionDetector**, **Map-Reduce case analysis**, **Canonical Judgment Schema**, **Unified Case Representation**, **Case Analysis Package / Shadow Draft Pipeline** в `backend/tests`/`backend/app` по прямому поиску имён **не найдено** (в рамках этого аудита проверено по именам/файлам тестов и структуре `backend/app`).
- Следовательно, покрытие Phase 2-11 (case-intelligence/shadow pipeline) **отсутствует**, кроме косвенно связанных существующих слоёв (evidence pack, extraction, RAG, verification, draft orchestrator).
- Нет интеграционных тестов на будущие цепочки §25 (Document processing → Evidence Registry → ... → Unified Case Representation → Shadow comparison).
- Нет E2E теста полного case-intelligence сценария из §25 (upload→...→human review/shadow comparison).
- Нет тестов на provenance/span-level инварианты, требуемые ТЗ §20 (gold dataset с `char_start/char_end/page/quote/event_id/...`).

## 3. Benchmark / gold dataset / ablation

### 3.1. Что есть

- Документы/артефакты планирования и фактов: `docs/DRAFT_GENERATION_BENCHMARK.md`, `docs/ACCEPTANCE_CHECKLIST_17.md` (фиксирует отсутствие полноценного draft E2E/benchmark Baseline A-E), `docs/DRAFT_P0_P1_FINAL_REPORT.md`, `docs/EVAL_V5_RESULTS.md` (упоминается в docs), `docs/GOLD_DATASET.md`, `docs/verification-pipeline-benchmark.md`.
- Артефакты: `artifacts/eval/deepseek_quality.json` (209685 bytes, 2026-11-27), каталоги `artifacts/v5`, `artifacts/v6`, `artifacts/v7` (есть eval/train подпапки), `artifacts/claim_quality/report.json|report.md`.
- Скрипты benchmark/eval: `scripts/eval_harness.py`, `scripts/eval_draft.py`, `scripts/verification_benchmark.py`, `scripts/stage6_benchmark.py`, `scripts/stage7_routing_benchmark.py`, `scripts/qd_court_eval.py`, `scripts/kaggle/eval_metrics_report.py`, `scripts/kaggle/compare_evals.py` и др.
- Тесты вокруг eval/benchmark tooling: `test_eval_harness.py`, `test_eval_metrics_report.py`, `test_eval_stats.py`, `test_eval_v4_report.py`, `test_verification_benchmark.py` не найден по имени, но есть `test_eval_*`, `test_generation_metrics.py`, `test_run_metrics.py`, `test_kaggle_eval_tools.py`, `test_judge_pack_eval.py`.

### 3.2. Чего нет / не подтверждено

- **Gold dataset по ТЗ §20.1** (case_id/document_id/fact_id/char_start/char_end/page/quote/fact_category/event_id/evidence_id/party_position/dispute_status/contradiction_id): не найдено как единый benchmark-набор в `artifacts/`/`backend/tests/fixtures/` (есть только `backend/tests/fixtures/requirements_benchmark.json` и case fixtures — не то же самое).
- **Ablation study §21 (A-H с фиксированными model/prompt/params/retrieval/dataset/seed/hardware/runtime/версиями)**: не найдено артефактов/скрипта ablation runner; в docs фиксируются только частичные сравнения (v5/v6/v7, baseline ideas).
- **Baseline A-E §20.5 для draft/case-intelligence**: в `docs/DRAFT_GENERATION_BENCHMARK.md` и `docs/ACCEPTANCE_CHECKLIST_17.md` прямо указано, что draft-generation baseline A/B/C/D/E не выполнены / не подтверждены.
- **Run metrics артефакты прогонов**: `artifacts/run/` пуст/без файлов (по листингу).

### 3.3. Что нужно создать (минимум для Phase 0/1 gate по ТЗ 20-21)

1. Формальный gold dataset (JSONL/CSV + schema) по §20.1 с provenance (`char_start/end`, `page`, `quote`, source ids) и разметкой disputed/contradiction.
2. Benchmark runner/контракт метрик §20.3-20.4 (retrieval/fact/evidence/event/dispute/contradiction/drafting/performance) с сохранением сырых результатов в `artifacts/`.
3. Фиксированный baseline-набор A-E (§20.5) и протокол запуска (модель, prompt, параметры, retrieval, dataset version, seed, hardware/runtime, версия кода).
4. Ablation harness §21 (матрица A-H, неизменные параметры между прогонами, отчёт diff).
5. Регрессионный CI workflow для `pytest/ruff/mypy` + smoke mock E2E (см. раздел 4).

## 4. Команды проверки и известные ограничения

### 4.1. Команды (по проекту/ТЗ)

```powershell
cd backend
.venv\Scripts\python.exe -m pytest
.venv\Scripts\ruff.exe check app tests
.venv\Scripts\mypy.exe app
```

Дополнительно по AGENTS/README контексту: `.\scripts\install.ps1`, `.\scripts\start.ps1`, `.\scripts\health.ps1`, `.\scripts\demo.ps1` (но `demo.ps1` отсутствует), `docker compose config` когда применимо.

### 4.2. Ограничения/наблюдения

- В сессии аудита команды pytest/ruff/mypy **не запускались** (read-only аудит, без изменения состояния/без длинных прогонов).
- CI для тестов/линта/типов не найден: в `.github/workflows/` только `pages.yml`.
- `demo.ps1` упомянут в `AGENTS.md`, но в `scripts/` отсутствует (`scripts/demo.ps1` не найден; есть `start-demo.ps1`).
- Маркеры pytest объявлены, но не проставлены в тестах — нельзя надёжно отделить mock/integration/e2e.
- В `backend/tests/` есть `__pycache__` — шум в дереве тестов (не влияет на pytest discovery по `test_*.py`, но загрязняет репозиторий).
- Реальный E2E draft (Ollama/GPU/RTX 3050) описан только runbook’ом (`docs/DRAFT_E2E_RUNBOOK.md`), не автоматизирован в CI.
- Документы статуса фиксируют незакрытые риски: `docs/ACCEPTANCE_CHECKLIST_17.md` и `docs/DRAFT_P0_P1_FINAL_REPORT.md` отмечают, что P0/P1 частично не подтверждены E2E на реальной модели; draft-generation benchmark/baselines A-E не выполнены.

## 5. Краткое резюме

Тестовая база большая по объёму (289 файлов, ~40.7k строк) и хорошо покрывает текущие MVP-слои (agents/verification/draft preflight+orchestrator helpers/RAG/DB/API) в основном на unit/mock/in-memory/ASGI уровне. Но для case-intelligence фаз 2-11 из ТЗ §25 целевые сущности и интеграционные цепочки фактически не покрыты (их компонентов/тестов по именам нет). Benchmark/gold/ablation инфраструктура частично описана в docs и имеет разрозненные eval-артефакты (`v5/v6/v7`, deepseek_quality), но формального gold dataset §20.1, полного набора метрик/runner’а §20.3-20.4, baselines A-E и ablation A-H не видно. CI на pytest/ruff/mypy отсутствует.

## 6. Top-5 рисков (тест/benchmark/CI)

1. **Нет покрытия целевых компонентов Phase 2-11 (§25)**: SourceSpanResolver/EvidenceRegistry/FactRegistry/Event/Dispute/Contradiction/Map-Reduce/Canonical Judgment Schema/Shadow pipeline — тестов и реализаций по именам не найдено.
2. **Нет автоматизированного real E2E и CI-gate**: только runbook для RTX 3050; `.github/workflows` содержит только `pages.yml`, нет pytest/ruff/mypy workflow.
3. **Маркировка тестов не работает**: markers объявлены, но не применяются; `integration/e2e/mock` нельзя выбрать, риск случайного запуска тяжёлых/неподходящих тестов или ложной уверенности.
4. **Нет формального gold/benchmark/ablation контура (§20-21)**: нет dataset по схеме §20.1, нет baseline A-E execution evidence, нет ablation matrix A-H; метрики качества можно трактовать субъективно.
5. **Риск регрессий на стыке двух оркестраторов**: есть и `draft_orchestrator/*`, и `orchestrator/*` с отдельными тестами; без контрактных интеграционных тестов на единый runtime-путь (UI/API→preflight→draft→verification→export) легко сломать пайплайн при Phase 1+.
