# PHASE 0 — Аудит архитектуры под CDTP

Дата: 2026-12-01. Основание: TASK.md v1.0 (CDTP), разделы 1.2 и 15.
Метод: инвентаризация кода шестью параллельными аудитами + выборочная
проверка фактов главным агентом. Всё, что не проверено лично, помечено.

---

## 0. Главный вывод

Платформу **не нужно строить с нуля**. В проекте уже есть три четверти
инфраструктуры, только она разрознена и не называется «дистилляцией»:

| Что требуется по ТЗ | Что уже есть | Готовность |
|---|---|---|
| Провайдеры LLM, Ollama, OpenAI-compatible | `app/llm/{base,mock,ollama_provider,openai_provider}.py`, фабрика `build_llm_provider` | высокая |
| Синтетические данные | `backend/scripts/gen_criminal_corpus.py`, `scripts/dataset/*` | средняя |
| SFT-датасет | `scripts/dataset/build_sft.py`, 1 413 пар на D:\courtdraft-datasets | высокая |
| Обучение LoRA/QLoRA | `scripts/kaggle/train_qlora.py`, `train_qlora_7b.py`, `train_lora_hf.py` | высокая, но **вне этой машины** |
| Экспорт адаптера в Ollama | `scripts/kaggle/export_lora_gguf_7b.py`, `export_gguf.py` | высокая |
| Оценка качества | `app/gold/*`, `scripts/relevance/*`, приёмки A25/C25 | высокая |
| Event Linking контракты | `app/fav/*` (сделан в этой сессии) | высокая |
| Реестр датасетов и моделей | — | **нет** |
| Data Factory как конвейер | — | **нет** |
| Teacher Orchestrator | — | **нет** |

Ключевое: **обучение уже идёт на Kaggle**, а не локально. TASK.md этого не
учитывает и предлагает строить Training Engine на месте. Это надо решать
осознанно, а не по умолчанию.

---

## 1. Текущая архитектура LLM

```
app/llm/base.py            LLMProvider (Protocol): generate / generate_json / health
app/llm/mock.py            MockLLMProvider — детерминированный
app/llm/ollama_provider.py OllamaProvider — httpx /api/chat, stream=False
app/llm/openai_provider.py OpenAIProvider — /chat/completions, retry, бюджет в памяти
app/llm/__init__.py        build_llm_provider / get_llm_provider
app/llm/preflight.py       проверка Ollama, RAM, VRAM через nvidia-smi
app/llm/model_router.py    выбор модели (дублирует имя с app/model_routing)
app/passport_ai/llmclient.py  отдельный контракт LLMClient (HostAdapter/OpenAICompat/Fake)
```

Факты:
- По умолчанию `LLM_PROVIDER=mock`; `.env.example` — `OLLAMA_MODEL=qwen3.5:4b`.
- Облачный провайдер заблокирован без `ALLOW_CLOUD_LLM=true` и ключа.
- Бюджет есть только у `OpenAIProvider` и только в памяти процесса.
- Два несовместимых LLM-контракта: `LLMProvider` и `passport_ai.LLMClient`.

**Пробел:** нет интерфейса Teacher, нет батч-генерации, нет учёта токенов,
нет политики данных Teacher.

---

## 2. Точки интеграции

| Компонент CDTP | Куда встраивается | Почему туда |
|---|---|---|
| TeacherProvider | `app/llm/base.py`, `app/llm/__init__.py` | уже есть фабрика и три реализации |
| Task Registry | `app/harnesses/registry.py` как образец | там уже есть версионирование и identity |
| Data Factory | `app/fav/schema.py` (spans, статусы) + `app/gold/schema.py` | готовые инварианты и разметка |
| Dataset Registry | `app/corpus/models.py` (manifest, provenance, hashes) | формат уже описан |
| Evaluation Harness | `app/gold/metrics.py` + `app/fav/metrics.py` + `scripts/relevance` | метрики и приёмки есть |
| Training Engine | `scripts/kaggle/*` | работает, проверено на 1.5B |
| Model Registry | новая таблица + `app/llm/model_router.py` | маршрутизация уже есть |
| Event Linking Student | `app/fav/*` + `app/fav/approval.py` | гейт EIR-COST-1.0 уже реализован |

---

## 3. Существующие модели и провайдеры

- Локально: Ollama (`qwen3.5:4b` в примере конфигурации), mock.
- Облако: OpenAI-совместимый клиент существует, но выключен политикой.
- На Kaggle: QLoRA 1.5B и 7B со скриптами и экспортом в GGUF.
- Маршрутизация: `app/llm/model_router.py`, `app/model_routing/quota.py`.

---

## 4. Существующие механизмы оценки

| Механизм | Где | Что меряет |
|---|---|---|
| Приёмка иска A01–A25 | `backend/scripts/acceptance_claim.py` | 25 инвариантов, хэш `d3d5e59d8e2b72c5` |
| Приёмка уголовного контура C01–C25 | `backend/scripts/acceptance_criminal.py` | 25 инвариантов, хэш `37acafb9c9d925f8` |
| Gold-рубрика K1–K4 | `app/gold/rubric.py`, `schema.py`, `metrics.py`, `agreement.py` | kappa, Wilson CI, bootstrap |
| Relevance eval | `backend/scripts/relevance/{score,run_eval}.py` | recall, norm_recall, precision, режимы strat/prod |
| Уголовный eval | `backend/scripts/eval_criminal_pipeline.py` | P0/P1, pass-rate, repair |

**Пробел:** VFS/MFR/стадийные метрики есть только в `app/fav/metrics.py` и
не подключены к relevance harness. Сравнения baseline/student нет.

---

## 5. Существующие механизмы хранения

- БД: `app/models/entities.py`, SQLite/PostgreSQL, 8 миграций Alembic,
  `render_as_batch` для SQLite.
- Audit: БД `AuditEntry` + файловый hash-chain `app/audit/chain.py`.
- Файлы: `app/storage/case_files.py`, sha256 в имени, traversal-check.
- Корпус: `app/corpus/{models,pipeline,registry,dedupe}.py` — manifest,
  provenance, дедупликация.
- FAV: `app/fav/store.py` — append-only JSONL.
- Данные: `D:\courtdraft-datasets` — 10.9 ГБ (корпус, SFT, Kaggle-ядра).

**Пробел:** нет версионированного Dataset Registry (train/val/test, split по
делам, leakage check) и нет Model Registry (adapter, dataset_hash, staging).

---

## 6. Места интеграции новой платформы

Новый пакет `backend/app/distillation/` с независимыми интерфейсами:

```
distillation/
    config.py        настройки, выключено по умолчанию
    tasks/           реестр типов задач + JSON Schema + версии контрактов
    teacher/         TeacherProvider, MockTeacher, ApiTeacher (через app.llm)
    factory/         валидаторы, source grounding, дедуп, статусы
    datasets/        версии, manifest, сплиты, leakage
    registry/        модели, адаптеры, staging, rollback
    evaluation/      обвязка над app/gold и app/fav/metrics
    training/        адаптер к scripts/kaggle (не своя реализация)
```

Правило: **никакой второй фабрики провайдеров**. Teacher использует
`app.llm`.

---

## 7. Файлы, которые планируется изменить

| Файл | Изменение |
|---|---|
| `app/llm/base.py` | добавить опциональные `estimate_cost`, `metadata` (без ломки Protocol) |
| `app/llm/__init__.py` | регистрация Teacher-провайдера |
| `app/config.py` | блок `distillation_*`, всё выключено по умолчанию |
| `app/main.py` | регистрация роутера `/api/distillation` (PHASE 9) |
| `pyproject.toml` | только если появятся зависимости; сейчас не нужны |

## 8. Файлы, которые создаются

- `backend/app/distillation/**` — новый пакет;
- `backend/tests/test_distillation_*.py`;
- `docs/distillation/*.md`;
- `backend/alembic/versions/<rev>_distillation_registry.py` (PHASE 4/8).

---

## 9. Риски совместимости

| Риск | Суть | Решение |
|---|---|---|
| **Конфликт политики** | TASK.md разрешает Teacher API с реальными данными в режимах A/B/C, а `AGENTS.md` п.44 запрещает облачные LLM вообще | решение владельца: либо Teacher только локальный, либо явное исключение с approval и режимом SYNTHETIC по умолчанию |
| Диск | D: 110 ГБ, свободно **28 МБ**; C: свободно 3.1 ГБ | локальное обучение невозможно; только Kaggle/внешний GPU |
| Нет torch | `torch`, `transformers`, `peft`, `trl`, `bitsandbytes` не установлены; `nvidia-smi` в PATH отсутствует | локальный Training Engine не запустить; preflight обязан это сообщать, а не падать |
| Две ветки ingestion | legacy `pipeline.py` и `services/case_evidence_ingestion.py` | не сводить в этой задаче; Data Factory берёт FAV-спаны |
| Два LLM-контракта | `LLMProvider` и `passport_ai.LLMClient` | Teacher — только через `LLMProvider`; второй не трогать |
| EIR | обучение не должно обходить `APPROVED` | `app/fav/approval.py` уже enforced |
| Дублирование | соблазн написать новый dataset builder | расширять `app/corpus` и `scripts/dataset` |
| Python 3.14 | ML-стек на 3.14 может не собраться | обучение остаётся на Kaggle (3.11), локально — только инференс |

---

## 10. Предлагаемая последовательность

1. **PHASE 1** — пакет `distillation`, конфиг (выключен), Task Registry,
   TeacherProvider + MockTeacher, базовые схемы. Без сети, без обучения.
2. **PHASE 2** — Teacher Orchestrator поверх `app.llm`: батчи, retry,
   бюджет, политика данных (по умолчанию SYNTHETIC).
3. **PHASE 3** — Data Factory на инвариантах FAV: schema, source grounding
   через `TextSpan`, дедуп, негативные примеры, статусы.
4. **PHASE 5** — Evaluation Harness: подключить `fav/metrics` к отчётам,
   baseline/student, bootstrap. **До обучения.**
5. **PHASE 4** — Dataset Registry: версии, manifest, split по делам, leakage.
6. **PHASE 6** — Training Engine как обёртка над `scripts/kaggle/*`:
   preflight честно отказывает на этой машине.
7. **PHASE 7** — три эксперимента; без Gold Linking эксперимент C не начинать.
8. **PHASE 8–10** — Model Registry, интеграция через провайдер-слой, docs.

Порядок 5 → 4 → 6 отличается от ТЗ намеренно: без работающей оценки собирать
датасет и обучать — значит не иметь возможности доказать улучшение.

---

## Проверено лично

- `import torch` → `ModuleNotFoundError`;
- `D:` — 28 061 696 байт свободно; `D:\courtdraft-datasets` — 10.9 ГБ;
- `scripts/kaggle/` содержит `train_qlora.py`, `train_qlora_7b.py`,
  `train_lora_hf.py`, `export_lora_gguf_7b.py`, `export_gguf.py`, `README.md`;
- `app/llm/` содержит ровно `base, mock, model_router, ollama_provider,
  openai_provider, preflight, __init__`;
- полный `pytest` после изменений: 2189 passed, 9 skipped.

## Не проверено

- реальное наличие RTX 3050 и её VRAM на целевой машине (здесь `nvidia-smi`
  отсутствует);
- работоспособность Kaggle-ядер на текущий момент;
- содержимое всех 8 миграций Alembic;
- покрытие BM25 по всем коллекциям в runtime.
