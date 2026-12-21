# V15 Runbook v7 — изолированный прогон prompt-fix (B+A) после диагностики F

Дата: 2026-12-09  
Статус: **draft. Прогона v7 не было.** Документ фиксирует процедуру будущего прогона; он не является отчётом о результате.

Связанные документы (только чтение/контекст): `docs/evaluation/V15_V7_EXPERIMENT_SPEC.md`, `docs/evaluation/V15_V7_P1_PREREGISTRATION.md`, `docs/evaluation/V15_RUNBOOK_V6.md`, `docs/evaluation/V15_EVAL_CODE_VERSIONING_PLAN.md`, `docs/evaluation/V15_REGRESSION_GUARD.md`, `docs/evaluation/V15_DRAFT_SCORING_SPEC.md`.

## 1. Статус и что должно быть готово до запуска

Прогона v7 нет. Kaggle/сеть в рамках подготовки этого runbook не использовались.

До запуска v7 должны быть готовы и зафиксированы:

| Готовность | Что проверяем | Статус на 2026-12-09 |
|---|---|---|
| F-диагностика (V7-F) | Диагностический отчёт/скрипт per-fact grounded + citation relevance + amount/process flags по v5/v6 baseline (см. spec 4.V7-F). Отдельный prereg/F-report в `docs/evaluation/` на момент написания runbook не обнаружен. | **не подтверждено как готовое** (требуется до запуска P1) |
| B+A addendum (V7-P1) | Изолированный модуль `scripts/kaggle/v15_eval/v7/prompt_amount_slots.py` (и `fact_map.json` / `__init__.py`) существует; контракт не трогает production. | модуль есть в рабочем дереве (untracked), требуется review/фиксация |
| Prereg P1 | `docs/evaluation/V15_V7_P1_PREREGISTRATION.md` существует и заполнен до прогона. | **готов (draft/pre-run)** |
| Baseline v6 | `artifacts/kaggle/v15_output_v6/postrun.json` (или эквивалентный postrun) скачан и пригоден для сравнения. | проверить фактически перед запуском |
| Runtime/manifest | `scripts/kaggle/v15_eval/runtime/` совпадает с `scripts/kaggle/v15_eval/runtime/MANIFEST.json` (fail-closed). | проверить командой перед сборкой |
| Место на диске | Порог свободного места выдержан (раздел 3). | проверить перед сборкой/прогоном |

Правило: если F-диагностика не готова, P1 не считается «объяснимым» экспериментом — можно собирать только при явном решении зафиксировать это отклонение в отчёте прогона.

## 2. Что меняется в v7 относительно v6

Ровно **одно изменение на прогон** (изолированно, по spec `V15_V7_EXPERIMENT_SPEC.md`):

- **V7-F (диагностика)** — только слой diagnostics/reporting, без изменения поведения модели/промпта/генерации. Отдельный прогон/прогон-артефакт допускается только как диагностический.
- **V7-P1 (B+A)** — только prompt/addendum (`v7_prompt_amount_slots`, итоговая сумма + арифметическая проверка + факт-за-фактом/slots/gap). Применяется поверх v6-контракта, без переписывания `scripts/kaggle/patch_draft_prompts.py`.

Запрещено смешивать в одном v7-прогоне:

- evidence rebuild (C / `v7_evidence_pack_v2`, изменение сборки evidence);
- two-pass extract→draft (D);
- replay/live tool trajectory (E1/E2);
- изменения production-кода (`backend/app/**`), RAG, `DraftService`, preflight, evaluator;
- включение `DRAFT_STRUCTURED_OUTPUT_ENABLED`;
- изменение `eval.jsonl`, состава кейсов, expected post-hoc.

Если нужен следующий шаг после P1 — это отдельный прогон/бандл/версия с отдельной записью в changelog и отдельным pre-run решением.

## 3. Предусловия

### 3.1 Runtime и fail-closed проверки

Источник истины eval-кода: `scripts/kaggle/v15_eval/runtime/` + `scripts/kaggle/v15_eval/runtime/MANIFEST.json`. `package.py` **обязан** проверять runtime до копирования и staging после копирования (`verify_runtime_dir`, `verify_staged_eval_matches_runtime`); любое расхождение — `SystemExit`, сборка останавливается.

Перед сборкой:

```powershell
cd D:\courtdraft-ai-t1079
git status --porcelain
D:\courtdraft-ai\backend\.venv\Scripts\python.exe -c "import json,hashlib; from pathlib import Path; root=Path('scripts/kaggle/v15_eval/runtime'); m=json.loads((root/'MANIFEST.json').read_text(encoding='utf-8')); bad=[f['name'] for f in m['files'] if (root/f['name']).stat().st_size!=f['size'] or hashlib.sha256((root/f['name']).read_bytes()).hexdigest()!=f['sha256']]; print('OK' if not bad else bad); raise SystemExit(bool(bad))"
```

Ожидание: `OK` и exit code 0. При `bad`/ошибке — **стоп**, не собирать бандл.

Проверка v7-модулей (только наличие/импорт, без прогона):

```powershell
cd D:\courtdraft-ai-t1079
D:\courtdraft-ai\backend\.venv\Scripts\python.exe -c "from scripts.kaggle.v15_eval.v7.prompt_amount_slots import build_v7_p1_user_addendum, V7_P1_ADDENDUM_VERSION; print(V7_P1_ADDENDUM_VERSION); print(len(build_v7_p1_user_addendum()))"
```

Проверка v7-маркеров/тестов (предусловие «тесты зелёные», запускать перед сборкой):

```powershell
cd D:\courtdraft-ai-t1079\backend
D:\courtdraft-ai\backend\.venv\Scripts\python.exe -m pytest tests\test_v7_diagnostics.py tests\test_v7_prompt_amount_slots.py tests\test_norm_as_of.py tests\test_rag_law_as_of.py tests\test_check_val_contamination.py -q
```

Ожидание: все выбранные тесты PASS. При FAIL/ERROR — стоп, не собирать/не запускать v7.

### 3.2 Место на диске и TEMP/TMP

Наблюдение на момент подготовки (2026-12-09, локальная машина, `Get-PSDrive C,D`): `C:` свободно 4 245 688 320 B (~3.95 ГиБ, Used 124 603 326 464 B), `D:` свободно 4 969 472 000 B (~4.63 ГиБ, Used 105 475 985 408 B). `%TEMP%`/`%TMP%` указывают на `C:\Users\diorl\AppData\Local\Temp`.

#### Измеренные размеры (факт, 2026-12-09)

Замеры выполнены чтением размеров файлов (`Get-ChildItem -Recurse -File | Measure-Object Length -Sum`) и контрольной сборкой staging в `%TEMP%` с `PYTHONDONTWRITEBYTECODE=1` (`python scripts/kaggle/v15_eval/package.py --source artifacts/eval_bundle --out <temp>\v15_bundle_v7_measure`). Временный staging удалён после замера.

| Артефакт (измерено) | Файлов | Bytes | MiB | Примечание |
|---|---:|---:|---:|---|
| `artifacts/kaggle/v15_bundle/` (v6 bundle, ref) | 67 | 103 177 959 | 98.39 | `adapter/` 95 212 857 B (90.8 MiB, крупнейший — `adapter_model.safetensors` 95 198 680 B); `pilot/` 7 401 636 B; `pilot_drtulu/` 391 694 B; `eval/` 171 587 B |
| `artifacts/eval_bundle/` (source для package.py) | 73 | 103 230 849 | 98.44 | тот же состав по размеру, плюс `eval/` чуть больше |
| Staging fresh build (control) | 66 | 103 045 939 | 98.27 | совпадает с ожидаемым ~98–103 MB; `adapter/` 95 212 857 B; `pilot/` 7 401 636 B; `pilot_drtulu/` 281 866 B; `eval/` 149 395 B |
| Zip staging (control, Compress-Archive) | 1 | 87 947 071 | 83.87 | ratio 0.853 от staging; ориентир для `kaggle datasets version --dir-mode zip` |
| `artifacts/kaggle/v15_output_v6/` (output) | 27 | 1 327 254 | 1.27 | ориентир объёма скачивания/распаковки |
| `artifacts/kaggle/v15_output_v5/` (output) | 18 | 936 774 | 0.89 | ориентир |
| Pytest temp (1 файл, `test_v7_prompt_amount_slots.py`, `--basetemp`, `-p no:cacheprovider`) | 0 | 0 | 0.00 | созданных файлов в basetemp нет |
| Существующие `pytest-of-*` в `%TEMP%` (не мои, наблюдение) | 543 | 687 210 | 0.66 | удалять нельзя (не мои); ориентир типичного хвоста pytest temp |

#### Реалистичная потребность для v7 (формула)

Правило: **порог = измеренная потребность + 20–30%** (берём +25%, округление вверх).

Формула (пиковая потребность на диск, где лежат staging/TEMP/output; если TEMP перенаправлен на D:, считаем для D: суммарно):

`P = (S_staging + S_zip_upload + S_output_download + S_output_unpacked + S_pytest_tmp + S_misc) * 1.25`

| Компонент | Значение | Основание |
|---|---:|---|
| `S_staging` | 103.0 MiB | control staging 103 045 939 B |
| `S_zip_upload` | 84.0 MiB | control zip 87 947 071 B (временная копия при upload/dir-mode zip) |
| `S_output_download` | 1.3 MiB | v6 output 1 327 254 B |
| `S_output_unpacked` | 1.3 MiB | v6 output распакованный того же порядка |
| `S_pytest_tmp` | 1.0 MiB | измеренный pytest temp 0 B; существующий `pytest-of-*` 0.66 MiB; консервативно 1 MiB |
| `S_misc` | 10.0 MiB | логи collect_run/postrun, мелкие temp-копии |
| **Сумма** | **200.6 MiB (0.196 GiB)** | |
| **Порог (+25%)** | **250.8 MiB => округление до 1.0 GiB** | округление вверх до практического минимума |

Минимальные пороги (fail-closed, проверять до сборки/скачивания):

- Свободно на диске staging/output (целевой диск, обычно `D:`) **>= 1.0 ГиБ**. Это покрывает измеренную потребность v7 (0.20 ГиБ) с запасом +25% и дополнительным округлением вверх.
- Свободно на диске `%TEMP%`/`%TMP%` **>= 1.0 ГиБ**. Если `%TEMP%`/`%TMP%` перенаправлены на тот же диск, что staging/output, отдельный дополнительный объём не требуется сверх порога диска (пиковая сумма уже учтена формулой); проверять фактический свободный объём этого диска.
- Свободно на `C:` **>= 2.0 ГиБ** (системный пол; не потребность артефактов v7 при перенаправленном TEMP). Текущее ~3.95 ГиБ — **выше порога**, но запас небольшой; не использовать `C:` для staging/zip/output.

При нехватке места: **стоп** и запрос владельцу. Не удалять файлы «на глаз», не чистить `artifacts/**`, не удалять чужие каталоги. Допустимые действия без удаления чужих данных: явно выбрать другой диск для staging/out и перенаправить TEMP/TMP в рамках текущей PowerShell-сессии (см. ниже). Любое освобождение места — только по согласованному списку и после явного подтверждения владельца.

Перенаправление TEMP/TMP только в рамках процесса (без изменения системных/пользовательских настроек):

```powershell
$targetTemp = 'D:\tmp_v15_staging'
New-Item -ItemType Directory -Force -Path $targetTemp | Out-Null
$env:TEMP = $targetTemp
$env:TMP  = $targetTemp
# Проверка (только текущая сессия):
$env:TEMP; $env:TMP
python -c "import tempfile, os; print(tempfile.gettempdir()); print(os.environ.get('TEMP')); print(os.environ.get('TMP'))"
```

После закрытия сессии значения вернутся к системным. Системные переменные/реестр не менять.

Перед сборкой зафиксировать факт в отчёте:

```powershell
Get-PSDrive C,D | Select-Object Name,Used,Free
$env:TEMP; $env:TMP
```

### 3.3 Что не трогаем

- `backend/app/**`, production RAG/DraftService/preflight/evaluator — не менять.
- `scripts/kaggle/v15_eval/runtime/**` и `runtime/MANIFEST.json` — не менять без отдельного версионированного решения.
- `scripts/kaggle/patch_draft_prompts.py`, `scripts/kaggle/v15_eval/draft_evidence.py` — не менять (v6 baseline).
- `artifacts/**` как источник v5/v6 — не перезаписывать.
- Материалы дел, PII, содержимое документов — не логировать и не коммитить.

## 4. Сборка бандла

Собирать только в **новый staging-каталог**, не в `artifacts/kaggle/v15_bundle` (v6) и не в `artifacts/v15*` output-каталоги.

Рекомендуемый путь: `artifacts/kaggle/v15_bundle_v7_p1/` (новый каталог). Выходные данные прогона — отдельно: `artifacts/kaggle/v15_output_v7_p1/`.

Команда сборки (после проверок раздела 3):

```powershell
cd D:\courtdraft-ai-t1079
# TEMP/TMP уже перенаправлены на D: (см. 3.2)
D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\kaggle\v15_eval\package.py `
  --source artifacts\eval_bundle `
  --out artifacts\kaggle\v15_bundle_v7_p1
```

Примечания:
- `package.py` сам применяет overlay, patch draft prompts, inject evidence, verify bundle и пишет `dataset-metadata.json` (`isPrivate: true`).
- `--extra-draft-eval` не использовать (состав кейсов не менять).
- Для P1 addendum hook должен быть подключён отдельным v7-скриптом/overlay-процессом **только если это уже реализовано в v7-слое**; сам по себе этот runbook код не меняет. Если hook не подключён — прогон P1 не запускать.

### 4.1 Проверки после сборки (обязательные)

1. **Manifest/runtime/staging совпадают (fail-closed уже внутри package.py, но фиксируем факт):**

```powershell
cd D:\courtdraft-ai-t1079
D:\courtdraft-ai\backend\.venv\Scripts\python.exe -c "from pathlib import Path; from scripts.kaggle.v15_eval.package import verify_runtime_dir, verify_staged_eval_matches_runtime; rt=Path('scripts/kaggle/v15_eval/runtime'); st=Path('artifacts/kaggle/v15_bundle_v7_p1'); verify_runtime_dir(rt); verify_staged_eval_matches_runtime(st, rt); print('RUNTIME_OK')"
```

2. **9/9 eval-файлов staging == MANIFEST по sha256:**

```powershell
cd D:\courtdraft-ai-t1079
@'
import hashlib, json
from pathlib import Path
st = Path('artifacts/kaggle/v15_bundle_v7_p1/eval')
rt = Path('scripts/kaggle/v15_eval/runtime')
m = json.loads((rt/'MANIFEST.json').read_text(encoding='utf-8'))
bad = []
for f in m['files']:
    b = (st/f['name']).read_bytes()
    got = hashlib.sha256(b).hexdigest()
    if len(b) != f['size'] or got != f['sha256']:
        bad.append((f['name'], f['size'], f['sha256'], len(b), got))
print('COUNT', len(m['files']))
print('BAD', bad)
raise SystemExit(1 if bad or len(m['files']) != 9 else 0)
'@ | D:\courtdraft-ai\backend\.venv\Scripts\python.exe -
```

3. **Staging eval побайтово == runtime (все *.py):**

```powershell
cd D:\courtdraft-ai-t1079
@'
from pathlib import Path
st = Path('artifacts/kaggle/v15_bundle_v7_p1/eval')
rt = Path('scripts/kaggle/v15_eval/runtime')
names = sorted(p.name for p in rt.glob('*.py'))
bad = [n for n in names if (st/n).read_bytes() != (rt/n).read_bytes()]
extra = sorted(p.name for p in st.glob('*.py') if p.name not in set(names))
print('N', len(names), 'BAD', bad, 'EXTRA', extra)
raise SystemExit(1 if bad or extra or len(names) != 9 else 0)
'@ | D:\courtdraft-ai\backend\.venv\Scripts\python.exe -
```

4. **Overlay только `v15_variants.py` и его sha256 == runtime:**

```powershell
cd D:\courtdraft-ai-t1079
@'
import hashlib, json
from pathlib import Path
rt = Path('scripts/kaggle/v15_eval/runtime')
m = json.loads((rt/'MANIFEST.json').read_text(encoding='utf-8'))
want = next(f for f in m['files'] if f['name'] == 'v15_variants.py')
overlay = Path('scripts/kaggle/v15_eval/bundle_overlay/eval/v15_variants.py')
staged = Path('artifacts/kaggle/v15_bundle_v7_p1/eval/v15_variants.py')
for label, p in [('overlay', overlay), ('staged', staged)]:
    b = p.read_bytes()
    got = hashlib.sha256(b).hexdigest()
    print(label, got, len(b))
    assert got == want['sha256'] and len(b) == want['size']
# overlay must contain only this eval file
overlay_files = sorted(p.relative_to(Path('scripts/kaggle/v15_eval/bundle_overlay')).as_posix() for p in Path('scripts/kaggle/v15_eval/bundle_overlay').rglob('*') if p.is_file())
print('OVERLAY_FILES', overlay_files)
assert overlay_files == ['eval/v15_variants.py']
print('OVERLAY_OK')
'@ | D:\courtdraft-ai\backend\.venv\Scripts\python.exe -
```

5. **Dataset metadata приватный:** `dataset-metadata.json` в staging содержит `"isPrivate": true` и ожидаемый id/title. Не публиковать публично.

6. **Зафиксировать в отчёте прогона:** SHA256 `eval.jsonl`, SHA256 staged `v15_variants.py`, git HEAD, dataset id/title/version, kernel id/version, время запуска/завершения, путь staging/output, значения TEMP/TMP и свободное место на C:/D:.

## 5. Прогон

- Платформа: Kaggle kernel/dataset (как v6), GPU включён по конфигу ядра; без облачных LLM/embedding API в проектном коде.
- Матрица: **5 вариантов × 9 draft-кейсов = 45 draft-прогонов** (те же варианты: `baseline`, `schema`, `schema_example`, `constrained`, `evidence_pack`), плюс существующие non-draft записи в bundle (32) — не менять и не переинтерпретировать.
- Draft-кейсы: 5 eval + 4 val. **Выводы только по eval-split.** Val — справочно/санити-чек, не доказательство улучшения.
- `claims_allowed=false`.
- Все кейсы `synthetic/pending_human` — **не quality claims**, не юридическое подтверждение, не готовность к production.
- `DRAFT_STRUCTURED_OUTPUT_ENABLED` **не включать**.
- Не делать повторных «подкручивающих» прогонов в том же бандле; новый фактор = новый бандл/версия/запись.

Команды Kaggle (только когда решение о запуске принято отдельно; в этом runbook не выполняются):

```powershell
# загрузка датасета (новая версия, приватный)
kaggle datasets version -p artifacts\kaggle\v15_bundle_v7_p1 --dir-mode zip -m "v7-p1: amount+slots addendum (isolated)"

# push kernel
kaggle kernels push -p scripts\kaggle\v15_eval

# статус / вывод
kaggle kernels status orel1986/courtdraft-drtulu-eval-v15
```

Перед фактическим push убедиться, что kernel/dataset metadata указывает на intended версии и что v5/v6 output не будет перезаписан.

## 6. Сбор и разбор

Скачивать только в новый каталог, не перезаписывая `v15_output_v5/` и `v15_output_v6/`.

```powershell
cd D:\courtdraft-ai-t1079
python scripts\kaggle\v15_eval\collect_run.py --out-dir artifacts\kaggle\v15_output_v7_p1
```

Если `collect_run.py` не смог собрать summary (нет `v15_summary.json`/нужных файлов), но есть `results.json` по вариантам — собрать вручную:

```powershell
cd D:\courtdraft-ai-t1079
D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\kaggle\v15_eval\assemble_output.py --root artifacts\kaggle\v15_output_v7_p1\v15
```

После сборки пересчитать postrun и сравнение с v6:

```powershell
cd D:\courtdraft-ai-t1079
D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\kaggle\v15_eval\postrun_report.py `
  --summary artifacts\kaggle\v15_output_v7_p1\v15\v15_summary.json `
  --details-dir artifacts\kaggle\v15_output_v7_p1\v15 `
  --eval artifacts\kaggle\v15_bundle_v7_p1\pilot_drtulu\eval.jsonl `
  --out artifacts\kaggle\v15_output_v7_p1\postrun.json `
  --md artifacts\kaggle\v15_output_v7_p1\postrun.md

D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\kaggle\v15_eval\compare_runs.py `
  --base artifacts\kaggle\v15_output_v6\postrun.json `
  --candidate artifacts\kaggle\v15_output_v7_p1\postrun.json `
  --base-details artifacts\kaggle\v15_output_v6\v15 `
  --candidate-details artifacts\kaggle\v15_output_v7_p1\v15 `
  --eval artifacts\kaggle\v15_bundle_v7_p1\pilot_drtulu\eval.jsonl `
  --out artifacts\kaggle\v15_output_v7_p1\compare_v6_v7_p1.json `
  --md artifacts\kaggle\v15_output_v7_p1\compare_v6_v7_p1.md
```

Что сохранять обязательно:

- `artifacts/kaggle/v15_output_v7_p1/postrun.json` и `postrun.md`;
- `artifacts/kaggle/v15_output_v7_p1/compare_v6_v7_p1.json` и `.md`;
- `artifacts/kaggle/v15_output_v7_p1/v15/v15_summary.json`;
- по каждому варианту: `results.json`, `results.md`, `results_details.jsonl`;
- diagnostics (если запускались): `draft_diagnostics_*.json`/`.md` или эквивалент с именем варианта;
- сырой лог/метаданные скачивания (`collect_run` log, если есть);
- запись о происхождении summary: если summary собран вручную через `assemble_output.py`, зафиксировать в отчёте `assembled_from=results.json` (какие файлы использовались, какой root, была ли опция `--force`).

Что фиксировать в отчёте прогона (кроме метрик): git HEAD, dataset/kernel id+version, SHA256 eval.jsonl и v15_variants, `addendum_version=v7-p1-amount-slots`, время, путь output, наличие `run_error`/OOM, были ли val/eval смешаны в выводах (должно быть «нет»).

## 7. Критерии go/no-go

Критерии ниже перенесены из `docs/evaluation/V15_V7_EXPERIMENT_SPEC.md` (раздел 4.V7-F и 4.V7-P1) и не меняются по существу.

Общие правила для всех экспериментов:
- Суммы сравниваются с точностью до формата (`9 918,68`, `9918.68`, `9 918 руб. 68 коп.` = одна сумма).
- Цитата подтверждает факт = quote из документа, doc_id совпадает, и в quote/факте сохранены все ключевые числа/даты/действия факта.
- Любой `run_error/OOM` = провал кейса для этого шага (не ответ модели, а сбой выполнения).
- Приёмка считается по eval-split (5 кейсов) и только заранее объявленным правилам; val (4 кейса) в отчёт отдельно, справочно.

### V7-F (диагностический baseline прогона, не меняет поведение)

- **Изменение:** только слой diagnostics/reporting.
- **Успех (обязательно):**
  1. Полный набор метрик per-case: `strict`, `atomic_numbers`, `atomic_words`, `citations_count`, `citation_relevance_rate`, `grounded_fact_coverage`, `amount_ok`, `process_position_ok`, `verdict`, `run_error`.
  2. На v5 должно воспроизвести известные числа: case-045 baseline = strict 1.0 и citations 0; case-044 ожидаемо wrong_number 9 819,65.
  3. Разбивка отдельно eval/val.
- **Проверка:** метрики на кейсе case-045 (strict без citations) и grounded флаг; без этого следующие шаги не считаются.
- **Не является успехом:** красивое число без цитаты и doc_id/разбора.

### V7-P1 (B + A: итоговая сумма + факт-за-фактом)

- **Изменение:** prompt/addendum only.
- **Успех:**
  1. **case-044 (eval):** >=1 факт из 2 (или эквивалентное покрытие) `grounded_fact_coverage > 0` и хотя бы citation на `lora-case-044-01_claim` с суммой 9 918,68 **и** citation на `lora-case-044-05_protocol` с отказом/процессуальным фактом; сумма 9 819,65 не засчитывается.
  2. **Позиции протокола (eval):** минимум в 3 из 5 eval-кейсов процессуальная позиция/ходатайство отражены с citation, либо честный gap `ТРЕБУЕТ ПРОВЕРКИ` (не выдумка).
  3. **Контроль:** case-045 (eval) сохраняет `strict >= 1.0` в schema/constrained/evidence_pack-вариантах как в v5 по grounded coverage; любые `run_error` на 9 кейсах не растут, как в v6 baseline.
  4. **Non-draft guard:** 32 non-draft должны не измениться (сравнение по id через bundle/скрипт; семантически, а не byte-identical из-за пересериализации).
- **Опровержение:**
  1. case-044 по-прежнему выдаёт 9 819,65 без госпошлины 400 руб. в 2 из 2 вариантах.
  2. Больше отказов/пустых gaps на других eval-кейсах (>2 eval-кейса с потерей факта или хуже).
  3. Любой run_error/OOM сверх v6.
- **Не является успехом:** сумма 9 918,68 названа, но нет citations или цитата не из claim; общий refusal вместо проекта; strict вырос без соответствующего key_fact или подтверждённого doc_id.

## 8. Откат

Откат к v6 — процедурный, без пересборки v6-бандла:

1. Не использовать v7 staging/output для выводов; baseline остаётся `artifacts/kaggle/v15_output_v6/`.
2. Не публиковать v7 dataset/kernel version как «текущую рекомендуемую»; в отчёте указать `status=rolled_back`/`not_adopted`.
3. Не мержить/не применять v7 overlay/hook в production и не копировать v7-файлы в `scripts/kaggle/v15_eval/runtime/`.
4. Если v7 dataset уже загружен в Kaggle — не удалять v6 версию; следующая сборка делать из v6/runtime (MANIFEST-проверенный) в новый staging.
5. Локальные v7-артефакты, которые можно удалить/не публиковать при откате (только если они не нужны для разбора): `artifacts/kaggle/v15_bundle_v7_p1/`, `artifacts/kaggle/v15_output_v7_p1/`, временный `$env:TEMP` каталог на D:.
6. Файлы v7 в репозитории (`scripts/kaggle/v15_eval/v7/*`, этот runbook, prereg/changelog) не удалять задним числом без решения; при откате эксперимента фиксировать причину в changelog/report, а не стирать историю.

## 9. Чек-лист перед запуском

- [ ] Прогона v7 ещё не было; этот runbook прочитан целиком.
- [ ] Есть решение, какой именно шаг запускается: **только F** или **только P1** (не оба изменения поведения одновременно).
- [ ] F-диагностика готова или зафиксировано осознанное отклонение.
- [ ] `V15_V7_P1_PREREGISTRATION.md` актуален для запускаемого изменения.
- [ ] `git status --porcelain` проверен; неожиданные изменения не попали в staging.
- [ ] `scripts/kaggle/v15_eval/runtime/MANIFEST.json` проверен: 9/9 файлов, sha256 совпадают.
- [ ] v7-маркеры целы: `v7/prompt_amount_slots.py` импортируется (`V7_P1_ADDENDUM_VERSION` печатается), `v7/diagnostics_v7.py` и `v7/fact_map.json` на месте.
- [ ] Тесты зелёные (минимум): `pytest tests/test_v7_diagnostics.py tests/test_v7_prompt_amount_slots.py tests/test_norm_as_of.py tests/test_rag_law_as_of.py tests/test_check_val_contamination.py -q` в `backend/`.
- [ ] Свободно на диске staging/output (обычно D:) >= 1.0 ГиБ; если TEMP/TMP на том же диске — этого достаточно по формуле раздела 3.2. Свободно на C: >= 2.0 ГиБ (системный пол); C: не использовать для staging/zip/output.
- [ ] `$env:TEMP` и `$env:TMP` перенаправлены на D: в текущей сессии; системные настройки не менялись.
- [ ] Staging собирается в новый каталог (`artifacts/kaggle/v15_bundle_v7_p1/`), не поверх v6.
- [ ] После сборки: 9/9 eval-файлов == MANIFEST; staging eval побайтово == runtime; overlay только `v15_variants.py` и sha256 == runtime.
- [ ] `dataset-metadata.json` приватный (`isPrivate=true`); id/title проверены.
- [ ] `DRAFT_STRUCTURED_OUTPUT_ENABLED` не включён; production-код не менялся.
- [ ] `eval.jsonl`/кейсы/expected не менялись.
- [ ] Зафиксированы git HEAD, planned dataset/kernel version, путь output.

## 10. Чек-лист после прогона

- [ ] Выход скачан в `artifacts/kaggle/v15_output_v7_p1/`, v5/v6 не перезаписаны.
- [ ] Есть `v15_summary.json`, per-variant `results.json`/`results.md`/`results_details.jsonl`.
- [ ] `postrun.json`/`postrun.md` собраны; если summary восстанавливался — указано `assembled_from` и использованные файлы/флаги.
- [ ] `compare_v6_v7_p1.json`/`.md` собраны против v6 baseline.
- [ ] Draft diagnostics сохранены (`draft_diagnostics_*`).
- [ ] Eval и val разделены в выводах; val не использован как доказательство улучшения.
- [ ] Проверены run_error/OOM, non-draft guard, case-044/case-045 control.
- [ ] В отчёте зафиксированы: git HEAD, dataset id/version, kernel id/version, SHA256 eval.jsonl и v15_variants, addendum version, время, TEMP/TMP, свободное место.
- [ ] Решение go/no-go записано со ссылкой на критерии раздела 7.
- [ ] При откате статус зафиксирован, v6 baseline сохранён как рекомендуемый.
- [ ] Никакие материалы дел/PII/тексты документов не попали в git/лог отчёта.

---

## Примечание об обновлении документа

- Обновлено: 2026-12-10.
- Что изменено: уточнены предусловия перед сборкой/прогоном (проверка v7-маркеров и минимальный набор тестов до запуска), приведены ссылки на фактические скрипты репозитория (`scripts/kaggle/v15_eval/*`, `scripts/kaggle/v15_eval/v7/*`); статус документа оставлен как draft (прогона v7 не было).
