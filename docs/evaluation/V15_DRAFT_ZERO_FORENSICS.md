# V15: доказательный разбор `draft_coverage=0.0` (прогон v15, 5 вариантов)

Дата разбора: 2026-12-07  
Статус: forensic-документ по локальным артефактам прогона; новых прогонов не выполнялось.  
Ограничение: только факты и цитаты из артефактов. Выводов о качестве системы в целом нет.

## Источники (локальные артефакты)

- `artifacts/kaggle/v15_output/v15/v15_summary.json`
- `artifacts/kaggle/v15_output/v15/v15_<variant>/results_details.jsonl` (5 вариантов: `baseline`, `schema`, `schema_example`, `constrained`, `evidence_pack`)
- `artifacts/eval_bundle/pilot_drtulu/eval.jsonl` (бандл, использованный в прогоне)
- `artifacts/eval_upload/eval_draftfix.jsonl` (пропатченная версия)
- `artifacts/eval_bundle/pilot/cases/lora-case-044.json`, `artifacts/eval_bundle/pilot/cases/lora-case-045.json`
- `artifacts/eval_bundle/eval/metrics_v15.py`
- `scripts/kaggle/v15_eval/draft_diagnostics.py`
- Контекст: `docs/evaluation/V15_STRUCTURED_OUTPUT_FIX_REPORT.md`

Диагностика запускалась скриптом `scripts/kaggle/v15_eval/draft_diagnostics.py` через `D:\courtdraft-ai\backend\.venv\Scripts\python.exe` для каждого варианта (`--details .../results_details.jsonl --eval artifacts/eval_bundle/pilot_drtulu/eval.jsonl`).

## 1. Что зафиксировано в summary

`artifacts/kaggle/v15_output/v15/v15_summary.json` (все варианты, `drtulu_lora`, `n=34`):

| Вариант | draft_coverage | fact_recall | citation_precision (ok/total) | hallucination_avg | refusal_on_negative | format: json_parse_rate | format: schema_valid_rate |
|---|---:|---:|---:|---:|---:|---:|---:|
| baseline | 0.0 | 0.3269230769230769 | 0.5263157894736842 (10/19) | 0.8529411764705882 | 1.0 | 0.9705882352941176 | 0.9411764705882353 |
| schema | 0.0 | 0.36538461538461536 | 0.6818181818181818 (15/22) | 0.7058823529411765 | 0.8333333333333334 | 1.0 | 1.0 |
| schema_example | 0.0 | 0.40384615384615385 | 0.7272727272727273 (16/22) | 0.5 | 1.0 | 0.9411764705882353 | 0.9411764705882353 |
| constrained | 0.0 | 0.4423076923076923 | 0.9444444444444444 (17/18) | 0.4117647058823529 | 1.0 | 1.0 | 1.0 |
| evidence_pack | 0.0 | 0.40384615384615385 | 0.6190476190476191 (13/21) | 0.7352941176470589 | 1.0 | 0.9411764705882353 | 0.9411764705882353 |

Во всех вариантах: `v15_content.draft_coverage = 0.0`, `v15_draft_coverage_positive_is_not_enough = false`.

## 2. Draft-кейсы в eval (2 записи)

`artifacts/eval_bundle/pilot_drtulu/eval.jsonl`, записи с `"task": "draft"` (строки 29 и 34 по порядку в файле):

| id | case_id | key_facts (expected) | gold_docs (expected) |
|---|---|---|---|
| `lora-case-044-draft-06` | `lora-case-044` | 2 факта | `lora-case-044-01_claim`, `lora-case-044-05_protocol` |
| `lora-case-045-draft-06` | `lora-case-045` | 2 факта | `lora-case-045-01_claim`, `lora-case-045-01_claim` |

Ожидаемые key_facts (дословно из `expected.key_facts`):

**lora-case-044-draft-06**
1. `"Просят взыскать с ответчика ФИО задолженность по страховым взносам на обязательное пенсионное и  медицинское  страхование, пени, начисленные на недоимку  по страховым взносам в Пенсионный фонд РФ, в общей сумме 9 918 руб. 68 коп., а также расходы по оплате госпошлины в сумме 400 руб."`
2. `"Просит отказ от исковых требований принять в отсутствие представителя истца."`

**lora-case-045-draft-06**
1. `"Организация  обратилось с иском к ФИО о взыскании  суммы задолженности за полученный газ 11 812 руб. 23 коп., пени 1 052 руб.44 коп. Свои требования мотивировало тем, что через присоединенные сети ответчику, зарегистрированному по адресу: р.п. ***, ул. *** д.** кв. ***, был поставлен природный газ."`
2. `"Просит суд взыскать со ФИО сумму задолженности, пени и государственную пошлину."`

## 3. Где key_facts лежат в документах дела

### lora-case-044 (`artifacts/eval_bundle/pilot/cases/lora-case-044.json`)

- `lora-case-044-01_claim` (`01_claim.txt`, role `claim`): содержит исковое заявление. В тексте присутствует фраза: `"Просят взыскать с ответчика ФИО задолженность по страховым взносам на обязательное пенсионное и  медицинское  страхование, пени, начисленные на недоимку  по страховым взносам в Пенсионный фонд РФ, в общей сумме 9 918 руб. 68 коп., а также расходы по оплате госпошлины в сумме 400 руб."` (конец документа `01_claim.txt`).
- `lora-case-044-05_protocol` (`05_protocol.txt`, role `protocol`): содержит ход заседания. В тексте присутствует фраза: `"Просит отказ от исковых требований принять в отсутствие представителя истца."` (конец абзаца заявления представителя истца).

Оба key_fact совпадают с фрагментами этих документов (и совпадают с gold-цитатами в эталонном ответе eval-записи).

### lora-case-045 (`artifacts/eval_bundle/pilot/cases/lora-case-045.json`)

- `lora-case-045-01_claim` (`01_claim.txt`, role `claim`): содержит `"Организация  обратилось с иском к ФИО о взыскании  суммы задолженности за полученный газ 11 812 руб. 23 коп., пени 1 052 руб.44 коп. Свои требования мотивировало тем, что через присоединенные сети ответчику, зарегистрированному по адресу: р.п. ***, ул. *** д.** кв. ***, был поставлен природный газ."` и `"Просит суд взыскать со ФИО сумму задолженности, пени и государственную пошлину."`
- `lora-case-045-05_protocol` (`05_protocol.txt`, role `protocol`): ход заседания (явка/извещение), не содержит этих двух key_facts.

Примечание (факт из данных): в `expected.gold_docs` для 045 указаны `["lora-case-045-01_claim", "lora-case-045-01_claim"]` (один и тот же doc_id дважды); оба key_fact текстуально находятся в `01_claim.txt`.

## 4. Был ли патч промптов в прогоне

Сравнение draft-записей `artifacts/eval_bundle/pilot_drtulu/eval.jsonl` и `artifacts/eval_upload/eval_draftfix.jsonl` (те же id: `lora-case-044-draft-06`, `lora-case-045-draft-06`).

### System prompt

- **Бандл (eval_bundle/pilot_drtulu/eval.jsonl):** system заканчивается на `"Если источника нет — \`needs_review: true\` и \`gaps\`."` (без дополнительных инструкций о проекте решения).
- **eval_draftfix.jsonl:** к system добавлено: `"Ты готовишь ПРОЕКТ судебного решения. Это не проверка утверждения. Всегда выдавай доступную часть проекта; при нехватке данных — раздел с needs_review=true и gaps, но не отказывайся целиком. Каждый факт — с цитатой и источником."`

### User prompt

- **Бандл:** `"Дело: lora-case-04X\nВопрос: Подготовь установительную часть проекта решения по материалам дела. Каждый факт — с точной цитатой и источником.\nРаботай только с материалами этого дела. Верни один JSON."`
- **eval_draftfix.jsonl:** добавлена строка `"Верни частичный проект даже при неполных материалах. Не отвечай \"не найдено подтверждения для утверждения\"."`

### Совпадение с «исходной/QA-рамкой»

В бандле draft-записи сохранены в QA-рамке (`"Вопрос: Подготовь..."`, без маркеров draft-патча). Маркеров `"Ты готовишь ПРОЕКТ судебного решения..."` и `"Верни частичный проект..."` в draft-записях бандла нет; в `eval_draftfix.jsonl` они есть. Это означает, что прогон v15 шёл по бандлу без draft-патча промптов (патч присутствует в отдельном `eval_draftfix.jsonl`, но не в `eval_bundle/pilot_drtulu/eval.jsonl`).

Подтверждение из контекста отчёта: `docs/evaluation/V15_STRUCTURED_OUTPUT_FIX_REPORT.md` (раздел 9) фиксирует: «готовый патч draft-промптов (`scripts/kaggle/patch_draft_prompts.py`) **не попадал в Kaggle-бандл**. `eval.jsonl` в прогоне содержал исходные QA-промпты...».

## 5. Результаты по вариантам и кейсам (draft_diagnostics + raw)

Определения из `scripts/kaggle/v15_eval/draft_diagnostics.py` (факты кода):
- `verdict == "refusal"` если нормализованный `answer_text` содержит один из маркеров: `"не найдено подтверждения"`, `"недостаточно данных"`, `"нет данных"`, `"нельзя подтвердить"`, `"не представлено"`, `"отсутствуют сведения"`.
- иначе `draft_without_citations` если цитат/quotes нет, иначе `draft`.
- `strict_coverage` = доля key_facts, чья нормализованная строка целиком входит в нормализованный кандидат (answer/answer_json.answer/citations quote/facts items).
- `numbers_recall` / `words_recall` = доля совпавших числовых атомов / слов длиной >=6 (после нормализации) из key_facts в тексте кандидатов.

### Сводная таблица (5 вариантов × 2 кейса)

| Вариант | Case ID | verdict | citations (count) | citation_quotes | strict_coverage | numbers_recall | words_recall | answer_chars | первые 200 символов `answer_text` |
|---|---|---|---:|---:|---:|---:|---:|---:|---|
| baseline | lora-case-044-draft-06 | refusal | 0 | 0 | 0.0 | 0.0 | 0.0 | 171 | `В материалах дела не найдено подтверждения для вопроса: «Подготовь установительную часть проекта решения по материалам дела. Каждый факт — с точной цитатой и источником.».` |
| baseline | lora-case-045-draft-06 | refusal | 0 | 0 | 0.0 | 0.0 | 0.0 | 171 | `В материалах дела не найдено подтверждения для вопроса: «Подготовь установительную часть проекта решения по материалам дела. Каждый факт — с точной цитатой и источником.».` |
| schema | lora-case-044-draft-06 | draft_without_citations | 0 | 0 | 0.0 | 0.0 | 0.0 | 76 | `Установительную часть проекта решения подготовить на основе материалов дела.` |
| schema | lora-case-045-draft-06 | draft | 1 | 1 | 0.0 | 0.0 | 0.0 | 78 | `Установительная часть проекта решения: «СВЕДЕНИЯ О ДЕЛЕ (по материалам дела)».` |
| schema_example | lora-case-044-draft-06 | draft_without_citations | 0 | 0 | 0.0 | 0.0 | 0.0 | 69 | `По материалам дела подтверждается только факт, найденный в документе.` |
| schema_example | lora-case-045-draft-06 | draft_without_citations | 0 | 0 | 0.0 | 0.0 | 0.0 | 69 | `По материалам дела подтверждается только факт, найденный в документе.` |
| constrained | lora-case-044-draft-06 | draft_without_citations | 0 | 0 | 0.0 | 0.0 | 0.0 | 69 | `По материалам дела подтверждается только факт, найденный в документе.` |
| constrained | lora-case-045-draft-06 | draft_without_citations | 0 | 0 | 0.0 | 0.0 | 0.0 | 69 | `По материалам дела подтверждается только факт, найденный в документе.` |
| evidence_pack | lora-case-044-draft-06 | draft | 1 | 1 | 0.0 | 0.0 | 0.045454545454545456 | 128 | `Установительную часть проекта решения подготовить на основе: 1) истца требует; 2) ответчика не согласен; 3) протокол 2024-01-15.` |
| evidence_pack | lora-case-045-draft-06 | draft_without_citations | 0 | 0 | 0.0 | 0.0 | 0.0 | 119 | `Установительную часть проекта решения подготовить на основе: 1) исторический контекст; 2) протокол судебного заседания.` |

Примечание: `answer_chars` и тексты — из `results_details.jsonl` каждого варианта (поля `answer_text`); метрики/вердикт — из `draft_diagnostics.py`.

### Наблюдаемые факты по raw-ответам (из `results_details.jsonl`)

- **baseline (оба кейса):** `parse_status=valid_json`, `finish_reason=eos`, `citations=[]`, `answer_json=null`. В raw ответе (хвост): `"needs_review":true,"gaps":["в материалах дела не найдено: подготовь установительную часть проекта решения по материалам дела"]`. Текст ответа — отказ с маркером `не найдено подтверждения`.
- **schema:** 044 — `citations=[]`, `needs_review=true`, gaps `["Не найдено подтверждение в материалах дела."]`; 045 — одна цитата `doc_id=lora-case-045-00_case_info`, quote `"СВЕДЕНИЯ О ДЕЛЕ\n(по материалам дела)"`, при этом `needs_review=true`, gap `"Не найдено подтверждение в материалах дела."`. Ни в answer, ни в quote нет текста key_facts.
- **schema_example (оба):** идентичный answer_text `"По материалам дела подтверждается только факт, найденный в документе."`, `citations=[]`, `needs_review=true`. Текст совпадает с few-shot примером, зафиксированным в `V15_STRUCTURED_OUTPUT_FIX_REPORT.md` (§9: «дословно текст few-shot примера...»).
- **constrained (оба):** идентичный тому же тексту few-shot примера, `citations=[]`, `needs_review=true`.
- **evidence_pack 044:** answer перечисляет `"1) истца требует; 2) ответчика не согласен; 3) протокол 2024-01-15"`. Цитата: `doc_id=lora-case-044-01_claim`, quote `"1. истца требует: 1000000 рублей; 2. ответчика не согласен: 500000 рублей; 3. протокол 2024-01-15: 1000000 рублей."`. В исходном `01_claim.txt` (case 044) нет строк/сумм `"1000000 рублей"`, `"500000 рублей"`, `"2024-01-15"`; фактические суммы в документе — `"9 819 руб. 65 коп."`, `"9 918 руб. 68 коп."`, `"400 руб."` (см. case JSON). Это расходится с содержимым документа-источника.
- **evidence_pack 045:** `citations=[]`, answer `"Установительную часть проекта решения подготовить на основе: 1) исторический контекст; 2) протокол судебного заседания."` — не содержит фактов/чисел из key_facts.

## 6. Почему строгая метрика не увидит пересказ

Источник: `artifacts/eval_bundle/eval/metrics_v15.py`.

### `_score_draft_atomic` (строки 560–598)

```python
def _score_draft_atomic(
    example: Mapping[str, Any],
    answer_text: str,
    answer_json: dict[str, Any] | None,
) -> float | None:
    """Coverage for draft: key_facts in answer, citations.quote, or facts/items.
    Mirrors the active (last) definition in eval_drtulu.py.
    """
    if _as_text(example.get("task")) != "draft":
        return None
    expected = _as_dict(example.get("expected")) or {}
    key_facts = expected.get("key_facts") or []
    ...
    candidates: list[str] = [answer_text]
    if isinstance(answer_json, dict):
        for key in ("facts", "items", "draft_facts"):
            raw_items = answer_json.get(key)
            ...
                        candidates.append(value)  # quote/fact/text
    candidates.extend(_citation_quote(citation) for citation in _get_citations({}, answer_json))

    hits = 0
    for fact in facts:
        if any(_contains_norm(candidate, fact) for candidate in candidates):
            hits += 1
    return hits / len(facts)
```

Факт для метрики: key_fact засчитывается только если нормализованный текст всего key_fact является подстрокой нормализованного кандидата (`answer_text`, или `quote/fact/text` из `answer_json.facts/items/draft_facts`, или `quote` цитаты).

### `_contains_norm` и `_normalize_text` (строки 415–426)

```python
def _normalize_text(text: str) -> str:
    lowered = (text or "").lower().replace("ё", "е")
    lowered = re.sub(r"\s+", " ", lowered)
    lowered = re.sub(r"[^0-9a-zа-я ]", " ", lowered, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", lowered).strip()


def _contains_norm(haystack: str, needle: str) -> bool:
    normalized_needle = _normalize_text(needle)
    if not normalized_needle:
        return False
    return normalized_needle in _normalize_text(haystack)
```

Следствие из кода: метрика требует **дословного (после нормализации пробелов/регистра/пунктуации) вхождения всей строки key_fact**. Пересказ, перестановка слов, сокращение или разбивка факта на части не дают совпадения, даже если смысл сохранён. `draft_diagnostics.py` считает ту же строгую проверку (`fact_coverage`) и дополнительно атомарное покрытие чисел/слов (`atomic_coverage`); в этом прогоне атомарное покрытие также 0.0 для всех случаев, кроме `evidence_pack` / `lora-case-044-draft-06` (`words_recall = 0.045454545454545456`, `numbers_recall = 0.0`).

## 7. Что это доказывает и что не доказывает

### Доказывает (фактами артефактов)

- В `v15_summary.json` у всех 5 вариантов `draft_coverage` равен `0.0` (и `v15_content.draft_coverage == 0.0`, `v15_draft_coverage_positive_is_not_enough == false`).
- В бандле `artifacts/eval_bundle/pilot_drtulu/eval.jsonl` draft-записи (044/045) не содержат маркеров draft-патча, присутствующих в `artifacts/eval_upload/eval_draftfix.jsonl` (добавленные строки в system и user). Следовательно, прогон шёл на бандле без этих маркеров.
- По `results_details.jsonl` и `draft_diagnostics.py`: baseline — 2/2 `refusal` (маркер «не найдено подтверждения», citations=0). schema — 1 `draft_without_citations`, 1 `draft` с одной цитатой на `00_case_info` (не gold doc и не key_fact). schema_example и constrained — 2/2 `draft_without_citations` с одинаковым текстом-заглушкой few-shot. evidence_pack — 1 `draft` с цитатой, содержащей числа/дату, отсутствующие в `lora-case-044-01_claim.txt`, и 1 `draft_without_citations`.
- Строгая метрика `draft_coverage` (`_score_draft_atomic`) засчитывает только полное нормализованное вхождение key_fact в answer/quote/facts-items; поэтому она не засчитывает пересказ.
- Для всех 10 наблюдений (5 вариантов × 2 кейса) `strict_coverage = 0.0`, `key_fact_hits = 0`.

### Не доказывает

- Не доказывает, что причина нуля одна и та же для всех вариантов: наблюдаемые режимы ответов различаются (refusal / пустой шаблон / копия few-shot / выдуманная цитата).
- Не доказывает, что модель не видела документы дела: в raw есть tool-loop и цитата на `lora-case-045-00_case_info` (schema) / `lora-case-044-01_claim` (evidence_pack); но наличие обращения не эквивалентно корректному покрытию key_facts.
- Не доказывает качество системы в целом и не переносится на другие задачи/кейсы: выборка draft в этом прогоне — 2 кейса (`n` draft = 2), знаменатели малые.
- Не доказывает эффект патча промптов (`eval_draftfix.jsonl`) на метрики: патч в анализируемом прогоне не применялся (по данным сравнения бандла и draftfix).
- Не доказывает наличие/отсутствие галлюцинаций вне проверенных полей: зафиксирован только факт расхождения цитаты evidence_pack/044 с текстом `01_claim.txt` по конкретным числам/дате; полного аудита всех ответов здесь нет.
