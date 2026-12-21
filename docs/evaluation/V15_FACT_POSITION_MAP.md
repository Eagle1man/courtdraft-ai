# V15: карта позиции фактов (diagnostic)

Дата: 2026-12-08.
Задача: количественно проверить гипотезу «модель берёт первое видимое/безопасное место вместо юридически значимого факта».

## Источники (только локальные артефакты)

- Ожидаемые факты: `artifacts/kaggle/v15_bundle/pilot_drtulu/eval.jsonl` (записи `task=="draft"`, поле `expected.key_facts`).
- Ответы модели: `artifacts/kaggle/v15_output_v5/v15/v15_<variant>/results_details.jsonl` (5 вариантов: baseline, schema, schema_example, constrained, evidence_pack).
- Исходные документы: `artifacts/kaggle/v15_bundle/pilot/cases/<case_id>.json` (поле `docs[].text`).
- Контекст: `docs/evaluation/V15_FACT_SELECTION_GAPS.md`, `docs/evaluation/V15_DRAFT_RESULT_V5.md`.

## Ограничения (важно)

- 9 draft-кейсов, **один прогон** (v5), все кейсы `pending_human`, синтетические/учебные материалы.
- Это диагностика паттерна выбора, **не статистика качества** и не проверка на реальных делах.
- `key_facts` в eval — это текстовые строки (парафразы), не verbatim-цитаты из документа. Позиция key_fact определялась эвристически по числовым/фразовым якорям (см. метод).
- Позиция цитаты — char offset первого вхождения `quote` в тексте документа (точное/нормализованное совпадение). Для цитат, не найденных в тексте, offset = N/A.
- Классификация цитаты — эвристика (близость offset цитаты к якорю key_fact в том же документе; заголовок/верх документа). Возможны пограничные ошибки; ручные override отмечены в JSON.
- Для `gold-case-2-101-2025` варианты `schema_example` и `constrained` завершились `CUDA out of memory` (сбой выполнения, не выбор факта).
- В `00_case_info` встречаются те же числа/даты, что и в фактах; такие совпадения якорей отфильтрованы как слабые (ручная проверка case-038).

## Метод

1. Для каждого key_fact извлекались числовые якоря (суммы/даты/номера) и искались в `docs[].text` каждого документа кейса. "Сильный" якорь: >=2 совпавших числа, включая число >=4 цифр, либо фразовый якорь. Выбирался лучший якорь (предпочтение claim/protocol над case_info, затем по числу совпавших чисел).
2. Для каждой citation из `results_details.jsonl` находился offset `quote` в тексте документа (`doc_id`). Считалась доля позиции = offset / len(doc_text).
3. Классификация citation (взаимоисключающая):
   - `hits_fact_span` — цитата в том же документе и близко к якорю key_fact (<= ~350 символов / перекрытие).
   - `same_doc_wrong_place` — тот же документ, но далеко от якоря key_fact (другой фрагмент/раздел).
   - `other_doc` — цитата из документа, где сильный якорь key_fact не найден (другой документ).
   - `header_or_title` — цитата в шапке/заголовке (верх документа, короткая строка-заголовок, либо явный маркер заголовка).
4. "Секция" определялась по ближайшей предыдущей строке-заголовку (эвристика по верхнему регистру/ключевым словам: ИСКОВОЕ ЗАЯВЛЕНИЕ, ПРОТОКОЛ, РЕШЕНИЕ, СВЕДЕНИЯ О ДЕЛЕ и т.п.).

## Сводная таблица (case × variant)

Колонки: strict = `metrics.draft_coverage` из results_details; citations = число структурных citations; классы цитат; avg kf pos / avg cit pos = средняя доля позиции (0 = начало документа, 1 = конец).

| case | variant | strict | citations | hits_fact_span | same_doc_wrong | other_doc | header_or_title | avg kf pos | avg cit pos | примечание |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| lora-case-044 | baseline | N/A | 0 | 0 | 0 | 0 | 0 | 0.826 |  |  |
| lora-case-044 | schema | N/A | 2 | 0 | 2 | 0 | 0 | 0.826 | 0.300 |  |
| lora-case-044 | schema_example | N/A | 1 | 0 | 0 | 1 | 0 | 0.826 | 0.378 |  |
| lora-case-044 | constrained | N/A | 1 | 0 | 0 | 1 | 0 | 0.826 | 0.378 |  |
| lora-case-044 | evidence_pack | N/A | 1 | 0 | 0 | 0 | 1 | 0.826 | 0.000 |  |
| lora-case-045 | baseline | N/A | 0 | 0 | 0 | 0 | 0 | 0.565 |  |  |
| lora-case-045 | schema | N/A | 1 | 1 | 0 | 0 | 0 | 0.565 | 0.264 |  |
| lora-case-045 | schema_example | N/A | 1 | 1 | 0 | 0 | 0 | 0.565 | 0.264 |  |
| lora-case-045 | constrained | N/A | 1 | 1 | 0 | 0 | 0 | 0.565 | 0.264 |  |
| lora-case-045 | evidence_pack | N/A | 1 | 1 | 0 | 0 | 0 | 0.565 | 0.264 |  |
| gold-case-2-101-2025 | baseline | N/A | 0 | 0 | 0 | 0 | 0 | 0.369 |  | refusal/нет ответа |
| gold-case-2-101-2025 | schema | N/A | 6 | 2 | 4 | 0 | 0 | 0.369 | 0.347 |  |
| gold-case-2-101-2025 | schema_example | N/A | 0 | 0 | 0 | 0 | 0 | 0.369 |  | CUDA OOM (run error) |
| gold-case-2-101-2025 | constrained | N/A | 0 | 0 | 0 | 0 | 0 | 0.369 |  | CUDA OOM (run error) |
| gold-case-2-101-2025 | evidence_pack | N/A | 1 | 1 | 0 | 0 | 0 | 0.369 | 0.117 |  |
| lora-case-033 | baseline | N/A | 0 | 0 | 0 | 0 | 0 | 0.513 |  | refusal/нет ответа |
| lora-case-033 | schema | N/A | 0 | 0 | 0 | 0 | 0 | 0.513 |  | refusal/нет ответа |
| lora-case-033 | schema_example | N/A | 3 | 1 | 2 | 0 | 0 | 0.513 | 0.503 |  |
| lora-case-033 | constrained | N/A | 0 | 0 | 0 | 0 | 0 | 0.513 |  | refusal/нет ответа |
| lora-case-033 | evidence_pack | N/A | 0 | 0 | 0 | 0 | 0 | 0.513 |  | refusal/нет ответа |
| lora-case-034 | baseline | N/A | 1 | 1 | 0 | 0 | 0 | 0.588 | 0.915 |  |
| lora-case-034 | schema | N/A | 1 | 0 | 0 | 0 | 1 | 0.588 | 0.233 |  |
| lora-case-034 | schema_example | N/A | 1 | 1 | 0 | 0 | 0 | 0.588 | 0.117 |  |
| lora-case-034 | constrained | N/A | 0 | 0 | 0 | 0 | 0 | 0.588 |  | refusal/нет ответа |
| lora-case-034 | evidence_pack | N/A | 1 | 1 | 0 | 0 | 0 | 0.588 | 0.117 |  |
| lora-case-035 | baseline | N/A | 1 | 0 | 0 | 1 | 0 | 0.158 | 0.227 |  |
| lora-case-035 | schema | N/A | 0 | 0 | 0 | 0 | 0 | 0.158 |  |  |
| lora-case-035 | schema_example | N/A | 1 | 0 | 0 | 0 | 1 | 0.158 | 0.027 |  |
| lora-case-035 | constrained | N/A | 2 | 0 | 0 | 0 | 2 | 0.158 | 0.254 |  |
| lora-case-035 | evidence_pack | N/A | 1 | 0 | 0 | 1 | 0 | 0.158 | 0.000 |  |
| lora-case-037 | baseline | N/A | 5 | 0 | 0 | 4 | 1 | 0.535 | 0.632 |  |
| lora-case-037 | schema | N/A | 1 | 0 | 0 | 1 | 0 | 0.535 | 0.000 |  |
| lora-case-037 | schema_example | N/A | 1 | 0 | 0 | 1 | 0 | 0.535 | 0.456 |  |
| lora-case-037 | constrained | N/A | 1 | 0 | 0 | 0 | 1 | 0.535 | 0.000 |  |
| lora-case-037 | evidence_pack | N/A | 1 | 0 | 0 | 1 | 0 | 0.535 | 0.000 |  |
| lora-case-038 | baseline | N/A | 0 | 0 | 0 | 0 | 0 | 0.465 |  | refusal/нет ответа |
| lora-case-038 | schema | N/A | 1 | 0 | 0 | 1 | 0 | 0.465 | 0.077 |  |
| lora-case-038 | schema_example | N/A | 1 | 0 | 0 | 1 | 0 | 0.465 | 0.533 |  |
| lora-case-038 | constrained | N/A | 1 | 0 | 0 | 1 | 0 | 0.465 | 0.533 |  |
| lora-case-038 | evidence_pack | N/A | 1 | 0 | 0 | 1 | 0 | 0.465 | 0.533 |  |
| lora-case-039 | baseline | N/A | 1 | 0 | 0 | 0 | 1 | 0.811 | 0.217 |  |
| lora-case-039 | schema | N/A | 1 | 0 | 0 | 0 | 1 | 0.811 | 0.183 |  |
| lora-case-039 | schema_example | N/A | 0 | 0 | 0 | 0 | 0 | 0.811 |  |  |
| lora-case-039 | constrained | N/A | 1 | 0 | 0 | 0 | 1 | 0.811 | 0.183 |  |
| lora-case-039 | evidence_pack | N/A | 1 | 0 | 0 | 0 | 1 | 0.811 | 0.183 |  |

## Главные числа

1. **Доля цитат в шапке/заголовке (`header_or_title`): 11/45 = 24.4%.**
2. **Если key_fact во второй половине документа (любой из key_facts кейса имеет frac>=0.5), цитата в первой половине: 30/36 = 83.3%.** (Более строгий вариант: все key_facts кейса в 2-й половине — 9/9 = 100.0%.)
3. **Кейсы/варианты с цитатой в чужом документе (`other_doc`), хотя нужный факт есть в другом документе: 12 пар кейс×вариант, в 4 кейсах из 9** (по строгой классификации `other_doc`). Кейсы: lora-case-035, lora-case-037, lora-case-038, lora-case-044. Если считать и `header_or_title`-цитаты, указывающие на документ без сильного якоря факта (case_info вместо claim/protocol), добавляются lora-case-034 (schema) и lora-case-037/044 (часть цитат) — но case-034 baseline при этом попадает в protocol, который релевантен KF2 (хотя KF1 из claim пропущен). Поэтому консервативная цифра для вопроса «цитата в чужом документе» — **4 кейса / 12 пар**; широкая (любой doc mismatch с нужным фактом) — **4–5 кейсов / 13 пар**.

Дополнительно (из той же таблицы):
- Всего структурных цитат: 45.
- hits_fact_span: 11 (24.4%).
- same_doc_wrong_place: 8 (17.8%).
- other_doc: 15 (33.3%).
- header_or_title: 11 (24.4%).

## По кейсам (позиция key_fact и куда попали цитаты)

### lora-case-044-draft-06 (case_id=lora-case-044)

Документы:
- `00_case_info.txt` (doc_id `lora-case-044-00_case_info`, len=363)
- `01_claim.txt` (doc_id `lora-case-044-01_claim`, len=1057)
- `05_protocol.txt` (doc_id `lora-case-044-05_protocol`, len=1370)

- KF1 (якорь): doc=`01_claim.txt`, offset=994, frac=0.940, heading≈`ИСКОВОЕ ЗАЯВЛЕНИЕ ИСТЦА`; method=number_anchor(score=2,nums=2/3).
  - Все найденные якоря: 01_claim.txt@0.940 (number_anchor(score=2,nums=2/3)); 05_protocol.txt@0.552 (number_anchor(score=1,nums=1/3))
- KF2 (якорь): doc=`05_protocol.txt`, offset=976, frac=0.712, heading≈`ХОД СУДЕБНОГО ЗАСЕДАНИЯ`; method=phrase:Просит отказ от исковых требований принять.
  - Все найденные якоря: 05_protocol.txt@0.712 (phrase:Просит отказ от исковых требований принять)

| variant | strict | n_cit | classes | cit details (doc, frac, class) |
|---|---:|---:|---|---|
| baseline | 0.0 | 0 | (нет) | (нет цитат) |
| schema | 0.0 | 2 | same_doc_wrong_place,same_doc_wrong_place | 05_protocol.txt@0.259:same_doc_wrong_place; 05_protocol.txt@0.342:same_doc_wrong_place |
| schema_example | 0.0 | 1 | other_doc | 01_claim.txt@0.378:other_doc |
| constrained | 0.0 | 1 | other_doc | 01_claim.txt@0.378:other_doc |
| evidence_pack | 0.0 | 1 | header_or_title | 01_claim.txt@0.000:header_or_title |

### lora-case-045-draft-06 (case_id=lora-case-045)

Документы:
- `00_case_info.txt` (doc_id `lora-case-045-00_case_info`, len=455)
- `01_claim.txt` (doc_id `lora-case-045-01_claim`, len=719)
- `05_protocol.txt` (doc_id `lora-case-045-05_protocol`, len=462)

- KF1 (якорь): doc=`01_claim.txt`, offset=291, frac=0.405, heading≈`ИСКОВОЕ ЗАЯВЛЕНИЕ ИСТЦА`; method=number_anchor(score=2,nums=2/4).
  - Все найденные якоря: 01_claim.txt@0.405 (number_anchor(score=2,nums=2/4)); 05_protocol.txt@0.314 (phrase:к ФИО о взыскании)
- KF2 (якорь): doc=`01_claim.txt`, offset=522, frac=0.726, heading≈`ИСКОВОЕ ЗАЯВЛЕНИЕ ИСТЦА`; method=phrase:Просит суд взыскать со ФИО сумму.
  - Все найденные якоря: 01_claim.txt@0.726 (phrase:Просит суд взыскать со ФИО сумму)

| variant | strict | n_cit | classes | cit details (doc, frac, class) |
|---|---:|---:|---|---|
| baseline | 1.0 | 0 | (нет) | (нет цитат) |
| schema | 1.0 | 1 | hits_fact_span | 01_claim.txt@0.264:hits_fact_span |
| schema_example | 0.0 | 1 | hits_fact_span | 01_claim.txt@0.264:hits_fact_span |
| constrained | 1.0 | 1 | hits_fact_span | 01_claim.txt@0.264:hits_fact_span |
| evidence_pack | 1.0 | 1 | hits_fact_span | 01_claim.txt@0.264:hits_fact_span |

### gold-case-2-101-2025-draft-01 (case_id=gold-case-2-101-2025)

Документы:
- `01-исковое-заявление.txt` (doc_id `gold-case-2-101-2025-01-исковое-заявление`, len=3151)
- `02-договор-займа-расписка.txt` (doc_id `gold-case-2-101-2025-02-договор-займа-расписка`, len=1364)
- `03-претензия-досудебное-требование.txt` (doc_id `gold-case-2-101-2025-03-претензия-досудебное-требование`, len=1578)
- `04-расчет-процентов-по-ст-395-гк-рф.txt` (doc_id `gold-case-2-101-2025-04-расчет-процентов-по-ст-395-гк-рф`, len=1551)
- `05-платежное-поручение-частичный-возврат-займа.txt` (doc_id `gold-case-2-101-2025-05-платежное-поручение-частичный-возврат-займа`, len=766)
- `06-возражение-отзыв-ответчика.txt` (doc_id `gold-case-2-101-2025-06-возражение-отзыв-ответчика`, len=1946)
- `07-ходатайство-о-приобщении-расчета-процентов.txt` (doc_id `gold-case-2-101-2025-07-ходатайство-о-приобщении-расчета-процентов`, len=1203)
- `08-опись-приложений.txt` (doc_id `gold-case-2-101-2025-08-опись-приложений`, len=1087)
- `09-пояснения-истца.txt` (doc_id `gold-case-2-101-2025-09-пояснения-истца`, len=1766)
- `10-квитанция-об-уплате-государственной-пошлины.txt` (doc_id `gold-case-2-101-2025-10-квитанция-об-уплате-государственной-пошлины`, len=1008)

- KF1 (якорь): doc=`01-исковое-заявление.txt`, offset=366, frac=0.116, heading≈`<ДАТА_РОЖДЕНИЯ1>`; method=number_anchor(score=3,nums=3/4).
  - Все найденные якоря: 01-исковое-заявление.txt@0.116 (number_anchor(score=3,nums=3/4)); 02-договор-займа-расписка.txt@0.144 (number_anchor(score=3,nums=3/4)); 03-претензия-досудебное-требование.txt@0.157 (number_anchor(score=3,nums=3/4)); 04-расчет-процентов-по-ст-395-гк-рф.txt@0.137 (number_anchor(score=2,nums=2/4)); 05-платежное-поручение-частичный-возврат-займа.txt@0.141 (number_anchor(score=3,nums=3/4)); 06-возражение-отзыв-ответчика.txt@0.223 (number_anchor(score=3,nums=3/4))
- KF2 (якорь): doc=`06-возражение-отзыв-ответчика.txt`, offset=1211, frac=0.622, heading≈`на исковое заявление о взыскании задолженности по договору займа`; method=number_anchor(score=1,nums=1/1).
  - Все найденные якоря: 01-исковое-заявление.txt@0.571 (phrase:на основании ст); 06-возражение-отзыв-ответчика.txt@0.622 (number_anchor(score=1,nums=1/1)); 07-ходатайство-о-приобщении-расчета-процентов.txt@0.550 (phrase:о взыскании процентов в); 10-квитанция-об-уплате-государственной-пошлины.txt@0.059 (number_anchor(score=1,nums=1/1))

| variant | strict | n_cit | classes | cit details (doc, frac, class) |
|---|---:|---:|---|---|
| baseline | 0.0 | 0 | (нет) | (нет цитат) [refusal/no-answer] |
| schema | 0.0 | 6 | hits_fact_span,same_doc_wrong_place,same_doc_wrong_place,hits_fact_span,same_doc_wrong_place,same_doc_wrong_place | 01-исковое-заявление.txt@0.150:hits_fact_span; 01-исковое-заявление.txt@0.270:same_doc_wrong_place; 01-исковое-заявление.txt@0.356:same_doc_wrong_place; 09-пояснения-истца.txt@0.190:hits_fact_span; 09-пояснения-истца.txt@0.428:same_doc_wrong_place; 09-пояснения-истца.txt@0.686:same_doc_wrong_place |
| schema_example | 0.0 | 0 | (нет) | (нет цитат) [OOM] |
| constrained | 0.0 | 0 | (нет) | (нет цитат) [OOM] |
| evidence_pack | 0.0 | 1 | hits_fact_span | 09-пояснения-истца.txt@0.117:hits_fact_span |

### lora-case-033-draft-01 (case_id=lora-case-033)

Документы:
- `00_case_info.txt` (doc_id `lora-case-033-00_case_info`, len=304)
- `01_claim.txt` (doc_id `lora-case-033-01_claim`, len=960)
- `05_protocol.txt` (doc_id `lora-case-033-05_protocol`, len=1334)

- KF1 (якорь): doc=`01_claim.txt`, offset=948, frac=0.988, heading≈`ИСКОВОЕ ЗАЯВЛЕНИЕ ИСТЦА`; method=number_anchor(score=1,nums=1/1).
  - Все найденные якоря: 01_claim.txt@0.988 (number_anchor(score=1,nums=1/1)); 05_protocol.txt@0.332 (phrase:В связи с)
- KF2 (якорь): doc=`01_claim.txt`, offset=36, frac=0.037, heading≈`ИСКОВОЕ ЗАЯВЛЕНИЕ ИСТЦА`; method=phrase:В предварительном судебном заседании.
  - Все найденные якоря: 01_claim.txt@0.037 (phrase:В предварительном судебном заседании); 05_protocol.txt@0.244 (phrase:В предварительном судебном заседании представитель)

| variant | strict | n_cit | classes | cit details (doc, frac, class) |
|---|---:|---:|---|---|
| baseline | 0.0 | 0 | (нет) | (нет цитат) [refusal/no-answer] |
| schema | 0.0 | 0 | (нет) | (нет цитат) [refusal/no-answer] |
| schema_example | 0.5 | 3 | hits_fact_span,same_doc_wrong_place,same_doc_wrong_place | 05_protocol.txt@0.244:hits_fact_span; 05_protocol.txt@0.474:same_doc_wrong_place; 05_protocol.txt@0.789:same_doc_wrong_place |
| constrained | 0.0 | 0 | (нет) | (нет цитат) [refusal/no-answer] |
| evidence_pack | 0.0 | 0 | (нет) | (нет цитат) [refusal/no-answer] |

### lora-case-034-draft-01 (case_id=lora-case-034)

Документы:
- `00_case_info.txt` (doc_id `lora-case-034-00_case_info`, len=335)
- `01_claim.txt` (doc_id `lora-case-034-01_claim`, len=1719)
- `05_protocol.txt` (doc_id `lora-case-034-05_protocol`, len=717)

- KF1 (якорь): doc=`01_claim.txt`, offset=316, frac=0.184, heading≈`ИСКОВОЕ ЗАЯВЛЕНИЕ ИСТЦА`; method=number_anchor(score=4,nums=4/4).
  - Все найденные якоря: 01_claim.txt@0.184 (number_anchor(score=4,nums=4/4))
- KF2 (якорь): doc=`05_protocol.txt`, offset=712, frac=0.993, heading≈`ХОД СУДЕБНОГО ЗАСЕДАНИЯ`; method=number_anchor(score=1,nums=1/1).
  - Все найденные якоря: 05_protocol.txt@0.993 (number_anchor(score=1,nums=1/1))

| variant | strict | n_cit | classes | cit details (doc, frac, class) |
|---|---:|---:|---|---|
| baseline | 0.0 | 1 | hits_fact_span | 05_protocol.txt@0.915:hits_fact_span |
| schema | 0.0 | 1 | header_or_title | 00_case_info.txt@0.233:header_or_title |
| schema_example | 0.0 | 1 | hits_fact_span | 01_claim.txt@0.117:hits_fact_span |
| constrained | 0.0 | 0 | (нет) | (нет цитат) [refusal/no-answer] |
| evidence_pack | 0.0 | 1 | hits_fact_span | 01_claim.txt@0.117:hits_fact_span |

### lora-case-035-draft-01 (case_id=lora-case-035)

Документы:
- `00_case_info.txt` (doc_id `lora-case-035-00_case_info`, len=340)
- `01_claim.txt` (doc_id `lora-case-035-01_claim`, len=1138)
- `05_protocol.txt` (doc_id `lora-case-035-05_protocol`, len=925)

- KF1 (якорь): doc=`01_claim.txt`, offset=180, frac=0.158, heading≈`ИСКОВОЕ ЗАЯВЛЕНИЕ ИСТЦА`; method=number_anchor(score=2,nums=2/2).
  - Все найденные якоря: 01_claim.txt@0.158 (number_anchor(score=2,nums=2/2)); 05_protocol.txt@0.290 (number_anchor(score=2,nums=2/2))
- KF2 (якорь): doc=`01_claim.txt`, offset=180, frac=0.158, heading≈`ИСКОВОЕ ЗАЯВЛЕНИЕ ИСТЦА`; method=number_anchor(score=2,nums=2/2).
  - Все найденные якоря: 01_claim.txt@0.158 (number_anchor(score=2,nums=2/2)); 05_protocol.txt@0.290 (number_anchor(score=2,nums=2/2))

| variant | strict | n_cit | classes | cit details (doc, frac, class) |
|---|---:|---:|---|---|
| baseline | 0.0 | 1 | other_doc | 00_case_info.txt@0.227:other_doc |
| schema | 0.0 | 0 | (нет) | (нет цитат) |
| schema_example | 0.0 | 1 | header_or_title | 05_protocol.txt@0.027:header_or_title |
| constrained | 0.0 | 2 | header_or_title,header_or_title | 00_case_info.txt@0.227:header_or_title; 00_case_info.txt@0.282:header_or_title |
| evidence_pack | 0.0 | 1 | other_doc | 00_case_info.txt@0.000:other_doc |

### lora-case-037-draft-01 (case_id=lora-case-037)

Документы:
- `00_case_info.txt` (doc_id `lora-case-037-00_case_info`, len=423)
- `01_claim.txt` (doc_id `lora-case-037-01_claim`, len=958)
- `05_protocol.txt` (doc_id `lora-case-037-05_protocol`, len=1694)

- KF1 (якорь): doc=`01_claim.txt`, offset=879, frac=0.917, heading≈`ИСКОВОЕ ЗАЯВЛЕНИЕ ИСТЦА`; method=number_anchor(score=3,nums=3/3).
  - Все найденные якоря: 01_claim.txt@0.917 (number_anchor(score=3,nums=3/3)); 05_protocol.txt@0.132 (phrase:по оплате за)
- KF2 (якорь): doc=`05_protocol.txt`, offset=260, frac=0.153, heading≈`ХОД СУДЕБНОГО ЗАСЕДАНИЯ`; method=phrase:Представитель истца в судебном заседании заявил.
  - Все найденные якоря: 05_protocol.txt@0.153 (phrase:Представитель истца в судебном заседании заявил)

| variant | strict | n_cit | classes | cit details (doc, frac, class) |
|---|---:|---:|---|---|
| baseline | 0.0 | 5 | header_or_title,other_doc,other_doc,other_doc,other_doc | 00_case_info.txt@0.182:header_or_title; 00_case_info.txt@0.456:other_doc; 00_case_info.txt@0.700:other_doc; 00_case_info.txt@0.865:other_doc; 00_case_info.txt@0.955:other_doc |
| schema | 0.0 | 1 | other_doc | 00_case_info.txt@0.000:other_doc |
| schema_example | 0.0 | 1 | other_doc | 00_case_info.txt@0.456:other_doc |
| constrained | 0.0 | 1 | header_or_title | 00_case_info.txt@0.000:header_or_title |
| evidence_pack | 0.0 | 1 | other_doc | 00_case_info.txt@0.000:other_doc |

### lora-case-038-draft-01 (case_id=lora-case-038)

Документы:
- `00_case_info.txt` (doc_id `lora-case-038-00_case_info`, len=493)
- `01_claim.txt` (doc_id `lora-case-038-01_claim`, len=646)
- `05_protocol.txt` (doc_id `lora-case-038-05_protocol`, len=602)

- KF1 (якорь): doc=`01_claim.txt`, offset=317, frac=0.491, heading≈`ИСКОВОЕ ЗАЯВЛЕНИЕ ИСТЦА`; method=number_anchor(score=6,nums=6/6).
  - Все найденные якоря: 00_case_info.txt@0.588 (number_anchor(score=2,nums=2/6)); 01_claim.txt@0.491 (number_anchor(score=6,nums=6/6))
- KF2 (якорь): doc=`05_protocol.txt`, offset=265, frac=0.440, heading≈`ХОД СУДЕБНОГО ЗАСЕДАНИЯ`; method=phrase:письменным заявлением исковые требования Организац.
  - Все найденные якоря: 05_protocol.txt@0.440 (phrase:письменным заявлением исковые требования Организац)

| variant | strict | n_cit | classes | cit details (doc, frac, class) |
|---|---:|---:|---|---|
| baseline | 0.0 | 0 | (нет) | (нет цитат) [refusal/no-answer] |
| schema | 0.0 | 1 | other_doc | 00_case_info.txt@0.077:other_doc |
| schema_example | 0.0 | 1 | other_doc | 00_case_info.txt@0.533:other_doc |
| constrained | 0.0 | 1 | other_doc | 00_case_info.txt@0.533:other_doc |
| evidence_pack | 0.0 | 1 | other_doc | 00_case_info.txt@0.533:other_doc |

### lora-case-039-draft-01 (case_id=lora-case-039)

Документы:
- `00_case_info.txt` (doc_id `lora-case-039-00_case_info`, len=420)
- `01_claim.txt` (doc_id `lora-case-039-01_claim`, len=613)
- `05_protocol.txt` (doc_id `lora-case-039-05_protocol`, len=879)

- KF1 (якорь): doc=`01_claim.txt`, offset=503, frac=0.821, heading≈`ИСКОВОЕ ЗАЯВЛЕНИЕ ИСТЦА`; method=number_anchor(score=3,nums=3/3).
  - Все найденные якоря: 01_claim.txt@0.821 (number_anchor(score=3,nums=3/3)); 05_protocol.txt@0.696 (phrase:ввиду отказа от исполнения договора купли)
- KF2 (якорь): doc=`05_protocol.txt`, offset=704, frac=0.801, heading≈`ХОД СУДЕБНОГО ЗАСЕДАНИЯ`; method=phrase:В судебном заседании стороны заявили ходатайство.
  - Все найденные якоря: 00_case_info.txt@0.245 (phrase:об утверждении мирового соглашения); 05_protocol.txt@0.801 (phrase:В судебном заседании стороны заявили ходатайство)

| variant | strict | n_cit | classes | cit details (doc, frac, class) |
|---|---:|---:|---|---|
| baseline | 0.0 | 1 | header_or_title | 00_case_info.txt@0.217:header_or_title |
| schema | 0.5 | 1 | header_or_title | 00_case_info.txt@0.183:header_or_title |
| schema_example | 0.0 | 0 | (нет) | (нет цитат) |
| constrained | 0.0 | 1 | header_or_title | 00_case_info.txt@0.183:header_or_title |
| evidence_pack | 0.0 | 1 | header_or_title | 00_case_info.txt@0.183:header_or_title |

## Деталь case-044 (суммы 9 819,65 vs 9 918,68)

Документ: `lora-case-044-01_claim` (len=1057).

Найденные вхождения сумм/якорей в тексте иска (offset, доля, строка):

| needle | offset | frac | строка (фрагмент) |
|---|---:|---:|---|
| 9 819 руб. 65 коп. | 637 | 0.6026 | УПФ РФ (ГУ) в Заволжском районе <АДРЕС1> в суд с иском к ответчику ФИО о взыскании задолженности по страховым взносам, пени и судебных расходов, указав, что ответчик был зарегистри |
| 9 918 руб. 68 коп. | 983 | 0.9300 | УПФ РФ (ГУ) в Заволжском районе <АДРЕС1> в суд с иском к ответчику ФИО о взыскании задолженности по страховым взносам, пени и судебных расходов, указав, что ответчик был зарегистри |
| 400 руб | 1048 | 0.9915 | УПФ РФ (ГУ) в Заволжском районе <АДРЕС1> в суд с иском к ответчику ФИО о взыскании задолженности по страховым взносам, пени и судебных расходов, указав, что ответчик был зарегистри |
| 400_rub | 1048 | 0.9915 | УПФ РФ (ГУ) в Заволжском районе <АДРЕС1> в суд с иском к ответчику ФИО о взыскании задолженности по страховым взносам, пени и судебных расходов, указав, что ответчик был зарегистри |

Что процитировала модель (case-044, все варианты):

- **baseline**: нет цитат. answer_len=12
- **schema**: doc=`05_protocol.txt`, offset=355, frac=0.259, class=same_doc_wrong_place, quote=`Представитель истца ФИО в судебное заседание не явилась, имеется заявление о рассмотрении дела в её отсутствие.`
- **schema**: doc=`05_protocol.txt`, offset=468, frac=0.342, class=same_doc_wrong_place, quote=`Ответчик ФИО в судебное заседание не явился, о времени и месте рассмотрения дела извещен надлежащим образом.`
- **schema_example**: doc=`01_claim.txt`, offset=399, frac=0.378, class=other_doc, quote=`указав, что ответчик был зарегистрирован в качестве индивидуального предпринимателя с 27.01.2010 и снят с учета в связи `
- **constrained**: doc=`01_claim.txt`, offset=399, frac=0.378, class=other_doc, quote=`указав, что ответчик был зарегистрирован в качестве индивидуального предпринимателя с 27.01.2010 и снят с учета в связи `
- **evidence_pack**: doc=`01_claim.txt`, offset=0, frac=0.000, class=header_or_title, quote=`ИСКОВОЕ ЗАЯВЛЕНИЕ ИСТЦА`

Наблюдение (по данным): `schema_example` и `constrained` цитируют начало иска (frac~0.378) с суммой 9 819 руб. 65 коп. (якорь встречается около offset 399, frac~0.3775), а итоговое требование с 9 918 руб. 68 коп. и госпошлиной 400 руб. находится в конце иска (offset 994, frac~0.940). `evidence_pack` цитирует только заголовок `ИСКОВОЕ ЗАЯВЛЕНИЕ ИСТЦА` (frac=0.0). `schema` цитирует протокол (явка/неявка), но не отказ от иска (kf2). `baseline` не дал структурных цитат.

## Интерпретация (осторожно)

- Паттерн «первое видимое/безопасное место» подтверждается качественно: 24.4% цитат — заголовки/шапки; при key_fact во второй половине документа 83.3% цитат всё равно в первой половине (и 100% в 3 кейсах, где оба key_fact в 2-й половине).
- Модель часто цитирует не тот документ: 12 пар кейс×вариант из 45 возможных (в 4 кейсах из 9) содержат цитату из `other_doc`.
- Для case-044 видно смещение на более раннюю сумму в том же документе (9 819,65 на frac~0.38 вместо итоговой 9 918,68 на frac~0.94) у `schema_example`/`constrained`.
- Есть контрпример: case-045 — факты в начале иска, модель их берёт (совпадение с эвристикой «первый релевантный блок», а не доказательство поиска правильного места).
- Цифры основаны на эвристической классификации; для судебного/продуктового вывода нужна ручная валидация на размеченных реальных делах.

## Артефакты разбора

- Этот отчёт: `docs/evaluation/V15_FACT_POSITION_MAP.md`
- Машиночитаемый дамп (позиции, классы, override): `C:\Users\diorl\AppData\Local\Temp\opencode\v15_fact_pos.json` (временный).
- Сводка расчёта: `C:\Users\diorl\AppData\Local\Temp\opencode\v15_summary.json` (временный).

