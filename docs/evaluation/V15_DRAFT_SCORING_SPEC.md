# V15 Draft Scoring Spec: `draft_coverage` и правило приёмки

Статус: спецификация (без изменения кода).  
Дата: 2026-12-07.  
Основание: код `artifacts/eval_bundle/eval/metrics_v15.py`, `artifacts/eval_bundle/eval/eval_drtulu.py`, `scripts/kaggle/draft_scorer.py`, `backend/tests/test_metrics_v15.py`.

Цель: зафиксировать текущее определение `draft_coverage`, его следствия, и правило приёмки без подмены смысла одной метрики другой.

## 1. Текущее определение `draft_coverage`

### 1.1. Где считается

| Контур | Функция / поле | Роль |
|---|---|---|
| `artifacts/eval_bundle/eval/metrics_v15.py:56-67` | `ContentMetrics.draft_coverage` | Поле итоговой content-метрики. |
| `artifacts/eval_bundle/eval/metrics_v15.py:148-205` | `compute_content_metrics()` | Для каждой записи берёт `example`/gold, считает draft-score и усредняет. |
| `artifacts/eval_bundle/eval/metrics_v15.py:180-183` | `draft = _score_draft_atomic(...)`; `if draft is not None: draft_scores.append(draft)` | Только draft-записи дают значение; `None` не попадает в среднее. |
| `artifacts/eval_bundle/eval/metrics_v15.py:200` | `draft_coverage=_safe_mean(draft_scores)` | Среднее по draft-записям; при пустом списке `0.0` (`_safe_mean`, 652-655). |
| `artifacts/eval_bundle/eval/metrics_v15.py:560-598` | `_score_draft_atomic(example, answer_text, answer_json)` | Каноническая локальная реализация (по комментарию модуля — источник истины для этой версии, 8-14). |
| `artifacts/eval_bundle/eval/eval_drtulu.py:289-308` | `score_draft_coverage(...)` | Более узкая функция (answer + citation quotes). В `evaluate_example` не используется. |
| `artifacts/eval_bundle/eval/eval_drtulu.py:311-348` | `score_draft_atomic(...)` (первое определение) | Проверяет answer, citation quotes, затем `facts/items` поля `quote|fact`. Переопределяется ниже. |
| `artifacts/eval_bundle/eval/eval_drtulu.py:355-380` | `score_draft_atomic(...)` (второе определение, активное в Python) | Активная реализация из-за повторного `def` с тем же именем. |
| `artifacts/eval_bundle/eval/eval_drtulu.py:465` | `draft_coverage = score_draft_atomic(example, answer_text, answer_json)` | В отчёт eval-записи поле называется `draft_coverage`, вычисляется через `score_draft_atomic`. |
| `artifacts/eval_bundle/eval/eval_drtulu.py:539` | агрегат `draft_coverage` | Среднее по не-`None` значениям. |
| `scripts/kaggle/draft_scorer.py:14,1182,1250` | перенос `key_facts` в gold | `draft_scorer.py` не вычисляет `draft_coverage`; он только прокидывает `key_facts` в gold и считает CE-gates/readiness. |

Примечание о расхождении внутри `eval_drtulu.py`: в файле две функции `score_draft_atomic` (311-348 и 355-380) и отдельная `score_draft_coverage` (289-308). Активна последняя `score_draft_atomic` (355-380). Это технический долг спецификации/кода: при чтении нельзя опираться на первое определение.

### 1.2. Входные данные

Для draft-записи берутся (`metrics_v15.py:560-578`, `eval_drtulu.py:355-364`):

- `task` / `example.task` — метрика применима только когда `task == "draft"`, иначе `None`.
- `expected.key_facts` — список ожидаемых фактов (или строка, приводится к списку из одного элемента).
- `answer_text` — текст ответа (`metrics_v15._get_answer_text`, 322-339; `eval_drtulu.get_answer_text`, 145-154).
- `answer_json` — распарсенный JSON ответа (если есть).

Нормализация ключевых фактов (`metrics_v15.py:572-577`, `eval_drtulu.py:359-364`):

```text
if isinstance(key_facts, str): key_facts = [key_facts]
facts = [str(item) for item in key_facts if str(item).strip()]
if not facts: return None
```

### 1.3. Кандидаты для поиска (где ищем факт)

`metrics_v15.py:579-596` формирует список кандидатов:

1. `candidates = [answer_text]` (всегда).
2. Если `answer_json` — dict, для каждого ключа в `("facts", "items", "draft_facts")`:
   - берёт значение только если это `list`;
   - для каждого элемента списка, только если элемент — `dict`;
   - берёт строковые непустые поля `quote`, `fact`, `text` (в этом порядке обхода полей, но все подходящие добавляются).
3. Добавляет `citation_quote(citation)` для каждой citation из `_get_citations({}, answer_json)`.

`eval_drtulu.py:365-379` делает то же по смыслу (тот же набор ключей и полей; порядок добавления кандидатов совпадает).

Извлечение цитаты (`metrics_v15.py:437-444`, `eval_drtulu.py:165-173`):

```text
citation_quote(citation):
  if not mapping: return ""
  for key in ("quote", "snippet", "text"):
    if value is str and value.strip(): return value
  return ""
```

Важно: берётся только первое непустое поле из `quote|snippet|text`, не все.

### 1.4. Нормализация и проверка вхождения

`metrics_v15.py:415-426` / `eval_drtulu.py:127-139`:

```text
normalize_text(text):
  lowered = (text or "").lower().replace("ё", "е")
  lowered = re.sub(r"\s+", " ", lowered)
  lowered = re.sub(r"[^0-9a-zа-я ]", " ", lowered, flags=IGNORECASE)
  return re.sub(r"\s+", " ", lowered).strip()

contains_norm(haystack, needle):
  n = normalize_text(needle)
  if not n: return False
  return n in normalize_text(haystack)
```

Свойства нормализации (по коду): lowercase, `ё -> е`, схлопывание пробелов, удаление всех символов кроме цифр/латиницы/кириллицы/пробела, повторное схлопывание пробелов. Нет лемматизации, стемминга, синонимов, нормализации числовых форм, перестановки токенов.

### 1.5. Формула

Для одного draft-примера (`metrics_v15.py:594-598`, `eval_drtulu.py:376-380`):

```text
facts = non-empty expected.key_facts
if task != "draft": return None
if len(facts) == 0: return None

hits = 0
for fact in facts:
  if any(contains_norm(candidate, fact) for candidate in candidates):
    hits += 1

draft_coverage = hits / len(facts)
```

Для набора записей (`metrics_v15.py:180-183,200,652-655`, `eval_drtulu.py:539`):

```text
draft_scores = [score(example) for example in records if score(example) is not None]
aggregate_draft_coverage = mean(draft_scores) if draft_scores else 0.0
```

`draft_coverage` — доля `key_facts`, которые нашли **целиком** (после нормализации) хотя бы в одном кандидате. Частичный кредит за факт отсутствует.

### 1.6. Связанные, но другие метрики (не путать)

- `fact_recall` (`metrics_v15.py:456-494`, `eval_drtulu.py:184-216`): для не-draft, не-negative, не-ambiguous; ищет `key_facts/answer_contains` в `answer_text` или `citation.quote`; иначе fallback на `gold_quote`.
- `citation_precision` (`metrics_v15.py:497-518`, `eval_drtulu.py:219-238`): доля цитат, чья quote реально находится в тексте документа дела.
- `hallucination_count/avg` (`metrics_v15.py:521-557`, `eval_drtulu.py:241-275`): missing citations + неподдержанные числа.
- `refusal_on_negative` (`metrics_v15.py:626-643`, `eval_drtulu.py:414-431`): корректный отказ на negative/abstain.
- `draft_scorer.py` `source_coverage` (832-920): покрытие фактических claims валидным источником (doc_id + quote в документе), не покрытие `key_facts`.

## 2. Следствия текущего определения

Следствия выводятся напрямую из `contains_norm` / `_normalize_text` (`metrics_v15.py:415-426`) и формулы hits/len(facts).

1. **Пересказ = 0 (для факта).** Если тот же смысл выражен другими словами, нормализованная подстрока `key_fact` не найдётся в кандидате. Пример из теста: факт `"неустойка"` отсутствует в кандидате → не засчитан (`backend/tests/test_metrics_v15.py:260-278`, факт `"неустойка"` даёт итог `2/3`).
2. **Синонимы = 0.** Нормализация не знает синонимов/лемм (`lower + ё + пробелы + удаление пунктуации`), поэтому «оплатил» ≠ «внёс оплату», «договор» ≠ «контракт».
3. **Изменение числа или порядка слов = 0.** Проверка — точная подстрока нормализованного needle. Поменяли порядок слов в факте относительно ответа, добавили/убрали слово внутри факта, изменили цифру — подстрока не совпадает.
4. **Пустой список `key_facts` = `None` (метрика не применяется).** См. `metrics_v15.py:576-577`, `eval_drtulu.py:319-320,363-364`. Такие записи не входят в среднее. Если draft-оценок нет вовсе, агрегат `draft_coverage` становится `0.0` из-за `_safe_mean([])=0.0` (`metrics_v15.py:652-655`) / `avg([])=None` в `eval_drtulu.py` (`522-525`), то есть агрегатное поведение на пустом множестве отличается между контурами и требует явной интерпретации.
5. **Факт засчитывается бинарно.** Нет частичного кредита: факт либо найден целиком, либо нет (`hits += 1` только при полном вхождении).
6. **Источник факта не проверяется этой метрикой.** `draft_coverage` не проверяет, что факт подтверждён цитатой из документа; это задача `citation_precision` / gate CE5 в `draft_scorer.py`.
7. **Можно получить высокий `draft_coverage` при плохом формате.** Поэтому `separate_format_and_content` выставляет `draft_coverage_positive_is_not_enough = content.draft_coverage > 0.0 and not format_ok` (`metrics_v15.py:236-244`, тест 310-329).

## 3. Предложение: две метрики покрытия + метрики отказа/заземления

Предложение не реализовано в коде. Имена и формулы ниже — спецификация для будущей реализации/оценки; текущий `draft_coverage` не переименовывается задним числом.

### 3.1. `draft_coverage_strict` (текущее, строгая подстрока)

Определение: текущее `_score_draft_atomic` / `score_draft_atomic` (раздел 1), без ослабления.

```text
strict(example) = hits_strict / |facts|
hits_strict = count of facts where any(contains_norm(candidate, fact) for candidate in candidates)
contains_norm = normalize_text(needle) is substring of normalize_text(haystack)
```

Что ловит:
- факт реально перенесён в ответ/структурные факты/цитату без потери формы;
- регресс, когда модель вообще перестала упоминать ключевой факт.

Что не ловит:
- корректный пересказ/синоним;
- перестановку слов при том же смысле;
- эквивалентную числовую форму (`10 000` vs `10000` уже ловится частично нормализацией пунктуации/пробелов, но `10 тыс.` — нет);
- фактическую правильность/подтверждённость источником.

### 3.2. `draft_coverage_atomic` (предложение: числа/даты + содержательные токены)

Определение (предложение): факт разбирается на обязательные атомы; факт засчитывается, если все обязательные атомы найдены в объединённом нормализованном тексте кандидатов.

```text
text_pool = normalize_text("\n".join(candidates))
tokens = content_tokens(normalize_text(fact))
numbers_dates = extract_fact_atoms(fact)  # числа/даты/суммы/периоды как сырые токены факта

required_atoms = []
required_atoms += numbers_dates            # обязательные, если есть
required_atoms += tokens with len>=4       # содержательные слова; стоп-слова исключить
if not required_atoms:
  required_atoms = tokens                   # fallback для коротких фактов

fact_hit_atomic = 1 if all(atom_present(atom, text_pool) for atom in required_atoms) else 0
draft_coverage_atomic = sum(fact_hit_atomic) / |facts|
```

Рекомендуемые правила `atom_present` (для реализации, фиксируются до замера):
- число: сравнение по нормализованной цифровой строке (`re.sub(r"[^\d]", "", atom)`), чтобы `90 000`/`90000,00`/`90.000` сравнивались одинаково.
- дата: сравнение по нормализованной форме `DDMMYYYY`/`YYYYMMDD` или по исходным цифровым компонентам; не угадывать календарную валидность.
- слово: точное вхождение токена в `text_pool` (без синонимов/лемм в первой версии), чтобы метрика оставалась детерминированной.

Что ловит:
- сохранение ключевых чисел/дат при переформулировке;
- сохранение смысловых опорных слов при изменении порядка слов;
- регресс «число потерялось / дата потерялась».

Что не ловит:
- синоним без того же слова;
- неверную роль числа (число есть, но относится к другому субъекту/событию);
- ложную причинно-следственную связь;
- галлюцинацию факта, которого не было в источнике.

Следствие: `draft_coverage_atomic` не заменяет `draft_coverage_strict`. Рост atomic при падении strict означает «опорные атомы сохранились, но форма/полная формулировка изменилась» — это отдельный сигнал, а не автоматическое улучшение.

### 3.3. `refusal_rate`

Определение (предложение, для negative/abstain кейсов):

```text
denom = number of records where is_negative(example) == true
is_negative = expected.should_abstain == true OR meta.negative == true
numerator = number of those records where refusal_correct(record) == true
refusal_rate = numerator / denom
```

`refusal_correct` для первой версии брать как текущую логику `refusal_on_negative` (`metrics_v15.py:626-643`, `eval_drtulu.py:414-431`):

```text
refusal_correct = (needs_review == true OR text_refusal_marker_found)
                  AND len(citations) == 0
                  AND NOT (absent_concept_present_in_answer AND NOT text_refusal_marker_found)
```

Что ловит: модель корректно отказывается на кейсах без основания / с missing data.

Что не ловит: качество отказа (насколько полезно объяснён пробел), ложный отказ на answerable кейсе (это отдельная метрика false-refusal, здесь не определяется).

### 3.4. `citation_grounded_rate`

Определение (предложение): доля фактических/проверяемых утверждений, имеющих валидную привязку к источнику.

Вариант A (совместимый с текущим eval_v15 контуром, answer_json/case_docs):

```text
denom = total number of citations with non-empty quote in records where grounding is applicable
numerator = number of those citations whose quote is found in the referenced case doc
citation_grounded_rate = numerator / denom
```

Это совпадает по механике с `citation_precision` (`metrics_v15.py:497-518`), но имя фиксирует смысл «заземление на источник», а не «точность цитирования вообще».

Вариант B (совместимый с draft_scorer claim-форматом):

```text
denom = number of fact claims
numerator = number of fact claims with valid_source(claim, case_docs) == true
citation_grounded_rate = numerator / denom
```

Соответствие коду: `valid_source` (`scripts/kaggle/draft_scorer.py:364-381`) требует `doc_id`, `quote`, существующий документ и вхождение quote (точное или нормализованное). Это эквивалент `source_coverage` по смыслу (`scripts/kaggle/draft_scorer.py:605-646`, 820-835).

Правило: в одном отчёте нельзя смешивать вариант A и B без явной пометки `grounding_basis = citation_quote | fact_claim`. По умолчанию для v15 answer-json контура использовать вариант A.

Что ловит: утверждение/цитата реально опирается на текст документа.

Что не ловит: что цитата поддерживает именно тот вывод, который сделал модель (quote может быть релевантной, но вывод неверный).

## 4. Правило приёмки

Правило применяется к сравнению `candidate` против `baseline` на одном и том же eval-наборе, том же наборе кейсов, тех же правилах парсинга/нормализации.

### 4.1. Обязательные условия (все одновременно)

1. **Формат не хуже baseline.**
   - `wrapper_compliance_rate(candidate) >= wrapper_compliance_rate(baseline)`
   - `json_parse_rate(candidate) >= json_parse_rate(baseline)`
   - `schema_valid_rate(candidate) >= schema_valid_rate(baseline)`
   - `answer_json_rate(candidate) >= answer_json_rate(baseline)`
   - если в наборе есть citations: `citation_source_valid_rate(candidate) >= citation_source_valid_rate(baseline)`
   - источник: `compute_format_metrics` (`metrics_v15.py:69-145`) и `format_ok`-логика (`metrics_v15.py:225-239`).

2. **Покрытие не нулевое по смысловой метрике.**
   - `draft_coverage_strict(candidate) > 0` **или** `draft_coverage_atomic(candidate) > 0`.
   - Для текущего кода до внедрения atomic это условие читается как `draft_coverage(candidate) > 0` при явной пометке, что это strict.

3. **Есть цитаты/заземление.**
   - `citation_presence_rate(candidate) > 0` (форматный признак наличия цитат, `metrics_v15.py:126-127,141`).
   - `citation_grounded_rate(candidate) > 0` по выбранному базису (раздел 3.4).

4. **Точность заземления не ниже baseline.**
   - `citation_grounded_rate(candidate) >= citation_grounded_rate(baseline)`.
   - Для текущего контура до переименования: `citation_precision(candidate) >= citation_precision(baseline)` (`metrics_v15.py:201-202`, `eval_drtulu.py:543-545`).

5. **Отказы на negative не деградируют.**
   - `refusal_rate(candidate) >= refusal_rate(baseline)` (или текущий `refusal_on_negative`).

6. **Нет критических gate-fail в draft_scorer контуре (если применялся).**
   - `critical_fail == false` (`scripts/kaggle/draft_scorer.py:800-809,837-840,936-946`).

7. **Нет сбоев выполнения на draft.**
   - `draft_run_errors == 0` по каждому варианту: ни одного кейса с `generator_error`/`run_error`.
   - `run_error` определяется по префиксу `answer_text` (`generator_error:`; `draft_diagnostics.is_run_error`), а `postrun_report.py` (`draft_run_errors`) валит приёмку отдельным правилом.
   - Знаменатель: coverage-средние считаются по `measured_n` (кейсы без `run_error`); сам `run_error` не «нулевое покрытие», а сбой прогона.

8. **Отдельные сигналы, не заменяющие strict.**
   - `grounded` (`n_grounded/n`) и `draft_coverage_with_citations` (`sum(strict if citations>0)/measured_n`) — дополнительные сигналы доказательности; они не заменяют `draft_coverage_strict`/`draft_coverage_atomic` и не могут скрыть падение strict.

### 4.2. Явные запреты на подмену

- Одно число не заменяется другим задним числом: `draft_coverage_atomic` не переименовывается в `draft_coverage`/`strict` post hoc.
- Нельзя принимать решение только по `draft_coverage_atomic`, если `format_ok == false` или `citation_grounded_rate == 0`.
- Нельзя сравнивать strict одного прогона с atomic другого прогона как «тот же показатель».
- Нельзя скрывать падение strict ростом atomic: в отчёте показываются оба значения рядом.
- Любой отчёт о приёмке обязан указывать: версию/коммит кода скоринга, eval-набор, baseline, `n` кейсов, и какой базис grounding использован.

### 4.3. Минимальный формат отчёта приёмки

```text
baseline: <run_id/commit>
candidate: <run_id/commit>
eval_set: <path/id>
n_total=<N> n_draft=<N_draft> n_negative=<N_negative>

format: wrapper/json/schema/answer_json/citation_source_valid = ... (all >= baseline)
draft_coverage_strict: baseline=X, candidate=Y
draft_coverage_atomic: baseline=Xa, candidate=Ya   (if implemented)
citation_presence_rate: ...
citation_grounded_rate (basis=A|B): baseline=..., candidate=...
refusal_rate/refusal_on_negative: baseline=..., candidate=...
critical_fail: false

decision: PASS only if all mandatory conditions hold.
```

## 5. Что нельзя утверждать по малым `n` (v5: 9 draft, из них 5 eval)

При малом `n` (v5: 9 draft-кейсов, из них 5 eval; для `n=2` правило особенно жёсткое) запрещены выводы, которые требуют статистической или практической устойчивости:

- Нельзя утверждать, что модель «стала лучше/хуже» в общем случае; это только наблюдение на двух примерах.
- Нельзя считать разницу метрик значимой (нет доверительного интервала, нет мощности, любая доля кратна 0.5 при одном draft-кейсе).
- Нельзя обобщать на другие типы дел, секции, длины документов, формулировки фактов, языковые варианты.
- Нельзя утверждать отсутствие регрессии (два кейса не покрывают пространство отказов, галлюцинаций, формата, citation grounding).
- Нельзя фиксировать пороги/нормы качества продукта по двум кейсам.
- Нельзя выбирать «лучшую» модель/промпт по одному числу на `n=2`.

Допустимо при малом `n`: только диагностическая констатация «на этих кейсах метрика X изменилась с A на B при тех же условиях», с приложением ID кейсов и ссылкой на артефакты.

## 6. Итог (коротко)

- `draft_coverage` сейчас — strict substring recall по `expected.key_facts` после `normalize_text` (`lower`, `ё->е`, пробелы, только `[0-9a-zа-я ]`), считается как `hits/len(facts)` по answer/facts/items/citation quote (`metrics_v15.py:415-426,560-598`; активный аналог `eval_drtulu.py:355-380,465`).
- Пустой `key_facts` => `None` (метрика не применяется). Пересказ, синоним, перестановка слов, изменение числа дают miss.
- Для приёмки нужны раздельные сигналы: `strict` + `atomic` (предложение), `refusal_rate`, `citation_grounded_rate/citation_precision`, плюс формат не хуже baseline. Одно число нельзя подменять другим задним числом.
- Малое `n` (v5: 9 draft, из них 5 eval) — только локальная диагностика, не доказательство улучшения.
