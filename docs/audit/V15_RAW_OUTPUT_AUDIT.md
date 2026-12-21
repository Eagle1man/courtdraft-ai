# Аудит сырых выводов v15 (v5, raw output / draft-contract)

Дата проверки: 2026-12-09 (пересчёт выполнен по локальным артефактам v5).
Область: только артефакты прогона v15 (без git/web).
Цель: восстановить повреждённый отчёт и подтвердить факты по сырым данным `results_details.jsonl`, `v15_summary.json`, `postrun.json`/`postrun.md`.

## 0. Источники (проверенные)

- Сводка: `artifacts/kaggle/v15_output_v5/v15/v15_summary.json` (`assembled_from: results.json`).
- Пост-прогон: `artifacts/kaggle/v15_output_v5/postrun.json`, `artifacts/kaggle/v15_output_v5/postrun.md` (находятся в корне `v15_output_v5/`, а не в `v15/`).
- Сырые детали по вариантам (5 файлов, по 41 строке JSONL каждый):
  - `artifacts/kaggle/v15_output_v5/v15/v15_baseline/results_details.jsonl`
  - `artifacts/kaggle/v15_output_v5/v15/v15_schema/results_details.jsonl`
  - `artifacts/kaggle/v15_output_v5/v15/v15_schema_example/results_details.jsonl`
  - `artifacts/kaggle/v15_output_v5/v15/v15_constrained/results_details.jsonl`
  - `artifacts/kaggle/v15_output_v5/v15/v15_evidence_pack/results_details.jsonl`
- Пересчёт выполнен Python-скриптом по `results_details.jsonl` (подсчёт записей, `parse_status`, пустые/непустые ответы, длины, цитаты, дубли id, признаки OOM/CUDA). Для метрик качества использованы значения из `v15_summary.json`/`postrun.json` (агрегаторы прогона).

## 1. Важное несоответствие скелета

Повреждённый (до восстановления) скелет документа описывал сравнение v6/v7/v14 на 34 примерах (`pilot_drtulu/eval.jsonl`, 2 draft-кейса) и ссылался на `artifacts/v7/...`, `artifacts/v6/...`. При этом задача требовала проверить v5. Фактические данные v5 содержат **5 вариантов** (`baseline`, `schema`, `schema_example`, `constrained`, `evidence_pack`), **41 пример на вариант**, **9 draft-кейсов** на вариант, те же 41 id во всех вариантах (порядок и состав совпадают, дублей нет). Числа и выводы ниже основаны на v5; старые числа v6/v7/v14 в этот документ не переносились.

## 2. Сводная таблица по вариантам (v15_summary.json)

| Вариант | N | Fact recall | Draft coverage | Link accuracy | Citation precision | Halluc. avg | Refusal on negative | JSON parse rate | Schema valid rate | Wrapper |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| baseline | 41 | 32.69% (n=26) | 11.11% | 33.33% (n=3) | 66.67% (18/27) | 0.7561 | 100.00% (n=6) | 92.68% | 90.24% | 100.00% |
| schema | 41 | 36.54% (n=26) | 16.67% | 66.67% (n=3) | 76.47% (26/34) | 0.7317 | 83.33% (n=6) | 97.56% | 97.56% | 100.00% |
| schema_example | 41 | 40.38% (n=26) | 5.56% | 66.67% (n=3) | 72.41% (21/29) | 0.3659 | 100.00% (n=6) | 92.68% | 92.68% | 100.00% |
| constrained | 41 | 36.54% (n=26) | 11.11% | 66.67% (n=3) | 74.07% (20/27) | 0.5366 | 83.33% (n=6) | 100.00% | 100.00% | 100.00% |
| evidence_pack | 41 | 40.38% (n=26) | 11.11% | 66.67% (n=3) | 77.78% (21/27) | 0.3902 | 83.33% (n=6) | 97.56% | 97.56% | 100.00% |

Примечания к таблице:
- `draft_coverage` во всех вариантах низкий (5.56%–16.67%), лучший — `schema`.
- `link_accuracy` у `baseline` ниже остальных (33.33% против 66.67%).
- `schema_example` дал самый низкий `draft_coverage` (5.56%) при хорошем `fact_recall`/низкой галлюцинации.
- `constrained` — единственный вариант с `json_parse_rate`/`schema_valid_rate` = 100% в summary, но с `generator_error` на одном draft-кейсе (см. аномалии).

## 3. Проверка сырых `results_details.jsonl` (пересчёт)

| Вариант | Записей | Дубли id | valid_json | invalid_json | no_answer | generator_error | Пустой `answer_text` | Длина ответа (min/avg/max) | Цитаты (min/avg/max, нулевых) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| baseline | 41 | 0 | 35 | 3 | 3 | 0 | 0 | 12 / 218.7 / 1464 | 0 / 0.659 / 5, нулевых 18 |
| schema | 41 | 0 | 40 | 1 | 0 | 0 | 0 | 5 / 140.7 / 575 | 0 / 0.829 / 6, нулевых 16 |
| schema_example | 41 | 0 | 37 | 3 | 0 | 1 | 0 | 5 / 186.9 / 2043 | 0 / 0.707 / 3, нулевых 16 |
| constrained | 41 | 0 | 39 | 0 | 1 | 1 | 0 | 5 / 94.6 / 595 | 0 / 0.659 / 2, нулевых 17 |
| evidence_pack | 41 | 0 | 40 | 1 | 0 | 0 | 0 | 5 / 133.3 / 647 | 0 / 0.659 / 1, нулевых 14 |

Проверки целостности:
- Во всех 5 вариантах по 41 записи.
- Набор и порядок id одинаковы во всех вариантах.
- Дублирующихся id нет.
- Полностью пустых `answer_text` (длина 0) нет ни в одном варианте.
- Признаков OOM/CUDA в поле `error` не найдено (`error` у проблемных записей = `null`).

## 4. Аномалии и проблемные кейсы

### 4.1 OOM / generator_error (подтверждено по `answer_text`)

OOM виден не в поле `error`, а в тексте `answer_text` и в `parse_status=generator_error`:

| Вариант | id | parse_status | Признак |
|---|---|---|---|
| schema_example | `gold-case-2-101-2025-draft-01` | `generator_error` | `answer_text` начинается с `generator_error:CUDA out of memory...` (Tried to allocate 4.87 GiB, GPU total 14.56 GiB). |
| constrained | `gold-case-2-101-2025-draft-01` | `generator_error` | `answer_text` начинается с `generator_error:CUDA out of memory...` (Tried to allocate 1.03 GiB, GPU total 14.56 GiB). |

Это тот же draft-кейс в двух вариантах; в baseline/schema/evidence_pack этот кейс не generator_error (но в baseline он `no_answer`).

### 4.2 invalid_json

| Вариант | id | Комментарий по сырому ответу |
|---|---|---|
| baseline | `gold-case-2-101-2025-link-07` | Длинный ответ (1206 символов), похож на JSON/текст с обрезкой/повреждением структуры; citations=0. |
| baseline | `lora-case-044-draft-06` | `answer_text` = `{...json...}` (12 символов), фактически заглушка вместо JSON. |
| baseline | `lora-case-045-draft-06` | Длинный ответ (1464 символа), похож на обрезанный/невалидный JSON; citations=0. |
| schema | `lora-case-035-draft-01` | Ответ похож на JSON-объект, но parse_status=`invalid_json` (538 символов). |
| schema_example | `gold-case-2-101-2025-norm-05` | Длинный ответ (2043 символа), parse_status=`invalid_json`. |
| schema_example | `lora-case-038-norm-01` | Ответ похож на JSON-объект, parse_status=`invalid_json` (476 символов). |
| schema_example | `lora-case-039-draft-01` | Ответ похож на JSON-объект, parse_status=`invalid_json` (342 символа). |
| evidence_pack | `lora-case-038-norm-01` | Ответ похож на JSON-объект, parse_status=`invalid_json` (602 символа). |

### 4.3 no_answer (не пустая строка, но отказ/отсутствие полезного ответа)

| Вариант | id | answer_text (фактический) | needs_review |
|---|---|---|---|
| baseline | `gold-case-2-101-2025-draft-01` | `Не удалось получить осмысленный ответ в рамках шага.` (51 символ) | true |
| baseline | `lora-case-033-draft-01` | `Не удалось получить осмысленный ответ в рамках шага.` (51 символ) | true |
| baseline | `lora-case-038-draft-01` | `Не удалось получить осмысленный ответ в рамках шага.` (51 символ) | true |
| constrained | `lora-case-033-draft-01` | `Не удалось получить осмысленный ответ в рамках шага.` (51 символ) | true |

Важно: формально `answer_text` не пустой, поэтому метрика "пустые ответы" = 0; но по смыслу это `no_answer`/неуспешная генерация.

### 4.4 Draft-кейсы (9 штук на вариант)

| Вариант | draft valid_json | draft invalid_json | draft no_answer | draft generator_error | draft с citations=0 |
|---|---:|---:|---:|---:|---:|
| baseline | 4 | 2 | 3 | 0 | 5 |
| schema | 8 | 1 | 0 | 0 | 1 |
| schema_example | 7 | 1 | 0 | 1 | 2 |
| constrained | 7 | 0 | 1 | 1 | 2 |
| evidence_pack | 9 | 0 | 0 | 0 | 1 |

Проблемные draft-кейсы по вариантам (не `valid_json` или без цитат): baseline имеет 5 draft-кейсов без цитат/без валидного ответа; schema улучшает parse, но `lora-case-035-draft-01` остаётся `invalid_json`; schema_example и constrained ломаются OOM на `gold-case-2-101-2025-draft-01`; evidence_pack даёт 9/9 `valid_json`, но у `lora-case-033-draft-01` citations=0 и `needs_review=true`.

## 5. Несоответствия между summary/postrun/raw

1. **Расположение postrun**: в задаче упомянуты `postrun.json/md` рядом с v15; фактически они лежат в `artifacts/kaggle/v15_output_v5/postrun.json` и `postrun.md` (в `v15/` файлов postrun нет).
2. **Смысл parse-метрик в summary**: `json_parse_rate`/`answer_json_rate` в summary не равны доле `valid_json` по сырому `parse_status`.
   - baseline: raw `valid_json` = 35/41 (85.37%), но summary `json_parse_rate` = 92.68% (38/41) — совпадает с `valid_json + no_answer`.
   - schema_example: raw `valid_json` = 37/41 (90.24%), summary `json_parse_rate` = 92.68% (38/41) — `generator_error` не учтён как parse-fail.
   - constrained: raw `valid_json` = 39/41 (95.12%), summary `json_parse_rate` = 100.00% (41/41) — ни `no_answer`, ни `generator_error` не уменьшили parse rate.
   Это нужно учитывать при интерпретации: summary маскирует часть runtime/ответных сбоев.
3. **`v15_format_ok` в summary vs verdict в postrun**:
   - summary: `baseline.format_ok=false`, `schema.format_ok=false`, `schema_example.format_ok=false`, `constrained.format_ok=true`, `evidence_pack.format_ok=false`.
   - postrun verdict: `baseline=FAIL`, `schema=PASS`, `schema_example=FAIL`, `constrained=FAIL`, `evidence_pack=PASS`.
   Расхождение объясняется разными правилами: postrun учитывает draft/run-error/coverage/citation правила, а summary `format_ok` ориентирован на форматные пороги.
4. **OOM не отражён в `error`**: у записей с `generator_error` поле `error=null`, `run_error=null`, но `answer_text` содержит `CUDA out of memory...`. Мониторинг только по `error/run_error` пропустит этот сбой.
5. **`no_answer` не пустой**: текст-заглушка присутствует, поэтому "пустые ответы" по пустой строке дают 0, но фактически ответ бесполезен.

## 6. Выводы

- Данные v5 согласованы по составу: 5 вариантов, 41 запись в каждом, одинаковые id, дублей нет.
- Полностью пустых `answer_text` нет, но есть 4 смыслово пустых `no_answer` (baseline 3, constrained 1) и 2 `generator_error` с OOM в тексте.
- Главные технические аномалии v5: OOM на `gold-case-2-101-2025-draft-01` (`schema_example`, `constrained`), `invalid_json` (8 случаев суммарно по всем вариантам), заглушка `{...json...}` (baseline, `lora-case-044-draft-06`).
- По качеству draft лучший компромисс в этом прогоне у `schema` (draft_coverage 16.67%, 8/9 draft valid_json, нет OOM/no_answer), но refusal_on_negative ниже 100% (83.33%).
- `constrained` идеален по format parse/schema в summary, но содержит OOM и no_answer; `evidence_pack` имеет хороший citation precision/hallucination, но draft_coverage не выше 11.11%.
- Итог postrun acceptance: PASS только `schema` и `evidence_pack`; FAIL — `baseline`, `schema_example`, `constrained`.

## 7. Оговорки

- Это один прогон (v5) на одном наборе артефактов; выводы не являются статистически устойчивыми.
- Данные синтетические/оценочные (eval-набор), не реальные судебные дела.
- `pending_human`: требуется ручная проверка содержательной корректности draft-ответов, цитат и юридической применимости; автоматические метрики не подтверждают юридическую верность.
- Восстановление выполнено по локальным raw/summary/postrun файлам v5; исходный повреждённый скелет относился к другому набору (v6/v7/v14) и был заменён фактическим отчётом по v5.
- Отчёт фиксирует наблюдаемые артефакты; причины OOM/invalid_json на уровне кода модели/рантайма здесь не доказываются, только локализуются по кейсам.
