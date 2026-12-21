# Реестр моделей

## Назначение

`backend/app/distillation/registry/models.py` реализует append-only реестр моделей дистилляции. Он хранит цепочку решений по модели: `STAGING -> ACCEPTED/REJECTED -> ROLLED_BACK`. Исходная запись модели в `models.jsonl` после регистрации не переписывается; каждый переход статуса записывается отдельным событием в `events.jsonl`.

## Модели данных

### ModelStatus

`ModelStatus(StrEnum)`: `STAGING`, `ACCEPTED`, `REJECTED`, `ROLLED_BACK`.

### ModelRecord

`ModelRecord` (CdtpModel): `model_id: Id`, `base_model: str`, `adapter_path: str`, `dataset_id: str`, `dataset_version: str`, `training_config_hash: str`, `evaluation_id: str | None = None`, `status: ModelStatus = STAGING`, `created_at: datetime`, `note: str = ""`.

### ModelEvent

`ModelEvent`: `event_id: str`, `model_id: str`, `from_status: ModelStatus`, `to_status: ModelStatus`, `actor: str`, `reason: str`, `created_at: datetime`.

## Разрешённые переходы

`ALLOWED_MODEL_TRANSITIONS`:
- `STAGING -> {ACCEPTED, REJECTED}`
- `ACCEPTED -> {ROLLED_BACK}`
- `REJECTED -> {}`
- `ROLLED_BACK -> {}`

`can_transition(old, new)` возвращает, допустим ли переход. `ModelRegistry.transition(...)` проверяет существование модели, вычисляет текущий статус по событиям, запрещает недопустимый переход (`ValueError`) и пишет событие в `events.jsonl`. `event_id` формируется как `evt-{model_id}-{len(events)+1}`.

## Поведение реестра

`ModelRegistry(root: Path)` использует файлы `models.jsonl` и `events.jsonl` в `root`, операции защищены `threading.Lock`.
- `register(record)` запрещает повторную регистрацию `model_id`.
- `get(model_id)` возвращает запись с актуальным статусом или `KeyError`.
- `list_by_status(status)` возвращает модели с текущим статусом после применения событий.
- `events(model_id)` возвращает события модели в порядке добавления.
- `_with_current_status_unlocked` применяет события последовательно и возвращает копию записи с актуальным статусом.

## Production и rollback

`production_model()` возвращает единственную ACCEPTED-модель. Если ACCEPTED нет — `None`. Если ACCEPTED больше одной — `ValueError` с перечислением `model_id`: production-состояние неоднозначно, поэтому молчаливый выбор запрещён.

`rollback(model_id, *, actor, reason, now)` вызывает `transition` в `ROLLED_BACK`. Поскольку `ROLLED_BACK` разрешён только из `ACCEPTED`, rollback возможен только для принятой модели; для других статусов transition выдаст `ValueError`.

## CLI

Команда `backend/scripts/distillation.py`:

```powershell
python backend/scripts/distillation.py models --registry <dir> [--status STAGING|ACCEPTED|REJECTED|ROLLED_BACK]
```

Читает реестр, выбирает модели по статусу или по всем статусам, сортирует по `(created_at, model_id)` и печатает JSON-массив записей. Ошибка чтения/валидации приводит к коду 2.