# V15: целостность key_facts и достижимость strict draft_coverage

Статус: анализ (только чтение данных, без изменения кода и данных).
Дата: 2026-12-08.
Основание: `artifacts/eval_bundle/eval/metrics_v15.py` (`_normalize_text`,
`_score_draft_atomic`), `scripts/kaggle/v15_eval/draft_diagnostics.py`
(`normalize_text`, `fact_coverage`), `docs/evaluation/V15_DRAFT_SCORING_SPEC.md`.

## 1. Вопрос

Подозрение, которое проверялось: `key_facts` могут отсутствовать в исходных
документах дела дословно (быть пересказом), и тогда honest draft почти не
может воспроизвести их целиком, а strict `draft_coverage` сломана по
построению.

Проверено на 18 фактах (9 draft-кейсов x 2) по всем документам соответствующих
дел.

## 2. Данные

| Что | Путь |
|---|---|
| Задания draft с `expected.key_facts` / `gold_docs` | `artifacts/kaggle/v15_bundle/pilot_drtulu/eval.jsonl` |
| Документы дел (`docs[].doc_id` / `docs[].text`) | `artifacts/kaggle/v15_bundle/pilot/cases/<case_id>.json` |
| Ответы v5 (5 вариантов) | `artifacts/kaggle/v15_output_v5/v15/v15_<variant>/results_details.jsonl` |
| Нормализация strict | `artifacts/eval_bundle/eval/metrics_v15.py:415-419` |
| Нормализация диагностики | `scripts/kaggle/v15_eval/draft_diagnostics.py:45-49` |

Схема кейса в pilot-бандле: `{case_id, source, split, meta, docs, reference,
gold_facts, gold_links}`, где `docs` - список `{doc_id, doc_type, filename,
role, source_bytes, text}`. `reference` - текст судебного решения, он **не**
является материалом дела и в поиск факта не включался (проверялся отдельно).
`gold_docs` из eval - это `doc_id` документов, а не имена файлов.

## 3. Метод

Нормализация взята дословно из метрики (в `metrics_v15` и `draft_diagnostics`
она идентична): lowercase, `ё -> е`, схлопывание пробелов, удаление всего,
кроме `[0-9a-zа-я ]`, повторное схлопывание.

Для каждого факта:

1. **raw** - точное вхождение исходной строки в исходный текст документа
   (`str.find`), offset - позиция в исходном тексте.
2. **norm** - точное вхождение `normalize_text(fact)` в `normalize_text(doc)`,
   offset - позиция в нормализованном тексте.
3. **max_common** - длина наибольшего общего дословного фрагмента:
   `difflib.SequenceMatcher(None, norm_fact, norm_doc, autojunk=False)
   .find_longest_match(...)`, максимум по документам дела. Дополнительно
   считалось `matched_ratio = сумма размеров matching blocks / len(norm_fact)`.
4. **overlap** - доля содержательных слов факта (`[а-яa-z]{4,}` после
   нормализации, множество), найденных в `gold_docs`: `|F ∩ G| / |F|`.
5. **numbers** - два варианта извлечения чисел, оба сверены с текстом `gold_docs`:
   - `metric` - `metrics_v15._extract_numbers` (`\d+(?:[.,]\d+)?`, затем только
     цифры): `9 918` распадается на `9` и `918`;
   - `joined` - как в `draft_diagnostics` (`\d[\d\s.,-]*\d|\d`): `9 918` -> `9918`.
6. **doc_id** - сопоставление `gold_docs` с документами кейса через
   `normalize_doc_id` + suffix-правило из `draft_diagnostics.doc_id_matches_gold`.

Классификация:

- **VERBATIM** - нормализованный факт является подстрокой нормализованного
  текста хотя бы одного документа дела;
- **NEAR_VERBATIM** - не VERBATIM, но `overlap(any docs) >= 0.8` или
  `max_common >= max(40, 0.6 * len(norm_fact))`;
- **PARAPHRASE** - иначе.

Проверка на v5: кандидаты строились как в `_score_draft_atomic` (answer_text,
`answer`/`facts`/`items`/`draft_facts` из `<answer>` в `raw` и цитаты), попадание -
та же нормализованная подстрока. В `results_details.jsonl` поле `answer_json`
равно `None`, поэтому JSON ответа извлекался из `raw`.

## 4. Результаты по каждому key_fact

`len` - длина исходной/нормализованной строки; `doc_id @raw / @norm` - документ
и offset первого вхождения; `numbers` - найдено/всего в `gold_docs`;
`verbatim(norm)` - есть ли факт дословно в gold-документе или только в другом.
У всех 18 фактов raw- и norm-вхождения совпали по документу.

| case | doc_fact | len raw/norm | numbers metric / joined | verbatim(norm) | doc_id (raw@ / norm@) | max_common | overlap | class |
|---|---|---|---|---|---|---|---|---|
| lora-case-044 | lora-case-044-draft-06:f0 | 284/274 | 4/4 / 3/3 | да (gold) | lora-case-044-01_claim @772 / @751 | 274 | 1.00 | VERBATIM |
| lora-case-044 | lora-case-044-draft-06:f1 | 76/75 | 0/0 / 0/0 | да (gold) | lora-case-044-05_protocol @976 / @872 | 75 | 1.00 | VERBATIM |
| lora-case-045 | lora-case-045-draft-06:f0 | 299/269 | 6/6 / 4/4 | да (gold) | lora-case-045-01_claim @190 / @183 | 269 | 1.00 | VERBATIM |
| lora-case-045 | lora-case-045-draft-06:f1 | 79/77 | 0/0 / 0/0 | да (gold) | lora-case-045-01_claim @522 / @483 | 77 | 1.00 | VERBATIM |
| gold-case-2-101-2025 | gold-case-2-101-2025-draft-01:f0 | 151/144 | 7/7 / 5/5 | да (gold) | gold-case-2-101-2025-01-исковое-заявление @1912 / @1801 | 144 | 1.00 | VERBATIM |
| gold-case-2-101-2025 | gold-case-2-101-2025-draft-01:f1 | 130/128 | 1/1 / 1/1 | да (gold) | gold-case-2-101-2025-06-возражение-отзыв-ответчика @1510 / @1435 | 128 | 1.00 | VERBATIM |
| lora-case-033 | lora-case-033-draft-01:f0 | 147/146 | 1/1 / 1/1 | да (gold) | lora-case-033-01_claim @812 / @773 | 146 | 1.00 | VERBATIM |
| lora-case-033 | lora-case-033-draft-01:f1 | 202/200 | 0/0 / 0/0 | да (gold) | lora-case-033-05_protocol @326 / @313 | 200 | 1.00 | VERBATIM |
| lora-case-034 | lora-case-034-draft-01:f0 | 197/191 | 5/5 / 5/5 | да (gold) | lora-case-034-01_claim @1521 / @1481 | 191 | 1.00 | VERBATIM |
| lora-case-034 | lora-case-034-draft-01:f1 | 235/227 | 1/1 / 1/1 | да (gold) | lora-case-034-05_protocol @481 / @462 | 227 | 1.00 | VERBATIM |
| lora-case-035 | lora-case-035-draft-01:f0 | 269/264 | 2/2 / 2/2 | да (gold) | lora-case-035-01_claim @241 / @236 | 264 | 1.00 | VERBATIM |
| lora-case-035 | lora-case-035-draft-01:f1 | 278/266 | 4/4 / 4/4 | да (gold) | lora-case-035-05_protocol @646 / @622 | 266 | 1.00 | VERBATIM |
| lora-case-037 | lora-case-037-draft-01:f0 | 257/243 | 4/4 / 4/4 | да (gold) | lora-case-037-01_claim @700 / @661 | 243 | 1.00 | VERBATIM |
| lora-case-037 | lora-case-037-draft-01:f1 | 232/225 | 0/0 / 0/0 | да (gold) | lora-case-037-05_protocol @260 / @248 | 225 | 1.00 | VERBATIM |
| lora-case-038 | lora-case-038-draft-01:f0 | 489/468 | 6/6 / 5/5 | да (gold) | lora-case-038-01_claim @156 / @153 | 468 | 1.00 | VERBATIM |
| lora-case-038 | lora-case-038-draft-01:f1 | 196/191 | 0/0 / 0/0 | да (gold) | lora-case-038-05_protocol @180 / @174 | 191 | 1.00 | VERBATIM |
| lora-case-039 | lora-case-039-draft-01:f0 | 237/229 | 3/3 / 3/3 | да (gold) | lora-case-039-01_claim @375 / @365 | 229 | 1.00 | VERBATIM |
| lora-case-039 | lora-case-039-draft-01:f1 | 174/171 | 0/0 / 0/0 | да (gold) | lora-case-039-05_protocol @704 / @680 | 171 | 1.00 | VERBATIM |

Наблюдения по таблице:

- у 12 фактов есть числа (`n > 0`), и все они найдены в `gold_docs` при обоих
  способах извлечения; у 6 фактов чисел нет (`0/0`, это не провал);
- у всех 18 фактов `matched_ratio = 1.0` и `overlap = 1.0` - факт целиком
  покрыт общими блоками с документом;
- длины фактов: min 76, max 489, среднее 218.4 символа.

## 5. Итоги

| Показатель | Значение |
|---|---|
| Всего фактов | 18 |
| VERBATIM | **18** |
| NEAR_VERBATIM | **0** |
| PARAPHRASE | **0** |
| Дословно в любом документе (norm) | 18/18 |
| Дословно в `gold_docs` (norm) | **18/18** |
| Дословно в любом документе (raw, без нормализации) | 18/18 |
| Дословно в `gold_docs` (raw) | **18/18** |
| Дословно в `reference` (текст решения, не материалы дела) | 0/18 |

Дополнительная сверка: для 14 фактов из 7 кейсов с `meta.source_spans`
offset и doc_id, найденные независимо, совпали со `source_spans` (start/end)
в eval.jsonl - 14/14. У кейсов 044 и 045 `source_spans` нет: их
`target_kind = template_from_materials` («целевой текст собран шаблоном из
цитат»), но и там raw-вхождение точное.

Метаданные объясняют результат: 7 из 9 кейсов собраны правилом
`deterministic_sentence_markers_v2` - key_facts буквально вырезаны из
документов (по одному фрагменту правила `claim_request` и `protocol_position`),
у остальных двух текст собран шаблоном из цитат. То есть key_facts - это
дословные спаны документов, а не пересказ.

## 6. Пересечение с v5

Strict-попадание по вариантам v5 (18 фактов на вариант):

| Вариант | Попаданий | Coverage | Hit'ов на не-VERBATIM фактах |
|---|---|---|---|
| v15_baseline | 2/18 | 0.111 | 0 |
| v15_constrained | 2/18 | 0.111 | 0 |
| v15_evidence_pack | 2/18 | 0.111 | 0 |
| v15_schema | 3/18 | 0.167 | 0 |
| v15_schema_example | 1/18 | 0.056 | 0 |

Все ненулевые попадания (10 штук на 5 вариантов):

- `lora-case-045` - 2/2 (coverage 1.0) в baseline, constrained, evidence_pack,
  schema; оба факта из одного иска. В schema_example - 0/2;
- `lora-case-039` - 1/2 (0.5) в schema;
- `lora-case-033` - 1/2 (0.5) в schema_example;
- остальные 6 кейсов во всех вариантах - 0.

Подтверждается исходное наблюдение: единственный кейс с 1.0 - case-045.
Важное уточнение: в `v15_baseline` case-045 получил 1.0 при `parse_status =
invalid_json`, `citations = 0` и 1464 символах answer_text. То есть strict
coverage засчитала дословно скопированный текст без валидного JSON и без
единой цитаты: метрика не проверяет ни формат, ни опору на документ.

Поскольку не-VERBATIM фактов в наборе нет, «все попадания - на VERBATIM»
верно тривиально и ничего не различает; содержательно видно другое - 15 из 18
фактов не воспроизведены ни разу, хотя все достижимы копированием.

## 7. Вывод: валидна ли strict draft_coverage

**Подозрение не подтвердилось: на этом pilot-наборе метрика не сломана по
построению.** Все 18 key_facts дословно присутствуют в gold-документах (даже
без нормализации), значит 1.0 достижим копированием, и честный драфт не
ограничен отсутствием факта в источниках.

Что при этом верно:

1. **Как проверка целостности фактов** strict валидна: она подтверждает, что
   каждый выбранный факт реально есть в gold-документах, а не выдуман. 18/18 -
   это хороший результат, но он и не мог быть иным: факты нарезаны из
   документов детерминированным правилом (см. `source_spans`).
2. **Как метрика качества драфта** strict слишком груба: она all-or-nothing по
   спанам 76-489 символов, без частичного кредита, без требования цитаты
   (answer_text считается наравне с quote) и без проверки, что цитата взята из
   gold-документа. Нормализация не делает лемматизации, поэтому корректный
   юридический пересказ («взыскать» vs «взыскании») даёт 0.
3. **Как метрика выбора факта** strict вообще ничего не выбирает: выбор фактов
   сделан правилом `deterministic_sentence_markers_v2`, а strict лишь
   подтверждает присутствие. Она не отличает юридически важный факт от
   случайного длинного предложения - любой спан пройдёт одинаково.

Итог: strict coverage - валидный **верхний предел / quote-fidelity gate**, но
не основная метрика сравнения вариантов и не метрика выбора факта. Результат
v5 (только case-045 = 1.0) - это поведение модели (она почти не копирует
длинные спаны целиком), а не недостижимость метрики.

## 8. Какая метрика была бы честной (дизайн, не реализован)

Per-fact atomic + grounded, с сохранением strict как диагностики:

```text
для каждого key_fact:
  numbers      = все числа/суммы/даты факта
  words        = содержательные слова факта
  cited_quote  = цитата ответа, привязанная к doc_id
  doc_hit      = doc_id ∈ gold_docs (сопоставление как normalize_doc_id)
  grounded     = normalize(cited_quote) ⊆ normalize(text(doc_id))

  numbers_recall = |numbers(fact) ∩ numbers(cited_quote ∪ answer)| / |numbers(fact)|
  words_recall   = |words(fact) ∩ words(cited_quote ∪ answer)|    / |words(fact)|
  fragment       = matched chars / len(norm fact)     # SequenceMatcher

  fact_score =
      полный кредит (1.0), если doc_hit и grounded
          и numbers_recall = 1.0 и words_recall >= 0.8 и fragment >= 0.8
      частичный (0.5 * fragment), если doc_hit и grounded и numbers_recall = 1.0
      0, иначе

case_score = mean(fact_score)
```

Публиковать рядом, не смешивая: `strict_quote_fidelity` (текущая
`draft_coverage`), `atomic_grounded_coverage` (выше), `doc_hit_rate`,
`citation_precision`, `hallucination_avg`, `format_ok`. Плюс отдельный
`numbers_recall` и `words_recall` по фактам, чтобы рост одного не маскировал
провал другого. Это сохраняет юридическое требование «каждое существенное
утверждение имеет источник» (doc hit + grounded) и не наказывает за честный
пересказ, который не искажает числа.

## 9. Оговорки

- 9 кейсов, 18 фактов - маленькая выборка; выводы о распределении классов
  ненадёжны, но вопрос «есть ли факты дословно» решён по всем 18.
- Документы пилота - lora/gold кейсы в анонимизированном виде
  (`<ФИО>`, `<АДРЕС>`, `<ДАТА>`); синтетичность разметки не отменяет того, что
  вхождения проверены по фактическим текстам.
- 7 кейсов имеют `adjudication: pending_human` (разметка source_spans ещё не
  подтверждена человеком); 044/045 - `template_from_materials`, тоже без
  ручного подтверждения.
- v5 - один прогон одного бандла; `answer_json` в details отсутствует, JSON
  ответа реконструировался из `raw`, поэтому hit-и v5 - воспроизведение
  метрики, а не её официальный отчёт.
- Извлечение чисел неоднозначно: `metric` разбивает «9 918» на «9» и «918»,
  `joined` - нет. Различие затронуло 4 факта, но при обоих вариантах recall по
  gold_docs полный (например 044:f0 - metric 4/4, joined 3/3).
- В `gold_docs` кейса 045 один и тот же документ указан дважды
  (`lora-case-045-01_claim`) - косметическая особенность разметки.
- Скрипты анализа лежат во временной папке (`.../opencode`), в проект не
  добавлялись; отчёт воспроизводится по описанному методу.
