# Эксперименты CDTP

## Контекст

Первые эксперименты платформы дистилляции описаны в ТЗ и отражены в архитектурном аудите (`docs/distillation/ARCHITECTURE_AUDIT.md`, раздел 10, пункт 7: «три эксперимента; без Gold Linking эксперимент C не начинать»). Контракты задач, на которые опираются эксперименты, определены в `backend/app/distillation/tasks.py` через `default_registry()`.

## Три эксперимента из ТЗ

| Эксперимент | TaskType | Стартовый объём | Вход/выход по контракту |
|---|---|---:|---|
| Fact Extraction | `FACT_EXTRACTION` | 500 | Вход: `text`. Выход: `items[]` с `fact_type`, `value`, `source{start,end,quote}`. |
| Case Passport | `CASE_PASSPORT` | 300 | Вход: `text`. Выход: объект с `fields`/схема паспорта дела по TaskSpec. |
| Event Linking | `EVENT_LINKING` | 500 | Вход: `mention_a`, `mention_b`. Выход: `decision`, `reason`, `identity_keys`; decision из `LINK_CONFIRMED/LINK_SEPARATE/LINK_REQUIRES_REVIEW/LINK_UNRESOLVED`. |

Стартовые объёмы 500/300/500 — план ТЗ, указанный в задании. В коде репозитория нет отдельного реализованного пайплайна запуска этих трёх экспериментов end-to-end.

## Честный статус

Эксперименты **не проведены**.

Фактические причины:

1. **Нет Gold-набора для этих CDTP-задач.** В `tasks.py` определены схемы и required input fields, в `datasets/registry.py` есть механизм версионирования одобренных примеров, но в репозитории не зафиксирован подготовленный/утверждённый gold-датасет для Fact Extraction, Case Passport и Event Linking с целевыми объёмами 500/300/500.
2. **Нет обученной student-модели для сравнения.** Локальный контур обучения ограничен preflight/config: `training/preflight.py` проверяет torch/transformers/peft/CUDA/VRAM/RAM/disk, `training/config.py` валидирует TrainingConfig. На машине без ML-зависимостей и GPU preflight блокирует запуск. В `app/distillation` нет собственного Training Engine; рабочий путь — внешние Kaggle-скрипты (`scripts/kaggle/`).
3. **Нет фактического baseline/student прогона.** `evaluation/compare.py` умеет считать `TaskScore`, `bootstrap_delta`, `compare`, `improved_tasks/regressed_tasks`, а CLI `scripts/distillation.py evaluate` принимает JSON с оценками. Однако без gold, датасета и обученной модели входные score-файлы для этих экспериментов не сформированы.

## Условия честного запуска

Для каждого эксперимента нужен воспроизводимый контур:

- сформировать задачи через `TaskRegistry.build_task` и собрать примеры;
- прогнать Data Factory: `SchemaValidator`, `GroundingValidator`, `AmountPreservationValidator`, дедуп `find_duplicates`, вердикт `FactoryPipeline.process/approve`;
- создать версию датасета через `DatasetRegistry.create`, проверить `verify` и `check_leakage`;
- проверить окружение `python backend/scripts/distillation.py preflight`; при блокерах обучение локально не запускать;
- обучить модель во внешней GPU-среде по пути `scripts/kaggle/README.md`, зарегистрировать результат в `ModelRegistry`;
- сравнить baseline и student через `python backend/scripts/distillation.py evaluate --baseline ... --student ... --out ...`; улучшение считать доказанным только при `improved_tasks`, где delta > 0 и весь bootstrap-интервал выше нуля.

## Наблюдаемые ограничения среды

`docs/distillation/ARCHITECTURE_AUDIT.md` фиксирует: на машине разработки нет `torch` (`ModuleNotFoundError`), свободно ~28 МБ на D:, `nvidia-smi` отсутствует; Kaggle-скрипты есть в `scripts/kaggle/`. Эти факты согласуются с назначением preflight: он должен возвращать блокеры, а не падать.