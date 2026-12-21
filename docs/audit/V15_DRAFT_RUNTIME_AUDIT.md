# V15 Draft Runtime Audit (Phase 0)

Дата аудита: 2026-12-06  
Ветка/коммит: `feat/fav-eir` / `24707cf Phase 3 runtime: adapter, event builder/shadow и Phase 2B enablement`  
Режим: read-only аудит кода (без git-операций, без сети).  

Основание: ТЗ `writing-block (20).md`, секции 1-5, 8-11 (файл задания: `C:\Users\diorl\AppData\Local\Temp\opencode\uploads\8d5c3e07-aba9-433a-a971-2505b1f1238b\writing-block (20).md`).

## 1) Где строится draft prompt и какой формат ответа ожидается

### Точка входа сервиса
- `backend/app/services/draft_service.py` -> `DraftService.generate(...)`:
  - строит `EvidencePack` (`build_pack`, `save_pack`/контекст), применяет law-context (`apply_law_context`), загружает ответы судьи и применяет к pack (`_judge_answers`, `apply_answers_to_pack`), при необходимости подмешивает `review_hints` в `pack.gaps`.
  - выполняет draft preflight: `app.answer_contract.draft_preflight.draft_preflight(...)`; при `BLOCKED` бросает `DraftGenerationBlocked` через `assert_draft_can_generate(...)`; при `READY_WITH_GAPS` получает `blocked_sections = template_blockers(...)` и передаёт их в генерацию.
  - вызывает `generate_draft(...)` из `app.agents.draft_agent`.
  - после генерации делает верификацию (`verify_draft`) и сохраняет draft/version/verification (`_persist`).

### Построение prompt
- `backend/app/agents/draft_agent.py` -> `build_section_prompt(section, pack, section_retrieval=None) -> tuple[str, list[str]]`:
  - формирует фактический контекст (`case_number/court/category/jurisdiction/participants/amounts/dates`).
  - собирает `evidence_blocks`: full-text блоки выбранных документов (`_full_document_blocks`), gaps, traceable evidence/ledger (`TRACEABLE_EVIDENCE_AND_LEDGER` из `pack.trace_context`/retrieval), law context (для `established`/`motivating`).
  - возвращает **plain-text** пользовательский prompt с инструкцией: `Напиши текст раздела "<name>" проекта судебного акта...` и список правил (`Не изобретай факты...`, `Если данных недостаточно -> NEEDS_REVIEW`, `Если нет нормы права -> NO_LAW_FOUND`).
  - возвращает `citations` как список имён документов, реально включённых в full-blocks (не citations модели).
- Системный prompt: константа `SYSTEM_PROMPT` в `draft_agent.py`, шаблонизируется `review/no_law`; базовый текст берётся из `backend/app/drafting/task_prompts.py` -> `draft_section_system()` (+ общие правила `_DRAFT_COMMON_RULES`).

### Ожидаемый формат ответа модели
- Ожидается **обычный текст раздела** (свободная проза/абзацы), а не JSON.
- Явных требований к JSON/`<answer>...</answer>`/schema в prompt нет.
- В коде `draft_agent.py` нет `json_mode`, `json_schema`, `stop`, нет JSON-парсинга ответа модели.
- LLM-вызов: `LLMRequest(messages=[system, user], role=LLMRole.GENERATION, temperature=0.1, max_tokens=...)`, затем `llm.generate(request)` (или через cache).

### Роутинг секций/оркестратор
- `generate_draft(...)` получает маршруты от `backend/app/draft_orchestrator/router.py` -> `route_sections(...)`:
  - `RULES` для `introductory/descriptive/objections/operative` (детерминированные билдеры).
  - `MODEL` для `established/motivating` только если разрешено (`allowed_model_sections`/config), иначе fallback в `RULES`.
  - `SKIP` для секций, заблокированных draft-preflight.
  - неизвестные ключи -> fallback `RULES`.
- Для RULES используются детерминированные функции (`_build_*_section`), модель не вызывается.
- `backend/app/draft_orchestrator/section_plan.py` содержит отдельный планировщик/сборщик (`plan_sections`, `SectionInputPack`, `assemble_document`) с фиксированным набором judgment-секций (`intro/description/facts/evidence/legal/operative`), но в текущем `generate_draft`/`DraftService.generate` он не используется (фактический runtime идёт через template sections + router).

## 2) max_tokens / stop / truncation / пустой или битый JSON

### max_tokens
- `draft_agent.generate_draft`: `max_tokens=resolve_max_tokens(OutputTask.DRAFT_SECTION, cfg.draft_max_tokens if attempt == 0 else cfg.draft_max_tokens_retry)` (первая/повторная попытка генерации секции).
- Repair-регенерация в `draft_agent.generate_draft` (внутренний `_regenerate`): `max_tokens=resolve_max_tokens(OutputTask.DRAFT_SECTION)` (без override).
- Бюджеты по умолчанию: `backend/app/llm/output_budget.py` -> `DEFAULT_OUTPUT_BUDGETS[OutputTask.DRAFT_SECTION].max_tokens == 900` (и общий резолвер `resolve_max_tokens` ограничивает сверху бюджетом задачи).

### stop / decoding constraints
- В `draft_agent.py` stop-последовательности не задаются (`LLMRequest.stop` не используется).
- `json_mode/json_schema` не задаются.
- На уровне LLM API поддержка есть: `backend/app/llm/base.py` (`LLMRequest.json_mode/json_schema/reasoning/stop`), `backend/app/llm/ollama_provider.py` (передаёт `format=json`/schema), `backend/app/llm/openai_provider.py` (json_schema/json_mode/stop), но draft runtime это не использует.

### Классификация truncation/empty/error
- `backend/app/llm/generation_status.py`:
  - `classify_generation(text, finish_reason, error)` -> `GENERATION_ERROR` / `EMPTY_OUTPUT` / `OUTPUT_TRUNCATED` / `GENERATED`.
  - truncation по `finish_reason` в `{length, max_tokens, max_output_tokens}` (case-insensitive).
- В `draft_agent.generate_draft` после каждого ответа модели вычисляется `generation_status = classify_generation(response.text, finish_reason=response.finish_reason)`.
- При `OUTPUT_TRUNCATED` секция помечается `needs_review=True`, добавляется gap про обрыв по лимиту токенов.

### Обработка пустого/битого JSON
- JSON не ожидается и не парсится в draft runtime.
- Пустой/непригодный **текст** обрабатывается так:
  - ` _postprocess()` очищает markdown/эха/повторы/маркеры; пустой результат превращает в текст с `NEEDS_REVIEW`.
  - `section_quality.unusable_reason()` определяет непригодность (слишком коротко, обрыв, повторы, эхо промпта, служебный мусор и т.п.).
  - При непригодном результате делается повтор с anchor-подсказкой (`SECTION_ANCHORS`) до 2 попыток.
  - Если статус `OUTPUT_TRUNCATED` или `EMPTY_OUTPUT`, запускается `draft_orchestrator.repair.repair_section(...)` с callback `_regenerate(...)` (max 2 attempts hard limit в repair).
  - `repair_section` сам классифицирует проблемы через `classify_issues(...)` (пусто/коротко, обрыв по маркерам/флагу, unsourced amount/date, no_citation при наличии `present_sources`) и останавливается на `FIXED/UNFIXED/NO_ISSUES/REPAIR_UNAVAILABLE`.
  - Если текст так и не получен, секция получает `error/gaps` (`Раздел не сформирован...`) и уходит в результат как needs_review.
  - Для `established/motivating` есть rule-based fallback, если секция пустая и ошибки модели не было (`generate_draft`, финальный fallback-блок).

## 3) Как формируются и проверяются citations; почему возможны `citations=[]`

### Как формируются citations
- В `build_section_prompt(...)` формируется список `citations`: добавляются имена документов только когда в prompt включены full-document blocks (`full_citations` из `_full_document_blocks`). Trace spans/facts/law context в `citations` не добавляются.
- В `generate_draft(...)` этот список передаётся в `SectionDraft.citations` для model-секций.
- Для rule-based секций citations формируются по-разному:
  - `descriptive/established/motivating/operative` собирают имена source_document из использованных evidence items.
  - `introductory/objections` (в текущих реализациях) часто возвращают пустые citations.
- Модельный текст не парсится на цитаты; runtime не извлекает citations из ответа LLM.

### Как проверяются citations
- `backend/app/verification/engine.py` -> `verify_draft(...)`:
  - D2 (только секция `operative`): каждая citation сверяется с `known_documents = {item.source_document for item in pack.items}` по базовому имени до запятой; отсутствие -> `IssueType.CITATION_DANGLING` (LOW).
  - Общая проверка citations по всем секциям (блок "Проверка цитат разделов"):
    - normalizes basename; сопоставляет с `pack.documents` и source_document из evidence items;
    - если не имя документа, допускает совпадение как нормализованной подстроки в тексте источников (`pack.documents.values()`);
    - иначе (если это похоже на имя/ссылку и есть doc index) -> `IssueType.MISSING_SOURCE` (HIGH).
- Дополнительно `draft_orchestrator/repair.classify_issues` может поднять `NO_CITATION`, но только когда `present_sources` передан и ни один source не найден в тексте секции. В `draft_agent` repair вызывается с `present_sources=list(pack.documents.keys()) or None`, т.е. проверка coarse (по наличию имени источника в тексте).

### Почему `citations=[]` возможны (факты кода)
- `build_section_prompt` добавляет citations только из full-document blocks; если full blocks не выбраны/пусты, citations пусты.
- Модель не обязана (и не получает схему) возвращать citations; runtime не извлекает их из текста.
- Некоторые rule-based секции не заполняют citations.
- Verification не требует наличия citations вообще (нет issue типа "citation missing" как обязательного контракта), кроме косвенных проверок dangling/missing при наличии citations и проверки `NO_CITATION` только в repair-пути для truncated/empty output.

## 4) Где нужно встроить JSON Schema / constrained decoding / validator (точки интеграции)

### Уже существующие точки в LLM-слое (можно использовать)
- `backend/app/llm/base.py`: `LLMRequest.json_mode`, `LLMRequest.json_schema`, `LLMProvider.generate_json(...)`.
- `backend/app/llm/ollama_provider.py`: прокидывает `json_schema` в `payload["format"]`, `json_mode -> format="json"`, парсит JSON (`_parse_json`, fenced JSON fallback) в `generate_json`.
- `backend/app/llm/openai_provider.py`: поддерживает `json_schema`/`json_mode`/`stop`, парсит JSON в `generate_json`.

### Точки в draft runtime, где сейчас нет structured output
- `backend/app/agents/draft_agent.py`:
  - `build_section_prompt(...)` (формат ответа/контракт в prompt).
  - блок вызова LLM в `generate_draft(...)` (создание `LLMRequest`, `generate()`/cache.generate()).
  - постобработка (`_postprocess`, `_strip_markers`, retry/repair ветки) — рассчитана на plain text.
  - формирование `SectionDraft` (нет поля для структурированного JSON payload/answer wrapper).
- `backend/app/services/draft_service.py`:
  - orchestration вокруг `generate_draft`/`verify_draft`/persist; здесь естественно валидировать contract до persist/verify или фиксировать статус invalid.
- `backend/app/answer_contract/*`:
  - `contract.py`/`validation.py`/`facts.py` — контракт фактов/abstain для evidence facts, не контракт draft-ответа.
  - `draft_preflight.py` — preflight готовности секций, не schema ответа.

### Практические места для внедрения (минимально инвазивно по архитектуре)
- Prompt/format: `draft_agent.build_section_prompt` (или отдельный builder в `drafting/task_prompts.py` / новом модуле контракта).
- Decode/parse: `draft_agent.generate_draft` (переключение на `generate_json`/schema-aware generate + wrapper extraction).
- Schema validation: новый validator рядом с draft contract (предпочтительно `answer_contract/` или отдельный `drafting/` модуль) + вызов из `draft_agent`/`draft_service` до принятия секции.
- Persist/reporting: `draft_service._persist` / audit metadata (сохранять статус валидации/сырой ответ/ошибки парсинга) — сейчас хранится только sections text/citations/gaps и verification issues.

## 5) Что менять в draft_agent / draft_service / answer_contract для получения `<answer>{JSON}</answer>`

### `backend/app/agents/draft_agent.py`
- Заменить контракт prompt: требовать ответ строго в формате `<answer>{...JSON...}</answer>` (и запретить текст вне wrapper) вместо "Напиши текст раздела...".
- Определить ожидаемую JSON-структуру (section payload) и передавать schema в `LLMRequest.json_schema` (или использовать provider-specific constrained decoding через существующий LLM слой); при необходимости выставлять `json_mode`/`stop` согласованно с wrapper.
- Перейти с `llm.generate()` на путь, который возвращает/позволяет валидировать структурированный ответ (или `generate_json` + собственный wrapper parser до JSON parse).
- Добавить разбор wrapper `<answer>...</answer>`, JSON parse, schema validation, нормализацию в `SectionDraft` (текст/цитаты/claims/needs_review/gaps) и машинно-фиксируемые статусы ошибок (`INVALID_JSON`, `MISSING_WRAPPER`, `INVALID_SCHEMA` и т.п. в metadata/gaps).
- Пересмотреть `_postprocess/_strip_markers/repair`: сейчас они заточены под свободный текст и могут повредить JSON/wrapper; repair должен чинить формат/схему, а не только "короткий текст".

### `backend/app/services/draft_service.py`
- В `generate(...)` фиксировать результат контрактной валидации (raw/parsed/validation status) в артефактах прогона (минимум в version/comment/issues/audit metadata; сейчас этого нет).
- Решить gate-поведение: блокировать persist/verify при invalid JSON или сохранять как invalid с явным статусом (сейчас сервис сохраняет то, что вернул `generate_draft`, и всегда запускает verify).
- При необходимости прокинуть режим/флаги контракта (strict schema, wrapper required) через settings/config, не хардкодом.

### `backend/app/answer_contract/*`
- Текущий `answer_contract` не описывает draft JSON output. Нужно добавить отдельный контракт для draft answer (например Pydantic-модель/схема секции или целого документа) и validator.
- Разграничить существующие контракты:
  - `answer_contract/validation.py` + `facts.py` = факт-контракты/evidence preflight.
  - `answer_contract/draft_preflight.py` = готовность evidence для секций.
  - новый draft-output contract = формат/схема ответа модели.
- В новый контракт заложить статусы из ТЗ (VALID/INVALID_JSON/INVALID_SCHEMA/MISSING_WRAPPER/EMPTY_RESPONSE/TRUNCATED/FORMAT_REPAIRED) как машинные поля результата валидации.

## 6) Риски для текущего runtime и совместимости

- **Ломается текущий plain-text пайплайн**: `_postprocess`, `_strip_markers`, `section_quality`, repair prompts, UI/рендер секций ожидают текст.
- **Смешение типов citations**: сейчас citations = имена документов (метаданные), а ТЗ требует evidence-grounded citations (fact/evidence IDs, spans/pages/status). Нужна миграционная стратегия (старое поле + новое структурированное поле) чтобы не сломать `verification.engine` и persisted `DraftVersion.citations`.
- **Verification несовместим с новым форматом**: `verify_draft` читает `section.text` и `section.citations` (doc-name semantics). Если citations станут структурными объектами/IDs, проверки D2/MISSING_SOURCE/quote checks нужно адаптировать.
- **Rule-based секции** (`RULES` route) сейчас возвращают не-JSON текст. При едином контракте потребуется либо оборачивать их в тот же JSON-контракт, либо явно разделять режимы.
- **Repair loop побочные эффекты**: repair callback сейчас просит "верни только чистый текст раздела" и классификатор не знает про JSON/schema; при JSON-контракте нужно отдельное repair-сообщение и валидаторные ошибки.
- **Cache ключи/совместимость**: `model_routing.cache.generate()` кэширует по запросу; смена формата prompt/schema может давать несовместимые попадания при старом кэше (нужна инвалидация/версионирование ключа).
- **Потеря доказуемости при "ремонте"**: автозаполнение citations/фактов без привязки к evidence нарушит инварианты ТЗ; валидатор должен это блокировать.
- **Runtime на слабой модели**: строгий JSON+schema может увеличить truncation/invalid rate; текущие лимиты `max_tokens=900` для секции и retry/repair заточены под короткий текст.

## 7) Точные файлы/функции (опорные)

- `backend/app/services/draft_service.py`
  - `DraftService.generate(...)` — оркестрация pack/preflight/generation/verify/persist.
  - `DraftService._persist(...)` — сохранение секций/verification/harness metadata.
  - `DraftService.apply_law_context(...)`, `build_pack(...)`, `_judge_answers(...)`.
- `backend/app/agents/draft_agent.py`
  - `build_section_prompt(...)` — сбор prompt и doc-name citations.
  - `generate_draft(...)` — роутинг секций, LLM request/response, truncation/retry/repair/fallback, сбор `DraftResult`.
  - `_postprocess(...)`, `_strip_markers(...)`, `_drop_*`, `_build_*_section(...)`.
- `backend/app/drafting/task_prompts.py`
  - `draft_section_system()`, `_DRAFT_COMMON_RULES`, `build_task_prompt(...)` (контракт системных инструкций).
- `backend/app/drafting/sections.py`
  - `resplit_sections(...)` (пересборка секций при ручной правке; text-heading based).
- `backend/app/draft_orchestrator/router.py`
  - `route_sections(...)`, `RouteKind`, `SectionRoute`.
- `backend/app/draft_orchestrator/section_plan.py`
  - `build_section_input_pack(...)`, `plan_sections(...)`, `assemble_document(...)` (не подключено к runtime generate_draft).
- `backend/app/draft_orchestrator/repair.py`
  - `classify_issues(...)`, `repair_section(...)`, `RepairStatus`.
- `backend/app/draft_orchestrator/document_audit.py`
  - `audit_document(...)` (cross-section/source/claim audit; отдельный контур от runtime draft generation).
- `backend/app/answer_contract/draft_preflight.py`
  - `draft_preflight(...)`, `template_blockers(...)`, `assert_draft_can_generate(...)`.
- `backend/app/answer_contract/contract.py`
  - `AnswerContract`, `AnswerContractSet` (citation-or-abstain инварианты для fact assertions).
- `backend/app/answer_contract/validation.py`
  - `preflight(...)`, `assert_can_generate(...)` (fact-level preflight, не draft JSON output contract).
- `backend/app/agents/evidence_pack.py`
  - `EvidenceItem/EvidencePack`, `build_evidence_pack(...)` (источник evidence/citations metadata).
- `backend/app/verification/engine.py`
  - `verify_draft(...)` — citation dangling/missing checks, claim/amount/date/procedure checks, итоговый статус.
- `backend/app/llm/base.py`
  - `LLMRequest` (`json_mode/json_schema/stop`), `LLMProvider.generate_json(...)`.
- `backend/app/llm/ollama_provider.py`, `backend/app/llm/openai_provider.py`
  - поддержка structured/json response и JSON parsing.
- `backend/app/llm/output_budget.py`
  - `OutputTask.DRAFT_SECTION`, `resolve_max_tokens(...)`.
- `backend/app/llm/generation_status.py`
  - `classify_generation(...)`, `GenerationStatus`.

## Фактический вывод (Phase 0)

- Текущий runtime формирует **plain-text** draft sections через prompt в `draft_agent.build_section_prompt` и `llm.generate()`; structured JSON-контракта/`<answer>` wrapper/JSON schema validation в draft path нет.
- Citations в runtime — это метаданные имён документов (из prompt evidence blocks / rule-based сборки), а не модельные evidence-grounded citations; поэтому пустые/грубые citations технически возможны.
- Для перехода на `<answer>{JSON}</answer>` нужен сквозной контракт: prompt + constrained decoding/schema + parser/validator + адаптация postprocess/repair/persist/verification.
