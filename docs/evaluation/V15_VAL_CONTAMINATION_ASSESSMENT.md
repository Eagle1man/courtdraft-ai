# V15: оценка контаминации val-split draft-кейсов

Дата: 2026-12-08.
Статус: диагностическая записка (только чтение артефактов репозитория).
Ограничение: код/данные не менялись, git commit не делался, сеть не использовалась.

## 1. Вопрос

Можно ли считать val-split draft-кейсы v15 чистой оценкой относительно LoRA-обучения (адаптер DR-Tulu), и можно ли использовать их для quality claims?

Почему это важно:

- В v5 val-часть draft-набора систематически хуже eval-части: `draft_by_split.val.coverage = 0.0` во всех 5 вариантах, при `draft_by_split.eval.coverage = 0.2` в 4/5 вариантах и `0.3` в schema (`artifacts/kaggle/v15_output_v5/postrun.json`, блоки `variants.*.arms.drtulu_lora.draft_by_split`; сводка в `docs/evaluation/V15_DRAFT_RESULT_V5.md:23-31,69-87,133-136`).
- При этом val меньше eval (`n=4` против `n=5`) и состоит из других кейсов (`lora-case-033/034/035/037` против `lora-case-044/045/038/039/gold-case-2-101-2025`), поэтому разница может объясняться сложностью/шумом, а не утечкой (`docs/evaluation/V15_DRAFT_RESULT_V5.md:17-19,69-87`).
- Если val-кейсы (или те же материалы) участвовали в обучении/подборе LoRA, их нельзя использовать как независимый сигнал качества. Если не участвовали, низкий val сам по себе не доказывает утечку.

## 2. Что известно из репозитория (факты)

### 2.1. Состав draft val-split в v15

Источник: `artifacts/kaggle/v15_bundle/pilot_drtulu/eval.jsonl` (прочитан Python-скриптом, запись за записью; сырые строки с кириллицей не печатались в консоль).

Draft-записи (`task == "draft"`, 9 шт.):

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

Это совпадает с описанием v5: 5 eval (`044,045,038,039,gold-case-2-101`) + 4 val (`033,034,035,037`) (`docs/evaluation/V15_DRAFT_RESULT_V5.md:17-19`).

### 2.2. Поведение val в v5 прогоне

Источник: `artifacts/kaggle/v15_output_v5/postrun.json` (прочитан Python-скриптом).

- `eval` split: `n=5`, `coverage=0.2` для baseline/schema_example/constrained/evidence_pack, `coverage=0.3` для schema.
- `val` split: `n=4`, `coverage=0.0` для baseline/schema/constrained/evidence_pack, `coverage=0.125` для schema_example (`schema_example` содержит `lora-case-033-draft-01` с `strict_coverage=0.5` при `refusal=false`; остальные val-кейсы дают 0.0).
- В таблице сводки v5 это отражено как `val 0.00 / 0.00 / 0.125 / 0.00 / 0.00` (`docs/evaluation/V15_DRAFT_RESULT_V5.md:28`).

### 2.3. Следы LoRA-адаптера в репозитории

Есть артефакт адаптера в bundle: `artifacts/kaggle/v15_bundle/adapter/adapter_config.json`.

Факты из конфига (`adapter_config.json:6,20-32,48`):

- `base_model_name_or_path`: `allenai/DR-Tulu2-4B`;
- LoRA: `r=16`, `lora_alpha=32`, `lora_dropout=0.05`, `peft_type="LORA"`;
- `task_type="CAUSAL_LM"`, target modules перечислены (q/k/v/o/up/down/gate/in_proj_*).

Метаданные обучения в README адаптера отсутствуют: раздел "Training Data" содержит `[More Information Needed]` (`artifacts/kaggle/v15_bundle/adapter/README.md:82-88`), training hyperparameters/данные не заполнены.

### 2.4. Следы обучающих/датасетных артефактов в репозитории

Найдено по поиску по репозиторию (имена/пути, grep/glob/read):

- Скрипты обучения/сборки датасетов есть: `prepare_dataset.py`, `finetune/train.sh`, `scripts/build_lora_dataset.py`, `scripts/build_injection_dataset.py`, `backend/scripts/build_sft_dataset.py`, `scripts/dataset/build_sft.py`, `scripts/kaggle/train_lora_hf.py`, `scripts/kaggle/train_qlora*.py` и др. (git-tracked; выборка через `git ls-files`).
- Но эти скрипты/конфиги не содержат упоминаний `lora-case-033/034/035/037` (поиск `git grep` и поиск по `docs/`, `scripts/`, `backend/`, `finetune/` вернул 0 совпадений для этих 4 ID).
- `prepare_dataset.py` строит dataset из `D:\courtdraft-ai\data\laws\raw` (`prepare_dataset.py:22-24`) — это другой контур (нормативные тексты), не case-id `lora-case-*`.
- `scripts/build_lora_dataset.py` строит пары из корпуса судебных решений (`--corpus` parquet, по умолчанию `D:\ollama\hf_train.parquet`) и делает собственный train/val/eval split (`build_lora_dataset.py:418-509`) — это другой контур, не v15 draft eval кейсы.
- `docs/distillation/TRAINING_GUIDE.md` описывает preflight/конфиг и Kaggle-путь, но не фиксирует тренировочный состав данных для DR-Tulu adapter (`docs/distillation/TRAINING_GUIDE.md:1-49`).

Доказательств в репозитории о конкретном тренировочном корпусе DR-Tulu LoRA (манифест training examples, список case_id, hashes, логи обучения) нет.

### 2.5. Критичный пересечение case-id (v5 dataset vs v15 draft val)

Проверка локальным Python-скриптом (результат в `C:\Users\diorl\AppData\Local\Temp\opencode\v5_val_check_u8.txt`, прочитан через read):

| Файл | rows | hits по 033/034/035/037 |
|---|---:|---:|
| `artifacts/v5/dataset_final/train.jsonl` | 321 | 0 |
| `artifacts/v5/dataset_final/eval.jsonl` | 34 | 0 |
| `artifacts/v5/dataset_final/val.jsonl` | 26 | 26 |
| `artifacts/v5/dataset/val.jsonl` | 26 | 26 |
| `artifacts/v5/dataset_repaired/val.jsonl` | 26 | 26 |
| `artifacts/v5/verify/val.jsonl` | 26 | 26 |

Для совпавших записей в v5 val это те же case_id, но другой тип задач (не draft): `parties/fact/norm/link/amount` (пример из `dataset_final/val.jsonl`: `lora-case-033-parties-01`, `lora-case-033-fact-02`, ..., `lora-case-033-norm-05`).

Контекст v5 dataset из репозитория: v5 train/val/eval — 321/26/34, tool-use JSON формат, leak_count=0 для этого fact/tool-use набора (`docs/DRAFT_LORA_DECISION.md:65-67,124`; `artifacts/v5/dataset_final/stats.json`).

Также те же 4 draft val-кейса присутствуют в `artifacts/kaggle/draft_curated.jsonl` (7 записей всего: 4 val + 3 eval draft), проверено Python-скриптом (`C:\Users\diorl\AppData\Local\Temp\opencode\draft_curated_check_u8.txt`).

Где ещё в `artifacts/` встречаются эти 4 ID (поиск по текстовым файлам <=5MB, Python-скрипт): eval bundle case json, v15 bundle case json + eval.jsonl, v15_output_v5 postrun/results, claim_quality/gold_extraction отчёты, draft_curated, v5 dataset val/verify, tmp-артефакты анализа. Вхождений в training-manifest/train.jsonl v5 не найдено.

## 3. Как контаминация проявилась бы (и почему это не доказательство)

Ожидаемые признаки возможной контаминации (общие эвристики, не наблюдение по этому репозиторию):

- val заметно лучше eval на сопоставимых задачах;
- дословное воспроизведение целевых фрагментов/формулировок, характерных для training-разметки;
- высокое попадание в нужный span/citation без exploratory tool-use, особенно на тех же case_id/документах.

Контрпризнаки (тоже не доказательство отсутствия утечки):

- val хуже eval (как в v5: val coverage 0.0 почти везде) — это скорее похоже на сложность/смещение кейсов или шум, чем на прямую утечку;
- модель не воспроизводит key facts и часто выбирает нерелевантные цитаты/шапки (`docs/evaluation/V15_FACT_SELECTION_GAPS.md`, `docs/evaluation/V15_FACT_POSITION_MAP.md`).

Почему ни то, ни другое не доказательство:

- нет наблюдаемого training-корпуса для сверки;
- n маленький (`val=4`, `eval=5`) и split по кейсам неслучайный по смыслу (`docs/evaluation/V15_DRAFT_RESULT_V5.md:17-19`);
- одни и те же case_id уже используются в v5 как val (другие задачи), поэтому возможна путаница уровней: case-level overlap с v5-val ≠ включение в LoRA train.

## 4. Вердикт

**STATUS = UNVERIFIED (no training-data evidence in repo).**

Обоснование (одна строка): в репозитории подтверждён case-level overlap 4 val draft-кейсов с v5 val (26/26), но нет ни одного артефакта, подтверждающего их присутствие/отсутствие именно в LoRA training split; метаданные обучения адаптера отсутствуют.

Дополнение к вердикту:

- Признаков прямой training-контаминации (val лучше eval / утечка в train.jsonl v5) не обнаружено.
- Признаков "доказанно чисто" тоже нет, потому что training corpus/manifest LoRA в репозитории отсутствует.

## 5. Жёсткое правило

- До закрытия статуса контаминации val-split (`lora-case-033/034/035/037`) не использовать для quality claims.
- Не смешивать val и eval в одном headline-числе; приёмочные решения по draft quality делать только по eval-split.
- Любое улучшение/ухудшение на val трактовать как диагностический сигнал, а не как доказательство качества модели.

Это согласуется с уже зафиксированным ограничением: "качество на val-split: 0 покрытия, статус относительно LoRA-обучения не проверен" (`docs/evaluation/V15_DRAFT_RESULT_V5.md:133-136`).

## 6. Что нужно, чтобы закрыть

Минимальный набор артефактов/проверок (внешних по отношению к текущему репозиторию):

1. **Training manifest LoRA**: точный список обучающих примеров (или case_id/document ids/hashes), из которого обучался `artifacts/kaggle/v15_bundle/adapter/adapter_model.safetensors`.
2. **Проверка на вхождение case_id**: подтвердить отсутствие/наличие `lora-case-033/034/035/037` в training manifest.
3. **Проверка на текстовое совпадение**: hash/near-duplicate сравнение текстов `pilot/cases/lora-case-033|034|035|037.json` (и производных draft prompt/materials) с training-корпусом. Достаточно хотя бы SHA256 по нормализованным документам + отчёт о совпадениях.
4. **Происхождение split**: документ/скрипт, который присваивал `split=val/eval` для v15 draft (сейчас в репозитории виден только результат — eval.jsonl/draft_curated).
5. **Роль v5 val в обучении**: было ли v5 val использовано для early stopping/model selection/hyperparam tuning. Если да — это selection leakage (даже если не train split).
6. После получения данных обновить статус на `LIKELY_CLEAN` или `LIKELY_CONTAMINATED` с приложением manifest/hash отчёта.

## 7. Источники

- `artifacts/kaggle/v15_bundle/pilot_drtulu/eval.jsonl` (draft записи, split)
- `artifacts/kaggle/v15_output_v5/postrun.json` (draft_by_split, draft_cases)
- `docs/evaluation/V15_DRAFT_RESULT_V5.md:17-19,23-31,69-87,133-136`
- `docs/evaluation/V15_REMOTE_DATASET_AUDIT.md:96-101,108-110,121-130`
- `docs/evaluation/V15_FACT_SELECTION_GAPS.md` (диагностический контекст поведения draft)
- `docs/evaluation/V15_FACT_POSITION_MAP.md` (диагностический контекст поведения draft)
- `artifacts/kaggle/v15_bundle/adapter/adapter_config.json:6,20-32,48`
- `artifacts/kaggle/v15_bundle/adapter/README.md:82-88`
- `docs/DRAFT_LORA_DECISION.md:65-67,124`
- `docs/distillation/TRAINING_GUIDE.md:1-49`
- `artifacts/v5/dataset_final/stats.json`
- `artifacts/v5/dataset_final/train.jsonl`, `artifacts/v5/dataset_final/eval.jsonl`, `artifacts/v5/dataset_final/val.jsonl` (проверка наличия case_id Python-скриптом)
- `artifacts/kaggle/draft_curated.jsonl`, `artifacts/kaggle/draft_curated_manifest.json` (наличие 4 draft val кейсов)
## 8. Инструмент проверки (2026-12-09)

Добавлен fail-closed скрипт: scripts/kaggle/v15_eval/check_val_contamination.py.

### Как запускать

`powershell
cd D:\courtdraft-ai-t1079
D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\kaggle\v15_eval\check_val_contamination.py 
  --manifest <path-to-training-manifest.json> 
  --eval scripts\kaggle\v15_eval\eval.jsonl
`

Без manifest (текущее состояние):

`powershell
D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\kaggle\v15_eval\check_val_contamination.py 
  --eval artifacts\kaggle\v15_bundle\pilot_drtulu\eval.jsonl
# EXIT=2, status=UNVERIFIED, stderr: "val contamination UNVERIFIED..."
`

### Формат manifest (минимум для доказательства)

JSON-объект с полями:

- case_ids (обязательно): список строк case_id, реально использованных в train.
- doc_ids (обязательно для полного доказательства): список строк doc_id/идентификаторов документов train.

Опционально полезны 	rain_data_sha256, источник датасета, версия сборки — скрипт их не требует, но они усиливают аудит.

### Коды выхода / статусы

- exit 2, status=UNVERIFIED — manifest отсутствует/невалиден, отсутствуют обязательные поля (case_ids/doc_ids), или доказательств недостаточно. Скрипт **не печатает** «clean».
- exit 1, status=CONTAMINATED — найдено пересечение case_id или doc_id между train manifest и **val**-кейсами eval.jsonl.
- exit 0, status=CLEAN — при наличии валидного manifest пересечений val-case_id и val-doc_id с train не найдено. Пересечение только по eval фиксируется отдельно (eval_overlap, eval_only_overlap) и не объявляет val загрязнённым, но и не делает eval доказательным holdout.

### Что инструмент доказывает

- Только то, что можно вычислить детерминированно из переданного manifest и eval.jsonl: пересечение case_id/doc_id между train manifest и val/eval split.
- Отсутствие доказательств (нет manifest, битый JSON, нет case_ids/doc_ids) трактуется как UNVERIFIED, а не как чистота.

### Что инструмент НЕ доказывает

- Не доказывает отсутствие контаминации, если manifest не покрывает фактические train-данные LoRA (нет реального training manifest/лога/хешей).
- Не проверяет near-duplicate/перефразированные тексты, совпадение по содержимому документов, overlap на уровне prompt/materials.
- Не проверяет selection leakage (использовался ли val для early stopping/model selection/hyperparam tuning).
- Не ходит в сеть, не читает Kaggle/облако, не восстанавливает отсутствующие артефакты.

### Статус val

**Val остаётся UNVERIFIED до появления реального training manifest/log датасета, на котором обучался DR-Tulu LoRA adapter.** Текущий запуск без manifest ожидаемо возвращает UNVERIFIED (exit 2). Прежние выводы разделов 1-6 не меняются.
