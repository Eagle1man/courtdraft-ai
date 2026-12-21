# Архитектура CDTP

## Назначение и границы

Пакет `backend/app/distillation` — платформа дистилляции CDTP. `__init__.py` объявляет, что пакет не импортирует тяжёлые зависимости и должен импортироваться на машине без torch и без сети. Текущая реализация покрывает контракты, политику, учителя-обёртки, фабрику проверок, реестр датасетов/моделей, сравнение и preflight/config обучения; запуск реального обучения не реализован (см. `docs/distillation/IMPLEMENTATION_REPORT.md`).

## Компоненты

- **Schema** (`schema.py`): `CdtpModel` (`extra="forbid", frozen=True`), `TASK_CONTRACT_VERSION="cdtp-task-1.0"`. Модели: `TaskRecord`, `TeacherRequest`, `TeacherResponse`, `TrainingExample`. Enum: `SourceMode`, `TaskType` (10 типов), `Difficulty`, `ExampleStatus`. `TaskRecord.is_sendable_to_teacher()` возвращает `True` только для `SYNTHETIC`. `TrainingExample.is_trainable()` требует `APPROVED`, непустой `validators_passed` и grounding или `SYNTHETIC`.
- **Config** (`config.py`): `TeacherDataPolicy` (`mode=SYNTHETIC`, флаги public/anonymized/real, `require_explicit_approval=True`, `can_send(...)`) и `DistillationSettings` (`enabled=False`, `teacher_provider="mock"`, `max_parallel`, `budget_tokens`, `seed`, `policy`). `DEFAULT_SETTINGS` — значения по умолчанию.
- **Tasks** (`tasks.py`): `TaskSpec` и `TaskRegistry` (регистрация без дублей, `get/has/all_types/build_task`). `build_task` проверяет обязательные поля input и создаёт `TaskRecord` со статусом `CREATED`. `default_registry()` регистрирует 10 типов задач и JSON Schema output; для `FACT_EXTRACTION` и `EVENT_LINKING` заданы специализированные схемы.
- **Teacher** (`teacher/`): `TeacherProvider` Protocol (`base.py`: `generate`, `health`, `TeacherError`). `MockTeacher` (`mock.py`) детерминирован, без сети, считает токены по длине или `tokens_per_call`, помечает non-synthetic ответ `policy_note` при отсутствии `teacher_approved`. `LocalTeacher` (`local.py`) оборачивает `app.llm.base.LLMProvider`, строит `LLMRequest`/`LLMMessage`, парсит JSON dict из ответа, при ошибке провайдера бросает `TeacherError`. `TeacherOrchestrator` (`orchestrator.py`) проверяет `assert_sendable`, approval-гейт, бюджет, ретраи с backoff, параллелизм через `Semaphore/TaskGroup`, ведёт audit и учёт токенов.
- **Factory** (`factory/`): `Validator` Protocol, `ValidationResult.passed` вычисляется по отсутствию `ERROR` (`base.py`). `SchemaValidator`, `GroundingValidator`, `AmountPreservationValidator` (`validators.py`) — детерминированные проверки структуры, grounding-спана и сохранения сумм. `dedup.py` — `example_fingerprint` (SHA-256 канонического JSON), `token_signature/jaccard/find_duplicates` (EXACT/NEAR). `FactoryPipeline` (`pipeline.py`) последовательно запускает валидаторы; `approve` — единственный легитимный путь получить `APPROVED`.
- **Datasets** (`datasets/registry.py`): `DatasetRegistry.create` принимает только `APPROVED` примеры, сортирует по `example_id`, делит по `case_key` (`_split_case_keys`), пишет `{version}.jsonl` и `{version}.manifest.json`, считает `content_sha256`. Есть `list_versions`, `load_manifest`, `verify`, `check_leakage`, `load_split`.
- **Schema-валидация ответа** (`schema.py`): `TeacherResponse` валидирует, что пустой `raw_text` без `parsed` должен иметь `error`. `TrainingExample.grounding` использует `TextSpan` из `app.fav.schema`.
- **Evaluation** (`evaluation/compare.py`): `score_examples` считает точное совпадение `predicted == example.output`; `bootstrap_delta` — парный бутстрэп с детерминированным seed; `compare` возвращает `Comparison` с `improved_tasks/regressed_tasks`.
- **Registry** (`registry/models.py`): `ModelRegistry` — append-only `models.jsonl`/`events.jsonl`, `register/get/list_by_status/transition/events/production_model/rollback`. Переходы ограничены `ALLOWED_MODEL_TRANSITIONS`.
- **Training** (`training/`): `TrainingConfig` + `validate_for_run` проверяют поля, context limit, qlora/4bit и `lora.alpha >= r` (`config.py`). `check_environment/require_environment` возвращают `PreflightReport` или бросают `TrainingNotPossible`; тяжёлые ML-зависимости проверяются через `find_spec`/локальные импорты (`preflight.py`).

## Поток данных

1. `TaskRegistry.build_task` создаёт `TaskRecord`.
2. `TeacherOrchestrator` проверяет политику/approval, вызывает `TeacherProvider.generate`, возвращает `TeacherResponse`.
3. Пример обучения собирается как `TrainingExample` (отдельного CLI/конвейера сборки в скрипте нет).
4. `FactoryPipeline.process/approve` валидирует и одобряет пример.
5. `DatasetRegistry.create` версионирует `APPROVED` примеры; `compare` оценивает baseline/student; `ModelRegistry` фиксирует статус модели.

## Переиспользование существующего проекта

- `app.llm.base.LLMProvider`, `LLMRequest`, `LLMMessage` используются `LocalTeacher` (`teacher/local.py`); второй фабрики LLM-провайдеров нет.
- `app.fav.schema.TextSpan` используется как `grounding` в `schema.py` и проверяется `GroundingValidator`.
- `scripts/kaggle/*` упомянуты в `ARCHITECTURE_AUDIT.md` как существующий путь обучения/экспорта; прямой обёртки запуска Kaggle в `app/distillation` нет, есть только `training/config.py` и `training/preflight.py`.

## Точки интеграции

- CLI-обвязка: `backend/scripts/distillation.py` (команды `config-check`, `preflight`, `make-task`, `dataset`, `evaluate`, `models`).
- Хранилища файлового уровня: approvals JSONL, dataset manifest/jsonl, model registry jsonl — пути задаются вызывающим кодом.
- `TeacherOrchestrator.build_orchestrator` (`teacher/orchestrator.py`) может создать оркестратор с `ApprovalStore` и постоянным `AUTO-ALL` через `load_or_create_auto`; гейт approval при этом остаётся активным.
- `FactoryPipeline.process_many` сохраняет порядок примеров; `ExampleReport` содержит `status`, `results` и `blocked_by`.
- Не реализовано: API/роуты дистилляции, автоматический training runner, интеграция в основной pipeline приложения.