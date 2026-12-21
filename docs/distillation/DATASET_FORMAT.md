# Формат датасета

## Назначение

`DatasetRegistry` (`backend/app/distillation/datasets/registry.py`) хранит датасеты как версионированные манифесты с хэшами, а не как «папка с jsonl». Версия датасета состоит из двух файлов: `<root>/<dataset_id>/<version>.jsonl` и `<root>/<dataset_id>/<version>.manifest.json`.

## Модели

### SplitPolicy

`SplitPolicy` (CdtpModel, frozen): `train=0.8`, `validation=0.1`, `test=0.1`. Валидация: доли неотрицательны, сумма равна 1.0 с допуском `1e-9`.

### DatasetEntry

`DatasetEntry`: `example_id: str`, `task_type: TaskType`, `case_key: str`, `payload_hash: str`, `split: SplitName`. `SplitName` — `TRAIN | VALIDATION | TEST`.

### DatasetManifest

`DatasetManifest`: `dataset_id: Id`, `version: str`, `created_at: datetime`, `split_policy: SplitPolicy`, `entries: list[DatasetEntry]`, `counts: dict[str, int]`, `content_sha256: str`, `parent_version: str | None`, `notes: str = ""`.

## Создание версии

`DatasetRegistry.create(examples, *, dataset_id, version, created_at, case_key_of=None, policy=None, parent_version=None)`:
- запрещает пустой список и перезапись существующей версии;
- принимает только примеры со `status == ExampleStatus.APPROVED`;
- сортирует примеры по `example_id`;
- определяет `case_key`: результат `case_key_of(example, default_key)` или default = `input.case_id` (если непустая строка), иначе `task_id`; пустой `case_key` — ошибка;
- распределяет уникальные case keys по сплитам согласно `SplitPolicy`.

Запись данных: JSONL пишется каноническим JSON (`json.dumps(..., sort_keys=True, ensure_ascii=False, separators=(",", ":"))`), по одной строке на `example.model_dump(mode="json")`. Манифест пишется каноническим JSON. `payload_hash` каждого entry — SHA-256 канонического JSON payload примера. `content_sha256` манифеста — SHA-256 канонического JSON списка entries.

## Сплиты по делам и защита от leakage

`_split_case_keys` распределяет дела целиком: все примеры одного `case_key` получают один `split`. Алгоритм считает доли, округляет вниз, раздаёт остаток по наибольшей дробной части (приоритет TRAIN/VALIDATION/TEST), хвост добавляет в TRAIN. Это предотвращает попадание одного дела/документа в train и test.

`check_leakage(manifest)` возвращает отсортированные `case_key`, у которых в entries встречается больше одного split.

## Проверка целостности и чтение

`verify(dataset_id, version)` загружает манифест и читает JSONL. Для каждой строки валидирует `TrainingExample`, сверяет наличие в манифесте, пересчитывает `payload_hash`, сортирует entries по `example_id`, сравнивает количество и `content_sha256`. Любое расхождение или отсутствие файла даёт `False`.

`load_manifest` читает и валидирует `<version>.manifest.json`. `list_versions` возвращает имена версий по `*.manifest.json` в лексикографическом порядке. `load_split(dataset_id, version, split)` возвращает payload-словари примеров выбранного сплита из JSONL, отфильтрованные по `example_id` из манифеста и отсортированные по `example_id`.

## Команды CLI

`scripts/distillation.py dataset --examples <jsonl> --dataset-id <id> --version <v> --out <dir>` читает JSONL `TrainingExample`, создаёт версию через `DatasetRegistry.create` и печатает манифест. Входной JSONL должен содержать валидные `TrainingExample`.