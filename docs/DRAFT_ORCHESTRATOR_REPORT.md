# Draft Orchestrator / доказательная генерация — отчёт (Этап 7)

Дата: 2026-06-06  
Область: только анализ (код/тесты/данные/git не менялись).

Источники ТЗ: `C:\Users\diorl\AppData\Local\Temp\opencode\uploads\8a7ec8cb-1937-4e68-b4dd-3811c0a9cc15\writing-block (18).md`, разделы 7–10, 15 (этап 7).  
Фактические артефакты кода: `backend/app/draft_orchestrator/*`, `backend/app/answer_contract/draft_preflight.py`, `backend/app/llm/generation_status.py`, `backend/app/agents/draft_agent.py`, `backend/app/services/draft_service.py`, `backend/app/orchestrator/graph.py`, `backend/app/verification/*`, тесты `backend/tests/test_draft_orchestrator_models.py`, `backend/tests/test_section_plan.py`, `backend/tests/test_draft_preflight.py`, `backend/tests/test_generation_status.py`.

## 1. Карта «требование §7–§10 → что реализовано → файл/класс → тест»

| Требование (ТЗ) | Статус | Что реализовано (факт) | Файл/класс/функция | Тест/проверка |
|---|---|---|---|---|
| §7.1 Обязательный структурированный формат результата (summary/facts/legal/decision/risks/citations/review_required) | Частично / не в этом контуре | Есть структурированные модели draft-результата: `DraftSection` (status/text/citations/gaps/claims/is_factual), `DocumentPlan`, `DraftResult`, `FactClaim`+`Citation`, `IssueMatrix/EvidenceMatrix`. Но формат не совпадает с примером §7.1 и не используется в runtime-генерации. | `backend/app/draft_orchestrator/models.py`: `Citation`, `FactClaim`, `DraftSection`, `DocumentPlan`, `DraftResult`, `IssueMatrix`, `EvidenceMatrix`, `validate_draft_result` | `backend/tests/test_draft_orchestrator_models.py` (`test_valid_result_roundtrip`, `test_fact_without_source_is_error`, `test_validate_draft_result_reports_empty_source`, и др.) |
| §7.2 «Ответ без источника не считается ответом» (факт обязан иметь цитату) | Частично | В моделях: `FactClaim.source: Citation` обязателен; `DraftSection` требует `citations` для factual READY/VALIDATED; `claims` без `citations` секции запрещены; `validate_draft_result` ловит пустой source. В runtime draft-агента citations собираются из evidence-пакета по категориям/документам, но не как строгая привязка каждого фактического утверждения к span-цитате по схеме §7.1. | `backend/app/draft_orchestrator/models.py` (`FactClaim`, `DraftSection._validate_section`, `validate_draft_result`); runtime citations: `backend/app/agents/draft_agent.py` (`build_section_prompt`, `SectionDraft.citations`) | Модельный контракт: `test_draft_orchestrator_models.py`. Для runtime-генератора отдельного теста на «каждое утверждение имеет цитату» в этих 4 тестах нет. |
| §7.3 Проверки после генерации (ссылки существуют, цитаты поддерживают вывод, извлечение норм, нет процессуальных событий без источника, анти-выдумка) | Частично | Runtime-проверки есть в verifier/engine и детерминированных правилах: цитаты/ссылки на документы фильтруются в orchestrator (`filter_citations`), верификация ищет неподдержанные суммы/даты/лица/ссылки на нормы, forbidden refs, leakage, proof gaps, evidence assessment, claim checks и др. Проверка «норма извлечена из источника» есть косвенно через legal/law checks, но не как отдельный этап извлечения норм по §7.3. | `backend/app/orchestrator/graph.py` (`filter_citations`, `final`); `backend/app/verification/engine.py` (`verify_draft`); `backend/app/verification/deterministic.py`; `backend/app/verification/claims.py`; `backend/app/verification/date_engine.py`; `backend/app/verification/numbers.py`; `backend/app/verification/legal_refs.py`/`laws.py`/`forbidden_refs.py` (по импортам engine) | Прямо в указанных 4 тестах не покрыто; есть кодовые проверки в `verification/*`. (Другие тесты verification в репозитории существуют, но в рамках задачи не запускались/не анализировались подробно.) |
| §7.4 Различать Source Integrity и Claim Support | Не реализовано как отдельные метрики | В коде есть близкие сигналы: `numbers.amounts_str/money_amounts_kopecks` (наличие сумм в источниках), `claims.build_claims` помечает `SUPPORTED/INSUFFICIENT_EVIDENCE`, `validate_draft_result` проверяет source. Но отдельных метрик/полей/отчётов с именами `Source Integrity` и `Claim Support` нет. | `backend/app/verification/numbers.py`; `backend/app/verification/claims.py` (`build_claims`, `summarize_claims`); `backend/app/draft_orchestrator/models.py` | Нет теста на разделение этих двух метрик. |
| §7.5 Не выдумывать факты до/вместо Fact Extraction | Частично | Draft использует EvidencePack/trace context/материалы дела; prompt содержит provenance-правила (`build_section_prompt` в `draft_agent.py`: «НЕ добавляй факты/суммы/даты, которых нет в evidence»). Однако выделенного обязательного Fact Extraction pipeline как gate перед генерацией нет; есть сбор evidence pack и trace context. | `backend/app/agents/draft_agent.py` (`build_section_prompt`, `generate_draft`); `backend/app/services/draft_service.py` (`build_pack`, trace context) | Нет прямого теста на запрет генерации без fact-extraction этапа. |
| §8.1 Section Input Pack | Реализовано как модуль, не подключено | `SectionInputPack` собирает claims/objections/facts/contradictions/evidence/legal_sources/constraints/required_elements; есть `to_prompt_context()` (детерминированный текст). Сборка из `EvidencePack` реализована. | `backend/app/draft_orchestrator/section_plan.py`: `SectionInputPack`, `build_section_input_pack`, `_collect_contradictions` | `backend/tests/test_section_plan.py` (`test_build_section_input_pack_from_evidence_pack`, `test_to_prompt_context_is_deterministic_and_complete`, `test_section_input_pack_json_round_trip`, и др.) |
| §8.2 Порядок секций (intro/description/facts/evidence/legal/operative) | Реализовано в плане, частично в runtime | `plan_sections()` даёт фиксированный порядок 6 секций и required_elements. Runtime draft-агент работает по секциям шаблона (`template.sections`) и имеет rule/model split по ключам (`RULES_BUILT_SECTIONS`, anchors), но не использует `plan_sections()`/`SectionInputPack`. | `backend/app/draft_orchestrator/section_plan.py`: `DEFAULT_JUDGMENT_SECTIONS`, `plan_sections`; runtime: `backend/app/agents/draft_agent.py` (`generate_draft`, `SECTION_ANCHORS`, `RULES_BUILT_SECTIONS`) | `backend/tests/test_section_plan.py` (`test_plan_sections_order`). Для runtime-порядка/использования плана теста нет. |
| §8.3 Статусы секций (PENDING/RUNNING/GENERATED/PARTIAL/REVIEW_REQUIRED/BLOCKED/GENERATION_ERROR/OUTPUT_TRUNCATED) | Частично | В `section_plan.py` есть `SectionRunStatus` со всеми перечисленными статусами + функции обновления/сборки/готовности. В runtime `generate_draft` не ведёт этот state-machine; использует `DraftSection.needs_review/gaps/error` и строковый `generation_status` из LLM-классификации. `GenerationStatus` (LLM) содержит GENERATED/OUTPUT_TRUNCATED/EMPTY_OUTPUT/GENERATION_ERROR (без PENDING/RUNNING/PARTIAL/REVIEW_REQUIRED/BLOCKED). | `backend/app/draft_orchestrator/section_plan.py`: `SectionRunStatus`, `apply_section_status`, `document_readiness`; `backend/app/llm/generation_status.py`: `GenerationStatus`, `classify_generation`; `backend/app/agents/draft_agent.py` (установка `section_generation_status`, gaps на truncation) | `backend/tests/test_section_plan.py` (`test_apply_section_status_updates_only_one`, `test_document_readiness_counts_statuses`); `backend/tests/test_generation_status.py` |
| §8.4 Local repair loop (только проблемная секция, макс 2 попытки, потом REVIEW_REQUIRED/GENERATION_ERROR) | Не реализовано по спецификации | Есть retry на уровне LLM-вызова секции (второй prompt при плохом/пустом результате, другой max_tokens) и fallback на rules для некоторых секций. В orchestrator graph есть fix-loop на уровне всего draft (`fix_rounds`, возврат в `draft`, лимит `budget.max_fix_rounds`), а не локальный repair конкретной проблемной секции по фактам/суммам/датам. | `backend/app/agents/draft_agent.py` (`generate_draft`: цикл `for attempt, prompt in enumerate(prompts)`; fallback builders); `backend/app/orchestrator/graph.py` (`verify` формирует `fix_hints`, `fix` -> `draft`) | Нет тестов на local repair loop / 2 попытки / секционный repair. |
| §9 Внешняя оболочка / structured output (preflight, план, статус, факты/нормы/суммы/даты/проверки как структура) | Частично | Есть структурные модели: preflight report (`DraftPreflightReport`), section plan/input pack модели, generation status, claim/evidence/orchestrator модели. Но единый внешний JSON-контракт результата генерации по §7.1/§9 и обязательный constrained output/валидный JSON-ответ модели не реализованы в draft runtime. | `backend/app/answer_contract/draft_preflight.py`; `backend/app/draft_orchestrator/section_plan.py`; `backend/app/draft_orchestrator/models.py`; `backend/app/llm/generation_status.py` | Сериализация/round-trip: `test_draft_preflight.py::TestDraftPreflightSerialization`, `test_section_plan.py::test_section_input_pack_json_round_trip`, `test_draft_orchestrator_models.py::test_valid_result_roundtrip` |
| §10.1 Fact Grounding (нет факта без evidence, цитата подтверждает, нет выдуманных актов/дат) | Частично | Детерминированные проверки: unsupported amounts/dates в тексте помечаются (`mark_unsourced_amounts/dates`), evidence gaps/proof gaps, claims builder помечает missing evidence как `INSUFFICIENT_EVIDENCE`. Но нет полного claim-level grounding контура, привязанного к сгенерированным фактическим claims секции. | `backend/app/agents/draft_agent.py` (mark_unsourced_* вызовы); `backend/app/verification/claims.py` (`build_claims`); `backend/app/verification/engine.py` (`verify_draft`, proof gaps) | В указанных 4 тестах прямого покрытия нет. |
| §10.2 Amount Validation (сумма в источнике, правильное назначение, нет искажений, пересчёт, не угадывать при конфликте) | Частично | Реализовано: normalisation/kopecks (`numbers.py`), deterministic checks (`check_amounts_by_purpose`), mark unsourced amounts в draft agent, wrong-purpose findings -> gaps/review, penalty/totals checks в engine/claim checks. Preflight блокирует operative section при отсутствии/конфликте сумм. | `backend/app/verification/numbers.py`; `backend/app/verification/deterministic.py` (`check_amounts_by_purpose`, `check_total`); `backend/app/agents/draft_agent.py`; `backend/app/answer_contract/draft_preflight.py` | `test_draft_preflight.py` (amount missing/conflict). Отдельных тестов на amount-purpose/unsourced marking в этих 4 файлах нет. |
| §10.3 Date Validation (дата в источнике, не менять даты событий, не путать даты документа и события) | Частично | Реализовано: извлечение дат (`deterministic._dates`), проверка отсутствия даты в источниках (`check_dates`), date_engine для сроков/limitation, mark_unsourced_dates в draft agent. Различение «дата документа» vs «дата события» как отдельная семантическая проверка не выделено. | `backend/app/verification/deterministic.py` (`_dates`, `check_dates`); `backend/app/verification/date_engine.py`; `backend/app/agents/draft_agent.py` | В указанных 4 тестах прямого покрытия нет. |
| §10.4 Legal Grounding (норма существует, редакция применима, цитата совпадает, не подменять норму) | Частично (вне draft_orchestrator) | В verification engine есть проверки legal refs/laws/forbidden refs/material laws (`check_legal_refs`, registry checks, `check_forbidden_refs`). Это не часть draft_orchestrator, но часть общего verify-контура. | `backend/app/verification/engine.py` (импорты/проверки законов и ссылок); `backend/app/verification/laws.py`, `legal_refs.py`, `forbidden_refs.py` | Не в указанных 4 тестах. |
| §10.5 Cross-Section Validation (противоречия между секциями, одна сумма/даты/требования/вывод) | Частично | Есть точечные проверки: дубли сумм в резолютивке (`_duplicate_awards`), согласование цены иска/госпошлины/итогов, проверка claims/attachments/request consistency в claim-specific ветке. Единого cross-section validator для judgment-секций (intro/facts/legal/operative согласованность) нет. | `backend/app/verification/engine.py` (`_duplicate_awards`, checks around operative/request/attachments) | Не в указанных 4 тестах. |
| §10.6 Local Repair (чинить только проблемный фрагмент; запрещено переписывать весь документ/добавлять факты/нормы без источника) | Не реализовано | Автоматического local repair патчами по фрагментам нет. Graph fix-loop перегенерирует draft целиком (возврат в `draft` с `fix_hints`). | `backend/app/orchestrator/graph.py` (`verify` -> `fix` -> `draft`) | Нет. |

## 2. Что уже работает детерминированно

1. **Draft preflight (детерминированный gate readiness).**  
   `draft_preflight()` в `backend/app/answer_contract/draft_preflight.py` принимает `EvidencePack`, `case_id`, `document_kind`, `run_id`, `amount_conflicts`. Он:
   - блокирует весь draft при пустом `pack.items` (`BLOCKED`, hard blocker, все секции в `blocked_sections`);
   - при отсутствии фактического контекста блокирует секцию `facts`;
   - при отсутствии evidence-контекста блокирует секцию `evidence`;
   - при отсутствии сумм блокирует `operative` (но не весь документ);
   - при конфликте сумм (`amount_conflicts` или gap с конфликтом сумм) блокирует `operative` и явно предупреждает «суммы не выбирать автоматически»;
   - при отсутствии дат не блокирует, а добавляет warning/requirement;
   - возвращает `DraftPreflightReport` (`READY` / `READY_WITH_GAPS` / `BLOCKED`, `review_required`, available/blocked sections, requirements/warnings/blockers);
   - `assert_draft_can_generate()` бросает `DraftGenerationBlocked` только на `BLOCKED`.

2. **Section Input Pack / план секций / сборка (детерминированный слой моделей).**  
   `backend/app/draft_orchestrator/section_plan.py`:
   - `SectionInputPack` — нормализованный вход для одной секции (document_type/case_id/claims/objections/facts/contradictions/evidence/legal_sources/constraints/required_elements), `to_prompt_context()` детерминированно форматирует текст;
   - `build_section_input_pack()` строит pack из `EvidencePack` (категории claims/objections/facts/protocol/disputed/legal_position/evidence), дедуп фактов, противоречия извлекаются из gaps по ключевым словам;
   - `plan_sections()` возвращает фиксированный план judgment из 6 секций (`intro/description/facts/evidence/legal/operative`) с `required_elements`;
   - `apply_section_status()`, `assemble_document()`, `document_readiness()` дают детерминированные операции над планом.

3. **Сборка/статусы завершения (частично).**  
   - `section_plan.document_readiness()` считает статусы по плану.
   - `section_plan.assemble_document()` собирает документ по порядку, вставляя маркер `[РАЗДЕЛ НЕ СГЕНЕРИРОВАН: ...]` для пустых секций.
   - LLM-статус генерации классифицируется `classify_generation()/build_generation_result()` (`GENERATED`, `OUTPUT_TRUNCATED`, `EMPTY_OUTPUT`, `GENERATION_ERROR`).

4. **Проверки сумм/дат/цитат (детерминированные).**
   - Суммы: `backend/app/verification/numbers.py` (`to_kopecks`, `amounts_kopecks`, `money_amounts_kopecks`, `normalize_amount_strings`) — нормализация/сравнение без float-ошибок; `backend/app/verification/deterministic.py` (`check_amounts_by_purpose`, `check_total`) — сумма не из источников / не то назначение / несовпадение итога.
   - Даты: `backend/app/verification/deterministic.py` (`_dates`, `check_dates`) — дата есть в тексте, но не найдена в источниках; `backend/app/verification/date_engine.py` — проверка сроков/исковой давности (в engine подключается).
   - Цитаты/источники в runtime: `orchestrator/graph.py::filter_citations` удаляет цитаты на документы, которых нет в `EvidencePack.documents/items.source_document`; помечает удалённые как `[ЦИТАТА ИСКЛЮЧЕНА: источник не найден]`. В `draft_agent` секционные citations формируются из источников evidence items.

5. **Доп. детерминированные проверки генерации в draft_agent.**
   - `mark_unsourced_amounts` / `mark_unsourced_dates` (импортируются из `app.drafting.unsourced`) помечают суммы/даты без опоры на материалы и добавляют gaps/review.
   - `check_amounts_by_purpose` применяется после генерации; находки `AMOUNT_WRONG_PURPOSE` добавляются в gaps и поднимают `needs_review`.
   - При `OUTPUT_TRUNCATED` секция помечается review-required и получает gap.
   - Для `motivating` есть проверка `motivating_shortcoming`.
   - Для пустого/непригодного вывода есть fallback builders (`_build_established_section`, `_build_motivating_section` и др. по правилам).

## 3. Чего не хватает (по §7–§10)

1. **Section router с LLM** — не реализовано.  
   Нет компонента, который LLM-решением маршрутизирует/выбирает секции или стратегию по секциям. В `draft_agent.generate_draft` выбор фиксирован шаблоном + правилами (`RULES_BUILT_SECTIONS`/`allowed_model_sections`).

2. **Local repair loop** — не реализовано в требуемом виде.  
   Нет цикла «починить только проблемную секцию/фрагмент, макс 2 попытки, затем REVIEW_REQUIRED/GENERATION_ERROR». Есть только:
   - повторная попытка генерации той же секции с другим prompt/max_tokens внутри `generate_draft`;
   - глобальный fix-loop оркестратора (`graph.py`: verify -> fix -> draft) с `fix_hints`, который перегенерирует draft.

3. **Cross-section validation** — нет выделенного валидатора.  
   Есть точечные проверки (дубли сумм в резолютивке, кое-какие согласования в claim-драфте), но нет общего cross-section контракта/отчёта по противоречиям intro/facts/legal/operative (одна сумма/даты/требования/вывод).

4. **Source Integrity vs Claim Support как отдельные метрики** — не реализовано.  
   В коде нет явных метрик/полей с этими именами и раздельного отчёта. Есть только прокси-сигналы (`SUPPORTED/INSUFFICIENT_EVIDENCE` в claims, проверка цитат/источников, проверка сумм/дат по источникам).

5. **Полный контракт §7.1/§9 как runtime output** — не реализован.  
   Модели `draft_orchestrator.models` близки по идее, но не совпадают с требуемым JSON-контрактом (`summary/facts/legal_basis/decision/risks/citations/review_required`) и не подключены к фактической генерации.

6. **Жёсткий gate «каждое существенное утверждение имеет источник» в runtime** — частично.  
   Есть проверка фактов в моделях и точечные проверки сумм/дат/цитат, но нет end-to-end enforcement для всех существенных фактических утверждений сгенерированного текста.

## 4. Как встроено в продукт и оркестратор; что осталось не подключено

### Подключено в runtime

- **DraftService (`backend/app/services/draft_service.py`)**:
  - строит evidence pack (`build_pack`), применяет judge answers, law context, trace context;
  - при `answer_contract_enabled` и не `skip_answer_contract` выполняет `draft_preflight(...)`, логирует решение/счётчики секций и вызывает `assert_draft_can_generate(...)` (блок только на `BLOCKED`);
  - далее выбирает путь: `claim` -> `generate_claim_draft/verify_claim_draft`, иначе `multi_agent_enabled` -> pipeline, иначе `generate_draft` + `verify_draft`;
  - сохраняет draft/version/verification через `_persist`, пишет audit.

- **Orchestrator graph (`backend/app/orchestrator/graph.py`)**:
  - граф: `plan -> retrieve -> analyze -> draft -> verify -> (fix|final|abstain|failed)`;
  - `plan` загружает pack, вызывает `preflight_fn(pack)` (answer preflight через deps), затем отдельно вызывает `draft_preflight()` и `assert_draft_can_generate()` для draft;
  - `retrieve` получает corpus hits с фильтром `effective_on`;
  - `analyze` детерминированный (`deterministic_analysis`) или внешний `analyze_fn`;
  - `draft` вызывает `draft_fn`;
  - `verify` считает blocking issues (CRITICAL/HIGH), формирует `fix_hints`; неисправимые типы (`CLAIM_AMOUNT_UNPARSED`, `LAW_NOT_FOUND`, `PRACTICE_NOT_FOUND`) не уходят в fix-loop;
  - `fix` увеличивает `fix_rounds` и возвращает в `draft` (ограничение `budget.max_fix_rounds`);
  - `final` фильтрует цитаты по валидным источникам pack (`filter_citations`), применяет `guard_input(mode="strip")`, пишет trace/final record.

- **Draft agent (`backend/app/agents/draft_agent.py`)**:
  - генерирует по секциям шаблона, собирает prompt из evidence pack + full document blocks + traceable evidence/ledger context;
  - rule-built секции (`operative`, `objections`, `introductory`, `descriptive`, частично established/motivating по allowlist) собираются детерминированно;
  - LLM-секции: retry prompt, классификация generation status, postprocess, mark unsourced amounts/dates, проверка wrong purpose, motivating shortcoming, fallback при неуспехе.

- **Verification (`backend/app/verification/*`)**:
  - `engine.verify_draft` агрегирует множество детерминированных проверок (unsupported amounts/dates/persons/roles, law refs/forbidden refs, fee/penalty/resolution, objections/pretrial/evidence assessment, leakage/forbidden output, totals/duplicates, limitation/claim checks и др.), формирует `VerificationReport` со статусом.

### Не подключено / не используется в runtime

- `backend/app/draft_orchestrator/section_plan.py` (`SectionInputPack`, `build_section_input_pack`, `plan_sections`, `apply_section_status`, `assemble_document`, `document_readiness`) — экспортируется/тестируется, но не импортируется runtime-кодом.
- `backend/app/draft_orchestrator/models.py` (`DocumentPlan`, `DraftResult`, `IssueMatrix`, `EvidenceMatrix`, `validate_draft_result`) — не используются в runtime draft pipeline; фактический runtime использует другие dataclass-модели draft agent.
- Нет wiring’а для LLM section router, section-level repair loop, cross-section validator, отдельных метрик Source Integrity / Claim Support.

## 5. Риски

1. **Разрыв между «моделью оркестратора» и runtime.**  
   Есть протестированные модели/планировщик (`draft_orchestrator/*`), но боевой путь (`draft_service`/`draft_agent`/`orchestrator/graph`) их не использует. Это риск ложного ощущения готовности §8.

2. **Генерация может быть структурно собрана, но не доказательно замкнута по каждому утверждению.**  
   Цитаты/суммы/даты проверяются точечно, но полного claim-level evidence binding для всех фактических утверждений нет.

3. **Repair не локальный и может переписывать больше, чем нужно.**  
   Fix-loop оркестратора возвращает весь draft на перегенерацию; это противоречит цели §8.4/§10.6.

4. **Конфликт сумм блокирует только operative, но не предотвращает все косвенные числовые ошибки.**  
   Это лучше, чем авто-выбор, но downstream-секции всё равно могут ссылаться на проблемные данные, если попадут в контекст/источники.

5. **Нет явного разделения Source Integrity / Claim Support.**  
   Трудно объективно оценивать «цитата существует» отдельно от «цитата реально поддерживает вывод» (§7.4).

6. **Cross-section противоречия ловятся не системно.**  
   Точечные проверки есть, но нет общего контракта согласованности между секциями.

## 6. Порядок следующих шагов (предлагаемый)

1. **Подключить детерминированный оркестратор в runtime-path**: использовать `build_section_input_pack` + `plan_sections` как фактический вход/план перед генерацией (без LLM-роутера).
2. **Ввести единый runtime-статус секции** на базе `SectionRunStatus` (маппинг из текущих generation/error/review сигналов) и сохранять его в результате.
3. **Сделать section-level repair loop**: только проблемная секция, только по конкретным findings (сумма/дата/цитата/факт), лимит 2 попытки, затем `REVIEW_REQUIRED`/`GENERATION_ERROR`.
4. **Добавить cross-section validator** (суммы/даты/стороны/требования/резолютивка) отдельным шагом после сборки.
5. **Разделить метрики/флаги Source Integrity и Claim Support** в verification/reporting (отдельные поля и причины).
6. **После стабилизации детерминированного контура** рассматривать LLM section router только как оптимизацию, не как источник истины.

## 7. Чек-лист P1 из §17 (этап 7 релевантно) — статус с доказательством

| Пункт §17 | Статус | Доказательство / комментарий |
|---|---|---|
| P0: Реализован штатный draft preflight | **Сделано** | `backend/app/answer_contract/draft_preflight.py`: `draft_preflight()`, `DraftPreflightReport`, `DraftGenerationBlocked`, `assert_draft_can_generate()`; подключён в `backend/app/services/draft_service.py` и `backend/app/orchestrator/graph.py`; тест `backend/tests/test_draft_preflight.py`. |
| P0: Отдельная валидация готовности секций проекта | **Сделано (частично на уровне preflight/плана, не end-to-end)** | Preflight возвращает `available_sections/blocked_sections/section_blockers` (`draft_preflight.py`); планировщик секций/статусов есть (`section_plan.py`). Но runtime draft agent не исполняет план `section_plan.py`. |
| P0: Убраны ложные блокировки evidence/citations/суммы/даты на пустом месте | **Частично** | Есть регрессия-тест `test_answer_preflight_blocks_but_draft_preflight_allows` (`test_draft_preflight.py`): при отсутствии суммы/даты draft preflight даёт `READY_WITH_GAPS`, а не `BLOCKED`. Также конфликт/отсутствие сумм блокирует только `operative`, отсутствие даты — warning. Но это не доказывает отсутствие всех ложных блокировок в других контурах. |
| P0: Eval отделён от product prompt и generation path | **Не подтверждено в этом контуре** | В проверенных файлах нет доказательства разделения eval/product prompt. Требует отдельного аудита eval/промптов. |
| P0: Model alignment / budget / traceable context | **Частично** | Есть budget/traceable context признаки: `generation_status` классифицирует truncation; `draft_agent` учитывает `draft_max_tokens`/retry, использует traceable evidence/ledger; `graph` учитывает budget/fix rounds. Но полного подтверждения model alignment/budgets по §15.5 в рамках этого отчёта нет. |
| P1: Evidence plan / preflight / секционная генерация / сборка | **Частично** | Preflight есть. Section plan/input pack/assembly есть как модуль (`section_plan.py`). Секционная генерация есть в `draft_agent.generate_draft` по template sections, но не через `SectionInputPack/plan_sections`. |
| P1: Проверена полнота секций и статусов завершения | **Частично** | Есть `SectionRunStatus`, `document_readiness()`, маркер отсутствующей секции в `assemble_document()`. В runtime нет единого использования этого state-machine. |
| P1: Добавлена проверка сумм, дат, цитат | **Сделано (базовый уровень)** | Суммы/даты: `deterministic.py`, `numbers.py`, `date_engine.py`, mark_unsourced в `draft_agent.py`. Цитаты/источники: `graph.filter_citations`, citations в draft sections, model-level citation checks в `draft_orchestrator/models.py`. |
| P1: Включены cross-section validation и local repair | **Не сделано** | Cross-section validator отсутствует как отдельный механизм; local repair loop по §8.4 отсутствует (есть только глобальный fix-loop). |
| P1: Есть end-to-end тесты доказательной генерации | **Не подтверждено** | В заданных тестах есть unit/model/preflight/generation-status tests, но не end-to-end доказательной генерации полного pipeline. |
| P2: Dataset/LoRA для draft | **Не сделано / вне scope** | В проверенном контуре отсутствует. |

## 8. Итоговые выводы

- Draft preflight реализован и реально подключён в оба runtime-контура (`DraftService` и `orchestrator/graph`), причём блокирует только `BLOCKED`, а `READY_WITH_GAPS` пропускает с review.
- Детерминированные building blocks для §8 уже есть (`SectionInputPack`, план секций, статусы, сборка, валидация моделей), но они не встроены в фактический pipeline генерации.
- Проверки сумм/дат/цитат присутствуют на базовом уровне (нормализация, unsourced marking, deterministic checks, фильтрация цитат), но не образуют полного доказательного контракта «каждое существенное утверждение подтверждено источником».
- Главные незакрытые пункты этапа 7: LLM section router (если нужен), настоящий local repair loop на уровне проблемной секции, cross-section validation, и разделение метрик Source Integrity vs Claim Support.
- Текущий orchestration-path рабочий, но архитектурно раздвоен: новый draft_orchestrator слой пока не является источником истины для runtime.

## 9. Обновление 2026-12-05 (после отчёта)

Созданы и покрыты детерминированными тестами модули, которых не хватало на момент аудита:

| Механизм | Файл | Тесты | Подключение |
|---|---|---|---|
| Локальный repair loop (§8.4) | `backend/app/draft_orchestrator/repair.py` | `test_section_repair.py` (17), `test_local_repair_wiring.py` (8) | подключён в `generate_draft` для `EMPTY_OUTPUT`/`OUTPUT_TRUNCATED` |
| Cross-section validation | `backend/app/draft_orchestrator/cross_section.py` | `test_cross_section.py` (17) | подключён через runtime document audit |
| Source Integrity / Claim Support | `backend/app/verification/source_integrity.py` | `test_source_integrity.py` (15), `test_verify_draft_citations.py` (8) | проверка документов из citations — в `verify_draft`; claim support — в runtime audit |
| Section router §7 | `backend/app/draft_orchestrator/router.py` | `test_section_router.py` (14), `test_router_integration.py` (6) | подключён в `generate_draft` |
| Метрики §11.2 | `backend/app/llm/generation_metrics.py`, `run_metrics.py` | `test_generation_metrics.py` (17), `test_run_metrics.py` (12) | подключены: JSON в `storage_dir/run_metrics` |

Дополнительно: `draft_preflight.template_blockers()` → `generate_draft(blocked_sections=...)` — блокировки секций теперь enforced в `DraftService.generate`; заблокированный раздел не уходит в модель и сохраняет причину (`generation_status="PREFLIGHT_BLOCKED"`). Тесты: `test_preflight_enforcement.py`, `test_draft_e2e_mock.py`.

Остаётся главное: единый `section_plan` как state-machine, claim-level Source Integrity/Claim Support и подтверждение E2E на реальной локальной модели. Без E2E качество генерации остаётся недоказанным.