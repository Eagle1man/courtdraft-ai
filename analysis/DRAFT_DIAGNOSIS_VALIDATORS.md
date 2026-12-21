# Диагностика валидаторов draft-ответов (проект решения)

Дата: 2026-06-05. Только чтение кода/артефактов; код/тесты/данные/git не менялись.

## Контекст задачи

Проверялось подозрение из `writing-block (17).md` (§2, §11): ответ модели валиден по смыслу, но не проходит JSON-контракт/валидатор, из-за чего «формирование проекта решения = 0%».

Фактические draft-ответы для проверки: `artifacts/v7/eval_lora/results.json`, записи `task == "draft"` (2 кейса: `lora-case-044-draft-06`, `lora-case-045-draft-06`).

## 1) Где в коде есть валидаторы/схемы

### A. Passport AI (JSON/схема паспорта, не текст проекта решения)

- `backend/app/passport_ai/validators.py`
  - `validate_existing(draft)`:
    1. `CasePassport.model_validate(draft)` (Pydantic-схема) — при ошибке возвращает `level=error, code=SCHEMA, field=<loc>, message`.
    2. `passport.validate_invariants()` — ошибки инвариантов как `error` для severity `P0`, иначе `warning`.
    3. `+ claim_model_findings(draft)` — пробует `ClaimModel.from_passport(draft)`; **любое исключение** превращается в блокирующую ошибку `code=CLAIM_MODEL`.
- `backend/app/passport_ai/assembler.py`
  - `validate_draft(...)` вызывает внешний валидатор по `field_map.validator` (по умолчанию адаптер к `validators.validate_existing`), плюс свои проверки обязательности/типов (`REQUIRED_EMPTY`, `TYPE_MISMATCH`).
- `backend/app/passport_ai/service.py`
  - `confirm()` блокирует подтверждение при blocking issues/conflicts и при любой ошибке валидации (`ok=False`).
  - `run()` всегда прогоняет внешний валидатор и сохраняет `validation.json`.
- `backend/app/passport_ai/llmclient.py`
  - `_parse_json(text)` — **жёсткий JSON-контракт** для LLM-ответа: ищет JSON-объект, иначе `LLMError("В ответе нет JSON-объекта")`; не-dict → `LLMError("JSON не объект")`.
- `backend/app/passport_ai/extract.py`
  - LLM-extract ожидает JSON вида `{"facts":[...]}` (промпт `EXTRACT_SYSTEM`), парсится через `llm.generate_json()`; при исключении возвращает пустой список фактов (не падает наружу), но неподтверждённые факты помечаются `UNSUPPORTED`/`quote/value gate не пройден`.
- Схема паспорта: `backend/app/ingestion/passport.py` (`CasePassport`, schema prefix `case-passport/`, поддерживаемая `case-passport/3.1`).
  - Обязательные/структурные поля (Pydantic): `schema`, `case.court_for_header`, `parties.plaintiff/defendant.full`, `money_kopecks.*`, `interest.from/to/days/...`, `contract.date/due_date`, `fee_receipt.id/date/amount_kopecks`, `suit_date`, и др.
  - Инварианты `validate_invariants()` дают P0 (`И-1..И-13` и др.): арифметика сумм, период/дни, сумма требований=total, обязательные слоты (суд/истец/ответчик/дата иска), формат дат, плейсхолдер суда и т.п. P1: пробелы адресов, отсутствие приложений.

### B. Drafting агента проекта решения (текст разделов, НЕ JSON-ответ модели)

- `backend/app/agents/draft_agent.py` (`generate_draft`)
  - Модель вызывается на генерацию **текста раздела**; ответ берётся как `response.text` (JSON-парсинга/JSON-schema для текста раздела нет).
  - Постобработка: `_postprocess` ставит `needs_review` по маркерам `ТРЕБУЕТ ПРОВЕРКИ СПЕЦИАЛИСТОМ`/пустому тексту/длине и т.п.
  - Жёсткий качественный фильтр текста: `unusable_reason()` (`backend/app/drafting/section_quality.py`). Если непригоден — ретраи/фоллбек; при полном провале раздел заменяется на «Раздел не сформирован: ... {review}» (через формирование section с needs_review/error-путём).
  - Доп. проверки после приемлемого текста: `mark_unsourced_amounts()` / `mark_unsourced_dates()` **не отклоняют** текст, а помечают и добавляют gaps + `needs_review=True`.
  - Для мотивировочной части: `motivating_shortcoming()` (пусто / <400 символов / нет ссылки на норму права) → gap + `needs_review=True`, но текст не удаляется.
  - Резолютивная/вводная/описательная/установительная/обстоятельства — в основном rule-based builders (`_build_*_section`), не LLM-JSON.
- `backend/app/drafting/section_quality.py`
  - `unusable_reason()` отклоняет (делает текст непригодным) при: пусто; нет букв; доля кириллицы < 35%; маркеры рассуждений (EN/RU список); длина < 40; сильные повторы.
- `backend/app/drafting/numeric_guard.py`, `backend/app/drafting/date_guard.py`
  - Помечают неподтверждённые суммы/даты маркером; не блокируют генерацию.
- `backend/app/drafting/operative.py`, `backend/app/drafting/determination.py`
  - Rule-based сборка; неполнота выражается через `gaps`/`REVIEW` в тексте, не через отказ валидатора JSON.

### C. Верификация после генерации (не JSON-контракт ответа модели)

- `backend/app/services/draft_service.py`: после генерации вызывает `verify_draft(...)` (`app.verification.engine`) и сохраняет отчёт; это пост-проверка качества/обоснованности, не парсер ответа модели.
- `backend/app/verification/engine.py`: `verify_draft()` возвращает `VerificationReport` с findings/severity; это отчёт, а не «схема ответа модели не прошла».

### D. Distillation factory (к обучающим данным, не к runtime draft-генерации)

- `backend/app/distillation/factory/validators.py` — валидаторы train/critic записей (другое назначение).

## 2) Обязательные поля / что считается жёстким отказом

### Passport AI (жёстко)

- LLM-ответ для fact extraction обязан содержать JSON-объект; иначе `LLMError`.
- Draft паспорта проходит `CasePassport.model_validate` (структура/типы/required по схеме) + `validate_invariants()` (P0 блокеры) + `ClaimModel.from_passport()` (обязательные блоки/поля, платежка/приложения/требования, арифметика). Любой fail внешнего валидатора/исключение → error (`SCHEMA`/`VALIDATOR_ERROR`/`CLAIM_MODEL`).
- `confirm()` запрещён при blocking validation/conflicts.

### Drafting проекта решения (текст)

- Нет обязательного JSON-контракта на ответ LLM для секций. Жёсткий отказ на уровне секции — только `unusable_reason()` (текст непригоден как раздел) → секция не принимается как нормальный текст, помечается проблемной/заменяется.
- `needs_review`/gaps/маркеры сумм/дат — мягкие сигналы проверки, не отклонение ответа модели на уровне схемы.

## 3) Проверка реальных draft-ответов из eval (task=draft)

Источник: `artifacts/v7/eval_lora/results.json`.

| id | answer_text (суть) | JSON? | citations | needs_review |
|---|---|---:|---:|---:|
| lora-case-044-draft-06 | «В материалах дела не найдено подтверждения для утверждения: "Подготовь установительную часть..." ... требует проверки.» | нет | 0 | true |
| lora-case-045-draft-06 | тот же шаблон отказа | нет | 0 | true |

Обе записи: `answer_parse_error=null`, `tool_calls_valid=2/2`, `steps=3`, `draft_coverage=0.0` (по eval-скореру).

### Прошли бы валидаторы кодовой базы?

- **Passport AI LLM JSON-контракт (`_parse_json`)**: **НЕТ**. В ответе нет JSON-объекта → `LLMError("В ответе нет JSON-объекта")`.
- **Passport AI draft-schema/validator (`validate_existing` / CasePassport / claim_model)**: **НЕТ** (даже если бы обернуть как draft) — это не паспорт JSON схемы `case-passport/3.1`, нет обязательных блоков/полей; был бы `SCHEMA` и затем/или `CLAIM_MODEL` при попытке трактовать как паспорт.
- **Drafting `section_quality.unusable_reason()` (текст секции проекта решения)**: **ДА, прошёл бы как текст**. Текст русский (кириллица доминирует), не пустой, >40 символов, без маркеров рассуждений из списков, не повторяющийся. То есть этот фильтр его бы не забраковал.
- **Drafting смысловая пригодность**: фактически это отказ/не-решение, но текущий `unusable_reason()` его не распознаёт (нет правила на паттерн «не найдено подтверждения для утверждения: <инструкция>»).
- **Numeric/date guards**: нерелевантно (сумм/дат как фактов решения не извлекают осмысленно; просто нечего валидировать) — блокировки нет.

Вывод по этим 2 ответам: 0% в eval не вызван отклонением «корректного проекта решения» кодовыми JSON-валидаторами drafting-пайплайна. Ответы сами по себе — шаблонный отказ, а не проект решения. Но для контуров, где ожидается JSON (passport_ai / любой строгий JSON-contract), такой ответ жёстко невалиден.

## 4) Несоответствие «валидатор отклонил корректный проект» vs факты

- В коде **нет** JSON-schema валидатора ответа модели для генерации разделов судебного решения (`draft_agent` принимает plain text).
- Есть жёсткие JSON/Pydantic-валидаторы для **passport_ai** (другой контур: извлечение/сборка паспорта дела).
- Есть пост-валидаторы качества текста (`section_quality`) — они могут отклонить мусор/рассуждения, но **не отклоняют** данный refusal-текст.
- Реальный блокер для 2 draft-кейсов eval — поведение модели (отказ вместо извлечения/составления) + ожидания eval-скорера; это совпадает с `analysis/EVAL_V5_DRAFT_DIAGNOSIS.md`.

## 5) Конкретные блокеры в валидации (код) и минимальные правки (без реализации)

1. **Passport AI: LLM обязан вернуть JSON-объект (`llmclient._parse_json`)**  
   - Блокер: любой plain-text/ refusal / «почти JSON» без объекта → `LLMError`.
   - Минимальная правка: tolerant parse режим (пытаться извлечь объект; при неудаче возвращать структурированную ошибку/`needs_review` с пустыми facts) или отдельный fallback-промпт «верни JSON». (Осторожно: не маскировать плохой ответ.)

2. **Passport AI: двойной жёсткий контракт схемы + claim-model**  
   - Блокер: `CasePassport.model_validate` + P0 invariants + `ClaimModel.from_passport` (в `validators.claim_model_findings`) отклоняют даже структурно близкий, но неполный/несовместимый паспорт (напр. нет payment_order/attachments/demands/pretrial).  
   - Минимальная правка: разделить «валидно как паспорт» и «готово для генератора иска» (claim_model findings делать warning/отдельным статусом) *или* явно документировать обязательность полей claim-модели; иначе валидный по смыслу черновик блокируется.

3. **Passport AI: обязательность gaps/полей жёстко задана field_map/required**  
   - Блокер: `REQUIRED_EMPTY` → error → `can_confirm=false`.
   - Минимальная правка: конфигурируемый профиль обязательности (draft vs confirm), чтобы «неполный, но валидный черновик» сохранялся как draft с gaps.

4. **Drafting `unusable_reason()` не ловит refusal-паттерн**  
   - Блокер не для «корректного проекта», а наоборот: пропускает отказ как пригодный текст.  
   - Минимальная правка: добавить маркер/правило на шаблон отказа вида «не найдено подтверждения для утверждения: ...» / «это создаёт пробел…» как непригодный для секции решения (или как needs_review с особым кодом), чтобы такой текст не попадал в «готовый» раздел.

5. **Отсутствие JSON-контракта для draft-решения в продукте (рассинхрон с eval-форматом)**  
   - Факт: продуктовый `draft_agent` генерирует plain text секций; eval draft-задача ожидала структурированные факты/цитаты (`fact/doc_id/quote`).  
   - Минимальная правка: зафиксировать единый контракт для «draft extraction/составление установительной части» (JSON schema) и валидировать его явно (отдельный валидатор), синхронизировав промпт/эталон/скорер.

6. **`motivating_shortcoming()` требует >=400 символов и ссылку на норму**  
   - Потенциальный блокер качества: короткая, но фактически верная мотивировка будет помечена needs_review/gap. Не отклоняет ответ, но снижает «готовность».
   - Минимальная правка: пороги/правила сделать зависимыми от режима (черновик/финал) или от наличия подтверждённых пробелов.

## 6) Тесты/фикстуры (что видно)

- `backend/tests/test_passport_ai.py` содержит проверки на несовместимость с генератором иска (`CLAIM_MODEL`), отсутствие обязательного поля, подтверждение/отклонение поля, расчёт долга/процентов, неоднозначное ФИО.
- Явного теста на «неполный, но валидный проект решения» (decision draft) не найдено по названию; drafting-тесты в репозитории ориентированы на rule-based builders/guards (см. `backend/tests/test_*draft*`, `test_sections_*`, `test_numeric_guard*` и т.д. — не анализировались подробно в этом проходе).
- Eval-скорер (внешний, `C:\Users\diorl\AppData\Local\Temp\agentic-4b\eval\eval_drtulu.py`, по данным существующего анализа) считает draft через `score_draft_atomic` (substring key_facts), а не через продуктовые валидаторы.

## Ограничения диагностики

- Не запускал pytest (задача — только чтение/диагностика; запуск не требовался для подтверждения валидаторов). 
- Не проверял внешний скорер кодом исполнения здесь; опирался на существующий `analysis/EVAL_V5_DRAFT_DIAGNOSIS.md` и локальный `results.json`.
- В shell вывод некоторых русских строк из `draft_agent.py` искажается кодировкой консоли, но исходник читался через инструменты чтения/по структуре; выводы по валидаторам основаны на читаемых файлах `section_quality.py`, `numeric_guard.py`, `date_guard.py`, `passport_ai/*`, `ingestion/passport.py`.
