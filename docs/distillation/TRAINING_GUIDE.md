# Руководство по обучению

## Назначение

Контур обучения в `backend/app/distillation/training/` отвечает за проверку конфигурации и окружения до запуска. Сам запуск тяжёлого ML-обучения на этой машине не предполагается: preflight честно сообщает блокеры.

## TrainingConfig (ТЗ 7.3)

Файл: `backend/app/distillation/training/config.py`.

- `LoraConfig`: `r=16` (1..256), `alpha=32` (>=1), `dropout=0.05` (0..1).
- `QuantizationConfig`: `load_in_4bit=true`, `quant_type="nf4"|"fp4"`, `double_quant=true`.
- `CheckpointConfig`: `enabled=true`, `save_steps=100` (>=1).
- `TrainingConfig`: `enabled=false`, `method="qlora"` (`sft|lora|qlora`), `base_model=None`, `dataset_id=None`, `output_dir=None`, `epochs=2.0`, `learning_rate=1e-4`, `batch_size=1`, `gradient_accumulation_steps=8`, `max_seq_length=4096`, `lora`, `quantization`, `checkpointing`, `seed=42`.

`validate_for_run(config, *, context_limit)` возвращает список проблем; пустой список означает, что запуск допустим. Проверки:
- `enabled` должен быть true;
- заданы `base_model`, `dataset_id`, `output_dir`;
- `max_seq_length` не превышает `context_limit`;
- для `method="qlora"` требуется `quantization.load_in_4bit=true`;
- `lora.alpha >= lora.r`.

`effective_batch_size(config)` возвращает `batch_size * gradient_accumulation_steps`.

## Preflight окружения

Файл: `backend/app/distillation/training/preflight.py`. `check_environment(min_ram_gb=8.0, min_disk_gb=20.0, min_vram_gb=6.0)` возвращает `PreflightReport`.

Проверки:
- модули `torch`, `transformers`, `peft` — через `importlib.util.find_spec`; при ошибке проверки requirement становится `ok=False`;
- `cuda` и `vram` — через `torch.cuda` только если torch установлен; VRAM читает `total_memory` устройства 0 и сравнивает с `min_vram_gb`;
- `ram` — через WinAPI `GlobalMemoryStatusEx` (os.sysconf недоступен на Windows);
- `disk` — `shutil.disk_usage(os.getcwd())`, сравнивает свободное место с `min_disk_gb`.

Любая внутренняя ошибка отдельной проверки превращается в `Requirement(ok=False, detail=...)`, preflight даёт полный отчёт. `PreflightReport.ok()` истинно, если все requirements ok; `blockers()` возвращает имена невыполненных; `summary()` даёт строку для лога/CLI. `require_environment(...)` бросает `TrainingNotPossible` при блокерах.

## Локальная невозможность обучения

Локальное обучение считается невозможным, пока preflight не проходит. Типовые блокеры для dev-машины: отсутствуют `torch/transformers/peft`, нет CUDA/VRAM, недостаточно диска. Это ожидаемый результат проверки, а не обходной «успех».

## Реальные команды CLI

Из `backend/scripts/distillation.py`:
- `python backend/scripts/distillation.py config-check --config <path> [--context-limit 4096]` — валидирует `TrainingConfig` через `validate_for_run`; проблемы печатаются в stdout, код 2 при ошибке.
- `python backend/scripts/distillation.py preflight` — печатает JSON-отчёт preflight (`requirements`, `ok`, `blockers`); код 2 при блокерах.

## Рабочий путь Kaggle

Рабочий путь обучения — внешняя GPU-среда. В репозитории есть `scripts/kaggle/` с `train_qlora.py`, `train_qlora_7b.py`, `train_lora_hf.py`, `export_lora_gguf_7b.py`, `export_gguf.py`, `README.md` (файл `scripts/kaggle/README.md`). README описывает подготовку SFT-датасета, запуск на Kaggle T4, скачивание LoRA-адаптера, merge/квантование в GGUF и подключение в Ollama. Конкретные команды/ограничения нужно брать из `scripts/kaggle/README.md` и самих скриптов; здесь они не дублируются, чтобы не расходиться с реальным состоянием.