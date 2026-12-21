# Среда обучения

## Пакеты

Проверки выполнены по одному разу командами `python -c ...` (Python 3.14.3, PATH).

| Пакет | Результат | Детали |
|---|---|---|
| `torch` | не установлен | `ModuleNotFoundError: No module named 'torch'` |
| `transformers` | не установлен | `ModuleNotFoundError: No module named 'transformers'` |
| `peft` | не установлен | `ModuleNotFoundError: No module named 'peft'` |
| `trl` | не установлен | `ModuleNotFoundError: No module named 'trl'` |
| `bitsandbytes` | не установлен | `ModuleNotFoundError: No module named 'bitsandbytes'` |

Вывод по пакетам: ни один из пакетов ML-обучения из проверяемого набора не установлен в текущем Python-окружении.

## GPU и VRAM

Проверка `nvidia-smi`:

```text
nvidia-smi : имя "nvidia-smi" не распознано как имя командлета, функции, файла сценария или выполняемой программы.
CategoryInfo: ObjectNotFound: (nvidia-smi:String) [], CommandNotFoundException
Exit code: 1
```

Факты:

- `nvidia-smi` недоступен в PATH.
- Имя GPU, объём VRAM, версия CUDA драйвера/утилиты через `nvidia-smi` не получены.
- Наличие/отсутствие физического NVIDIA GPU этой проверкой не подтверждается; подтверждено только отсутствие доступного `nvidia-smi`.

## RAM и диск

### RAM

`Get-CimInstance Win32_ComputerSystem | Select-Object TotalPhysicalMemory`:

- `TotalPhysicalMemory = 8415657984` байт (~7.84 ГБ).

`Get-CimInstance Win32_PhysicalMemory | Select-Object Capacity,Speed,Manufacturer`:

| Capacity (bytes) | Speed (MT/s) | Manufacturer |
|---:|---:|---|
| 4294967296 | 2667 | SK Hynix |
| 4294967296 | 2667 | SK Hynix |

Итого: 2 планки по 4 ГБ, 8 ГБ физической RAM.

### Диск D:

`Get-PSDrive D`:

- `Used = 110417088512` байт (~102.83 ГБ)
- `Free = 28368896` байт (~0.026 ГБ)

Факт: на диске D: практически нет свободного места (~27 МБ свободно). Это критично для установки ML-пакетов, скачивания базовых моделей, датасетов, чекпоинтов и адаптеров.

## Детекция в проекте

### `backend/app/models/hardware.py`

Файл существует (`backend/app/models/hardware.py`, 109 строк). Он **не детектит железо** и **не относится к обучению/LoRA**. Содержит:

- `HardwareProfile` (dataclass): `ram_gb`, `cpu_cores`, `disk_free_gb`, `gpu_name`, `vram_gb`, `has_internet`.
- `Recommendation` и функцию `recommend(profile)`.
- Логику рекомендации **моделей инференса Ollama** (`qwen2.5:1.5b/7b/14b/32b`, `auto:deepseek-flash`) по RAM/VRAM/диску/интернету.
- Примечания — ориентиры по времени генерации, без обещаний.

Использование: модель данных/правила рекомендаций; фактическое определение железа делается вне этого файла.

### `scripts/hardware_profile.py`

Скрипт читает железо и печатает рекомендацию:

- RAM: `GlobalMemoryStatusEx` на Windows / `sysconf` на Unix.
- GPU/VRAM: `nvidia-smi --query-gpu=name,memory.total --format=csv,noheader,nounits`.
- Диск: `shutil.disk_usage(ROOT).free`.
- Интернет: TCP-подключение к `api.zveno.ai:443`.
- Импортирует `HardwareProfile`, `recommend` из `app.models.hardware`.

Назначение — выбор модели для инференса/установки, не preflight обучения.

### `backend/app/llm/preflight.py`

Проверка готовности REAL/Ollama перед прогоном:

- `gpu_memory_gb()` читает `nvidia-smi --query-gpu=memory.total,memory.free`.
- `system_memory_gb()` читает RAM через `GlobalMemoryStatusEx`/`sysconf`.
- `run_preflight()` проверяет provider, доступность Ollama, наличие модели в реестре, помещается ли модель в VRAM/RAM (с запасом `MEMORY_HEADROOM = 1.2`), опционально делает пробный запрос.
- Используется как preflight инференса/готовности Ollama, не как preflight обучения LoRA/QLoRA.

### `backend/app/services/health_service.py`

`_gpu_component()`:

- В `APP_ENV=development` возвращает `NOT_REQUIRED` с детализацией "режим разработки, GPU не требуется".
- Вне development возвращает `OK` с деталем "ожидается на RTX 3050" (без фактической проверки GPU).

### Другие связанные файлы

- `backend/tests/test_hardware.py` — тесты (существование подтверждено `git ls-files`).
- `installer/scripts/detect-hardware.ps1` — скрипт установщика (существование подтверждено `git ls-files`).

## Зависимости проекта

`backend/pyproject.toml` (`name = "courtdraft-backend"`, `requires-python = ">=3.12"`):

- В `dependencies` **нет** `torch`, `transformers`, `peft`, `trl`, `bitsandbytes`, `unsloth`, `accelerate`, `datasets` (для обучения).
- В `dev` optional-dependencies **нет** ML training пакетов (`pytest`, `pytest-asyncio`, `pytest-cov`, `ruff`, `mypy`).
- Присутствуют runtime/web/db/doc/OCR зависимости: FastAPI, SQLAlchemy, asyncpg/aiosqlite, qdrant-client, langgraph, httpx, pypdf/python-docx, pymupdf/pillow/pytesseract, liteparse и др.
- `safetensors` в зависимостях pyproject не найдено (поиск по файлу).

Вывод: текущий backend-проект не декларирует зависимости для обучения LoRA/QLoRA.

## Существующий код обучения

### В backend/app

Прямого кода обучения/файнтюна/запуска тренировки в `backend/app` не найдено. По grep по `train|finetune|lora|peft|qlora|adapter|safetensors` в `backend/app` встречаются в основном:

- `app/harnesses/registry.py` — профиль `vikhr7b_lora` с `adapter_id="UNRESOLVED_LORA_ADAPTER"`, `blocked_reason="lora_adapter_repo_and_revision_not_provided"`, метаданные `requires_adapter`; это реестр/маршрутизация адаптеров, не обучение.
- `app/harnesses/run_manifest.py` — упоминание `peft` в сборе зависимостей/манифеста.
- `app/harnesses/router.py`, `runtime.py`, `structured_output.py` — "adapter" в смысле model adapter/интеграционный адаптер.
- `app/services/legal_sources.py`, `app/verification/*` — "adapter" как адаптер источника правовых данных.
- `app/ingestion/injection_guard.py` — использует `transformers` `AutoTokenizer`/`AutoModelForSequenceClassification` (инференс/классификация), не обучение.

### В scripts/ (вне backend/app)

Есть скрипты, связанные с подготовкой данных/обучением/экспортом, но они выглядят как отдельные/экспериментальные утилиты, не интегрированный training pipeline backend:

- `scripts/finetune_injection_guard.py` — скрипт файнтюна guard (по имени/описанию в grep).
- `scripts/build_lora_dataset.py`, `scripts/build_corpus_index.py` — подготовка данных LoRA/corpus.
- `scripts/kaggle/train_qlora.py`, `train_qlora_7b.py`, `train_lora_hf.py` — обучение QLoRA/LoRA на Kaggle (unsloth/transformers+peft+bitsandbytes).
- `scripts/kaggle/export_gguf.py`, `export_lora_gguf_7b.py` — экспорт/слияние адаптера в GGUF.
- `scripts/eval_draft.py`, `eval_deepseek_quality.py`, `analyze_ab50_artifacts.py`, `reverify_artifacts.py` — eval/анализ, используют `data/lora/*`.

Важно: наличие скриптов в `scripts/kaggle` указывает на внешний/облачный сценарий обучения (Kaggle), а не на подтверждённую готовность локальной среды обучения.

## Вывод о реалистичных конфигурациях

Факты, ограничивающие локальное обучение на этой машине:

1. **ML-пакеты обучения отсутствуют**: torch/transformers/peft/trl/bitsandbytes не установлены.
2. **GPU для CUDA-обучения не подтверждён**: `nvidia-smi` отсутствует; VRAM/CUDA версия не определены.
3. **RAM ограничена**: 8 ГБ физической RAM (2×4 ГБ).
4. **Диск D: почти заполнен**: ~0.026 ГБ свободно — недостаточно даже для установки зависимостей/кэша моделей.
5. **Проект не декларирует training dependencies** в `backend/pyproject.toml`.
6. **В backend нет реализованного training pipeline**; есть только отдельные скрипты (в т.ч. Kaggle) и упоминания LoRA adapter в harness registry.

Оценка реалистичности (только по фактам):

| Конфигурация | Реалистичность сейчас | Почему |
|---|---|---|
| QLoRA 7B локально | **Нереалистично** | Нет ML-пакетов, нет подтверждённого CUDA GPU/VRAM, 8 ГБ RAM мало для комфортной работы, диск почти полон. |
| QLoRA 3B локально | **Нереалистично в текущем состоянии** | Те же блокеры среды: пакеты не установлены, диск заполнен, GPU не подтверждён; 8 ГБ RAM оставляет малый запас. |
| QLoRA 1.5B локально (GPU) | **Не подтверждено/вероятно нереалистично сейчас** | Нет torch/bitsandbytes/peft/transformers, нет подтверждённого NVIDIA GPU, диск почти полон. |
| QLoRA/LoRA 1.5B локально (CPU-only) | **Технически не подтверждено, практически нереалистично сейчас** | Пакеты отсутствуют, 8 ГБ RAM и ~27 МБ свободного диска делают установку и запуск крайне маловероятными; bitsandbytes обычно требует CUDA. |
| Обучение на внешней GPU-среде (Kaggle/другая машина) с текущими скриптами | **Возможно как направление, но не проверено здесь** | В репозитории есть Kaggle-скрипты (`scripts/kaggle/*`), но локальная среда не готова и запуск не выполнялся. |

Минимально необходимые условия для повторной оценки (фактический чеклист, не выполнение сейчас): свободное место на диске, подтверждённый GPU/VRAM или осознанный CPU-only план, установленный Python env с torch/transformers/peft/trl/(bitsandbytes для CUDA QLoRA), отдельный preflight обучения.

## НЕ ПРОВЕРЕНО

- Наличие физического NVIDIA/AMD GPU в системе (проверялся только `nvidia-smi`, его нет в PATH).
- Версия CUDA драйвера/Toolkit, объём VRAM, модель GPU.
- Свободное место на других дисках, кроме D:.
- Наличие CUDA/ROCm/DirectML PyTorch сборок в других Python-окружениях/venv проекта.
- Возможность установки зависимостей (нет места на D:, установка не выполнялась по правилам).
- Реальная работоспособность скриптов `scripts/kaggle/*` и `scripts/finetune_injection_guard.py`.
- Достаточность RAM/VRAM для конкретных моделей на практике (обучение не запускалось).
- Содержимое `installer/scripts/detect-hardware.ps1` и `backend/tests/test_hardware.py` (файлы существуют, но не анализировались детально).
- Версии CUDA-compatible torch/bitsandbytes, совместимые с данной машиной.
