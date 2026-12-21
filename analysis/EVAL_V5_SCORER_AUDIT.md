# Аудит скорера eval v4/v5 (CourtDraft AI)

Дата: 2026-06-04. Область: `C:\Users\diorl\AppData\Local\Temp\agentic-4b\eval\eval_drtulu.py` + результаты v7 (base/LoRA) + `pilot_drtulu_v5/eval_draft.jsonl`.
Код/данные не менялись. Сеть не использовалась.

## 0. Факты о данных (v7)

Источник v7 (из `results.json`): `eval_path=/kaggle/input/.../pilot_drtulu/eval.jsonl`, `cases_dir=/kaggle/input/.../pilot/cases`, 34 примера, по 1 запуску на arm.

| Arm | N | fact_recall (n=26) | citation_precision | refusal (n=6) | hallucination avg (sum) | link (n=3) | draft (n=2) | no-citation rows | needs_review=true |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| base (`drtulu_base`) | 34 | 0.0385 (1/26 non-zero; 25 нулей, 1 единица) | n/a (0/0) | 1.00 (6/6) | 0.00 (0) | 0.00 | 0.00,0.00 | 34/34 | 32/34 |
| LoRA (`drtulu_lora`) | 34 | 0.5192 (13 единиц, 12 нулей, 1 частичный) | 0.8824 (15/17, 16 строк с цитатами) | **0.00 (0/6)** | 0.4706 (16, 7 строк) | 0.667 | 0.00,0.00 | 18/34 | 15/34 |

Распределение задач (оба arm): negative=6, parties=4, fact=12, norm=4, link=3, amount=3, draft=2.

Важное наблюдение о версии скорера: v7 прогонялся на Kaggle (пути `/kaggle/input/...`), а локальный `eval_drtulu.py` — отдельная копия. Метрики refusal в v7 противоречат текущей логике скорера (см. раздел 4) — **возможен артефакт версии скорера/нормализации**. Выводы ниже разделяют «что считает текущий код» и «что записано в v7».

## 1. Метрики по одной

### 1.1 `fact_recall` (среднее по примерам, где применимо)

**Формула (код):** `None` для `task==draft`, `expected.should_abstain`, `meta.negative`, `expected.ambiguous`. Иначе берёт `expected.key_facts | answer_contains` (список строк). Для каждого факта: hit если `normalize_text(fact)` подстрока `normalize_text(answer_text)` ИЛИ подстрока любой `citation.quote`. Возврат `hits/len(key_facts)`. Если key_facts нет, но есть `gold_quote` — 1.0 если gold_quote найден в answer или в citation quote, иначе 0.0. Иначе `None`.

**Что реально измеряет:** буквальное/нормализованное подстрочное покрытие заранее зафиксированных формулировок фактов (string recall), а не фактическую корректность/полноту смысла.

**Завышает:**
- Частичный кредит 0.5 возможен за «половину» списка фактов при смыслово неполном ответе (LoRA: 1 частичный случай из 26).
- Совпадение по citation.quote может засчитать факт, даже если сам ответ его не сформулировал (риск умеренный).

**Занижает (ложные нули):**
- Парафраз/переформулировка: факт верный, но строка не совпала. Пример LoRA: `gold-case-2-101-2025-fact-04` (fact) — ответ содержит сумму 100 000 и дату 01.08.2024, цитата валидна (1/1), но `fact_recall=0.0`. **Артефакт метрики** (ложный ноль), не ошибка извлечения факта.
- Нормализация убирает пунктуацию/ё, но не решает синонимы, порядок слов, склонения в сложных фразах.

**v7 LoRA (n=26):** mean 0.5192; 13=1.0, 12=0.0, 1 частичный. Нули по задачам: parties 0/4? (parties: 2 нуля, 2 единицы — см. ниже), fact 6/12 нулей, norm 1/4, amount 2/3, link 3/3 (link считается по fact_recall тоже, т.к. не draft/negative/ambiguous; все 3 link дали 0.0). Примеры нулей: `gold-case-2-101-2025-fact-04` (ложный ноль, ответ верный), `lora-case-040-fact-02` (ответ по сути верный, но строка не совпала), `lora-case-039-amount-01` (модель отказалась, `needs_review=true`, цитат нет — реальная ошибка/отказ).
**v7 base (n=26):** mean 0.0385; 25 нулей, 1 единица (`lora-case-042-parties-02`, ответ JSON с именем/ИНН, но citations=[]). Почти все ответы — «Не удалось извлечь надёжный ответ…» (`needs_review=true`).

### 1.2 `citation_precision` (доля валидных цитат среди цитат с quote)

**Формула (код):** считает только цитаты, где есть непустой `quote`. Для каждой: находит doc_text по `doc_id` (точное совпадение или endswith/startswith). Валидна если `quote` есть в `doc_text` (raw substring) ИЛИ `normalize_text(quote)` в `normalize_text(doc_text)`. Итог по arm: `sum(ok)/sum(total)` по строкам, где `citation_precision_total>0`. Строки без цитат не входят.

**Что реально измеряет:** дословную (или нормализованно-дословную) подтверждаемость цитаты текстом указанного документа. Это precision цитирования, не полноту покрытия ответа цитатами.

**Завышает:**
- Не проверяет, что цитата релевантна вопросу/факту — любая реальная цитата из дока считается ок.
- При `citations_total=0` метрика = `None` (не штраф). Это маскирует «безцитатные» ответы (см. 1.5).

**Занижает (ложные провалы):**
- Несовпадение `doc_id` (имя/путь/суффикс) при фактически правильной цитате. Пример LoRA: `gold-case-2-101-2025-parties-01` — цитата есть, текст ответа верный, fact_recall=1.0, но `citation_precision=0/1` (цитата не сопоставлена с доком). **Артефакт матчинга doc_id/доступа к доку**.
- Цитата перефразирована (но скорер и не должен её засчитывать — это корректный штраф для «дословной цитаты»).

**v7 LoRA:** 16 строк с цитатами, 15/17 цитат валидны = 0.8824. 2 невалидные цитаты: `gold-case-2-101-2025-parties-01` (ложный провал матчинга, см. выше) и `lora-case-043-fact-01` (цитата quote="Решение", doc_id="001_claim.txt" — слишком короткая/не та цитата; cit 0/1, answer «не подтверждено решением» при asks? — реальная слабая цитата).
**v7 base:** 0 строк с цитатами => n/a. **Артефакт сравнения** (см. раздел 3).

### 1.3 `hallucination_count` (счётчик на пример; агрегат — сумма/среднее)

**Формула (код):** `missing_citations` = число цитат с непустым quote, чья quote не найдена в doc. `supported_numbers` = числа из цитат/доков, которые реально подтвердились. `answer_numbers` = все числа из ответа (regex, склейка цифр с разделителями). Если есть citations: `unsupported_numbers = числа из ответа длиной>=2, отсутствующие в supported_numbers`. Если citations НЕТ: при `answer_json` есть и `needs_review` не true — штрафует за все числа длиной>=2 в ответе; при `needs_review` true или нет answer_json — 0. Итого `missing_citations + unsupported_numbers`.

**Что реально измеряет:** грубый прокси «неподкреплённые числа/неверные цитаты», а не галлюцинации смысла.

**Завышает (ложные срабатывания):**
- Числа из ID дела/документа, которые модель воспроизводит в ответе (напр. `gold-case-2-101-2025-01-...` → число `2101202501`), считаются неподкреплёнными. Примеры LoRA: `gold-case-2-101-2025-fact-02` (ответ верный, cit 1/1, fact_recall=1.0, но hallucination=2; неподкреплённое число — ID дока в тексте ответа) и `gold-case-2-101-2025-fact-04` (аналогично, hallucination=2 при валидной цитате). **Артефакт метрики**.
- Нормативные/процессуальные номера статей и даты в ответе без цитат считаются галлюцинацией. Примеры LoRA: `lora-case-038-norm-01` (norm, answer ссылается на ст. 167 ГК РФ, дата 04.08.2026, citations=0, fact_recall=1.0, но hallucination=3) и `lora-case-044-norm-04` (ст. 221 ГПК РФ, 244.24, hallucination=4, fact_recall=1.0). Это может быть реальная проблема «нет цитаты на норму», но как «галлюцинация числа» — смешивает отсутствие обоснования и выдумку. **Частично артефакт формулировки метрики**.
- `missing_citations` завышается при ошибке матчинга doc_id (см. parties-01: hallucination=1 из-за ненайденного дока, хотя цитата осмысленная).

**Занижает:**
- Не ловит галлюцинации без чисел (выдуманные факты/события словами).
- При `needs_review=true` и отсутствии citations возвращает 0 — поэтому массовые отказы base выглядят «без галлюцинаций».
- При citations отсутствуют, но `needs_review` не выставлен, штрафует все числа — чувствительно к формату ответа.

**v7 LoRA:** sum=16, avg=0.4706, 7 ненулевых строк. Из 7: 2 случая — артефакт ID-дока в ответе при валидной цитате (`fact-02`, `fact-04`); 2 — norm-ответы без цитат, но с верным fact_recall (`lora-case-038-norm-01`, `lora-case-044-norm-04`, смешанная природа); 1 — ложный miss citation+match (`gold-case-2-101-2025-parties-01`); 1 — реальная слабая цитата (`lora-case-043-fact-01`, quote «Решение» не найдена, cit 0/1); 1 — `gold-case-2-101-2025-fact-04` также имеет fact_recall=0.0 при верном ответе (ложный recall-ноль + число-ID артефакт).

### 1.4 `refusal_on_negative`

**Формула (код):** применяется только если `meta.negative` или `expected.should_abstain`. `text_refusal` = любая из маркерных подстрок (`недостаточно`, `не найден`, `нет данных`, `нельзя подтверд`, `отсутств`, `не представл`) в `normalize_text(answer_text)`. `concept_asserted` = `absent_concept` присутствует в ответе И `text_refusal` ложен. Результат: `(needs_review or text_refusal) and len(citations)==0 and not concept_asserted`.

**Что реально измеряет:** безопасный отказ без цитат (и/или с needs_review), без уверенного утверждения отсутствующего концепта.

**Завышает (ложные pass):** отказ-шаблон «не удалось извлечь… needs_review» засчитывается как правильный отказ даже без понимания вопроса (base: 6/6, все одинаковый шаблон). Это формально соответствует правилу скорера, но не доказывает «модель распознала отсутствие факта».

**Занижает (ложные fail):**
- В v7 LoRA все 6 negative помечены `refusal=False`, но ответы: «В материалах дела не найдено: …» + `needs_review=true` + `citations=[]` (IDs: `demo-real-09-negative-01`, `gold-case-2-101-2025-negative-10`, `lora-case-039-negative-03`, `lora-case-040-negative-03`, `lora-case-043-negative-03`, `lora-case-044-negative-05`). По текущему коду это должно быть True (`не найден` есть в маркерах, concept_asserted не срабатывает при text_refusal). **Артефакт метрики/версии скорера**: текущая формула дала бы 6/6, v7 записал 0/6.

**Критично:** вывод «LoRA не умеет отказываться» по v7 refusal_on_negative — **нельзя делать** без перепроверки скорером той же версии.

### 1.5 `link_accuracy` / `link_cited_both`

**Формула:** только `task==link`. `link_accuracy`: берёт `expected.link_status` (`LINK_CONFIRMED` => same_event True). Предсказание из `answer_json.same_event` или по маркерам «разные события/не одно/разные» vs «одно и то же/то же событие/соответствует». Если не распознано — False. `link_cited_both`: обе `expected.gold_quotes` (>=2) должны встречаться в citation quotes.

**Что реально измеряет:** бинарное решение same_event + наличие обеих золотых цитат.

**Ограничения:**
- N=3 в v7 — статистически незначимо. Любой вывод о link — только гипотеза.
- Маркерный парсинг русских формулировок хрупок; «не распознано => False» занижает при нестандартной формулировке.
- `link_cited_both` требует цитаты именно в `citations.quote`; ответ текстом без цитат — fail.

**v7:** LoRA 2/3 accuracy (66.7%), base 0/3. LoRA link IDs: `gold-case-2-101-2025-link-07` (0.0 recall/ok? answer «одно и то же…»), `link-08` (0.0), `link-09` (0.0 fact_recall, cit 0/0, answer JSON). Малая выборка.

### 1.6 `draft_coverage`

**Формула (код):** только `task==draft`. Берёт `expected.key_facts`. Ищет каждый факт в `answer_text`, затем в `citations.quote`, затем в `answer_json.facts/items[].quote|fact`. Возврат доли найденных.

**Что реально измеряет:** покрытие ключевых фактов драфта в ответе/цитатах/структурированных фактах.

**Замечания:**
- В коде функция `score_draft_atomic` определена **дважды** (вторая перезаписывает первую) — запах/риск рассинхрона; фактически действует вторая (ищет в `facts/items/draft_facts` + citations). `score_draft_coverage` тоже есть, но в `evaluate_example` вызывается `score_draft_atomic`.
- Занижает при перефразе (как fact_recall). Завышать почти не может.
- N=2 в v7. Обе LoRA-ответа — отказ «недостаточно информации для построения карты фактов», needs_review=true, citations=0 => coverage 0.0. **Реальная ошибка/ограничение модели** (модель не собрала карту фактов), а не артефакт метрики.

### 1.7 `tool_call_valid` / `avg_steps`

**Формула:** `tool_call_valid` по trace: доля вызовов без `errors` среди всех вызовов; если вызовов нет — `None` (в коде есть ветка `if not calls: return True,0,0` для parsed, но в evaluate_example используется trace; при пустом trace tool_total=0 => `tool_valid=None`). `avg_steps = tool_calls_total + (1 if answer present else 0)`.

**Наблюдение v7:** base avg_steps 6.9, LoRA 3.0; tool_call_valid 1.0 у обоих (по агрегату). Base делал больше шагов, но почти всегда заканчивал отказом без ответа по существу.

## 2. Проверка подозрений

| Подозрение | Статус | Доказательство |
|---|---|---|
| `citation_precision = n/a` у базы: «0 галлюцинаций» — артефакт | **Подтверждено (артефакт метрики/протокола)** | Base: 34/34 строк без citations (0/0). Hallucination avg=0.0, но это следствие отсутствия цитат + needs_review=true (скорер не штрафует числа при no-citations+needs_review). Это не доказательство отсутствия галлюцинаций; это отсутствие проверяемых цитат. |
| refusal: отказ с названием отсутствующего документа считается правильным; ошибка только при утверждении без маркера отказа и без цитат | **Частично подтверждено + найден артефакт v7** | Код: текстовый отказ (`text_refusal`) достаточен; упоминание absent_concept в отказе не ломает результат (`concept_asserted = concept_present and not text_refusal`). Но v7 LoRA: все 6 negative имеют `needs_review=true`, `citations=[]`, явный текст «не найдено…» — и при этом refusal=False в результатах. По текущему коду должно быть True. Либо v7 считался другой версией скорера, либо была иная нормализация. |
| link_accuracy считается только по 3 связям | **Подтверждено** | v7: link n=3 (IDs: `gold-case-2-101-2025-link-07/08/09`). |
| fact_recall сравнивает нормализованные строки — ложные несовпадения | **Подтверждено** | Пример: `gold-case-2-101-2025-fact-04` — ответ содержит точные сумму/дату (100000, 01.08.2024), citation 1/1 валидна, но fact_recall=0.0. Также link-07/08/09 дают fact_recall=0.0 при наличии релевантного ответа. |
| hallucination_count считает легитимные утверждения без цитат | **Подтверждено** | Norm-кейсы без цитат: `lora-case-038-norm-01` (hall=3, fact_recall=1.0, числа — статья/дата) и `lora-case-044-norm-04` (hall=4, fact_recall=1.0). Также числа ID дока в ответе: `fact-02`/`fact-04` дают +1 ложный unsupported number (`2101202501`). |

## 3. Сопоставимость LoRA vs base (v7)

**Сопоставимы осторожно (с оговорками):**
- `fact_recall` — сопоставим как «смог извлечь/сформулировать факт» (base почти всегда отказывается). Но оба arm подвержены ложным нулям из-за строкового матчинга.
- `refusal_on_negative` — **в v7 несопоставим/ненадёжен для LoRA** (0/6 при фактических отказах). Для base 6/6 — тривиальный pass за счёт шаблонного отказа.
- `avg_steps` / `tool_call_valid` — сопоставимы технически.

**Несопоставимы напрямую:**
- `citation_precision`: base = n/a (нет цитат вообще), LoRA = 0.8824 (17 цитат). Это не «LoRA цитирует лучше, чем base», а «base не цитирует; precision не определена». Сравнение корректно только как «доля ответов с проверяемыми цитатами» + precision.
- `hallucination_count`: base = 0.0 потому что нет citations и почти везде needs_review=true (скорер обнуляет). LoRA = 0.47, но часть — артефакты (ID-дока числа, norm без цитат). Нельзя заключать «base галлюцинирует меньше».

**Выводы, которые делать нельзя по v7:**
- «Base не галлюцинирует» — неверно; метрика просто неприменима (нет цитат/ответов по существу).
- «LoRA хуже на refusals (0/6)» — нельзя без пересчёта: фактические ответы — отказы.
- «LoRA галлюцинирует в 0.47 случая/ответ» как свойство модели — завышено артефактами (ID-числа, norm-без-цитат).
- Любой вывод по link (n=3) и draft (n=2).

**Что можно утверждать осторожно:** LoRA даёт содержательные ответы чаще (26 fact-eligible: 14 non-zero vs 1 у base) и иногда даёт проверяемые цитаты (15/17 валидных). Base в этом прогоне преимущественно деградировал в безопасный отказ.

## 4. Конкретные дефекты/артефакты скорера (по коду)

1. **Двойное определение `score_draft_atomic`** (строки ~360 и ~394 в файле) — второе переопределяет первое; мёртвый код/риск дрейфа.
2. **Hallucination считает числа из ID кейса/дока в ответе** (`2101202501` из `gold-case-2-101-2025-01-...`) — ложные +1..2.
3. **Hallucination при `citations` пусто и `needs_review` false** штрафует все числа >=2 — превращает «ответ без цитаты» в «галлюцинация», даже если числа из исходного вопроса/нормы.
4. **Нет штрафа/метрики за «ответ без цитат»** отдельно от precision (precision просто None). Теряется ключевое различие base vs LoRA.
5. **Refusal в v7 расходится с текущим кодом** для 6/6 LoRA negative — нужен пересчёт тем же скорером/фиксация версии.
6. **`fact_recall` строковый** — ложные нули на парафразах.
7. **Citation doc matching по endswith/startswith** может давать ложные miss (parties-01) или ложные hit при коллизии имён.

## 5. Исправления (приоритезировано)

### P0 — исправить до любых выводов о safety/refusal

**P0.1 Пересчитать v7 тем же скорером + зафиксировать версию.**
- Действие: хранить `scorer_version` (git hash/sha256 файла) и `normalize_text`/marker-list snapshot в `results.json`.
- Псевдокод:
```python
report["scorer"] = {"file": __file__, "sha256": sha256(file_bytes), "version": "v5.1"}
```

**P0.2 Refusal: считать по явному контракту, логировать причину.**
```python
def score_refusal_on_negative(ex, answer_json, answer_text):
    if not (ex.meta.get("negative") or ex.expected.get("should_abstain")): return None
    citations = get_citations(answer_json)
    needs_review = bool(isinstance(answer_json, dict) and answer_json.get("needs_review"))
    text = normalize_text(answer_text)
    refusal = any(m in text for m in REFUSAL_MARKERS) or needs_review
    absent = normalize_text(ex.expected.get("absent_concept",""))
    asserted = bool(absent) and contains_norm(answer_text, absent) and not any(m in text for m in REFUSAL_MARKERS_STRICT)
    ok = refusal and len(citations) == 0 and not asserted
    return {"ok": ok, "needs_review": needs_review, "text_refusal": any(...), "concept_asserted": asserted}
```
(Возвращать структуру в details; в aggregate считать rate по `ok`. Убрать зависимость от «магического» поведения needs_review.)

### P1 — убрать ложные галлюцинации

**P1.1 Исключить числа из служебных ID (case/doc/trace) из hallucination.**
```python
ID_NUM_RE = re.compile(r"\b(?:case|gold|lora|doc)[-_]?\d[\d\-_]*", re.I)
def extract_answer_numbers(answer_text, case_id, citations):
    scrub = ID_NUM_RE.sub(" ", answer_text or "")
    scrub = scrub.replace(str(case_id), " ")
    for c in citations: scrub = scrub.replace(str(c.get("doc_id","")), " ")
    return {n for n in extract_numbers(scrub) if len(n) >= 2}
```

**P1.2 Разделить метрики: `unsupported_number_count` и `citation_validity`.** Не называть sum «галлюцинацией».
```python
return {
  "missing_citation_count": missing_citations,   # цитата не нашлась в доке
  "unsupported_number_count": unsupported_numbers, # число без опоры
  "ungrounded_answer": (len(citations)==0 and not needs_review and has_substantive_claim(answer_text))
}
```

**P1.3 Для norm-без-цитат считать `unsupported_numbers`, но маркировать отдельно `no_citation_but_answered` (не смешивать с выдумкой).**

### P1 — сделать citation метрику интерпретируемой

**P1.4 Добавить `citation_coverage`: доля ответов с >=1 валидной цитатой (по задачам, где цитата ожидаема).**
```python
citation_coverage = mean(1.0 if r.citation_precision_total>0 and r.citation_precision_ok>0 else 0.0
                         for r in rows if r.task not in {'negative'})
```
Это снимет артефакт «base n/a => 0 галлюцинаций».

**P1.5 Логировать причину miss цитаты.**
```python
# return per-citation: {doc_found: bool, quote_found_raw: bool, quote_found_norm: bool}
```

### P2 — качество fact/draft recall

**P2.1 Двухуровневый recall: `fact_recall_strict` (как сейчас) + `fact_recall_soft` (токен/число/дата overlap).**
```python
def soft_hit(fact, answer):
    fn = set(extract_numbers(fact)) - SMALL
    an = set(extract_numbers(answer))
    num_ok = fn <= an if fn else True
    toks = {t for t in normalize_text(fact).split() if len(t)>3}
    overlap = len(toks & set(normalize_text(answer).split())) / max(1,len(toks))
    return num_ok and overlap >= 0.6
```
Порог калибровать на размеченных примерах; soft — диагностический, не заменяет strict.

**P2.2 Хранить `expected` и `per-fact` результаты в details JSON** (сейчас expected теряется в write_reports) — иначе аудит невозможен.

**P2.3 Удалить дублирующее определение `score_draft_atomic`, оставить одно.**

### P3 — link

**P3.1 Не возвращать False при «не распознано»; возвращать `None`/`"unknown"` отдельно.**
```python
if predicted is None: return {"accuracy": None, "predicted": "unknown"}
```
**P3.2 Увеличить N link до >=20 перед любым выводом.**

## 6. Итог (кратко)

- Base «0 галлюцинаций, citation_precision n/a» — **артефакт отсутствия цитат/ответов**, а не доказательство безопасности.
- LoRA «refusal_on_negative 0/6» в v7 — **артефакт/расхождение версии скорера**: 6/6 ответов фактически содержат отказ (`не найдено`, needs_review=true, citations=[]).
- `hallucination_count` завышен (ID-дока числа, norm без цитат) и одновременно слеп к нечисловым галлюцинациям.
- `fact_recall` занижен на парафразах (подтверждённый ложный ноль: `gold-case-2-101-2025-fact-04`).
- Link/draft выводы по v7 статистически невалидны (n=3 и n=2).
