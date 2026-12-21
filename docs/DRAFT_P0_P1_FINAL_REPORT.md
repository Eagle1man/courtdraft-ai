# Итоговый отчёт P0/P1: генерация проекта судебного акта

Дата: 2026-12-05. Статус: аналитическая сборка по коду/тестам/отчётам репозитория. Код, тесты, данные и git не менялись; новых прогонов не выполнялось.

Основание: ТЗ `writing-block (18).md` (разделы 15-17), отчёты `docs/DRAFT_GENERATION_ROOT_CAUSE_REPORT.md`, `docs/DRAFT_PREFLIGHT_FIX_REPORT.md`, `docs/DRAFT_PROMPT_EVAL_REPORT.md`, `docs/MODEL_TASK_COMPATIBILITY.md`, `docs/GENERATION_BUDGET_REPORT.md`, `docs/DRAFT_ORCHESTRATOR_REPORT.md`, `docs/DRAFT_GENERATION_BENCHMARK.md`, `docs/DRAFT_LORA_DECISION.md`, `docs/ACCEPTANCE_CHECKLIST_17.md`, `docs/EVAL_V5_RESULTS.md`, а также фактические модули и тесты в `backend/`.

Ограничение: в отчёте нет выдуманных метрик. Где запуск не выполнялся или данные отсутствуют, указано «не измерено/не подтверждено».

## 1. Что было сломано (три причины 0% генерации)

| № | Причина | Цепочка/механизм | Подтверждение |
|---|---|---|---|
| 1 | Draft блокировался до вызова модели | `ANSWER_PREFLIGHT` требовал grounded суммы/даты как универсальный стоп: `answer_contract.validation.assert_can_generate` → `GenerationStoppedError` → `ABSTAIN` (orchestrator) / ошибка генерации (draft service). Для проекта решения отсутствие одной суммы/даты не означает невозможность подготовить доступные разделы. | `docs/DRAFT_GENERATION_ROOT_CAUSE_REPORT.md`; код цепочки: `backend/app/answer_contract/validation.py`, `backend/app/orchestrator/graph.py`, `backend/app/orchestrator/service.py`, `backend/app/services/draft_service.py`. |
| 2 | Eval/промпт ставили модели задачу проверки, а не генерации | Draft-задачи интерпретировались как «проверить утверждение». Модель отвечала отказом вида «В материалах дела не найдено подтверждения…»; tool-calls были валидны, JSON парсился, но draft coverage оставался 0. | `docs/DRAFT_GENERATION_ROOT_CAUSE_REPORT.md`, `docs/DRAFT_PROMPT_EVAL_REPORT.md`, `docs/EVAL_V5_RESULTS.md`, `docs/DRAFT_GENERATION_BENCHMARK.md` |
| 3 | Обучение, eval и продукт решали разные задачи | Обучение/адаптер — tool-use extraction/link lineage (DR-Tulu2-4B + LoRA, `<answer>{json}</answer>`, `search/webterminal`). Eval — agentic QA/покрытие key facts (`draft_coverage`). Продукт — секционная plain-text генерация проекта судебного акта по `EvidencePack`. Дополнительно: малый output budget и ограниченный/усекаемый контекст. | `docs/DRAFT_GENERATION_ROOT_CAUSE_REPORT.md`, `docs/MODEL_TASK_COMPATIBILITY.md`, `docs/GENERATION_BUDGET_REPORT.md`, `docs/DRAFT_LORA_DECISION.md`. |

## 2. Что сделано по P0

### 2.1. Draft preflight (отдельный контракт готовности draft)

- **Модуль есть / подключено в runtime (частично по продуктовой поверхности).**
- Файлы: `backend/app/answer_contract/draft_preflight.py` (`DraftDecision` READY/READY_WITH_GAPS/BLOCKED, `DraftPreflightReport`, `DraftGenerationBlocked`, `draft_preflight()`, `assert_draft_can_generate()`, `template_blockers()`), `backend/app/services/draft_service.py` (вызов preflight перед генерацией, логирование решения, передача `blocked_sections` в генератор), `backend/app/orchestrator/graph.py` (draft preflight + assert в плане).
- Фактическое поведение: пустой `EvidencePack` => BLOCKED с причиной; нет фактического контекста => блокируется секция `facts`; нет доказательств => блокируется `evidence`; нет суммы => блокируется только `operative`; конфликт сумм/явный gap о конфликте => `operative` блокируется, сумма не выбирается автоматически; нет даты => warning/requirement, не блокер. `READY_WITH_GAPS` не останавливает весь документ.
- Тесты: `backend/tests/test_draft_preflight.py` (12) — ready/gaps/blocked, отсутствие даты/суммы, конфликт сумм, пустой pack, assert, JSON round-trip, регрессия «ANSWER preflight блокирует, DRAFT preflight допускает».

### 2.2. Preflight enforcement (блокировки секций до модели)

- **Модуль/механизм есть / подключено в `DraftService.generate` → `generate_draft`.**
- Файлы: `backend/app/answer_contract/draft_preflight.py` (`template_blockers()`), `backend/app/services/draft_service.py` (строит `blocked_sections`), `backend/app/agents/draft_agent.py` (`blocked_sections` параметр; заблокированная секция не уходит в модель, получает `needs_review=True`, `generation_status="PREFLIGHT_BLOCKED"`, reason в `error`).
- Тесты: `backend/tests/test_preflight_enforcement.py` (5) — маппинг preflight→template keys, skip blocked section без вызова модели, сериализация отчёта; `backend/tests/test_draft_e2e_mock.py` (6) — полный mock-pass, missing amount блокирует только operative, missing factual context блокирует established без выдумки, порядок секций/детерминизм.

### 2.3. Task routing / prompt unification

- **Модуль task prompts есть; системный draft-section prompt подключён к `draft_agent`; полная runtime-маршрутизация TaskType не подтверждена.**
- Файлы: `backend/app/drafting/task_prompts.py` (`TaskType`: LEGAL_QA/FACT_EXTRACTION/DRAFT_DECISION/DRAFT_SECTION/DRAFT_OPERATIVE, 5 system prompts, `build_task_prompt()`, общие draft-правила §4.3 включая «не выдумывать», «позиция стороны ≠ факт», противоречия, `ТРЕБУЕТ ПРОВЕРКИ`, частичная генерация, запрет выдумки норм/подмены судебной оценки). `backend/app/agents/draft_agent.py` использует `draft_section_system()` в `SYSTEM_PROMPT`.
- Что не подтверждено как закрытое: явная передача `TaskType` во всех runtime-путях генерации; согласование продуктового plain-text секционного контракта с eval tool-use JSON контрактом (`<answer>{json}</answer>`). Eval draftfix подготовлен (`scripts/kaggle/patch_draft_prompts.py`, `artifacts/eval_upload/eval_draftfix.jsonl`), но прогон после патча не зафиксирован.
- Тесты: `backend/tests/test_task_prompts.py` (23) — enum/dispatcher/ошибка неизвестного типа, обязательные draft-правила, маркер проекта (не готовый акт), LEGAL_QA допускает «не найдено подтверждения», draft не трактует отказ как результат, builder включает материалы без усечения.

### 2.4. Context budget

- **Модуль есть / подключено в `draft_agent` для отбора документов.**
- Файлы: `backend/app/llm/context_budget.py` (`ContextBudget`, `build_budget()`, `estimate_tokens()`, `select_fragments()`, `ContextSelection` с included/excluded/used_tokens/truncated/complete). `backend/app/agents/draft_agent.py` использует `select_fragments()` в `_full_document_blocks()`; не поместившиеся документы логируются с причиной и числом токенов.
- Ограничение: это не полный token-budget manager всего prompt; срезы facts/spans/law/query/amounts-dates и иные места из аудита бюджета остаются предметом дальнейшей проверки (см. `docs/GENERATION_BUDGET_REPORT.md`).
- Тесты: `backend/tests/test_context_budget.py` (24).

### 2.5. Output budget

- **Модуль есть / подключено в `draft_agent`.**
- Файлы: `backend/app/llm/output_budget.py` (`OutputTask`, `OutputBudget`, `DEFAULT_OUTPUT_BUDGETS`, `budget_for()`, `resolve_max_tokens()`, `is_output_truncated()`). `backend/app/agents/draft_agent.py` вызывает `resolve_max_tokens(OutputTask.DRAFT_SECTION, ...)` для LLM-секций.
- Ограничение: реальный `num_predict`/поведение обрезки на живой Ollama/модели не измерялось.
- Тесты: `backend/tests/test_output_budget.py` (32).

### 2.6. Generation status

- **Модуль есть / подключено в `draft_agent`.**
- Файлы: `backend/app/llm/generation_status.py` (`GenerationStatus`: GENERATED/OUTPUT_TRUNCATED/EMPTY_OUTPUT/GENERATION_ERROR, `classify_generation()`, `GenerationResult`). `backend/app/agents/draft_agent.py` классифицирует результат, сохраняет `section_generation_status`, помечает truncation/empty.
- Ограничение: сквозная запись причин в постоянный диагностический след/БД/API-ответ для всех контуров не подтверждена.
- Тесты: `backend/tests/test_generation_status.py` (21).

## 3. Что сделано по P1

| Компонент | Файлы | Тесты (кол-во) | Статус | Комментарий |
|---|---|---:|---|---|
| Section Input Pack / план секций / сборка / статусы | `backend/app/draft_orchestrator/section_plan.py` (`SectionInputPack`, `build_section_input_pack()`, `plan_sections()`, `apply_section_status()`, `assemble_document()`, `document_readiness()`, `SectionRunStatus`) | `backend/tests/test_section_plan.py` (12) | Модуль есть; **не подключено** к runtime-генерации | Детерминированный план/вход/сборка реализованы и тестируются. Runtime `draft_agent`/`draft_service` их не используют; порядок секций в runtime идёт по шаблону агента. |
| Local repair loop (секционный) | `backend/app/draft_orchestrator/repair.py` (`classify_issues()`, `repair_section()`, `RepairOutcome`, лимит попыток) | `backend/tests/test_section_repair.py` (17), `test_local_repair_wiring.py` (8) | **Подключено** в `generate_draft` | Запускается только для model-секций со статусом `EMPTY_OUTPUT`/`OUTPUT_TRUNCATED`, максимум 2 попытки; rules-секции и обычные ответы не затрагиваются. |
| Cross-section validation | `backend/app/draft_orchestrator/cross_section.py` (`validate_document()`, проверки порядка/пустых/дублей секций, сумм/дат/повторов) | `backend/tests/test_cross_section.py` (17) | **Подключено** через runtime document audit | `audit_document` вызывается в `DraftService.generate`; проблемы логируются и учитываются в метриках, но не блокируют сохранение. |
| Section router | `backend/app/draft_orchestrator/router.py` (`route_sections()`, RULES/MODEL/SKIP, причины) | `backend/tests/test_section_router.py` (14), `test_router_integration.py` (6) | **Подключено** в `generate_draft` | `draft_agent` получает решение RULES/MODEL/SKIP из router; сохранён безопасный fallback для неполного ответа роутера. |
| Source Integrity / Claim Support | `backend/app/verification/source_integrity.py` (`check_source_integrity()`, `check_claim_support()`, `evaluate_claims()`, статусы VALID/DOCUMENT_NOT_FOUND/QUOTE_NOT_FOUND/EMPTY_QUOTE и SUPPORTED/UNSUPPORTED/CONTRADICTED/UNVERIFIABLE) | `backend/tests/test_source_integrity.py` (15), `test_verify_draft_citations.py` (8) | **Частично подключено** | В `verify_draft` проверяется существование документов из citations (`MISSING_SOURCE`, HIGH); claim support используется в runtime document audit; сквозная claim-level привязка каждого утверждения ещё не включена. |
| Generation metrics | `backend/app/llm/generation_metrics.py` (`compute_metrics()`, `format_metrics()`, n/a при нулевом знаменателе), `backend/app/llm/run_metrics.py` | `backend/tests/test_generation_metrics.py` (17), `test_run_metrics.py` (12) | **Подключено** | После генерации `DraftService.generate` пишет JSON-метрики в `storage_dir/run_metrics`; ошибка записи не ломает генерацию. |

Дополнительно (P1-контрольные сценарии/интеграция в mock): `backend/tests/test_draft_control_scenarios.py` (20) покрывает контрольные сценарии на уровне моделей/функций (preflight gaps/block, context overflow selection, plan/assembly, generation status, repair-изменение одной секции, JSON round-trip и т.д.). Это **не** E2E продуктового контура с Ollama/GPU.

## 4. Что измерено фактически и что не измерено

### 4.1. Измерено фактически (существующие eval-артефакты)

Источник чисел: `docs/EVAL_V5_RESULTS.md`, `docs/DRAFT_GENERATION_BENCHMARK.md` (числа зафиксированы в этих отчётах; часть исходных `artifacts/.../results.json` могла быть перезаписана последующими прогонами и не является стабильным первоисточником).

| Метрика | v5 | v6 | v7 |
|---|---:|---:|---:|
| n (все задачи) | 34 | 34 | 34 |
| Fact recall | 0.2885 (28.8%) | 0.4808 (48.1%) | 0.5192 (51.9%) |
| Draft coverage | 0.0 | 0.0 | 0.0 |
| Link accuracy | 0.3333 (1/3) | 0.6667 (2/3) | 0.6667 (2/3) |
| Citation precision | 0.5263 (10/19) | 0.7619 (16/21) | 0.8824 (15/17) |
| Hallucination avg | 0.7647 | 0.7059 | 0.4706 |
| Tool call valid | 1.0 (71/71) | 1.0 (75/75) | 1.0 (68/68) |
| Refusal on negative | 1.0 (6/6) | 1.0 (6/6) | 0.0 (0/6) в сохранённом results.json; `docs/EVAL_V5_RESULTS.md` фиксирует, что это артефакт старой версии скорера, ручной пересчёт текущим скорером = 6/6 |
| Avg steps | 3.0882 | 3.2059 | 3.0 |

Контекст v5 (из `docs/EVAL_V5_RESULTS.md`): регрессия v5 относительно v7 связана с плейсхолдером `search("обстоятельство делу")` в 20% обучающих траекторий после переформулировки fact-вопросов; это подтверждено разбором (вопросы с плейсхолдером: fact recall 0.0% при n=9, без плейсхолдера 66.7% при n=3).

**Draft-задачи (2 кейса):** `lora-case-044-draft-06`, `lora-case-045-draft-06` — в v5/v6/v7 `draft_coverage=0.0`, `citations=[]`, `needs_review=true`; tool-calls валидны, `answer_parse_error=null` (по root-cause/benchmark отчётам). Поведение — семантический отказ QA-типа («не найдено подтверждения…») или зацикливание инструмента (v6 case 044), а не ошибка парсера. Причины: неверная постановка задачи (генерация интерпретирована как проверка утверждения) + рассинхрон контуров обучения/eval/продукта; отдельно в продукте генерация блокировалась preflight до модели.

**Важно:** эти числа — offline agentic-QA eval (tool-use JSON контур), не доказательство продуктовой draft-генерации.

### 4.2. Не измерено

- E2E продуктовый контур `UI → API → Task Router → DRAFT_PREFLIGHT → LLM Client → Local Model → Section Generation → Validation → Document Builder → Final Result` на реальной локальной модели.
- Прогоны на Ollama/GPU/RTX 3050 (на машине аудита Ollama недоступна; live-прогон не выполнялся).
- Сравнительные эксперименты Baseline/A/B/C/D/E на одинаковых тестовых делах.
- n>=3 повторов для draft-конфигураций, bootstrap CI/delta, статистическая устойчивость.
- Фактические preflight-метрики (§11.2): Draft Preflight Accuracy, Eligible Case False Block Rate, Section Block Accuracy, Model Invocation Rate.
- Фактические метрики генерации/достоверности на продуктовых кейсах: Generation Start/Section Completion/Draft Completion/Truncation/Valid Draft Structure, Fact Grounding Precision/Recall, Unsupported Claim Rate, Source Span Validity, Claim Support Accuracy, Amount/Date Accuracy, Legal Grounding, Cross-Section Consistency.
- Результаты прогона `artifacts/eval_upload/eval_draftfix.jsonl` после патча draft-промптов (файл есть, числовой результат не зафиксирован).
- Human review юридической корректности/применимости норм.

## 5. Остаточные риски и точный следующий шаг

### Остаточные риски

1. **Частичная готовность P1 снижена, но не устранена:** router, local repair, cross-section audit, generation metrics и проверка документов из citations уже подключены к runtime. Не подключены полностью: `section_plan` как единый план/state-machine, claim-level Source Integrity/Claim Support для каждого утверждения. Без этого доказательность остаётся неполной.
2. **Runtime-контур всё ещё смешанный:** preflight enforcement и generation status/budgets подключены, но TaskType-маршрутизация/контракт ответа продукта и eval не унифицированы end-to-end; существует риск повторной подмены «генерация секции» задачей QA/JSON другого формата.
3. **Доказательность неполная:** нет сквозной привязки «каждое существенное утверждение → источник/цитата → проверка support» в runtime-верификаторе; Source Integrity и Claim Support не подключены к `verification/engine.py`.
4. **Наблюдаемость неполная:** generation metrics/context budget selection не агрегируются в диагностический артефакт прогона; причины неполной генерации фиксируются локально в секции, но сквозной аудит/трасса E2E не подтверждена.
5. **Решение по LoRA преждевременно:** по `docs/DRAFT_LORA_DECISION.md` новый Draft LoRA сейчас не нужен/не обоснован до закрытия P0/P1 и получения продуктового baseline.

### Точный следующий шаг

1. **Завершить интеграцию оставшихся P1-модулей в runtime:** подключить `section_plan` как единый план/state-machine секций и включить claim-level Source Integrity/Claim Support для каждого существенного утверждения. Router, local repair, cross-section audit и run metrics уже подключены.
2. **Сделать один контролируемый E2E-прогон на локальной модели (Ollama/GPU, CPU-only режим разработки не подходит для реального качества):** один и тот же набор кейсов, фиксированный `.env`/модель/промпт/бюджеты, сохранение трассы (preflight decision, route, prompt/context stats, finish_reason, generation_status, citations, verification, final text). Сначала Baseline/A/B на маленьком наборе (§12), затем только после стабильности — расширять до C/D/E и n>=3.

## 6. Итоговая таблица P0/P1

| Блок | Пункт | Статус | Основание |
|---|---|---|---|
| P0 | Подтверждена цепочка блокировки preflight | Выполнено (аудит/код) | `DRAFT_GENERATION_ROOT_CAUSE_REPORT.md`, `DRAFT_PREFLIGHT_AUDIT.md`, код `answer_contract/validation.py`, `services/draft_service.py`, `orchestrator/graph.py` |
| P0 | Создан отдельный DRAFT_PREFLIGHT | Выполнено | `draft_preflight.py` + подключение в `draft_service.py`/`orchestrator/graph.py`; тест `test_draft_preflight.py` |
| P0 | Отсутствие отдельной суммы/даты не блокирует весь проект | Выполнено (unit/mock) | `draft_preflight.py` правила; `test_draft_preflight.py`, `test_draft_control_scenarios.py`, `test_draft_e2e_mock.py` |
| P0 | Сохранено корректное поведение LEGAL_QA | Частично | `task_prompts.py` + `test_task_prompts.py`; runtime/E2E на реальной модели не подтверждён |
| P0 | Eval ставит задачу генерации, а не проверки утверждения | Частично | `DRAFT_PROMPT_EVAL_REPORT.md`, `eval_draftfix.jsonl` подготовлен; прогон после патча не зафиксирован |
| P0 | Product prompt и eval prompt согласованы по типу задачи | Частично | `draft_agent.py` использует `draft_section_system()`; TaskType/контракты eval-product полностью не сведены |
| P0 | Установлена реальная специализация адаптеров | Не подтверждено | `MODEL_TASK_COMPATIBILITY.md`, `DRAFT_LORA_DECISION.md`: специализация для продуктового draft не доказана |
| P0 | Исключена неподходящая маршрутизация LoRA | Не подтверждено | Явной runtime-маршрутизации LoRA под draft-задачу не подтверждено кодом/прогоном |
| P0 | Измерен фактический context budget | Частично | `context_budget.py` + `test_context_budget.py`; фактический токен-бюджет на живой модели не измерен (`GENERATION_BUDGET_REPORT.md`) |
| P0 | Измерен output budget | Частично | `output_budget.py` + `test_output_budget.py`; реальный output/обрезка на Ollama/GPU не измерены |
| P0 | Устранено молчаливое усечение | Частично | `select_fragments` в `draft_agent`, `generation_status`; не все места усечения и не сквозной аудит покрыты |
| P0 | Причины неполной генерации регистрируются | Частично | `generation_status.py`/статусы секций в `draft_agent`; сквозной диагностический след E2E не подтверждён |
| P1 | Разделы можно генерировать независимо | Частично | План/статусы есть в `section_plan.py`; runtime использует секционный цикл `draft_agent`, но не общий plan/state-machine |
| P1 | Поддерживается частичная генерация | Частично | `READY_WITH_GAPS` + `blocked_sections` enforcement; подтверждено unit/mock, не E2E |
| P1 | Работает сборка итогового документа | Частично | `assemble_document()` и `DraftResult.text`; подтверждено unit/mock, не E2E runtime |
| P1 | Сохраняются источники утверждений | Частично | EvidencePack/SectionInputPack/citations есть; сквозное сохранение в финальном продукт-артефакте не подтверждено |
| P1 | Проверяются цитаты | Частично | Есть `source_integrity` и проверки/фильтрация в существующих контурах; единая runtime-проверка не подтверждена |
| P1 | Разделяются Source Integrity и Claim Support | Частично (модуль) / не подтверждено (runtime) | `source_integrity.py` + тесты есть; в verifier/runtime не подключено |
| P1 | Работает локальный repair | Частично (модуль) / не подтверждено (runtime) | `repair.py` + тесты есть; подключён только не этот механизм (в runtime глобальный fix/retry) |
| P1 | Выполняются end-to-end тесты | Не подтверждено | Есть mock/control/unit тесты; реального E2E с Ollama/GPU нет |
| P1 | Получены сравнительные метрики | Частично | Есть v5/v6/v7 offline eval; нет Baseline/A/B/C/D/E draft E2E метрик |
| P2 | Новый Draft LoRA нужен сейчас | Не выполнено / не обосновано | `DRAFT_LORA_DECISION.md`: сначала закрыть P0/P1 и получить продуктовый baseline |