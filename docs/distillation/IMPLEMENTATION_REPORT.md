# CDTP — отчёт о реализации (промежуточный)

Дата: 2026-12-01. Отчёт по разделу 20 ТЗ. Показывает состояние после
PHASE 0–3; не заявляет о готовности платформы.

## 1. Что обнаружено в существующей архитектуре

Полностью — в `docs/distillation/ARCHITECTURE_AUDIT.md`. Кратко:

- LLM-слой есть: `app/llm/` (mock, ollama, openai-compatible) с фабрикой.
- Синтетика и SFT уже делаются: `scripts/dataset/*`, `scripts/gen_criminal_corpus.py`.
- Обучение уже идёт на Kaggle: `scripts/kaggle/train_qlora*.py`, экспорт в GGUF.
- Оценка есть: `app/gold/*`, `scripts/relevance/*`, приёмки A25/C25.
- FAV-слой (факты, события, линковка, EIR-гейт) реализован ранее в этой сессии.
- Нет: Teacher Orchestrator, Data Factory, Dataset Registry, Model Registry.

## 2. Что реализовано

| PHASE | Состояние |
|---|---|
| 0 — аудит | готово |
| 1 — ядро | готово: конфиг (выключен), Task Registry, TeacherProvider, MockTeacher, схемы |
| 2 — оркестратор | готово: политика до вызова, повторы с backoff, лимит параллелизма, бюджет, аудит-строки, LocalTeacher поверх `app.llm` |
| 3 — Data Factory | готово: Schema/Grounding/Amounts валидаторы, дедуп (exact + near), конвейер статусов |
| 4 — Dataset Registry | готово: версии, manifest, сплиты по делам, leakage |
| 5 — Evaluation Harness | готово: bootstrap, improved/regressed, markdown-отчёт |
| 6 — Training Engine | частично: preflight и конфиг; запуск — Kaggle, локально запрещён |
| 7 — эксперименты | **не проведены**: нет Gold-набора и обученной модели |
| 8 — Model Registry | готово: переходы, rollback, production-модель |
| 9 — интеграция | готово: `/api/distillation`, CLI из 6 команд |
| 10 — документация | готово: 11 документов |

## 3. Созданные файлы

```
backend/app/distillation/__init__.py
backend/app/distillation/schema.py
backend/app/distillation/config.py
backend/app/distillation/policy.py
backend/app/distillation/tasks.py
backend/app/distillation/teacher/base.py
backend/app/distillation/teacher/mock.py
backend/app/distillation/teacher/local.py
backend/app/distillation/teacher/orchestrator.py
backend/app/distillation/factory/base.py
backend/app/distillation/factory/validators.py
backend/app/distillation/factory/dedup.py
backend/app/distillation/factory/pipeline.py
backend/tests/test_distillation_*.py         (9 файлов)
docs/distillation/ARCHITECTURE_AUDIT.md
docs/distillation/audit/*.md                 (6 отчётов)
docs/distillation/IMPLEMENTATION_REPORT.md
```

## 4. Изменённые файлы

Нет. PHASE 1–3 не потребовали правок существующего кода: только новые
модули. Это следствие аудита — переиспользование `app.llm` и `app.fav`
вместо второй реализации.

## 5. Зависимости

Не добавлены. Пакет работает на pydantic + stdlib. torch/transformers в
зависимости **не вносились** осознанно: на этой машине их нет, а объявлять
зависимость, которую нельзя установить, — хуже, чем её отсутствие.

## 6. Тесты

`python -m pytest tests -k distillation` — **242 passed**.
Полный набор проекта — 2460 passed, 9 skipped.
`ruff check app tests scripts` — чисто, кроме одного pre-existing замечания.
`mypy app/distillation` — чисто.
Сквозной тест `test_distillation_end_to_end.py` проходит путь
упоминание → задача → ответ учителя → валидаторы → датасет → отчёт.

## 7. Результаты

- Не-синтетическая задача не доходит до учителя: `assert_sendable` падает
  до вызова провайдера, а не после.
- `as_anonymized_copy` требует явного подтверждения обезличивания и без
  него бросает `DataPolicyViolation` — перемаркировка реальных данных
  как SYNTHETIC технически невозможна.
- Статус `APPROVED` выставляется только `FactoryPipeline.approve` и только
  при отсутствии ERROR; ручного «одобрить» в API нет.
- Дубликаты не удаляются, а группируются: решение остаётся за конвейером.

## 8. Что не реализовано

- API-учитель отдельным классом не делался намеренно: это `LocalTeacher`
  поверх провайдера из `app.llm`, который сам запрещает облако без флага.
  Сборка — `build_teacher(settings)`; по умолчанию MockTeacher.
- Запуск обучения на Kaggle автоматически: готовится пакет (`training/kaggle.py`),
  но push и обучение выполняет человек.
- UI дистилляции (TZ 12) — не начат.
- Три эксперимента PHASE 7 — не проведены: нет Gold-набора.
- Active learning (TZ 9.3) — не реализован.

## 9. Ограничения оборудования

- `torch`, `transformers`, `peft`, `trl`, `bitsandbytes` не установлены.
- `nvidia-smi` в PATH отсутствует; наличие RTX 3050 с этой машины не
  подтверждается.
- RAM ≈ 7.8 ГБ; на `D:` свободно ≈ 28 МБ (там же 10.9 ГБ датасетов).
- Вывод: локальное обучение на этой машине невозможно. Рабочий путь —
  Kaggle (уже используется), локально — только инференс и подготовка данных.

## 10. Как запустить Teacher (сейчас)

```python
from app.distillation import MockTeacher, TeacherOrchestrator, DEFAULT_SETTINGS

orchestrator = TeacherOrchestrator(
    MockTeacher(), settings=DEFAULT_SETTINGS, policy=DEFAULT_SETTINGS.policy
)
```

Реальный API-учитель не подключён: требуется решение владельца по
облачной политике (см. риск ниже).

## 11–15. Датасет, обучение, оценка, регистрация, откат

Не реализованы. Команды появятся вместе с PHASE 4–8.

## 16. API-запросы и расходы

Ноль. Все тесты на MockTeacher.

## 17. Результаты на независимом Gold

Нет. Gold-набора, подтверждённого юристом, в проекте нет. Метрики на
silver-пуле не заменяют независимую выборку.

---

## Риск, требующий решения владельца

ТЗ (раздел 3) допускает Teacher API с данными в режимах SYNTHETIC/PUBLIC/
APPROVED_ANONYMIZED. `AGENTS.md` п.44 запрещает обращение к облачным LLM
и embedding API. Пока решение не принято, в коде:

- `mode = SYNTHETIC` по умолчанию;
- `allow_real_case_data` жёстко запрещён в `assert_sendable`;
- API-учитель не реализован.

Варианты: (а) Teacher только локальный, (б) явное исключение с approval
для SYNTHETIC/PUBLIC, (в) отдельный контур с ручным разрешением на каждый
батч. Выбор — за владельцем юридического риска.
