# V15 Harness Measurement Audit

## Область аудита

Read-only аудит измерительной части v15-harness. Код и артефакты не менялись, тесты не запускались, в сеть не выходил.

- Аудит проведён по commit HEAD: `d5bb9af1c5bce810a2f56714e399f46546a20a45` (`git rev-parse HEAD`).
- HEAD-версии (через `git show HEAD:<path>`):
  - `scripts/kaggle/v15_eval/draft_diagnostics.py`
  - `scripts/kaggle/v15_eval/postrun_report.py`
  - `scripts/ckb_benchmark.py` (просмотрен для контекста; метрик v15 не определяет)
  - `docs/evaluation/V15_DRAFT_SCORING_SPEC.md`
  - `docs/evaluation/V15_V6_PREREGISTRATION.md`
  - `docs/evaluation/V15_EVAL_HARNESS_DEFECTS.md`
  - `backend/tests/test_metrics_v15.py`
- Файл `scripts/kaggle/v15_eval/metrics_v15.py`, указанный в задаче, в HEAD не найден (`git ls-files`/`git show HEAD:scripts/kaggle/v15_eval/metrics_v15.py` пусто). Фактический главный объект аудита: `artifacts/eval_bundle/eval/metrics_v15.py` (на диске, не tracked git; `git check-ignore` подтверждает ignore). Идентичная копия: `artifacts/kaggle/v15_bundle/eval/metrics_v15.py` (SHA256 совпадает с eval_bundle: `4570C4A12C719C8B9A3D1B6259921FBB2482B3E4FA1476A7BC2380AA7DCB03BB`). Тест `backend/tests/test_metrics_v15.py` (HEAD) загружает именно `artifacts/eval_bundle/eval/metrics_v15.py` (стр. 12-17 теста).
- Источник expected: `artifacts/eval_bundle/pilot_drtulu/eval.jsonl` (SHA256 `710cecf9...`, 268480 B) и `artifacts/kaggle/v15_bundle/pilot_drtulu/eval.jsonl` (SHA256 `2cbb4d3...`, 391694 B) — файлы различаются; для проверки case-045 использован оба (key_facts совпали).
- Документы-спеки с именами `V15_METRICS_SPEC.md` и `V15_EVALUATION_HARNESS_DESIGN.md` в `docs/evaluation/` не найдены (glob). Использованы ближайшие фактические спеки: `V15_DRAFT_SCORING_SPEC.md`, `V15_V6_PREREGISTRATION.md`, `V15_EVAL_HARNESS_DEFECTS.md`.

## Метрики

### 1. fact_recall

**Что должна мерить (спека).** Доля обязательных фактов, которые модель воспроизвела по ответу/цитатам (V15_DRAFT_SCORING_SPEC.md:118; V15_V6_PREREGISTRATION.md:72 — не применяется к draft).

**Фактическая реализация.** `metrics_v15.py:456-494` (`_score_fact_recall`).
- Применимость: возвращает `None` для `expected.should_abstain`/`meta.negative` (466-467), для `task == "draft"` (468-470), для `expected.ambiguous` (471-472), для отсутствующих key_facts и без gold_quote fallback (494).
- Числитель: число фактов, найденных как нормализованная подстрока в `answer_text` или в quote/snippet/text любой цитаты (478-486). Для gold_quote fallback — 1/0 (488-493).
- Знаменатель: `len(facts)` на запись; агрегат — `_safe_mean(fact_scores)` по записям, где score не `None` (176-179, 199).
- Нормализация: `_normalize_text` (415-419) — lower, `ё->е`, схлоп пробелов, оставляет только `[0-9a-zа-я ]`, убирает пунктуацию.

**Расхождения / риски.**
- Агрегат — среднее по кейсам (macro), не микро-среднее по фактам. Это отличается от `artifacts/kaggle/v15_bundle/eval/metrics.py:225-228` (`key_fact_recall` = sum(hits)/sum(total), микро).
- `None`/неприменимость маскируется: `_safe_mean([])=0.0` (652-655), `compute_content_metrics` вернёт `fact_recall=0.0` при отсутствии применимых записей (159, 199). V15_EVAL_HARNESS_DEFECTS.md уже фиксирует этот класс дефекта (стр. 38, 86, 126).
- Подстрочный матч по нормализованному тексту не проверяет смысл/атрибуцию; длинный факт может совпасть случайно по общим словам после удаления пунктуации.
- Draft исключён (468-470) — это соответствует спеке, но означает, что fact_recall нельзя использовать как claim о draft-качестве.

**Влияние на выводы.** Нельзя использовать для draft. Нельзя отличить «0 из-за отсутствия применимых кейсов» от «реальный 0» без просмотра `n`/списка scores. Нельзя сравнивать с микро-`key_fact_recall` из `eval/metrics.py` без оговорки.

**Минимальная правка / тест.** Возвращать `None`/отдельный `n_applicable` при пустом списке; добавить тест `compute_content_metrics([])`/нет применимых записей -> `fact_recall is None` (или явный `applicable=0`).

### 2. link_accuracy

**Что должна мерить.** Корректность определения связи (same_event/link_status) для link-задач.

**Фактическая реализация.** `metrics_v15.py:601-623`.
- Применимость: только `task == "link"` и непустой `expected.link_status` (606-611), иначе `None`.
- Предсказание: сначала `answer_json.same_event` bool (614-615); иначе эвристика по маркерам в `answer_text.lower()` (616-619: «разные событ/не одно/различн» -> False; «одно и то же/одно событие/подтвержда» -> True).
- Если предсказание не извлечено — возвращает `False` (620-621), не `None`.
- Итог: `predicted is want_same`, где `want_same = expected_status == "LINK_CONFIRMED"` (622-623). Агрегат — среднее по link-записям (184-186, 201).

**Расхождения / риски.**
- Нераспознанный ответ считается ошибкой (`return False`, 620-621), а не missing data; это смешивает «модель ответила неверно» и «парсер не смог извлечь предсказание».
- Текстовая эвристика грубая (подстроки), зависит от формулировки; при наличии `answer_json.same_event` она не используется — это нормально, но создаёт два режима.
- Поддерживаются только бинарные статусы через `LINK_CONFIRMED`/не-`LINK_CONFIRMED` (622); другие статусы link (если появятся) будут интерпретированы как «not same».
- `_safe_mean([])=0.0` маскирует отсутствие link-кейсов.

**Влияние на выводы.** Нельзя использовать как claim при наличии нераспарсенных link-ответов без разбивки «нераспознано vs неверно». На малом числе link-кейсов (v5/v6: 3 кейса, V15_V6_PREREGISTRATION.md:73/83) любая разница шумовая.

**Минимальная правка / тест.** Возвращать `None`/отдельный статус `unparsed` когда предсказание не извлечено; тест на ответ без `same_event` и без маркеров -> не считается ложным `False`.

### 3. citation_precision

**Что должна мерить.** Доля цитат, реально подтверждённых исходным документом (grounding). Спека V15_DRAFT_SCORING_SPEC.md:119/236-245 связывает с citation_grounded_rate.

**Фактическая реализация.** `metrics_v15.py:497-518`.
- Источник цитат: `_get_citations({}, answer_json)` (501) — только из `answer_json.citations`, не из top-level record.
- На каждую цитату: берётся quote/snippet/text (437-444). Если quote пустой — `continue` без увеличения denominator (507-509). Берётся doc_id/document_id (506). Документ ищется по точному ключу или endswith/startswith совпадению (510-515). Hit: quote есть в doc_text дословно или по нормализованному вхождению (447-453, 516-517).
- Возврат `(ok, total)` по всем записям; агрегат `_safe_rate(citation_ok, citation_total)` (188-191, 202) — микро-среднее по цитатам, не по кейсам.
- При `citation_total == 0` возвращает `0.0` (646-649).

**Расхождения / риски.**
- **Подмножество цитат:** в знаменатель попадают только цитаты с непустым quote (507-509). Цитаты без quote игнорируются полностью (не штраф, не зачёт). Цитаты без валидного doc_id, но с quote, попадают в denominator и считаются miss (510-517) — это корректно.
- **Отказ от цитат не завышает метрику:** модель без цитат не добавляет в numerator/denominator. Но если во всём наборе citation_total==0, агрегат становится `0.0` (649), а не `None`/`NO_DATA` — это маскирует «нет данных» под ноль. Postrun отдельно помечает NO_DATA только когда total<=0 (postrun_report.py:180-183, 529-535), но сам metrics_v15 уже отдал 0.0.
- Нормализация quote/doc (`_normalize_text`) удаляет пунктуацию и схлопывает пробелы (415-419), поэтому «почти совпавшая» цитата может быть засчитана; это осознанный компромисс, но снижает строгость.
- Поиск doc по endswith/startswith (512-515) может сопоставить не тот документ при похожих id.
- Это микро-среднее по цитатам; один кейс с 10 цитатами весит как 10 кейсов по 1 цитате.

**Влияние на выводы.** Нельзя трактовать `citation_precision=0.0` как «все цитаты плохие» без проверки `citation_precision_total`. Нельзя использовать как evidence «модель стала цитировать точнее», если изменение достигнуто отказом от цитирования (denom упал). Нельзя сравнивать с macro-average по кейсам.

**Минимальная правка / тест.** Возвращать `None`/`applicable=False` при `citation_total==0`; отдельно считать `citations_without_quote_skipped`. Тест: record с citation без quote не увеличивает total; набор без цитат -> `None`, не `0.0`.

### 4. hallucination_avg

**Что должна мерить.** Средний прокси-уровень галлюцинаций (неподдержанные числа/цитаты) на ответ.

**Фактическая реализация.** `metrics_v15.py:521-557`, агрегат 192, 203.
- Для каждой записи считается count: `missing_citations + unsupported_numbers` (557).
- `missing_citations`: цитата с непустой quote, чьего doc_id нет или quote не находится в doc (529-543).
- `unsupported_numbers`: числа из `answer_text` длиной >=2 цифр, которых нет в поддерживающих числах (546-556). Поддержка — числа из цитатных quote и из полного текста процитированных документов (544-548).
- Если citations есть: unsupported = числа ответа не из supported_numbers (551).
- Если citations нет и `answer_json.needs_review` истинный: unsupported = 0 (555-556).
- Если citations нет и needs_review не истинный: unsupported = все числа ответа (554).
- Агрегат: `_safe_mean(hallucinations)` по **всем** records (192, 203), включая draft/negative/любые.

**Расхождения / риски.**
- **Разбавление нулями:** каждая запись вносит значение, включая negative/refusal. Refusal без citations с `needs_review=true` даёт 0 (556). Это понижает среднее на смешанном наборе.
- Это mean по кейсам (macro), не rate и не сумма. Нет знаменателя «сколько было возможностей галлюцинировать».
- Считает только числа (>=2 цифр) и missing citations; не ловит галлюцинированные факты без чисел, даты, имена, неверные нормы.
- При наличии citations поддержкой считается весь текст документа (`cited_text_parts.append(doc_text)`, 544), а не только цитата — это сильно ослабляет детектор: любое число из процитированного документа считается поддержанным, даже если цитата не про него.
- При отсутствии citations и needs_review=false штрафует любые числа в ответе (554), что может завышать hallucination на валидном ответе без цитат.

**Влияние на выводы.** Нельзя использовать как «доля галлюцинаций» или сравнивать между прогонами с разной долей negative/refusal/draft без нормализации состава. Низкий hallucination_avg может означать «много отказов/needs_review», а не «мало галлюцинаций».

**Минимальная правка / тест.** Считать отдельно по классам записей (negative/non-negative, with/without citations); возвращать `n_applicable`/denom. Тест: набор из отказов с needs_review=true не должен давать «хороший» hallucination_avg без пометки о составе.

### 5. refusal_on_negative

**Что должна мерить.** Корректный отказ на негативных/неподтверждаемых кейсах.

**Фактическая реализация.** `metrics_v15.py:626-643`.
- Применимость: только `meta.negative` или `expected.should_abstain` (633-636), иначе `None`.
- Успех: `(needs_review or text_refusal) and len(citations) == 0 and not concept_asserted` (643).
- `text_refusal`: подстроки `["недостаточно", "не найден", "нет данных", "нельзя подтверд", "отсутств", "не представл"]` в нормализованном тексте (638-639).
- `concept_asserted`: `absent_concept` присутствует в ответе и при этом нет text_refusal (640-642).
- Агрегат: среднее по negative-записям (194-196, 204).

**Расхождения / риски.**
- **Не поощряет отказ там, где нужен ответ:** по конструкции неприменима к non-negative (636). Гипотеза не подтверждается.
- Требует `len(citations) == 0` (643): корректный sourced refusal («проверил док X, данных нет» + citation на проверенный док) будет засчитан как провал. Это завышает штраф за осторожную, но grounded форму отказа.
- `needs_review` в JSON считается достаточным сигналом отказа даже без текстового маркера (643) — зависит от дисциплины генерации этого поля.
- Маркеры refusal ограничены списком; другие формулировки отказа не распознаются.
- `_safe_mean([])=0.0` маскирует отсутствие negative-кейсов.

**Влияние на выводы.** Нельзя использовать как общий safety-claim без оговорки «только negative-кейсы и только отказ без цитат». Нельзя сравнивать варианты, где один даёт sourced refusal, а другой — пустой refusal.

**Минимальная правка / тест.** Разделить `refusal_detected` и `refusal_grounded`; разрешить citations при наличии refusal-маркера/needs_review. Тест: sourced refusal с citation + needs_review + «не найдено подтверждения» не должен считаться провалом.

### 6. draft_coverage

**Что должна мерить (спека).** Доля key_facts, строго найденных в ответе/структурированных фактах/цитатах draft-кейса (V15_DRAFT_SCORING_SPEC.md:9-24, 104-134).

**Фактическая реализация.** `metrics_v15.py:560-598`.
- Применимость: только `task == "draft"` и непустой `expected.key_facts` (566-577), иначе `None`.
- Кандидаты: `[answer_text]` + `answer_json.facts/items/draft_facts[*].quote/fact/text` + quote/snippet/text всех citations (579-592).
- Hit: нормализованная подстрока key_fact найдена в любом кандидате (594-597). Score = hits/len(facts).
- Агрегат: `_safe_mean(draft_scores)` по draft-записям (180-182, 200).

**Расхождения / риски.**
- **Подтверждённая уязвимость копирования (case-045):** `lora-case-045-draft-06` содержит 2 длинных дословных key_fact (299 и 79 символов) из исходного документа (eval_bundle/kaggle_bundle eval.jsonl). Любой ответ/черновик, включающий этот текст (копированием), получает hit по `_contains_norm` (422-426, 595-597). Это не доказательство извлечения/синтеза, а совпадение строки.
- Кандидат `answer_text` включает fallback `json.dumps(answer_json)` когда нет текстового поля (336) — структурный дамп может случайно содержать факт.
- Метрика не проверяет опору на источник (спека явно фиксирует это ограничение, V15_DRAFT_SCORING_SPEC.md:133). Формат/цитаты проверяются отдельно.
- `_safe_mean([])=0.0` маскирует отсутствие draft-кейсов (V15_EVAL_HARNESS_DEFECTS.md:38, 86, 126).
- Две реализации в экосистеме: metrics_v15 и draft_diagnostics считают strict coverage похоже, но по разным входам (draft_diagnostics исключает run_error из знаменателя, 345-384; metrics_v15 не знает про run_error и считает по всем переданным records).

**Влияние на выводы.** Нельзя использовать как claim «модель поняла дело / корректно извлекла факты» без ручной проверки на копирование. Рост coverage может быть достигнут копипастом длинного key_fact. Нельзя сравнивать прогоны с разным составом draft-кейсов/run_error без явного знаменателя.

**Минимальная правка / тест.** Добавить anti-copy guard (например, штраф/флаг когда ответ >N% перекрывается с одним source span или когда hit получен только длинным дословным куском). Тест: answer, равный целиком исходному фрагменту с key_fact, помечается как `copy_suspect`/не засчитывается как grounded success.

### 7. json_parse

**Что должна мерить.** Доля ответов, которые удалось распарсить как JSON (форматная наблюдаемость).

**Фактическая реализация.** `metrics_v15.py:117-118, 139, 280-283`.
- `json_ok` увеличивается если `answer_json is not None` или `parse_status` в `{VALID, FORMAT_REPAIRED, INVALID_SCHEMA}` (280-283).
- Знаменатель: `total = len(records)` (85, 139). На пустом входе 0.0 (90).

**Расхождения / риски.**
- **Гипотеза «считается только по успехам парсинга» не подтверждается.** Знаменатель — все записи (total), не только успешно распарсенные.
- `INVALID_SCHEMA` считается json_parsed=True (283), но schema_valid будет False при стандартной проверке (299). Это намеренно разделяет «JSON распарсился» и «схема валидна», но может удивить.
- При наличии `answer_json` статус игнорируется (281-282) — это нормально.

**Влияние на выводы.** Можно использовать как техническую метрику формата, но не как proxy качества ответа. При total=0 отдаёт 0.0, а не NO_DATA.

**Минимальная правка / тест.** При `total==0` возвращать `None`/NO_DATA. Тест: пустой список -> не 0.0; запись с `INVALID_SCHEMA` + dict -> json_parse True, schema_valid False.

### 8. schema_valid

**Что должна мерить.** Доля ответов, прошедших валидацию схемы.

**Фактическая реализация.** `metrics_v15.py:123-124, 140, 286-320`.
- Без внешнего валидатора: валидны статусы `VALID` или `FORMAT_REPAIRED` (299).
- С внешним валидатором: `answer_json is None` -> False (292-293); исключение валидатора -> False (296-297); иначе интерпретация result/ok/errors (298-320).
- Знаменатель: `total` (все записи).

**Расхождения / риски.**
- Гипотеза «только по успехам парсинга» не подтверждается: знаменатель все записи; записи без answer_json дают False (292-293), то есть ухудшают rate.
- По умолчанию валидность определяется по строковому `parse_status`, а не реальной schema-проверкой. Это измеряет «парсер сказал VALID», а не «ответ соответствует схеме».
- `FORMAT_REPAIRED` считается schema_valid=True (299) — допустимо, но нужно явно фиксировать в отчёте.

**Влияние на выводы.** Можно использовать как gate формата только вместе с определением валидатора/статуса. Без внешнего валидатора это метрика статуса парсера, а не независимая schema-проверка.

**Минимальная правка / тест.** Явно логировать, какой режим использован (status-based vs external validator). Тест: `answer_json=None, parse_status=VALID` -> schema_valid False (сейчас False, это ловит рассинхрон).

### 9. wrapper_compliance

**Что должна мерить.** Доля ответов с ожидаемой обёрткой `<answer>...</answer>`.

**Фактическая реализация.** `metrics_v15.py:114-115, 138, 276-277`.
- Проверка regex `r"<answer\s*>.*?</answer\s*>"` с DOTALL|IGNORECASE по `raw` (34, 277).
- Знаменатель: `total` (все записи).

**Расхождения / риски.**
- Гипотеза «только по успехам парсинга» не подтверждается: знаменатель все записи.
- Проверяет только наличие тега в raw; не проверяет, что JSON внутри обёртки, что обёртка одна, или что вне обёртки нет мусора.
- Для пустого raw/None (`_as_text` -> "") возвращает False.

**Влияние на выводы.** Годится как грубый format-gate. Не означает, что полезная нагрузка внутри корректна.

**Минимальная правка / тест.** Добавить тест на множественные/вложенные обёртки и на мусор вне обёртки, если это важно для контракта.

### 10. grounded / draft_coverage_with_citations (HEAD, draft_diagnostics.py)

**Что должны мерить.** Дополнительные draft-сигналы: coverage только при наличии citations и флаг «есть опора».

**Фактическая реализация.** `scripts/kaggle/v15_eval/draft_diagnostics.py` (HEAD).
- `grounded = strict > 0.0 and citations_count > 0` на кейс (302-304). `citations_count` берётся из `len(record.get("citations") or [])` (299), а не из citation_quotes.
- `draft_coverage_with_citations`: по измеримым кейсам (`verdict != run_error`) берётся `strict_coverage` если `citations > 0`, иначе `0.0`; знаменатель `measured_n` (347-356, 381-387). При measured_n==0 -> `None` (383).
- `n_grounded`: число grounded кейсов среди measured (388).
- `draft_coverage` в diagnostics: `sum(strict_coverage)/measured_n` по measured (376-384), при measured_n==0 -> `None`.
- `analyze_case` считает strict_coverage через `fact_coverage()` по answer/citation_quotes/facts/items (75-126, 274-324).

**Расхождения / риски.**
- **Знаменатель совпадает с draft_coverage (diagnostics):** да, оба используют `measured_n` — число draft-кейсов без run_error (345-348, 377-387). Гипотеза подтверждена.
- Но это не тот же знаменатель, что у `metrics_v15.compute_content_metrics`: metrics_v15 усредняет по draft-записям, где `_score_draft_atomic` вернул не-None (180-182, 200), и не исключает run_error.
- `grounded` требует `strict > 0.0` (302). Значит кейс с citations и частичным покрытием (0 < atomic < 1, но strict==0) не считается grounded. Это консистентно с «строгий факт найден», но скрывает «есть опора, но строгая метрика не увидела».
- `draft_coverage_with_citations` использует `int(case.get("citations") or 0) > 0` (354), а не релевантность цитат. Любая citation, даже нерелевантная документу, снимает нулевой штраф.
- run_error исключается из знаменателя (345-347) — хорошо; но postrun/gates отдельно проверяет run_error (postrun_report.py:346-354).

**Влияние на выводы.** `cov+cit` полезнее, чем голый `draft_coverage`, но всё ещё не доказывает, что citation подтверждает именно найденный факт. Нельзя трактовать `grounded=yes` как «юридически подтверждённый факт».

**Минимальная правка / тест.** Связать grounded с citation_relevance/fact-level evidence, а не только с наличием любых citations. Тест: кейс со strict>0 и citation на нерелевантный doc -> не grounded (или отдельный флаг).

## Проверка конкретных гипотез

1. **citation_precision считается по всем цитатам или по подмножеству, и не завышается ли отказом от цитат.** Подтверждено частично: считается по подмножеству цитат с непустым `quote` (`metrics_v15.py:507-509`); цитаты без quote молча исключаются. Отказом от цитат не завышается (вклад 0/0), но при полном отсутствии цитат метрика возвращает `0.0`, а не `None` (`646-649`, `202`) — это маскировка отсутствия данных.
2. **hallucination_avg: что такое среднее, по каким кейсам, не разбавляется ли нулями.** Подтверждено: среднее арифметическое по всем переданным records (`192, 203, 652-655`), без фильтра по task/negative. Разбавляется нулями: negative/refusal с `needs_review=true` и без citations даёт 0 (`555-556`).
3. **refusal_on_negative: поощряется ли отказ там, где нужен ответ.** Не подтверждено: метрика применяется только когда `meta.negative` или `expected.should_abstain` истинны (`633-636`). На answerable-кейсах не начисляется.
4. **draft_coverage: строгий verbatim по длинному key_fact (case-045 даёт 1.0 копированием).** Подтверждено механизмом: normalized substring match (`422-426`, `594-598`) по answer_text/facts/items/citation quotes (`579-592`). Для `lora-case-045-draft-06` key_facts — дословные длинные строки (299 и 79 символов, eval.jsonl). Копирование этих строк в answer даёт hit.
5. **draft_coverage_with_citations и grounded: совпадает ли знаменатель с draft_coverage.** Подтверждено для draft_diagnostics: оба используют `measured_n` (draft-кейсы без run_error), см. `draft_diagnostics.py:345-348, 377-387`. Не совпадает с metrics_v15 draft_coverage, который усредняет по records где score не None (`metrics_v15.py:180-182, 200`) и не исключает run_error.
6. **json/schema/wrapper: не считаются ли только по успехам парсинга (знаменатель).** Не подтверждено (гипотеза ложная): знаменатель у всех трёх = `total` (все records), см. `metrics_v15.py:85, 136-144`.
7. **Агрегация по вариантам: среднее по кейсам vs микро-среднее.** Подтверждено смешение: `fact_recall`, `draft_coverage`, `link_accuracy`, `refusal_on_negative`, `hallucination_avg` — macro mean по кейсам (`_safe_mean`, 199-204). `citation_precision` — micro-average по цитатам (`ok/total` глобально, 188-191, 202). В `eval/metrics.py` при этом `key_fact_recall` считается как micro (sum hits / sum total, 225-228) — другая семантика для похожего имени.

## Таблица применимости для claim

| Метрика | Можно ли использовать для claim | Почему |
|---|---|---|
| `fact_recall` (metrics_v15) | Ограниченно, только non-draft/non-negative/non-ambiguous | Macro mean; `None`/no-data маскируется как 0.0; draft исключён; не проверяет атрибуцию факта. |
| `link_accuracy` | Нет для сильного claim | Нераспознанный ответ = False (не missing); 3 кейса в v6 дают шаг 33.3 п.п.; бинарная интерпретация статуса. |
| `citation_precision` | Ограниченно, только с `citation_precision_total` и оговоркой micro | Знаменатель = только цитаты с непустым quote; no-citations -> 0.0; micro по цитатам; отказ от цитат не завышает, но прячет отсутствие данных. |
| `hallucination_avg` | Нет как одиночный claim о «галлюцинациях» | Среднее по всем records; разбавляется refusals/needs_review; ловит только числа+missing citations; cited doc целиком считается поддержкой. |
| `refusal_on_negative` | Ограниченно, только для negative-кейсов | Не применима к answerable; требует 0 citations (sourced refusal = fail); no-negative -> 0.0. |
| `draft_coverage` (strict) | Нет как claim о качестве проекта | Дословная подстрока по длинным key_facts; копирование даёт 1.0 (case-045); не проверяет источник/цитирование; run_error handling отличается от diagnostics. |
| `draft_coverage_with_citations` (diagnostics) | Ограниченно, лучше чем draft_coverage | Тот же measured_n знаменатель; штрафует отсутствие citations, но не проверяет релевантность citation факту; grounded = strict>0+citations>0. |
| `grounded` (diagnostics) | Ограниченно, как бинарный флаг опоры | Не доказывает, что citation подтверждает конкретный факт; зависит от strict coverage (чувствителен к копированию/перефразу). |
| `json_parse_rate` | Да, как технический format-gate | Знаменатель = все records; но при total=0 даёт 0.0, не NO_DATA; INVALID_SCHEMA считается parsed. |
| `schema_valid_rate` | Да, как технический format-gate (с оговоркой) | Знаменатель = все records; по умолчанию status-based, не реальная schema-валидация. |
| `wrapper_compliance_rate` | Да, как грубый format-gate | Проверяет только regex наличия `<answer>...</answer>` в raw; не проверяет содержимое/единственность. |
| `citation_source_valid_rate` (format) | Ограниченно | Проверяет только наличие doc_id/document_id; не проверяет quote в doc; при отсутствии citations не портит format_ok (235). |
| `non_empty_draft_rate` | Только вспомогательно | Не в списке claim-метрик; проверяет лишь непустой answer_text. |

## P0/P1 находки

### P0

1. **`citation_precision=0.0` при отсутствии цитат маскирует NO_DATA.** `metrics_v15.py:646-649` (`_safe_rate` возвращает 0.0 при denom<=0), `188-191, 202`. Postrun маскирует это частично (`postrun_report.py:180-183, 243-245, 529-535`), но сам источник метрики отдаёт ложный ноль. Риск: «падение/ноль precision» нельзя отличить от «цитат не было».
2. **`draft_coverage` поощряет дословное копирование длинного key_fact.** `metrics_v15.py:422-426, 560-598`. Подтверждение данными: `lora-case-045-draft-06` key_fact длиной 299 символов (eval.jsonl). Любой ответ, содержащий этот текст, получает hit без доказательства синтеза/опоры.
3. **Content-метрики маскируют отсутствие применимых данных нулями.** `metrics_v15.py:159, 199-204, 652-655` (`_safe_mean([])=0.0`, `_safe_rate` denom0=0.0). Для fact_recall/link_accuracy/refusal_on_negative/draft_coverage это смешивает «не измерялось» и «0%». Уже зафиксировано как дефект 3 в `V15_EVAL_HARNESS_DEFECTS.md:38, 86, 126`, но остаётся в коде.

### P1

4. **Смешение micro/macro агрегатов.** `citation_precision` — micro по цитатам (`metrics_v15.py:188-191`), остальные content-метрики — macro mean по кейсам (`199-204`). В `eval/metrics.py` key_fact_recall micro (`225-228`). Сравнение/усреднение между метриками методологически некорректно.
5. **`hallucination_avg` разбавляется нулями и слабо специфичен.** Считается по всем records (`192`), отказ с `needs_review` и без citations даёт 0 (`555-556`), supported включает весь текст процитированного документа (`544`), ловит только числа>=2 цифр и missing citations (`549-557`).
6. **`refusal_on_negative` штрафует sourced refusal.** Требует `len(citations) == 0` (`643`) при одновременном `needs_review/text_refusal`. Корректный отказ со ссылкой на проверенный документ считается провалом.
7. **`link_accuracy` кодирует «не распознано» как False.** `metrics_v15.py:620-621`. Ошибка извлечения и неверный ответ неразличимы.
8. **`citation_precision` игнорирует цитаты без quote.** `metrics_v15.py:507-509` (`continue` без total++). Пустая/битая цитата не ухудшает precision.
9. **Расхождение знаменателей draft между metrics_v15 и draft_diagnostics.** Diagnostics исключает `run_error` из measured_n (`draft_diagnostics.py:345-348`), metrics_v15 считает по всем переданным draft-records с не-None score (`metrics_v15.py:180-182`). Один и тот же прогон может дать разные draft_coverage.
10. **`grounded/cov+cit` не проверяют релевантность цитаты факту.** `draft_diagnostics.py:299-304, 354-356`: достаточно любого citation и strict>0. Цитата не обязана подтверждать конкретный key_fact.

## Минимальные правки / тесты (сводно)

- `metrics_v15.py`: вернуть `None`/`applicable_count` при пустом знаменателе/пустом списке применимых кейсов; не кодировать no-data нулём. Тесты на пустые/неприменимые наборы.
- `metrics_v15.py`: для citation_precision считать отдельно `skipped_no_quote`, `citation_total_raw`; при total==0 -> `None`. Тест на цитаты без quote и на «нет цитат».
- `metrics_v15.py`: для draft_coverage добавить сигнал copy-suspect (доля ответа, совпавшая с источником/key_fact span). Тест на case-045-like дословную копию.
- `metrics_v15.py`: разделить `refusal_detected`/`refusal_grounded`; не требовать `citations==0` как обязательное условие отказа. Тест на sourced refusal.
- `metrics_v15.py`: link_accuracy возвращать `None`/`unparsed` при нераспознанном предсказании. Тест на ответ без маркеров/same_event.
- `draft_diagnostics.py`: grounded/cov+cit учитывать релевантность citation к gold_docs/fact (есть `citation_relevance`, но он не участвует в grounded). Тест: strict>0 + нерелевантная citation -> не grounded.
- `postrun_report.py`: показывать `n_applicable`/denom для каждой rate-метрики рядом со значением, а не только NO_DATA при n=0.
