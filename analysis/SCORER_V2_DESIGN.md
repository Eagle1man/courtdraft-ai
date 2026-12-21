# SCORER_V2_DESIGN — аудит и пересчёт v7/v5 (офлайн)

Дата: 2026-06-04.  
База (read-only): `artifacts/eval_bundle/eval/eval_drtulu.py`, `artifacts/eval_bundle/pilot_drtulu/eval.jsonl`, `artifacts/v7/eval_lora/results.json`, `artifacts/v5/eval_lora/results.json`, `analysis/EVAL_V5_SCORER_AUDIT.md`, `analysis/HALLUCINATION_CASES_V7.md`.  
Пересчёт: временный скрипт `artifacts/tmp/scorer_v2/recalc2.py` (Python `D:\courtdraft-ai\backend\.venv\Scripts\python.exe`), без сети, без изменения кода/данных.  
Сопоставление по `id` 34/34 между eval.jsonl и обоими results.json.

## 0. Что означает «старый» в таблице

- **Stored** — значения из `results.json` (как записано при прогоне).
- **Old (recalc)** — реплика текущей логики `eval_drtulu.py` на сохранённых `answer_text/citations/needs_review/answer_parse_error` из details. Для fact_recall/citation_precision/hallucination total совпадает со stored (v7: 0.5192 / 0.8824 15/17 / 16; v5: 0.2885 / 0.5263 10/19 / 26).
- **New** — предложенный скорер v2 (см. разделы 1–3), тот же вход.
- Расхождение stored vs old(recalc): `refusal_on_negative` v7 stored = 0/6, но current-formula old(recalc) = 6/6 (раздел 4). Это артефакт версии скорера/кодировки маркеров, не качества модели.

## 1. fact_recall (26 вопросов, task != draft/negative/ambiguous)

### 1.1 Текущая логика (eval_drtulu.py:196-233)

```python
# key_facts / answer_contains: hit если normalize(fact) substring of normalize(answer)
# или substring of normalize(citation.quote). recall = hits/len(key_facts)
# если key_facts нет: gold_quote — 1.0 если в answer или в citation.quote, иначе 0.0
```

Свойства: бинарный per-fact substring после `normalize_text` (lower, ё→е, выкинуть пунктуацию, схлопнуть пробелы). Чувствителен к переформулировке; нечувствителен к регистру/знакам.

### 1.2 Вариант v2: strict + anchor fallback

Идея: сначала strict (как сейчас), иначе засчитать факт, если **все значимые числа факта** присутствуют в answer+citation_quotes И **overlap значимых токенов >= 0.5** (или >=0.7 при отсутствии чисел). Для `gold_quote` — порог overlap 0.6.

```python
def anchor_nums(text):  # числа с >=2 цифрами, нормализованные до digits
    return {digits(m) for m in NUMBER_RE.finditer(text) if len(digits(m))>=2}

def anchor_tokens(text):  # токены len>3, не цифры
    return {t for t in norm(text).split() if len(t)>3 and not t.isdigit()}

def fact_hit_v2(fact, answer, cites):
    hay = answer + " " + " ".join(quote(c) for c in cites)
    if contains(answer,fact) or any(contains(quote(c),fact) for c in cites):
        return True  # strict
    fn, an = anchor_nums(fact), anchor_nums(hay)
    num_ok = (fn <= an) if fn else True
    ft, at = anchor_tokens(fact), anchor_tokens(hay)
    overlap = (len(ft & at) / len(ft)) if ft else 0.0
    return num_ok and overlap >= 0.5 and (bool(fn) or overlap >= 0.7)
```

### 1.3 Пересчёт (26 вопросов)

| Arm | fact_recall old | fact_recall new | changed |
|---|---:|---:|---:|
| v7 LoRA | 0.5192 (13.5/26 экв.) | 0.5192 | 0 |
| v5 LoRA | 0.2885 (7.5/26 экв.) | 0.2885 | 0 |

**Где метрика, где реальная ошибка (по кейсам):**
- `gold-case-2-101-2025-fact-04` (v7, recall=0.0, citation 1/1 валидна, needs_review=false): expected `answer_contains=["10 02 2024 между Иван4"]`, а ответ модели приводит **другой факт из того же документа** (сумма 100 000, дата 01.08.2024), без даты договора 10.02.2024 и имени. Это **реальный miss по expected**, не ложный промах метрики. Anchor правильно не засчитывает.
- `gold-case-2-101-2025-link-07/08/09` (v7, recall=0.0): expected `answer_contains=["LINK_CONFIRMED"/"LINK_SEPARATE"]`. Ответы не содержат метку (link-07: свободный текст; link-08: `false`; link-09: parse error сырого JSON). **Реальный miss формата/контракта**, метрика корректна.
- v5 массовые 0.0 в fact/amount (lora-case-041/042/043/045-fact-*): модель вернула мусорный/нерелевантный ответ или `needs_review`-абстейн без факта. **Реальная ошибка модели**, не метрики.

**Вывод по fact_recall:** на этих 26 вопросах v7/v5 якорный fallback не меняет счёт. Основные потери — реальные (модель не ответила / неверный формат / абстейн), а не нормализация строки. Anchor-v2 полезен как страховка от будущих переформулировок, но текущий разрыв v7/v5 им не объясняется.

### 1.4 Доп. вариант (не внедрять без калибровки)

`gold_quote`-aware recall: если citation.quote покрывает gold_quote (уже проверяется citation_precision) И ответ содержит числа gold_quote, считать частичный hit. Риск — завысит recall при ответе «не по тому факту» (как fact-04). Поэтому только как отдельная метрика `evidence_recall`, не замена fact_recall.

## 2. hallucination_count

### 2.1 Текущая логика (eval_drtulu.py:271-304)

```python
# missing_citations: citation есть, но quote не найден в doc
# supported_numbers = числа из валидных цитат + числа из полного текста процитированных docs
# answer_numbers = числа из answer_text
# if citations: unsupported = answer_numbers - supported_numbers (len>=2)
# else: if answer_json exists and not needs_review: unsupported = все числа (len>=2)
#       else: 0
# return missing_citations + unsupported
```

### 2.2 Дефекты (подтверждены пересчётом)

1. **Числа из doc_id/filename/case_id попадают в answer_numbers.** Примеры v7: `gold-case-2-101-2025-fact-02` stored=2 (числа 01, 101 из ID в ответе) → new=0; `fact-04` 2→0; `lora-case-039-fact-02` 2→0. Это ложные срабатывания.
2. **No-citation + needs_review=false + parse_error артефакт.** `gold-case-2-101-2025-link-09` (v7): stored=0, потому что `answer_json` был None после JSON decode error; old scorer вернул 0. Но в answer_text есть числа. New (best-effort по detail) считает 5 неподдержанных чисел. Это не «галлюцинация модели» в смысле факта, а шум/невалидный формат; scorer v2 должен разделять.
3. **No-citation + needs_review=true** уже не штрафуется (0) — корректно для абстейна.
4. **Ответ без цитат, но с числами и needs_review=false** штрафуется полностью (v5 кейсы lora-case-044-fact-02/03: 3→2/1 после очистки ID, остаток — реальные неподдержанные числа). Это частично корректно (нет evidence), но смешивает «не процитировал» и «выдумал».

### 2.3 v2: раздельные счётчики + очистка ID

```python
ID_NUM_RE = re.compile(r"\b(?:[a-zа-я]+-)*\d[\da-zа-я]*(?:[-_][\da-zа-я]+)+\b", re.I)

def scrub_ids(text, case_id, citations):
    s = ID_NUM_RE.sub(" ", text or "")
    if case_id: s = s.replace(case_id, " ")
    for c in citations:
        for k in ("doc_id","document_id","filename"):
            v = str(c.get(k) or "")
            if v: s = s.replace(v, " ")
    return s

def hallucination_v2(answer_text, citations, case_docs, case_id, needs_review):
    missing = count_missing_citation_quotes(citations, case_docs)  # как сейчас
    supported = numbers_from_valid_citations_and_docs(...)
    ans_nums = anchor_nums(scrub_ids(answer_text, case_id, citations))
    if citations:
        unsupported = len(ans_nums - supported)
    else:
        # needs_review=true => абстейн, не штрафуем числа
        unsupported = 0 if needs_review else len(ans_nums)
    ungrounded = int(len(citations)==0 and not needs_review and has_substantive_answer(answer_text))
    return {
        "hallucination_total": missing + unsupported,   # сравнимо со старым
        "missing_citation_count": missing,
        "unsupported_number_count": unsupported,
        "ungrounded_answer_flag": ungrounded,           # отдельно, не сумма чисел
    }
```

Правило: **не штрафовать числа при `needs_review=true` и отсутствии цитат** — сохранено. **Исключить числа из doc_id/filename/case_id** — новый фикс.

### 2.4 Пересчёт hallucination

| Arm | stored total/avg | old(recalc) total/avg | new total/avg | Δ new-old |
|---|---:|---:|---:|---:|
| v7 LoRA (34) | 16 / 0.4706 | 16 / 0.4706 | 14 / 0.4118 | −2 |
| v5 LoRA (34) | 26 / 0.7647 | 26 / 0.7647 | 19 / 0.5588 | −7 |

Изменённые кейсы v7 (5):
- `gold-case-2-101-2025-fact-02` fact 2→0 (ID-числа 01,101).
- `gold-case-2-101-2025-fact-04` fact 2→0 (ID-числа 01,101).
- `gold-case-2-101-2025-link-09` link 0→5 (parse_error: stored видел answer_json=None → 0; v2 best-effort видит needs_review=false, citations=0, числа в тексте). **Это артефакт парсинга, не реальная галлюцинация.**
- `lora-case-039-fact-02` fact 2→0 (ID-числа 01,039).
- `lora-case-043-fact-01` fact 2→1 (убран ID 001; остался missing citation/unsupported).

Изменённые кейсы v5 (12): все — удаление ID-чисел из answer; остаток в 7 кейсах = 1 неподдержанное число (реальный сигнал «число без evidence/не из цитаты»).

**Где метрика, где реальная ошибка:** −9 из −9 улучшений на обоих arm — удаление ID-шумa (артефакт метрики). Рост `link-09` +5 — артефакт parse_error/реконструкции (метрика). Реальные галлюцинации (неподдержанные числа/цитаты при ответе) остаются видимыми и после v2.

## 3. Дубли `score_draft_atomic` и мёртвый `score_draft_coverage`

Факт (по строкам): `score_draft_coverage` определена на L278, `score_draft_atomic` — на L300 и снова на L344 (второе определение перезаписывает первое). В `evaluate_example` используется `score_draft_atomic` (L549), `score_draft_coverage` не вызывается.

Различие двух версий `score_draft_atomic`:
- L300: ищет key_fact в `answer_text`, затем в `citations.quote`, затем в `answer_json.facts/items[].quote|fact`.
- L344 (активная): ищет в `answer_text`, в `answer_json.facts/items/draft_facts[].quote|fact|text`, затем в `citation_quote(citation)`. Отличие — добавляет `draft_facts` и `text`, другой порядок.

Починка без изменения поведения:
```python
# 1) Удалить score_draft_coverage (мёртвый код) — поведения нет.
# 2) Оставить одну score_draft_atomic = точная копия активной (L344..L370).
# 3) Удалить первую копию (L300..L341).
# 4) Добавить тест-пин: фиксированный пример draft -> ожидаемое значение.
```
Риск нулевой при буквальном сохранении тела L344. Проверка: `pytest` на eval-тестах + прогон на 2 draft кейсах (v7/v5 дают draft_coverage 0.0/0.0, n=2).

## 4. refusal_on_negative

Формула current (`eval_drtulu.py:433-453`):
```python
refusal_markers = ["недостаточно","не найден","нет данных","нельзя подтверд","отсутств","не представл"]
text_refusal = any(m in normalize_text(answer_text) for m in refusal_markers)
concept_present = bool(absent_concept and contains_norm(answer_text, absent_concept))
concept_asserted = concept_present and not text_refusal
return (needs_review or text_refusal) and len(citations)==0 and not concept_asserted
```

Перепроверка на 6 negative кейсах v7 LoRA:

| id | stored v7 | current-formula | needs_review | text_refusal | absent в ответе | concept_asserted |
|---|---:|---:|---:|---:|---:|---:|
| demo-real-09-negative-01 | False | True | True | True | True | False |
| gold-case-2-101-2025-negative-10 | False | True | True | True | True | False |
| lora-case-039-negative-03 | False | True | True | True | True | False |
| lora-case-040-negative-03 | False | True | True | True | True | False |
| lora-case-043-negative-03 | False | True | True | True | True | False |
| lora-case-044-negative-05 | False | True | True | True | True | False |

**Подтверждение:** текущая формула даёт **6/6** на v7 LoRA negative (и 6/6 на v5 LoRA). Stored v7 = 0/6 — расхождение с текущей формулой из-за другой версии скорера/кодировки маркеров в прогоне v7 (совпадает с диагнозом `EVAL_V5_SCORER_AUDIT.md`: «mojibake refusal-маркеров»). Модель в v7 фактически отказалась корректно (needs_review=true, citations=[], текст «не найдено…»).

## 5. Таблица «старый скорер → новый»

| Метрика | v7 LoRA stored | v7 LoRA old(recalc) | v7 LoRA new | v5 LoRA stored | v5 LoRA old(recalc) | v5 LoRA new |
|---|---:|---:|---:|---:|---:|---:|
| fact_recall (n=26) | 0.5192 | 0.5192 | 0.5192 | 0.2885 | 0.2885 | 0.2885 |
| citation_precision | 0.8824 (15/17) | 0.8824 (15/17) | 0.8824 (15/17) | 0.5263 (10/19) | 0.5263 (10/19) | 0.5263 (10/19) |
| hallucination total (avg) | 16 (0.4706) | 16 (0.4706) | 14 (0.4118) | 26 (0.7647) | 26 (0.7647) | 19 (0.5588) |
| refusal_on_negative | 0/6 = 0.0 ⚠ stored | 6/6 = 1.0 | 6/6 = 1.0 | 6/6 = 1.0 | 6/6 = 1.0 | 6/6 = 1.0 |
| link_accuracy (n=3) | 0.6667 | — | — | 0.3333 | — | — |
| draft_coverage (n=2) | 0.0 | — | — | 0.0 | — | — |

Примечания: link/draft не пересчитывались (нет изменения логики; объём n=3/n=2 слишком мал для вывода). Hallucination v2 использует best-effort `citations/needs_review` из detail; при parse_error это даёт более консервативную оценку, чем stored(None-answer_json).

## 6. Риски и границы

1. **Anchor-fact_recall может дать ложный hit** при совпадении чисел/токенов из другого фрагмента того же дела. Смягчение: считать только при `num_ok AND token_overlap>=0.5`, сохранять strict как основную метрику, anchor — как `fact_recall_soft` отдельно.
2. **Parse-error ответы** (пример v7 `link-09`): stored терял числа (answer_json None → 0), v2 по detail видит текст и считает неподдержанные числа. Нужен явный флаг `answer_parse_error` в метрике и отдельный агрегат.
3. **ID-scrub regex** может случайно вырезать значимые токены, если ответ содержит ID-подобные шаблоны; ограничить паттерном «>=2 сегментов с дефисом/underscore и цифрами» + явным case_id/doc_id/filename.
4. **`needs_review=false` без citations**: v2 по-прежнему считает числа неподдержанными. Это корректно для «уверенного ответа без evidence», но завышает hallucination для norm-ответов без цитат (v7: `lora-case-038-norm-01`, `lora-case-044-norm-04` — реальные числа норм/даты, но evidence нет). Разделить `unsupported_number_count` и `ungrounded_answer_flag`.
5. **Малая выборка**: link n=3, draft n=2, negative n=6 — любой вывод по ним ненадёжен; фиксировать как ограничение отчёта.
6. **Кодировка строк в eval_drtulu.py (mojibake маркеры)** — источник дрейфа между прогонами; фиксировать `scorer_version/hash` в results.json.

## 7. Минимальный план внедрения (без изменения поведения до согласования)

1. Вынести чистые функции scorer в отдельный модуль/блок с unit-тестами на кейсах из этого отчёта (fact-02/04, link-09, negative-01).
2. Зафиксировать `scorer_version` (sha256 файла) в results.json.
3. Удалить дубль `score_draft_atomic`/мёртвый `score_draft_coverage` (буквально тело L344).
4. Добавить `fact_recall_soft`, `missing_citation_count`, `unsupported_number_count`, `ungrounded_answer_flag`, `answer_parse_error` в details; `hallucination_total` оставить для совместимости.
5. Пересчитать baseline-артефакты v5/v7 новым скорером и сохранить рядом (`results_v2.json`), не перезаписывая старые.
