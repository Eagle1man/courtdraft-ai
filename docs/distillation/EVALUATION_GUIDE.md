# Руководство по оценке

## Назначение

Модуль `backend/app/distillation/evaluation/compare.py` сравнивает baseline и student по задачам CDTP. Сравнение возвращает не только знак дельты, но и неопределённость: без интервала улучшение на одном замере может быть шумом.

## Модели данных

- `TaskScore` (CdtpModel): `task_type: TaskType`, `baseline: float`, `student: float`, `delta: float`, `cases: int`.
- `BootstrapInterval` (CdtpModel): `low: float`, `high: float`, `confidence: float`.
- `Comparison` (CdtpModel): `scores: list[TaskScore]`, `intervals: dict[str, BootstrapInterval]`, `seed: int`.

Ключ в `intervals` — `task_type.value`.

## score_examples

`score_examples(examples, *, predictor)` оценивает предсказания по точному совпадению с эталонным output: для каждого `TrainingExample` вызывает `predictor(example)` и добавляет `1.0`, если `predicted == example.output`, иначе `0.0`. Возвращает `list[float]`. Это простая детерминированная метрика совпадения.

## bootstrap_delta

`bootstrap_delta(baseline, student, *, seed=42, samples=1000, confidence=0.95)` строит парный бутстрэп дельты `mean(student) - mean(baseline)`.

Поведение:
- при разной длине выборок — `ValueError`;
- при пустых выборках — `BootstrapInterval(low=0.0, high=0.0, confidence=confidence)`;
- использует `random.Random(seed)` (детерминированный бутстрэп, не криптография);
- на каждом из `samples` сэмплирует индексы с возвратом, считает средние baseline/student и delta;
- сортирует дельты и возвращает процентильный интервал с `alpha=(1-confidence)/2`.

Процентили считает `_percentile` линейной интерполяцией по отсортированному списку.

## compare

`compare(pairs, *, seed=42)` принимает `Mapping[TaskType, tuple[Sequence[float], Sequence[float]]]`, где для каждой задачи переданы оценки baseline и student. Для каждой задачи:
- считает `baseline_mean`, `student_mean` (`statistics.fmean`, пустая выборка -> 0.0);
- `delta = student_mean - baseline_mean`;
- `cases = len(baseline_scores)`;
- создаёт `TaskScore`;
- считает `BootstrapInterval` через `bootstrap_delta(..., seed=seed)`.

Возвращает `Comparison(scores, intervals, seed)`.

## Интерпретация результата

`Comparison.improved_tasks()` возвращает задачи, где `score.delta > 0` **и** `intervals[task_type.value].low > 0`. `Comparison.regressed_tasks()` возвращает задачи, где `score.delta < 0` **и** `interval.high < 0`.

Таким образом, без доверительного интервала результат не считается доказанным улучшением/регрессией. Знак delta сам по себе недостаточен: интервал должен целиком находиться выше или ниже нуля.

## CLI

Команда в `backend/scripts/distillation.py`:

```powershell
python backend/scripts/distillation.py evaluate --baseline <baseline.json> --student <student.json> --out <report.json>
```

Формат входа — JSON-объект `{task_type: [scores]}`. Команда объединяет ключи baseline/student, строит `compare` и сохраняет JSON отчёта (`model_dump_json`). При ошибке печатает сообщение в stderr и возвращает код 2.