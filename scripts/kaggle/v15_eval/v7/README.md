# V7-F draft diagnostics (v7)

Скрипт: `scripts/kaggle/v15_eval/v7/diagnostics_v7.py`  
Sidecar: `scripts/kaggle/v15_eval/v7/fact_map.json`

Назначение: детерминированная диагностика draft-ответов v15 для V7-F (без изменения генерации/модели/промпта). Считает per-fact grounded coverage, citation relevance, amount/process checks. Без LLM, без зависимостей, без сети, только stdlib.

## Что считается

Базовые метрики (переиспользуются из `scripts/kaggle/v15_eval/draft_diagnostics.py`, без изменения правил):
- `strict_coverage` / `key_fact_hits` — лексическое попадание key_fact в answer/citations/facts (как раньше).
- `numbers_recall`, `words_recall` — покрытие чисел/слов.
- `verdict` — `run_error` / `refusal` / `draft_without_citations` / `draft`.
- `run_error` — только по маркеру `generator_error:` в начале `answer_text` (явный рантайм, не тихий отказ).

Новые метрики V7-F:

1. **`citation_relevance_rate`** (`citation_relevant_hits / citation_known_total`).
   Citation считается релевантной только если:
   - `doc_id` непустой;
   - документ не case-info (`00_case_info` / `case_info` / `case-info` / `caseinfo` в нормализованном doc_id);
   - quote непустой, не заголовочный/служебный (порог `MIN_QUOTE_NORM_LEN=25`, короткие заголовки по типовым шаблонам отбрасываются);
   - `expected.gold_docs` задан и `doc_id` совпадает с gold (с учётом нормализации);
   - нормализованный `quote` действительно находится в тексте документа (`doc_id`).
   Статусы: `OK` (все цитаты проверены), `PARTIAL_NO_DATA` (часть цитат проверена, часть — без текста документа), `NO_CITATIONS` (цитат нет), `NO_DATA` (нет gold_docs или ни одну цитату нельзя проверить по тексту документа). Непроверяемые по тексту цитаты не попадают в знаменатель `citation_known_total`.

2. **`grounded_fact_coverage`** (`grounded_fact_hits / grounded_fact_total`).
   Факт считается grounded только если:
   - (a) факт имеет atomic-поддержку в answer-side (только `answer_text` / `answer_json.answer` / `answer_json.facts|items|draft_facts`; цитатные quote в answer-side не подмешиваются): нормализованная подстрока или совпадение числовых/словесных атомов факта;
   - (b) есть citation с `doc_id`, разрешённым fact_map для этого факта;
   - (c) quote этой citation реально находится в тексте исходного документа;
   - (d) quote этой citation подтверждает ключевые атомы факта (числа/слова), а не просто любая цитата из разрешённого документа.
   Статусы факта: `GROUNDED`, `NO_ATOMIC_SUPPORT`, `NO_SUPPORTING_CITATION`, `NO_DATA`.
   Агрегат: `OK`, `PARTIAL_NO_DATA`, `NO_DATA`.

3. **`amount_ok`** — все ожидаемые суммы из `expected.key_facts` найдены в answer/citations (кандидаты ответа по базовой диагностике).
   Парсинг сумм нормализует пробелы/NBSP/узкие пробелы, `,`/`.`, формы `9 918,68` / `9918.68` / `9 918 руб. 68 коп.` в копейки. Даты/фрагменты дат (например 10.02.2024) не считаются суммами.
   **`amount_source_correct`** — есть citation из claim-документа, чья quote содержит ожидаемую сумму и реально находится в тексте документа. Claim-документ определяется по маркерам doc_id (`claim`, `isk`, `iskov`, `исков`, `претенз`, `zayavlenie-o-vzysk`) или, если имя неизвестно, по началу текста документа (сигналы: «исковое заявление», «заявление о взыскании», «прошу взыскать», «прошу суд»).

4. **`process_position_ok`** — в answer-side обнаружена процессуальная позиция из ожидаемых фактов (детерминированные regex: отказ/признание/частичное признание/неявка/мировое соглашение) и есть citation из процессуального документа, чья quote содержит эту позицию и реально находится в документе. Процессуальный документ определяется по маркерам doc_id (`protocol/protokol/протокол`, `vozrazhen/возраж`, `otzyv/отзыв`, `zayavlen/заявлен`, `hodata/ходатай`, `opredelen/определен`, `reshen/решен`, `appeal/apelly/апелл`) или по началу текста документа (протокол/возражение/отзыв/ходатайство/заявление/определение/апелляционная и т.п.).

5. **`run_error`** — считается по правилу baseline (переиспользован из base). Run-error исключается из метрик (`n_measured`), как и в base.

6. **`split`** берётся из eval-record (`split` top-level) и передаётся в строку; сводка `by_split` считает отдельно.

## Что НЕ считается

- Не считается "подтверждённой" цитата из case-info, заголовочная цитата, короткий/служебный quote.
- Нельзя назвать факт grounded: нужен atomic-fact в answer-side + citation с doc_id из fact_map + quote в документе + quote подтверждает атомы факта.
- Близкие/похожие суммы не засчитываются как `amount_ok`.
- `run_error` не считается refusal/no_citations/другой метрикой качества.
- При отсутствии данных для проверки (нет gold_docs, нет fact_map, нет текста документа) выставляется `null`/`NO_DATA`/`PARTIAL_NO_DATA`, а не `false`/`0.0`.

## Sidecar `fact_map.json`

`fact_map.json` строится **только** из eval-записей/expected (`expected.key_facts` + `expected.gold_docs`), без моделей, ответов и без чтения текстов дел через модель/генерацию. Текущий формат (генерируется `build_fact_map`):

```json
{
  "version": 1,
  "source": "eval records: expected.key_facts + expected.gold_docs (no model answers)",
  "cases": [
    {
      "id": "<eval id>",
      "case_id": "<case_id>",
      "split": "eval|val",
      "gold_docs": ["<doc_id>"],
      "facts": {
        "0": {"allowed_doc_ids": ["<doc_id>"]}
      }
    }
  ]
}
```

Правило сопоставления: позиционное (`key_facts[i] -> gold_docs[i]`), как в текущих eval-записях. Если позиционного соответствия нет, в `allowed_doc_ids` попадают все `gold_docs` кейса (консервативно, шире). Это не истина о реальном месте факта.

## Запуск

V7-F — диагностический слой, он не заменяет базовые метрики (см. `docs/evaluation/V15_V7_EXPERIMENT_SPEC.md`, раздел 4.V7-F). Даже хорошие числа/проценты не отменяют ручную проверку: перед решением нужно прочитать 3 кейса глазами.

```bash
python scripts/kaggle/v15_eval/v7/diagnostics_v7.py \
  --details artifacts/kaggle/v15_output_v6/v15/<...>/results_details.jsonl \
  --eval artifacts/eval_bundle/pilot_drtulu/eval.jsonl \
  --fact-map scripts/kaggle/v15_eval/v7/fact_map.json \
  --cases-dir pilot_drtulu/cases \
  --out artifacts/eval_bundle/reports/v7_f_diagnostics/report.json
```

CLI (фактический, см. `build_arg_parser()`):
- `--details` (обяз.) — `results_details.jsonl`
- `--eval` (обяз.) — `eval.jsonl` с expected
- `--fact-map` — sidecar fact_map.json (из eval, не из ответов модели)
- `--cases-dir` — каталог с case JSON для проверки quote-in-doc
- `--out` — путь к JSON-отчёту

Выход: JSON с полями `cases`, `summary`, `by_split`, `meta`.

## Ограничения

- Малое `n` (9 draft, pending_human) — сигнал для диагностики, не статистическое доказательство.
- Проверка quote-in-doc требует текстов документов (`--cases-dir` с case JSON или tool-трассы с текстом). Если текста нет — `NO_DATA`.
- Детерминированная эвристика/нормализация, без семантики/синонимов/LLM (осознанно, для повторяемости).