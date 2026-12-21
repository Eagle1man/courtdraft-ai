# Аудит preflight-блокировки draft (Этап 2)

Источник ТЗ: `C:\Users\diorl\AppData\Local\Temp\opencode\uploads\8a7ec8cb-1937-4e68-b4dd-3811c0a9cc15\writing-block (18).md`, раздел 3 (P0 — разъединить ANSWER PREFLIGHT и DRAFT PREFLIGHT).

Статус: только аудит кода/тестов, без изменений кода.

## 1. Реальная цепочка исполнения (по фактическим вызовам)

Ниже — две реальные цепочки, которые сейчас доходят до одного и того же блокирующего preflight.

### 1.1 API / DraftService (основной путь генерации draft)

| Звено | Файл:строка | Функция / вызывающий | Вход | Условие блокировки / ветка | Результат |
|---|---|---|---|---|---|
| HTTP вход (sync/wait и запуск background) | `backend/app/api/routes/drafts.py:488-496` | `generate_draft(...)` (роут `POST /api/cases/{case_id}/draft`) вызывает `DraftService.generate(...)` напрямую в wait-ветке (`:624-631`) или планирует `run_generation` в фоне (`:596-609`) | `case_id`, `payload.template_name/document_kind/claim_data/actor`, `wait` | Для `wait` ошибок preflight нет специального обработчика; есть только `CaseNotReadyError` (`:632-635`) и `DraftTemplateUnsupportedError` (`:636-642`) | При исключении из preflight в wait-ветке исключение уходит выше (см. global handler). В фоне — в job. |
| Фоновая генерация | `backend/app/api/routes/drafts.py:362-475` | `run_generation(...)` (BackgroundTasks / recovery использует тот же смысл) вызывает `DraftService.generate(...)` (`:415-424`) | `job_id, case_id, actor, cfg, model, template_name, document_kind, claim_data` | Ловит `(CaseNotReadyError, DraftTemplateUnsupportedError)` (`:447`) как FAILED с текстом; общий `except Exception` (`:463`) тоже помечает job FAILED | `GenerationStoppedError` не перехватывается отдельно → попадает в общий `except Exception` → job `FAILED`, `error="GenerationStoppedError: answer contract STOP: N blocking"` (`:466-475`). Семантики ABSTAIN/blocked нет. |
| Сбор доказательств | `backend/app/services/draft_service.py:74-150` (определение), вызов из generate `:293` | `DraftService.build_pack(case_id)` | `case_id` | Нет блокировки; строит `EvidencePack` (items + полный `documents` текст по filename) | `EvidencePack` передаётся в preflight и в генерацию. |
| Включение контракта | `backend/app/services/draft_service.py:338-347` | `DraftService.generate(...)` | `pack`, `case_id`, `cfg.answer_contract_enabled`, `skip_answer_contract` | Блокирующая ветка выполняется только если `cfg.answer_contract_enabled == True` и `skip_answer_contract == False` | Иначе preflight вообще не выполняется. |
| Формирование preflight-отчёта | `backend/app/answer_contract/validation.py:97-167` | `preflight(pack, *, case_id, run_id="")` | `EvidencePack` (`documents`, `items`) | Для каждого факта: `QUOTE_ABSENT` если `not fact.grounded` (`:117-126`); `AMOUNT_INVALID` если сумма невалидна (`:127-135`); `DATE_INVALID` если дата невалидна (`:136-144`). Если фактов нет — `NO_FACTS` (`:147-154`). `gaps` пакета копируются как `blocking=False` (`:155-156`). `can_generate = not any(item.blocking for item in issues)` (`:166`) | `PreflightReport(can_generate, issues, contracts)`. Любой blocking issue делает `can_generate=False`. |
| Извлечение «фактов» для preflight | `backend/app/answer_contract/facts.py:86-101` | `from_pack(pack, *, case_id)` вызывает `_add_item_facts` (`:63-84`) | `pack.items`, `pack.documents` | Факты извлекаются **только** regex по `AMOUNT` (`_AMOUNT`, `:18`) и `DATE` (`_DATE`, `:19`) из `item.text`; `PARTICIPANT/CLAIM` enum есть (`:22-27`), но не извлекается. `grounded` = `check_quote(quote, source_document, documents).status in (EXACT, NORMALIZED)` (`:56-60`) | `ExtractedAnswerFacts(facts, gaps)`. Нет amount/date в evidence items → `facts=[]` → upstream `NO_FACTS`. |
| Проверка цитаты/grounding | `backend/app/validation/evidence.py:96-112` | `check_quote(quote, text)` (используется в `facts._grounded`) | `quote=item.text.strip()`, `text=documents[source_document]` | `ABSENT` если quote короче 5 символов или текст документа отсутствует (`:99-101`), либо точное/нормализованное совпадение не найдено (`:103-112`) | `QuoteStatus.EXACT|NORMALIZED|ABSENT`; `ABSENT` превращается в `grounded=False` и далее в blocking `QUOTE_ABSENT`. |
| STOP-исключение | `backend/app/answer_contract/validation.py:45-57`, `169-172` | `assert_can_generate(report)` | `PreflightReport` | `if not report.can_generate: raise GenerationStoppedError(report)` (`:171-172`) | Исключение `GenerationStoppedError` с `report` и `blocking` issues. |
| Обработка в wait-роуте | `backend/app/api/routes/drafts.py:620-642` + `backend/app/main.py:352-361` | `generate_draft` не ловит `GenerationStoppedError`; глобальный `@app.exception_handler(Exception)` | Исключение | Любое необработанное исключение | HTTP 500. В debug (`cfg.debug`) detail=str(exc), иначе `"Внутренняя ошибка сервера"`. Структурированный preflight-report клиенту не возвращается. |
| Обработка в фоне | `backend/app/api/routes/drafts.py:463-475` | `run_generation` | Исключение | `except Exception` | Job `FAILED`, `error` = усечённый `"{type(exc).__name__}: {exc}"` (400 символов). |

### 1.2 Orchestrator graph (отдельный контур, не подключён к API drafts routes)

| Звено | Файл:строка | Функция / вызывающий | Вход | Условие блокировки / ветка | Результат |
|---|---|---|---|---|---|
| Сборка зависимостей | `backend/app/orchestrator/service.py:44-118` | `build_deps(case_id, ...)` | `case_id`, settings/budget/pack_fn | `preflight_fn` жёстко задан как `lambda pack: preflight(pack, case_id=str(case_id))` (`:64-65`); `draft_fn` вызывает `DraftService.generate(..., skip_answer_contract=True, review_hints=fix_hints)` (`:93-99`) | Preflight в оркестраторе выполняется в графе, а не в DraftService (контрактный preflight DraftService пропускается). |
| Узел plan | `backend/app/orchestrator/graph.py:206-219` | `plan(state)` внутри `build_orchestrator_graph` (`:203`) | `state["case_id"]` | `pack = await deps.pack_fn(...)`; `report = deps.preflight_fn(pack)` (`:208`); `assert_can_generate(report)` (`:209`) | При успехе кладёт `pack/contract_context/contract_passed/contract_blocked` в state. При исключении — в `_guarded`. |
| Обёртка исполнения узла | `backend/app/orchestrator/graph.py:141-201` | `_guarded(stage, role, action, supervisor)` | `state`, action | Любое исключение ловится (`:169`); если `error_type == "GenerationStoppedError"` (`:174`) → `stage=ABSTAIN, status=ABSTAINED`; иначе `FAILED` | Граф уходит по conditional edge в `abstain`/`failed`, без draft/retrieve после plan. |
| Маршрутизация | `backend/app/orchestrator/graph.py:131-138`, `344-347` | `_route()` + edge `plan -> retrieve|failed|abstain|final` | `state["stage"]` | `stage==ABSTAIN` → `abstain` | `retrieve/analyze/draft/verify` не выполняются. |
| Финализация ABSTAIN | `backend/app/orchestrator/graph.py:333-336` | `abstain(state)` | state | — | `supervisor.finish(RunStatus.ABSTAINED, ...)`; стадия `abstain`. |

Подтверждение тестом: `backend/tests/test_orchestrator_graph.py:186-195` (`test_answer_contract_stop_before_draft`) ожидает `stage=abstain`, `status=abstained`, `draft==0`, `retrieve==0`, error `GenerationStoppedError`.

## 2. Где именно формируется блокировка

| Файл:строка | Что делает | Вход | Условие | Блокирующий эффект |
|---|---|---|---|---|
| `backend/app/answer_contract/facts.py:18-19` | Regex извлечения сумм/дат | текст evidence item | Находит только форматы `... руб/р` и `dd.mm.yyyy` | Факты вне этих форматов не создаются. |
| `backend/app/answer_contract/facts.py:63-84` | `_add_item_facts` | `EvidenceItem.text/source_document`, `documents` | Для каждого совпадения amount/date создаёт `ExtractedFact`; grounded вычисляется по `check_quote` на полном `item.text` | Любой amount/date факт может стать ungrounded/invalid. |
| `backend/app/answer_contract/facts.py:86-101` | `from_pack` | `EvidencePack` | Если фактов нет — добавляет gap `"В пакете нет фактов с цитатами"` | Сам gap не блокирует, но upstream добавит `NO_FACTS` blocking. |
| `backend/app/answer_contract/validation.py:76-96` | `_contract` | факт + причины | Есть reasons → контракт `ABSTAINED`; нет → `PASSED` с citation `[источник: ...]` | Abstained контракт попадает в `blocking` у `AnswerContractSet`. |
| `backend/app/answer_contract/validation.py:117-146` | Проверка фактов в `preflight` | `ExtractedFact` | `not grounded` → `QUOTE_ABSENT`; amount invalid → `AMOUNT_INVALID`; date invalid → `DATE_INVALID` | Каждая причина добавляет blocking issue. |
| `backend/app/answer_contract/validation.py:147-156` | Проверка пустоты/гaps | `extracted.facts/gaps` | `if not extracted.facts: NO_FACTS(blocking=True)`; gaps копируются как `blocking=False` | Пустой набор amount/date-фактов блокирует генерацию целиком. |
| `backend/app/answer_contract/validation.py:166-172` | Решение/STOP | issues | `can_generate = not any(item.blocking ...)`; `assert_can_generate` бросает исключение | Жёсткий STOP до генерации. |
| `backend/app/services/draft_service.py:338-347` | Применение в DraftService | config + pack | `answer_contract_enabled and not skip_answer_contract` | Блокирует основной API-путь генерации. |
| `backend/app/orchestrator/graph.py:206-219` | Применение в orchestrator plan | deps.preflight_fn | `assert_can_generate(report)` всегда вызывается в plan | Блокирует orchestrator-путь до retrieve/draft. |

## 3. Почему это ложная блокировка для draft (по коду)

| Условие | Почему срабатывает на реальном деле | Почему для draft это ложная/слишком жёсткая блокировка |
|---|---|---|
| `NO_FACTS` (`validation.py:147-154`, причина в `facts.py:86-101`) | `from_pack` извлекает только AMOUNT/DATE (`facts.py:18-19,70-84`). Если в evidence items нет сумм/дат в распознаваемом формате, фактов 0 даже при наличии текста дела, участников, претензии, переписки, процессуальных фактов. | Для проекта судебного акта отсутствие извлечённой суммы/даты не означает невозможность подготовить черновик. Это пробел/маркер проверки, а не тотальная невозможность генерации. Сейчас блокируется весь draft. |
| `QUOTE_ABSENT` (`validation.py:117-126`, grounding `facts.py:56-60`, проверка `validation/evidence.py:96-112`) | Grounding требует, чтобы тот же `item.text` (фрагмент evidence item) нашёлся в `documents[source_document]` как exact/normalized. При отсутствии source text, несовпадении нормализации/фрагмента или слишком короткой цитате (`<5`) факт считается ungrounded. | Для draft это основание пометить факт как неподтверждённый/требующий проверки, но не основание останавливать весь документ. ТЗ прямо допускает маркер «ТРЕБУЕТ ПРОВЕРКИ СПЕЦИАЛИСТОМ». |
| `AMOUNT_INVALID` (`validation.py:127-135`, `_valid_amount` `:60-66`) | Валидатор принимает только число > 0 после очистки. Нестандартные/непарсимые форматы суммы (или будущие изменения regex) превращаются в blocking issue. | Для draft сумма без подтверждённого нормализованного значения должна вести к осторожной формулировке/пробелу, а не к глобальному STOP. |
| `DATE_INVALID` (`validation.py:136-144`, `_valid_date` `:68-73`) | Принимается только строгий формат `%d.%m.%Y` и валидная календарная дата. Любая невалидная/нестандартная дата из текста становится blocking issue. | Некорректная/неподтверждённая дата — локальный риск. Для draft её нужно пометить как пробел/проверку, а не блокировать подготовку всего проекта. |
| Любой blocking issue → `can_generate=False` (`validation.py:166`) | Нет уровней серьёзности/области действия: один факт с проблемой делает весь отчёт непригодным к генерации. | Нарушает требование ТЗ о sectional degradation: можно готовить допустимые разделы и блокировать только проблемные места. |
| Глобальная привязка к generation (`draft_service.py:338-347`, `graph.py:206-219`) | Один и тот же preflight используется как gate «можно ли вообще генерировать». | Для draft нужен DRAFT_PREFLIGHT (READY/READY_WITH_GAPS/BLOCKED по секциям/пробелам), а текущий контур ведёт себя как ANSWER_PREFLIGHT/stop-the-world. |

Дополнительный эффект несоответствия: в background-режиме это выглядит как технический `FAILED` (`routes/drafts.py:463-475`), в wait-режиме — как 500 (`routes/drafts.py:620-642`, `main.py:352-361`), а в orchestrator — как `ABSTAINED` (`graph.py:169-185`). Одна и та же причина даёт разные внешние статусы.

## 4. Существующие тесты, которые фиксируют текущее поведение

| Тест | Файл:строка | Что фиксирует | Связь с ложной блокировкой draft |
|---|---|---|---|
| `test_grounded_facts_pass` | `backend/tests/test_answer_contract.py:70-74` | Валидные grounded amount/date проходят preflight. | Базовый happy-path; не покрывает draft-семантику. |
| `test_ungrounded_amount_blocks` | `backend/tests/test_answer_contract.py:76-95` | Ungrounded amount даёт `QUOTE_ABSENT` и `GenerationStoppedError`. | **Прямо воспроизводит текущую блокировку** (тот же механизм, который ложно стопорит draft при недоказанной сумме/цитате). |
| `test_invalid_date_blocks` | `backend/tests/test_answer_contract.py:97-102` | Невалидная дата даёт `DATE_INVALID` и `can_generate=False`. | **Прямо воспроизводит блокировку по дате**. |
| `test_no_facts_blocks` | `backend/tests/test_answer_contract.py:104-110` | Отсутствие извлечённых фактов даёт `NO_FACTS` и STOP. | **Прямо воспроизводит ложный stop-the-world** для кейса без amount/date фактов. |
| `test_answer_contract_stop_before_draft` | `backend/tests/test_orchestrator_graph.py:186-195` | Оркестратор останавливается до retrieve/draft и возвращает `abstained/GenerationStoppedError`. | Подтверждает, что preflight — глобальный gate до генерации. |
| `test_generate_is_called_with_skip_preflight_and_hints` | `backend/tests/test_orchestrator_service.py:26-75` | Оркестраторный `draft_fn` вызывает `DraftService.generate(..., skip_answer_contract=True, review_hints=...)`. | Показывает дублирование контуров: orchestrator делает preflight сам, поэтому DraftService preflight отключается. |
| E2E orchestrator happy-path | `backend/tests/test_orchestrator_e2e.py:69-118` | В e2e в deps подставлен тот же `preflight(...) + assert_can_generate` через plan. | Фиксирует текущий контракт оркестратора, но не draft UX. |

Чего не хватает (тестовые пробелы под ТЗ раздела 3):

- Нет теста, что `DraftService.generate()` при `answer_contract_enabled=True` и проблемных amount/date/quote **не блокирует весь draft**, а возвращает draft со статусом/маркерами `READY_WITH_GAPS` (или эквивалент по принятому контракту).
- Нет теста на разделение `ANSWER_PREFLIGHT` и `DRAFT_PREFLIGHT` (разные функции/режимы/результаты).
- Нет API/route теста на wait-режим: сейчас `GenerationStoppedError` превращается в 500 (неструктурированный ответ), а не в контролируемый блокирующий/partial результат.
- Нет API/job теста на background-режим: `GenerationStoppedError` сейчас помечается как `FAILED` (`routes/drafts.py:463-475`), а не как контролируемый blocked/abstained-with-report.
- Нет теста на sectional degradation: отсутствие подтверждённой суммы/даты должно блокировать/помечать только соответствующий фрагмент/секцию, а не весь документ.
- Нет теста на кейс «в пакете есть доказательства, но нет amount/date фактов» → draft должен собираться с gap/review marker, а не `NO_FACTS` STOP.
- Нет теста на несовпадение статусов между DraftService (exception/500/FAILED) и orchestrator (ABSTAINED).

## 5. Минимальный безопасный способ разделить ANSWER_PREFLIGHT и DRAFT_PREFLIGHT

Цель: не ломать юридический QA (`ANSWER_PREFLIGHT`), но перестать стопорить draft целиком.

1. **Ввести два явных контракта результата вместо одного `can_generate: bool`.**
   - `ANSWER_PREFLIGHT` (существующий): оставить `PreflightReport`/`GenerationStoppedError`/`assert_can_generate` для сценариев, где ответ должен быть строго доказанным (QA/answer mode).
   - `DRAFT_PREFLIGHT`: новый отчёт с `decision=READY|READY_WITH_GAPS|BLOCKED`, `hard_blockers/section_blockers/warnings/available_sections/blocked_sections/review_required` (как в ТЗ 3.3–3.4).

2. **Переиспользовать извлечение фактов, но изменить интерпретацию.**
   - Оставить `facts.from_pack`/`check_quote` как источник сигналов (не переписывать extraction).
   - Маппинг для draft: `QUOTE_ABSENT`, `AMOUNT_INVALID`, `DATE_INVALID`, отсутствие подтверждения факта → `section_blockers`/`warnings` + маркер `ТРЕБУЕТ ПРОВЕРКИ СПЕЦИАЛИСТОМ`; не hard block.
   - `NO_FACTS` для draft → `READY_WITH_GAPS` (пробелы), а не STOP.

3. **Ограничить hard-block только реальной невозможностью генерации проекта.**
   - Кандидаты на hard block (проверять по факту наличия данных): нет материалов дела/пустой case pack, отсутствует обязательный шаблон/неподдерживаемый template (уже обрабатывается отдельно), системная невозможность загрузить корпус/пакет.
   - Всё, что связано с доказанностью конкретных фактов (сумма/дата/цитата/противоречие) — не глобальный BLOCKED, а gap/section block/review-required.

4. **Точки внедрения (минимально).**
   - `backend/app/answer_contract/validation.py`: оставить текущие функции; добавить `draft_preflight(...)` (или отдельный модуль `draft_preflight.py`) без изменения поведения `preflight/assert_can_generate`.
   - `backend/app/services/draft_service.py:338-347`: для draft-генерации вызывать `DRAFT_PREFLIGHT`; при `READY/READY_WITH_GAPS` продолжать генерацию, передавая gaps/warnings в `pack.gaps`/review hints/metadata; при `BLOCKED` бросать отдельную контролируемую ошибку.
   - `backend/app/orchestrator/graph.py:206-219`: plan должен выбирать preflight по режиму задачи (answer vs draft). Для draft не вызывать `assert_can_generate`; сохранять report в state и направлять в draft с gaps.
   - `backend/app/api/routes/drafts.py`: для контролируемого BLOCKED вернуть структурированный 409/422 (или 200 с blocked-статусом по принятому API-контракту), а не 500; для background фиксировать статус blocked/partial с report, не generic FAILED.

5. **Страховка от регрессии юридического QA.**
   - Не менять существующие тесты `test_answer_contract.py` и `test_orchestrator_graph.py::test_answer_contract_stop_before_draft` — они фиксируют ANSWER_PREFLIGHT.
   - Добавить новые тесты на DRAFT_PREFLIGHT параллельно старым (см. пробелы выше).
   - Включить новый режим только для draft-контура (`DraftService.generate`/draft mode оркестратора), оставив answer/QA контур на `assert_can_generate`.

## 6. Итог (коротко)

- Текущий блокирующий контур реально один: `facts.from_pack -> validation.preflight -> assert_can_generate -> GenerationStoppedError`.
- Он применяется в двух местах: `DraftService.generate` (основной API путь) и `orchestrator.graph.plan` (оркестратор).
- Для draft он ложный, потому что блокирует весь документ из-за локальных/извлекаемых проблем доказанности (amount/date/quote) и даже из-за отсутствия amount/date-фактов (`NO_FACTS`).
- Наружу это проявляется непоследовательно: 500/FAILED в API/background и ABSTAINED в orchestrator.
