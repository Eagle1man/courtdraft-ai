# Аудит harness A/B/C для CKB (synthetic gold)

Дата аудита: 2026-12-07  
Статус: `synthetic; real_metrics_claimed=false` (подтверждено кодом и артефактами запуска).

Проверенные файлы:
- `scripts/ckb_benchmark.py`
- `scripts/ckb_provider.py`
- `backend/app/services/ckb/shadow_merge.py`
- `backend/tests/fixtures/ckb_gold/manifest.json`
- `backend/tests/fixtures/ckb_gold/provider_results_rag.json`
- `backend/tests/fixtures/ckb_gold/provider_results_ckb.json`
- `backend/tests/test_ckb_shadow_merge.py`
- `docs/testing/CKB_GATE4_DECISION.md`

Проверка существующих тестов (запущено):
- Команда: `cd D:\courtdraft-ai-t1079\backend; & "D:\courtdraft-ai\backend\.venv\Scripts\python.exe" -m pytest tests\test_ckb_shadow_merge.py -q`
- Результат: `10 passed`.

## 1) Утечка oracle / конструктивная утечка (oracle-leakage by construction)

**Подтверждено (конструктивная утечка).**

Факты:
- Манифест содержит `expected_spans`/`gold_refs` с точными `document_id`, `source_span_id`, `quote` для каждого кейса (`backend/tests/fixtures/ckb_gold/manifest.json`, кейсы `gold-01`..`gold-10`; пример: `gold-01` expected_spans = `doc-1a:s1`/`doc-1b:s1` с теми же quote).
- Fixture provider results содержат те же span id / quote, что и gold (ручная сборка ответов):
  - RAG пример: `provider_results_rag.json` key `gold-01-multi-doc-same-fact::q-same-fact` возвращает ровно `doc-1a:s1` с quote из gold.
  - CKB пример: `provider_results_ckb.json` для `gold-01` возвращает ровно `doc-1b:s1` с quote из gold.
  - Для `gold-04` RAG возвращает только `doc-4a:s1`, CKB только `doc-4b:s1` (оба являются gold spans) — т.е. ответы заранее разложены по режимам.
  - Для `gold-09` RAG возвращает устаревший `doc-9:v1:s1`, CKB возвращает актуальный `doc-9:v2:s1` (ровно как в gold) — поведение закодировано в фикстуре, а не получено от реального retrieval.
  - Для `gold-08` RAG содержит дубликат с `document_id=doc-8b`, но `source_span_id=doc-8a:s1` (сконструированный кейс под поведение дедупа).
- Benchmark загружает эти ответы как «провайдерные» без реального поиска: `FixtureProvider.retrieve()` просто берет готовый объект по ключу `case_id::question_id` (`scripts/ckb_benchmark.py:252-274`, ключ `_case_key` `382-384`).
- Метрики считают совпадение по `source_span_id` с gold (`scripts/ckb_benchmark.py:565-580`, `599-623`, `649-661`). При этом «провайдер» уже знает/содержит эти IDs.

Вывод: текущий A/B/C на fixture JSON измеряет в основном соответствие заранее подготовленных ответов манифесту (и эффект детерминированного merge над ними), а не качество реального RAG/CKB извлечения. Это oracle-leakage by construction (утечка через конструкцию бенчмарка/фикстур).

## 2) Мёртвые / ложные проверки

### 2.1 Конфликты: поле читается не то, что описано в манифесте (частично подтверждено)

- Метрика конфликта читает только `expected_conflict_groups` (`scripts/ckb_benchmark.py:663-694`).
- Валидация манифеста НЕ проверяет схему `expected_conflict_groups` и вообще не упоминает `expected_conflicts` (`scripts/ckb_benchmark.py:443-463`; проверяются только `gold_refs`, `expected_spans`, `expected_gap`).
- Факты из манифеста (`manifest.json`):
  - `gold-04-conflicting-parties`: есть и `expected_conflict_groups=[["doc-4a:s1","doc-4b:s1"]]`, и `expected_conflicts=[...]` (разные схемы одновременно).
  - `gold-05-correction`: есть `expected_conflicts` (с `resolution`), но **нет** `expected_conflict_groups` => метрика `conflict_preservation` вернет `not_applicable` (по коду 685-693), хотя кейс конфликтный/коррекционный.
  - `gold-06/08/09/10`: `expected_conflicts: []`, `expected_conflict_groups` отсутствует.

Подтверждение: проверка конфликтов завязана на `expected_conflict_groups` и молча становится `not_applicable` при другом поле. Это мёртвая/несогласованная проверка для кейсов, где конфликт размечен только в `expected_conflicts`.

### 2.2 Gap detection считает пустой ответ успехом (подтверждено)

- `expected_gap` читается как bool (`scripts/ckb_benchmark.py:597`, валидация `460-461`).
- Для `expected_gap=True` успех = `len(candidates) == 0` (`scripts/ckb_benchmark.py:696-708`), иначе `0.0`. Никакой проверки структуры gap-объекта, причины, типа gap, или соответствия `expected_gaps` нет.
- `expected_gaps` (список с деталями) в манифесте присутствует (напр. `gold-06`, `gold-07`), но код метрик его не использует вообще.

Следствие: любая система, которая просто ничего не вернула, получает `gap_detection=1.0` на expected-gap кейсах.

### 2.3 Противоречивая разметка gap-кейса (подтверждено)

- `gold-06-bad-ocr`: `expected_gap=true`, но при этом `gold_refs`/`expected_spans` содержат `doc-6a:s1` (`manifest.json`, кейс `gold-06`).
- Метрика покрытия/precision/recall использует `gold_refs`/`expected_spans` (`565-623`, `649-661`) и будет поощрять возврат span; метрика gap detection поощряет пустой ответ (`696-708`). Метрики противоречат друг другу на одном и том же кейсе.

### 2.4 Тавтологическая citation_validity (подтверждено)

- `validate_candidate()` отклоняет пустые `document_id/source_span_id/quote`, неверный `source`, cross-case/question mismatch (`scripts/ckb_benchmark.py:465-498`).
- `compute_metrics()` считает citation validity по тем же структурным условиям (`624-646`).
- Но кандидаты валидируются до подсчёта метрик в `run_case()` (`853-856`), а fixture loader тоже валидирует (`547`). Поэтому citation_validity для дошедших до метрик кандидатов практически всегда `1.0` (или `None` при пустом списке) и не ловит содержательных ошибок цитирования.

### 2.5 Слабая валидация манифеста (подтверждено)

- `validate_manifest_case()` требует только базовые поля (`case_id`, `question_id`, `task_type`, `input_refs`, `version`, `split`) и частично проверяет `gold_refs/expected_spans/expected_gap` (`417-463`).
- Не проверяются: типы/схема `expected_conflict_groups`, `expected_conflicts`, `expected_gaps`, согласованность `expected_gap` vs `expected_spans/gold_refs`, уникальность span ids, принадлежность doc ids к `input_refs`, наличие `source_span_id` в `expected_spans/gold_refs`.

## 3) Паритет builtin merge vs shadow merge

### 3.1 Подтвержденные различия (факты по коду)

| Поведение | Builtin (`scripts/ckb_benchmark.py`) | Shadow (`backend/app/services/ckb/shadow_merge.py`) | Паритет |
|---|---|---|---|
| Отрицательный score | Не отклоняется. Проверяется только числовой тип (`490-491`); score используется как есть (`281-344`). | Отклоняется: `score < 0 -> ShadowMergeError` (`129-131`). | **Нет** (shadow строже). |
| Ключ дедупа при наличии `source_span_id` | `(case_id, document_id, source_span_id, normalized_quote)` (`386-393`). Включает quote и document_id. | Если есть `source_span_id`: ключ только `("span", source_span_id.strip())` (`87-90`). Quote/document_id не входят. | **Нет**. |
| Одинаковый `source_span_id`, разные quote | Разные ключи (из-за quote) => **не сливаются**. | Один ключ (по span id) => **сливаются/дедуп**. | **Нет**. |
| Одинаковый `source_span_id`, разные `document_id` | Разные ключи (из-за document_id) => **не сливаются**. | Один ключ (по span id) => **сливаются** (но cross-case по `case_id` все равно запрещен). | **Нет**. |
| Fallback без `source_span_id` | Невозможен: `validate_candidate` требует непустой `source_span_id` (`486-487`). | Возможен fallback ключ `("quote", document_id, quote_hash)` (`91-96`). | **Нет** (shadow гибче). |
| Tie-break при равном score | Берет лексикографически меньший tuple `(source, document_id, source_span_id, quote)` (`299-307`). | Не переключает winner по tie-break, только max score; порядок потом детерминированной сортировкой (`140-147`, `170-177`). | **Нет**. |
| Слияние metadata | Берет metadata только winner-кандидата (`309-333`), добавляет `merged_sources`, `merge_policy`; metadata проигравшего не мержится. | Union по ключам: `setdefault` из последующих кандидатов (`149-152`), winner score обновляется отдельно. | **Нет**. |
| Сортировка результата | `(-score, document_id, source_span_id, _norm_quote(quote), source)` (`336-344`). | `(-score, source_span_id or "", document_id or "", quote_hash)` (`170-177`). | **Нет** (другой порядок при tie). |
| Cross-case защита | Есть (`298-307` в merge, `471-475` в validate). | Есть (`127-128`). | Да. |
| Пустой quote / пустой обязательный идентификатор | Пустой quote отклоняется валидатором (`488-489`); пустой span_id отклоняется (`486-487`). | Пустой quote отклоняется (`129-130`); отсутствие span_id допустимо только с document_id+quote (`94-97`). | Частично. |
| Маркер non-production | Встроен в shadow provider wrapper (`production_eligible=False` в metadata/raw, `349-351`, `366`) и в shadow result (`shadow_merge.py:174-183`, тест есть). | Встроен в сам результат (`production_eligible=False`). | Да (смысл совпадает). |

### 3.2 Что это значит для A/B/C

- Режим C с `--merge-provider builtin` и `--merge-provider shadow` **не эквивалентны** по semantics дедупликации/сортировки/валидации. Числа C нельзя сравнивать между builtin/shadow без оговорки.
- Shadow merge в harness оборачивается через `ShadowMergeProvider` (`scripts/ckb_benchmark.py:280-369`), который дополнительно навязывает benchmark-валидатор (в т.ч. обязательный `source_span_id`, `486-487`), то есть часть «гибкости» shadow merge в harness недоступна.

## 4) Что можно / нельзя утверждать по synthetic gold

### Можно утверждать (ограниченно)

- Harness исполняется детерминированно на synthetic fixture inputs и считает заданные stub-метрики.
- На конкретном synthetic наборе fixture results режимы A/B/C дают такие-то значения метрик (с указанием, что inputs — hand-crafted fixtures).
- Shadow merge unit-тесты проходят (10 passed) и подтверждают базовые инварианты shadow merge (dedup, cross-case reject, deterministic order, non-production flag).
- Код содержит fail-closed проверки на cross-case/cross-question/ malformed candidates и помечает отчет `real_metrics_claimed=false` (`summary.real_metrics_claimed=False`, `scripts/ckb_benchmark.py:897-905`).

### Нельзя утверждать (запрещенные формулировки)

- «CKB повышает recall на 43%» (или любой процент качества) как вывод о реальном продукте/реальных данных.
- «CKB лучше RAG» / «RAG хуже CKB» без оговорки, что это synthetic fixture-oracle benchmark.
- «Mode C доказывает пользу объединения RAG+CKB» (на текущих фикстурах это следствие сконструированных ответов).
- «Система корректно детектирует gaps/conflicts» (gap detection и conflict preservation — skeleton/частично мёртвые проверки).
- «Citation validity подтверждает корректность цитирования/юридическую корректность» (это только структурная проверка, тавтологическая после валидации).
- «Результаты representative/production-like/на реальных кейсах».
- «Shadow merge и builtin merge эквивалентны» (семантика различается).
- «Benchmark измеряет реальное качество retrieval CKB/RAG» (измеряет поведение на заранее подготовленных provider_results).

Рекомендуемый обязательный дисклеймер для любого отчета по этому harness:
`synthetic fixture benchmark; provider outputs are hand-crafted; real_metrics_claimed=false; not a production/quality claim.`

## 5) Минимальный набор правок harness (без реализации)

1. **Разделить gold и provider outputs явно**
   - Убрать/переименовать текущие `provider_results_*.json` в `oracle_or_synthetic_provider_outputs_*.json` или добавить в схему поля `fixture_kind=oracle|model_output|real_trace`.
   - В отчете печатать тип источника кандидатов (fixture/oracle/projection/db/real) и запрещать агрегированные quality-claims при `fixture_kind=oracle`.

2. **Сделать метрики fail-closed по применимости**
   - Если `expected_gap=true` и есть `expected_spans/gold_refs` — ошибка валидации манифеста (сейчас противоречие молча проходит).
   - Валидировать схему `expected_conflict_groups` и/или поддержать `expected_conflicts` единообразно; при конфликтной разметке без машинно-читаемого ключа для метрики — `status=invalid_manifest`, а не `not_applicable`.

3. **Починить семантику gap detection**
   - Считать gap detection только по явному gap-объекту/полю в результате (например, `gaps[]`/`no_evidence_reason`), а не по `len(candidates)==0`.
   - Различать `no_candidates` и `gap_detected`.

4. **Убрать тавтологию citation_validity или переопределить**
   - Либо считать до валидации (с отчетом rejected candidates), либо переименовать в `structural_validation_pass_rate` и не выдавать как quality metric.

5. **Привести merge semantics к одному контракту (или явно развести)**
   - Зафиксировать единый canonical key (span_id-only или span+doc+quote), единые правила score/metadata/tie-break/sort.
   - Для builtin vs shadow добавить parity-тесты на: negative score, same span_id + different quote, same span_id + different document_id, metadata union, sort tie-break.
   - В отчете C указывать `merge_policy` и предупреждение о неэквивалентности при сравнении исторических прогонов.

6. **Ужесточить schema/validation manifest**
   - Проверять: `expected_conflict_groups` shape, `expected_conflicts` shape, `expected_gaps` shape, уникальность `source_span_id` в рамках case, соответствие doc_id в refs/spans/input_refs, взаимоисключения/совместимость gap flags.

7. **Добавить реальный evidence-path для будущих метрик (без claims сейчас)**
   - Отдельный режим прогона на реальных provider traces (RAG/CKB) с сохранением сырых candidates и provenance; fixture/oracle режим оставить только для unit/smoke harness.
   - В README/decision явно разделить `smoke/oracle` и `evaluation` прогоны.

## Итог (коротко)

- Oracle-leakage by construction: **подтверждено**.
- Мёртвая/несогласованная conflict-проверка (`expected_conflict_groups` vs `expected_conflicts`): **подтверждено**.
- Gap detection = «пустой ответ = успех»: **подтверждено**.
- Противоречие gap+gold spans (`gold-06`): **подтверждено**.
- Паритет builtin vs shadow merge: **не подтвержден (есть расхождения)**.
- Статус метрик: `synthetic; real_metrics_claimed=false`.
