# DRAFT_GENERATION_ROOT_CAUSE_REPORT

Дата: 2026-12-05. Основание: ТЗ `writing-block (18).md`, этап 1.
Метод: чтение реального кода и артефактов eval. Код не изменялся.

## Резюме

Нулевая генерация проекта решения имеет **три независимые причины**. Они не
взаимоисключающие: в продукте draft может не дойти до модели, в eval модель
понимает задачу как проверку утверждения, а обучение, eval и продукт решают
разные задачи.

| № | Причина | Где | Подтверждение |
|---|---|---|---|
| 1 | Preflight блокирует draft до вызова модели | `backend/app/answer_contract/validation.py`, `backend/app/orchestrator/` | `assert_can_generate` → `GenerationStoppedError` → `ABSTAIN` |
| 2 | Eval ставит задачу «проверь утверждение», а не «сгенерируй текст» | eval-промпты draft-задач | обе draft-задачи: отказ, 0 цитат, tool-calls валидны |
| 3 | Обучение, eval и продукт решают разные задачи | dataset / eval / `draft_agent` | узкая резолютивная часть ≠ agentic-QA ≠ длинный секционный черновик |

## Причина 1. Preflight блокирует генерацию

Цепочка (проверено по коду):

1. `backend/app/answer_contract/validation.py:47` — `GenerationStoppedError`.
2. `backend/app/answer_contract/validation.py:169-172` — `assert_can_generate`
   бросает исключение по `PreflightReport`.
3. `backend/app/orchestrator/service.py:65-68` — preflight ставится безусловно.
4. `backend/app/orchestrator/graph.py:236-245` — вызов `assert_can_generate`.
5. `backend/app/orchestrator/graph.py:165-176` — `GenerationStoppedError`
   превращается в `AgentStage.ABSTAIN` / `RunStatus.ABSTAINED`.
6. `backend/app/services/draft_service.py:338` — в продуктовом draft-пути
   preflight включается флагом `answer_contract_enabled`; при срабатывании
   генерация не выполняется (500 в wait-режиме / FAILED job в фоне).

Проверяемые условия блокировки — grounded-суммы и даты
(`backend/app/answer_contract/facts.py`). Для проекта решения это неверный
критерий: отсутствие одной суммы или даты не означает, что документ нельзя
готовить частично.

**Вывод:** нужен отдельный `DRAFT_PREFLIGHT` со статусами
`READY / READY_WITH_GAPS / BLOCKED`, а `ANSWER_PREFLIGHT` остаётся для
юридического QA.

## Причина 2. Eval ставит неправильную задачу

Факты по `artifacts/v6/eval_v6/results.json` и `artifacts/v7/eval_lora/results.json`:

- обе draft-задачи (`lora-case-044-draft-06`, `lora-case-045-draft-06`);
- `draft_coverage=0.0`, `citations=[]`, `needs_review=true`;
- `answer_parse_error=null`, tool-calls валидны (2/2, 3 шага);
- ответ модели — «В материалах дела не найдено подтверждения для
  утверждения: "<текст задания>"…».

То есть отказ семантический: инструкция «Подготовь установительную часть…»
истолкована как проверяемое утверждение. Парсер (`drtulu_parser.py`) и
скорер приняли ответ как валидный JSON; валидаторы текста
(`section_quality.unusable_reason`) такой отказ не отбраковывают.

**Вывод:** промпт генерации и промпт проверки должны быть разными типами
задачи; отказ QA нельзя считать результатом генерации.

## Причина 3. Рассинхрон контуров

| Контур | Фактическая задача | Формат |
|---|---|---|
| Обучение | узкая резолютивная часть по обстоятельствам | SFT-пары |
| Eval | agentic-QA с цитатами | tool-use + `<answer>` JSON |
| Продукт | длинный секционный проект | plain text секции |

Дополнительно:

- малый output budget (секции 420/760 токенов);
- урезанный входной контекст (6 фрагментов, бюджет 4000 символов);
- эвристический отбор документов без явного лога исключений.

## Что НЕ является причиной

- **Парсер eval** — ошибок разбора нет (`answer_parse_error=null`).
- **Валидаторы продукта** — draft-ответ не проходит через JSON-контракт
  passport_ai; `section_quality` отказ пропускает.
- **Tool-calls** — валидны 100% в обоих прогонах.
- **Отсутствие данных в корпусе** — вопрос не в данных: модель отказывается
  даже при наличии материалов.

## Воспроизведение

- Eval: сохранённые `results.json` v6/v7, задачи `task=draft`.
- Прямой Ollama на машине разработки недоступен (`127.0.0.1:11434` не
  отвечает), поэтому A/B/C-эксперимент из ТЗ на этой машине не выполнен.
  Это ограничение среды, а не вывод о модели.

## Следующие шаги по ТЗ

1. Разделить `ANSWER_PREFLIGHT` и `DRAFT_PREFLIGHT` (P0).
2. Разделить типы задач и промпты: `LEGAL_QA`, `FACT_EXTRACTION`,
   `DRAFT_DECISION`, `DRAFT_SECTION`, `DRAFT_OPERATIVE`.
3. Согласовать eval и продукт по типу задачи.
4. Зафиксировать специализацию адаптеров.
5. Измерить context/output budget и убрать молчаливое усечение.
6. Только после этого — E2E benchmark и решение о новой LoRA.

## Источники диагностики

- `analysis/DRAFT_DIAGNOSIS_ROUTING.md`
- `analysis/DRAFT_DIAGNOSIS_PROMPTS.md`
- `analysis/DRAFT_DIAGNOSIS_VALIDATORS.md`
- `analysis/DRAFT_BASELINE_REPRO.md`
- `analysis/DRAFT_PIPELINE_INVENTORY.md`
- `docs/EVAL_V5_RESULTS.md`, `artifacts/v6/eval_v6/results.json`
