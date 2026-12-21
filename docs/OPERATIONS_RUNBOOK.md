# Эксплуатационный регламент (runbook)

## 1. Назначение и границы контура

- **Контур:** локальный (local-only). Система готовит **проект** судебного акта по материалам дела; финальное решение принимает человек. Автоматического утверждения нет (см. `README.md`, `AGENTS.md`).
- **Данные дел:** персональные данные. Материалы дел не публиковать наружу, не коммитить в git, не логировать тексты документов/ПДн.
- **Режимы работы:** `MOCK` (разработка, CPU/без GPU) и `REAL` (локальная модель, например стенд RTX 3050). Переключение — только через `.env` (без правок кода). Ключевые переменные: `APP_ENV`, `LLM_PROVIDER`, `EMBEDDING_PROVIDER`, `OLLAMA_ENABLED`, `OLLAMA_MODEL` (см. `.env.example`, `README.md`).
- **Production:** в проекте не реализован как целевой контур этого runbook. Публикацию на production агент/оператор не выполняет (правило проекта).

## 2. Запуск и остановка

### Команды (PowerShell, из корня репозитория)

| Действие | Команда | Примечание |
|---|---|---|
| Установка/подготовка | `.\scripts\install.ps1` | Создаёт `backend\.venv`, ставит `backend[dev]` из `pyproject.toml`, копирует `.env.example` -> `.env` (если `.env` нет), создаёт каталоги данных (`app.config.get_settings().ensure_dirs()`). Флаг: `-SkipFrontend`. |
| Запуск | `.\scripts\start.ps1` | Поднимает backend на `http://127.0.0.1:8000` (uvicorn). Если есть `frontend/package.json` — поднимает frontend на `http://localhost:3000`. Флаги: `-BackendOnly`, `-FrontendOnly`, `-SkipOllama`. |
| Остановка | `.\scripts\stop.ps1` | Останавливает процесс на порту 8000 и vite/node-процессы проекта. **Не** трогает Ollama и PostgreSQL. |
| Проверка состояния | `.\scripts\health.ps1` | Опрашивает `/api/health`, печатает компоненты/режим, проверяет frontend (порт 3000). Код выхода: `0` — в порядке/деградация без ERROR; `1` — есть проблема. |
| Демо | `.\scripts\demo.ps1` | Команда упомянута в `README.md`/`AGENTS.md` (фаза 16), но файла `scripts/demo.ps1` в `scripts/` нет. Есть `backend/scripts/demo.py` и `scripts/start-demo.ps1` — использовать их только по назначению после проверки сценария. |

### Поведение запуска (по факту `scripts/start.ps1`)

- Перед стартом нужен `backend\.venv` (иначе скрипт просит выполнить install).
- В REAL-режиме (`LLM_PROVIDER=ollama` или `EMBEDDING_PROVIDER=local` или `OLLAMA_ENABLED=true`) скрипт пытается запустить `ollama serve` и подтянуть недостающие модели (`OLLAMA_MODEL`, `EMBEDDING_MODEL`). При недоступности Ollama/моделей backend стартует в degraded-режиме (если это допускает конфигурация). Флаг `-SkipOllama` отключает этот блок.
- Backend запускается как: `python -m uvicorn app.main:app --host 127.0.0.1 --port 8000` (рабочая папка `backend/`).
- Логи backend: `backend/.logs/backend.out.log`, `backend/.logs/backend.err.log`. Логи frontend (если запускался): `.logs/frontend.out.log`, `.logs/frontend.err.log`.

### Где смотреть health

- Локально: `http://127.0.0.1:8000/api/health` (также проверяется `scripts/health.ps1`).
- Документация API после запуска: `http://localhost:8000/docs`.
- UI (если запущен): `http://localhost:8000/app/` (статический) и/или `http://localhost:3000` (dev frontend).

### Docker Compose (локально, опционально)

Для локальной проверки в контейнерах есть `docker-compose.yml` (backend + postgres + qdrant + frontend).
Пошаговая инструкция, обязательные переменные и ограничения: [`docs/DEPLOY_DOCKER.md`](DEPLOY_DOCKER.md).
Этот режим не заменяет штатный локальный запуск через `scripts/start.ps1`.

## 3. Проверки перед сдачей

### Основной прогон (Definition of Done)

- **Скрипт:** `scripts/check_all.py` (в корне репозитория). Файл `backend/scripts/check_all.py` отсутствует.
- **Запуск из корня репозитория:**

```powershell
python scripts/check_all.py --list
python scripts/check_all.py
```

- **Что делает:** последовательно (jobs=1) запускает проверки и складывает логи/сводку. Состав шагов формируется автоматически:
  - `backend`: `ruff check app tests scripts`, `mypy app --strict`, затем `pytest` по одному файлу (`tests/test_*.py`, `-q --strict-markers --maxfail=5 --tb=no`).
  - `correspondent` (если есть): `ruff`, `mypy`, `pytest` по файлам.
  - `frontend`: `node --check` для `frontend/*.js` (если есть).
  - `docker compose config -q` — только если в корне есть compose-файл.
- **Артефакты:** по умолчанию `artifacts/checks/<timestamp>/summary.json` и `artifacts/checks/<timestamp>/*.log` (UTC timestamp вида `YYYYMMDD-HHMMSS`). Переопределение: `--logs-dir <path>`.
- **Полезные опции:** `--only <id|group>`, `--skip <id|group>`, `--timeout <sec>` (по умолчанию 300), `--pytest-timeout <sec>` (по умолчанию 300), `--maxfail <n>`, `--root <path>`. `--jobs` поддерживается только `1`.
- **Код выхода:** `0` — всё прошло; `2` — есть failed/timeout/ошибка аргументов.

### Ручные проверки (из `README.md`)

```powershell
cd backend
.venv\Scripts\python.exe -m pytest
.venv\Scripts\ruff.exe check app tests scripts
.venv\Scripts\mypy.exe app
```

Примечание: на машине с 8 GB RAM тяжёлые pytest-прогоны запускать осторожно (не параллелить без необходимости); `check_all.py` специально гоняет pytest по чанкам.

## 4. Тестовый стенд (E2E, не production)

Источник фактов: `docs/VM_E2E_STATUS.md` (актуально на 2026-12-11).

| Параметр | Значение |
|---|---|
| Хост | `100.106.122.50`, пользователь `orlov` |
| Проект | `/home/orlov/courtdraft-profiles` |
| Env-файл | `/home/orlov/courtdraft-profiles/.env.e2e-civil` |
| Backend | `127.0.0.1:8086` |
| Лог | `/home/orlov/e2e-civil.log` |
| Профиль/БД | `PRODUCT_PROFILE=civil`, БД `data/cases/civil-e2e/courtdraft.db` |
| LLM/Ollama | модель `meno-lite-q4` через Ollama `100.106.122.50:11434` |

Запуск (на стенде, env обязателен):

```bash
cd /home/orlov/courtdraft-profiles
set -a && . ./.env.e2e-civil && set +a
cd backend
setsid nohup ../.venv/bin/python -m uvicorn app.main:app \
  --host 127.0.0.1 --port 8086 </dev/null >/home/orlov/e2e-civil.log 2>&1 &
```

После старта: `GET /api/health` должен вернуть `OK`.

Если Ollama на стенде доступна по CGNAT-адресу `100.x` (tailnet), проверка
LOCAL ONLY при старте отклоняет такой адрес: CGNAT не RFC1918. Для стенда
задаётся `ALLOW_CGNAT_LOCAL_HOSTS=true` (по умолчанию `false`); публичные
адреса не принимаются при любом значении флага.

**Ограничение (важно): блокировка каталога Qdrant вторым процессом.** Qdrant хранит данные на диске и лочит каталог при старте. Если на том же профиле уже есть живой процесс, второй запуск падает с ошибкой вида «already accessed by another instance» / первый упадёт с проверкой Qdrant-каталога (`UNAVAILABLE`). Перед повторным запуском убедиться, что предыдущий процесс этого профиля остановлен; не поднимать два процесса на один и тот же `QDRANT_PATH`/профиль.

Дополнительно (из статуса стенда): Ollama/Qdrant могут быть недоступны; после инцидентов проверять health. На 8 GB RAM не запускать параллельные тяжёлые pytest.

## 5. Индексы и корпуса

| Что | Где |
|---|---|
| Векторное хранилище Qdrant (локальные данные) | `data/qdrant/...` (на стенде: `data/qdrant/civil-e2e`; также встречается `data/qdrant/civil`) |
| Документы/дела (локальное хранилище) | `STORAGE_DIR` / `DOCUMENTS_DIR` из `.env` (по умолчанию `./data/cases`, `./data/cases/documents`) |
| Законы (корпус) | `LAWS_DIR` (по умолчанию `./backend/data/laws`, в репозитории есть `gkk.json`, `gpk.json`) |
| Артефакты проверок/прогонов | `artifacts/` (в т.ч. `artifacts/checks/...`) |
| Gold-разметка | `data/gold/` (экспорты: `data/gold/exports/`) |

- **Смена модели эмбеддингов:** модель задаётся в `.env` (`EMBEDDING_MODEL`, `EMBEDDING_PROVIDER`). При смене модели/провайдера эмбеддингов индекс Qdrant должен быть переиндексирован под новую размерность/модель (иначе поиск/совместимость некорректны). Автоматической «бесшовной» миграции индекса при смене модели в коде не зафиксировано в этом runbook — выполнять переиндексацию штатной процедурой проекта для конкретного корпуса; если процедура не реализована, зафиксировать это как «не реализовано» и не использовать смешанный индекс.
- **Проверка, что индекс живой:** `GET /api/health` (компонент Qdrant/embeddings не должен быть `ERROR`; `UNAVAILABLE` при занятом каталоге — признак блокировки вторым процессом). Дополнительно — убедиться, что процесс использует ожидаемый `QDRANT_PATH`/`QDRANT_COLLECTION_*` из env и что каталог существует.

## 6. Gold-разметка

Скрипт: `backend/scripts/serve_gold.py` (отдельный локальный сервер, не `python -m http.server`).

```powershell
# локально (только loopback)
python backend/scripts/serve_gold.py --port 8765

# публикация через Funnel/Tailscale с префиксом /gold
python backend/scripts/serve_gold.py --host 127.0.0.1 --port 8765 --prefix /gold
```

- По умолчанию слушает `127.0.0.1:8765` (loopback). `--host 0.0.0.0` открывает доступ в сети — использовать осознанно.
- Отдаёт страницу из `docs/gold-site/`, данные из `data/gold/`, сохраняет экспорт в `data/gold/exports/`.
- Эндпоинты: `/` (страница), `/data/gold/...` (чтение файлов данных), `/api/cases`, `/api/case-docs?case=...`, `POST /api/save-export`.
- `--show-done` — показывать уже размеченные дела.
- **Отключение:** остановить процесс сервера (Ctrl+C в консоли или завершить процесс). Отдельной команды/сервиса «disable» в скрипте нет. При публикации через Funnel — отдельно отключить проброс на стороне Funnel/Tailscale (вне этого репозитория; команда в проекте не зафиксирована).

## 7. Инциденты (что проверить по шагам)

| Симптом | Проверка / действие |
|---|---|
| Backend не отвечает | 1) `.\scripts\health.ps1`. 2) Проверить порт 8000 (локально) / 8086 (стенд). 3) Посмотреть лог: локально `backend/.logs/backend.err.log`; стенд `/home/orlov/e2e-civil.log`. 4) Проверить, что venv есть и запуск выполнялся из правильного env. 5) Перезапустить `stop.ps1` -> `start.ps1` (локально) или штатной командой стенда. |
| `/api/health` = `DEGRADED` | Посмотреть состояние компонентов в ответе health. DEGRADED допустим для необязательных компонентов (например, LLM/embeddings недоступны при `EMBEDDINGS_OPTIONAL=true`), но причина должна быть понятна. Не игнорировать `ERROR` обязательных компонентов. |
| Индекс пуст / поиск не работает | Проверить `QDRANT_PATH`, `QDRANT_COLLECTION_*`, наличие данных в `data/qdrant/...`, режим `QDRANT_MODE`. Проверить логи на ошибки индексации/размерности. При смене embedding-модели — переиндексация (см. раздел 5). |
| Qdrant залочен / `already accessed by another instance` | Найти и остановить второй процесс, использующий тот же Qdrant-каталог/профиль. На стенде не запускать второй backend на тот же `.env.e2e-civil`/тот же `QDRANT_PATH`. После остановки — старт заново, затем `GET /api/health`. |
| Модель недоступна (Ollama/LLM) | Проверить `OLLAMA_BASE_URL`, `OLLAMA_MODEL`, `OLLAMA_ENABLED`, доступность Ollama (`/api/tags` на стороне Ollama). В локальном REAL-запуске `start.ps1` пытается поднять Ollama и сделать `ollama pull`; если не вышло — система может работать в degraded/mock-режиме (зависит от настроек). На стенде — проверить сервис Ollama по адресу из env и лог backend. Таймауты: `OLLAMA_TIMEOUT_SEC`, `DRAFT_SECTION_TIMEOUT_SEC`. |
| Ошибки после обновления кода на стенде | Сверить фактически задеплоенные файлы с ожидаемым набором (в статусе стенда фиксировались случаи рассинхрона модулей). Минимум: `py_compile`/импорт `app.main`, затем `GET /api/health`, затем целевая проверка. |

## 8. Чего НЕ делать

- Не публиковать на production и не открывать контур наружу без отдельного решения (runbook — про локальный/тестовый контур).
- Не отправлять материалы дел, тексты документов и ПДн во внешние сервисы/облако. Не включать облачные LLM/embedding API (`ALLOW_CLOUD_LLM=false` по умолчанию; cloud-провайдеры не использовать для данных дел).
- Не логировать тексты документов и ПДн; в логах — идентификаторы/статусы/технические ошибки.
- Не объявлять contamination clean без фактической проверки (см. наличие скрипта `backend/scripts/check_contamination.py`; критерий/запуск фиксировать по факту прогона, а не «на глаз»).
- Не удалять/перезаписывать данные дел без подтверждения; не выполнять деструктивные git-команды.
- Не поднимать два процесса на один `QDRANT_PATH`.
- Не коммитить `.env`, данные дел, выгрузки, артефакты с чувствительными данными.

## 9. Резервное копирование и очистка

| Каталог/данные | Назначение | В git |
|---|---|---|
| `data/` | локальные данные (дела, документы, qdrant, gold, audit/runs и т.д. по настройкам) | нет |
| `artifacts/` | результаты проверок/прогонов (`artifacts/checks/...` и др.) | нет |
| `.env` | локальные секреты/настройки окружения | нет |
| `backend/.venv/` | локальное виртуальное окружение | нет |
| `backend/.logs/`, `.logs/` | логи локального запуска | нет |

- **Резервное копирование:** перед рискованными изменениями на стенде делать копию затрагиваемых файлов/каталогов (пример из практики стенда: бэкап в `/home/orlov/courtdraft-profiles/backup-app-...`). Для данных — копировать `data/` (включая БД профиля и `data/qdrant/<profile>`) при остановленном сервисе/без конкурирующего доступа к Qdrant.
- **Очистка:** удалять только явно временные артефакты (`artifacts/checks/<timestamp>` старых прогонов, локальные логи) при уверенности, что они не нужны для разбора. Не очищать `data/cases*`, `data/qdrant*`, `data/gold*` без подтверждения и без понимания последствий.
- **Секреты:** `SECRET_KEY`, `SESSION_SECRET`, `OPENAI_API_KEY`, `CRIMINAL_VAULT_SECRET`, `CORRESPONDENT_EXCHANGE_KEY` и т.п. хранить только в `.env`/секретном хранилище; не писать в runbook, не коммитить.

## 10. Политика переиндексации при смене эмбеддингов

При смене `EMBEDDING_PROVIDER`, `EMBEDDING_MODEL` или `EMBEDDING_DIM` существующий индекс нельзя считать совместимым.

Правила:
- смешанный индекс (часть векторов старой моделью, часть новой) запрещён;
- безопасный вариант: отдельный чистый `QDRANT_PATH` и полная переиндексация, либо recreate + полная переиндексация в maintenance window;
- перед переключением сохранить evidence: import report / manifest с provider/model/dimension/counts;
- после переиндексации проверить `/api/health` и smoke-поиск.

Проверка совместимости manifest/report с текущими env (без записи):

```powershell
cd backend
D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts/check_embedding_index_compat.py --manifest ..\artifacts\corpus\import_report.json
```

Коды выхода: `0` — совместимо, `2` — несовместимо/нет полей, `1` — ошибка чтения.

## 11. Мониторинг и алерты

Минимум для стенда:
- алертить, если `GET /api/health` не возвращает 200 или `status=ERROR`;
- отдельно алертить на деградацию обязательных компонентов (`database`, `llm` при `LLM_PROVIDER=ollama`, `qdrant` при локальном индексе);
- деградация необязательных компонентов (embeddings mock/optional) — предупреждение, не ложная авария.

Что смотреть в логах:
- id запроса/дела/документа, коды ошибок, таймауты провайдеров;
- **запрещено** логировать тексты документов, извлечённый текст, ПДн, payload с содержимым.

Регрессионная проверка: `backend/tests/test_logging_pii_guard.py`.

## 12. Бэкап и восстановление

Локальный скрипт (без облака, не разрушительный): `scripts/backup.ps1`.

Что бэкапить:
- `.env` (секреты/настройки, не коммитить);
- `data/cases/` (SQLite БД + documents/originals);
- `data/qdrant/` (локальные индексы; перед копией остановить backend, использующий тот же `QDRANT_PATH`);
- `artifacts/` по необходимости (отчёты, manifest).

Команды (Windows/PowerShell):

```powershell
# Рекомендуется остановить backend перед копированием SQLite/Qdrant
.\scripts\stop.ps1

# Бэкап .env + data/cases + data/qdrant
.\scripts\backup.ps1

# То же + artifacts
.\scripts\backup.ps1 -IncludeArtifacts
```

PostgreSQL: если используется `DATABASE_URL=postgres...`, сделать `pg_dump` отдельно (скрипт только напомнит).

Восстановление (кратко):
1. Остановить сервис.
2. Вернуть `.env`, `data/cases`, `data/qdrant` из бэкапа.
3. Для PostgreSQL восстановить dump (`pg_restore`/`psql`).
4. Запустить сервис и проверить `GET /api/health`.
