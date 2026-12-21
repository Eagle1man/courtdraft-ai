# Эксплуатация CDTP

## Проверки кода

Команды из `AGENTS.md` (backend):

```powershell
cd backend
.venv\Scripts\python.exe -m pytest
.venv\Scripts\ruff.exe check app tests
.venv\Scripts\mypy.exe app
```

Фокус на CDTP (зафиксировано в `docs/distillation/IMPLEMENTATION_REPORT.md`):

```powershell
cd backend
.venv\Scripts\python.exe -m pytest tests -k distillation
.venv\Scripts\ruff.exe check app/distillation tests
.venv\Scripts\mypy.exe app/distillation
```

## CLI distillation.py

Скрипт: `backend/scripts/distillation.py`. Парсер: `build_parser()`; запуск `main()`. Ошибки/невалидный ввод возвращают код `2`, успех — `0`.

| Команда | Аргументы | Поведение |
|---|---|---|
| `config-check` | `--config <path>` (обяз.), `--context-limit <int>` (default `4096`) | Загружает JSON, валидирует `TrainingConfig`, вызывает `validate_for_run`. При проблемах печатает их и возвращает `2`, иначе печатает `OK`. |
| `preflight` | нет | Вызывает `check_environment()`, печатает JSON (`model_dump`, плюс `ok`, `blockers`). Если не ok — код `2`. |
| `make-task` | `--type`, `--task-id`, `--difficulty` (default `MEDIUM`), `--source-mode` (default `SYNTHETIC`), `--input <json>` | Парсит enum/JSON, строит `TaskRecord` через `default_registry().build_task`, печатает JSON. |
| `dataset` | `--examples <jsonl>`, `--dataset-id`, `--version`, `--out <dir>` | Читает `TrainingExample` из JSONL, создаёт версию через `DatasetRegistry.create`, печатает manifest JSON. |
| `evaluate` | `--baseline <json>`, `--student <json>`, `--out <path>` | Загружает score-map `{task_type: [scores]}`, строит пары, вызывает `compare`, пишет и печатает отчёт. |
| `models` | `--registry <dir>` (обяз.), `--status <status>` (опц.) | Читает `ModelRegistry`, выводит модели выбранного статуса или всех статусов, сортирует по `created_at, model_id`. |

## Включение платформы

`DistillationSettings.enabled` по умолчанию `False` (`backend/app/distillation/config.py`). В `app/distillation` и CLI нет обработчика, который при `enabled=True` автоматически запускает обучение или отправку в teacher API. Реальный Teacher API и Training Engine не реализованы (`IMPLEMENTATION_REPORT.md`, разделы «Что не реализовано»).

## Расположение данных

Пути root/out/registry передаются явно вызывающим кодом или CLI.

- **Approvals**: `ApprovalStore(root)` -> `root/approvals.jsonl` (`approval.py`, `APPROVALS_FILE`). Append-only, дубликаты `approval_id` запрещены.
- **Datasets**: `DatasetRegistry(root)` -> `root/<dataset_id>/<version>.manifest.json` и `root/<dataset_id>/<version>.jsonl` (`datasets/registry.py`). `create` принимает только `APPROVED` примеры.
- **Models**: `ModelRegistry(root)` -> `root/models.jsonl`, `root/events.jsonl` (`registry/models.py`). Статус вычисляется по событиям; `production_model()` требует не более одной `ACCEPTED`.

## Ограничения оборудования

Из `ARCHITECTURE_AUDIT.md` и `IMPLEMENTATION_REPORT.md`: `torch`, `transformers`, `peft`, `trl`, `bitsandbytes` не установлены; `nvidia-smi` в PATH отсутствует; RAM ~7.8 ГБ; на `D:` свободно ~28 МБ, при этом `D:\courtdraft-datasets` ~10.9 ГБ. Локальное обучение на этой машине невозможно; preflight должен сообщать блокеры.

## Не реализовано / ограничения эксплуатации

- Запуск обучения (Training Engine) и Kaggle-обёртка в коде `app/distillation` не реализованы; есть только config/preflight.
- Teacher API не реализован; доступные учителя — `MockTeacher` и `LocalTeacher` поверх `app.llm`.
- Нет API/UI/полного CLI цикла дистилляции (approval/export/train orchestration не покрыты командами).
- `DatasetRegistry.create` откажет на пустом списке, на не-`APPROVED` примере или при существующей версии.
- Независимый Gold-набор и результаты экспериментов PHASE 7 отсутствуют.