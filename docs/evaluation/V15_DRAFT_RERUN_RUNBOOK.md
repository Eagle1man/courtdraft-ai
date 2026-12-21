# V15 Draft Rerun Runbook

Дата: 2026-12-07  
Статус: runbook для ручного перезапуска Kaggle eval v15 после фиксов draft-контура.  
Область: только сборка/публикация/запуск/скачивание eval v15. Код и промпты этим runbook не меняются.

## 1. Предусловия

- Kaggle CLI авторизован (`kaggle --version` и `kaggle config view` отрабатывают без ошибки авторизации).
- Репозиторий: `D:\courtdraft-ai-t1079`.
- Python из рабочего окружения проекта: `D:\courtdraft-ai\backend\.venv\Scripts\python.exe`.
- Исходный eval bundle существует: `artifacts/eval_bundle/` (в нём обязаны быть `adapter/`, `eval/`, `pilot/`, `pilot_drtulu/`).
- Dataset id (Kaggle): `orel1986/courtdraft-drtulu-eval-bundle` (default в `scripts/kaggle/v15_eval/package.py`).
- Kernel id (Kaggle): `orel1986/courtdraft-drtulu-eval-v15` (`scripts/kaggle/v15_eval/kernel-metadata.json`).
- Kernel dataset source: `orel1986/courtdraft-drtulu-eval-bundle` (`scripts/kaggle/v15_eval/kernel-metadata.json`).
- В staging бандла должны попасть обязательные файлы (проверяет `package.py`): `adapter/adapter_config.json`, `adapter/adapter_model.safetensors`, `eval/kaggle_eval.py`, `eval/eval_drtulu.py`, `eval/real_generator.py`, `eval/metrics_v15.py`, `eval/v15_variants.py`, `pilot_drtulu/eval.jsonl`.
- Перед упаковкой `package.py` автоматически:
  - копирует `artifacts/eval_bundle` в staging `artifacts/kaggle/v15_bundle`;
  - накладывает overlay `scripts/kaggle/v15_eval/bundle_overlay/` (сейчас: `eval/v15_variants.py`);
  - патчит draft-промпты через `scripts/kaggle/patch_draft_prompts.py` (fail-closed);
  - инжектит evidence-блоки в draft-кейсы через `scripts/kaggle/v15_eval/draft_evidence.py`;
  - проверяет, что в каждом draft-record есть system/user addendum-маркеры (`verify_draft_prompt_markers`).
- Что **не** является предусловием: включать structured output / backend schema / constrained decoding. Это отдельные режимы; для этого rerun они не включаются (см. раздел 5).

## 2. Пошаговые команды PowerShell

Все команды выполнять из корня репозитория.

```powershell
cd D:\courtdraft-ai-t1079
```

### 2.1. Сборка бандла

```powershell
D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\kaggle\v15_eval\package.py
```

Ожидаемый результат: JSON в stdout со статусом/полями `source`, `staging`, `files`, `dataset_id`, `required_ok`, `overlay_files`, `draft_prompts`, `draft_evidence`, `draft_records_verified`. Ошибка на любом шаге (нет overlay, не пропатчились draft-промпты, нет обязательных файлов) останавливает сборку (fail-closed).

Контрольные поля в выводе:
- `required_ok` = `true`;
- `overlay_files` содержит `eval/v15_variants.py`;
- `draft_prompts` = объект с `total`, `draft`, `patched` (draft > 0);
- `draft_evidence` = объект с `total`, `draft`, `injected`;
- `draft_records_verified` = число draft-записей (> 0).

### 2.2. Проверка: draft-промпты пропатчены и материалы дела подставлены

`package.py` уже делает fail-closed проверку маркеров. Для явной ручной проверки (без создания файлов в репозитории, через stdin) выполнить:

```powershell
$code = @'
import json, importlib.util, sys
from pathlib import Path
root = Path('.')
def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    spec.loader.exec_module(m)
    return m
patch = load('patch_mod', root / 'scripts/kaggle/patch_draft_prompts.py')
ev = load('ev_mod', root / 'scripts/kaggle/v15_eval/draft_evidence.py')
p = root / 'artifacts/kaggle/v15_bundle/pilot_drtulu/eval.jsonl'
records = [json.loads(l) for l in p.read_text(encoding='utf-8').splitlines() if l.strip()]
drafts = [r for r in records if r.get('task') == 'draft']
ok_sys = ok_usr = ok_ev = 0
for r in drafts:
    msgs = r.get('messages', [])
    ok_sys += any(m.get('role') == 'system' and patch.SYSTEM_ADDENDUM in (m.get('content') or '') for m in msgs)
    ok_usr += any(m.get('role') == 'user' and patch.USER_ADDENDUM in (m.get('content') or '') for m in msgs)
    ok_ev += any(m.get('role') == 'user' and ev.EVIDENCE_MARKER in (m.get('content') or '') for m in msgs)
print(json.dumps({
    'total': len(records),
    'draft': len(drafts),
    'system_patched': ok_sys,
    'user_patched': ok_usr,
    'evidence_injected': ok_ev,
    'all_ok': len(drafts) > 0 and ok_sys == len(drafts) and ok_usr == len(drafts) and ok_ev == len(drafts)
}, ensure_ascii=False))
'@
$code | D:\courtdraft-ai\backend\.venv\Scripts\python.exe -
```

Ожидаемый результат: `all_ok: true`, а `system_patched == user_patched == evidence_injected == draft`.

### 2.3. Публикация датасета

```powershell
kaggle datasets version -p artifacts\kaggle\v15_bundle --dir-mode zip -m "v15: rerun after draft prompt+evidence fix"
```

Команда берёт метаданные из `artifacts/kaggle/v15_bundle/dataset-metadata.json` (его пишет `package.py`: `id=orel1986/courtdraft-drtulu-eval-bundle`, `title=courtdraft drtulu eval bundle`, `isPrivate: true` — жёстко, с `fd76d51`).

### 2.4. Запуск ядра

```powershell
kaggle kernels push -p scripts\kaggle\v15_eval
```

Папка `scripts/kaggle/v15_eval` содержит `kernel-metadata.json` (id=`orel1986/courtdraft-drtulu-eval-v15`, code_file=`entry.py`, dataset source=`orel1986/courtdraft-drtulu-eval-bundle`) и `entry.py`.

### 2.5. Ожидание статуса

```powershell
kaggle kernels status orel1986/courtdraft-drtulu-eval-v15
```

Повторять команду вручную до финального статуса Kaggle (complete / error / cancel). Встроенной команды ожидания в runbook нет; не использовать бесконечный локальный polling-цикл в автоматическом агентном контуре без контроля.

При необходимости посмотреть версии/логи на сайте Kaggle по kernel id `orel1986/courtdraft-drtulu-eval-v15`.

### 2.6. Скачивание output

```powershell
kaggle kernels output orel1986/courtdraft-drtulu-eval-v15 -p artifacts\kaggle\v15_output
```

Ожидаемые артефакты после скачивания (по контракту `entry.py` / README):
- `artifacts\kaggle\v15_output\v15\v15_baseline\results.json`
- `artifacts\kaggle\v15_output\v15\v15_baseline\results_details.jsonl`
- `artifacts\kaggle\v15_output\v15\v15_schema\...`
- `artifacts\kaggle\v15_output\v15\v15_schema_example\...`
- `artifacts\kaggle\v15_output\v15\v15_constrained\...`
- `artifacts\kaggle\v15_output\v15\v15_evidence_pack\...`
- `artifacts\kaggle\v15_output\v15\v15_summary.json`

(Точный корень внутри скачанного output зависит от Kaggle; ориентир — наличие `v15_summary.json` и каталогов вариантов.)

## 3. Как проверить результат

### 3.1. Диагностика draft-кейсов по каждому варианту

Запускать из корня репозитория. Для каждого варианта указать свой `results_details.jsonl` и тот же `eval.jsonl` (эталон ожидаемых фактов).

```powershell
D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\kaggle\v15_eval\draft_diagnostics.py --details artifacts\kaggle\v15_output\v15\v15_baseline\results_details.jsonl --eval artifacts\eval_bundle\pilot_drtulu\eval.jsonl --out artifacts\kaggle\v15_output\v15\v15_baseline\draft_diagnostics.json

D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\kaggle\v15_eval\draft_diagnostics.py --details artifacts\kaggle\v15_output\v15\v15_schema\results_details.jsonl --eval artifacts\eval_bundle\pilot_drtulu\eval.jsonl --out artifacts\kaggle\v15_output\v15\v15_schema\draft_diagnostics.json

D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\kaggle\v15_eval\draft_diagnostics.py --details artifacts\kaggle\v15_output\v15\v15_schema_example\results_details.jsonl --eval artifacts\eval_bundle\pilot_drtulu\eval.jsonl --out artifacts\kaggle\v15_output\v15\v15_schema_example\draft_diagnostics.json

D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\kaggle\v15_eval\draft_diagnostics.py --details artifacts\kaggle\v15_output\v15\v15_constrained\results_details.jsonl --eval artifacts\eval_bundle\pilot_drtulu\eval.jsonl --out artifacts\kaggle\v15_output\v15\v15_constrained\draft_diagnostics.json

D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\kaggle\v15_eval\draft_diagnostics.py --details artifacts\kaggle\v15_output\v15\v15_evidence_pack\results_details.jsonl --eval artifacts\eval_bundle\pilot_drtulu\eval.jsonl --out artifacts\kaggle\v15_output\v15\v15_evidence_pack\draft_diagnostics.json
```

Что смотреть в отчёте (`summary` / `cases`): `verdict` (`draft` / `draft_without_citations` / `refusal` / `run_error`), `citations`, `strict_coverage`, `numbers_recall`, `words_recall`; дополнительные поля текущей диагностики: `grounded`, `fact_hit_rate`, `numbers_recall_per_fact`, `citation_relevance`, `draft_coverage_with_citations` (`scripts/kaggle/v15_eval/draft_diagnostics.py`).

### 3.2. Сводная метрика

Основной сводный файл: `artifacts\kaggle\v15_output\v15\v15_summary.json`.

Также смотреть `results.json` каждого варианта (содержит `contract_pass_rate`, `citation_validity_rate`, `draft_coverage`, `refusal_rate`, parse/finish telemetry).

### 3.3. Критерии приёмки (ручной go/no-go)

- На draft-кейсах есть **не-refusal** результат (`verdict != refusal`) хотя бы в целевых вариантах (минимум проверить A и E; C/D — с оговоркой о prompt-following).
- **Нет `run_error`** на draft: при наличии `run_error` (например, `generator_error:CUDA out of memory`) прогон не принят, а coverage по этому кейсу не интерпретировать.
- На draft-кейсах `citations > 0` (не `draft_without_citations` как единственный исход).
- `draft_coverage > 0` (strict) и/или ненулевой `numbers_recall`/`words_recall` в diagnostics — есть фактическое попадание в материалы дела.
- Формат не хуже прошлого прогона: `contract_pass_rate` / `parse_status=ok` / `citation_validity_rate` не деградировали относительно предыдущего v15 прогона (сравнивать с прошлым `v15_summary.json`/`results.json` из предыдущего output).
- Для варианта D помнить: `constrained_decoding_enforced` в текущем runtime не форсируется (см. риски) — D оценивается как prompt-level constrained.

## 4. Риски (ожидаемые)

- **4B-модель может не скопировать предложения дословно.** `draft_coverage` (strict) требует дословного вхождения key_fact; частичное попадание смотреть по `numbers_recall`/`words_recall` в `draft_diagnostics.py`.
- **n=9 draft-кейсов (v5), из них 5 eval** — шум. Любой вывод по draft-качеству статистически слабый; val-кейсы (4) не использовать для качества, только для диагностики. Использовать как сигнал для отладки, не как доказательство качества.
- **Constrained decoding не форсируется.** Вариант D в HF runtime prompt-level; признак `constrained_decoding_enforced: false` (см. README/отчёт). Не трактовать D как grammar-enforced decoding.
- **E может выдумать цитату.** Evidence-pack облегчает ссылку на материал, но не гарантирует, что цитата реально есть в исходнике; проверять `citation_validity_rate` и ручной просмотр `citation_quotes`/`citations` в diagnostics/details.
- **Модель не зафиксирована в коде.** Фактическая модель определяется eval bundle / runtime Kaggle; убедиться, что используется intended adapter+base из бандла.

## 5. Явный запрет

- **Не включать** `DRAFT_STRUCTURED_OUTPUT_ENABLED` (и не включать backend schema режим через `V15_USE_BACKEND_SCHEMA=1`) для этого rerun.
- **Не публиковать в production.** Kaggle dataset/kernel — только eval-контур.
- **Не менять** код/промпты/датасеты вручную внутри staging как обход package.py; изменения — только через исходники в репозитории с последующей пересборкой.
- Не удалять существующие артефакты предыдущих прогонов; скачивать новый output в отдельную папку при необходимости сравнения.

## 6. Откат

Цель отката: перестать использовать проблемный бандл/код ядра и вернуться к предыдущему известному состоянию.

### 6.1. Датасет (bundle)

- Посмотреть версии датасета:
  ```powershell
  kaggle datasets versions orel1986/courtdraft-drtulu-eval-bundle
  ```
- Практический откат (без угадывания скрытых флагов Kaggle): checkout предыдущего рабочего коммита/состояния файлов, влияющих на бандл (`scripts/kaggle/v15_eval/package.py`, `scripts/kaggle/v15_eval/bundle_overlay/*`, `scripts/kaggle/patch_draft_prompts.py`, `scripts/kaggle/v15_eval/draft_evidence.py`, `artifacts/eval_bundle` источник), пересобрать бандл и опубликовать новой версией с явным сообщением об откате:
  ```powershell
  D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\kaggle\v15_eval\package.py
  kaggle datasets version -p artifacts\kaggle\v15_bundle --dir-mode zip -m "rollback: restore previous v15 eval bundle"
  ```
- Не удалять старые версии датасета.

### 6.2. Ядро (kernel)

- Посмотреть версии ядра:
  ```powershell
  kaggle kernels versions orel1986/courtdraft-drtulu-eval-v15
  ```
- Практический откат: вернуть предыдущую рабочую версию `scripts/kaggle/v15_eval/entry.py` и/или `kernel-metadata.json` из git, затем выполнить `kaggle kernels push -p scripts\kaggle\v15_eval` с сообщением/коммитом отката в git. Kaggle создаст новую версию kernel с предыдущим содержимым.
- Если проблема только в данных, ядро можно не откатывать; достаточно отката датасета.

### 6.3. Локальный откат staging

```powershell
Remove-Item -Recurse -Force artifacts\kaggle\v15_bundle
```

Staging пересоздаётся `package.py` с нуля.

## 7. Проверенные факты (для этого runbook)

- Dataset id: `orel1986/courtdraft-drtulu-eval-bundle` (`scripts/kaggle/v15_eval/package.py`, `DEFAULT_DATASET_ID`).
- Kernel id: `orel1986/courtdraft-drtulu-eval-v15` (`scripts/kaggle/v15_eval/kernel-metadata.json`, `id`).
- Kernel code file: `entry.py` (`kernel-metadata.json`).
- Kernel dataset source: `orel1986/courtdraft-drtulu-eval-bundle` (`kernel-metadata.json`).
- Staging out по умолчанию: `artifacts/kaggle/v15_bundle` (`package.py --out` default).
- Source по умолчанию: `artifacts/eval_bundle` (`package.py --source` default).
- Entry output dir: `/kaggle/working/v15` (`V15_OUT_DIR` default), варианты `baseline,schema,schema_example,constrained,evidence_pack`, arms `drtulu_lora`.
- Существующие файлы, на которые опирается runbook: `scripts/kaggle/v15_eval/package.py`, `scripts/kaggle/v15_eval/entry.py`, `scripts/kaggle/v15_eval/kernel-metadata.json`, `scripts/kaggle/v15_eval/README.md`, `scripts/kaggle/v15_eval/draft_diagnostics.py`, `scripts/kaggle/v15_eval/draft_evidence.py`, `scripts/kaggle/v15_eval/bundle_overlay/eval/v15_variants.py`, `scripts/kaggle/v15_eval/compare_runs.py`, `scripts/kaggle/v15_eval/collect_run.py`, `scripts/kaggle/patch_draft_prompts.py`, `scripts/kaggle/compare_evals.py`, `docs/evaluation/V15_STRUCTURED_OUTPUT_FIX_REPORT.md`.
- Overlay, применяемый при упаковке: `scripts/kaggle/v15_eval/bundle_overlay/` (файл `eval/v15_variants.py`).
- `package.py` выполняет: `stage_bundle` -> `apply_overlay` -> `patch_draft_prompts_in_bundle` -> `inject_draft_evidence` -> `verify_bundle` (включая `verify_draft_prompt_markers`) -> `write_metadata`.
- `verify_draft_prompt_markers` fail-closed: отсутствие draft-записей или отсутствие system/user маркера в draft-record = ошибка.
- Draft patch маркеры/логика: `scripts/kaggle/patch_draft_prompts.py` (`SYSTEM_ADDENDUM`, `USER_ADDENDUM`, `task == "draft"`).
- Evidence injection маркер/логика: `scripts/kaggle/v15_eval/draft_evidence.py` (`EVIDENCE_MARKER`, вставка в последний user message draft-record).
- Диагностика draft: `scripts/kaggle/v15_eval/draft_diagnostics.py` (вердикты `refusal` / `draft_without_citations` / `draft` / `run_error`, метрики `strict_coverage`, `numbers_recall`, `words_recall`, `grounded`, `fact_hit_rate`, `numbers_recall_per_fact`, `citation_relevance`, `draft_coverage_with_citations`; `run_error` исключается из средних, `measured_n`).
- Ограничение из отчёта/README: D не является grammar-enforced constrained decoding в HF runtime (`constrained_decoding_enforced: false`); n=9 draft-кейсов (5 eval + 4 val) — малый набор и шум, val не для качества; E может выдумать цитату.
