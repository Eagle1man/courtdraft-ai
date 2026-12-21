# Отчёт: исправление preflight для проекта судебного акта (Этап 2)

Дата: 2026-04-06  
Основание: ТЗ `writing-block (18).md`, разделы 3 и 15 (этап 2).  
Ограничение: код/тесты/данные/git не менялись; создан только этот отчёт.

## 1. Что было

### 1.1 Цепочка блокировки (файл:строка)

| Шаг | Файл:строка | Что происходит | Почему для draft это ложная блокировка |
|---|---|---|---|
| 1. Сбор «фактов» только по regex суммы/даты | `backend/app/answer_contract/facts.py:18-19`, `63-84`, `86-101` | `from_pack()` извлекает только `AMOUNT` (`_AMOUNT`) и `DATE` (`_DATE`) из `item.text`; факты участников/иска не извлекаются. `grounded` считается по `check_quote(item.text, source_document)` (`56-60`). Если фактов нет — возвращается пустой `facts`, а gap фиксируется как неблокирующий в `extracted.gaps`. | Для draft отсутствие отдельной суммы/даты в формате regex — не отсутствие материала дела. Проект можно готовить по фактам/доказательствам, помечая пробелы проверкой. |
| 2. Проверка grounding/валидности | `backend/app/answer_contract/validation.py:117-146` | Для каждого факта: `not grounded` -> `QUOTE_ABSENT` (blocking); amount invalid -> `AMOUNT_INVALID` (blocking); date invalid -> `DATE_INVALID` (blocking). | Это правила доказательности ответа QA. Для draft это должен быть gap/section blocker/маркер проверки, а не stop-the-world. |
| 3. Пустые факты => hard stop | `backend/app/answer_contract/validation.py:147-154` | Если `extracted.facts` пусто, добавляется `NO_FACTS` с `blocking=True`. | Именно это давало блокировку, когда в материалах нет amount/date-фактов нужного формата, даже если есть иск/доказательства/фактический контекст. |
| 4. Решение can_generate | `backend/app/answer_contract/validation.py:166-172` | `can_generate = not any(item.blocking for item in issues)`; `assert_can_generate()` бросает `GenerationStoppedError` при `can_generate=False`. | Любой blocking issue останавливает весь документ целиком, без секционной деградации. |
| 5. Подключение в DraftService (до фикса, по аудиту) | `backend/app/services/draft_service.py` (блок preflight в `generate()`, сейчас `338-362` уже использует DRAFT_PREFLIGHT) | До фикса вызывался `preflight()` + `assert_can_generate()` из `answer_contract.validation`. | Обычный draft проходил через QA-gate и падал до генерации. |
| 6. Поведение API (по аудиту) | `backend/app/api/routes/drafts.py:463-475`, `620-642`, `backend/app/main.py:352-361` | Background job ловит `Exception` и помечает job `FAILED` (`error="{type}: {exc}"`). Wait-path не ловит `GenerationStoppedError` отдельно и получает 500 от глобального handler. | Пользователь получает FAILED/500 вместо структурированного blocked/partial результата. |

Фактическая причина ложной блокировки (суть): `ANSWER_PREFLIGHT` моделирует допустимость *ответа QA* (grounded amount/date факты обязательны), а не допустимость *генерации проекта судебного акта*. Для draft отсутствие/невалидность суммы/даты/цитаты — это пробел доказательности, который нужно вынести в gaps/review/блокировку секции, а не блокировать весь документ.

## 2. Что изменено

### 2.1 Новый `DRAFT_PREFLIGHT` (модуль)

Файл: `backend/app/answer_contract/draft_preflight.py` (новый модуль, 260 строк).

**Модель решения:** `DraftPreflightReport` (Pydantic, frozen):
- `task_type: Literal["DRAFT_DECISION"] = "DRAFT_DECISION"`
- `decision: DraftDecision` (`READY` | `READY_WITH_GAPS` | `BLOCKED`)
- `requirements: list[str]`
- `hard_blockers: list[str]`
- `section_blockers: list[str]`
- `warnings: list[str]`
- `available_sections: list[str]`
- `blocked_sections: list[str]`
- `review_required: bool`
- `case_id: str`, `run_id: str | None`

**Исключение:** `DraftGenerationBlocked` (поднимается только при `decision == BLOCKED`) содержит `report`.

**Функции:**
- `draft_preflight(pack, case_id, document_kind="judgment", run_id=None, *, amount_conflicts=False) -> DraftPreflightReport`
- `assert_draft_can_generate(report) -> None` (бросает только для `BLOCKED`)

**Правила (фактическая реализация):**
- Пустой `pack.items` => hard blocker, `BLOCKED`, все секции заблокированы, `review_required=True`.
- Нет фактического контекста (`claims/objections/established_facts/disputed_facts/protocol_findings` с непустым текстом) => секция `facts` блокируется, warning+requirement, но документ не BLOCKED.
- Нет контекста доказательств (`evidence`) => секция `evidence` блокируется, warning+requirement.
- Нет сумм (`pack.amounts` после нормализации) => секция `operative` блокируется (только расчётная часть), warning+requirement; документ не BLOCKED.
- Конфликт сумм (`amount_conflicts=True` или явный gap про конфликт/расхождение сумм) => `operative` блокируется, суммы не выбираются автоматически, warning «суммы не подставлять автоматически»; документ не BLOCKED.
- Разные суммы без признака конфликта (например долг и госпошлина) => **не конфликт** по умолчанию, `operative` не блокируется.
- Нет дат (`pack.dates`) => warning+requirement, но не блокер и не section block.
- Итог: `BLOCKED` только при hard blockers; `READY_WITH_GAPS` при blockers/warnings секций; `READY` когда пробелов нет.

Секции по умолчанию (`judgment`): `intro, description, facts, evidence, legal, operative` (`JUDGMENT_SECTIONS`).

### 2.2 Подключение в `DraftService.generate`

Файл: `backend/app/services/draft_service.py:338-362`.

Фактическое поведение:
- Gate срабатывает только когда `cfg.answer_contract_enabled == True` и `skip_answer_contract == False` (условие сохранено).
- Вместо `preflight()` + `assert_can_generate()` из `answer_contract.validation` вызываются `draft_preflight()` + `assert_draft_can_generate()` из `app.answer_contract.draft_preflight`.
- Логируется: `decision`, число доступных секций, число заблокированных секций, число warnings.
- При `BLOCKED` бросается `DraftGenerationBlocked` (через `assert_draft_can_generate`).
- При `READY` / `READY_WITH_GAPS` генерация продолжается.

Что **не** сделано в DraftService: отчёт draft preflight не сохраняется в draft/version/job metadata, gaps/warnings preflight не мержатся в `pack.gaps`/review hints. **Обновление 2026-12-05:** section blockers теперь передаются в генератор секций (`template_blockers(...)` → `generate_draft(blocked_sections=...)`): заблокированный раздел не уходит в модель, получает `needs_review=True`, `error` с причиной и `generation_status="PREFLIGHT_BLOCKED"`. Тест: `backend/tests/test_preflight_enforcement.py`.

### 2.3 Подключение в orchestrator graph (фактическое состояние кода)

Файл: `backend/app/orchestrator/graph.py:20-23`, `212-227`, `168-177`.

- Импортирует `draft_preflight` / `assert_draft_can_generate`.
- В `plan()` считает `report = deps.preflight_fn(pack)` (старый ANSWER preflight через deps) и затем считает `draft_report = draft_preflight(pack, case_id=...)`; gate делает по `assert_draft_can_generate(draft_report)`.
- `report.contracts` от ANSWER preflight всё ещё используется для `contract_context/contract_passed/contract_blocked` в state.
- `_guarded()` считает `GenerationStoppedError` и `DraftGenerationBlocked` остановкой контракта => переводит в `ABSTAIN` (`stage=ABSTAIN`, `status=ABSTAINED`).

Файл: `backend/app/orchestrator/service.py:64-66` — `preflight_fn` по-прежнему возвращает `preflight(pack, case_id=...)` из `answer_contract.validation` (ANSWER preflight).

### 2.4 Что осталось нетронутым

- `backend/app/answer_contract/validation.py` — **не изменён** (ANSWER_PREFLIGHT: `PreflightReport`, `GenerationStoppedError`, `preflight()`, `assert_can_generate()` остались как были).
- `backend/app/answer_contract/facts.py` — не изменён.
- `backend/app/answer_contract/contract.py` — не изменён.
- Тесты `backend/tests/test_answer_contract.py` — не изменялись (покрывают ANSWER preflight).
- API routes / job handling / global exception handler — не менялись под новый draft preflight результат (см. риски).

## 3. Таблица правил §3.4 «ситуация → поведение → где реализовано → тест»

| Ситуация (§3.4) | Ожидаемое поведение (§3.4 / §3.5) | Фактическое поведение в коде | Где реализовано | Тест |
|---|---|---|---|---|
| Нет нормативной базы дела | Отказать только в нормотворчестве, подготовить каркас решения | **Не реализовано как отдельное правило DRAFT_PREFLIGHT.** Есть только общий hard block на пустой `pack.items` (`draft_preflight.py:141-165`). Специальной проверки «нет правовой базы / нормы» нет. | `backend/app/answer_contract/draft_preflight.py:141-165` (только общий empty-pack hard block) | Нет прямого теста. Косвенно: `test_empty_pack_blocked_with_reason`, `test_every_blocked_has_nonempty_reason`. |
| Нет процессуальных фактов | Не генерировать процессуальную часть, пометить проверку специалистом | **Частично.** При отсутствии фактического контекста категорий `claims/objections/established_facts/disputed_facts/protocol_findings` блокируется секция `facts` и добавляется warning/requirement; документ не BLOCKED. Отдельной категории «процессуальные факты/процессуальная часть» и отдельной секции процессуальной части нет. | `backend/app/answer_contract/draft_preflight.py:167-181` | `test_empty_factual_context_blocks_facts_section_only` |
| Противоречивые даты | Не выбирать дату автоматически | **Не реализовано как детекция противоречия.** Реализовано только отсутствие дат: warning+requirement, без блокировки (`draft_preflight.py:222-226`). Выбор даты автоматически preflight не делает и не запрещает кодом генератора. | `backend/app/answer_contract/draft_preflight.py:222-226` | `test_missing_date_ready_with_gaps_not_blocked` (отсутствие даты). Теста на противоречивые даты нет. |
| Нет подтверждённой суммы | Не подставлять НПА или произвольную сумму | **Реализовано для расчётной секции.** Если нормализованных сумм нет — `operative` блокируется, warning «Суммы не подтверждены... проверить специалистом», requirement подтвердить сумму. Весь документ не блокируется. | `backend/app/answer_contract/draft_preflight.py:183-198` | `test_missing_amount_blocks_calculation_section_only` |
| Противоречие экспертиз | Сформировать противоречие как факт спора | **Не реализовано.** В `draft_preflight.py` нет правил про экспертизы/противоречия заключений. | — | Нет теста. |
| Противоречие показаний | Сформулировать спор и неопределённость | **Не реализовано.** В `draft_preflight.py` нет правил про показания. | — | Нет теста. |

Дополнительно реализовано (сверх буквальной таблицы §3.4, но соответствует §3.5/задаче этапа):
- Нет доказательственного контекста (`evidence`) => блокируется секция `evidence`, документ READY_WITH_GAPS (`draft_preflight.py:201-212`, тест `test_empty_factual_context_blocks_facts_section_only` косвенно; прямого отдельного теста на evidence-only gap нет, но поведение покрывается логикой/кодом).
- Конфликт сумм (`amount_conflicts` или gap о конфликте/расхождении) => `operative` блокируется, суммы не подставлять автоматически (`draft_preflight.py:199-220`, тесты `test_conflicting_amounts_no_choice_and_section_blocked`, `test_different_amounts_are_not_conflict_by_default`).
- Пустой evidence pack => BLOCKED с причиной (`draft_preflight.py:141-165`, тесты `test_empty_pack_blocked_with_reason`, `test_every_blocked_has_nonempty_reason`, `test_assert_blocked_raises`).

## 4. Таблица тестов

Команда запуска (из задания):

```powershell
cd D:\courtdraft-ai-t1079\backend
D:\courtdraft-ai\backend\.venv\Scripts\python.exe -m pytest tests/test_draft_preflight.py tests/test_answer_contract.py tests/test_drafts.py -q
```

Фактический результат запуска: **89 passed, 0 failed, exit code 0** (4 warnings: DeprecationWarning из `slowapi/extension.py:720`, `asyncio.iscoroutinefunction`).  
Коллекция: `test_answer_contract.py: 7`, `test_draft_preflight.py: 12`, `test_drafts.py: 70`.

### 4.1 `tests/test_draft_preflight.py` (12 тестов) — все PASS

| Тест | Что проверяет | Результат |
|---|---|---|
| `test_all_data_present_ready` | Полный pack (факты, evidence, сумма, дата) => `READY`, `review_required=False`, нет blockers, есть ключевые секции. | PASS |
| `test_missing_date_ready_with_gaps_not_blocked` | Отсутствие даты => `READY_WITH_GAPS`, warning про дату, нет hard/section block, `assert_draft_can_generate` не бросает. | PASS |
| `test_missing_amount_blocks_calculation_section_only` | Отсутствие суммы => `READY_WITH_GAPS`, заблокирован только `operative`, остальные секции доступны, assert не бросает. | PASS |
| `test_conflicting_amounts_no_choice_and_section_blocked` | Конфликт сумм (`amount_conflicts=True`, разные суммы) => `READY_WITH_GAPS`, `operative` заблокирован, warning что суммы не подставлять автоматически, assert не бросает. | PASS |
| `test_different_amounts_are_not_conflict_by_default` | Разные суммы без признака конфликта (долг/госпошлина) => не конфликт, `operative` не блокирован. | PASS |
| `test_empty_factual_context_blocks_facts_section_only` | Нет фактического контекста (только evidence) => `READY_WITH_GAPS`, `facts` заблокирован, `evidence/operative` доступны. | PASS |
| `test_empty_pack_blocked_with_reason` | Пустой pack (`items=[]`) => `BLOCKED`, есть причина, все секции заблокированы. | PASS |
| `test_every_blocked_has_nonempty_reason` | Любой BLOCKED содержит непустые причины. | PASS |
| `test_assert_blocked_raises` | `assert_draft_can_generate` на BLOCKED бросает `DraftGenerationBlocked` с report. | PASS |
| `test_assert_ready_with_gaps_does_not_raise` | `assert_draft_can_generate` на READY_WITH_GAPS не бросает. | PASS |
| `test_json_round_trip` | Сериализация/десериализация отчёта JSON round-trip. | PASS |
| `test_answer_preflight_blocks_but_draft_preflight_allows` | Регрессия ложной блокировки: тот же pack без amount/date даёт `GenerationStoppedError` в ANSWER preflight, но `READY_WITH_GAPS` + не бросает в DRAFT preflight. | PASS |

### 4.2 `tests/test_answer_contract.py` (7 тестов) — все PASS

| Тест | Что проверяет | Результат |
|---|---|---|
| `test_assertion_without_citation_rejected` | AnswerContract без citation отклоняется (валидация контракта). | PASS |
| `test_abstain_requires_reason` | Abstain требует причину. | PASS |
| `test_prompt_context_excludes_abstained` | Abstained исключается из prompt context. | PASS |
| `test_grounded_facts_pass` | Валидные grounded amount/date => ANSWER preflight PASS/`can_generate=True`. | PASS |
| `test_ungrounded_amount_blocks` | Ungrounded amount => `QUOTE_ABSENT` и `GenerationStoppedError` в ANSWER preflight. | PASS |
| `test_invalid_date_blocks` | Невалидная дата => `DATE_INVALID`, `can_generate=False`. | PASS |
| `test_no_facts_blocks` | Нет amount/date фактов => `NO_FACTS` и STOP в ANSWER preflight. | PASS |

### 4.3 `tests/test_drafts.py` (70 тестов) — все PASS

70 тестов draft-сервиса/роутов/шаблонов/статусов. По поиску по файлу (`preflight|answer_contract|GenerationStopped|DRAFT_PREFLIGHT`) прямых ссылок на preflight нет — это регрессионный набор существующего поведения draft-модуля. Все 70 прошли (exit code 0).

## 5. Чек-лист приёмки P0 из §17 (только пункты, относящиеся к preflight)

| Пункт §17 (P0) | Статус | Доказательство |
|---|---|---|
| Определён единый виновник preflight. | **Выполнено (для draft gate в DraftService/graph).** | До фикса: `DraftService.generate()` использовал `answer_contract.validation.preflight/assert_can_generate` (audit §1.1, код `validation.py:97-172`). После фикса: DraftService использует `draft_preflight/assert_draft_can_generate` (`draft_service.py:338-362`). Graph использует `draft_preflight/assert_draft_can_generate` как gate (`graph.py:219-220`). При этом graph всё ещё вычисляет ANSWER preflight report для контекста (`graph.py:214-227`), а `service.py:64-66` всё ещё привязан к `validation.preflight` — единый *источник gate* для draft есть, но ANSWER preflight ещё не удалён из оркестратора как вспомогательный контекст. |
| Создан отдельный draft preflight. | **Выполнено.** | Новый модуль `backend/app/answer_contract/draft_preflight.py`; модель `DraftPreflightReport` с полями decision/requirements/hard_blockers/section_blockers/warnings/available_sections/blocked_sections/review_required; функция `draft_preflight()`; тесты `tests/test_draft_preflight.py` (12 PASS). |
| Отсутствие отдельной даты или суммы не блокирует генерацию всего дела. | **Выполнено.** | Код: отсутствие даты -> warning (`draft_preflight.py:222-226`); отсутствие суммы -> block только `operative` (`183-198`), `assert_draft_can_generate` не бросает для READY_WITH_GAPS (`250-260`). Тесты: `test_missing_date_ready_with_gaps_not_blocked`, `test_missing_amount_blocks_calculation_section_only` — PASS. |
| Применён правильный режим рассуждения (draft, не QA). | **Выполнено на уровне preflight gate.** | DraftService/graph gate переключены на DRAFT_PREFLIGHT; ANSWER_PREFLIGHT не используется как блокер draft в этих местах. Но разделение режимов на уровне prompt/orchestrator stage/contract context не завершено (graph всё ещё берёт `contract_context` из ANSWER report). |
| Product prompt и eval prompt согласованы по типу задач. | **Не в scope этапа 2 / не проверялось.** | Этап 2 — preflight fix; промпты/eval не менялись. Доказательства согласования отсутствуют. |
| Устранена подмена классификатором генерации. | **Не в scope этапа 2 / не проверялось.** | Код/промпты классификатора не менялись; критерий требует отдельной проверки. |
| Система объясняет останов. | **Частично.** | `DraftGenerationBlocked` содержит reason и `report` (`draft_preflight.py:126-139`); BLOCKED report содержит `hard_blockers/requirements`. Но API wait-path не обрабатывает `DraftGenerationBlocked` специально (ловит только `CaseNotReadyError`/`DraftTemplateUnsupportedError`, `drafts.py:632-642`) => в wait-сценарии это превратится в 500 через global handler. Background job ловит общий `Exception` и ставит FAILED с текстом ошибки (`drafts.py:463-475`). Структурированный пользовательский отчёт по блокировке в API/джобе не реализован. |
| Причины отказа прозрачны. | **Частично.** | Причины есть в `report.hard_blockers/section_blockers/warnings/requirements` и в exception message. Прозрачность до пользователя/API ограничена отсутствием специальной обработки `DraftGenerationBlocked` в routes. |

## 6. Что ещё не сделано и почему

| Что не сделано | Почему / статус |
|---|---|
| Orchestrator graph всё ещё использует ANSWER_PREFLIGHT для `contract_context/contract_passed/contract_blocked` | Фактически graph уже переключён на DRAFT gate (`draft_preflight` + `assert_draft_can_generate`), но всё ещё вызывает `deps.preflight_fn` (`validation.preflight`, ANSWER) для формирования contract context (`graph.py:214-227`, `service.py:64-66`). Это не ломает gate, но оставляет смешение режимов QA/draft в контексте. Не менялось в рамках «только отчёт». |
| Специальная обработка `DraftGenerationBlocked` в API routes (wait/background) | В коде routes нет ветки для `DraftGenerationBlocked`/draft report: wait-path ловит только `CaseNotReadyError`/`DraftTemplateUnsupportedError` (`drafts.py:632-642`), background ловит общий `Exception` как FAILED (`463-475`). Нужна отдельная правка API/схемы ответа — вне ограничения «только отчёт». |
| Сохранение draft preflight report в metadata/version/job, возврат клиенту | DraftService только логирует report (`draft_service.py:356-361`) и не сохраняет/не возвращает его. Требует изменения контракта сервиса/БД/ответа. |
| Секционная деградация в генераторе (пропуск `blocked_sections`, маркировка review) | Preflight вычисляет `blocked_sections/available_sections`, но DraftService после assert не передаёт их в генерацию. Генератор секций не получает этот сигнал. |
| Контекст/бюджеты (этап 5 ТЗ) | Отдельный этап по ТЗ §15. |
| Prompt/Eval alignment (этап 3 ТЗ) | Отдельный этап по ТЗ §15. |
| Правила §3.4 для правовой базы, процессуальной части как отдельной категории, противоречивых дат, противоречий экспертиз/показаний | В `draft_preflight.py` реализованы только empty-pack hard block, facts/evidence context gaps, missing/conflicting amounts, missing dates. Остальные ситуации §3.4 не закодированы. |

## 7. Риски и как откатить

### Риски

1. **Смешанный режим в orchestrator.** Graph гейтит по DRAFT preflight, но всё ещё строит `contract_context` из ANSWER preflight (`graph.py:214-227`). Это может давать нерелевантный/пустой QA-контекст или скрытые расхождения в будущем. Сама блокировка draft больше не зависит от `can_generate` ANSWER preflight.
2. **`DraftGenerationBlocked` не имеет специального API-контракта.** В wait-path он не перехватывается и, вероятно, станет 500 через глобальный handler; в background — FAILED с текстом исключения. Это лучше, чем тихая ложная QA-блокировка до генерации, но хуже явного структурированного blocked-ответа.
3. **READY_WITH_GAPS не доходит до пользователя полностью.** Report не сохраняется, gaps/warnings не мержатся в pack. **Частично исправлено 2026-12-05:** `blocked_sections` enforced в генераторе (`template_blockers` → `generate_draft(blocked_sections=...)`), раздел не генерируется и помечается причиной; сохранение отчёта в metadata по-прежнему не сделано.
4. **Hard block только на пустой pack.** Случаи «нет нормативной базы / нельзя подготовить даже каркас» не различаются; непустой мусорный pack может пройти как READY_WITH_GAPS.
5. **Детекция конфликтов сумм ограничена.** `amount_conflicts` по умолчанию `False`, автоматическая детекция смотрит только на текст gaps (`сумм` + `противореч/расхожд`). Реальные конфликты из ledger/analysis могут не попасть в preflight, если не переданы.
6. **Регрессия QA не проверялась шире.** Запускались только 3 файла тестов (89 тестов). Полный набор тестов репозитория не запускался.

### Как откатить

Точечный откат (минимальный):
1. В `backend/app/services/draft_service.py:338-362` вернуть вызов ANSWER preflight:
   - импортировать `assert_can_generate, preflight` из `app.answer_contract.validation`;
   - вызвать `assert_can_generate(preflight(pack, case_id=str(case_id)))`.
2. В `backend/app/orchestrator/graph.py` убрать импорт/вызов `draft_preflight`/`assert_draft_can_generate` и вернуть gate на `assert_can_generate(report)` после `deps.preflight_fn(pack)`.
3. Удалить `backend/app/answer_contract/draft_preflight.py` и `backend/tests/test_draft_preflight.py` (если нужен полный откат артефактов этапа 2).

Откат безопасен для ANSWER preflight, потому что `backend/app/answer_contract/validation.py` и `tests/test_answer_contract.py` не менялись.
