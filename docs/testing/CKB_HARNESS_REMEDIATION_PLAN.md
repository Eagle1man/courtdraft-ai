# CKB Harness — план ремонта (без реализации)

Дата: 2026-12-07  
Статус: живой; на 2026-12-08 закрыты P0-A/P0-B/P0-C/P0-D/P0-E, D1 подтверждён; проверочный контур и жёсткие правила на 2026-12-08 (обновление после P0-C/D/E) — ниже. На 2026-12-09 в рабочем дереве закрыты 4 открытых вопроса после D7 (1A/2A/version-conflict=явная запись/4B merged label); CKB остаётся non-production/internal. Раздел 1 — исходный снимок аудита 2026-12-07.
Область: только benchmark harness / fixture / метрики / parity-контракт. Production pipeline, evaluator, storage и runtime CKB не затрагиваются.

## Статус на 2026-12-08

Обновление статуса по факту (код/тесты/фикстуры в этом документе не менялись; зафиксировано только подтверждённое состояние репозитория).

| ID | Дефект | Статус | Доказательство (commit/тест/файл) | Что осталось |
|---|---|---|---|---|
| D1 | Oracle-leakage by construction | ОТКРЫТ | — | Разделить `smoke_oracle_fixture` / `evaluation_trace`, ввести `candidate_source_kind`/guard против quality claims; oracle fixtures не использовать как evaluation. |
| D2 | Конфликтная метрика несогласована со схемой манифеста | ЗАКРЫТ (P0-B, контракт) | Commit `bc96e06` (`CKB harness P0-A/P0-B: fail-closed манифест и контракт конфликтов`); `scripts/ckb_benchmark.py` (валидация `expected_conflict_groups`, fail-closed для конфликтного кейса без группы/с неизвестным span/drift); `backend/tests/fixtures/ckb_gold/manifest.json` (gold-04/gold-05 содержат `expected_conflict_groups`); `backend/tests/test_ckb_manifest_contract.py` (11 def, 12 pytest cases с параметризацией): `test_conflict_case_without_groups_fails_validation`, `test_conflict_group_unknown_span_id_fails_validation`, `test_empty_or_duplicate_conflict_group_fails_validation`, `test_conflict_metrics_for_gold04_gold05_are_real_not_not_applicable`. | `expected_conflicts` остаётся человекочитаемой аннотацией (не machine-source), как и зафиксировано в плане; quality-выводы по конфликтам на synthetic/oracle fixtures по-прежнему запрещены (D1/D8). |
| D3 | Gap detection тавтологичен | ЧАСТИЧНО | Commit `bc96e06`: «Gap-метрика минимально переведена на матчинг явного gap-объекта: пустой ответ больше не считается обнаруженным gap. Полный протокол provider-gap (P0-C) не реализован.»; `backend/tests/test_ckb_manifest_contract.py`: `test_gold06_gap_is_evaluated_by_explicit_gap_object_not_emptiness`. | Полный provider gap-сигнал/протокол P0-C (явный gap-объект от provider, статусы `gap_detected/no_candidates/wrong_gap/...`, матчинг по `expected_gaps[]` для общего случая) не закрыт; по условию задачи может доделываться параллельным агентом — не заявлять закрытым. |
| D4 | Противоречивая разметка gold-06 | ЗАКРЫТ (P0-A, разметка/контракт) | Commit `bc96e06`; `backend/tests/fixtures/ckb_gold/manifest.json`: gold-06 переведён в aspect-gap по дате (`doc-6a:s2`, `aspect=date`) при сохранённом evidence span суммы (`doc-6a:s1`); `backend/tests/test_ckb_manifest_contract.py`: `test_gold06_like_contradiction_fails_validation`, `test_gold06_gap_is_evaluated_by_explicit_gap_object_not_emptiness`. | Нужны человеческие решения по трактовке gold-06/gold-05 (см. раздел ниже); это не отменяет fail-closed контракт, но фиксирует предмет подтверждения. |
| D5 | Citation validity тавтологична после валидации | ОТКРЫТ | — | Переименовать в structural validity / считать pre-validation; реальную citation validity привязать к source-resolution (P0-D). |
| D6 | Слабая валидация манифеста (fail-open) | ЗАКРЫТ (P0-A, в объёме коммита) | Commit `bc96e06`; `scripts/ckb_benchmark.py` (fail-closed `validate_manifest_case`, пробрасывается `load_manifest`): типы/формы для `gold_refs/expected_spans/gold_spans/expected_conflicts/expected_conflict_groups/expected_gaps`, принадлежность `document_id` к `input_refs`, уникальность span id, `expected_gap=true` требует явный `expected_gaps` с `type`/`reason` и привязкой (`span_id`/`expected_event`/`aspect`), конфликтный кейс требует непустой `expected_conflict_groups`; `backend/tests/test_ckb_manifest_contract.py` (11 def, 12 pytest cases); commit message фиксирует проверку `pytest -k ckb`: 307 passed, 1 skipped (symlink запрещён на Windows), 0 failed. | Не заявляется закрытие P0-C/D/E и не заявляется полная будущая schema-эволюция; любые новые поля/контракты должны добавляться fail-closed с тестами. |
| D7 | Non-parity builtin merge vs shadow merge | ОТКРЫТ | — | Единый merge-contract + 12 parity/contract тестов builtin/shadow/bridge (T1-T12); до этого C_builtin/C_shadow не сравнивать. |
| D8 | Отчёт/CLI не маркируют источник кандидатов как oracle/synthetic fixture | ОТКРЫТ | — | Добавить `run_kind/candidate_source_kind/claims_allowed` и явный запрет quality claims для oracle fixtures (P0-E). |

Примечание по доказательствам: числа тестов `307 passed, 1 skipped` взяты из сообщения commit `bc96e06` (самостоятельный прогон в этой сессии не выполнялся). Факт наличия `backend/tests/test_ckb_manifest_contract.py` и 11 `def test_` (12 pytest cases из-за параметризации) подтверждён по репозиторию.

### Статус на 2026-12-08 (обновление после P0-C/D/E)

Обновление по закоммиченным изменениям `b66c982`, `ced911f`, `de11cff` (проверено по `git show --name-only`/`git show`; код/фикстуры/тесты в этом апдейте не запускались). Предыдущий блок выше сохранён как история.

| ID | Дефект | Статус | Доказательство (commit/тест/файл) | Что осталось |
|---|---|---|---|---|
| D1 | Oracle-leakage by construction | ЧАСТИЧНО | Commit `de11cff` (`CKB benchmark: типизация прогона и запрет quality claims`); `scripts/ckb_benchmark.py` (типы прогона `run_kind`/`candidate_source_kind`/`claims_allowed`/`claim_block_reason`, `assert_quality_claims_allowed`, fail-closed `normalize_report`, CLI `--run-kind`/`--candidate-source-kind`, конфликт-проверка wiring, stderr-баннер); `backend/tests/test_ckb_run_kind_contract.py` (10 def: `test_fixture_provider_is_marked_oracle_fixture_and_not_claimable`, `test_assert_quality_claims_allowed_rejects_oracle_and_evaluation_trace_d012`, `test_normalize_report_preserves_run_kind_fields_and_rejects_missing_fail_closed`, `test_cli_rejects_conflicting_candidate_source_kind_for_fixture_provider`, `test_evaluation_trace_reflected_in_report_but_claims_still_blocked`, `test_claims_allowed_true_is_rejected_by_contract` и др.). | Oracle fixtures остаются hand-crafted/oracle-leakage by construction (smoke-only). `evaluation_trace` типизирован, но quality claims жёстко заблокированы без real gold/adjudication (D-012); реальный evaluation-trace с provenance не реализован. |
| D2 | Конфликтная метрика несогласована со схемой манифеста | ЗАКРЫТ (P0-B, контракт) | Без изменений относительно предыдущего блока: commit `bc96e06`, `scripts/ckb_benchmark.py`, `backend/tests/fixtures/ckb_gold/manifest.json`, `backend/tests/test_ckb_manifest_contract.py`. | Как прежде: `expected_conflicts` — человекочитаемая аннотация; quality-выводы по конфликтам на synthetic/oracle fixtures запрещены (D1/D8). |
| D3 | Gap detection тавтологичен | ЗАКРЫТ (P0-C) | Commit `b66c982` (`CKB gap detection: успех только по явному gap-сигналу провайдера`); `scripts/ckb_benchmark.py` (explicit `gaps[]`/`GapSignal` в `ProviderResult`, `gaps_invalid`, статусы `gap_detected`/`wrong_gap`/`no_candidates`/`candidates_without_gap`/`invalid_gap_payload`, матчинг по type+target, omission-fallback удалён, merge пропагирует gap-сигналы fail-closed); фикстуры с явными gap-объектами: `backend/tests/fixtures/ckb_gold/provider_results_ckb.json`, `backend/tests/fixtures/ckb_gold/provider_results_rag.json`, `backend/tests/fixtures/ckb/provider_results_smoke_ckb.json`, `backend/tests/fixtures/ckb/provider_results_smoke_rag.json`; `backend/tests/test_ckb_gap_contract.py` (10 def: `test_empty_answer_without_gap_object_does_not_score_one`, `test_valid_matched_gap_scores_one`, `test_gap_status_invalid_gap_payload_when_signal_is_broken`, `test_gold06_aspect_gap_detected_but_empty_answer_is_not` и др.); также обновлены `backend/tests/test_ckb_manifest_contract.py`, `backend/tests/test_ckb_benchmark.py`. | Сопровождение: новые provider-форматы/протоколы gap-сигнала добавлять только fail-closed с тестами. |
| D4 | Противоречивая разметка gold-06 | ЗАКРЫТ (P0-A, разметка/контракт) | Без изменений относительно предыдущего блока: commit `bc96e06`, `backend/tests/fixtures/ckb_gold/manifest.json`, `backend/tests/test_ckb_manifest_contract.py`. | Как прежде: требуется человеческое подтверждение трактовки gold-06/gold-05 (см. ниже). |
| D5 | Citation validity тавтологична после валидации | ЗАКРЫТ (P0-D) | Commit `ced911f` (`CKB citation validity: структурная проверка отделена от source-resolution`); `scripts/ckb_benchmark.py` (`structural_candidate_validity` по всем сырым кандидатам до фильтрации с raw/accepted/rejected/rejection_reasons; `citation_validity_v2` с source-resolution по корпусу кейса, `not_applicable` без корпуса, не `1.0`; версии `ckb-bench-result-v1`/`ckb-metrics-v1`; `normalize_report` fail-closed на старый/голый формат); `backend/tests/test_ckb_citation_validity_contract.py` (6 def: `test_structural_candidate_validity_counts_all_raw_before_filtering`, `test_citation_validity_v2_unresolved_source_span_is_not_one`, `test_citation_validity_v2_is_one_only_for_resolved_matching_source`, `test_citation_validity_v2_not_applicable_without_corpus`, `test_normalized_report_rejects_citation_metric_without_required_fields`, `test_report_schema_separates_structural_and_v2_and_keeps_required_fields`). | Нужны человеческие решения: канонический источник корпуса для `citation_validity_v2`, знаменатель/семантика `unresolved_source` и политика для non-manifest корпусов (см. ниже). |
| D6 | Слабая валидация манифеста (fail-open) | ЗАКРЫТ (P0-A, в объёме коммита) | Без изменений относительно предыдущего блока: commit `bc96e06`, `scripts/ckb_benchmark.py`, `backend/tests/test_ckb_manifest_contract.py`. | Как прежде: не заявляется закрытие P0-C/D/E и не заявляется полная будущая schema-эволюция; любые новые поля/контракты добавлять fail-closed с тестами. |
| D7 | Non-parity builtin merge vs shadow merge | ЗАКРЫТ (D7) | Commit `3d045b5` (`CKB merge parity: builtin, shadow и bridge сведены к одному контракту`); `backend/tests/test_ckb_merge_parity.py` (12 тестов T1-T12, сравнение включает конфликт-записи и payload metadata); исправлены дедуп-ключ, фиксация конфликтов, casefold quote, tie-break, strict-режим shadow при сохранении legacy-контракта; `production_eligible=False` сохранён. Проверки: parity 12 passed, полный `-k ckb` 346 passed, 1 skipped (symlink на Windows), 0 failed, ruff чист; 800/800 фазз-наборов совпали в builtin/shadow/bridge. | Остались продуктовые решения (не блокируют parity): судьба legacy fallback в shadow, иерархия ошибок, политика конфликта версии, единый source label (`merged` vs `rag+ckb`). |
| D8 | Отчёт/CLI не маркируют источник кандидатов как oracle/synthetic fixture | ЗАКРЫТ (P0-E) | Commit `de11cff` (`CKB benchmark: типизация прогона и запрет quality claims`); `scripts/ckb_benchmark.py` (`run_kind`/`candidate_source_kind`/`claims_allowed`/`claim_block_reason`, fixture wiring oracle+claims_allowed=false, `assert_quality_claims_allowed`, fail-closed `normalize_report`, CLI флаги/конфликт/баннер); `backend/tests/test_ckb_run_kind_contract.py` (10 def, см. D1/D8 доказательства выше). | Сопровождение: при добавлении новых run kind/source kind держать guard fail-closed и явно фиксировать `claims_allowed`/причину. |

Примечание по доказательствам (обновление): коммиты и состав изменений подтверждены по `git show --name-only`/`git show` (b66c982, ced911f, de11cff). Число тестов `342 passed, 1 skipped (symlink на Windows), 0 failed` для полного `-k ckb` на `de11cff` взято из отчёта субагента, не из самостоятельного прогона в этой сессии. Самостоятельный запуск тестов в этой сессии не выполнялся.

### Открытые решения (нужны человеку)

- Состав conflict pair у `gold-05`: подтвердить пару `[doc-5a:s1, doc-5b:s1]` (исходная/исправленная сумма) как каноническую группу конфликта; `doc-5b:s2` остаётся маркером исправления, не членом конфликтной пары.
- Трактовка `gold-06`: подтвердить как aspect-gap по дате (`doc-6a:s2`, `aspect=date`) при сохранённом evidence span суммы (`doc-6a:s1`); это не «пустой ответ вообще», а gap по конкретному аспекту.
- `citation_validity_v2` (D5, `ced911f`): подтвердить канонический источник корпуса для source-resolution, знаменатель/семантику `unresolved_source` и политику для non-manifest корпусов (в т.ч. допустимость `unresolved_source=0` у structural-метрики в текущем контракте).
- Run-kind/claims guard (D1/D8, `de11cff`): подтвердить контракт guard для `evaluation_trace` (сейчас claims жёстко заблокированы без real gold/adjudication, D-012) и default `run_kind` для non-oracle smoke (`db_projection_smoke` vs иной явный тип).

## Основание (прочитанные источники)

- `docs/research/CKB_ABC_HARNESS_DEFECTS.md` (аудит, дата 2026-12-07; зафиксирован запуск `tests/test_ckb_shadow_merge.py` — `10 passed`).
- `docs/research/CKB_SHADOW_MERGE_PARITY.md` (статический разбор parity, `synthetic; real_metrics_claimed=false`).
- `scripts/ckb_benchmark.py` (runner/метрики/merge/валидация).
- `backend/app/services/ckb/shadow_merge.py` (shadow merge).
- `backend/tests/fixtures/ckb_gold/manifest.json` (10 synthetic кейсов `gold-01`..`gold-10`).
- `docs/testing/CKB_GATE4_DECISION.md` (CONDITIONAL PASS только для internal/local BUILD_ONLY; A/B/C quality claims запрещены).

Фактический статус метрик из существующих артефактов: `summary.real_metrics_claimed=false` (`scripts/ckb_benchmark.py:897-918`, `normalize_report` сохраняет summary: `925-959`; smoke evidence в `docs/testing/CKB_GATE4_DECISION.md:38-41`).

---

## 1. Таблица дефектов

> Исходный аудит на 2026-12-07, сохранён как история. Актуальный статус — таблицы «Статус на 2026-12-08» выше; строки ниже про открытые D3/D5/D7/D8 устарели (D3/D5/D7/D8 закрыты коммитами `b66c982`/`ced911f`/`3d045b5`/`de11cff`).

| ID | Дефект | Доказательство (файл:строка) | Влияние на выводы | Приоритет |
|---|---|---|---|---|
| D1 | Oracle-leakage by construction: provider results — hand-crafted fixture, совпадающие с gold; benchmark измеряет совпадение с заранее известными span ids | `manifest.json:44-91` (gold-01 ожидает `doc-1a:s1`/`doc-1b:s1`); `scripts/ckb_benchmark.py:128-151` (`FixtureProvider.retrieve` возвращает готовый объект по ключу), `382-384` (`_case_key`), `565-580`/`599-623`/`649-661` (метрики сравнивают `source_span_id` с gold). Подтверждение разложения ответов по режимам: `backend/tests/fixtures/ckb_gold/provider_results_rag.json:56-63,117-152` и `provider_results_ckb.json:56-63,117-142` (gold-04/gold-08/gold-09 присутствуют как precomputed ключи); аудит: `docs/research/CKB_ABC_HARNESS_DEFECTS.md:20-36`. | Любые числа A/B/C на этих fixtures отражают соответствие заранее подготовленных ответов манифесту, а не качество retrieval/RAG/CKB. Формулировки «CKB лучше RAG», «+X% recall», «merge доказал пользу» недопустимы. | P0 |
| D2 | Конфликтная метрика несогласована со схемой манифеста: код читает только `expected_conflict_groups`, не валидирует/не поддерживает `expected_conflicts`; конфликтный кейс без `expected_conflict_groups` становится `not_applicable` | `scripts/ckb_benchmark.py:663-694` (читает только `expected_conflict_groups`), `443-463` (валидация не проверяет конфликтные поля). `manifest.json:338-343` + `367-381` (gold-04 содержит обе схемы), `483-493` (gold-05 содержит `expected_conflicts`, но нет `expected_conflict_groups`) => для gold-05 код вернёт `not_applicable` по ветке `685-693`. | `conflict_preservation` занижает/скрывает покрытие конфликтов; отчёт может выглядеть «без провала», хотя кейс размечен как conflict/correction. Сравнение режимов по конфликтам недостоверно. | P0 |
| D3 | Gap detection тавтологичен: ожидаемый gap считается успехом при `len(candidates)==0`; структура gap не проверяется | `scripts/ckb_benchmark.py:597` (`expected_gap` bool), `696-708` (`detected = len(candidates) == 0`), `460-461` (валидация только bool). `manifest.json:564-571` (`expected_gaps` с деталями есть), но код их не читает. | Любой «пустой» ответ получает `1.0` по gap detection на expected-gap кейсах. Метрика не отличает «система обнаружила gap и объяснила его» от «система ничего не вернула / упала в пустоту». | P0 |
| D4 | Противоречивая разметка gold-06: `expected_gap=true` и одновременно есть gold spans/refs; метрики противоречат друг другу | `manifest.json:527-539` (`gold_refs`/`expected_spans` содержат `doc-6a:s1`), `564-572` (`expected_gaps` есть и `expected_gap: true`). Метрика coverage/precision/recall поощряет возврат span (`scripts/ckb_benchmark.py:599-623,649-661`), gap detection поощряет пустой ответ (`696-708`). | Один и тот же кейс одновременно «требует» вернуть span и вернуть пустоту. Агрегатные выводы по gap/recall на synthetic наборе интерпретировать нельзя. | P0 |
| D5 | Citation validity тавтологична после валидации (измеряет то же, что уже отфильтровано) | Валидация кандидата: `scripts/ckb_benchmark.py:465-498`. Подсчёт метрики: `624-646`. Кандидаты валидируются до метрик: `853-856`; fixture loader тоже валидирует: `500-548` (`547`). | `citation_validity` выглядит как quality metric, но фактически подтверждает только структурную форму уже принятого кандидата. Нельзя использовать как доказательство корректности цитирования/провенанса. | P0 |
| D6 | Слабая валидация манифеста (fail-open по схеме/согласованности) | `scripts/ckb_benchmark.py:417-463` проверяет только базовые поля и частично `gold_refs/expected_spans/expected_gap`; нет проверки схем `expected_conflict_groups/expected_conflicts/expected_gaps`, уникальности span, принадлежности doc_id к `input_refs`, согласованности gap vs spans, типов внутри conflict/gap структур. | Некорректный/противоречивый gold проходит в run и даёт ложные `ok/not_applicable` метрики. Ошибка данных маскируется под результат. | P0 |
| D7 | Non-parity builtin merge vs shadow merge (контракт различается) | Ключ/валидация/сортировка builtin: `scripts/ckb_benchmark.py:154-254`, `386-393`, `466-498`. Shadow: `backend/app/services/ckb/shadow_merge.py:71-173`. Мост harness: `scripts/ckb_benchmark.py:275-369` (shadow оборачивается builtin-валидацией). Различия зафиксированы: `docs/research/CKB_SHADOW_MERGE_PARITY.md:16-27,36-61`. | Режим C (`--merge-provider builtin|shadow`) несопоставим без явной оговорки: число кандидатов, winner payload, порядок и reject/accept поведение различаются. Исторические/будущие C-результаты нельзя смешивать. | P1 |
| D8 | Отчёт/CLI не маркируют источник кандидатов как oracle/synthetic fixture | `scripts/ckb_benchmark.py:128-151` (fixture = просто JSON по ключу), `961-972`/`1017-1058` (загрузка/выбор провайдера), summary содержит только `real_metrics_claimed=False` (`897-918`), нет поля `fixture_kind/source_kind`. Контекст ограничения: `docs/testing/CKB_GATE4_DECISION.md:31,78-79,93-94`. | Даже при `real_metrics_claimed=false` отчёт можно ошибочно прочитать как quality benchmark. Нужна явная типизация прогона (`smoke_oracle_fixture` vs `evaluation_trace`). | P1 |

---

## 2. Минимальная правка и проверка (по каждому дефекту, без кода)

### D1 — Oracle-leakage by construction
- Минимальная правка:
  - Разделить режимы запуска harness на `smoke_oracle_fixture` и `evaluation_trace` (имена — в manifest/report metadata). Для `smoke_oracle_fixture` явно писать в отчёт, что candidates — hand-crafted/oracle fixture, а не вывод retrieval.
  - Ввести в schema отчёта/провайдера обязательное поле источника кандидатов (`candidate_source_kind`: `oracle_fixture` | `synthetic_projection` | `real_trace` | `db_projection`) и fail-closed отказ от агрегированных quality-claims при `oracle_fixture`.
  - Отдельно сохранить текущие `provider_results_*.json` как smoke/oracle fixtures (не удалять историю), но исключить их из любого пути, который называется evaluation/quality.
  - Для реального evaluation-path (будущий) принимать только provider traces с provenance запуска (provider, timestamp/run id, query inputs hash), без ручного совпадения с gold span ids.
- Как проверить тестом (без кода):
  - Юнит/контрактный тест загрузки отчёта: при fixture provider source в summary/manifest metadata присутствует `candidate_source_kind=oracle_fixture` и текстовый/булевый guard, запрещающий quality claim.
  - Тест CLI/runner: запуск с fixture results создаёт отчёт со статусом smoke/oracle, а не evaluation.
  - Тест схемы отчёта: отсутствие `candidate_source_kind` в evaluation-режиме => fail-closed ошибка.
  - Негативный тест: попытка сформировать «evaluation» отчёт из `backend/tests/fixtures/ckb_gold/provider_results_*.json` отклоняется.

### D2 — Конфликтная метрика / схема
- Минимальная правка:
  - Зафиксировать один машинно-читаемый контракт конфликта для метрики (рекомендуется канонический `expected_conflict_groups: list[list[source_span_id]]`; `expected_conflicts` оставить как человекочитаемую аннотацию, но не как скрытый источник истины для метрики).
  - Валидация манифеста: если есть `expected_conflicts`/конфликтный `task_type`, но нет валидного `expected_conflict_groups` — fail-closed `invalid_manifest` (не `not_applicable`).
  - Валидировать, что все span ids в conflict groups существуют в `expected_spans/gold_refs`/`gold_spans` кейса.
- Как проверить тестом:
  - Тест на `gold-05`-подобный кейс (есть `expected_conflicts`, нет `expected_conflict_groups`): loader/validator возвращает ошибку валидации.
  - Тест на `gold-04`-подобный кейс (есть валидный `expected_conflict_groups`): метрика считается как `ok` и использует группы.
  - Тест на конфликтную группу с неизвестным span id: fail-closed.
  - Тест на пустую/не-списковую группу: fail-closed.

### D3 — Gap detection
- Минимальная правка:
  - Определить gap detection через явный результат: кандидат/объект gap с типом/причиной (например, `gaps[]` или нормализованный `gap_detected` + reason), а не через пустоту `candidates`.
  - Различать статусы `gap_detected`, `no_candidates`, `candidates_without_gap`, `invalid_gap_payload`.
  - Для `expected_gap=true` требовать машинно-читаемый `expected_gaps[]` (тип + привязка к span/event/query) и считать метрику только по совпадению ожидаемого gap с фактическим gap-объектом.
- Как проверить тестом:
  - Позитив: `expected_gap=true`, provider вернул явный gap-объект нужного типа => `gap_detection=1.0` (или эквивалентный ok).
  - Негатив: `expected_gap=true`, provider вернул пустой список кандидатов без gap-объекта => не `ok/1.0`, а fail/`no_gap_signal`.
  - Негатив: provider вернул нерелевантный gap-объект => не засчитывается.
  - Негатив: `expected_gap=true`, но `expected_gaps[]` отсутствует/невалиден => `invalid_manifest`.

### D4 — Противоречивый gold-06
- Минимальная правка:
  - Привести кейс к одной семантике. Для OCR uncertainty (как в `notes`/`expected_gaps`) зафиксировать правило: gold span может существовать как source evidence, но кейс ожидает явный gap/uncertainty по конкретному аспекту (например, `doc-6a:s2` дата неразборчива), а не «пустой ответ вообще».
  - В manifest validator запретить комбинацию `expected_gap=true` + «ожидается пустой ответ» без детализации, если одновременно есть `expected_spans/gold_refs`; требовать явный режим оценки (gap-on-span/aspect).
  - Обновить `notes` кейса так, чтобы он описывал проверяемый контракт, а не общий «gap».
- Как проверить тестом:
  - Тест валидации манифеста: текущая противоречивая форма (`expected_gap=true` + non-empty expected_spans + отсутствие gap-mode) отклоняется.
  - Тест кейса после правки: gap-метрика и span-метрика оценивают разные, явно объявленные ожидания и не конфликтуют.
  - Regression: `load_manifest()` падает на противоречивом кейсе, а не пропускает его.

### D5 — Тавтологическая citation_validity
- Минимальная правка:
  - Переименовать текущую метрику в `structural_candidate_validity` (или эквивалент) и не называть её citation validity/quality.
  - Считать её до фильтрации/отбраковки, отдельно фиксируя `accepted_candidates`, `rejected_candidates`, `rejection_reasons`.
  - Настоящую citation validity (если нужна) определить отдельно: ссылка указывает на существующий source span в corpus/projection, quote совпадает/нормализованно сопоставим с источником, `document_id` принадлежит case.
- Как проверить тестом:
  - Тест: provider возвращает смешанный набор (валидный + невалидный по структуре) => отчёт содержит оба счётчика и метрика считается по исходному набору.
  - Тест: структурно валидный, но несуществующий `source_span_id` (для citation-validity-v2) помечается как invalid citation.
  - Тест: после переименования старое имя `citation_validity` не используется как quality claim без дисклеймера/новой семантики (schema/version bump).

### D6 — Слабая валидация манифеста
- Минимальная правка:
  - Расширить `validate_manifest_case()` до fail-closed schema checks: типы/shape для `expected_conflict_groups`, `expected_conflicts`, `expected_gaps`, `gold_refs`, `expected_spans`.
  - Проверять согласованность: все `document_id` из refs/spans/gaps присутствуют в `input_refs`; `source_span_id` уникален в пределах кейса (где применимо); `expected_gap=true` требует валидный `expected_gaps[]`; конфликтные ожидания требуют валидный conflict key.
  - Проверять взаимоисключения/совместимость режимов метрик (см. D2/D3/D4).
- Как проверить тестом:
  - Параметризованный негативный набор: неизвестный doc_id, дублирующийся span id, конфликт без группы, gap=true без expected_gaps, пустой source_span_id, неверный тип поля.
  - Позитивный smoke на текущем исправленном manifest (после приведения кейсов к контракту).
  - Тест, что `load_manifest()` отклоняет manifest с первой некорректной структурой (fail-closed).

### D7 — Non-parity builtin vs shadow merge
- Состояние после фикса:
  - Унифицирован общий merge-contract поведения и статуса; не требуется опираться на эквивалентность C_builtin и C_shadow для верифицируемых claims.
  - Закрыты все пять различий риска, зафиксированные как parity note: нормализация score (fail-closed), merge-ключ (span-only или span+doc+quote), metadata payload (winner/tie/merge/conflict-log), порядок кандидатов, нормализация `source="merged"` на выходе, propagation `question_id/version_id`.
  - В отчёте режима C сохраняются поля `merge_provider`, `merge_policy`, `merge_contract_version` и маркируются как non-equivalence для исторических запусков.
- Принятые решения по 4 открытым вопросам (2026-12-09, рабочее дерево; см. `docs/testing/CKB_MERGE_DECISIONS_OPTIONS.md`):
  - **1A** legacy fallback `document_id + normalized quote` помечен deprecated (`DeprecationWarning` при фактическом использовании, только `strict=False`); harness/benchmark работает в `strict=True` без fallback.
  - **2A** классы ошибок layer-local, но добавлен нейтральный семантический `code`; bridge/harness/parity проверяют код.
  - **3** конфликт `version_id` на одном span фиксируется явно (`metadata_conflicts`/`merge_conflicts=["version_id"]`), без silent-скрытия и без открытия нового вопроса; fail-closed остаётся для cross-case/cross-question/некорректного payload.
  - **4B** канонический мультиисточниковый source label = `merged` (shadow/harness/bridge); составной `rag+ckb` не используется, `sources` сохраняется как provenance.
- Что проверяет тест:
  - 12 parity/contract тестов (см. раздел 4) и одинаковый кейс на builtin и shadow (включая через `ShadowMergeProvider` bridge) для совпадения кандидатов/конфликтов/код-ошибки.
  - Gate тесты: если merge contract/version отличается; при неизвестном контракте run fail-closed.
### D8 — Нет маркировки oracle/synthetic источника
- Минимальная правка:
  - Добавить в raw/normalized report обязательные поля: `run_kind` (`smoke_oracle_fixture`/`evaluation_trace`/`db_projection_smoke`), `candidate_source_kind`, `real_metrics_claimed` (уже есть), `claims_allowed=false` для oracle fixture.
  - В CLI печатать однозначный баннер/поле в JSON о запрете quality claims для fixture/oracle.
  - В docs/testing шаблоне запуска разделить команды smoke и evaluation.
- Как проверить тестом:
  - Тест normalized report: поля `run_kind`/`candidate_source_kind` присутствуют и стабильны.
  - Тест на fixture run: `claims_allowed=false`.
  - Тест на отсутствие обязательного поля в будущем evaluation path: fail-closed.

---

## 3. Как сделать метрики не-тавтологичными

### 3.1 Конфликты: `expected_conflicts` vs `expected_conflict_groups`

Проблема (факт): `compute_metrics()` читает только `expected_conflict_groups` (`scripts/ckb_benchmark.py:663-694`), а manifest хранит и `expected_conflict_groups`, и `expected_conflicts` (`manifest.json:338-343`, `367-381`, `483-493`).

Контракт, который нужно закрепить:
- **Единый источник для machine-metric**: `expected_conflict_groups`.
- **Форма**: список непустых списков `source_span_id` (или эквивалентных стабильных span keys), каждая группа — набор span ids, которые должны быть сохранены вместе.
- **`expected_conflicts`**: допускается только как аннотация (тип/резолюция/описание) и не участвует в автоматическом подсчёте, пока не введён отдельный versioned контракт.
- **Fail-closed правила**:
  - conflict case/task type без `expected_conflict_groups` => `invalid_manifest`;
  - неизвестный span id в группе => `invalid_manifest`;
  - пустая/дублирующая группа => `invalid_manifest`;
  - если в аннотации `expected_conflicts` есть span ids, не покрытые группами, => `invalid_manifest` (дрейф схем).

Не-тавтологичная проверка:
- считать не «есть ли поле», а `preserved_groups / declared_groups`, где группа засчитана только при наличии всех её span ids в фактических кандидатах/результатах после нормализации.
- отдельно репортить `missing_group_members` по каждой группе (для диагностики), но не как pass/fail quality claim.

### 3.2 Gap detection

Проблема (факт): `expected_gap` — bool; успех = `len(candidates)==0` (`scripts/ckb_benchmark.py:597,696-708`), `expected_gaps[]` игнорируется (`manifest.json:564-571,621-628`).

Контракт:
- `expected_gap=true` требует `expected_gaps[]` с machine-readable полями: `gap_id`, `type`, привязка (`span_id`/`expected_event`/`question_scope`), `reason`.
- Ожидание gap не означает «ответ пустой». Оно означает «система вернула явный gap сигнал корректного типа/привязки».
- Различать:
  - `gap_detected` — есть валидный gap-объект, совпавший с expected.
  - `no_candidates` — пусто, но gap не обнаружен.
  - `wrong_gap` — gap есть, но тип/привязка не совпали.
  - `contradictory_answer` — одновременно утверждение и отсутствие требуемого gap-сигнала (для кейсов uncertainty).

Не-тавтологичная проверка:
- матчить expected gap по ключам (`type` + target id/event), а не по пустоте.
- для OCR/uncertainty кейсов (gold-06 паттерн) оценивать «gap по аспекту» отдельно от «span retrieved».

### 3.3 Citation validity

Проблема (факт): валидатор и метрика используют одинаковые структурные условия (`scripts/ckb_benchmark.py:465-498,624-646`), а кандидаты валидируются до метрик (`547,853-856`).

Контракт:
- Текущую метрику переименовать в `structural_candidate_validity` (schema bump).
- Ввести настоящую `citation_validity_v2` только когда есть проверяемый источник истины (manifest spans/projection/DB source spans): проверка существования `source_span_id`, принадлежности `document_id` case/input refs, совпадения quote/quote_hash с источником.
- Считать validity в два этапа:
  1. pre-validation (сырой provider output) — ловит мусор/битые ссылки;
  2. post-resolution (против source corpus/projection) — ловит «структурно красиво, но не из источника».

Не-тавтологичная проверка:
- знаменатель для structural validity = все сырые кандидаты до reject.
- для citation validity v2 = кандидаты, дошедшие до source-resolution; отдельный счётчик `unresolved_source`.
- запретить отчёт с одним только `1.0` без полей raw/rejected/unresolved.

### 3.4 Общий guard для всех метрик

- Любая метрика имеет `status` из конечного набора (`ok`, `no_gold`, `not_applicable`, `invalid_manifest`, `invalid_result`) и machine-readable `reason`.
- `not_applicable` допустим только когда неприменимость доказана схемой кейса, а не отсутствием поля из-за дрейфа.
- Агрегация не должна маскировать `invalid_manifest` (invalid кейсы = отдельный счётчик, не «тихо пропущено»).

---

## 4. Политика паритета builtin vs shadow

### 4.1 Контракт, который нужно закрепить

Источник расхождений: `docs/research/CKB_SHADOW_MERGE_PARITY.md:16-27,36-61`, код `scripts/ckb_benchmark.py:154-254,386-393,466-498` и `backend/app/services/ckb/shadow_merge.py:71-173`.

Единый контракт (целевой, фиксируется до сравнения C-режимов):

| Тема | Целевой контракт | Почему |
|---|---|---|
| Отрицательный score | Fail-closed в обеих реализациях (`score < 0` => ошибка). | Builtin сейчас fail-open по знаку (`ckb_benchmark.py:490-491`), shadow fail-closed (`shadow_merge.py:108-109`). |
| Допустимые source | На входе только `rag`/`ckb`; `merged` на входе запрещён. На выходе единый label (`merged` или `rag+ckb`) — один, зафиксированный в schema. | Сейчас builtin допускает `merged` (`ckb_benchmark.py:492-495`), shadow нет (`shadow_merge.py:113-114`). |
| Дедуп-ключ | Ключ по `case_id + source_span_id` когда `source_span_id` есть; fallback без span запрещён в harness benchmark-режиме (fail-closed), т.к. benchmark уже требует span (`ckb_benchmark.py:486-487`). | Убирает расхождение span-only vs span+doc+quote (`ckb_benchmark.py:386-393` vs `shadow_merge.py:72-80`). |
| Коллизия одинакового span с разным payload | Не терять данные молча: при конфликте `document_id`/quote/critical metadata — fail-closed `merge_conflict` (или явный conflict record). Для некритичных metadata — детерминированный merge с логом. | Сейчас shadow теряет doc/quote/metadata второго (`shadow_merge.py:121-134`), builtin теряет metadata проигравшего (`ckb_benchmark.py:193-233`). |
| Tie-break | Один детерминированный порядок: `score desc`, затем `document_id`, затем `source_span_id`, затем normalized quote, затем source; без hash. | Сейчас порядок/ключи различаются (`ckb_benchmark.py:232-240` vs `shadow_merge.py:159-166`). |
| Winner semantics | Явно определён: «winner» выбирается только при разрешённом merge; при конфликте критичных полей winner не угадывается. | Сейчас builtin выбирает winner по score/tie (`ckb_benchmark.py:193-210`), shadow берёт первого (`shadow_merge.py:119-134`). |
| Propagation полей | `case_id`, `question_id`, `version_id`, `document_id`, `source_span_id`, `quote`, `score`, `sources`, `metadata`, `production_eligible` — одинаково определены. `question_id` проверяется в обеих реализациях. | Shadow теряет question/version/latency (`shadow_merge.py:29-60`), builtin несёт (`ckb_benchmark.py:57-94`). |
| Bridge | `ShadowMergeProvider` (`scripts/ckb_benchmark.py:275-369`) не должен менять семантику относительно прямого shadow merge; pre-validation и маппинг фиксируются тестами. | Сейчас bridge навязывает builtin-валидацию до shadow (`306-310`). |
| Production guard | Любой shadow/merge результат в этом harness: `production_eligible=False`/non-production marker; не использовать в production evaluator/pipeline. | Уже есть (`shadow_merge.py:60,173`, `ckb_benchmark.py:350,366`) — закрепить регрессионно. |

### 4.2 12 тестов, необходимых для фиксации паритета

(Список согласован с `docs/research/CKB_SHADOW_MERGE_PARITY.md:62-76`; ниже — формат проверки без кода.)

1. **T1 Negative score parity** — вход с `score=-1.0` для rag/ckb: builtin и shadow оба reject fail-closed с одинаковым классом/маппингом ошибки; bridge `ShadowMergeProvider` даёт тот же исход.
2. **T2 Same span, different quote** — один `source_span_id`, разные quote: зафиксированный исход (reject conflict или deterministic merge) одинаков в builtin/shadow; исходные quote не теряются молча.
3. **T3 Same span, different document_id** — один `source_span_id`, разные `document_id`: одинаковый исход; `document_id` не теряется молча.
4. **T4 Same span, conflicting metadata** — разные `page/evidence_id/version` при одном span: одинаковая стратегия (winner/merge/conflict); конфликтующие значения не перезаписываются незаметно.
5. **T5 Same span, score tie** — равный score, разный payload: одинаковый tie-break и одинаковый winner/ошибка в обеих реализациях.
6. **T6 Sort parity** — tie по score при разных `source_span_id/document_id/quote`: одинаковый порядок (doc/span/normalized quote), без hash-зависимости.
7. **T7 Source label parity** — множественные источники дают один канонический label; входной `source="merged"` отклоняется одинаково.
8. **T8 Invalid record matrix** — пустой `source_span_id`, пустой `document_id`, пустой quote, отрицательный score, нечисловой score, неизвестный source, cross-case, cross-question: одинаковая accept/reject матрица.
9. **T9 Question/version propagation** — `question_id/version_id` проверяются и/или сохраняются одинаково; mismatch fail-closed.
10. **T10 Empty input parity** — пустые rag+ckb, отсутствующий case_id, отсутствие обязательного входа: одинаковое fail-closed поведение.
11. **T11 Bridge parity** — одинаковые кейсы через `--merge-provider builtin` и `--merge-provider shadow` (включая pre-validation) дают одинаковый семантический результат/ошибку.
12. **T12 No-production guard** — любой результат shadow/builtin merge path в harness помечен non-production; регрессия на отсутствие `production_eligible=True` в этом контуре.

Критерий прохождения parity-пакета: все 12 тестов зелёные для обеих реализаций и для bridge; до этого режим C не используется в сравнительных выводах.

---

## 5. Definition of Done для harness

### 5.1 Допустимые утверждения после ремонта

Допустимы только при выполненных условиях:

| Утверждение | Допустимо только если |
|---|---|
| «Harness детерминированно исполняется на fixture/smoke данных» | Есть smoke-run на фиксированных fixtures; отчёт содержит `run_kind=smoke_oracle_fixture` (или эквивалент), `candidate_source_kind=oracle_fixture|synthetic_projection`, `real_metrics_claimed=false`, `claims_allowed=false`. |
| «Harness корректно валидирует manifest/кандидатов (fail-closed)» | D6 закрыт: негативные schema/consistency тесты зелёные; противоречивые кейсы (D2/D4 класс) отклоняются при загрузке. |
| «Метрики считаются по зафиксированному контракту» | Для каждой метрики есть версия/definition; `citation_validity` не используется в старой тавтологичной семантике без rename/schema bump; gap/conflict метрики имеют явные machine-readable ожидания. |
| «Mode C builtin/shadow сравнимы в пределах synthetic smoke» | D7 закрыт: 12 parity-тестов зелёные, контракт версионирован, отчёт содержит `merge_provider`/`merge_contract_version`. Без этого сравнение C_builtin vs C_shadow запрещено. |
| «На реальных traces получены измерения X/Y/Z» | Только после отдельного evaluation-trace режима: `candidate_source_kind=real_trace` или `db_projection` с provenance, real gold/adjudication (D-012), запрет oracle fixtures, reproducible run metadata. До этого любые quality-числа — невалидны. |

### 5.2 Обязательные evidence-артефакты DoD

- Обновлённый manifest schema/validator + негативные тесты.
- Обновлённые fixture/manifest кейсы без противоречий (gold-05/gold-06 классы).
- Отчёт smoke-run с явным `run_kind/candidate_source_kind/claims_allowed`.
- Parity test report (12 тестов) для builtin+shadow+bridge.
- Документированный запрет quality claims при oracle fixtures (в README/decision/report).

### 5.3 Жёсткий стоп-критерий (не DoD)

- Любой `invalid_manifest`/schema drift проходит в `ok`.
- Пустой/некорректный ответ по кейсу/субагенту считается валидным, если выглядит иначе gap signal.
- Нет запретов в доктрине CKB/RAG/merge на synthetic/oracle fixtures.

Примечание (статус на 2026-12-09): пункты D7 parity и 4 открытых вопроса после D7 закрыты в рабочем дереве (см. раздел D7 и `docs/testing/CKB_MERGE_DECISIONS_OPTIONS.md`). Открытым остаётся не merge-parity, а переход от harness/smoke к real-trace evaluation (D-012/provenance) и решение GATE 4.

---

## 6. Явные запреты

1. **Не подавлять дефекты в allow-файле / ignore-листе / xfail без исправления контракта.** Расхождение должно быть либо исправлено, либо переведено в явный fail-closed контракт с тестом.
2. **Не объявлять реальные метрики по synthetic gold / oracle fixtures.** Формулировки с процентами/улучшениями качества допустимы только для real-trace evaluation при закрытом D-012 и provenance.
3. **Не называть fixture-run «evaluation», «representative», «production-like», «real-case».** Только `smoke`/`oracle_fixture`/`synthetic_projection` с `real_metrics_claimed=false`.
4. **Не сравнивать C_builtin и C_shadow как эквивалентные до закрытия D7/T1-T12.** (D7 закрыт `3d045b5`, T1-T12 пройдены; сравнение — только в пределах зафиксированного parity-контракта.)
5. **Не лечить D4/D2/D3 ослаблением метрики до «всегда not_applicable/ok».** Некорректная разметка должна давать `invalid_manifest`.
6. **Не обходить архитектурный контракт CKB runtime.** Harness-ремонт не даёт права включать CKB в production path, монтировать router, ослаблять fail-closed gates или заявлять SHADOW/ACTIVE readiness (`docs/testing/CKB_GATE4_DECISION.md:22-31,93-94`).

---

## P0-список (что чинить первым)

1. **P0-A (D6+D4): fail-closed валидация манифеста + устранение противоречий кейсов.** Сначала запретить противоречивые/неполные gold-кейсы (`gold-06` gap+spans без режима, `gold-05` conflict без machine-readable group, неизвестные span refs). Иначе любые метрики остаются недостоверными.
2. **P0-B (D2): контракт конфликтов.** Зафиксировать `expected_conflict_groups` как machine-source, валидировать схему/ссылки, убрать молчаливый `not_applicable` для конфликтных кейсов.
3. **P0-C (D3): gap detection по явному gap-сигналу.** Заменить семантику «пусто = gap найден» на матчинг явного gap-объекта с `expected_gaps[]`; пустой ответ не считается успехом.
4. **P0-D (D5): убрать тавтологию citation validity.** Переименовать в structural validity / считать pre-validation; реальную citation validity отделить и привязать к source-resolution.
5. **P0-E (D1+D8): честная типизация прогона и guard против quality claims.** Обязательные `run_kind/candidate_source_kind/claims_allowed`; fixture/oracle run не может порождать quality-вывод.

P1 (после P0): D7 parity контракт + 12 тестов builtin/shadow/bridge, затем D8 шаблоны отчётов/документация запуска. **[ВЫПОЛНЕНО: D7 закрыт `3d045b5` (T1-T12), D8 закрыт `de11cff`.]**

## Какие выводы будут допустимы после ремонта

После ремонта будут допустимы только ограниченные выводы:

- «Synthetic smoke/oracle harness исполняется детерминированно, fail-closed на невалидных manifest/candidate данных, и метрики считаются по versioned контракту без oracle-двусмысленности.»
- «Для fixture/oracle smoke-run режимы A/B/C дают такие-то значения *по smoke-контракту*; это проверка harness/контракта, а не качество retrieval/CKB/RAG.»
- «Builtin и shadow merge эквивалентны/не эквивалентны» — только после прохождения T1-T12 на зафиксированном контракте; до этого сравнение запрещено. (T1-T12 пройдены при закрытии D7, `3d045b5`.)

После ремонта всё ещё будут **недопустимы** выводы о реальном качестве («CKB лучше RAG», «recall вырос на N%», «gap/conflict detection доказан на реальных делах», «citation validity подтверждает юридическую корректность») до отдельного evaluation-trace прогона на реальных/размеченных данных с закрытым D-012 и provenance.
