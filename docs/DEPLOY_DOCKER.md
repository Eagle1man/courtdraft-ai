# Docker Compose (локальный запуск)

Этот compose предназначен для **локальной проверки и демо** CourtDraft AI.
Он не заменяет штатный локальный запуск через `scripts/install.ps1` / `scripts/start.ps1`
и не является production-контуром.

## Что поднимается

Сервисы (`docker-compose.yml`):

| Сервис | Назначение | Порты на хосте | Healthcheck |
|---|---|---|---|
| `postgres` | PostgreSQL 16 (основная БД) | не публикуется | `pg_isready` |
| `qdrant` | Qdrant (векторное хранилище) | не публикуется | TCP-проверка `127.0.0.1:6333` через `bash` (`/dev/tcp`) |
| `backend` | FastAPI + uvicorn (`/api/health`) | `127.0.0.1:8000:8000` | Python `urllib` к `http://127.0.0.1:8000/api/health` |
| `frontend` | Nginx со статикой UI + proxy `/api` | `127.0.0.1:3000:80` | `wget --spider http://127.0.0.1/` |

Порты backend/frontend привязаны только к `127.0.0.1` (не доступны из сети).
Postgres и Qdrant не публикуются наружу и доступны только внутри docker-сети compose.

## Обязательные переменные

Перед запуском задайте пароль Postgres (безопасный дефолт намеренно не задан):

```powershell
$env:POSTGRES_PASSWORD = "замените-на-свой-пароль"
```

Или создайте `.env` в корне проекта (можно взять за основу `.env.example`) и задайте там:

```env
POSTGRES_PASSWORD=замените-на-свой-пароль
POSTGRES_USER=courtdraft
POSTGRES_DB=courtdraft
```

Переменные, которые использует compose:

- `POSTGRES_PASSWORD` — **обязательная** (compose не стартует без неё).
- `POSTGRES_USER` — опционально, по умолчанию `courtdraft`.
- `POSTGRES_DB` — опционально, по умолчанию `courtdraft`.
- `LLM_PROVIDER`, `EMBEDDING_PROVIDER`, `OLLAMA_ENABLED`, `OLLAMA_MODEL` — опционально; по умолчанию безопасный MOCK-режим (`mock`/`mock`/`false`).
- `OLLAMA_BASE_URL` — опционально; по умолчанию `http://host.docker.internal:11434`.
- `APP_ENV` — опционально, по умолчанию `development`.

`docker compose config` также требует заданный `POSTGRES_PASSWORD`, потому что compose
проверяет обязательную переменную на этапе подстановки.

## Сборка и запуск

Из корня репозитория:

```powershell
docker compose config
docker compose up -d --build
```

Проверка состояния:

```powershell
docker compose ps
```

Проверка health backend:

```powershell
curl http://127.0.0.1:8000/api/health
```

Ожидаемый результат: HTTP 200 и JSON со статусом `OK`/`DEGRADED` (в MOCK-режиме без
внешних зависимостей `DEGRADED` допустим, если необязательные компоненты недоступны;
`ERROR` означает проблему с обязательными компонентами).

UI:

- Frontend (nginx, проксирует `/api` в backend): `http://127.0.0.1:3000/`
- Backend API напрямую: `http://127.0.0.1:8000/`
- Swagger: `http://127.0.0.1:8000/docs`

## Остановка

```powershell
docker compose down
```

Данные сохраняются в именованных volumes (`postgres_data`, `qdrant_data`, `backend_data`).
Для полного удаления данных (осторожно):

```powershell
docker compose down -v
```

## Ограничения и безопасность

- **Только локально.** Порты опубликованы на `127.0.0.1`; Postgres/Qdrant наружу не опубликованы.
- **Не production.** В compose нет TLS, reverse-proxy с политиками, секрет-менеджмента,
  бэкапов, наблюдаемости production-уровня и hardened-настроек.
- **`AUTH_MODE=off` нельзя использовать в сети.** Для любого доступа вне локальной машины
  нужен отдельный контур с аутентификацией и сетевыми ограничениями.
- **Ollama не входит в compose.** LLM запускается отдельно (обычно на хосте с GPU).
  В Docker Desktop Windows/Mac обычно работает `host.docker.internal`; на Linux может
  потребоваться явный `OLLAMA_BASE_URL` в `.env`.
- **Qdrant в compose работает как отдельный сервис.** Backend настроен на `QDRANT_MODE=server`
  и `QDRANT_URL=http://qdrant:6333`.
- **Секреты не запекаются в образ.** Пароли/ключи передаются через env/`.env`.
- **Модель не зашивается в код.** Выбор модели — через `.env` (`OLLAMA_MODEL`).

## Примечания по воспроизводимости

- `backend/Dockerfile` собирает зависимости из `backend/pyproject.toml` (`pip install .`).
- `frontend/Dockerfile` раздаёт статические файлы из `frontend/` через nginx и проксирует `/api`.
- Healthcheck Qdrant использует `bash -c ':> /dev/tcp/127.0.0.1/6333'`, так как в образе
  `qdrant/qdrant:v1.12.4` нет `curl`/`wget`.
- Если нужен доступ к Postgres/Qdrant с хоста для отладки, публикуйте порты только на
  `127.0.0.1` (не `0.0.0.0`) и временно.
