# Аудит интеграционных рисков (Phase 0, пакет A6)

Дата аудита: 2026-12-05 (по контексту сессии).  
Scope: draft pipeline / оркестрация / verification / тестовый контур / артефакты.  
Ограничение: read-only аудит; выводы основаны на фактах из репозитория.

## 1. Точки, где новый слой может сломать draft pipeline

### 1.1. Два параллельных оркестратора (риск рассинхронизации контракта)

- В коде присутствуют два стека:
  - `backend/app/draft_orchestrator/` (`models.py`, `section_plan.py`, `repair.py`, `router.py`, `cross_section.py`, `document_audit.py`) — модели/план/ремонт/роутер/аудит.
  - `backend/app/orchestrator/` (`graph.py`, `service.py`, `state.py`, `tools.py`, `trace.py`, `supervisor.py`) — runtime graph/service.
- Генерация драфта также проходит через `backend/app/services/draft_service.py` и `backend/app/agents/draft_agent.py` (по docs/тестам preflight/enforcement).
- Риск: Phase 1+ (case-intelligence слой) может быть встроен только в один путь (например, graph или service) и не попасть в другой, из-за чего UI/API/CLI дадут разные результаты.

### 1.2. Draft preflight — уже действующий gate, легко обойти новым кодом

- Факт: preflight реализован (`backend/app/answer_contract/draft_preflight.py`) и, по docs/тестам, используется в `draft_service.generate` и `orchestrator/graph.py` (`docs/DRAFT_P0_P1_FINAL_REPORT.md`, `docs/ACCEPTANCE_CHECKLIST_17.md`, тесты `test_draft_preflight.py`, `test_preflight_enforcement.py`, `test_drafts_preflight_api.py`).
- Риск: новый слой (Evidence/Fact/Event/Dispute) может запускать генерацию напрямую или формировать новый endpoint/джоб, минуя `draft_preflight`/`template_blockers`/`blocked_sections`.
- Последствие: возврат к исходной проблеме P0 (генерация без достаточных оснований / ложная «готовность»).

### 1.3. Контракт статусов секций/документа не унифицирован end-to-end

- В `draft_orchestrator.models` есть `SectionStatus`/`DraftResult`/валидация; в `draft_orchestrator.section_plan` есть `SectionRunStatus` (PARTIAL/BLOCKED/GENERATION_ERROR/OUTPUT_TRUNCATED и др.); в API/agent используются `SectionDraft.generation_status/needs_review/gaps`.
- `docs/ACCEPTANCE_CHECKLIST_17.md` фиксирует: section plan есть как код, но **не runtime state machine**; repair/router/cross-section/run metrics внедрены частично/не как полный runtime-контракт.
- Риск: новый слой введёт третий формат статуса/ошибки, и UI/export/verification будут интерпретировать его по-разному.

### 1.4. Verification/Source Integrity интегрированы не на всех уровнях

- Факт: `backend/app/verification/source_integrity.py` есть; по ACCEPTANCE проверка citations интегрирована в `verify_draft`, claim support — в runtime document audit; claim-level поддержка «не полностью закрыта» в runtime.
- Риск: новый case-intelligence слой будет генерировать claims/facts/events без обязательного `source_span`/`quote`/`document_id`, а verifier не заблокирует это единообразно.
- Точка поломки: `backend/app/verification/engine.py` vs `draft_orchestrator/document_audit.py` vs новые проверки Phase 2-11.

### 1.5. Маршрутизация задач/промптов

- Факт: `backend/app/drafting/task_prompts.py` введён, но `docs/ACCEPTANCE_CHECKLIST_17.md` отмечает незакрытость end-to-end разделения eval/product prompts и runtime routing.
- Риск: новый слой будет использовать собственные промпты/типы задач, обходя TaskType/guardrails/budgets, что приведёт к регрессии truncation/формата/«не знаю» поведения.

### 1.6. Экспорт/финальный артефакт

- Точки: `backend/app/api/routes/drafts.py` (export-docx), verification/staleness gate (описан в runbook/acceptance).
- Риск: новый слой добавит новые поля/статусы, но export gate продолжит смотреть только на старые признаки (`p0_count`, `is_stale`, старые verification fields), пропуская недоказанные claims.

## 2. Отсутствующие контракты / схемы / флаги

### 2.1. Отсутствуют (не найдены) контракты/компоненты из ТЗ §25

Не найдены по именам/структуре в `backend/app` и `backend/tests`: `SourceSpanResolver`, `EvidenceIntegrityValidator`, `EvidenceRegistry` (case-intelligence), `FactRegistry` (case-intelligence), `EventRegistry`/event identity, `DisputeAnalyzer`, `ContradictionDetector`, `Map-Reduce case analysis`, `UnifiedCaseRepresentation`, `CanonicalJudgmentSchema`, `CaseAnalysisPackage`, shadow draft pipeline.

Следствие: для Phase 2-11 нет стабильного API-контракта, который можно безопасно интегрировать и тестировать.

### 2.2. Схема gold/benchmark не оформлена как контракт

- ТЗ §20.1 требует поля: `case_id, document_id, fact_id, fact_text, char_start, char_end, page, quote, fact_category, event_id, evidence_id, party_position, dispute_status, contradiction_id`.
- В репозитории найден только `backend/tests/fixtures/requirements_benchmark.json` (другой формат/назначение). Единый gold schema/валидатор не найден.
- Нет зафиксированного контракта метрик/формата отчёта для runner’а §20.3-20.4.

### 2.3. Feature flags / runtime switches

- Есть базовые env-флаги режима (`LLM_PROVIDER`, `EMBEDDING_PROVIDER`, `OLLAMA_ENABLED`, `APP_ENV` и др. в `backend/app/config.py` / `.env` примерах по docs).
- Не найдено выделенных feature flags для: `shadow_mode`, `case_intelligence_pipeline`, `ablation_variant`, `baseline_variant`, `enable_event_registry`, `enable_contradiction_detector`, `enable_map_reduce`, `canonical_judgment_schema_v1` (по именам в репозитории не обнаружено; проверка выборочная).
- Риск: новый слой нельзя безопасно включать/отключать для baseline/ablation (§20.5, §21) и rollback.

### 2.4. CI/контракт качества

- `.github/workflows/` содержит только `pages.yml`; workflow для pytest/ruff/mypy/e2e smoke не найден.
- `scripts/demo.ps1` заявлен в `AGENTS.md`, но отсутствует в `scripts/` (есть `start-demo.ps1`) — риск сломанного операционного контракта.

## 3. Риски по данным / provenance / производительности

### 3.1. Provenance (высокий)

- ТЗ §20.1 и юридические правила проекта требуют доказуемую привязку фактов к источнику (документ/страница/абзац/quote/span).
- Текущий контур хранит citations/evidence items, но не видно единой span-схемы на уровне case-intelligence сущностей (char_start/end/event_id/dispute linkage) — это блокер для Phase 2-11.
- Риск: новый слой «нормализует» факты и потеряет точные spans/цитаты, нарушив правило «нет источника → не утверждать».

### 3.2. Целостность данных и миграции

- Проект должен переноситься между SQLite/PostgreSQL (`AGENTS.md`); новые сущности Phase 2-11 вероятно добавят таблицы/JSON/связи.
- Риск: использование PostgreSQL-специфичных типов/`ALTER COLUMN`/lazy-relationships вне greenlet приведёт к несовместимости DEV/RTX окружений.
- Риск данных: при отсутствии идемпотентных ключей для evidence/fact/event появятся дубли при повторном прогоне пайплайна.

### 3.3. PII/безопасность данных

- ТЗ §22 и AGENTS требуют local-only и отсутствие PII в логах/артефактах/трейсах.
- Риск: новый слой логирования/трейсинга (особенно при добавлении Map-Reduce/trace) сохранит сырой текст документов в `artifacts/`, `runs/`, логах или exception messages.
- Отдельный риск: runbook/eval артефакты уже содержат большие JSON-отчёты (`artifacts/eval/deepseek_quality.json` ~205 KB); нужен контроль PII перед расширением логирования.

### 3.4. Производительность / ресурсы

- Целевая среда включает CPU-only 8 GB (dev) и RTX 3050 (real). ТЗ §20.3 требует метрики Processing Time/Peak RAM/VRAM/Disk/LLM Calls/Tokens/Failure/Recovery.
- Текущие автоматизированные тесты в основном mock/in-memory; нет подтверждённого perf-baseline на реальном E2E (ACCEPTANCE/E2E runbook).
- Риск: Map-Reduce/доп. анализаторы кратно увеличат LLM calls/токены/латентность, а без budget/timeout/circuit-breaker заблокируют очередь генерации.

### 3.5. Воспроизводимость

- Нет зафиксированного CI/ablation протокола; артефакты v5/v6/v7 есть, но связка «код+prompt+dataset+seed+hardware+runtime» не оформлена как единый обязательный отчёт.
- Риск: «улучшение» нового слоя нельзя отличить от изменения модели/промпта/данных.

## 4. Приоритетные проверки перед Phase 1

### P0 (блокирующие)

1. **Зафиксировать runtime-контракт draft pipeline**: один документированный путь `UI/API -> preflight -> routing/plan -> generation -> verification/audit -> export` с точками входа в `draft_service` и `orchestrator/graph`.
2. **Ввести контрактные тесты на bypass preflight**: любой новый entrypoint генерации обязан проходить `draft_preflight`/`template_blockers`/blocked sections.
3. **Определить schema-контракты Phase 1/2 данных** (минимум Evidence/SourceSpan/Fact) с обязательным provenance (`document_id`, `page/paragraph/char_span`, `quote`).
4. **Включить CI smoke-gate**: `ruff`, `mypy`, `pytest -q` (минимум mock/unit + SQLite/in-memory) в workflow.

### P1 (до начала активной интеграции)

5. **Согласовать единый статусный контракт** (`SectionStatus` / `SectionRunStatus` / API status / generation_status) и адаптеры; добавить контрактные тесты сериализации.
6. **Добавить feature flags для новых слоёв** (off by default), чтобы Phase 2-11 не меняли поведение baseline.
7. **Зафиксировать gold dataset schema + валидатор** по §20.1 (пусть сначала на 5-10 кейсах) до реализации Event/Dispute/Contradiction.
8. **Проверить PII-safe logging**: запрет текста документов в логах/trace/artifacts, маскирование/идентификаторы.

### P2 (перед оценкой качества)

9. **Подготовить benchmark harness** (§20.3-20.4) и baseline A (§20.5 = текущий pipeline) на фиксированном наборе.
10. **Добавить perf-smoke на RTX 3050 profile** (вручную по runbook, но с обязательным JSON отчётом по полям §20.3 Performance).

## 5. Краткое резюме

Главный интеграционный риск — не отсутствие тестов вообще, а отсутствие формализованных контрактов для будущих case-intelligence слоёв (Phase 2-11) при уже существующих двух оркестрационных контурах. Текущий draft pipeline частично защищён preflight/verification тестами, но этот gate можно обойти при добавлении новых entrypoint’ов. До Phase 1 нужно зафиксировать runtime-контракт, provenance-схемы, feature flags и CI-smoke, иначе следующие фазы будут ломать draft pipeline незаметно.

## 6. Top-5 рисков (интеграция)

1. **Обход preflight/gate новым слоем** → генерация недоказанных фактов/невалидного драфта (прямая регрессия P0).
2. **Два оркестратора без единого контракта** (`orchestrator/*` и `draft_orchestrator/*` + `draft_service`) → рассинхрон поведения API/джоб/агента.
3. **Нет контрактов Phase 2-11 сущностей/provenance** (Evidence/Fact/Event/Dispute/Contradiction/Unified Representation) → потеря источников и невозможность честного benchmark.
4. **Нет CI и формального benchmark/ablation контура** → регрессии и «улучшения» не воспроизводимы.
5. **Производительность/PII при расширении пайплайна** (Map-Reduce/trace/logs) → утечки данных и деградация на 8 GB/RTX 3050 без budgets/контроля.
