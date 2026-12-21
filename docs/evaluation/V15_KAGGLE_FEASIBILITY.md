# V15 Kaggle feasibility check

Дата проверки: 2026-03-07  
Проверено по фактам локального репозитория (без запуска Kaggle kernel).  
Код/артефакты не менялись; отчёт только описывает выполнимость.

## Вердикт

**Запускать можно, но только как ограниченный eval-контур с ручным контролем рисков.**

Почему «можно»:
- bundle по размеру маленький (≈ 98.3 MB, сильно ниже 20 GB);
- адаптер и базовая модель совпадают по имени (`allenai/DR-Tulu2-4B`);
- entrypoint грузит модель один раз и прогоняет варианты последовательно;
- в Kaggle kernel включён GPU и интернет, а entrypoint сам ставит зависимости.

Почему «не безрисково»:
- реальное время зависит от скорости генерации на Kaggle GPU (оценка ниже);
- при отсутствии/несовместимости адаптера прогон может тихо стать «base под именем lora», что испортит A/B;
- интернет+pip и загрузка модели из Hugging Face делают eval-контур внешнезависимым (это не соответствует продуктовой LOCAL ONLY политике, но это отдельный eval-контур).

## Факты (проверено)

### 1) Размеры артефактов

| Артефакт | Размер (bytes) | Размер (≈) | Источник |
|---|---:|---:|---|
| `artifacts/kaggle/v15_bundle` целиком | 103,033,375 | 98.26 MB | `Get-ChildItem -Recurse | Measure-Object -Sum Length` (66 файлов) |
| `adapter/adapter_model.safetensors` | 95,198,680 | 90.79 MB | файл |
| `pilot/norms/norms.jsonl` | 6,664,687 | 6.36 MB | файл |
| `pilot_drtulu/eval.jsonl` | 269,682 | 0.26 MB | файл |
| `adapter/adapter_config.json` | 1,229 | 1.2 KB | файл |

Структура bundle (верхний уровень): `adapter/`, `eval/`, `pilot/` (50 case json), `pilot_drtulu/`, `dataset-metadata.json`.

### 2) Kaggle лимиты (из условия задачи, не измерялось в Kaggle UI)

| Лимит | Значение | Статус |
|---|---:|---|
| Dataset size limit | 20 GB | Факт из условия; bundle 0.098 GB = ~0.49% лимита |
| Kernel duration limit | 9 ч (GPU) / 12 ч (CPU) | Факт из условия; фактическое время — оценка ниже |

Вывод по объёму: **по размеру датасета риск отсутствует**.

### 3) Модель / адаптер

`artifacts/kaggle/v15_bundle/adapter/adapter_config.json`:
- `base_model_name_or_path`: `"allenai/DR-Tulu2-4B"`
- `peft_type`: `LORA`, `task_type`: `CAUSAL_LM`
- `r`: 16, `lora_alpha`: 32, `lora_dropout`: 0.05
- `target_modules`: `out_proj,o_proj,up_proj,in_proj_ba,v_proj,k_proj,q_proj,gate_proj,in_proj_qkvz,down_proj`

Сравнение с кодом:
- `artifacts/eval_bundle/eval/real_generator.py`: `DEFAULT_MODEL_ID = "allenai/DR-Tulu2-4B"` (стр. 40) — **совпадает**.
- `artifacts/kaggle/v15_bundle/eval/real_generator.py` идентичен `artifacts/eval_bundle/eval/real_generator.py` (побайтовое сравнение) — **совпадает**.
- `artifacts/kaggle/v15_bundle/eval/kaggle_eval.py`: `--model-id` по умолчанию `os.environ.get("DRTULU_MODEL_ID", DEFAULT_MODEL_ID)` (стр. 116) — **по умолчанию тот же DR-Tulu2-4B**.

Вывод: адаптер по метаданным рассчитан на ту же базовую модель, что и default в eval-коде.

### 4) Что реально запускает v15 entry

`scripts/kaggle/v15_eval/entry.py`:
- `prepare_root()` находит распакованный датасет (`eval/kaggle_eval.py`) или распаковывает zip в `/kaggle/working/eval_bundle`.
- Импортирует `kaggle_eval.main`.
- Параметры по умолчанию:
  - `V15_VARIANTS` = `baseline,schema,schema_example,constrained,evidence_pack` (5 вариантов)
  - `V15_ARMS` = `drtulu_lora` (1 рука)
  - `V15_OUT_DIR` = `/kaggle/working/v15`
- Вызывает `main([... --variants ..., --arms ...])`.

`scripts/kaggle/v15_eval/kernel-metadata.json`:
- `enable_gpu: true`, `enable_internet: true`, `is_private: true`
- `dataset_sources: ["orel1986/courtdraft-drtulu-eval-bundle"]`
- `model_sources: []` (модель не прикреплена как Kaggle model; ожидается загрузка по `model_id`/HF)

`artifacts/kaggle/v15_bundle/eval/kaggle_eval.py`:
- `ensure_deps()` (если не `--no-install`) делает `pip install` для `transformers>=5.0.0, accelerate>=1.0.0, bitsandbytes>=0.45.0, peft>=0.14.0, sentencepiece`.
- Находит dataset root / eval / cases / adapter.
- Строит генераторы через `build_real_generators(...)` (только запрошенные arms).
- Для нескольких вариантов: модель/генераторы создаются один раз, для каждого варианта вызывается `generator.set_variant(variant)`, затем `run_eval(...)` и запись в `v15_<variant>/results.json|md`.
- `load_in_4bit=True` по умолчанию.

### 5) Объём прогона (факт из кода/данных)

Данные:
- `pilot_drtulu/eval.jsonl` = 41 запись: 32 не-draft + 9 draft (5 eval + 4 val). Разбивка по task: `fact=12, negative=6, parties=4, norm=4, link=3, amount=3, draft=9`.
- `pilot/cases` = 50 JSON файлов (корпус дел; не все обязательно используются каждым примером, но лежат в bundle).

Конфигурация по умолчанию (entry):
- вариантов = 5 (`baseline,schema,schema_example,constrained,evidence_pack`)
- arms = 1 (`drtulu_lora`)
- примеров = 34

Итого agent-run'ов (один пример × одна рука × один вариант): **5 × 1 × 34 = 170**.

> Уточнение 2026-12-08: состав набора вырос до 41 записи (см. выше), поэтому при тех же 5 вариантах
> и 1 руке agent-run'ов 205, а не 170. Оценки времени/VRAM ниже посчитаны для 34 кейсов и не
> пересчитаны; их нужно перепроверить перед запуском.

Генерации внутри agent-run (`RealGenerator.run_agent` / `generate`):
- `max_steps` по умолчанию = 8 (`DEFAULT_MAX_STEPS=8`, kaggle_eval default env `DRTULU_MAX_STEPS=8`)
- `max_new_tokens` по умолчанию = 768 (`DEFAULT_MAX_NEW_TOKENS=768`, kaggle_eval default env `DRTULU_MAX_NEW_TOKENS=768`)
- На каждом шаге вызывается `generate()` 1 раз. Если модель вернула tool-calls — выполняются инструменты и цикл идёт дальше. Если ответа нет и tool-calls нет — добавляется user-подсказка «Верни финальный ответ...» и цикл идёт дальше (тоже ещё одна генерация на следующем шаге).
- Итог: **до 8 генераций на 1 agent-run** (worst case). Реально может быть меньше (ранний `<answer>` или fallback при повторном tool-call).

Worst-case по числу генераций (верхняя граница): **170 × 8 = 1,360 генераций**.
Worst-case по новым токенам (верхняя граница, не считая prompt/prefill): **1,360 × 768 = 1,044,480 generated tokens**.

## Оценка времени (ОЦЕНКА, не измерение)

Допущения (явно):
- Kaggle GPU = T4/P100-класс (типичный для GPU kernel), 4B модель в 4-bit NF4.
- Скорость генерации (decode) для 4B 4-bit: ~20–40 tok/s (допущение).
- Prefill/overhead на шаг (prompt + tool results): ~2–10 с (допущение, зависит от длины контекста).
- Среднее число шагов на кейс: 3–4; worst case: 8.
- Модель загружается 1 раз на весь прогон (подтверждено кодом). Плюс 3–10 мин на pip install и загрузку модели (допущение).

Расчёт (грубый):

| Сценарий | Допущение по шагам/кейс | Время на генерацию | Время на кейс | Время на 170 кейс-ранов |
|---|---:|---:|---:|---:|
| Оптимистичный | 2 шага | ~20 с | ~40 с | ~6,800 с (≈1.9 ч) |
| Средний (ожидаемый) | 4 шага | ~30 с | ~120 с | ~20,400 с (≈5.7 ч) |
| Пессимистичный | 6 шагов | ~40 с | ~240 с | ~40,800 с (≈11.3 ч) |
| Worst-case верхняя граница | 8 шагов | ~60 с | ~480 с | ~81,600 с (≈22.7 ч) |

Интерпретация:
- **Средний сценарий укладывается в 9 ч GPU лимит** (оценочно).
- **Пессимистичный/ worst-case может не уложиться** в 9 ч.
- Самый дорогой множитель — 5 вариантов × 34 кейса; число шагов до 8 делает хвост рискованным.

Что сокращает риск по времени (факты/следствия из кода):
- модель грузится один раз;
- arm по умолчанию только 1 (`drtulu_lora`);
- ранний `<answer>` прекращает run.

Что увеличить время:
- длинные промпты (кейсы до ~93 KB в bundle, norms.jsonl 6.6 MB доступен как корпус, но в prompt целиком не подаётся; поиск/вставки растут по ходу агента);
- повторные tool-loop итерации до `max_steps=8`;
- холодный старт HF download.

## Интернет / LOCAL ONLY (факт)

`kernel-metadata.json`: `enable_internet: true`.  
`kaggle_eval.py`: по умолчанию ставит pip-пакеты (`transformers/accelerate/bitsandbytes/peft/sentencepiece`).  
`real_generator.py`: загружает модель/токенайзер через `from_pretrained(self.model_id, ...)` (для `allenai/DR-Tulu2-4B` это обычно скачивание с Hugging Face, если модель не примонтирована отдельно).

Факт/ограничение:
- Это **eval-контур Kaggle**, а не продуктовый контур проекта.
- Он **не соответствует продуктовой LOCAL ONLY политике** (есть интернет, pip install, внешний model download). Для продукта это было бы нарушением; для отдельного Kaggle eval это нужно зафиксировать как осознанное ограничение и не переносить в продуктовый runtime.

## Риски совместимости адаптера / отсутствия адаптера

### A) Адаптер не подходит к модели (base mismatch / shape / target modules)

Где проявится:
- `RealGenerator.load()` загружает base модель, затем вызывает `PeftModel.from_pretrained(...)` (`real_generator.py`, стр. 349-356).
- Если PEFT/transformers не сможет совместить адаптер и базу, будет исключение.

Фактическое поведение по коду:
- При ошибке загрузки адаптера `load()` пробросит исключение; `_loaded` уже установлен в `True` (стр. 342) до попытки загрузки адаптера (стр. 345).
- `run_agent()` вызывает `generate()`, а `generate()` вызывает `load()`; исключение ловится в `__call__()` (стр. 599-609) и превращается в `<answer>` с `generator_error`, `needs_review=true`, `gaps=["generator_error"]`.
- Для первого кейса это будет ошибка. Для последующих кейсов повторной загрузки не будет (`_loaded=True`), модель останется базовой без адаптера; генерация может пойти **без LoRA**, но arm всё ещё называется `drtulu_lora`. Это создаёт риск ложного результата (тихий деград в base).

### B) Адаптер отсутствует

Фактическое поведение по коду:
- `kaggle_eval.find_adapter_path()` не найдёт адаптер -> печатает warning: `"LoRA adapter not found; drtulu_lora will run as base."` и ставит `lora_runs_as_base=True` в meta (`kaggle_eval.py`, стр. 142-145, 171).
- `build_real_generators()` если путь не существует, передаёт `adapter_path=None` для lora-генератора (`real_generator.py`, стр. 644-656).
- `RealGenerator.load()` не грузит PEFT и оставляет `_adapter_loaded=False`.

Последствие:
- arm `drtulu_lora` фактически будет работать как base.
- Если в прогоне только arm `drtulu_lora` (как в entry по умолчанию), сравнение base vs lora отсутствует, а результат будет **ошибочно интерпретируем** как LoRA-run.
- Это **портит A/B смысл прогона** (и может выглядеть как «прогон прошёл», хотя это не LoRA).

## Таблица рисков

| Риск | Вероятность | Влияние | Как обнаружить | Что делать |
|---|---|---|---|---|
| Превышение 9 ч GPU лимита (5 вариантов × 34 кейса × до 8 шагов) | Средняя (оценка) | Прогон не завершится, частичные результаты | Следить за временем kernel; смотреть прогресс/логи; оценить по первым кейсам | Запускать сначала 1 вариант (`V15_VARIANTS=baseline`) или 1-2 кейса/arms; сократить `DRTULU_MAX_STEPS`/`DRTULU_MAX_NEW_TOKENS` для smoke; запускать варианты отдельными kernel run |
| Адаптер отсутствует, но arm называется `drtulu_lora` | Средняя при неверной сборке dataset/input | A/B испорчен: LoRA arm фактически base | В логе warning `drtulu_lora will run as base`; в `results.json` meta `lora_runs_as_base=true`, `adapter_path=null` | Fail-fast вручную: не принимать run если `lora_runs_as_base=true`; проверить mount dataset/adapter до запуска; использовать оба arms (`drtulu_base,drtulu_lora`) для контроля |
| Адаптер несовместим с базовой моделью | Низкая/средняя (метаданные совпадают, но runtime не проверен) | Ошибки загрузки/генерации; возможен тихий деград в base после первой ошибки | `generator_error:*` в ответах; traceback на `PeftModel.from_pretrained`; `adapter_loaded`/поведение модели | Перед полным прогоном сделать smoke на 1 кейсе; проверить `adapter_config.base_model_name_or_path` == model_id; при ошибке остановить и не использовать результаты |
| HF/model download или pip install падает из-за сети/версий | Средняя (зависит от Kaggle/HF/PyPI) | Kernel не стартует до eval | Ошибки pip/HTTP в логах; модель не скачалась | Зафиксировать версии; при необходимости заранее собрать dataset/model source; сохранить логи; перезапуск только после фикса причины |
| Недостаток диска в `/kaggle/working` из-за HF cache + deps + outputs | Низкая/средняя (оценка) | Падение на скачивании модели/кэше | Ошибки `No space left on device`; рост cache | Проверить свободное место; чистить cache; не плодить лишние артефакты; при необходимости монтировать модель как Kaggle model source |
| Интернет/pip в eval нарушает продуктовую LOCAL ONLY дисциплину (контурный риск) | Высокая как факт конфигурации | Некорректное использование как «продуктовый» прогон; внешние зависимости | `enable_internet=true`, pip install в коде, HF download | Явно маркировать как **eval-only**; не переносить в продукт; для продуктового контура использовать локальный runtime без интернета |
| Долгие ответы обрезаются по `max_new_tokens=768` | Средняя (зависит от задач) | Усечённые JSON/ответы, хуже метрики | `finish_reason="length"`, `truncated=true` в results_details | Анализировать truncation rate; при необходимости отдельный rerun с большим `DRTULU_MAX_NEW_TOKENS` (но это увеличит время) |

## Что произойдёт при отсутствии adapter (факт по коду)

- `kaggle_eval.py`: adapter не найден -> warning `WARNING: LoRA adapter not found; drtulu_lora will run as base.`; в meta пишется `lora_runs_as_base: true`.
- `build_real_generators()`: для `drtulu_lora` передаст `adapter_path=None` (если файла нет).
- Генератор загрузит только base model; `adapter_loaded=False`.

Итог: прогон технически может завершиться, но **семантически это не LoRA-run**. Для A/B это неприемлемо без явной маркировки и отдельного base arm.

## Что произойдёт при несовместимом adapter (факт по коду)

- Ошибка в `PeftModel.from_pretrained(...)` внутри `RealGenerator.load()`.
- Текущая реализация не делает clean rollback: `_loaded=True` выставляется до загрузки адаптера.
- Ошибка всплывает в генерацию и превращается в `generator_error` fallback на уровне кейса; дальнейшие кейсы могут идти на base без adapter.
- Итог: **частично «успешный» прогон с мусорными результатами**, если не смотреть логи/meta/ошибки.

## Рекомендация перед полным прогоном (минимальный smoke)

1. Запустить 1 вариант, 1 arm, маленький лимит: `V15_VARIANTS=baseline V15_ARMS=drtulu_lora DRTULU_MAX_STEPS=2 DRTULU_MAX_NEW_TOKENS=256` (если поддерживается через env/аргументы обвязки) или временно ограничить число примеров в отдельной копии датасета.
2. Проверить в `results.json/meta`: `adapter_path` не null, `lora_runs_as_base=false`.
3. Проверить в `results_details.jsonl`: нет массовых `generator_error`, есть валидные `finish_reason`, разумное `generated_tokens`.
4. Только после smoke запускать все 5 вариантов.

## Топ-3 риска

1. **Время прогона**: 170 agent-run × до 8 генераций (до ~1.04M новых токенов worst-case) может не уложиться в 9 ч GPU (оценка).
2. **Тихая подмена LoRA -> base** при отсутствии адаптера (`lora_runs_as_base=true`, arm всё ещё `drtulu_lora`) — испортит смысл результата/A-B.
3. **Несовместимый адаптер / ошибка загрузки PEFT** может дать `generator_error` или деград в base после частичной загрузки; без smoke это заметят слишком поздно.

## Примечания по границам проверки

- Kaggle runtime/квоты/фактическая скорость GPU не измерялись здесь; время дано как оценка с допущениями.
- HF размер модели `allenai/DR-Tulu2-4B` не скачивался и не измерялся; проверено только имя модели в конфиге/коде.
- Проверка основана на содержимом `artifacts/kaggle/v15_bundle` и `scripts/kaggle/v15_eval/*`.
