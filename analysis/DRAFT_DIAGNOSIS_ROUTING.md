# Диагностика: почему генерация проекта решения даёт 0% (маршрутизация / типы задач)

Дата анализа: 2026-12-05. Основание: стратегия `writing-block (17).md` (разд. 2, 4.1) + чтение кода `backend/app` (без запуска, без изменения кода/данных).

## 1. Что требует стратегия (контекст)

`writing-block (17).md`, разд. 2 («Главная проблема: 0% генерации проекта решения», строки ~69-110): до смены модели нужно установить фактическую причину; среди возможных причин прямо названа «1. Неправильная маршрутизация пользовательского запроса» и «2. Системные инструкции ограничивают модель извлечением фактов»; обязательна диагностика A/B/C (прямой Ollama / API CourtDraft / полный UI) при одинаковых материалах.

`writing-block (17).md`, разд. 4.1 («Новый тип задачи», строки ~208-225): предлагается ввести самостоятельный тип `DRAFT_DECISION`, который «не должен быть подтипом `FACT_EXTRACTION`»; у него должны быть собственный task router, системные инструкции, JSON-схемы, промпты, валидаторы, метрики, набор обучающих примеров. Это целевая архитектура стратегии, а не описание текущей реализации.

## 2. Фактическая карта маршрутизации в текущем коде

### 2.1. NL-маршрутизатора / intent detection нет

- Поиск по `backend/app/**/*.py` по паттернам `DRAFT_DECISION|FACT_EXTRACTION|task_router|intent_router|classify_intent` даёт совпадения только в:
  - `backend/app/distillation/schema.py:53` — `TaskType.FACT_EXTRACTION` (enum типов задач дистилляции/обучающих примеров).
  - `backend/app/distillation/tasks.py`, `tasks_generator.py`, `__init__.py` — генерация обучающих задач типа FACT_EXTRACTION.
  - `backend/app/harnesses/integration.py:84` — запуск capability `C03FactExtractionCapability` (`c03_fact_extraction`).
  - `backend/app/harnesses/structured_output.py:353-358` — fallback на промпт `fact_extraction`.
  - Прочие служебные упоминания `intent` (комментарии) в harness/router/evaluation.
- Совпадений `DRAFT_DECISION` в коде нет.
- Отдельного task router / intent classifier / режима, который принимает текстовый запрос пользователя и выбирает между «черновик решения» и «извлечение фактов», в `backend/app` не найдено.

### 2.2. Генерация проекта решения — фиксированный HTTP-маршрут, не NL-запрос

- Frontend вызывает генерацию кнопкой: `frontend/app.js:1355` `POST /api/cases/${state.currentCase}/draft` (также чтение версий/повторные операции по `/api/cases/{id}/draft...` и `/api/drafts/{id}...`, строки ~1504-2363).
- Backend endpoint: `backend/app/api/routes/drafts.py:488-640` `POST /api/cases/{case_id}/draft` (`generate_draft`). Вход: `case_id` + `DraftGenerateIn` (template_name/document_kind/claim_data/actor), **без текстового промпта пользователя** (`backend/app/schemas/draft.py`: `DraftGenerateIn`/`normalize_document_kind`, схема не содержит поля текста запроса).
- Endpoint ставит фоновую задачу `run_generation(...)` (`drafts.py:596-606`) или в `wait=true` синхронно вызывает `DraftService.generate(...)` (`drafts.py:624-631`).
- Отдельный endpoint извлечения фактов существует, но это другой явный маршрут: `POST /api/cases/{case_id}/facts` (`backend/app/api/routes/facts.py:51-91`, `start_facts`), ставит `run_fact_job`, модель берётся как `TaskKind.FACTS_EXTRACTION` (`facts.py:88`). Смешения по URL с `/draft` нет.

### 2.3. Что реально происходит внутри draft-пути

`DraftService.generate()` (`backend/app/services/draft_service.py:242+`):
- Определяет тип документа/шаблон (`template_name_for_case`, `normalize_document_kind`), собирает evidence pack (`build_pack`), применяет ответы судьи/gap-answers, подтягивает law/trace context.
- Если `answer_contract_enabled` и не `skip_answer_contract`: выполняет `preflight(pack, case_id=...)` и `assert_can_generate(preflight_report)` (`draft_service.py:338-347`). При блокировке бросается `GenerationStoppedError`.
- Дальше генерирует текст: для claim — `generate_claim_draft`; иначе при `multi_agent_enabled` — `run_pipeline(...)` (`agents/pipeline.py`), иначе `generate_draft(...)` (`agents/draft_agent.py`) + `verify_draft(...)`; после генерации/верификации опционально гоняет harness capabilities (`run_harness_capabilities`) и сохраняет результат (`_persist`).

`agents/pipeline.py` (multi-agent): последовательность `RESEARCH -> VERIFY_MATERIALS -> SYNTHESIZE(generate_draft) -> GENERATE(verify_draft) -> REVIEW -> HARNESS_CAPABILITIES` (не task router). Это пайплайн генерации, а не классификация запроса.

`agents/draft_agent.py`: посекционная генерация по шаблону (LLM для части секций, rules для intro/operative/objections/descriptive/established/motivating по условиям), с postprocess/guard'ами; не классифицирует «факт-экстракция vs черновик».

`orchestrator` (альтернативный путь, `/api/agents/run`): `backend/app/api/routes/agents.py:59-91` запускает `run_orchestrator(...)`. Граф (`backend/app/orchestrator/graph.py`): `plan -> retrieve -> analyze -> draft -> verify -> (fix loop) -> final/abstain/failed`. В `plan` всегда вызываются `preflight_fn(pack)` и `assert_can_generate(report)` (`graph.py:236-245`, `service.py:65-68`) — без проверки флага `answer_contract_enabled`.

### 2.4. Где «извлечение фактов» реально встречается на draft-пути

- Answer-contract preflight извлекает факты из evidence pack: `backend/app/answer_contract/facts.py:92-104` `from_pack()` берёт `pack.items` и regex-ом извлекает только `AMOUNT` (`\d...\s*руб|₽`) и `DATE` (`dd.mm.yyyy`), проверяет grounded через `check_quote(...)` по `pack.documents[source]`; если фактов нет — добавляет gap «в пакете нет фактов с цитатами».
- `backend/app/answer_contract/validation.py:103-175` `preflight()` строит контракты и блокирующие issues: `QUOTE_ABSENT` (не grounded), `AMOUNT_INVALID`, `DATE_INVALID`, а также `NO_FACTS` («в пакете нет фактов с цитатами — генерировать не из чего») при пустом извлечении. `assert_can_generate()` бросает `GenerationStoppedError` при любом blocking issue.
- Harness integration (`backend/app/harnesses/integration.py:82-121`) при наличии `trace_context` запускает `c03_fact_extraction` (и др. c01/c04-c07/c09/c02) как additive capability; результат складывается в `harness.capabilities`. Это не маршрутизация вместо draft, а побочный аналитический прогон.

## 3. Почему это может выглядеть как «0% / ушло в извлечение фактов или отказ» (подтверждённые механизмы)

1. **Отказ до генерации по answer-contract preflight (самый прямой механизм "refusal").**
   - В draft-сервисе: `draft_service.py:338-347` (под флагом `answer_contract_enabled`).
   - В оркестраторе: `orchestrator/graph.py:236-245` + `service.py:65-68` (всегда).
   - Ошибка: `GenerationStoppedError` (`answer_contract/validation.py:47-60,168-172`).
   - Обработка: оркестратор ловит и переводит в `ABSTAIN` (`orchestrator/graph.py:154-176`, условие `stopped = error_type == "GenerationStoppedError"`). Draft API в wait-режиме не ловит `GenerationStoppedError` (`drafts.py:619-641` ловит только `CaseNotReadyError`/`DraftTemplateUnsupportedError`) -> уйдёт в общий 500 handler; в фоне (`drafts.py:447-477`) попадёт в generic `Exception` -> job FAILED с `error="GenerationStoppedError: ..."`. В обоих случаях проект решения не сохраняется как успешный результат.

2. **Preflight фактически делает fact-extraction, но очень узкий (amount/date regex) и требует grounded-цитат.**
   - `from_pack()` извлекает только суммы/даты из `EvidenceItem.text` (`facts.py:19-90`) и считает факт grounded только если `check_quote` находит цитату в `pack.documents[source]`. Фактов-позиций/обстоятельств/состава спора как структурных fact-объектов он не формирует.
   - Следствие: валидный для человека кейс может дать `NO_FACTS` (нет сумм/дат в items) или `QUOTE_ABSENT` (цитата не совпала с текстом документа) -> STOP. Это воспринимается как «система ушла в извлечение фактов и отказала», хотя черновик даже не начинал генерироваться.

3. **Нет типа задачи/роутера `DRAFT_DECISION` (подтверждает подозрение стратегии на уровне архитектуры, но не как runtime-подмена запроса).**
   - В коде нет `DRAFT_DECISION`, нет NL task router. Есть только `TaskType.FACT_EXTRACTION` в distillation (`distillation/schema.py:53`) и c03 fact-extraction capability в harness.
   - Текущая маршрутизация — по endpoint/коду (`/draft` -> draft service; `/facts` -> fact job; `/agents/run` -> orchestrator). Значит подмены текстового запроса «подготовь проект решения» на FACT_EXTRACTION в рантайме нет просто потому, что текстового маршрутизатора нет; но и выделенного маршрута/контракта `DRAFT_DECISION` тоже нет (расхождение с целевой моделью 4.1).

4. **Harness c03 fact-extraction выполняется внутри draft-контура (может усиливать ощущение "ушло в факт-экстракцию").**
   - `draft_service.py` вызывает `run_harness_capabilities(...)` после генерации (и при reverify) при `model_harness_enabled`; pipeline тоже вызывает его. `integration.py:84` запускает `c03_fact_extraction` на `trace_context`.
   - Это additive и fail-safe (`exceptions` логируются, не роняют пайплайн), но в трассах/результатах capability будет факт-экстракция. Если смотреть логи/артефакты, можно ошибочно принять это за основной маршрут.

5. **Отдельные блокировки до/вне LLM (не маршрутизация, но дают «0% результата»).**
   - Draft endpoint: лицензия (`drafts.py:534-548` -> 403), неподдерживаемый шаблон/уголовка (`drafts.py:516-525`, 422), конфликт состояния дела (`CaseNotReadyError` -> 409/FAILED), отсутствие материалов для facts (`facts.py:72-86`).
   - В самом генераторе (`draft_agent.py`) секции могут уйти в `needs_review/gaps/error/empty text` с rules-fallback; это уже не «маршрутизация в fact extraction», а деградация качества/покрытия.

## 4. Вывод по подозрению из запроса

- Подозрение «попадает в извлечение фактов» **буквально по HTTP/NL-маршрутизации не подтверждается**: отдельного NL-роутера нет; `/draft` идёт в draft pipeline, `/facts` — в fact extraction.
- Подозрение **подтверждается на уровне внутренней логики preflight**: перед draft-генерацией (и всегда в orchestrator plan) выполняется извлечение фактов из pack (`from_pack`) и при несоответствии контракту генерация останавливается отказом (`GenerationStoppedError` -> ABSTAIN/FAILED/500). Это выглядит как «извлечение фактов -> отказ вместо генерации черновика».
- Подозрение стратегии о отсутствующем `DRAFT_DECISION`-типе/роутере **подтверждается**: такого типа и роутера в рантайме нет; FACT_EXTRACTION существует как тип distillation и как harness capability.

## 5. Гипотезы причины «0%» (приоритет, проверка)

| Приоритет | Гипотеза | Почему вероятно (факт) | Как проверить (без изменения кода) |
|---|---|---|---|
| P0 | Answer-contract preflight блокирует генерацию (NO_FACTS/QUOTE_ABSENT/...) до вызова draft-модели. | `draft_service.py:338-347` вызывает preflight+assert при `answer_contract_enabled`; `orchestrator/graph.py:236-245` вызывает всегда. `facts.py:92-104` извлекает только amount/date; `validation.py:149-167` ставит NO_FACTS и блокирует. | Сверить фактический конфиг (`ANSWER_CONTRACT_ENABLED`, `ORCHESTRATOR_ENABLED`), воспроизвести кейс A/B/C из стратегии; посмотреть ответ API/job error на `GenerationStoppedError` и состав `preflight_report.issues`/`contracts`. |
| P0 | Оркестраторный путь (`/api/agents/run`) всегда ABSTAIN/FAILED из-за того же preflight, даже когда draft endpoint мог бы идти дальше. | `build_deps().preflight_fn` безусловный (`orchestrator/service.py:65-68`), plan делает assert (`graph.py:239-245`), исключение мапится в ABSTAIN (`graph.py:165-176`). | Вызвать `/api/agents/run` на том же кейсе и сравнить с `POST /api/cases/{id}/draft`; проверить run trace/status (`abstained`, `error_type=GenerationStoppedError`). |
| P1 | Evidence pack не даёт фактов в форме, ожидаемой preflight (нет amount/date или цитаты не матчятся) — «факты не извлеклись» трактуется как отказ, а не как «нужен черновик с пробелами». | `from_pack` ищет только суммы/даты и требует `check_quote` по `pack.documents` (`facts.py:56-104`). Это семантически уже, чем «факты для проекта решения». | На проблемном кейсе выгрузить pack/items/documents и проверить: есть ли суммы/даты в items, совпадают ли quote с исходниками; сравнить с ожидаемым контрактом стратегии (разд. 5 — F-001 со source/quote/status). |
| P1 | Пользователь/интеграция использует не тот контур (facts extraction job / harness capability / оркестратор), ожидая «проект решения», но получает другой артефакт. | Есть 3 разных контура: `/facts` (TaskKind.FACTS_EXTRACTION, `facts.py`), `/agents/run` (orchestrator), `/cases/{id}/draft` (draft). C03 fact-extraction запускается внутри harness (`integration.py:84`). | По логам/UI сети определить, какой endpoint вызывается при действии «подготовь проект решения»; проверить, не вызывается ли `/facts` или `/agents/run` вместо `/draft`. |
| P2 | Draft генерируется, но результат непригоден (пустые/needs_review секции, ошибки модели, guardrails) и метрика/пользователь трактует это как 0%. | `draft_agent.py` возвращает секции с `needs_review/gaps/error`, rules-fallback для ряда секций; `pipeline`/verification могут дать много проблем; но это уже после маршрутизации. | Проверить сохранённые draft versions/verification issues для проблемного кейса: есть ли version, текст секций, `error/gaps/needs_review`, verification status. |

## 6. Ограничения диагностики

- Код читался статически; запуск A/B/C (Ollama / API / UI) не выполнялся.
- Файлы русских комментариев в консоли отображались с повреждением кодировки, но идентификаторы/структура/строки подтверждены чтением исходников.
- Никакие файлы кода/тестов/данных не менялись; создан только этот отчёт.
