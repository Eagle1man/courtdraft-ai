<div align="center">

# CourtDraft AI

### Локальная подготовка проектов судебных актов

**[Демонстрация](https://eagle1man.github.io/courtdraft-demo/)** ·
[Возможности](#возможности) · [Запуск](#быстрый-запуск) ·
[Корреспондент и практика](#корреспондент-и-импорт-практики) ·
[Ограничения](#ограничения)

</div>

---

## Юридическое предупреждение

CourtDraft AI формирует **проект** судебного акта на основании предоставленных
материалов. Система **не осуществляет правосудие** и **не принимает
окончательных судебных решений**. Проект подлежит обязательной проверке и
редактированию уполномоченным специалистом.

В коде нет действия автоутверждения решения. При отсутствии основания система
должна оставлять пометку `ТРЕБУЕТ ПРОВЕРКИ СПЕЦИАЛИСТОМ`, а не выдумывать факт,
доказательство, норму или практику.

## Принципы

- **Продукт:** ИИ готовит проект. Человек проверяет и принимает решение.
- **Разработка:** разработка и проверки ведутся на CPU-only ноутбуке 8 ГБ RAM,
  реальная модель запускается отдельно (например, RTX 3050). Перенос — через
  `.env`, без переписывания бизнес-логики.

## Возможности

Фактические возможности по состоянию репозитория (срез `feat/fav-eir`, 2026-12-13):

- **Дела и документы:** создание дела, загрузка документов, разбор/ингест,
  извлечение фактов/событий и работа с материалами дела через API.
- **Карточки дела и карта этапов:** карточки (`draft/review/confirmed/rejected/linked`)
  с источниками, проверками и связями; визуальная карта этапов (`/app/pipeline.html`).
- **Нормы (RAG):** поиск правового контекста с provenance; поддержка выбора
  редакции по дате (`as_of`) и маркировка неподтверждённой редакции как
  требующей проверки специалистом.
- **Практика:** импорт только проверяемых судебных актов
  (`backend/scripts/import_practice.py`, dry-run/report/dedup), поиск практики
  и аналитика по суду/судье (`/api/practice/judge`, `/app/practice.html`).
- **Контур Б (корреспондент):** отдельный офлайн-модуль сбора норм/практики
  (`correspondent/`) с файловым подписанным exchange-протоколом и мостом
  `backend/scripts/correspondent_bridge.py`.
- **Проект судебного акта:** генерация проекта по шаблону с preflight,
  маршрутизацией секций и проверками; резолютивная/критичные части защищены
  правилами и верификацией.
- **Верификация:** проверки ссылок на источники, чисел, норм, персон/ролей и
  служебные замечания для человека. Цитата несёт `document_id`,
  `page_number` (когда страница определяется однозначно) и
  `provenance_complete`; без `document_id` утверждение не получает статус
  `SUPPORTED`. Проверки сумм: `RESOL_AWARD_EXCEEDS_CLAIM` (взыскано больше
  цены иска) и `RESOL_TOTAL_MISMATCH` (итог не сходится с пунктами).
- **Экспорт DOCX:** `mode=draft` — рабочая копия с юридическим
  предупреждением в документе. `mode=final` требует пройденной проверки
  (`PASS`), отсутствия HIGH/CRITICAL, неподтверждённых утверждений и
  блокирующих пробелов, свежего отчёта и статуса проекта `ACCEPTED`; иначе
  HTTP 409 с кодом `final_export_blocked` и списком причин (`app/services/export_gate.py`).
- **Criminal contour (выключен по умолчанию):** отдельный анализ материалов
  защиты (`CRIMINAL_ENABLED=true`), без влияния на гражданский draft.
- **Gold-adjudication:** инструмент фиксации human-gold вердиктов
  (`backend/scripts/gold_adjudicate.py`); автоматические claims без human-gold
  не считаются подтверждёнными (`claims_allowed=false`).

## Быстрый запуск

```powershell
.\scripts\install.ps1
.\scripts\start.ps1
.\scripts\health.ps1
```

Документация API после запуска: <http://localhost:8000/docs>  
Веб-интерфейс: <http://localhost:8000/app/>

Пакет backend ставится и из своего каталога: `python -m pip install -e backend`
(из корня) или `python -m pip install -e .` (из `backend/`);
подробности — [`backend/README.md`](backend/README.md).

Полезные страницы:
- `/app/pipeline.html` — карта этапов/карточек дела;
- `/app/practice.html` — практика суда/судьи.

### Режимы (.env)

```env
# разработка на ноутбуке 8 ГБ, без GPU
LLM_PROVIDER=mock
EMBEDDING_PROVIDER=mock
OLLAMA_ENABLED=false
APP_ENV=development
DATABASE_URL=

# запуск с реальной моделью
LLM_PROVIDER=ollama
EMBEDDING_PROVIDER=local
OLLAMA_ENABLED=true
OLLAMA_MODEL=qwen3.5:4b
APP_ENV=runtime
```

Код не должен переключаться на mock/real внутри агентов. Провайдеры выбираются
фабриками.

## Корреспондент и импорт практики

### Импорт практики (контур А)

```powershell
cd backend

# Проверка без записи в индекс
python -m scripts.import_practice --input acts.jsonl --dry-run --report report.json

# Импорт в индекс практики
python -m scripts.import_practice --input acts.json --allow-host sudact.ru --report report.json

# Импорт из пакета корреспондента (*.knowledge.json)
python -m scripts.import_practice --bundle ..\exchange\results\pkg.knowledge.json --dry-run
```

Импортируются только записи с проверяемыми полями/источником; дубликаты и
невалидные записи попадают в отчёт, а не «чинятся» молча.

### Мост к корреспонденту (контур А ↔ Б)

```powershell
cd backend
$env:CORRESPONDENT_EXCHANGE_KEY = '<секрет >= 32 байта>'

# Сформировать задание (только нормы/focus, без контекста дела)
python scripts\correspondent_bridge.py build-task --norms-file norms.json --focus "..." --out task.json

# Отправить в exchange/tasks (подпись HMAC-SHA256)
python scripts\correspondent_bridge.py send --task task.json --exchange ..\exchange

# Принять результаты
python scripts\correspondent_bridge.py receive --exchange ..\exchange --dry-run
python scripts\correspondent_bridge.py receive --exchange ..\exchange --ingest --report ingest.json
```

`receive --ingest` импортирует практику из `*.knowledge.json` через тот же
валидатор, что и `import_practice`. При недоступном Qdrant импорт не
подтверждается как выполненный.

## Проверки

```powershell
cd backend
.venv\Scripts\python.exe -m pytest
.venv\Scripts\ruff.exe check app tests scripts
.venv\Scripts\mypy.exe app
```

Для тяжёлых/e2e сценариев на 8 ГБ RAM использовать узкие наборы тестов и не
запускать параллельно тяжёлые сервисы без необходимости.

Отсутствие текстов документов в логах проверяется тест-гвардом
`backend/tests/test_logging_pii_guard.py`.

## Ограничения

- Локальный контур: без облачных LLM/embedding API в продуктовой логике.
- Не production-ready: нет полноценной аутентификации/разграничения доступа,
  шифрования данных на диске, полного аудита действий пользователя и
  эксплуатационного контура.
- Обезличивание ПДн regex-правилами — не защита production.
- Корпус норм/практики может быть неполным; неподтверждённое не выдаётся за
  подтверждённое. Редакция нормы подтверждается только через реестр
  `data/law_editions/registry.json` с явным источником (`docs/law_editions.md`);
  Если запись в реестре отсутствует или не подтверждена, статус проверки — «редакция не подтверждена».
- Качество поиска норм (корпус замера: 2820 статей / 5961 чанк): BM25-baseline (`scripts/eval_law_retrieval.py`,
  `artifacts/retrieval_eval.json`) и dense-замер на Kaggle GPU (2026-12-17,
  `BAAI/bge-m3`, sentence-transformers, Tesla T4; sample 300, seed 42): recall@1 0.670, recall@5 0.897, recall@10 0.930, MRR 0.765
  (BM25 по тем же запросам: 0.393 / 0.627 / 0.707 / 0.489). Подробности и артефакт:
  [`docs/DENSE_EVAL_RESULTS.md`](docs/DENSE_EVAL_RESULTS.md). Корпус замера
  (`official-unverified`) не означает подтверждение официальности редакциям; замер —
  self-retrieval по title, не human-gold. Полный dense-прогон на CPU-стенде
  нерепрезентативен (~9–12 секунд на запрос, попытка 2026-12-16/17 остановлена;
  см. [`docs/e2e_stand_v2_update_2026-12-17.md`](docs/e2e_stand_v2_update_2026-12-17.md)).
  При отсутствии реально доступной embedding-модели поиск деградирует в mock, а не выполняет
  тяжёлый mock-бенчмаркинг.
- RTX 3050/E2E стенд — тестовый, не production (см. `docs/VM_E2E_STATUS.md`).
- Материалы реальных дел — чувствительные данные: не в git, не в логи, не
  наружу.

## Установочный комплект и Docker (локально)

- Windows-комплект «Помощник в суде» 1.1.0 собирается из `installer/` (`installer/build.ps1`, инструкция: [`installer/README.md`](installer/README.md)). Приёмка на чистой Windows отдельно не подтверждена в этом срезе; чек-лист: [`docs/INSTALL_ACCEPTANCE.md`](docs/INSTALL_ACCEPTANCE.md).
- Локальный Docker Compose для проверки: [`docker-compose.yml`](docker-compose.yml), инструкция: [`docs/DEPLOY_DOCKER.md`](docs/DEPLOY_DOCKER.md). Не production-контур.

## Документация

- [`docs/architecture.md`](docs/architecture.md) — архитектура и фактическая карта модулей.
- [`docs/PROJECT_STATUS.md`](docs/PROJECT_STATUS.md) — фактический статус и передача смены.
- [`docs/HANDOFF.md`](docs/HANDOFF.md) — передача смены и актуальное состояние стендов.
- [`docs/OPERATIONS_RUNBOOK.md`](docs/OPERATIONS_RUNBOOK.md) — эксплуатация, бэкап, инциденты.
- [`docs/DRAFT_E2E_RUNBOOK.md`](docs/DRAFT_E2E_RUNBOOK.md) — E2E-прогон draft-контура.
- [`docs/STRUCTURED_OUTPUT_RUNBOOK.md`](docs/STRUCTURED_OUTPUT_RUNBOOK.md) — контролируемая проверка structured-output флага на стенде v2 (гипотеза, не production).
- [`docs/PRACTICE_IMPORT.md`](docs/PRACTICE_IMPORT.md) — импорт практики.
- [`docs/GOLD_ADJUDICATION.md`](docs/GOLD_ADJUDICATION.md) — human-gold adjudication.
- [`docs/CRIMINAL_TEMPLATES.md`](docs/CRIMINAL_TEMPLATES.md) — уголовные шаблоны.
- [`docs/VM_E2E_STATUS.md`](docs/VM_E2E_STATUS.md) — состояние тестового E2E стенда.
- [`docs/e2e_stand_v2_update_2026-12-17.md`](docs/e2e_stand_v2_update_2026-12-17.md) — обновление стенда v2 и остановленная CPU-попытка dense-замера.
- [`docs/DENSE_EVAL_RESULTS.md`](docs/DENSE_EVAL_RESULTS.md) — dense-замер поиска норм на Kaggle GPU (факт).
- [`docs/DEPLOY_DOCKER.md`](docs/DEPLOY_DOCKER.md) — локальный запуск через Docker Compose.
- [`docs/OFFICIAL_NORMS_SYNC.md`](docs/OFFICIAL_NORMS_SYNC.md) — официальные редакции норм: синхронизация с pravo.gov.ru, реестр, план закрытия блокера.
- [`docs/LEGAL_ACCEPTANCE_PACKAGE.md`](docs/LEGAL_ACCEPTANCE_PACKAGE.md) — пакет юридической приёмки реестра (для заказчика).
- [`docs/LEGAL_ACCEPTANCE_PORTAL.md`](docs/LEGAL_ACCEPTANCE_PORTAL.md) — локальный веб-портал приёмки реестра (`http://127.0.0.1:8770/`; с телефона — `--host 0.0.0.0` по коду доступа).
- [`installer/README.md`](installer/README.md) — сборка Windows-установщика/portable ZIP.
- [`docs/INSTALL_ACCEPTANCE.md`](docs/INSTALL_ACCEPTANCE.md) — чек-лист приёмки установщика на чистой Windows 10/11.
- [`docs/law_editions.md`](docs/law_editions.md) — реестр подтверждённых редакций норм.
- [`AGENTS.md`](AGENTS.md) — правила работы с проектом.

---

**ИИ готовит проект. Человек проверяет и принимает решение.**
