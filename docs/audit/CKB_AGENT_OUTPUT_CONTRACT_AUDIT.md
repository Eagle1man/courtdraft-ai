# CKB Agent Output Contract Audit (read-only)

Дата: 2026-12-06
Область: `backend/app/drafting/*`, `backend/app/extraction/schemas.py`, `backend/app/answer_contract/*`, связанные тесты и точки интеграции.
Ограничения: без изменений кода/БД, без git/сети, без полного pytest. Только анализ.

## Статус фактов

- **CONFIRMED** — подтверждено кодом/тестом в этом репозитории (`path:line`).
- **HYPOTHESIS** — правдоподобный вывод из кода, но без прямого контракта/прогона.
- **UNKNOWN** — нельзя подтвердить по workspace (в т.ч. внешний ТЗ §9, не найденный в файлах репозитория).

## Команды / результаты (фактические)

| Команда | Результат |
|---|---|
| `Get-ChildItem docs/audit` | Подтверждено наличие каталога аудита; файл `CKB_AGENT_OUTPUT_CONTRACT_AUDIT.md` до записи отсутствовал (список без него). |
| `rg -n "parse_structured_answer|validate_draft_answer|..." backend/app/drafting` | Найдены точки использования/определения structured-output и citation contract. |
| `rg -n "parse_structured_answer|...|answer_contract" backend/tests` | Найдены тесты: `test_structured_output.py`, `test_draft_output_schema.py`, `test_draft_output_prompt.py`, `test_citation_contract.py`, `test_answer_contract.py`, `test_claim_grounding.py`, `test_structured_service.py`, `test_draft_preflight.py` и др. |
| `cd backend; python -m pytest tests/test_draft_output_schema.py tests/test_structured_output.py tests/test_draft_output_prompt.py tests/test_citation_contract.py tests/test_answer_contract.py -q` | **exit code 0**, 68 тестов прошло (по подсчету `.` в выводе), 17 warning DeprecationWarning из `langsmith` (не из audited кода). Полный pytest не запускался. |

## 1) Существующие механизмы structured output (draft)

### 1.1 Схема ответа (Pydantic, структурная)

**CONFIRMED.** `DraftAnswer`/вложенные модели определяют машиночитаемый контракт draft-ответа: `answer`, `summary?`, `sections[]`, `citations[]`, `facts[]`, `norms[]`, `needs_review[]`, `gaps[]`, `citations_status?` (`backend/app/drafting/draft_output_schema.py:18-24,198-248,330-342`). 
- Ограничения: `extra="forbid"` на моделях (`:55,97,128,150,173,201`), обязательные непустые строки (`_require_non_empty`/`_clean_text`, `:25-45`), `sections` min_length=1 (`:205`), citation span `start<=end` (`:84-88`), ID/quote чистятся (`:70-83,114-121,140-145,157-196,231-248`).
- Enum/литералы: `CitationStatus = SUPPORTED|UNSUPPORTED|CONTRADICTED|UNVERIFIABLE` (`:21`), `DraftCitationsStatus = complete|partial|missing|invalid` (`:22`).
- Нормализация alias: citation принимает `document_id` или `doc_id` через `AliasChoices` (`:56-60`), валидатор принимает канонический `document_id` (`:66-68`).
- JSON Schema экспортируется `answer_json_schema()` (`:262-265`), тестом подтверждена сериализуемость и required/enum (`backend/tests/test_draft_output_schema.py:144-167`).

### 1.2 Валидация

**CONFIRMED.** `validate_draft_answer(data)` возвращает `ValidationResult(ok, errors, warnings)` (`draft_output_schema.py:250-327`).
- Ошибки: вход не dict (`:290-296`), Pydantic ValidationError разворачивается в `loc: msg` (`:297-310`).
- Предупреждения (не ошибки): нет цитат вообще (`:312-314`), claim без fact_ids/evidence_ids (`:315-321`), противоречие `citations_status` vs наличие citations (`:322-326`).
- Важно: валидатор **не обращается к БД/источникам доказательств** и не проверяет существование ID (явно в docstring `:3-12`).

### 1.3 Парсер/ремонт форматного вывода

**CONFIRMED.** `parse_structured_answer(raw)` в `backend/app/drafting/structured_output.py` реализует parse+format-repair (`:1-12`, `:70-174`).
- Статусы: `VALID`, `INVALID_JSON`, `INVALID_SCHEMA`, `MISSING_WRAPPER`, `EMPTY_RESPONSE`, `TRUNCATED`, `FORMAT_REPAIRED` (`:36-46`).
- Raw сохраняется всегда в `StructuredParseResult.raw`; answer payload в `answer_text`; parsed JSON в `data` (`:49-69`, тест `tests/test_structured_output.py:320-345`).
- Извлечение wrapper `<answer>...</answer>` (`_ANSWER_RE`/`_extract_answer_text`, `:27-33,176-205`). Несколько answer-блоков -> берется последний (`:183-191`, тест `:61-70`). Открытый тег без закрытия -> `TRUNCATED` (`:192-198`, тест `:150-160`).
- Format-only repair (без переписывания фактов/дат/сумм/цитат, docstring `:8-11`): отсутствующий wrapper, но recoverable JSON (`:199-205,158-165`, тесты `:183-213`); code fence removal (`:237-245`, тест `:213-228`); извлечение JSON envelope из шума (`:246-256,258-305`, тест `:229-240`); семантика значений сохраняется (`тест :240-259`).
- JSON decode классифицируется как `TRUNCATED`/`INVALID_JSON` по маркерам/балансу скобок (`:303-358`).
- Schema validation: ленивый импорт `app.drafting.draft_output_schema` через `importlib` (`:361-410`), канонический вызов `validate_draft_answer`, fallback на другие имена/pydantic/jsonschema/minimal checks (`:376-517`). Невалидный корень/не-object -> `INVALID_SCHEMA` (`:137-146,309-318`).
- Результат `ok` только для `VALID`/`FORMAT_REPAIRED` (`:59-63`).

### 1.4 Промпт-контракт

**CONFIRMED.** `backend/app/drafting/draft_output_prompt.py` фиксирует v1 prompt contract (`:13-29`, `:91-151`).
- Обёртка `<answer>...</answer>`, один JSON-объект, ключи v1 совпадают со схемой (`:18-29,53-66`).
- Запрет отказа от подготовки проекта и запрет выдумки фактов/дат/сумм/норм/ссылок; gaps/needs_review при нехватке (`:100-111,121-129`, тесты `:90-108,192-199`).
- Цитаты только из переданных источников (`document_id/doc_id/page/quote`) (`:105-107,126-128`).
- Few-shot пример парсится JSON и проходит `validate_draft_answer` (`tests/test_draft_output_prompt.py:127-140`), содержит grounded citation/claim и gaps (`:141-199`).
- Детерминизм и version gate: `v1` only, иначе `ValueError` (`:76-89,94-96`).

### 1.5 Интеграция в runtime

**CONFIRMED.** 
- Генерация секции добавляет prompt addendum при `structured_enabled`: `request_text += build_draft_output_instruction(...)` (`backend/app/agents/draft_agent.py:1679-1684`).
- В structured-режиме отключается второй plain-text якорный retry (`:1693-1701`).
- Post-generation service validation включается флагом `draft_structured_output_enabled` (`backend/app/services/draft_service.py:556-576`).
- Валидируются **per-section raw responses** (не concatenated plain text), потому что runtime хранит JSON-ответ в `raw_response` (`:602-676`).
- При invalid structure: секция помечается `needs_review=True` + gaps `STRUCTURED_OUTPUT_INVALID`/конкретные ошибки; текст/экспорт не переписывается (`:587-742`, тесты `backend/tests/test_structured_service.py:114-151,152-176`).
- При отсутствии citations в структурно валидном ответе: `STRUCTURED_OUTPUT_MISSING_CITATIONS`, needs_review/gap/error (`:743-755`, тест `:178-214`).
- Ошибки валидатора изолированы (status `ERROR`, без мутации секции) (`:?` поведение подтверждено тестом `test_structured_service.py:216-240`).
- Audit/metrics записываются (`draft.structured_validation`, `structured_validation_*.json`) (`:787-820`, тест `:70-113`).

### 1.6 Citation contract (draft claims)

**CONFIRMED.** `backend/app/drafting/citation_contract.py` проверяет ссылки claim -> fact/evidence/document (`:1-6,499-570`).
- Статусы: `SUPPORTED/UNSUPPORTED/UNVERIFIABLE/CONTRADICTED` (`:26-33`).
- Вход: `ClaimCitation` + `CitationRef` (fact/evidence/doc/quote/page/char spans) (`:98-171`).
- Проверки: неизвестный статус, missing IDs, duplicate IDs, cross-case mismatch, document mismatch, quote mismatch (normalized), page/char mismatch, span ordering, ref IDs вне declared fact/evidence IDs, `SUPPORTED` требует fact_ids+evidence_ids, `UNSUPPORTED/UNVERIFIABLE` требуют `needs_review=true`, evidence без fact_ids запрещен (`:234-497`).
- Выход: `CitationValidation(ok/errors/warnings/claims[])` детерминированный (`:191-206,553-570`, тест `:210-237`).

### 1.7 Claim grounding (доп. слой)

**CONFIRMED.** `backend/app/drafting/claim_grounding.py` извлекает/нормализует claims и делает grounding с downgrade до needs_review (`:1-7,30-38,364-420,619-740` по grep/фрагментам).
- `extract_claims` не выдумывает отсутствующие поля; отсутствующие поля маркируются extraction errors и безопасным статусом (`tests/test_claim_grounding.py:117-152`).
- Дубликат `claim_id` помечается (`:154-169`).
- Quote normalization/match (кавычки/пробелы/ellipsis) (`:171-195`).
- Непроверяемые/выдуманные evidence не остаются SUPPORTED: downgrade + needs_review + ошибка (`:215-242`).
- **HYPOTHESIS:** модуль предназначен для более строгого post-LLM grounding, но в `draft_service._apply_structured_validation` сейчас прямой вызов только `validate_claim_citations` с пустыми maps (`draft_service.py:696-727`); фактическая активация `ground_claims` в production path не подтверждена этим чтением.

### 1.8 Evidence-context/source matching (ограничение текущей проверки)

**CONFIRMED.** В `DraftService._apply_structured_validation` citation grounding по ID фактов/доказательств фактически отключен пустыми мапами: `facts_by_id={}`, `evidence_by_id={}`, `documents_by_id={}` (`backend/app/services/draft_service.py:708-713`). Комментарий прямо фиксирует причину: модель не получает fact/evidence IDs, поэтому проверяется то, что есть в контексте (`:618-627`).
- Фактически проверяются source citations по переданным документам: `document_id` должен быть в `pack.documents`, quote должна нормализованно находиться в тексте документа (`:607-653,727-730`).
- Это предотвращает часть галлюцинаций ссылок на документ/цитату, но **не** доказывает привязку к `fact_id/evidence_span_id` из case graph.

## 2) Answer contract / preflight (не CKB, но reusable semantics)

### 2.1 Typed answer contract

**CONFIRMED.** `backend/app/answer_contract/contract.py` задает typed assertion contract: `AssertionKind` (legal_source/operative_fact/derived/procedural/human_input), `AbstainReason` (NO_CITATION/QUOTE_ABSENT/AMOUNT_INVALID/DATE_INVALID/LAW_NOT_FOUND/CHECKPOINT_PENDING), `ContractStatus` (pending/passed/failed/abstained) (`:16-38`).
- Инварианты: abstain требует reason; non-derived без citations запрещен; HUMAN_INPUT требует checkpoint_id (`:54-63`).
- `generatable` только для passed + not abstain (`:64-67`).
- `AnswerContractSet` отдает в prompt только generatable факты (`:69-96`, тест `tests/test_answer_contract.py:62-87`).

### 2.2 Deterministic preflight (facts)

**CONFIRMED.** `app/answer_contract/validation.py` делает preflight по `EvidencePack`: факт grounded по quote (`facts.py` uses `check_quote`), сумма/дата валидируются детерминированно (`:60-139`).
- Нарушения превращаются в `PreflightIssue` + abstained contract; блокирующие issues запрещают генерацию (`assert_can_generate` -> `GenerationStoppedError`) (`:37-59,140-172`).
- Причины: `QUOTE_ABSENT`, `AMOUNT_INVALID`, `DATE_INVALID`, `NO_FACTS`; gaps неблокирующие (`:109-148`).
- Тесты подтверждают STOP до генерации и непопадание ungrounded facts в prompt context (`tests/test_answer_contract.py:89-127`).

### 2.3 Draft preflight (document readiness)

**CONFIRMED.** `app/answer_contract/draft_preflight.py` — отдельный preflight готовности секций судебного решения (не замена answer preflight) (`:1-8,150-170`).
- Решения: `READY` / `READY_WITH_GAPS` / `BLOCKED` (`:45-53`).
- Секции: `intro/description/facts/evidence/legal/operative` (`:20-31`).
- Hard blocker: нет материалов вообще -> BLOCKED (`:184-205`).
- Section blockers/warnings: нет factual context -> facts blocked; нет evidence context -> evidence blocked; сумма отсутствует/конфликтна -> operative blocked; missing date -> warning only (`:207-258`).
- `assert_draft_can_generate` бросает только на BLOCKED; READY_WITH_GAPS разрешен (`:313-322`, тесты `tests/test_draft_preflight.py:72-173`).
- Маппинг preflight sections -> template keys для блокировки генерации (`:283-311`). Используется в draft service/orchestrator/API (`rg` refs: `services/draft_service.py:343-371`, `orchestrator/graph.py:20-22,170-219`, `api/routes/drafts.py:41,451,641`).

## 3) Что можно переиспользовать для CKB

| Механизм | Что переиспользовать | Статус |
|---|---|---|
| `draft_output_schema.ValidationResult` | Унифицированный формат структурной валидации `ok/errors/warnings` | CONFIRMED (`draft_output_schema.py:250-260`) |
| `structured_output.ParseStatus/StructuredParseResult` | Машиночитаемые failure semantics парсинга/ремонта + сохранение raw/answer_text/repairs | CONFIRMED (`structured_output.py:36-69`) |
| Format-only repair | Безопасный ремонт обёртки/JSON-envelope/code fence без изменения семантики | CONFIRMED (`structured_output.py:8-11,176-305`, tests) |
| Prompt-contract version marker | Версионирование схемы промпта (`v1`) + отказ при unknown version | CONFIRMED (`draft_output_prompt.py:13-16,76-89`) |
| `citation_contract` statuses + validator shape | `SUPPORTED/UNSUPPORTED/UNVERIFIABLE/CONTRADICTED`, needs_review rules, ID/case/quote/page/offset checks | CONFIRMED (`citation_contract.py:26-33,390-570`) |
| `claim_grounding` | Детерминированный downgrade/needs_review, duplicate/missing-field handling, quote normalization | CONFIRMED (`claim_grounding.py`, `tests/test_claim_grounding.py`) |
| `answer_contract` | Abstain reasons/status model, "no citation => abstain/block", prompt context only for passed facts | CONFIRMED (`answer_contract/contract.py`, `validation.py`, tests) |
| Draft preflight decisions | `READY/READY_WITH_GAPS/BLOCKED` как семантика частичной готовности | CONFIRMED (`draft_preflight.py:45-53,260-280`) |
| Existing task typing | `TaskType`/output budgets для draft tasks (`DRAFT_*`) — зачаток task-specific contract | CONFIRMED (`drafting/task_prompts.py:17-24`, `llm/output_budget.py:22-67`) |

## 4) Сопоставление 8 CKB task types из ТЗ §9 с существующими schema/prompt/validator

**UNKNOWN (в workspace).** Точный канонический список "8 CKB task types из ТЗ §9" в репозитории не найден: файла спецификации `COURTDRAFT_CASE_KNOWLEDGE_WIKI_OPENCODE_SPEC.md` в workspace нет; в `docs/audit/CKB_BASELINE.md`/`CKB_WORKPLAN.md` список не раскрыт (только ссылка на аудит output contract/task types в workplan). Поэтому ниже — **mapping framework** (HYPOTHESIS по именам task types, CONFIRMED по существующим примитивам).

| Предполагаемый CKB task type (HYPOTHESIS, по ТЗ §9 naming unknown) | Что есть сейчас (CONFIRMED) | Gap для GATE 2 |
|---|---|---|
| CKB-1 Fact/Entity extraction | Есть extraction payload/registry schema (`app/extraction/schemas.py:128-206`) и deterministic normalization (`:208-327`); answer preflight превращает извлеченное в grounded facts (`answer_contract/facts.py`, `validation.py`). | Нет CKB-специфичной input/output schema (entity IDs, provenance anchors, confidence policy), нет versioned contract для agent output. |
| CKB-2 Event/timeline construction | В кодовой базе есть event services (`services/event_builder.py` etc., по CKB baseline); output contract для event graph не найден в audited модулях. | Нужна schema с event_id/time_range/source_span/ordering/conflict refs; validator на chronology invariants. |
| CKB-3 Contradiction/conflict detection | Есть dispute/contradiction services и claim statuses `CONTRADICTED`/`UNVERIFIABLE` в citation/grounding contracts (`citation_contract.py:26-33`). | Нет task output schema для conflict objects (left/right claim, reason, evidence refs, severity). |
| CKB-4 Evidence linking / citation binding | Сильный задел: `citation_contract.py`, `claim_grounding.py`, source-quote checks в draft service (`draft_service.py:618-755`). | Нет единого CKB citation object (document/version/page/offset/span hash); service-level проверка сейчас не использует fact/evidence IDs. |
| CKB-5 Case summary / wiki materialization | Draft structured answer schema/prompt есть (`draft_output_schema.py`, `draft_output_prompt.py`), но это draft-секции, не CKB wiki page. | Нужна page schema (sections, claims, citations, gaps, provenance, render-safe markdown blocks). |
| CKB-6 Question answering over case knowledge | Есть `TaskType.LEGAL_QA` prompt skeleton (`drafting/task_prompts.py:18-120`) и generic LLM request/roles. | Нет structured QA output schema/validator/abstain contract, нет обязательного citation grounding. |
| CKB-7 Draft decision/section/operative | Есть `TaskType.DRAFT_DECISION/DRAFT_SECTION/DRAFT_OPERATIVE` (`task_prompts.py:20-23`), output budgets (`llm/output_budget.py:22-67`), draft structured schema/parser. | `task_prompts` не единый runtime источник для всех путей (см. docs references) — HYPOTHESIS по текущему охвату; нет task-specific JSON schema per draft subtype. |
| CKB-8 Verification / readiness / abstention | Есть answer preflight, draft preflight, structured validation, claim grounding, abstention semantics (`answer_contract/*`, `draft_preflight.py`, `claim_grounding.py`). | Нет общего CKB verification report schema (input refs, checks run, pass/fail/abstain, machine reasons, evidence). |

## 5) Чего не хватает для CKB (input/output schema, max sizes, retry, abstention, versioning)

### 5.1 Input/Output schema

**CONFIRMED gaps.**
- Нет CKB-специфичных Pydantic schemas для task input/output (case/wiki/materialization/verification tasks) в audited модулях; существующая `DraftAnswer` заточена под draft sections (`draft_output_schema.py:198-229`).
- `task_prompts.py` задает prompt templates, но не формальный JSON schema per task type (`task_prompts.py:17-24,96-167` по grep/чтению контекста).
- Extraction schema (`extraction/schemas.py`) описывает case-registry extraction, а не agent CKB task response envelope.

### 5.2 Max sizes / budgets

**CONFIRMED partial / gap.**
- Есть output budget для generation tasks (`llm/output_budget.py`, DRAFT_SECTION etc.) и `max_tokens` resolution в draft agent (`draft_agent.py:1737-1745,1799,1967`).
- **Gap:** в structured parser/schema нет ограничений на размер `raw`, число sections/claims/citations, длину quote/text/answer, число bytes JSON. `structured_output.parse_structured_answer` принимает любой `str` и пытается парсить целиком (`structured_output.py:70-175`).
- **Risk (HYPOTHESIS):** большой/патологический ответ может вызвать CPU/memory pressure на 8GB машине или скрытый truncation до валидного JSON.

### 5.3 Retry / repair policy

**CONFIRMED partial / gap.**
- Есть format-level repair (wrapper/fence/envelope) (`structured_output.py:176-305`).
- Есть generation retry в `draft_agent` (2 попытки, якорь для plain-text режима) (`draft_agent.py:1685-1718`), но structured mode явно не использует якорный plain-text retry (`:1693-1701`).
- **Gap:** нет schema-aware retry loop ("invalid JSON/schema -> ask model to repair to schema with errors") в audited draft structured path; service только помечает needs_review (`draft_service.py:731-755`).
- **Gap:** нет лимита repair attempts/repair budget/result classification for semantic repair (и это правильно, semantic repair запрещен).

### 5.4 Abstention / failure semantics

**CONFIRMED partial / gap.**
- Есть abstention/failure primitives: `needs_review/gaps/citations_status` в draft schema (`draft_output_schema.py:218-229`), `UNSUPPORTED/UNVERIFIABLE/CONTRADICTED` + needs_review rules (`citation_contract.py:31-33,475-491`), `AbstainReason/ContractStatus` (`answer_contract/contract.py:25-38`), draft preflight decisions (`draft_preflight.py:45-53`).
- **Gap:** нет единого CKB envelope статуса (`OK/ABSTAIN/FAILED/PARTIAL`) для всех task types; draft structured parser имеет свой ParseStatus, а domain preflight — свои enums.
- **Gap:** нет обязательного machine-readable `abstain_reason` в DraftAnswer; есть только свободные `needs_review/gaps`.

### 5.5 Versioning

**CONFIRMED partial / gap.**
- Есть `DRAFT_OUTPUT_SCHEMA_VERSION="v1"` и проверка версии (`draft_output_prompt.py:13,76-89`).
- DraftAnswer JSON schema не содержит явного `schema_version` поля; prompt содержит marker `[draft-output-contract:v1]` (`draft_output_prompt.py:136-140`).
- **Gap:** raw structured validation result в service не фиксирует schema/prompt version (`draft_service.py:564-785` пишет status/errors/warnings/sections/full но не версию схемы/промпта).
- **Gap:** нет версионирования citation contract / grounding contract / CKB task contracts.

## 6) Как гарантировать, что цитата не приходит из свободного текста модели

**CONFIRMED текущие guardrails + gaps.**

Текущее (частично):
- Prompt запрещает цитаты не из переданных источников (`draft_output_prompt.py:105-107,126-128`).
- Схема требует структурированную citation (`document_id/doc_id`, `quote`, optional page/offsets) (`draft_output_schema.py:47-88`).
- Service проверяет цитаты по реально переданным `pack.documents`: document_id должен существовать в контексте, quote должна находиться в тексте документа после нормализации (`draft_service.py:607-653,727-730`).
- Citation contract умеет проверять quote/page/offsets против evidence span и принадлежность case/document (`citation_contract.py:294-374,498-570`), но в текущем service вызове maps пустые (`draft_service.py:708-713`).

Что нужно для гарантии "не свободный текст" (GATE 2 design, HYPOTHESIS/recommendation):
1. **Разделить generated text и evidence references**: модель возвращает только `evidence_id`/`source_span_id` (+ опционально `claim_id`), но не свободный `quote` как источник истины.
2. **Серверный гидратор цитат**: quote/page/offset/document_id/version подставляются из EvidencePack/DB по ID; ответ модели без валидного ID = `UNSUPPORTED/ABSTAIN`.
3. **Контекст с ID-allowlist**: в prompt передавать только разрешенные evidence IDs и короткие handles; валидатор отклоняет любой ID вне allowlist (аналог `context_allows_citation` уже предусмотрен в `claim_grounding.py:23-29,320-345`).
4. **Fail-closed для SUPPORTED**: `SUPPORTED` допустим только при успешной server-side привязке к существующему span того же case/document version (`citation_contract` уже близок к этому правилу).
5. **Сохранять raw model output отдельно** от normalized/canonical citation block; в UI/API показывать canonical quote из источника, а не model quote.
6. **Для text-only fallback** (если ID нет): разрешать только deterministic substring match по каноническому источнику + пометка `needs_review`; не принимать paraphrase как citation.

## 7) Рекомендации для GATE 2 (без кода)

1. **Зафиксировать CKB Output Envelope v1 (общий)**: `task_type`, `task_version`, `schema_version`, `status(ok/abstain/failed/partial)`, `payload`, `citations[]`, `needs_review[]`, `gaps[]`, `errors[]`, `raw_model_output_ref`, `input_refs`. Переиспользовать `ValidationResult`/ParseStatus стиль.
2. **Сделать task-specific payload schemas** (отдельно от draft): extraction, timeline/events, conflicts, citation binding, summary/wiki, QA, verification/readiness. Не перегружать `DraftAnswer`.
3. **Ввести canonical Citation schema**: `source_id/document_id/version_id/page_start/end/char_start/end/quote_hash/quote_text_canonical/evidence_span_id`. `quote_text_canonical` заполняется сервером.
4. **Сделать server-side citation resolver обязательным**: model proposes IDs; resolver validates against allowlist + case/document/version + span; unsupported -> abstain/needs_review.
5. **Версионировать всё**: schema_version, prompt_version, validator_version, task contract version; писать в audit/metrics рядом с raw.
6. **Лимиты и fail-closed**: max raw bytes, max JSON depth/items, max claims/citations/quote length; превышение -> `INVALID_*`/`ABSTAIN`, не silent truncate.
7. **Retry policy**: только format/schema retry с передачей ошибок валидатора; ограничить N попыток; без semantic rewrite фактов; после исчерпания — needs_review/abstain.
8. **Единый abstain taxonomy**: расширить `AbstainReason`/draft gaps на machine codes (NO_SOURCE_ID, SOURCE_NOT_ALLOWED, QUOTE_NOT_FOUND, VERSION_MISMATCH, SCHEMA_INVALID, SIZE_LIMIT etc.).
9. **Подключить grounding в production validation path**: заменить пустые maps на реальные fact/evidence/doc/source registries или на evidence-context allowlist; иначе ID-grounding остается недоказанным.
10. **Тест-план GATE 2**: schema round-trip, unknown-version reject, oversize reject, missing citation ID, cross-case ID, quote mismatch, paraphrase citation, truncated JSON, duplicate IDs, raw preserved, abstain reason required.

## Риски

- **R1 (CONFIRMED):** draft structured validation проверяет цитаты по `document_id+quote` в `pack.documents`, но не по fact/evidence IDs (`draft_service.py:618-755`, особенно `:708-713`) — возможен "валидный" по тексту, но не привязанный к case evidence graph ответ.
- **R2 (CONFIRMED):** parser допускает format-repair и missing wrapper recovery (`structured_output.py:176-305`) — полезно для устойчивости, но без allowlist/ID resolver модель всё ещё может предложить правдоподобную цитату.
- **R3 (CONFIRMED):** нет size/depth limits в parser/schema (`structured_output.py:70-175`, schema models без max_length/max_items).
- **R4 (CONFIRMED):** version marker есть только в prompt (`draft_output_prompt.py:13,136-140`), не в сохраненном validation artifact (`draft_service.py:775-785`).
- **R5 (HYPOTHESIS):** task_prompts/output_budget и draft agent используют разные слои контрактов; единый источник истины для task-specific structured outputs не зафиксирован.

## UNKNOWN / ограничения аудита

- UNKNOWN: точный список и формулировки **8 CKB task types из ТЗ §9** (внешний spec не найден в workspace).
- UNKNOWN: полная production-цепочка использования `claim_grounding.ground_claims` (есть модуль/тесты, но прямое использование в draft_service не подтверждено).
- UNKNOWN: реальные лимиты модели/провайдера по structured output в runtime-конфигурации для CKB (вне audited кода).
- Не запускался полный pytest; выполнен только таргетный набор 5 тест-файлов (68 pass, exit 0).
