# DRAFT_GENERATION_BENCHMARK

Дата: 2026-12-05 (этап 6 ТЗ `writing-block (18).md`, разделы 11-12).
Статус: аналитический отчёт по существующим артефактам. Код/тесты/данные/git не менялись. Новые прогоны генерации не выполнялись.

Источники фактов (прочитаны напрямую):
- ТЗ: `C:\Users\diorl\AppData\Local\Temp\opencode\uploads\8a7ec8cb-1937-4e68-b4dd-3811c0a9cc15\writing-block (18).md` (§11-§12, §17).
- Eval-артефакты: `artifacts/v5/eval_lora/results.json`, `artifacts/v6/eval_v6/results.json`, `artifacts/v7/eval_lora/results.json`.
- Документы: `docs/EVAL_V5_RESULTS.md`, `docs/DRAFT_GENERATION_ROOT_CAUSE_REPORT.md`, `docs/DRAFT_PROMPT_EVAL_REPORT.md`, `docs/MODEL_TASK_COMPATIBILITY.md`, `docs/GENERATION_BUDGET_REPORT.md`, `analysis/DRAFT_BENCHMARK_DESIGN.md`.
- Инструменты: `scripts/kaggle/eval_stats.py`, `scripts/kaggle/draft_scorer.py`.
- Eval-набор (только структура/счётчики): `artifacts/eval_bundle/pilot_drtulu/eval.jsonl`.

Ограничение: на машине анализа Ollama/GPU недоступны для реального прогона (зафиксировано в root-cause отчёте: `127.0.0.1:11434` не отвечает). Поэтому ниже нет выдуманных чисел E2E; «не измерено» помечено явно.

## 1. Что уже измерено (v5 / v6 / v7)

### 1.1. Набор и инструмент

- Eval-набор: `artifacts/eval_bundle/pilot_drtulu/eval.jsonl` — 34 примера, 1 arm (`drtulu_lora`).
- Состав по типам задач (по `task` в JSONL): `fact=12`, `negative=6`, `parties=4`, `norm=4`, `link=3`, `amount=3`, `draft=2` (итого 34).
- Draft-кейсы (единственные 2): `lora-case-044-draft-06` (case `lora-case-044`), `lora-case-045-draft-06` (case `lora-case-045`).
- Скорер/прогон: DR Tulu eval bundle (`eval_drtulu.py`/`kaggle_eval.py` lineage, см. `MODEL_TASK_COMPATIBILITY.md`, `analysis/DRAFT_BENCHMARK_DESIGN.md`). Метрики в `results.json`: `fact_recall`, `citation_precision`, `link_accuracy`, `draft_coverage`, `refusal_on_negative`, `hallucination_count_*`, `tool_call_valid`, `avg_steps`.
- Важное ограничение (`analysis/DRAFT_BENCHMARK_DESIGN.md`): 2 draft-кейса — smoke-сигнал, не статистический бенчмарк. Процент на n=2 не является основанием для вывода о качестве.

### 1.2. Точные цифры из `results.json`

| Метрика | v5 (`artifacts/v5/eval_lora/results.json`) | v6 (`artifacts/v6/eval_v6/results.json`) | v7 (`artifacts/v7/eval_lora/results.json`) |
|---|---:|---:|---:|
| n | 34 | 34 | 34 |
| fact_recall | 0.28846153846153844 | 0.4807692307692308 | 0.5192307692307693 |
| fact_recall_n | 26 | 26 | 26 |
| draft_coverage | 0.0 | 0.0 | 0.0 |
| link_accuracy | 0.3333333333333333 | 0.6666666666666666 | 0.6666666666666666 |
| link_accuracy_n | 3 | 3 | 3 |
| link_cited_both | 0.0 | 0.6666666666666666 | 0.3333333333333333 |
| citation_precision | 0.5263157894736842 | 0.7619047619047619 | 0.8823529411764706 |
| citation_precision_ok/total | 10/19 | 16/21 | 15/17 |
| hallucination_count_total | 26 | 24 | 16 |
| hallucination_count_avg | 0.7647058823529411 | 0.7058823529411765 | 0.47058823529411764 |
| tool_call_valid | 1.0 (71/71) | 1.0 (75/75) | 1.0 (68/68) |
| refusal_on_negative | 1.0 (n=6) | 1.0 (n=6) | 0.0 (n=6) |
| avg_steps | 3.088235294117647 | 3.2058823529411766 | 3.0 |

Примечания по честности интерпретации:
- `refusal_on_negative` в v7 = 0.0 по сохранённому `results.json`, но `docs/EVAL_V5_RESULTS.md` фиксирует: в v7 это было следствием старой версии скорера; ручной пересчёт текущим скорером даёт 6/6 (100%). Старый артефакт не перезаписан — расхождение версий скорера реально.
- `docs/EVAL_V5_RESULTS.md` также фиксирует, что база 4B отдельно не перезамерялась в этом прогоне (для базы там приведены значения из прежнего замера: fact_recall 3.8%, link 0%, draft 0%, refusal 100%, tool_call_valid 100%, avg_steps 6.9; citation/hallucination для базы несопоставимы из-за формата ответа). Это контекст, не новый замер.
- v5 регрессировал относительно v7 после переформулировки fact-вопросов: причина — плейсхолдер `search("обстоятельство делу")` в 20% обучающих траекторий (доказательство и разбор в `docs/EVAL_V5_RESULTS.md`).

### 1.3. Draft-задачи (фактическое поведение)

Обе draft-задачи во всех трёх прогонах имеют `draft_coverage=0.0`, `citations=[]`, `needs_review=true`, `tool_call_valid=true`:

| Run | `lora-case-044-draft-06` | `lora-case-045-draft-06` |
|---|---|---|
| v5 | «В материалах дела не найдено подтверждения для вопроса…» (steps=3, tool 2/2) | тот же отказ-шаблон (steps=3, tool 2/2) |
| v6 | «Агент зациклился на повторном вызове инструмента.» (steps=4, tool 3/3) | отказ «не найдено подтверждения…» (steps=3, tool 2/2) |
| v7 | отказ «не найдено подтверждения для утверждения…» (steps=3, tool 2/2) | тот же отказ (steps=3, tool 2/2) |

Интерпретация (по `docs/DRAFT_GENERATION_ROOT_CAUSE_REPORT.md`): это семантический отказ QA-типа, а не ошибка парсера (`answer_parse_error=null`) и не невалидный tool-call. Draft-инструкция истолкована как проверяемое утверждение. Это подтверждает причину №2 ТЗ.

## 2. Конфигурации Baseline / A / B / C / D / E (§11.1 ТЗ)

| Эксперимент | Что входит (по ТЗ) | Что уже реализовано (факт/артефакт) | Что ещё нет / не подтверждено |
|---|---|---|---|
| Baseline | Текущая система | Зафиксирован текущий продуктовый контур и root-cause (3 причины). Есть исторические offline eval v5/v6/v7 по agentic-QA набору (34 примера, 2 draft). | Нет E2E продуктового прогона UI→API→…→Final Result. Нет прогона на одинаковых контролируемых draft-делах по новому протоколу. |
| A | Исправленный preflight | Root-cause подтверждён: `ANSWER_PREFLIGHT` блокирует draft до модели (`assert_can_generate` → `GenerationStoppedError` → `ABSTAIN`). Реализован раздельный `DRAFT_PREFLIGHT` (READY/READY_WITH_GAPS/BLOCKED), подключён в `draft_service` и `orchestrator/graph`; есть `docs/DRAFT_PREFLIGHT_FIX_REPORT.md` и тесты ложной блокировки (`test_draft_preflight.py`). | Нет E2E-прогона A на контролируемых делах в рамках бенчмарка; preflight report пока не передаётся в генератор для enforcement секционных блокировок. |
| B | Исправленный preflight + правильный prompt | Есть `docs/DRAFT_PROMPT_EVAL_REPORT.md` (этап 3): введён `TaskType` (LEGAL_QA/FACT_EXTRACTION/DRAFT_DECISION/DRAFT_SECTION/DRAFT_OPERATIVE) и task-prompts; есть `patch_draft_prompts.py` и `eval_draftfix.jsonl` для draft eval. Продуктовый `draft_agent` использует `draft_section_system()` из `task_prompts.py` (единый источник промпта). | Draftfix-артефакт подготовлен, но результаты прогона draftfix не зафиксированы (ядро eval ещё выполнялось/недоступно). |
| C | + корректная маршрутизация адаптера | Есть `docs/MODEL_TASK_COMPATIBILITY.md`: подтверждено, что обучен/использован DR-Tulu2-4B + LoRA под tool-use QA (`search`/`webterminal`, `<answer>{json}</answer>`), а продуктовый draft — другой формат (секционный plain text, без tool-loop). | Маршрутизация «задача → совместимая модель/адаптер» в продукте не подтверждена как реализованная. Нет доказательства, что draft-запрос идёт на совместимый генеративный контур. |
| D | + корректные context/output budgets | Есть `docs/GENERATION_BUDGET_REPORT.md`: измерены фактические бюджеты/усечения (`num_ctx=8192`, `draft_max_tokens=420/760 retry`, `draft_context_chars=4000`, усечения full-text/per-doc/категорий/traceable). Реализованы `output_budget.py` (раздельные лимиты по задачам) и `context_budget.py` (отбор фрагментов без молчаливого усечения) с тестами. | Нет замера до/после на одинаковых кейсах; `context_budget` пока не подключён к `_full_document_blocks`. |
| E | Полная исправленная конфигурация | Аналитические блоки A-D подготовлены документами 1,3-5; есть отчёт оркестратора (`docs/DRAFT_ORCHESTRATOR_REPORT.md`) и решение по LoRA (`docs/DRAFT_LORA_DECISION.md`). | Не собрана как единая проверенная конфигурация. Не выполнен сравнительный прогон Baseline/A/B/C/D/E на одинаковых тестовых делах. |

## 3. Метрики §11.2 (как считать, где инструмент, что n/a)

Правило ТЗ: не сводить всё в одну среднюю оценку. Показывать отдельно техническое выполнение, полноту, достоверность, юридическую проверяемость.

### 3.1. Preflight

| Метрика | Как считать | Инструмент/источник | Статус сейчас |
|---|---|---|---|
| Draft Preflight Accuracy | Доля draft-кейсов, где решение preflight соответствует ground truth (`готов / готов с пробелами / блокирован`). | Продуктовый preflight-лог/тестовый набор кейсов (§12). Автоматизация: unit/интеграционные тесты + отчёт прогона. | n/a (нет отдельного `DRAFT_PREFLIGHT`, нет размеченного прогона). |
| Eligible Case False Block Rate | Доля допустимых draft-кейсов (или секций), ошибочно заблокированных preflight. | Тот же набор; denominator = кейсы/секции, которые должны быть допустимы. | n/a. Известен риск по root-cause (сумма/дата → блокировка), но rate не измерен. |
| Section Block Accuracy | Доля секций, для которых статус блокировки/допуска корректен. | Секционный preflight verdict по §12 сценариям 1-7,17. | n/a (секционный draft preflight не подтверждён). |
| Model Invocation Rate | Доля допустимых draft-запросов, дошедших до реального вызова модели (а не остановленных preflight/ошибкой маршрута). | Логи/трейсы оркестратора (`LLM` stage reached) + счётчик запросов. | n/a для E2E. Косвенно в offline eval tool/model calls были валидны (100%), но это не продуктовый preflight. |

### 3.2. Генерация

| Метрика | Как считать | Инструмент/источник | Статус сейчас |
|---|---|---|---|
| Generation Start Rate | Доля запросов, где генерация секции/проекта фактически стартовала после preflight. | Оркестратор/сервисный лог старта секции. | n/a (E2E не прогонялся). |
| Section Completion Rate | Завершённые секции / запрошенные допустимые секции (не пустой, не оборванный по ошибке). | Статусы секций (`READY/NEEDS_REVIEW/BLOCKED/ERROR`), артефакт сборки. | n/a. |
| Draft Completion Rate | Полностью собранные проекты / запрошенные проекты (включая частичные по правилам). | Draft assembly результат. | n/a. |
| Output Truncation Rate | Доля секций/ответов с обрывом по лимиту (`finish_reason=length`/`done_reason`/эвристика обрезанного конца). | `LLMResponse.finish_reason` (нужно логировать), `GENERATION_BUDGET_REPORT.md` как источник рисков. | n/a численно. Известно: `num_predict=420/760`, `finish_reason` в Ollama-провайдере не проверяется; есть только эвристика незакрытой скобки. |
| Valid Draft Structure Rate | Доля ответов с валидной структурой выбранного профиля (обязательные секции/блоки, парсимый контракт). | `scripts/kaggle/draft_scorer.py` (структура/план/секции/assembly) для JSON-контракта; продуктовые шаблонные проверки секций. | n/a для E2E. Для текущих 2 draft QA-ответов структура draft-проекта не оценивалась этим скорером. |

### 3.3. Достоверность

| Метрика | Как считать | Инструмент/источник | Статус сейчас |
|---|---|---|---|
| Fact Grounding Precision | Доля фактических claims/утверждений с валидным источником, которые реально подтверждаются источником. | `scripts/kaggle/draft_scorer.py` (`source_coverage`/валидность quote-doc); продуктовый grounding/verification. | n/a (нет структурированных draft-ответов по контракту). |
| Fact Grounding Recall | Доля обязательных эталонных фактов/слотов, покрытых подтверждёнными утверждениями. | `draft_scorer.py` (key facts/slots при наличии gold) + кейс-разметка. | n/a для draft E2E; для agentic-QA есть прокси `fact_recall` (v5=0.2885, v6=0.4808, v7=0.5192, n=26). |
| Unsupported Claim Rate | Неподтверждённые фактические claims / все фактические claims. | `draft_scorer.py` (`unsupported_count`, `unmarked_unsupported_count`). | n/a. |
| Source Span Validity | Доля цитат/спанов, чья `quote` реально находится в указанном `doc_id`. | `draft_scorer.py` (`valid_source`), `eval_drtulu` citation checks. | Частично прокси: citation_precision на agentic-QA (v5=0.5263, v6=0.7619, v7=0.8824), но это не draft-спаны проекта решения. |
| Claim Support Accuracy | Доля claims, где источник не просто существует, но поддерживает именно это утверждение (число/дата/событие). | Частично авто (числа/даты/ID) + human review по рубрике (`analysis/DRAFT_BENCHMARK_DESIGN.md`, раздел 10). | n/a (требует разметки claim-level и/или human review). |
| Citation Accuracy | Доля корректных цитат (doc+quote валидны). | `eval_drtulu.py` / `results.json.citation_precision`; `draft_scorer.py` для draft JSON. | Измерено только для agentic-QA набора (см. 1.2). |
| Amount Accuracy | Доля денежных сумм в ответе, совпадающих с подтверждённым источником/слотом. | Слот-проверка (`result_slots`/amount claims) + source validity; для agentic-QA — amount-задачи. | n/a как отдельная draft-метрика; amount-задач в наборе 3, но отдельный агрегат по amount не выделен в results.json. |
| Date Accuracy | Доля дат/сроков, совпадающих с источником/слотом. | Аналогично amount (date slots/claims). | n/a. |
| Legal Grounding | Доля правовых выводов/норм с корректной ссылкой на норму/источник и проверяемой редакцией. | `draft_scorer.py` CE2/allowed_norms + legal audit/корпус норм; human review для применения нормы. | n/a. В v7 norm-задачи есть (4 шт.), но продуктовый legal grounding draft не измерялся. |
| Cross-Section Consistency | Согласованность сторон/сумм/дат/выводов между секциями. | `draft_scorer.py` (`score_consistency`, slot compare) для структурированного ответа. | n/a. |

## 4. Честный статус экспериментов (что НЕ проведено)

Не проведено (на дату отчёта):
- Реальный E2E-прогон контура ТЗ (`UI→API→Task Router→DRAFT_PREFLIGHT→LLM Client→Local Model→Section Generation→Validation→Document Builder→Final Result`) не выполнялся.
- Эксперименты Baseline/A/B/C/D/E на одинаковых тестовых делах не проводились.
- Нет прогонов на Ollama/локальной GPU/RTX 3050 в рамках этого аудита; на машине анализа Ollama недоступна (`127.0.0.1:11434` не отвечает, root-cause отчёт).
- Нет n>=3 повторов для draft E2E, нет bootstrap CI по прогонам для draft-конфигураций.
- Нет замеров preflight-метрик (§11.2 Preflight), generation start/completion/truncation на продуктовых кейсах.
- Нет claim-level draft-бенчмарка v2 на целевом наборе 40 кейсов (в `analysis/DRAFT_BENCHMARK_DESIGN.md` это только дизайн; текущий фактический набор — 34 QA + 2 draft smoke).
- Нет human review (юридическая корректность/применимость нормы/качество мотивировки).
- Артефакты этапов 2/7/8 существуют (`docs/DRAFT_PREFLIGHT_FIX_REPORT.md`, `docs/DRAFT_ORCHESTRATOR_REPORT.md`, `docs/DRAFT_LORA_DECISION.md`), но описывают реализацию/решение, а не E2E-бенчмарк конфигураций.

Следствие: любые числа выше в разделе 1 — это существующие offline eval agentic-QA (v5/v6/v7), а не доказательство работоспособности продуктовой draft-генерации.

## 5. План прогона (когда будет доступна локальная модель)

### 5.1. Подготовка (одинаковые условия)

Зафиксировать до запуска:
- `git rev-parse HEAD` (код), sha256 eval-набора и скорера (`eval_drtulu.py` / `draft_scorer.py`), версия промптов.
- Конфигурация `.env`/runtime: `LLM_PROVIDER`, `OLLAMA_ENABLED`, `OLLAMA_MODEL`, `OLLAMA_NUM_CTX`, `DRAFT_MAX_TOKENS`, `DRAFT_MAX_TOKENS_RETRY`, `DRAFT_CONTEXT_CHARS`, embedding provider, флаги preflight/routing.
- Модель и адаптер: base model id, adapter path/revision, способ маршрутизации.
- Машина/режим: CPU/GPU, температура/seed (если поддерживается), дата/время.

Условия сопоставимости (обязательны):
- Один и тот же eval-набор/split и одинаковый состав кейсов для Baseline/A/B/C/D/E.
- Один и тот же скорер и версия скорера; старые результаты не затирать, пересчёт — отдельным файлом.
- Одинаковый лимит шагов/таймауты/бюджеты, кроме параметра, который является предметом эксперимента.
- Сравнивать только прогоны с одинаковым `scorer_version`+`eval_sha256` (или помечать `NOT COMPARABLE` / `rescored`).
- Любая регрессия по safety/gates (unmarked unsupported, invented event/norm, ready-on-missing-data) = reject, даже при росте среднего.

### 5.2. Команды (существующие инструменты)

Статистика/CI по уже сохранённым прогонам (локально, без модели):

```powershell
Set-Location D:\courtdraft-ai-t1079
D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts/kaggle/eval_stats.py artifacts/v5/eval_lora artifacts/v6/eval_v6 artifacts/v7/eval_lora
```

Сравнение candidate vs baseline, когда будет >=2 прогонов на конфигурацию (bootstrap CI delta, seed фиксирован):

```powershell
Set-Location D:\courtdraft-ai-t1079
D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts/kaggle/eval_stats.py `
  artifacts/e2e/A/run1 artifacts/e2e/A/run2 artifacts/e2e/A/run3 `
  --baseline artifacts/e2e/baseline/run1 artifacts/e2e/baseline/run2 artifacts/e2e/baseline/run3 `
  --seed 0 --boot 10000 --alpha 0.05 --out artifacts/e2e/A_vs_baseline.md
```

Draft JSON scorer (для структурированного draft-контракта, когда ответы будут в контракте):

```powershell
Set-Location D:\courtdraft-ai-t1079
D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts/kaggle/draft_scorer.py `
  --eval artifacts/eval_bundle/pilot_drtulu/eval.jsonl `
  --results artifacts/e2e/<config>/run1/results.json `
  --cases artifacts/eval_bundle/pilot/cases `
  --output artifacts/e2e/<config>/run1/draft_score.json `
  --report artifacts/e2e/<config>/run1/draft_score.md
```

Прогон agentic eval (только при доступном Ollama + модели + данных bundle; команда по фактическому интерфейсу `artifacts/eval_bundle/eval/eval_drtulu.py`/kaggle entry):

```powershell
# Шаблон: уточнить аргументы по --help перед запуском.
Set-Location D:\courtdraft-ai-t1079
D:\courtdraft-ai\backend\.venv\Scripts\python.exe artifacts/eval_bundle/eval/eval_drtulu.py --help
```

Продуктовый E2E (после поднятия backend/frontend по `.env` на машине с моделью) фиксировать как трассу `UI/API -> draft job -> sections -> validation -> document`. Конкретная команда запуска сервиса — по проектным скриптам (`scripts/start.ps1` / uvicorn) с реальным `.env`; в этом отчёте не выполнялась.

### 5.3. Число повторов и статистика

- Минимум: `n_runs >= 3` на каждую конфигурацию (Baseline/A/B/C/D/E) на одинаковом наборе.
- Финальный отчёт/Go-NoGo: 5 прогонов (или 3 при дорогом прогоне) + holdout.
- Для каждого прогона сохранять сырой `results.json`/логи/ответы; не усреднять вручную.
- Статистика: `scripts/kaggle/eval_stats.py` — mean/std/min/max, bootstrap 95% CI mean, bootstrap 95% CI delta (paired при одинаковой длине), Wilson CI для бинарных gate-метрик.
- Правило интерпретации (`eval_stats.py` / дизайн): `n_runs < 3` — наблюдение, не вывод; `n_cases < 20` — LOW_POWER, обязателен Wilson CI; улучшение принимается только если CI delta не пересекает 0 в пользу кандидата и нет safety-регрессии.

### 5.4. Матрица прогонов

| Конфигурация | Набор | Повторы | Что сравниваем |
|---|---|---:|---|
| Baseline | фиксированный draft-набор §12 + agentic smoke 34 | >=3 | preflight block rate, generation start, truncation, draft structure, grounding |
| A | тот же | >=3 | дельта к Baseline по preflight/false-block/model invocation |
| B | тот же | >=3 | дельта к A по generation start/completion, refusal-as-QA |
| C | тот же | >=3 | дельта к B по фактическому вызову совместимой модели/адаптера |
| D | тот же | >=3 | дельта к C по truncation/completion/consistency |
| E | тот же + holdout | 3-5 | итоговые gates/метрики; решение о P2/LoRA |

## 6. Критерии приёмки P1, относящиеся к измерениям (§17)

P1 (измеримые пункты):
- [ ] Выполняются end-to-end тесты (полный контур §11, сценарии §12).
- [ ] Получены сравнительные метрики Baseline/A/B/C/D/E на одинаковых тестовых делах (n>=3, CI/разброс зафиксированы).
- [ ] Разделены и измерены отдельно: техническое выполнение, полнота, достоверность, юридическая проверяемость (без одной средней оценки).
- [ ] Для достоверности измеряются/проверяются: сохранение источников утверждений, проверка цитат, разделение Source Integrity и Claim Support.
- [ ] Измерены preflight-метрики: Draft Preflight Accuracy, Eligible Case False Block Rate, Section Block Accuracy, Model Invocation Rate.
- [ ] Измерены метрики генерации: Generation Start Rate, Section Completion Rate, Draft Completion Rate, Output Truncation Rate, Valid Draft Structure Rate.
- [ ] Измерены метрики достоверности: Fact Grounding Precision/Recall, Unsupported Claim Rate, Source Span Validity, Claim Support Accuracy, Citation Accuracy, Amount/Date Accuracy, Legal Grounding, Cross-Section Consistency.
- [ ] Для каждого сценария §12 сохранён диагностический след (промпт, контекст, маршрутизация, ответ модели, причина остановки/усечения, verdict валидаторов, финальная сборка).
- [ ] Сравнение признаётся недействительным при смене скорера/набора/промпта без маркировки `NOT COMPARABLE`.

Текущее состояние этих пунктов: **не выполнены** (измерений E2E нет; есть только offline agentic-QA v5/v6/v7 и дизайн метрик).

## 7. Артефакты этого этапа

- Создан: `docs/DRAFT_GENERATION_BENCHMARK.md`.
- Не создавались и не изменялись: код, тесты, данные, eval-артефакты, git-история.
