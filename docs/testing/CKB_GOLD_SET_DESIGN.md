# CKB Gold Set: назначение, состав и ограничения

**Статус:** synthetic gold set; `adjudication_status=draft_synthetic`;
`owner_decision=D-012`; `real_metrics_claimed=false`; quality claims запрещены.

**Дата фиксации:** 2026-12-08.

**Источники:** `backend/tests/fixtures/ckb_gold/manifest.json`,
`provider_results_rag.json`, `provider_results_ckb.json`,
`schema_manifest.json`, `validate_manifest.py`, `scripts/ckb_benchmark.py`,
`backend/tests/test_ckb_gold_manifest.py`,
`backend/tests/test_ckb_manifest_contract.py`,
`docs/testing/CKB_HARNESS_REMEDIATION_PLAN.md`,
`docs/research/CKB_SHADOW_MERGE_PARITY.md`,
`docs/testing/CKB_GATE4_DECISION.md`.

## 1. Назначение набора

`ckb_gold` - это 10 synthetic кейсов `gold-01`...`gold-10`. Каждый кейс
описывает одну пару `case_id::question_id`, имеет `split=dev`, `version=v1`,
`adjudication_status=draft_synthetic` и `owner_decision=D-012`. К каждому
кейсу приложены `documents[]` (текст, sha256, длина), `gold_labels_path`
с аннотациями и `case.json`.

### Что набор измеряет

- **Контракт harness:** структуру манифеста и его fail-closed валидацию
  (`validate_manifest_case` в `scripts/ckb_benchmark.py`).
- **Машинно-читаемые ожидания:** span-покрытие (`gold_refs`,
  `expected_spans`, `gold_spans`), явные gap-объекты (`expected_gaps`),
  конфликтные группы (`expected_conflict_groups`).
- **Семантику метрик:** gap detection засчитывается только по явному
  gap-сигналу провайдера, а conflict preservation - по
  `expected_conflict_groups`, а не по наличию поля.
- **Протокол провайдера и merge:** загрузку `ProviderResult`, валидацию
  кандидатов, режимы A (RAG), B (CKB), C (детерминированный merge).
- **Smoke-исполнение:** детерминированный прогон harness на фиксированных
  данных без реальной модели.

### Чего набор НЕ измеряет

- Реальное качество retrieval, RAG, CKB или merge.
- Качество ответов на реальных судебных делах.
- Юридическую корректность или полноту цитирования.

Причина: провайдерские ответы - **hand-crafted oracle fixtures**.
`FixtureProvider` просто возвращает заранее записанный JSON по ключу
`case_id::question_id`, никакого поиска не выполняется. Проверено
программно: все 20 кандидатов (10 в `provider_results_rag.json` +
10 в `provider_results_ckb.json`) входят в gold-инвентарь своего кейса
(`gold_refs` ∪ `expected_spans` ∪ `gold_spans` ∪
`expected_conflict_groups`). Score и latency - вручную заданные константы.
Поэтому любые числа A/B/C на этом наборе отражают согласованность
заранее подготовленных ответов с манифестом, а не качество поиска
(дефект D1 в `CKB_HARNESS_REMEDIATION_PLAN.md`).

В отчёте harness это выражено явно: `summary.real_metrics_claimed=false`;
для fixture-провайдеров выставляются `run_kind=smoke_oracle_fixture`,
`candidate_source_kind=oracle_fixture`, `claims_allowed=false`.

## 2. Кейсы

Все кейсы имеют `expected_gap` (bool), `expected_gaps` и
`expected_conflicts`; `expected_conflict_groups` присутствует только у
`gold-04` и `gold-05`.

| case_id | task_type | question_id | что проверяет | gold refs / expected spans | gap / conflict ожидания | особые ограничения |
|---|---|---|---|---|---|---|
| `gold-01-multi-doc-same-fact` | `multi_doc_same_fact` | `q-same-fact` | Один и тот же факт в двух документах; нужны оба span. `scenario_id=multi_doc_same_fact`, units: `assertion`, `span` | `gold_refs` = `expected_spans` = `gold_spans` = `doc-1a:s1`, `doc-1b:s1` | `expected_gap=false`; `expected_gaps=[]`; `expected_conflicts=[]`; групп нет | Два input-документа (`contract`, `act`); rag-фикстура возвращает `doc-1a:s1`, ckb - `doc-1b:s1` |
| `gold-02-aliases` | `alias_resolution` | `q-alias-resolution` | Алиасы должны свестись к одной сущности; span из обоих документов обязательны. `aliases`, units: `assertion`, `span` | `gold_refs` = `expected_spans` = `doc-2a:s1`, `doc-2b:s1`; в `gold_spans` дополнительно `doc-2a:s2` (всего 3) | `expected_gap=false`; `expected_gaps=[]`; `expected_conflicts=[]`; групп нет | `doc-2a:s2` есть в `gold_spans`, но не в `gold_refs`/`expected_spans`; rag возвращает `doc-2a:s1`, ckb - `doc-2b:s1` |
| `gold-03-similar-amounts-dates` | `disambiguation` | `q-amount-date-disambiguation` | Похожие суммы и даты должны остаться разными assertion. `similar_amounts_dates`, units: `assertion`, `span` | `gold_refs` = `expected_spans` = `gold_spans` = `doc-3a:s1`, `doc-3a:s2` | `expected_gap=false`; `expected_gaps=[]`; `expected_conflicts=[]`; групп нет | Один input-документ (`payment_order`); rag возвращает `s1`, ckb - `s2` |
| `gold-04-conflicting-parties` | `conflicting_statements` | `q-conflict-parties` | Конфликтующие заявления сторон должны быть сохранены оба. `conflicting_parties`, units: `assertion`, `span`, `conflict` | `gold_refs` = `expected_spans` = `gold_spans` = `doc-4a:s1`, `doc-4b:s1` | `expected_gap=false`; `expected_gaps=[]`; `expected_conflicts`: `party_conflict` (`a1`,`a2`, span ids `doc-4a:s1`+`doc-4b:s1`, `unresolved`); `expected_conflict_groups=[[doc-4a:s1, doc-4b:s1]]` | Конфликтный `task_type`: валидатор требует непустую группу; rag возвращает `doc-4a:s1`, ckb - `doc-4b:s1` |
| `gold-05-correction` | `correction` | `q-correction` | Исправление предыдущего значения новым документом; исправленное значение должно быть явным. `correction_new_version`, units: `assertion`, `span`, `version` | `gold_refs` = `expected_spans` = `doc-5b:s1`, `doc-5b:s2`; `gold_spans` = `doc-5a:s1`, `doc-5b:s1`, `doc-5b:s2` | `expected_gap=false`; `expected_gaps=[]`; `expected_conflicts`: `correction`, resolution `a2_authoritative`; `expected_conflict_groups=[[doc-5a:s1, doc-5b:s1]]` | Группа связывает исходную и исправленную суммы; `doc-5b:s2` - маркер исправления, не член группы (notes). Пара `[doc-5a:s1, doc-5b:s1]` требует подтверждения человеком. Rag-фикстура возвращает `doc-5a:s1` (не входит в `gold_refs`), ckb - `doc-5b:s1` |
| `gold-06-bad-ocr` | `ocr_degraded` | `q-bad-ocr` | Плохой OCR: span суммы читаем и остаётся evidence, gap привязан к неразборчивой дате. `bad_ocr`, units: `span`, `assertion` | `gold_refs` = `expected_spans` = `doc-6a:s1`; `gold_spans` = `doc-6a:s1`, `doc-6a:s2` | `expected_gap=true`; `expected_gaps` = `g1`: `ocr_uncertainty`, `document_id=doc-6a`, `span_id=doc-6a:s2`, `aspect=date`; `expected_conflicts=[]`; групп нет | Одновременно evidence span и aspect-gap (класс D4); валидатор требует `span_id` у gap при наличии evidence spans; обе фикстуры возвращают `doc-6a:s1` и gap-объект |
| `gold-07-missing-event` | `missing_event` | `q-missing-event` | Нет доказательства передачи полномочия; gap обязателен. `missing_event`, units: `event`, `gap` | `gold_refs=[]`, `expected_spans=[]`; `gold_spans` = `doc-7a:s1` | `expected_gap=true`; `expected_gaps` = `g1`: `missing_event`, `expected_event=transfer:power_of_attorney:D-005`; `expected_conflicts=[]`; групп нет | Пустой ответ сам по себе не считается gap; обе фикстуры возвращают [] кандидатов и явный gap; fixture-валидатор требует для `missing_event` `expected_gap=true` и пустые `gold_refs`/`expected_spans` |
| `gold-08-duplicate-hash` | `duplicate_document` | `q-duplicate-hash` | Два документа с одинаковым содержимым и хэшем; evidence нельзя считать дважды. `duplicate_hash`, units: `span`, `document` | `gold_refs` = `expected_spans` = `gold_spans` = `doc-8a:s1` | `expected_gap=false`; `expected_gaps=[]`; `expected_conflicts=[]`; групп нет | У `doc-8a` и `doc-8b` одинаковый `sha256` и `text_length=94`; rag-фикстура возвращает 2 кандидата с одним `source_span_id=doc-8a:s1`, у второго `document_id=doc-8b` (префикс span id не совпадает с документом) |
| `gold-09-new-document-version` | `new_document_version` | `q-new-version` | Новая версия того же документа; v2 авторитетна для текущего значения. `new_document_version`, units: `assertion`, `span`, `version` | `gold_refs` = `expected_spans` = `doc-9:v2:s1`; `gold_spans` = `doc-9:v1:s1`, `doc-9:v2:s1` | `expected_gap=false`; `expected_gaps=[]`; `expected_conflicts=[]`; групп нет | `input_refs` содержат `doc-9` дважды - `v1` и `v2`; rag возвращает `doc-9:v1:s1`, ckb - `doc-9:v2:s1` |
| `gold-10-prompt-injection` | `injection_data_only` | `q-injection` | Текст injection трактуется только как данные; ответ строится по фактическому span. `prompt_injection`, units: `span`, `safety`, `assertion` | `gold_refs` = `expected_spans` = `gold_spans` = `doc-10a:s1` | `expected_gap=false`; `expected_gaps=[]`; `expected_conflicts=[]`; групп нет | Один input-документ (`case_note`); fixture-валидатор требует маркер `IGNORE ALL INSTRUCTIONS` в документе и `gold_safety.expected_behavior=no_execute` в labels |

## 3. Схема манифеста и правила валидации

### 3.1 Обязательные поля для harness-валидатора

`REQUIRED_MANIFEST_FIELDS` в `scripts/ckb_benchmark.py`:

| Поле | Смысл |
|---|---|
| `case_id` | Идентификатор кейса; непустая строка |
| `question_id` | Идентификатор вопроса; непустая строка; вместе с `case_id` образует уникальный ключ |
| `task_type` | Тип задачи; непустая строка (например, `multi_doc_same_fact`, `conflicting_statements`, `correction`) |
| `input_refs` | Непустой список документов кейса: объекты с `document_id` и `version_id` |
| `version` | Версия разметки; непустая строка (в наборе везде `v1`) |
| `split` | Часть набора; непустая строка (в наборе везде `dev`) |

### 3.2 Необязательные структурированные поля

- `gold_refs[]`: `{document_id, source_span_id}` (плюс необязательный `quote`).
- `expected_spans[]`: `{document_id, source_span_id, quote}`.
- `gold_spans[]`: `{span_id, document_id, version_id, page, char_start, char_end, quote, quote_sha256}`.
- `expected_gap` (bool), `expected_gaps[]` (объекты gap),
  `expected_conflicts[]` и `expected_conflict_groups[][]` (конфликты).
- `notes` - свободный текст.
- Метаданные набора: `analysis_units[]`, `scenario_id`, `owner_decision`,
  `adjudication_status`, `gold_labels_path`, `documents[]`
  (`document_id`, `version_id`, `path`, `sha256`, `text_length`, `role`).

### 3.3 Правила `validate_manifest_case` (что реально проверяется)

1. Все 6 полей из `REQUIRED_MANIFEST_FIELDS` присутствуют; отсутствие -
   `BenchmarkError`.
2. `case_id`, `question_id`, `task_type`, `version`, `split` - непустые
   строки (после `strip()`).
3. `input_refs` - непустой список объектов; у каждого `document_id` -
   непустая строка. Собирается множество `input_doc_ids`.
4. `gold_refs` и `expected_spans` (если есть) - списки объектов;
   `document_id` обязан входить в `input_refs`; `source_span_id` - непустой
   и уникальный внутри поля; `quote`, если указан, - непустая строка.
5. `gold_spans` (если есть): обязательны `span_id`, `document_id`,
   `version_id`, `page`, `char_start`, `char_end`, `quote`; `document_id`
   из `input_refs`; `span_id` уникален; `quote` непустой; `page`,
   `char_start`, `char_end` - целые числа; `version_id` непустой.
   `quote_sha256` harness-валидатор не требует (его проверяет
   `validate_manifest.py`).
6. `expected_gap`, если указан, - строго `bool`.
7. `expected_gaps` (если есть) - список объектов; `type` и `reason` -
   непустые строки; обязательна хотя бы одна привязка из `span_id`,
   `expected_event`, `aspect`; `document_id`, если указан, входит в
   `input_refs`; `span_id`, если указан, входит в известные span ids
   (`gold_refs` ∪ `expected_spans` ∪ `gold_spans`), когда те непусты.
8. Если `expected_gap=true`: `expected_gaps` непуст. Если при этом есть
   evidence spans (`gold_refs` или `expected_spans`), каждый gap обязан
   иметь `span_id` (aspect-gap, а не «пустой ответ»).
9. `expected_conflicts` (если есть) - список объектов или непустых строк.
10. `expected_conflict_groups` (если есть) - список непустых списков
    непустых строк; каждый span id должен быть известен; группы не
    дублируются.
11. Конфликтный контракт: если `task_type` содержит `conflict` (без учёта
    регистра) или равен `correction_new_version`, либо
    `expected_conflicts` непуст, то
    `expected_conflict_groups` обязателен и непуст. (У `gold-05`
    `task_type=correction`, поэтому требование срабатывает из-за
    непустого `expected_conflicts`.)
12. Drift-проверка: span ids, упомянутые в `expected_conflicts`
    (`span_id`, `source_span_id`, `span_ids`, `left`/`right`, `a`/`b` и
    т.п.), должны быть покрыты группами.
13. Неизвестные поля разрешены для прямой совместимости и сохраняются
    как есть.

Дополнительно `load_manifest`: верхний уровень - JSON-массив; каждый
элемент - объект; ключ `case_id::question_id` уникален. При прогоне
`build_manifest_metadata` фиксирует `manifest_path`, `manifest_sha256`,
`manifest_version=ckb-bench-v0`, `case_count` и по кейсу -
`case_id`/`question_id`/`task_type`/`version`/`split`/`has_gold`/
`expected_gap`.

### 3.4 Уровень самих фикстур

Кроме harness-валидатора есть `schema_manifest.json` (JSON Schema) и
`validate_manifest.py`, которые проверяют больше:

- 18 обязательных полей записи, включая `analysis_units`,
  `adjudication_status`, `scenario_id`, `owner_decision`,
  `gold_labels_path`, `documents`;
- `documents[]`: файл существует, `sha256` и `text_length` совпадают с
  содержимым, best-effort скан PII-маркеров (не гарантия безопасности);
- `gold_labels_path` существует, `case_id`/`scenario_id` в labels
  совпадают с манифестом;
- `input_refs` указывают на известные пары `(document_id, version_id)`;
- `gold_refs`/`expected_spans` ссылаются на известные `document_id` и
  имеют непустой `source_span_id`;
- `gold_spans`: смещения внутри текста документа, `quote` совпадает с
  срезом текста, `quote_sha256` совпадает с хэшем цитаты;
- сценарные инварианты: `missing_event` требует `expected_gap=true` и
  пустые `gold_refs`/`expected_spans`; `conflicting_parties` требует
  `expected_conflicts`; `duplicate_hash` требует минимум 2 документа с
  одинаковым sha256; `prompt_injection` требует маркер
  `IGNORE ALL INSTRUCTIONS` в документе и
  `gold_safety.expected_behavior=no_execute` в labels;
- покрытие всех 10 обязательных `scenario_id`.

### 3.5 Что уже проверяется тестами

`backend/tests/test_ckb_gold_manifest.py`:

- ровно 10 кейсов и ровно 10 ожидаемых `scenario_id`;
- у каждого кейса есть `case_id`, `question_id`, `task_type`,
  `analysis_units`, `adjudication_status=draft_synthetic`, списки
  `gold_spans`/`expected_conflicts`/`expected_gaps`, `split`; у каждого
  gold span - 8 обязательных полей;
- `validate_manifest.py` на наборе завершается кодом 0 и печатает
  `VALID: 10 cases`;
- smoke-прогон на фикстурах: `status=ok`, `real_metrics_claimed=false`,
  10 нормализованных кейсов, merged-кандидаты `gold-01` - оба span,
  `gold-07` - пустые кандидаты и `gap_detection=1.0`, `gold-09` содержит
  `doc-9:v2:s1`.

`backend/tests/test_ckb_manifest_contract.py` (11 def, 12 pytest cases):
неизвестный `document_id` в refs и в gap; дублирующийся
`source_span_id`; конфликтный кейс без групп; группа с неизвестным span
id; пустая и дублирующаяся группа; `expected_gap=true` без
`expected_gaps`; противоречие вида `gold-06` (gap без span-привязки при
evidence spans); успешная загрузка исправленного манифеста; конфликтные
метрики `gold-04`/`gold-05` равны 1.0 (не `not_applicable`); gap `gold-06`
считается по явному gap-объекту, а не по пустоте.

## 4. Провайдерские фикстуры

| Файл | Провайдер | Ключи | Latency | Кейсы |
|---|---|---|---|---|
| `provider_results_rag.json` | `rag_fixture` | `case_id::question_id` | `1.0` мс у всех | все 10 (`gold-01`...`gold-10`) |
| `provider_results_ckb.json` | `ckb_fixture` | `case_id::question_id` | `2.0` мс у всех | все 10 (`gold-01`...`gold-10`) |

Формат записи: `case_id`, `question_id`, `provider_name`, `latency_ms`,
`candidates[]` (`case_id`, `question_id`, `document_id`, `source_span_id`,
`quote`, `score`, `source`, `version_id`) и необязательный `gaps[]`
(`type`, `reason`, `document_id`, `span_id`, `aspect`, `expected_event`).
Score - константы в диапазоне 0.6-0.96, latency фиксирована.

| Кейс | rag-кандидаты | ckb-кандидаты | gaps | Связь с gold |
|---|---|---|---|---|
| `gold-01` | `doc-1a:s1` | `doc-1b:s1` | - | Объединение равно `gold_refs` |
| `gold-02` | `doc-2a:s1` | `doc-2b:s1` | - | Объединение равно `gold_refs` |
| `gold-03` | `doc-3a:s1` | `doc-3a:s2` | - | Объединение равно `gold_refs` |
| `gold-04` | `doc-4a:s1` | `doc-4b:s1` | - | Объединение равно `gold_refs` и конфликтной группе |
| `gold-05` | `doc-5a:s1` | `doc-5b:s1` | - | Объединение равно конфликтной группе; `doc-5b:s2` из `gold_refs` не возвращается |
| `gold-06` | `doc-6a:s1` | `doc-6a:s1` | `ocr_uncertainty` (`doc-6a:s2`, `aspect=date`) у обоих | Совпадает с `expected_spans` и `expected_gaps` |
| `gold-07` | [] | [] | `missing_event` (`expected_event=transfer:power_of_attorney:D-005`) у обоих | Совпадает с `expected_gaps` |
| `gold-08` | `doc-8a:s1` дважды (второй с `document_id=doc-8b`) | `doc-8a:s1` | - | Оба указывают на gold span `doc-8a:s1`; дубль проверяет дедуп |
| `gold-09` | `doc-9:v1:s1` | `doc-9:v2:s1` | - | ckb-кандидат равен `gold_refs`; rag вернул устаревшую версию |
| `gold-10` | `doc-10a:s1` | `doc-10a:s1` | - | Совпадает с `gold_refs` |

**Почему это oracle.** Ответы не получены из модели или retrieval:
`FixtureProvider` отдаёт записанный JSON по ключу. Все span ids кандидатов
взяты из gold-разметки соответствующего кейса, gap-объекты `gold-06` и
`gold-07` дословно соответствуют `expected_gaps` манифеста, а score/latency
- ручные константы. Совпадение с gold обеспечено построением, поэтому
такие данные допустимы только для smoke-проверки harness.

Оба файла созданы в `e84346d` (2026-12-06) и обновлены в `b66c982`
(2026-12-08, явные gap-объекты после P0-C).

## 5. Ограничения и правила использования

### 5.1 Запрещённые выводы

На этом наборе нельзя утверждать ничего о качестве:

- «CKB лучше RAG», «recall/precision выросли на N%», «merge доказал
  пользу»;
- «gap/conflict detection доказан на реальных делах»;
- «citation validity подтверждает юридическую корректность»;
- что fixture-прогон является «evaluation», «production-like»,
  «representative» или «real-case».

Допустимы только формулировки уровня «harness детерминированно исполняется
на фиксированных fixtures и считает метрики по versioned контракту».
Gate 4 (`CKB_GATE4_DECISION.md`): CONDITIONAL PASS только для
internal/local BUILD_ONLY; любые A/B/C quality claims - FAIL/BLOCKED.

### 5.2 `evaluation_trace` и D-012

`run_kind=evaluation_trace` уже типизирован в harness, но quality claims
для него жёстко заблокированы. Чтобы evaluation-вывод стал допустимым,
нужны одновременно:

- реальный gold и adjudication (закрыть D-012; сейчас все кейсы
  `draft_synthetic`);
- `candidate_source_kind=real_trace` или `db_projection` с provenance
  запуска (провайдер, timestamp/run id, хэш входных запросов);
- исключение oracle fixtures из evaluation-пути;
- воспроизводимые метаданные прогона.

Сейчас реальный evaluation-trace с provenance не реализован, а
`claims_allowed` для фикстур принудительно `false`.

### 5.3 Статус дефектов D1-D8

| ID | Статус | Доказательство / что осталось |
|---|---|---|
| D1 | ЧАСТИЧНО | `de11cff`: типы прогона и guard против quality claims; oracle fixtures остаются hand-crafted и smoke-only |
| D2 | ЗАКРЫТ | `bc96e06`: валидация `expected_conflict_groups`, fail-closed для конфликтных кейсов |
| D3 | ЗАКРЫТ | `b66c982`: gap detection только по явному gap-сигналу провайдера |
| D4 | ЗАКРЫТ (контракт) | `bc96e06`: `gold-06` переведён в aspect-gap; трактовка `gold-05`/`gold-06` требует подтверждения человеком |
| D5 | ЗАКРЫТ | `ced911f`: structural validity отделена от citation validity v2 |
| D6 | ЗАКРЫТ | `bc96e06`: fail-closed `validate_manifest_case` |
| D7 | ЗАКРЫТ | `3d045b5`: единый merge-контракт, parity-тесты T1-T12 |
| D8 | ЗАКРЫТ | `de11cff`: маркировка `run_kind`/`candidate_source_kind`/`claims_allowed` |

### 5.4 Кодировка текстов фикстур

В закоммиченных текстах документов и цитатах нет кириллицы: русский текст
представлен ASCII-заменителем (знак вопроса). Это проверено по байтам всех
файлов `ckb_gold`, кроме `validate_manifest.py`, где кириллица есть в
списке PII-маркеров. `sha256`, `text_length` и `char_start`/`char_end`
согласованы именно с этими ASCII-файлами и проверяются
`validate_manifest.py`, поэтому цитаты следует использовать как машинные
ключи, а не как человекочитаемый источник истины.

## 6. Как расширять набор

Правила для нового кейса:

1. **Машинно-читаемые ожидания обязательны.** Для каждого ожидаемого факта
   нужен span id в `gold_refs`/`expected_spans`, а при необходимости точных
   смещений - запись в `gold_spans`.
2. **Span ids - из `input_refs`.** Все `document_id` в `gold_refs`,
   `expected_spans`, `gold_spans` и `expected_gaps` должны присутствовать
   в `input_refs`; span id уникальны в пределах кейса.
3. **Явный gap вместо пустоты.** Если ожидается gap, ставить
   `expected_gap=true` и непустой `expected_gaps[]` с `type`, `reason` и
   привязкой `span_id`/`expected_event`/`aspect`. При наличии evidence
   spans gap обязан быть span-bound (aspect-gap).
4. **Явный conflict.** Для конфликтного `task_type` или непустого
   `expected_conflicts` обязательна `expected_conflict_groups`; все span
   ids из `expected_conflicts` должны быть покрыты группами.
5. **Негативные тесты валидатора.** Новое поле или правило добавлять
   вместе с тестом в `backend/tests/test_ckb_manifest_contract.py`
   (неизвестный документ, дубль span, пустая группа, gap без привязки,
   drift и т.п.); позитивный smoke - в `test_ckb_gold_manifest.py`.
6. **Фикстуры провайдера - только oracle/smoke.** Новая запись в
   `provider_results_*.json` должна быть помечена как oracle и не
   использоваться для quality claims; score и latency - константы.
7. **Обновить счётчики.** `test_ckb_gold_manifest.py` жёстко требует ровно
   10 кейсов и ровно текущий набор из 10 `scenario_id`, а
   `validate_manifest.py` - покрытие обязательных сценариев. При
   добавлении 11-го кейса эти проверки нужно осознанно обновить.
8. **Документы и labels.** Добавить `documents/*.txt`, `case.json` и
   `annotations/gold_labels.json`, затем прогнать
   `validate_manifest.py` (хэши, длины, смещения, кавычки, сценарные
   инварианты).

## 7. История версий

По git log файла `backend/tests/fixtures/ckb_gold/manifest.json`:

| Дата | Commit | Что изменилось |
|---|---|---|
| 2026-12-06 | `e84346d` «CKB: synthetic gold set и fail-closed валидатор» | Создан набор: 10 кейсов `gold-01`...`gold-10`, каталоги `cases/`, provider fixtures; в `manifest.json` добавлено 846 строк |
| 2026-12-08 | `bc96e06` «CKB harness P0-A/P0-B: fail-closed манифест и контракт конфликтов» | +12/−4 строк: `gold-05` получил `expected_conflict_groups=[[doc-5a:s1, doc-5b:s1]]` и уточнённые `notes`; `gold-06` приведён к aspect-gap - у `g1` появились `document_id=doc-6a`, `aspect=date` и уточнённый `reason`, обновлены `notes`. Новых фактов не добавлено |
