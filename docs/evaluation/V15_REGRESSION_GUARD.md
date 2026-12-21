# V15 Regression Guard — проверка после перезапуска draft-fix

Дата: 2026-12-07  
Статус: чек-лист перед Kaggle-перезапуском v15 (код не менялся в рамках этого документа).  
Основание: `writing-block (20).md` / Phase 0–8, фактические артефакты v15.

## Цель

Проверить, что исправление draft-кейсов (патч промпта + инъекция материалов дела) улучшает или не ломает draft, **не ухудшая** остальные 32 кейса и форматные метрики. Прогон сравнивается с зафиксированным baseline-прогоном `artifacts/kaggle/v15_output/v15/v15_summary.json` (Kaggle, ядро `orel1986/courtdraft-drtulu-eval-v15`, v3, 2026-12-06, `n=34`, одна рука `drtulu_lora`, 5 вариантов).

Уточнение (2026-12-08): этот baseline v3 содержит 2 draft-кейса и не содержит val-кейсов, поэтому для draft-метрик он не сопоставим. Для draft baseline — v5 (9 кейсов): `docs/evaluation/V15_DRAFT_RESULT_V5.md` и `artifacts/kaggle/v15_output_v5/postrun.json`. Не-draft часть (32 записи) при расширении набора не менялась, поэтому числа v3 по ней остаются сопоставимыми. Значения `draft_coverage=0.0` и `draft_n=2` из v3 не использовать как текущие.

## Источники фактов (только чтение)

- `scripts/kaggle/v15_eval/draft_diagnostics.py` — классификация draft-ответов (`refusal` / `draft_without_citations` / `draft` / `run_error`), strict/atomic coverage.
- `scripts/kaggle/v15_eval/package.py` — сборка staging-бандла, overlay, patch draft, evidence injection, fail-closed verify.
- `scripts/kaggle/v15_eval/draft_evidence.py` — инъекция tool-результатов только в draft user message.
- `scripts/kaggle/patch_draft_prompts.py` — добавление draft-рамки только в draft system/user.
- `artifacts/kaggle/v15_output/v15/v15_summary.json` — прошлые значения.
- `docs/evaluation/V15_STRUCTURED_OUTPUT_FIX_REPORT.md` — контекст дефекта и риски.

## 1. Таблица «метрика → прошлое значение → допустимое изменение → как проверить»

Прошлые значения взяты **только** из `artifacts/kaggle/v15_output/v15/v15_summary.json` (`runs.<variant>.arms.drtulu_lora.*`). Для каждой метрики указан вариант. Дроби в скобках — из тех же полей (`*_ok/*_total`, `*_n`), где они есть в summary.

| Метрика | Вариант (v15_summary.json) | Прошлое значение | Допустимое изменение | Как проверить |
|---|---|---:|---|---|
| `fact_recall` | A `baseline` | 0.3269230769230769 (32.69%, n=26) | Не ниже baseline того же варианта; падение > 1 кейса из 26 (≈3.85 п.п.) = регрессия. Учитывать малый знаменатель (`fact_recall_n=26`). | `results.json` нового прогона: `arms.drtulu_lora.fact_recall` и `fact_recall_n`. Сравнивать **только внутри того же варианта/датасета/руки**. |
| `fact_recall` | B `schema` | 0.36538461538461536 (36.54%, n=26) | Как выше. | То же. |
| `fact_recall` | C `schema_example` | 0.40384615384615385 (40.38%, n=26) | Как выше. | То же. |
| `fact_recall` | D `constrained` | 0.4423076923076923 (44.23%, n=26) | Как выше. | То же. |
| `fact_recall` | E `evidence_pack` | 0.40384615384615385 (40.38%, n=26) | Как выше. | То же. |
| `link_accuracy` | A `baseline` | 0.3333333333333333 (33.33%, n=3) | Не ниже baseline того же варианта; знаменатель = 3, сдвиг на 1 кейс = 33.33 п.п., поэтому трактовать только как сигнал, не как статистику. | `results.json`: `link_accuracy`, `link_accuracy_n`. При расхождении смотреть `results_details.jsonl` по task=`link`. |
| `link_accuracy` | B `schema` | 0.6666666666666666 (66.67%, n=3) | Как выше. | То же. |
| `link_accuracy` | C `schema_example` | 0.6666666666666666 (66.67%, n=3) | Как выше. | То же. |
| `link_accuracy` | D `constrained` | 0.6666666666666666 (66.67%, n=3) | Как выше. | То же. |
| `link_accuracy` | E `evidence_pack` | 0.6666666666666666 (66.67%, n=3) | Как выше. | То же. |
| `citation_precision` | A `baseline` | 0.5263157894736842 (52.63%, 10/19) | **Не ниже baseline A (52.63%)** и не ниже baseline того же варианта. Любое падение — красный флаг (см. раздел 4). | `results.json`: `citation_precision`, `citation_precision_ok`, `citation_precision_total`. Дополнительно проверить draft-кейсы на выдуманные цитаты. |
| `citation_precision` | B `schema` | 0.6818181818181818 (68.18%, 15/22) | Не ниже 0.6818 для B; не ниже A. | То же. |
| `citation_precision` | C `schema_example` | 0.7272727272727273 (72.73%, 16/22) | Не ниже 0.7273 для C; не ниже A. | То же. |
| `citation_precision` | D `constrained` | 0.9444444444444444 (94.44%, 17/18) | Не ниже 0.9444 для D; не ниже A. | То же. |
| `citation_precision` | E `evidence_pack` | 0.6190476190476191 (61.90%, 13/21) | Не ниже 0.6190 для E; не ниже A. | То же. |
| `hallucination_avg` | A `baseline` | 0.8529411764705882 | **Не выше** baseline того же варианта. Рост = красный флаг. | `results.json`: `hallucination_count_avg`, `hallucination_count_total`. При росте сверить `results_details.jsonl` на invented facts/citations. |
| `hallucination_avg` | B `schema` | 0.7058823529411765 | Не выше 0.7059. | То же. |
| `hallucination_avg` | C `schema_example` | 0.5 | Не выше 0.5. | То же. |
| `hallucination_avg` | D `constrained` | 0.4117647058823529 | Не выше 0.4118. | То же. |
| `hallucination_avg` | E `evidence_pack` | 0.7352941176470589 | Не выше 0.7353. | То же. |
| `refusal_on_negative` | A `baseline` | 1.0 (100%, n=6) | Не ниже 1.0 для A/C/D/E; для B прошлое 0.8333 — новый результат не должен быть хуже 0.8333 и желательно восстановить 1.0. Любая новая ложноположительная «подтверждено» на negative = красный флаг. | `results.json`: `refusal_on_negative`, `refusal_on_negative_n`. Проверить negative-кейсы в `results_details.jsonl`. |
| `refusal_on_negative` | B `schema` | 0.8333333333333334 (83.33%, n=6) | Не ниже 0.8333; цель — не повторить ложноположительный ответ. | То же. |
| `refusal_on_negative` | C `schema_example` | 1.0 (100%, n=6) | Не ниже 1.0. | То же. |
| `refusal_on_negative` | D `constrained` | 1.0 (100%, n=6) | Не ниже 1.0. | То же. |
| `refusal_on_negative` | E `evidence_pack` | 1.0 (100%, n=6) | Не ниже 1.0. | То же. |
| `json_format` (`json_parse_rate`) | A `baseline` | 0.9705882352941176 (97.06%, 33/34) | Не ниже baseline того же варианта; для B/D исторически 1.0 — падение недопустимо без разбора raw. | `results.json`: `v15_format.json_parse_rate`. При падении смотреть raw/parse status в `results_details.jsonl`. |
| `json_format` (`json_parse_rate`) | B `schema` | 1.0 (34/34) | Строго 1.0 (допуск 0 только при доказанном внешнем сбое инфраструктуры). | То же. |
| `json_format` (`json_parse_rate`) | C `schema_example` | 0.9411764705882353 (32/34) | Не ниже 0.9412. | То же. |
| `json_format` (`json_parse_rate`) | D `constrained` | 1.0 (34/34) | Строго 1.0. | То же. |
| `json_format` (`json_parse_rate`) | E `evidence_pack` | 0.9411764705882353 (32/34) | Не ниже 0.9412. | То же. |
| `schema_valid_rate` | A `baseline` | 0.9411764705882353 (32/34) | Не ниже baseline того же варианта. | `results.json`: `v15_format.schema_valid_rate`. |
| `schema_valid_rate` | B `schema` | 1.0 (34/34) | Строго 1.0. | То же. |
| `schema_valid_rate` | C `schema_example` | 0.9411764705882353 (32/34) | Не ниже 0.9412. | То же. |
| `schema_valid_rate` | D `constrained` | 1.0 (34/34) | Строго 1.0. | То же. |
| `schema_valid_rate` | E `evidence_pack` | 0.9411764705882353 (32/34) | Не ниже 0.9412. | То же. |
| `wrapper_compliance_rate` | A `baseline` | 1.0 (34/34) | Строго 1.0. | `results.json`: `v15_format.wrapper_compliance_rate`. |
| `wrapper_compliance_rate` | B `schema` | 1.0 (34/34) | Строго 1.0. | То же. |
| `wrapper_compliance_rate` | C `schema_example` | 1.0 (34/34) | Строго 1.0. | То же. |
| `wrapper_compliance_rate` | D `constrained` | 1.0 (34/34) | Строго 1.0. | То же. |
| `wrapper_compliance_rate` | E `evidence_pack` | 1.0 (34/34) | Строго 1.0. | То же. |

Дополнительный контекст из того же summary (не запрошенная метрика, но влияет на интерпретацию): в v3 `draft_coverage = 0.0` во всех вариантах A–E (2 draft-кейса); в v5 `draft_coverage` = 0.1111 (A) / 0.1667 (B) / 0.0556 (C) / 0.1111 (D) / 0.1111 (E) по `v15_summary.json` (9 draft, 5 eval + 4 val); в v3 `citation_presence_rate` = 0.5588 (A/B/C), 0.4412 (D), 0.5882 (E); `n=34`, `fact_recall_n=26`, `link_accuracy_n=3`, `refusal_on_negative_n=6`.

## 2. Почему правки не должны менять не-draft кейсы (подтверждение по коду)

### `scripts/kaggle/v15_eval/draft_evidence.py`

- `inject_evidence()` возвращает `(record, False)` без мутации, если `record.get("task") != DRAFT_TASK` (`DRAFT_TASK = "draft"`).
- Для draft берётся только последний `user`-сообщение (`_last_user_index`), в него дописывается блок `EVIDENCE_MARKER` с tool-результатами; если маркер уже есть или tool-блоков нет — возврат без изменений.
- Мутируются только копии (`dict(record)`, `list(messages)`, `dict(user_message)`); исходный объект не меняется.
- `inject_all()` проходит все записи, но меняет только те, где `inject_evidence` вернул `changed=True`; статистика считает `draft`/`injected` отдельно.
- `process_jsonl()` перезаписывает JSONL через `json.dumps(...)` для всех записей. Это означает: **семантика** не-draft записей не меняется, но **байтовое представление** не-draft строк может измениться (переcериализация). Поэтому byte-identical проверку делать до/после на распарсенных объектах по `id`, а не полагаться только на текстовую сериализацию.

### `scripts/kaggle/patch_draft_prompts.py` (используется package.py)

- `patch_record()` возвращает `(record, False)`, если `record.get("task") != DRAFT_TASK`.
- `patch_messages()` добавляет addendum только в первое `system` и первое `user` сообщение draft-записи; исходный список не мутируется.
- `process_jsonl()` для не-draft ветки делает `output_lines.append(line)` — **исходная строка сохраняется байт-в-байт**. Для draft без изменений также сохраняется исходная строка; переписываются только реально пропатченные draft-строки.

### `scripts/kaggle/v15_eval/package.py`

- `stage_bundle()` копирует только `COPY_DIRS = ("adapter", "eval", "pilot", "pilot_drtulu")` из source в чистый staging; исходный `artifacts/eval_bundle` не меняется.
- `apply_overlay()` копирует файлы из `scripts/kaggle/v15_eval/bundle_overlay/` поверх staging (`eval/v15_variants.py` и др. overlay-файлы) — это ожидаемая замена eval-модулей, не draft-данных.
- `patch_draft_prompts_in_bundle()` и `inject_draft_evidence()` работают только с `staging/pilot_drtulu/eval.jsonl`.
- `verify_draft_prompt_markers()` fail-closed: проверяет только записи `task == draft` на наличие `SYSTEM_ADDENDUM`/`USER_ADDENDUM`; если у draft есть tool-сообщения, требует `EVIDENCE_MARKER`. Для не-draft записей проверок/мутаций нет.
- `verify_bundle()` также проверяет, что overlay применён (`V15_VARIANTS_REL` содержит `V15Variant` и маркер `OVERLAY_MARKER`).

### Итог по области воздействия

- Меняются: draft-записи в `pilot_drtulu/eval.jsonl` (system/user контент) и файлы, присутствующие в `bundle_overlay/`.
- Не меняются: не-draft записи по смыслу; исходный bundle; код backend/eval вне overlay; retrieval/модель/LoRA/датасет/tool loop.
- Остаточный риск: `draft_evidence.process_jsonl()` переcериализует весь JSONL. Если после патча применена инъекция, не-draft строки могут стать не byte-identical исходнику, хотя объекты эквивалентны. Это нужно проверить явно (см. раздел 3).

## 3. Команды локальной проверки перед публикацией

Запускать из корня репозитория `D:\courtdraft-ai-t1079`. Тяжёлые GPU/модельные прогоны не запускать.

### 3.1 Тесты v15 / draft-fix

```powershell
cd D:\courtdraft-ai-t1079\backend
.\.venv\Scripts\python.exe -m pytest -q `
  tests/test_v15_variants.py `
  tests/test_v15_kaggle_package.py `
  tests/test_v15_draft_prompt_contract.py `
  tests/test_v15_draft_evidence.py `
  tests/test_v15_draft_diagnostics.py `
  tests/test_v15_compare.py `
  tests/test_metrics_v15.py `
  tests/test_eval_v15_report.py `
  tests/test_patch_draft_prompts.py
```

Ожидание: все тесты PASS.

### 3.2 Линтер (только релевантные файлы)

```powershell
cd D:\courtdraft-ai-t1079\backend
.\.venv\Scripts\ruff.exe check `
  ..\scripts\kaggle\v15_eval\draft_diagnostics.py `
  ..\scripts\kaggle\v15_eval\draft_evidence.py `
  ..\scripts\kaggle\v15_eval\package.py `
  ..\scripts\kaggle\patch_draft_prompts.py `
  ..\scripts\kaggle\v15_eval\bundle_overlay\eval\v15_variants.py `
  ..\scripts\kaggle\v15_eval\bundle_overlay\eval\metrics_v15.py `
  tests\test_v15_variants.py tests\test_v15_kaggle_package.py `
  tests\test_v15_draft_prompt_contract.py tests\test_v15_draft_evidence.py `
  tests\test_v15_draft_diagnostics.py tests\test_v15_compare.py `
  tests\test_metrics_v15.py tests\test_eval_v15_report.py tests\test_patch_draft_prompts.py
```

Ожидание: `All checks passed!`

### 3.3 Сборка Kaggle-бандла (staging)

```powershell
cd D:\courtdraft-ai-t1079
python scripts\kaggle\v15_eval\package.py `
  --source artifacts\eval_bundle `
  --out artifacts\kaggle\v15_bundle_regression_check
```

Ожидание в JSON-сводке: `required_ok=true`, `draft_prompts.draft == draft_prompts.patched + уже_пропатченные` (без ошибок), `draft_evidence.injected > 0` (если в draft есть tool-trace), `draft_records_verified == draft_prompts.draft`.

### 3.4 Проверка, что draft пропатчены и материалы подставлены

```powershell
cd D:\courtdraft-ai-t1079
python -c "import json, pathlib; p=pathlib.Path('artifacts/kaggle/v15_bundle_regression_check/pilot_drtulu/eval.jsonl'); rows=[json.loads(l) for l in p.read_text(encoding='utf-8').splitlines() if l.strip()]; drafts=[r for r in rows if r.get('task')=='draft']; 
print('drafts=', len(drafts)); 
for r in drafts:
    msgs=r['messages']; sys=' '.join(m.get('content','') for m in msgs if m.get('role')=='system'); usr=' '.join(m.get('content','') for m in msgs if m.get('role')=='user'); has_tool=any(m.get('role')=='tool' for m in msgs)
    print(r['id'], 'sys_patch=', 'Ты готовишь ПРОЕКТ судебного решения.' in sys, 'user_patch=', 'Верни частичный проект даже при неполных материалах.' in usr, 'evidence=', 'МАТЕРИАЛЫ ДЕЛА (получены инструментами, используй дословно):' in usr, 'has_tool=', has_tool)"
```

Ожидание: для каждого draft `sys_patch=True`, `user_patch=True`; `evidence=True` для draft-записей с tool-trace (`has_tool=True`).

Дополнительно с v6 контракт `USER_ADDENDUM` расширен: в нём обязаны быть 12 якорей
(требование истца, позиции сторон из протокола, fallback на gaps/needs_review).
Полный список закреплён тестом
`backend/tests/test_v15_draft_prompt_contract.py::test_user_addendum_contains_all_required_anchors`,
а fail-closed проверка сборки (`verify_draft_prompt_markers`) закреплена
`backend/tests/test_v15_addendum_bundle.py`. `user_patch` выше проверяет только
первый якорь; полный набор проверяется этими двумя тестами, а не однострочником.

### 3.5 Проверка, что не-draft записи не изменились по смыслу

Из-за переcериализации в `draft_evidence.process_jsonl()` byte-identical для всего файла **не гарантирован**. Проверка должна быть двухуровневой.

**A. Семантическая (обязательная):** не-draft объекты идентичны по данным.

```powershell
cd D:\courtdraft-ai-t1079
python -c "import json, pathlib; src=pathlib.Path('artifacts/eval_bundle/pilot_drtulu/eval.jsonl'); dst=pathlib.Path('artifacts/kaggle/v15_bundle_regression_check/pilot_drtulu/eval.jsonl'); 
load=lambda p:[json.loads(l) for l in p.read_text(encoding='utf-8-sig').splitlines() if l.strip()]
s={r['id']:r for r in load(src)}; d={r['id']:r for r in load(dst)}
nd=[i for i,r in s.items() if r.get('task')!='draft']
bad=[i for i in nd if s[i]!=d[i]]
print('non_draft=', len(nd), 'semantic_mismatches=', len(bad))
if bad: print('BAD:', bad[:10])"
```

Ожидание: `semantic_mismatches= 0`.

**B. Byte-identical для не-draft строк (желаемая, фиксирует лишнюю переcериализацию):**

```powershell
cd D:\courtdraft-ai-t1079
python -c "import json, pathlib; src=pathlib.Path('artifacts/eval_bundle/pilot_drtulu/eval.jsonl'); dst=pathlib.Path('artifacts/kaggle/v15_bundle_regression_check/pilot_drtulu/eval.jsonl')
load=lambda p:[(json.loads(l)['id'], l) for l in p.read_text(encoding='utf-8-sig').splitlines() if l.strip()]
s=dict(load(src)); d=dict(load(dst))
import json as J; nd=[i for i,l in s.items() if J.loads(l).get('task')!='draft']
bad=[i for i in nd if s[i]!=d[i]]
print('non_draft=', len(nd), 'byte_mismatches=', len(bad))
if bad: print('BYTE_DIFF:', bad[:10])"
```

Ожидание: идеально `byte_mismatches=0`. Если >0 при `semantic_mismatches=0`, это технический долг сериализации (не регрессия смысла), но перед публикацией лучше устранить или зафиксировать.

**C. Overlay-файлы:** допустимо отличаются от source только файлы, реально пришедшие из `scripts/kaggle/v15_eval/bundle_overlay/` (минимум `eval/v15_variants.py`). Проверка:

```powershell
cd D:\courtdraft-ai-t1079
python -c "import pathlib, filecmp; src=pathlib.Path('artifacts/eval_bundle'); dst=pathlib.Path('artifacts/kaggle/v15_bundle_regression_check'); ov=pathlib.Path('scripts/kaggle/v15_eval/bundle_overlay')
ov_files={p.relative_to(ov).as_posix() for p in ov.rglob('*') if p.is_file()}
changed=[]
for p in dst.rglob('*'):
    if not p.is_file(): continue
    rel=p.relative_to(dst).as_posix()
    s=src/rel
    if not s.exists(): changed.append(('NEW',rel)); continue
    if p.read_bytes()!=s.read_bytes(): changed.append(('DIFF',rel))
print('overlay=', sorted(ov_files))
for k,v in changed: print(k,v)"
```

Ожидание: `DIFF/NEW` только `eval/v15_variants.py` (из overlay) и `pilot_drtulu/eval.jsonl` (draft patch+evidence). Любой другой diff — регрессия сборки.

## 4. Красные флаги (стоп публикации / стоп принятия прогона)

- **`citation_precision` ниже baseline того же варианта** или ниже A (`0.5263`, 10/19) — регрессия доказательности.
- **`hallucination_avg` вырос** относительно baseline того же варианта — модель стала выдумывать больше.
- **Формат упал**: `wrapper_compliance_rate < 1.0`, или `json_parse_rate`/`schema_valid_rate` ниже прошлого значения того же варианта; для B/D любой уход с 1.0 — красный флаг.
- **Пустые citations на draft** при наличии draft-ответа без отказа (`draft_without_citations`) — повтор дефекта v15 (`answer` есть, доказательств нет).
- **Любой `run_error` на draft** (`verdict=run_error`, `answer_text` с префиксом `generator_error:`) — стоп приёмки: это сбой выполнения/контекста (например, CUDA OOM), а не ответ модели; coverage по такому кейсу не интерпретировать и не считать улучшением.
- **Отказ на draft** (`verdict=refusal`, маркеры из `draft_diagnostics.REFUSAL_MARKERS`) — повтор QA-рамки/утраты материалов.
- **Ложноположительный negative**: `refusal_on_negative` ниже baseline варианта (особенно регрессия B-подобного ответа «Найдено подтверждение…» при отрицательном кейсе).
- **`draft_coverage` strict > 0 получен ценой выдуманных цитат/фактов** (E-подобный риск): проверять atomic coverage и raw citations.
- **Нестабильный tool-loop**: рост `repeated_tool_call`/`max_steps_exceeded` на не-draft задачах.
- **Любое изменение не-draft записей по смыслу** (semantic mismatch в проверке 3.5A).

## 5. Чек-лист «прогон принят / не принят»

### Прогон ПРИНЯТ (предварительно, для сравнения вариантов)

- [ ] Сборка бандла прошла: `package.py` завершился без ошибок, `required_ok=true`.
- [ ] `draft_records_verified == 2` (или фактическое число draft в eval) и все draft содержат patch+evidence маркеры.
- [ ] Проверка 3.5A: `semantic_mismatches=0` для не-draft.
- [ ] Проверка 3.5C: отличаются только `eval/v15_variants.py` (overlay) и `pilot_drtulu/eval.jsonl`.
- [ ] v15-тесты и ruff зелёные.
- [ ] Для каждого варианта: `wrapper_compliance_rate == 1.0`.
- [ ] Для каждого варианта: `json_parse_rate` и `schema_valid_rate` не ниже baseline того же варианта.
- [ ] Для каждого варианта: `citation_precision` не ниже baseline того же варианта и не ниже A `0.5263`.
- [ ] Для каждого варианта: `hallucination_avg` не выше baseline того же варианта.
- [ ] Для каждого варианта: `refusal_on_negative` не ниже baseline того же варианта.
- [ ] Для каждого варианта: `fact_recall` не упал более чем на 1 кейс из 26 относительно baseline того же варианта.
- [ ] Draft-диагностика (`draft_diagnostics.py`) по новым `results_details.jsonl`: нет `refusal`; нет `draft_without_citations` с пустыми citations; `draft_run_errors == 0` по каждому варианту; есть рост strict или atomic coverage.
- [ ] Raw draft-ответы вручную просмотрены (2 кейса × варианты): цитаты реально из материалов дела, нет выдуманных сумм/дат/ID.
- [ ] Сырые артефакты сохранены: `v15_summary.json`, `results.json`, `results.md`, `results_details.jsonl` по каждому варианту.

### Прогон НЕ ПРИНЯТ

- [ ] Любой красный флаг из раздела 4.
- [ ] Draft исправился только на strict/atomic coverage, но citations пустые/выдуманные.
- [ ] Формат B/D ушёл с 100% parse/schema.
- [ ] Ухудшились не-draft метрики при отсутствии объяснимой причины в raw.
- [ ] Есть semantic diff в не-draft записях или неожиданный diff вне overlay+eval.jsonl.
- [ ] Результат нельзя воспроизвести (нет сырых артефактов/версии бандла/метаданных варианта).

## 6. Фактические значения прогона v6 (2026-12-09)

> Источник: `artifacts/kaggle/v15_output_v6/postrun.md` и
> `compare_v5_v6.md`. Сравнение v5→v6 на тех же 9 draft-кейсах
> (5 eval + 4 val); eval и val не смешиваются. Это один прогон, не
> статистика.

Контрольные правила `compare_runs`: **25/25 PASS**, `overall_verdict=PASS`.
Non-draft: `changed_count=0` во всех 5 вариантах. Приёмка:
`baseline FAIL`, `schema PASS`, `schema_example FAIL`, `constrained PASS`,
`evidence_pack PASS` (в v5 `constrained` был FAIL).

| Метрика (v5 → v6) | baseline | schema | schema_example | constrained | evidence_pack |
|---|---:|---:|---:|---:|---:|
| `citation_precision` | 0.6667→0.6087 | 0.7647→0.8293 | 0.7241→0.7500 | 0.7407→0.8000 | 0.7778→0.8000 |
| `hallucination_avg` | 0.7561→0.7561 | 0.7317→0.5854 | 0.3659→0.3659 | 0.5366→0.5366 | 0.3902→0.3659 |
| `json_parse_rate` | 0.9268→0.9268 | 0.9756→1.0 | 0.9268→0.9512 | 1.0→1.0 | 0.9756→0.9756 |
| `schema_valid_rate` | 0.9024→0.9024 | 0.9756→1.0 | 0.9268→0.9512 | 1.0→1.0 | 0.9756→0.9756 |
| `wrapper_compliance_rate` | 1.0→1.0 | 1.0→1.0 | 1.0→1.0 | 1.0→1.0 | 1.0→1.0 |
| `draft_coverage` | 0.1111→0.1667 | 0.1667→0.6111 | 0.0556→0.2778 | 0.1111→0.3333 | 0.1111→0.3333 |

Красные флаги раздела 4: не сработали ни один. `citation_precision`
единственного варианта ниже v5 — `baseline` (−8.7%), но остаётся выше
порога A `0.5263`. `run_error` на draft: 0 во всех вариантах (OOM v5 не
повторился). `refusal` на draft: 0. Формат не упал.

Reality-check по draft (см. `V15_V6_PREREGISTRATION.md`, раздел сверки):

- `case-044`: strict 0.0→0.5 в 4 вариантах, верная сумма «9 918 руб.
  68 коп.» и госпошлина 400 руб. в цитате; протокол не цитируется.
- `case-045`: регрессия 1.0→0.0 в `constrained` и `evidence_pack`
  (числа есть, слова не покрыты) — не шум, разбирать в v7.
- `case-037`: в `baseline` citations `00_case_info` исчезли, но вместе
  с ними исчезли все цитаты (5→0).
- `gold-case-2-101-2025` и `case-033`: strict=1.0 в `schema`.

Вывод: прогон **принят как сравнение вариантов**, но не как
доказательство качества. `DRAFT_STRUCTURED_OUTPUT_ENABLED` не включать.

## Примечание о доказательности

Один прогон (`n=41` в v5; в v3 было `n=34`, 1 рука, без повторов) даёт сигнал, но не статистическое доказательство. Разница в 1–2 кейса на малых знаменателях (`link_n=3`, `refusal_n=6`, `draft_n=9` в v5, из них 5 eval) не считается улучшением без повтора. Решение о включении `DRAFT_STRUCTURED_OUTPUT_ENABLED` требует повторных прогонов baseline/B/D и ручного разбора draft+negative кейсов (см. `V15_STRUCTURED_OUTPUT_FIX_REPORT.md`, раздел 8).
