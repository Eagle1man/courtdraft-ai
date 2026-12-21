# V15 Runbook v6 — прогон после правки draft-промпта

Дата: 2026-12-08  
Статус: ядро v6 отправлено (`kaggle kernels push`), датасет v6 загружен; прогон ожидает/выполняется на Kaggle.  
Цель документа: зафиксировать вход v6, измерить риск обрезки evidence-блока и дать чек-лист приёмки результата.

Ссылки на контекст (только чтение): `docs/evaluation/V15_REGRESSION_GUARD.md`, `docs/evaluation/V15_REMOTE_DATASET_AUDIT.md`, `docs/evaluation/V15_STRUCTURED_OUTPUT_FIX_REPORT.md`, `artifacts/kaggle/v15_output_v5/postrun.json`.

## 1. Что запущено

| Поле | Значение | Источник |
|---|---|---|
| Kernel id | `orel1986/courtdraft-drtulu-eval-v15` | `scripts/kaggle/v15_eval/kernel-metadata.json` |
| Kernel title | `courtdraft-drtulu-eval-v15` | `scripts/kaggle/v15_eval/kernel-metadata.json` |
| Kernel version | `6` (отправлена через `kaggle kernels push`) | контекст задачи / журнал запуска |
| Dataset id | `orel1986/courtdraft-drtulu-eval-bundle` | `artifacts/kaggle/v15_bundle/dataset-metadata.json` |
| Dataset title | `courtdraft drtulu eval bundle` | `artifacts/kaggle/v15_bundle/dataset-metadata.json` |
| Dataset version | `v6` (загружена заново после правки draft-промпта) | контекст задачи; сверка подтверждена в `V15_REMOTE_DATASET_AUDIT.md` (раздел «Повторная сверка: версия датасета под прогон v6 (2026-12-08)») |
| GPU | `enable_gpu: true`, `enable_internet: true` | `scripts/kaggle/v15_eval/kernel-metadata.json` |
| Кодовая точка (локальный git) | `df434145f6ff2397c0c26865fdc11ef02468f431` (2026-12-08 11:16:41 +0300, «Покрытие draft-фактов с опорой на цитаты вынесено в отдельную метрику») | `git log -1 --pretty=format:"%H%n%ad%n%s" --date=iso` |

Примечание: ядро v6 могло стоять в очереди GPU (`QUEUED`). Ожидание в очереди не является сбоем прогона.

## 2. Вход (локальный бандл, отправленный на Kaggle)

Локальный бандл: `artifacts/kaggle/v15_bundle`.

| Артефакт | SHA256 | Размер/состав |
|---|---|---|
| `artifacts/kaggle/v15_bundle/pilot_drtulu/eval.jsonl` | `2cbb4d34721370f94d1bcd4b30c4b25b52e8e3085e8927a0f2710b58168a08a2` | 41 запись, 9 draft |
| `artifacts/kaggle/v15_bundle/eval/v15_variants.py` | `fdfbb273cb07de77c33eeaef45ea0704a2aa71f95900ac074a9b623d7b92e095` | совпадает с `scripts/kaggle/v15_eval/bundle_overlay/eval/v15_variants.py` |

Удалённая сверка (Kaggle dataset): по `docs/evaluation/V15_REMOTE_DATASET_AUDIT.md` SHA256 `eval.jsonl` и `eval/v15_variants.py` совпали с локальным; записей 41, draft 9. Метаданные `dataset-metadata.json` в выгрузку Kaggle не входят (это нормально; `dataset-metadata.json` содержит `isPrivate: true` — жёстко пишется в `package.py` с `fd76d51`; ручной выбор приватности не требуется, менять только осознанным решением).

### 2.1 Состав draft-записей (9)

Поле split — top-level `split` в `eval.jsonl` (не `meta.split`).

| id | case_id | split |
|---|---|---|
| `gold-case-2-101-2025-draft-01` | `gold-case-2-101-2025` | `eval` |
| `lora-case-033-draft-01` | `lora-case-033` | `val` |
| `lora-case-034-draft-01` | `lora-case-034` | `val` |
| `lora-case-035-draft-01` | `lora-case-035` | `val` |
| `lora-case-037-draft-01` | `lora-case-037` | `val` |
| `lora-case-038-draft-01` | `lora-case-038` | `eval` |
| `lora-case-039-draft-01` | `lora-case-039` | `eval` |
| `lora-case-044-draft-06` | `lora-case-044` | `eval` |
| `lora-case-045-draft-06` | `lora-case-045` | `eval` |

Итого: 5 `eval` + 4 `val` = 9 draft; остальные 32 записи — не-draft.

### 2.2 Подтверждение маркеров (все 9 draft)

Проверено Python-скриптом (UTF-8) по `artifacts/kaggle/v15_bundle/pilot_drtulu/eval.jsonl`; консольный поиск по кириллице на этой машине даёт ложный минус, поэтому проверка делалась только через Python с `encoding="utf-8"`.

| Проверка | Результат |
|---|---|
| `USER_ADDENDUM` начинается с `Верни частичный проект даже при неполных материалах.` (из `scripts/kaggle/patch_draft_prompts.py`) присутствует в последнем user-сообщении | **9/9** |
| Маркер evidence `МАТЕРИАЛЫ ДЕЛА (получены инструментами, используй дословно):` (константа `EVIDENCE_MARKER` в `scripts/kaggle/v15_eval/draft_evidence.py`) присутствует в последнем user-сообщении | **9/9** |
| System-addendum `Ты готовишь ПРОЕКТ судебного решения.` присутствует в system-сообщении | **9/9** |
| Порядок в user-сообщении: `USER_ADDENDUM` идёт **перед** маркером evidence | **9/9** (ожидаемо: сначала `patch_draft_prompts.py` дописывает addendum, затем `draft_evidence.py` дописывает evidence-блок в конец user-content) |

## 3. Измерение обрезки evidence (главная проверка)

Метод: для каждой draft-записи взято последнее `user`-сообщение; найдена позиция `EVIDENCE_MARKER`; длина evidence-части = `len(content) - marker_pos` (от маркера до конца user-content). Суффикс обрезки — точная строка из `draft_evidence.py`: `\n[...обрезано по лимиту контекста]` (добавляется, когда `len(evidence) > MAX_EVIDENCE_CHARS`). Лимит: `MAX_EVIDENCE_CHARS = 12000`.

| id | split | длина user content | позиция маркера | длина evidence-части | обрезано | запас до 12000 |
|---|---|---:|---:|---:|---|---:|
| `gold-case-2-101-2025-draft-01` | eval | 6732 | 860 | 5872 | нет | 6128 |
| `lora-case-037-draft-01` | val | 4159 | 853 | 3306 | нет | 8694 |
| `lora-case-034-draft-01` | val | 3933 | 853 | 3080 | нет | 8920 |
| `lora-case-033-draft-01` | val | 3797 | 853 | 2944 | нет | 9056 |
| `lora-case-035-draft-01` | val | 3562 | 853 | 2709 | нет | 9291 |
| `lora-case-044-draft-06` | eval | 4355 | 853 | 3502 | нет | 8498 |
| `lora-case-039-draft-01` | eval | 2985 | 853 | 2132 | нет | 9868 |
| `lora-case-038-draft-01` | eval | 2745 | 853 | 1892 | нет | 10108 |
| `lora-case-045-draft-06` | eval | 2557 | 853 | 1704 | нет | 10296 |

Вывод по обрезке: **ни одна из 9 draft-записей не обрезана** (`0/9`). Максимум — `gold-case-2-101-2025-draft-01` (5872 символа evidence-части, 6128 символов запаса до лимита 12000). Ближайший к лимиту кейс подтверждён как главный подозреваемый, но фактической обрезки на сборке нет.

### 3.1 Оговорка (важно)

- Проверка выше измеряет обрезку **на этапе сборки бандла** (`draft_evidence.py`, лимит `MAX_EVIDENCE_CHARS = 12000` символов текста). Это не то же самое, что лимит контекстного окна модели на Kaggle GPU.
- Ядро v6 перезапускается в другом окружении/контексте; реальный расход токенов зависит от токенизатора, системного промпта варианта, tool-wrapper'а и длины генерации.
- В v5 кейс `gold-case-2-101-2025-draft-01` дал `run_error` в 2 вариантах (`schema_example`, `constrained`); по postrun это зафиксировано как `verdict=run_error`, `citations=0`, `run_error=True` (причина OOM в деталях прогона — контекст задачи; в postrun.json причина не развёрнута). Это подтверждает риск GPU OOM именно для длинного кейса.
- Рост промпта (новый `USER_ADDENDUM` длиннее/детальнее прежнего) увеличивает риск OOM/контекстного давления для длинных draft-кейсов, даже если evidence-блок сам по себе не обрезан сборщиком. Для `gold-case-2-101` запас по символам есть, но по токенам окна GPU он может быть критичнее.
- Поэтому при приёмке v6 `run_error` на draft трактуется отдельно: это сбой выполнения/контекста, а не «ответ модели» и не «улучшение».

## 4. Чек-лист приёмки v6

Пороги сверяются с фактическим v5 (`artifacts/kaggle/v15_output_v5/postrun.json`; `artifacts/kaggle/v15_output_v5/v15/v15_summary.json`; прогон завершён 2026-12-07 22:25 UTC, `n=41`, 5 вариантов). Базовый guard: `docs/evaluation/V15_REGRESSION_GUARD.md` (устаревшие абсолютные числа v3 там не переносить без пересчёта; для v6 опираться на v5).

### 4.1 Значения v5 (фактические пороги)

| Вариант | citation_precision | hallucination_avg | draft_coverage (v15_summary) | draft_coverage_with_citations (measured_n) | grounded_rate (n_grounded/n) | draft run_error | draft refusals | примечание |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| `baseline` | 0.6667 (18/27) | 0.7561 | 0.1111 | 0.0000 (9) | 0.0000 (0/9) | 0 | 0 | 4 draft без цитат; 045 покрыт, но без citations |
| `schema` | 0.7647 (26/34) | 0.7317 | 0.1667 | 0.1667 (9) | 0.2222 (2/9) | 0 | 0 | лучший по coverage_with_citations в v5 |
| `schema_example` | 0.7241 (21/29) | 0.3659 | 0.0556 | 0.0625 (8) | 0.1111 (1/9) | 1 (`gold-case-2-101`) | 0 | run_error на длинном кейсе |
| `constrained` | 0.7407 (20/27) | 0.5366 | 0.1111 | 0.1250 (8) | 0.1111 (1/9) | 1 (`gold-case-2-101`) | 0 | run_error на длинном кейсе |
| `evidence_pack` | 0.7778 (21/27) | 0.3902 | 0.1111 | 0.1111 (9) | 0.1111 (1/9) | 0 | 1 (`lora-case-033`, val) | refusal на draft |

Пояснение к знаменателям (важно): `draft_coverage` из `v15_summary.json` считает `run_error` как 0 в знаменателе (все 9 draft); `draft_coverage_with_citations` считается по измеренным кейсам (`measured_n` без `run_error`), а `grounded_rate` = `n_grounded/n` (доля кейсов с `grounded=true`) — это три разных числа, их нельзя смешивать. Агрегаты включают 5 eval + 4 val: для выводов о качестве использовать eval-split (`postrun.draft_by_split.eval`), val — только диагностика. Источник: `artifacts/kaggle/v15_output_v5/postrun.json` (там ещё нет `draft_coverage_with_citations`) и пересчёт текущим `postrun_report.py`/`draft_diagnostics.py` по `artifacts/kaggle/v15_output_v5/v15/*/results_details.jsonl`.

Дополнительно (v5, все варианты): `wrapper_compliance_rate == 1.0`; `citation_source_valid_rate == 1.0`; `refusal_on_negative`: baseline/schema_example = 1.0, schema/constrained/evidence_pack = 0.8333.

### 4.2 Пункты приёмки

| # | Пункт | Порог / критерий | Откуда взят | Команда проверки |
|---|---|---|---|---|
| 1 | Нет ошибок выполнения draft | `draft_run_errors == 0` по каждому варианту (включая `gold-case-2-101`) | `V15_REGRESSION_GUARD.md` + факт v5 (`schema_example`/`constrained` имели run_error на gold-case-2-101) | См. команду postrun_report ниже; дополнительно проверить `draft_cases[].run_error` в `postrun.json` |
| 2 | Precision цитат не регрессировал | `citation_precision >= 0.5263` по каждому варианту | `V15_REGRESSION_GUARD.md` (минимум A), фактический v5 выше | postrun_report / `v15_summary.json` (`runs.<v>.arms.drtulu_lora.citation_precision`) |
| 3 | Галлюцинации не выросли | `hallucination_avg` не выше v5 по **тому же** варианту (baseline <= 0.7561, schema <= 0.7317, schema_example <= 0.3659, constrained <= 0.5366, evidence_pack <= 0.3902) | фактические значения v5 из `artifacts/kaggle/v15_output_v5/postrun.json` | postrun_report / `v15_summary.json` (`hallucination_count_avg`) |
| 4 | Кейc 044 закрыт по сути | Для `lora-case-044-draft-06`: strict coverage > 0 **и** citations > 0, и хотя бы одна цитата указывает на `01_claim` или `05_protocol` (по `doc_id`/источнику цитаты) | задача v6; дефект v5 (baseline: no_citations, coverage 0) | draft_diagnostics + ручная проверка `results_details.jsonl` для `lora-case-044-draft-06` (см. команды ниже) |
| 5 | Новая метрика не хуже v5 | `draft_coverage_with_citations` не ниже v5 по каждому варианту (baseline >= 0.0, schema >= 0.1667, schema_example >= 0.0625, constrained >= 0.1250, evidence_pack >= 0.1111; значения по всем 9 draft, val — диагностика) | `scripts/kaggle/v15_eval/draft_diagnostics.py` (новая метрика); v5 пересчитан из `artifacts/kaggle/v15_output_v5/v15/*/results_details.jsonl` | draft_diagnostics (`--out` JSON) по каждому `results_details.jsonl` |
| 6 | 32 не-draft не изменились | Для не-draft записей `answer_text`/выход по `id` совпадает с v5 (допустимо сравнивать нормализованно по JSON-объекту, но лучше начать с точного сравнения) | guard: фикс не должен трогать не-draft | compare_runs.py (см. ниже) + отдельная проверка по id через Python |
| 7 | Остальные 8 draft не регрессировали | Если в v5 для кейса было `coverage > 0` и `citations > 0`, в v6 не стало `refusal` / `run_error` / `no_citations` | guard + здравый смысл | compare_runs.py / draft_diagnostics по двум прогонам |

### 4.3 Реальные команды (из фактических --help)

Пути ниже — для Windows PowerShell из корня `D:\courtdraft-ai-t1079`. Для чтения/проверки кириллицы использовать Python, не консольный `Select-String`.

**Postrun-отчёт (фактические аргументы):**
```powershell
cd D:\courtdraft-ai-t1079
D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\kaggle\v15_eval\postrun_report.py `
  --summary artifacts\kaggle\v15_output_v6\v15\v15_summary.json `
  --details-dir artifacts\kaggle\v15_output_v6\v15 `
  --eval artifacts\kaggle\v15_bundle\pilot_drtulu\eval.jsonl `
  --out artifacts\kaggle\v15_output_v6\postrun.json `
  --md artifacts\kaggle\v15_output_v6\postrun.md
```

**Draft diagnostics (фактические аргументы):**
```powershell
cd D:\courtdraft-ai-t1079
D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\kaggle\v15_eval\draft_diagnostics.py `
  --details artifacts\kaggle\v15_output_v6\v15\v15_baseline\results_details.jsonl `
  --eval artifacts\kaggle\v15_bundle\pilot_drtulu\eval.jsonl `
  --out C:\Users\diorl\AppData\Local\Temp\v6_draft_diag_baseline.json
```
Повторить для `v15_schema`, `v15_schema_example`, `v15_constrained`, `v15_evidence_pack`.

**Сравнение v5 vs v6 (скрипт существует, аргументы из --help):**
```powershell
cd D:\courtdraft-ai-t1079
D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\kaggle\v15_eval\compare_runs.py `
  --base artifacts\kaggle\v15_output_v5\postrun.json `
  --candidate artifacts\kaggle\v15_output_v6\postrun.json `
  --base-details artifacts\kaggle\v15_output_v5\v15 `
  --candidate-details artifacts\kaggle\v15_output_v6\v15 `
  --eval artifacts\kaggle\v15_bundle\pilot_drtulu\eval.jsonl `
  --out C:\Users\diorl\AppData\Local\Temp\v6_vs_v5.json `
  --md C:\Users\diorl\AppData\Local\Temp\v6_vs_v5.md
```

Примечание: `compare_runs.py` существует в репозитории (`scripts/kaggle/v15_eval/compare_runs.py`) и его `--help` прочитан; команда выше соответствует фактическим аргументам. Если в целевом окружении его нет, это отклонение от текущего состояния репозитория — не выдумывать аргументы, а проверить `--help`.

**Проверка case-044 (цитаты на 01_claim/05_protocol) — Python, UTF-8:**
```powershell
@'
import json
p = r"artifacts\kaggle\v15_output_v6\v15\v15_baseline\results_details.jsonl"  # повторить для каждого варианта
needle = "lora-case-044-draft-06"
with open(p, encoding="utf-8") as f:
    for line in f:
        if not line.strip():
            continue
        obj = json.loads(line)
        if obj.get("id") == needle:
            print(json.dumps({
                "id": obj.get("id"),
                "verdict": obj.get("verdict"),
                "run_error": str(obj.get("answer_text") or "").lower().startswith("generator_error:"),
                "citations": obj.get("citations"),
                "citation_sources": [
                    c.get("doc_id") or c.get("source") or c.get("file")
                    for c in (obj.get("citations") or [])
                    if isinstance(c, dict)
                ],
            }, ensure_ascii=False, indent=2))
            break
'@ | D:\courtdraft-ai\backend\.venv\Scripts\python.exe -
```
Примечание: по v5 `results_details.jsonl` подтверждено: OOM записан как `answer_text`, начинающийся с `generator_error:CUDA out of memory` (отдельных полей `run_error`/`generator_error` нет), а `citations` — список объектов `{doc_id, quote, page}`. `draft_diagnostics.is_run_error` проверяет именно префикс `answer_text` (`draft_diagnostics.py:166-168`). Перед финальным выводом по v6 перепроверить схему по фактическому файлу (она может отличаться от postrun-сводки). Смысл проверки: `citations > 0`, coverage > 0, и источник цитаты содержит `01_claim` или `05_protocol`.

**Проверка 32 не-draft записей (по id, сравнение с v5):**
```powershell
@'
import json
base = r"artifacts\kaggle\v15_output_v5\v15\v15_baseline\results_details.jsonl"
cand = r"artifacts\kaggle\v15_output_v6\v15\v15_baseline\results_details.jsonl"
def load(p):
    rows = {}
    with open(p, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                o = json.loads(line)
                rows[o["id"]] = o
    return rows
b, c = load(base), load(cand)
# draft ids from eval
eval_rows = [json.loads(l) for l in open(r"artifacts\kaggle\v15_bundle\pilot_drtulu\eval.jsonl", encoding="utf-8") if l.strip()]
draft_ids = {r["id"] for r in eval_rows if r.get("task") == "draft"}
non_draft = [i for i in b.keys() if i not in draft_ids]
diffs = []
for i in non_draft:
    if i not in c:
        diffs.append((i, "missing"))
        continue
    # сравниваем answer_text/answer (фактическое поле уточнить по details)
    bv = b[i].get("answer_text") or b[i].get("answer")
    cv = c[i].get("answer_text") or c[i].get("answer")
    if bv != cv:
        diffs.append((i, "changed"))
print("non_draft", len(non_draft), "diffs", len(diffs))
for d in diffs[:20]:
    print(d)
'@ | D:\courtdraft-ai\backend\.venv\Scripts\python.exe -
```
Примечание: перед запуском подтвердить имя поля ответа в `results_details.jsonl` (`answer_text`/`answer`/`pred`); не трактовать несовпадение как регрессию, пока не проверено, что сравнивается то же поле.

## 5. Что НЕ является успехом

- `run_error` / CUDA OOM — это сбой выполнения, **не** ответ модели и не доказательство качества. В v5 такой сбой был на `gold-case-2-101-2025-draft-01` в `schema_example` и `constrained`.
- Совпадение числа/суммы в тексте — **не** покрытие факта (нужна привязка к key_fact + evidence/citation по правилам draft_diagnostics).
- Наличие цитаты — **не** релевантность цитаты. Цитата должна указывать на реальный источник дела и поддерживать фактическое утверждение (для case-044 — особенно `01_claim` / `05_protocol`).
- `val`-split нельзя смешивать с `eval`-split в выводах о качестве на eval. Для v6: eval = 5 кейсов, val = 4 кейса.
- Все кейсы — `pending_human`. Это не gold-разметка и не финальное юридическое подтверждение.
- `strict_coverage > 0` без `citations > 0` — не принимается как закрытие кейса (именно это ловит новая метрика `draft_coverage_with_citations`).
- Один прогон (`n=41`, 1 рука, без повторов) даёт сигнал, но не статистическое доказательство; различия в 1 кейс на draft (знаменатель 9) трактовать осторожно.

## 6. Очередь Kaggle / получение результата

Ядро могло стоять в GPU-очереди (`QUEUED`) после push. Ожидание не является сбоем.

Команды (стандартный Kaggle CLI):
```powershell
# статус
kaggle kernels status orel1986/courtdraft-drtulu-eval-v15

# логи (когда kernel запущен/завершён)
kaggle kernels output orel1986/courtdraft-drtulu-eval-v15 -p artifacts\kaggle\v15_output_v6

# скачать выходные файлы в отдельную папку (не затирать v5)
kaggle kernels output orel1986/courtdraft-drtulu-eval-v15 -p artifacts\kaggle\v15_output_v6 --force

# метаданные/проверка привязки (без публикации)
kaggle kernels pull orel1986/courtdraft-drtulu-eval-v15 -p C:\Users\diorl\AppData\Local\Temp\v15_kernel_pull --metadata
```

Альтернатива ручному скачиванию: `collect_run.py` автоматизирует скачивание, разбор и сбор postrun:
```powershell
python scripts\kaggle\v15_eval\collect_run.py --out-dir artifacts\kaggle\v15_output_v6
```
Аргументы (`--kernel`, `--eval`, `--base-postrun`, `--attempts`, `--wait-seconds`, `--skip-download`, `--log`) смотреть в `--help`.

Правила приёмки артефактов: складывать v6 в `artifacts/kaggle/v15_output_v6/` (не перезаписывать `v15_output_v5/`); сохранять `v15_summary.json`, `results.json`, `results.md`, `results_details.jsonl` по каждому варианту, `postrun.json`, `postrun.md`, compare-отчёт.

## 7. Риски / наблюдения

1. **`gold-case-2-101-2025-draft-01` — главный риск.** Самый длинный evidence-блок (5872 символа). В v5 — `run_error` в `schema_example` и `constrained` (OOM-контекст по условиям задачи). В v6 промпт длиннее — риск повторного OOM остаётся даже без обрезки на сборке.
2. **Обрезки evidence на сборке нет.** Все 9 кейсов < 12000 символов evidence-части; суффикс `[...,обрезано по лимиту контекста]` не найден.
3. **Порядок инъекции корректный, но хрупкий к чтению.** `USER_ADDENDUM` стоит перед маркером evidence; evidence дописывается в конец последнего user-сообщения. Это соответствует коду (`patch_draft_prompts.py` → `draft_evidence.py`).
4. **Метрика `draft_coverage_with_citations` уже нужна для интерпретации.** В v5 baseline имел случай `coverage=1.0` при `citations=0` (case-045) — старый coverage это скрывал бы; новая метрика корректно даёт 0.0.
5. **Сравнение «32 не-draft не изменились» надо делать по фактическому полю details.** Имена полей в `results_details.jsonl` следует подтвердить перед массовым сравнением (см. примечание в команде).
6. **Не смешивать split.** Val-кейсы (033/034/035/037) не использовать как доказательство улучшения eval-кейса 044.

## 8. Воспроизводимость вычислений в этом runbook

Все числа разделов 2–3 получены локальным Python-скриптом (UTF-8) по файлам репозитория; результат сохранён во временный JSON:
- `C:\Users\diorl\AppData\Local\Temp\v15_runbook_v6_data.json` (SHA256, состав, маркеры, длины/обрезка)
- `C:\Users\diorl\AppData\Local\Temp\v15_runbook_v6_probe_out.json` (детальная проверка маркеров/позиций)

Консольный PowerShell-вывод по кириллице искажает символы (ожидаемо для этой машины); для любых последующих проверок кириллицы использовать Python с `encoding="utf-8"`.
