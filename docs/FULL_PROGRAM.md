# CourtDraft AI — всё о программе в одном документе

Ветка `feat/m4-orchestrator`. Документ описывает, что есть в репозитории, как устроена работа, какие метрики измерены и что нужно сделать, чтобы поднять их до 100%. Полный код лежит в репозитории; здесь приведены ключевые фрагменты с путями.

## 1. Что это такое

Локальная система подготовки **проекта** судебного акта по материалам дела и протоколу. Решение принимает человек.

Три правила:

1. **LOCAL ONLY.** Никакого облака без явного разрешения. Облачный провайдер выключен, пока не заданы `ALLOW_CLOUD_LLM=true` и ключ.
2. **MOCK → REAL через `.env`.** В коде нет `if mock`: агент работает только через интерфейс `LLMProvider`.
3. **Источник для каждого утверждения.** Модель выбирает номер готовой выдержки, цитату подставляет код. Выдумать цитату нельзя.

Два профиля одной системы:

| Профиль | Назначение |
|---|---|
| `civil` | проекты решений по гражданским и арбитражным делам, RAG по кодексам |
| `criminal` | анализ материалов защиты, 6 шагов SGR, маскировка PII, отдельная политика отправки |

## 2. Карта репозитория

```
backend/app/          этот документ: 33 подкаталога
  agents/             сборка пакета доказательств
  api/routes/         16 маршрутов: cases, drafts, criminal, speech, hitl, audit…
  answer_contract/    детерминированные проверки до вызова модели
  criminal/           agent, excerpts, quote_match, policy, sgr, skills, vault
  drafting/           генерация разделов и иска
  embeddings/         mock / local (bge-m3)
  ingest/ → ingestion/ OCR, классификация, маскировка
  llm/                factory, mock, ollama, openai
  rag/                dense + BM25 + RRF, rerank
  services/           draft_service, case_evidence_ingestion, document_limit…
  verification/       гейты, проверка цитат и норм
backend/scripts/      ~60 утилит: приёмки, eval, генераторы, диагностика
backend/tests/        172 тестовых файла
docs/                 69 документов, включая эту презентацию
frontend/             5 файлов: index.html, app.js, styles.css, masking.js, passport.js
scripts/              install.ps1, start.ps1, stop.ps1, health.ps1, demo.ps1
deploy/               systemd-юниты для civil и criminal
```

База переносима между PostgreSQL и SQLite: только `JSON`, `Uuid`/автоинкремент, `String` вместо нативного Enum, `DateTime(timezone=True)`.

## 3. Конфигурация и провайдеры

Единственный модуль, читающий окружение — `backend/app/config.py`:

```python
class LLMProviderName(StrEnum):
    MOCK = "mock"
    OLLAMA = "ollama"
    OPENAI = "openai"

class ProductProfile(StrEnum):
    CIVIL = "civil"
    CRIMINAL = "criminal"

class CriminalClaimMode(StrEnum):
    SELECT = "select"   # модель выбирает номер, цитату берёт код
    FREE = "free"       # прежний режим, для отката
```

Фабрика `backend/app/llm/__init__.py` — единственное место выбора реализации:

```python
def build_llm_provider(settings=None, *, model=None) -> LLMProvider:
    cfg = settings or get_settings()
    if cfg.llm_provider is LLMProviderName.OLLAMA:
        if not cfg.ollama_enabled:
            return MockLLMProvider()          # degraded, без падения
        return OllamaProvider(
            base_url=cfg.ollama_base_url, model=model or cfg.ollama_model,
            num_ctx=cfg.ollama_num_ctx, temperature=cfg.ollama_temperature,
            top_k=cfg.ollama_top_k, top_p=cfg.ollama_top_p,
            repeat_penalty=cfg.ollama_repeat_penalty, ...)
    if cfg.llm_provider is LLMProviderName.OPENAI:
        if not cfg.allow_cloud_llm or not cfg.openai_api_key:
            return MockLLMProvider()          # наружу ничего не уходит
    return MockLLMProvider()
```

Текущие рабочие значения: `OLLAMA_NUM_CTX=8192`, `OLLAMA_TEMPERATURE=0`, `top_k=1`, `top_p=1`, `EMBEDDING_MODEL=bge-m3`, `EMBEDDING_DIM=1024`, `CRIMINAL_CLAIM_MODE=select`.

## 4. Как устроен проход дела

`POST /api/cases` → загрузка документов → `build_pack` (факты, суммы, даты, нормы) → `draft_service` → `LLMProvider` → гейты → `HITL` → экспорт DOCX.

Приложение собирается в `backend/app/main.py::create_app`; интерфейс раздаётся тем же процессом на `/app/`, поэтому API и UI имеют один origin:

```python
if cfg.frontend_available:
    app.mount("/app", _NoCacheStaticFiles(directory=str(cfg.frontend_dir), html=True))
```

Четыре шага в интерфейсе: выбрать дело → добавить материалы → сформировать проект → проверить и подписать.

## 5. Уголовный контур: ключевой код

### 5.1. Выбор выдержки вместо свободной цитаты

`backend/app/criminal/excerpts.py`:

```python
EXCERPT_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["items"],
    "properties": {"items": {"type": "array", "maxItems": 8,
        "items": {"type": "object", "additionalProperties": False,
            "required": ["quote_id", "thesis"],
            "properties": {
                "thesis": {"type": "string", "minLength": 5},   # сначала тезис
                "quote_id": {"type": "integer", "minimum": 1},
            }}}},
}
```

### 5.2. Дословность с безопасной нормализацией

`backend/app/criminal/quote_match.py`:

```python
def match_quote(quote: str, source: str) -> MatchResult:
    if quote in source:
        return MatchResult(exact=True, normalized=False, classes=())
    normalized_quote, quote_classes = normalize(quote)   # ё/е, кавычки, тире, пробелы
    normalized_source, source_classes = normalize(source)
    if normalized_quote not in normalized_source:
        return MatchResult(exact=False, normalized=False, classes=...)
    if _words(quote) != _words(normalized_quote):
        return MatchResult(exact=False, normalized=False, classes=...)  # подмена буквы/цифры
    return MatchResult(exact=False, normalized=True, classes=...)
```

### 5.3. Ремонт и best-of-N

`backend/app/criminal/agent.py::_run_selection_pipeline`: сначала N генераций, выбор лучшего по `_attempt_score` (годность → принятые → меньше проблем → число пунктов), затем repair лучшего с промптом «вот допустимые номера и причина отказа». Каждый ответ проходит один и тот же гейт; бюджет ≤ N + attempts.

### 5.4. Маскировка и политика

`backend/app/criminal/vault.py`: ФИО по отчеству и тегу `Surn`, номер дела → `[ДЕЛО-N]`, слова структуры документа («Лист дела») не считаются людьми. `backend/app/criminal/policy.py::residual_pii` проверяет остаточные PII и игнорирует разрешённые токены.

### 5.5. Запрет чужого шаблона

`backend/app/agents/evidence_pack.py`:

```python
def template_name_for_case(case_type: str) -> str:
    normalized = (case_type or "").strip().lower()
    if normalized in UNSUPPORTED_CASE_TYPES:   # criminal, уголовное
        raise DraftTemplateUnsupportedError(...)
    return TEMPLATE_BY_CASE_TYPE.get(normalized, DEFAULT_TEMPLATE)
```

Проверка вызывается до сборки пакета и вызова модели; API отвечает 422.

### 5.6. Предел документов

`backend/app/services/document_limit.py`:

```python
def ensure_document_limit(current: int, limit: int) -> None:
    if limit > 0 and current >= limit:
        raise DocumentLimitExceededError(
            f"В деле уже {current} документов, предел — {limit}. ...")
```

Умолчание 500; для нагрузочного корпуса 1304 документа явно поднимаем до 1400.

## 6. API

Маршруты в `backend/app/api/routes/`: `cases`, `drafts`, `criminal`, `claims`, `facts`, `masking`, `speech`, `hitl`, `audit`, `auth`, `feedback`, `passport`, `agents`, `core`, `demo`, `system`.

Основные сценарии: приём и загрузка документов, генерация проекта и jobs, голосовая диктовка (`/api/speech/transcribe`), проверка HITL, экспорт DOCX, аудит.

## 7. Команды

```powershell
.\scripts\install.ps1
.\scripts\start.ps1                      # backend :8000, UI :8000/app/
.\scripts\health.ps1
.\scripts\stop.ps1

cd backend
.venv\Scripts\python.exe -m pytest
.venv\Scripts\ruff.exe check app tests
.venv\Scripts\mypy.exe app
.venv\Scripts\python.exe scripts/acceptance_claim.py
.venv\Scripts\python.exe scripts/acceptance_criminal.py

# нагрузочный корпус
python scripts/gen_criminal_corpus.py --docs 1300 --out data/criminal_bench/case-1-247-2026
python scripts/build_criminal_eval_cases.py --corpus data/criminal_bench/case-1-247-2026 --cases 24 --out data/criminal_bench/criminal_24.json
python scripts/eval_criminal_pipeline.py --provider ollama --cases data/criminal_bench/criminal_24.json --limit 24 --best-of 2 --repair-attempts 2
```

## 8. Метрики качества: что измерено

| Метрика | Значение | Что означает |
|---|---|---|
| Дословность quote-gate (цитата = подстрока источника) | 41,7% → **111/111 пунктов** на проверенной выборке 24 кейсов | Доля пунктов, чья цитата — подстрока источника. На этой выборке достигнуто конструкцией: модель выбирает номер выдержки. Это метрика узкого набора, не доказательство качества (`claims_allowed=false`, gold не подтверждён человеком). Не означает релевантность |
| Релевантность recall | **60,7%** на 10 из 18 дел | Доля доступных ключевых фактов, найденных в выбранных выдержках (12 из 22) |
| Релевантность precision | **30,0%** | Доля выбранных выдержек с эталонным фактом/нормой |
| Recall норм | **4,1%** | Доля обязательных статей, попавших в выдержки |
| Приёмка A25 / C25 | **25/25**, хэши `d3d5e59d8e2b72c5` / `37acafb9c9d925f8` | Контрольные тесты: правила и гейты не сломаны |

Baseline релевантности на 18 делах: первые 8 выдержек — 51,9%, случайные 8 — 52,2%. Потолок пула при жадном выборе лучших 8 — 94,4% recall. Сравнение модели и baseline **не парное** (10 против 18 дел), поэтому вывод «лучше жребия» не доказан.

## 9. Вопрос: как поднять метрики до 100%

Ответ честный: на проверенной выборке 24 кейсов дословность цитат составила 111/111 пунктов (метрика узкого набора, не доказательство качества); приёмка 25/25 — это отсутствие известных регрессий на контрольных тестах, а не гарантия качества. Полная релевантность недостижима как «абсолютная юридическая истина», но можно целиться к тому, чтобы **все эталонные факты и нормы были доступны и выбраны**, а ошибочные выдержки отклонялись. План (целевые критерии, не заявление о готовности):

| Шаг | Действие | Что даёт |
|---|---|---|
| 1 | Эталон: 40–60 дел с проверенными юристом фактами и нормами, парный дизайн | Статистическая мощность: разницу 30% и 50% можно доказать |
| 2 | Пул кандидатов: структурная нарезка по абзацам/статьям, «окно» вокруг нормы | Убрать 38 недостижимых фактов из 81; потолок pull поднять с 94,4% к ~100% |
| 3 | Нормы отдельным ретривером по `{кодекс, статья, часть, пункт, редакция на дату}` | Recall норм с 4,1% к ~100% (если норма есть в источнике) |
| 4 | SFT на задаче «выбери номер выдержки» по своим 1304 документам | ACL 2024: точечный SFT даёт +34 citation F1; лучше перебора базовых моделей |
| 5 | best-of-N + repair + rerank, включить по результатам замера | Повысить recall и precision без смены модели по умолчанию |
| 6 | Отклонять выдержку, если она не сопоставляется с эталонным фактом/нормой | Precision → 100% на эталоне, но возможна потеря recall |
| 7 | Сохранить гейты и человека | Гарантия, что 100% метрики не превратились в самоуверенность |

**Идеальная программа** — это не программа, которая «всегда права». Это программа, у которой:

- ни одной выдуманной цитаты на проверенной выборке (целевой критерий; на 24 кейсах зафиксировано 111/111 пунктов, но это не доказательство качества);
- контрольные проверки проходят на текущих наборах (A25/C25: 25/25, отсутствие известных регрессий, не гарантия качества);
- каждый факт и каждая норма имеют источник (цель шагов 2–5);
- сомнительные места явно помечены для человека (уже работает);
- финальное решение остаётся за человеком.

Абсолютные 100% юридической правильности невозможны без человека: морфология, неоднозначные формулировки, редакции норм на дату дела. Это осознанное ограничение продукта, а не недоработка.

## 10. Ограничения и ссылки

- Скриншоты презентации сняты в демонстрационном режиме: языковая модель не подключена, часть текста собирается правилами.
- Эффект repair и best-of-N живым замером ещё не подтверждён (прогон был прерван перезапуском сервера).
- Материалы дел, `.env`, индексы и токены в git не попадают.

Подробнее: [HANDOFF.md](HANDOFF.md), [QUALITY_FOR_LAWYERS.md](QUALITY_FOR_LAWYERS.md), [RELEVANCE_METHOD.md](RELEVANCE_METHOD.md), [PRESENTATION.md](PRESENTATION.md).
