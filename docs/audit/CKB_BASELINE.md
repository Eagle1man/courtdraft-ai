# CKB — Phase 0: Safety & Repository Baseline

Дата: 2026-12-06  
ТЗ: `COURTDRAFT_CASE_KNOWLEDGE_WIKI_OPENCODE_SPEC.md` v1.0

## 1. Рабочая копия

| Параметр | Значение |
|---|---|
| Branch | `feat/fav-eir` |
| Commit | `ac717eb` |
| Working tree | clean на момент старта |
| Alembic head | `4a42372ae6fa` |

Пользовательские изменения не сбрасывались и не удалялись. Phase 0
выполнен до запуска субагентов; отчёты аудита пишутся в отдельные файлы,
код и миграции на этой фазе не меняются.

## 2. Baseline-проверки

| Проверка | Команда | Результат |
|---|---|---|
| Backend tests | `python -m pytest -q -p no:warnings` (cwd `backend`) | exit 0 |
| Ruff | `ruff check app tests alembic` | `All checks passed!` |
| Mypy | `mypy app` | `Success: no issues found in 398 source files` |

Baseline фиксирует только то, что текущий продукт зелёный до изменений CKB.
Это не подтверждает готовность CKB.

## 3. Фактическая карта репозитория

`backend/app` — модульный backend. Ключевые каталоги для CKB:

| Каталог | Что там фактически есть |
|---|---|
| `app/ingestion` | `extract.py`, `ocr.py`, `pipeline.py`, `chunking.py`, `injection.py`, `injection_guard.py`, `case_card.py` |
| `app/models` | `entities.py`, `hardware.py` — ORM-модели |
| `app/services` | `case_service.py`, `case_evidence_ingestion.py`, `case_evidence_worker.py`, `case_evidence_trace.py`, `fact_service.py`, `event_builder.py`, `event_identity.py`, `event_registry.py`, `evidence_links.py`, `evidence_link_builder.py`, `dispute_analyzer.py`, `contradiction_detector.py`, `case_analysis_package.py`, `map_reduce.py`, `document_versions.py`, `page_anchor.py`, `draft_service.py` |
| `app/extraction` | `deterministic.py`/`fact_extractor.py`, `schemas.py` — извлечение фактов |
| `app/rag` | `retrieval.py`, `store.py`, `laws.py`, `shared.py` |
| `app/verification` | `source_span_resolver.py`, `source_integrity.py`, `evidence_integrity.py`, `claims.py`, `gaps.py`, `numbers.py`, `dates`/`deadlines` и др. |
| `app/drafting` | `draft_output_schema.py`, `structured_output.py`, `evidence_context.py`, `claim_grounding.py`, `abstention.py`, `citation_contract.py`, `draft_output_prompt.py` |
| `app/draft_orchestrator` | оркестратор draft-пайплайна |
| `app/api/routes` | `cases.py`, `drafts.py`, `facts.py`, `claims.py`, `agents.py`, `audit.py` и др. |
| `backend/alembic/versions` | миграции, head `4a42372ae6fa` |
| `backend/tests` | pytest suite, включая `test_metrics_v15`, `test_evidence_context`, `test_claim_grounding`, `test_abstention`, `test_dispute_fixtures` |

## 4. Runtime и флаги (по `backend/app/config.py`)

| Настройка | Default |
|---|---|
| `llm_provider` | `mock` |
| `embedding_provider` | `mock` |
| `ollama_enabled` | `false` |
| `ollama_model` | `qwen2.5:1.5b` |
| `draft_structured_output_enabled` | `false` |
| `facts_enabled` | `false` |
| `model_routing_enabled` | `false` |
| `graphrag_enabled` | `false` |
| `hitl_enabled` | `false` |
| `orchestrator_enabled` | `false` |
| `multi_agent_enabled` | `false` |
| `case_ingest_enabled` | `false` |
| `case_fact_evidence_linking_enabled` | `false` |
| `case_evidence_versioning_enabled` | `false` |

Флаги читаются из `.env`; секреты в отчёт не копировались.

## 5. Что уже существует и может быть переиспользовано

Подтверждено наличием файлов и тестов:

- загрузка/OCR/парсинг: `app/ingestion/*`;
- ORM и миграции: `app/models/entities.py`, `alembic/versions`;
- факты и evidence: `app/services/fact_service.py`, `app/services/evidence_links.py`,
  `app/services/evidence_link_builder.py`, `app/extraction/*`;
- события и идентичность: `app/services/event_builder.py`,
  `app/services/event_identity.py`, `app/services/event_registry.py`;
- споры/противоречия: `app/services/dispute_analyzer.py`,
  `app/services/contradiction_detector.py`,
  миграция `20261206_0604_4a42372ae6fa_phase4_dispute_contradiction_registry.py`;
- RAG: `app/rag/retrieval.py`, `app/rag/store.py`;
- structured output v15: `app/drafting/draft_output_schema.py`,
  `app/drafting/structured_output.py`, `app/drafting/evidence_context.py`,
  `app/drafting/claim_grounding.py`, `app/drafting/abstention.py`;
- проверка span/цитат: `app/verification/source_span_resolver.py`,
  `app/verification/source_integrity.py`, `app/verification/evidence_integrity.py`;
- jobs: `app/services/jobs.py`, `app/services/job_state.py`,
  `app/services/job_recovery.py`, `app/services/case_evidence_worker.py`;
- API: `app/api/routes/*`.

## 6. Стартовые неизвестные для аудиторов

Это гипотезы/вопросы, а не факты. Их должны проверить SUBAGENT 0–5:

1. Где фактически хранится canonical text и page map и совпадают ли offsets с
   исходным текстом после OCR/нормализации.
2. Какая единица анализа используется сейчас: chunk, fact mention, assertion
   или event.
3. Какие поля provenance уже реально сохраняются в БД, а какие только
   вычисляются на лету.
4. Какие компоненты читают EvidencePack и можно ли добавить CKB как отдельный
   provider без изменения production path.
5. Какие gold-наборы и evaluator revisions реально существуют; можно ли
   переиспользовать их без изменения формул.
6. Есть ли реальные сетевые зависимости в ingestion/RAG/inference.
7. Где хранятся документы, embeddings, временные файлы и логи; как обеспечена
   case isolation.
8. Есть ли уже механизм версионирования документов и supersession, или его
   нужно создавать.

## 7. Решение по GATE 0

GATE 0 считается **PASS** для перехода к read-only аудиту:

- branch/commit/working tree зафиксированы;
- baseline tests/lint/types известны и зелёные;
- карта основных модулей и execution paths на уровне каталогов зафиксирована;
- открытые вопросы вынесены в явный список для аудиторов.

GATE 0 **не** означает, что архитектура CKB утверждена. Реализация не
начинается до GATE 1–2.
