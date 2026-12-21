# Backend CourtDraft AI (FastAPI + uvicorn)
# Контекст сборки: ./backend (см. docker-compose.yml)

FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /srv/courtdraft/backend

# Системные зависимости минимальны: curl/wget не нужны (healthcheck через python),
# tesseract/ocr — опционально и не устанавливается, чтобы не раздувать образ.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Установка Python-зависимостей из pyproject.toml.
# README.md нужен, потому что pyproject.toml ссылается на readme = "README.md".
COPY pyproject.toml README.md ./
COPY app ./app
COPY data ./data
COPY alembic ./alembic
COPY alembic.ini ./

RUN python -m pip install --upgrade pip \
    && python -m pip install --no-cache-dir .

# Непривилегированный пользователь. Каталог /data монтируется volume'ом в compose,
# поэтому права на него выдаём заранее (на случай пустого тома).
RUN groupadd --system --gid 10001 courtdraft \
    && useradd --system --uid 10001 --gid 10001 --create-home --home-dir /home/courtdraft courtdraft \
    && mkdir -p /data/cases/documents \
    && chown -R courtdraft:courtdraft /data /srv/courtdraft

USER courtdraft

EXPOSE 8000

# Безопасные дефолты для локального/compose запуска. Секреты и реальные ключи
# передаются только через environment/env_file, не запекаются в образ.
ENV APP_ENV=development \
    LLM_PROVIDER=mock \
    EMBEDDING_PROVIDER=mock \
    OLLAMA_ENABLED=false \
    STORAGE_DIR=/data/cases \
    DOCUMENTS_DIR=/data/cases/documents

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4).read()"]

CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
