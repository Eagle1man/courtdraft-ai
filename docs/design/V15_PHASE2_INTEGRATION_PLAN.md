# V15 Phase 2 — План интеграции schema / constrained decoding (после Phase 1)

Статус: planning only (код не менялся).  
Основание: ТЗ `writing-block (20).md`, фазы 5/6/10-12 + фактический код репозитория.

## 0. Фактическая база (что уже есть)

### Контракт/парсинг (Phase 1 артефакты уже в дереве)
- `backend/app/drafting/draft_output_schema.py` — Pydantic-схема `DraftAnswer` (`answer/summary/sections/citations/facts/norms/needs_review/gaps/citations_status`), `answer_json_schema()`, `validate_draft_answer()`.
- `backend/app/drafting/structured_output.py` — `parse_structured_answer()` извлекает `<answer>...</answer>`, чистит code fence/обёртку, парсит JSON, валидирует схему, возвращает `ParseStatus` (`VALID/INVALID_JSON/INVALID_SCHEMA/MISSING_WRAPPER/EMPTY_RESPONSE/TRUNCATED/FORMAT_REPAIRED`). Факты/даты/суммы/citations не переписывает.
- `backend/app/drafting/draft_output_prompt.py` — prompt addendum с few-shot и wrapper `<answer>{...}</answer>` (v1 keys: `answer/sections/citations/claims/needs_review/gaps`; внутренняя форма claim/citation отличается от `draft_output_schema.py`).

### Текущий продуктовый путь генерации черновика
- `backend/app/services/draft_service.py:generate()` (стр. ~253+) после preflight/evidence собирает `EvidencePack` и вызывает:
  - `generate_draft(pack, template, provider=provider, blocked_sections=blocked_sections)` (`backend/app/agents/draft_agent.py:1452`) для обычного режима;
  - затем `verify_draft(...)` и сохранение результата.
- `backend/app/agents/draft_agent.py`:
  - `build_section_prompt(section, pack, section_retrieval=...)` (стр. ~356) собирает текстовый промпт секции (факты дела, evidence blocks, full-doc blocks, traceable spans/facts/ledger, law context, правила provenance).
  - `generate_draft(...)` (стр. ~1452) маршрутизирует секции (`route_sections`): `RULES` -> детерминированные `_build_*_section`, `SKIP` -> пустая секция с `PREFLIGHT_BLOCKED`, `MODEL` -> LLM.
  - Для MODEL-секций формирует `LLMRequest(messages=[system(SYSTEM_PROMPT), user(prompt)], role=GENERATION, temperature=0.1, max_tokens=resolve_max_tokens(...))` (стр. ~1632-1653), вызывает `llm.generate(request)` / cache, классифицирует `classify_generation`, пост-обрабатывает `_postprocess` (очистка/маркеры + проверка мусора), затем применяет `mark_unsourced_amounts`/`mark_unsourced_dates`, проверки качества/назначения суммы, repair loop (`repair_section`).
  - Результат — `DraftResult` с `SectionDraft.text` (свободный текст), не JSON.
- `_build_operative_section` (стр. ~801) — rules-based, без LLM; туда schema decoding не применим.

### LLM слой
- `backend/app/llm/base.py` — `LLMRequest` уже содержит `json_mode`, `json_schema`, `reasoning`, `stop`, `metadata`; `LLMResponse` содержит `text/model/provider/is_mock/finish_reason`.
- `backend/app/llm/ollama_provider.py` — при `json_schema is not None` передаёт `payload["format"] = request.json_schema`, иначе при `json_mode` передаёт `"json"`; `generate_json()` форсирует `json_mode=True` и мягко парсит JSON.
- `backend/app/llm/mock.py` — учитывает `json_mode`/эвристику, но **не учитывает `json_schema`** и не гарантирует валидность под переданную схему.
- `backend/app/llm/model_router.py` — роутит по `LLMRole`, прозрачно прокидывает `generate(request)`.

### Eval harness (артефакты)
- `artifacts/eval_bundle/eval/drtulu_parser.py` — ожидает `<answer>{...json...}</answer>`, парсит tool calls/answer JSON.
- `artifacts/eval_bundle/eval/eval_drtulu.py` — считает метрики по `answer_json` (`citations/facts/claims/...`, `draft_coverage` по `answer/sections/facts/citations`).
- `artifacts/eval_bundle/eval/real_generator.py` — агентный генератор (tool loop) с собственным промптом; если ответа нет, принудительно просит `<answer>{...json...}</answer>`; fallback-ответы уже JSON в wrapper.

## 1. Точная точка встраивания schema в draft section/operative generation

### Рекомендованный режим интеграции (минимальный риск для legacy)
Ввести **opt-in structured-режим** для MODEL-секций в `generate_draft()` (draft_agent), а не переписывать rules-секции.

Точки:
1. **Конфиг/feature flag** (новые поля в `backend/app/config.py`, читаются только из env): `draft_structured_output_enabled` (default `False`), `draft_structured_schema_version` (default `"v1"`), `draft_structured_max_repairs` (default `1`), опционально `draft_structured_mode` (`section_json` / `full_draft_json`, default `section_json`).
2. **Построение промпта** — `backend/app/agents/draft_agent.py`, функция `build_section_prompt(...)` (или обёртка рядом с ней):
   - оставить существующий factual/provenance prompt без потери контента;
   - при включённом structured-режиме добавлять user/system addendum из `app.drafting.draft_output_prompt` (`draft_output_system_addendum`/`draft_output_user_addendum` или `build_draft_output_instruction`), но **только после выравнивания контракта** (см. риск №1).
   - для `operative` rules-based (`_build_operative_section`) structured decoding не применять; если когда-либо понадобится LLM-operative, точка та же, но за отдельным флагом/route.
3. **Формирование запроса** — `draft_agent.generate_draft`, блок создания `LLMRequest` (стр. ~1632-1653):
   - добавить `json_schema=answer_json_schema()` (или секционную схему) и/или `json_mode=True` только когда flag включён;
   - передавать `metadata` с `case_id`, `section_key`, `schema_version`, `structured=true`.
4. **Обработка ответа** — сразу после `llm.generate(request)` и `classify_generation()` (стр. ~1654-1696):
   - если structured-режим включён: пропустить `response.text` через `parse_structured_answer()` (`app.drafting.structured_output`);
   - при `result.ok` брать канонический текст секции из структурированного payload (детерминированная проекция JSON -> section text), сохранять raw/parsed/repairs в metadata/лог;
   - при неуспехе — запускать форматный repair retry (см. п.4), затем fallback по политике (см. п.5).
5. **Сохранение/верификация** — `DraftService.generate()` (стр. ~465-495): не менять контракт сохранения `DraftResult.sections[].text`; дополнительно (под флагом) сохранять structured payload в `report/meta`/`harness`/отдельном поле metadata версии, не ломая существующие читатели.

### Почему не встраивать в `_build_*_section` rules
Rules-секции (operative/objections/introductory/descriptive/established/motivating при rules route) детерминированны и уже дают traceable текст; JSON-schema decoding для них не нужен и только добавит риск расхождения.

## 2. Передача `json_schema` в `LLMRequest` и Ollama `format`; mock/провайдеры без constrained decoding

### Ollama (уже поддержано транспортно)
- `LLMRequest.json_schema` -> `OllamaProvider.generate()` кладёт в `payload["format"] = request.json_schema` (`backend/app/llm/ollama_provider.py`).
- `json_mode=True` используется только как fallback (`payload["format"] = "json"`).
- Для structured-режима использовать **schema-first**: передавать `json_schema=...`; `json_mode` можно ставить true как вторичный сигнал, но schema имеет приоритет.

### Mock
- Текущее поведение: `MockLLMProvider.generate()`/`generate_json()` не знают `json_schema`.
- План изменения (Phase 2 impl): если `request.json_schema` задан, возвращать детерминированный JSON, валидный по минимально необходимым required-полям схемы (или по явному mock-шаблону для draft schema), завернутый в `<answer>...</answer>` только если этого требует prompt/режим; предпочтительнее возвращать сырой JSON/обёртку консистентно с контрактом парсера.
- Для тестов mock должен уметь режимы: valid, invalid_json, missing_wrapper, schema_invalid (через metadata/настройку), чтобы покрыть parser/repair.

### OpenAI/другие провайдеры без `json_schema` constrained decoding
- `openai_provider.py` сейчас не показан в скоупе задачи; при реализации Phase 2:
  - если провайдер не поддерживает schema/format — не падать;
  - использовать prompt addendum + `json_mode` (если есть) + пост-валидацию `parse_structured_answer()`;
  - capability фиксировать в metadata ответа (`structured_mode=requested|schema|json_mode|prompt_only`).

### Model router
- `ModelRouter.generate()` прокидывает `LLMRequest` как есть — изменений не требует, но в metadata полезно фиксировать фактический route/model для аудита.

## 3. Prompt addendum для `<answer>{JSON}</answer>`, few-shot

### Что использовать
- Базу брать из `backend/app/drafting/draft_output_prompt.py` (`ANSWER_WRAPPER_OPEN/CLOSE`, `draft_output_system_addendum`, `draft_output_user_addendum`).
- Few-shot должен быть **из той же схемы**, что и `answer_json_schema()`/валидатор (не независимый пример).

### Обязательные правила addendum
- Ответ строго в `<answer>{...JSON...}</answer>`; без текста до/после.
- JSON валиден по текущей schema version.
- Не выдумывать факты/даты/суммы/нормы/citations; отсутствующее -> `needs_review`/`gaps` и статусы `UNVERIFIABLE/UNSUPPORTED` по контракту.
- citations/evidence/fact ссылки только из переданного контекста (traceable spans/facts/ledger/evidence pack).
- Для negative/insufficient cases — не отказываться безусловно; возвращать частичный структурированный ответ с gaps/needs_review (см. п.6/9 ТЗ).

### Конкретное место вставки
- `draft_agent.SYSTEM_PROMPT` оставить общим; structured addendum добавлять:
  - либо в system message вторым блоком (когда flag on),
  - либо в user prompt хвостом (user addendum) непосредственно перед отправкой.
- Не дублировать противоречивые инструкции: addendum должен быть совместим с provenance-правилами `build_section_prompt()`.

## 4. Post-generation parser/validator + repair (только формат)

### Parser/validator
- Использовать `app.drafting.structured_output.parse_structured_answer()` как единый вход.
- Сохранить raw response всегда (в лог/метаданные/артефакт прогона) — уже соответствует требованию модуля.
- Статусы принимать как machine-readable: `VALID/INVALID_JSON/INVALID_SCHEMA/MISSING_WRAPPER/EMPTY_RESPONSE/TRUNCATED/FORMAT_REPAIRED`.

### Repair (только формат)
Разрешено (авто):
- извлечь JSON из wrapper/fence/окружающего текста;
- повторно запросить модель с тем же factual контекстом + диагностикой формата (`"верни только <answer>валидный JSON по схеме..."`) при `INVALID_JSON/MISSING_WRAPPER/INVALID_SCHEMA/TRUNCATED/EMPTY_RESPONSE`;
- максимум `draft_structured_max_repairs` (рекоменд. 1).

Запрещено (никогда):
- добавлять/менять факты, суммы, даты, нормы, citations, evidence IDs, page numbers, quotes;
- "чинить" смысл полей; только формат/обёртка/валидность JSON.

### Поведение при неуспехе
- Если после repair невалидно: не подменять выдуманным контентом.
- Пометить секцию/результат как требующий проверки (`needs_review=true`, `generation_status`/error с кодом parse status), сохранить raw+errors+repairs.
- В legacy-режиме (flag off) текущее поведение не меняется.

## 5. Feature flag default off/on? Как не сломать legacy

### Рекомендация
- Default: **OFF** (`draft_structured_output_enabled=false`).
- Включение: только env/config на тестовом стенде/конкретном прогоне.
- Rollout: dev/mock -> staging/eval -> selective runtime.

### Защита legacy
- При flag off: кодовый путь остаётся текущим (text sections + existing postprocess/repair).
- При flag on: structured parsing применяется только к MODEL-секциям; RULES/SKIP untouched.
- Никаких изменений схемы БД.
- Никакого изменения публичного API ответа по умолчанию; structured payload — additive (meta/report/internal artifacts).
- Existing tests, не относящиеся к structured mode, должны проходить без изменения env.

## 6. Изменения в eval harness (real_generator/eval_drtulu) для v15

### `artifacts/eval_bundle/eval/drtulu_parser.py`
- Оставить совместимость с текущим `<answer>...</answer>` форматом.
- Для v15 можно переиспользовать те же статусы/логику из `app.drafting.structured_output` через тонкий адаптер (но в Phase 2 impl избегать дублирования логики парсинга).

### `artifacts/eval_bundle/eval/eval_drtulu.py`
- Добавить отчёт по статусам парсинга/валидации (answer_json validity rate, wrapper compliance, schema validity rate уже частично покрываются — расширить детализацию по `INVALID_*`/`TRUNCATED`/`FORMAT_REPAIRED`).
- Не менять смысл метрик качества без явного адаптера/версии отчёта (сохранять сравнимость с v7/v14).

### `artifacts/eval_bundle/eval/real_generator.py`
- Ввести v15 prompt contract: требовать `<answer>{JSON}</answer>` по согласованной schema (и/или передать schema через runtime, если используется Ollama structured output вне этого скрипта).
- В `run_agent()` усилить финальный retry: при отсутствии/невалидном answer просить вернуть только валидный wrapper+JSON по schema.
- Добавить логирование raw ответов/причины parse failure для отчёта.
- Не менять retrieval/tools/модель одновременно с контрактом (см. ТЗ фаза 5/12).

### Метрики/артефакты отчёта
- Сохранять raw outputs до/после форматного repair.
- Раздельно считать: parse pass, schema pass, citations presence/validity, content metrics.

## 7. Тесты

### Unit (обязательные)
1. **Provider format (Ollama)**: при `json_schema` в `LLMRequest` payload содержит `format=<schema>`; при только `json_mode` — `format="json"` (`backend/tests` / новый тест `tests/test_ollama_structured_output.py`).
2. **Prompt contains schema/wrapper**: structured addendum содержит `<answer>`, `</answer>`, версию схемы и ключевые поля; few-shot валиден по `validate_draft_answer()`/целевой schema.
3. **Parser valid/invalid/repair**:
   - valid wrapper+JSON -> `VALID`;
   - fenced JSON / лишние пробелы / отсутствующий wrapper но извлекаемый JSON -> `FORMAT_REPAIRED`;
   - битый JSON -> `INVALID_JSON`;
   - невалидная схема -> `INVALID_SCHEMA`;
   - пусто -> `EMPTY_RESPONSE`;
   - обрезанный wrapper/JSON -> `TRUNCATED`.
4. **Repair policy**: repair не меняет числа/даты/citations/facts (property-like test: до/после только формат).
5. **Legacy no regression**: при `draft_structured_output_enabled=false` `generate_draft()` ведёт себя как раньше (существующие тесты draft_agent/draft_service не требуют structured JSON).

### Integration
6. **Draft agent structured mode (mock provider)**: MODEL-секция с включённым flag получает schema в request, парсит `<answer>JSON</answer>`, заполняет section text детерминированной проекцией; при invalid JSON делает 1 форматный retry.
7. **Draft service**: structured metadata не ломает сохранение/verify/export.
8. **Eval harness**: `drtulu_parser`/`eval_drtulu` принимают валидный ответ v15; невалидный answer даёт `answer_json=None` и фиксируемый parse error.

## 8. Точные файлы/функции, которые будут затронуты при реализации

### Продукт
- `backend/app/config.py` — новые env-флаги structured output (default off).
- `backend/app/agents/draft_agent.py`
  - `build_section_prompt(...)` / место сборки prompt (добавить addendum при flag).
  - `generate_draft(...)` (LLMRequest создание, post-response parsing/repair/fallback, metadata).
  - возможно helper `_project_structured_section(...)` / `_structured_retry_messages(...)` (новые локальные функции).
- `backend/app/services/draft_service.py` — прокинуть/сохранить structured parse metadata (additive), без изменения legacy контракта.
- `backend/app/llm/mock.py` — поддержка `json_schema` для тестов.
- `backend/app/llm/base.py` — без обязательных изменений (поля уже есть); только при необходимости уточнить типизацию/описание.

### Контракт/парсинг
- `backend/app/drafting/draft_output_schema.py` — источник истины для JSON Schema (возможно добавить version/aliases/`validate()` совместимость).
- `backend/app/drafting/structured_output.py` — согласовать с реальным API schema-модуля (`validate_draft_answer`/`answer_json_schema`) и статусами.
- `backend/app/drafting/draft_output_prompt.py` — привести пример/описание к той же схеме, что и schema module (или явно пометить как legacy/simple и не использовать для v15).

### Eval
- `artifacts/eval_bundle/eval/drtulu_parser.py`
- `artifacts/eval_bundle/eval/eval_drtulu.py`
- `artifacts/eval_bundle/eval/real_generator.py`
- (опционально) `artifacts/eval_bundle/eval/kaggle_eval.py` / run scripts — только для прокидывания v15 режима.

### Тесты
- `backend/tests/test_draft_agent.py` / новые `test_draft_agent_structured_output.py`
- `backend/tests/test_draft_service.py` (additive assertions)
- `backend/tests/test_ollama_provider.py` или новый provider test
- новый `backend/tests/test_structured_output_parser.py`
- новый `backend/tests/test_draft_output_schema.py` (если отсутствует)

## 9. Риски и rollback

### Top риски
1. **Рассинхрон схем**: `draft_output_schema.py` (DraftAnswer rich) vs `draft_output_prompt.py` (simple v1 keys) vs `structured_output.py` (ищет другие имена API). Без выравнивания parser/validator будут давать ложные INVALID или пропускать не тот формат.
2. **Рассинхрон продуктового и eval контрактов**: продукт генерирует секции текстом; eval ожидает единый `<answer>{JSON}</answer>` с полями `answer/sections/facts/citations/...`. Нужен явный адаптер/режим, а не скрытая подмена.
3. **Качество v7 деградирует при жёстком JSON-режиме** (модель хуже пишет содержимое или обрезает ответ) — поэтому flag off по умолчанию и A/B по ТЗ Phase 5.
4. **TRUNCATED/EMPTY из-за малого `max_tokens`**: текущий `max_tokens` для секции маловат для JSON+citations; schema-mode может увеличить длину ответа.
5. **Mock/не-Ollama провайдеры не поддерживают schema**: без fallback prompt-only + validator будет нестабильно.
6. **Ложный repair**: форматный repair может случайно изменить смысл при неаккуратной реализации — запретить любой semantic rewrite.
7. **Rules/operative путь ошибочно затронут**: operative сейчас rules-based; schema decoding туда не должен попадать.

### Rollback
- Откатить одним env-переключателем: `DRAFT_STRUCTURED_OUTPUT_ENABLED=false`.
- Кодовый rollback безопасен, т.к. legacy путь сохраняется; новые поля/метаданные additive.
- Не удалять raw outputs/parse statuses — они нужны для post-mortem v15.

## 10. Что нельзя делать (жёсткие ограничения)

- Не выдумывать факты, доказательства, нормы, судебную практику, цитаты, ID, страницы.
- Не добавлять citations/facts/evidence при format-repair.
- Не менять retrieval/модель/LoRA/dataset одновременно с включением structured contract (кроме явно отдельного эксперимента).
- Не делать schema-breaking silent changes в evaluator; при расхождении форматов — явный адаптер/версия.
- Не включать structured mode по умолчанию до прохождения тестов и сравнения с v7/v14.

## Чеклист реализации (Phase 2)

- [ ] Выровнять единый schema API: `answer_json_schema()` + `validate_*()` + имена, которые понимает `structured_output.py`.
- [ ] Выровнять prompt example в `draft_output_prompt.py` с фактической schema.
- [ ] Добавить config flag(s), default off.
- [ ] В `draft_agent.generate_draft()` для MODEL-секций: addendum + `json_schema` в `LLMRequest` + parse/validate + format-only repair.
- [ ] Сохранить raw response + parse status + repairs + schema_version в метаданных.
- [ ] Не трогать RULES/operative/skip пути.
- [ ] Обновить mock provider для schema-aware тестов.
- [ ] Добавить unit/integration tests (provider/prompt/parser/repair/legacy).
- [ ] Обновить eval harness (parser/prompt/reporting) под v15 контракт.
- [ ] Прогнать pytest/ruff/mypy и зафиксировать отчёт отдельно (Phase 8 ТЗ).
