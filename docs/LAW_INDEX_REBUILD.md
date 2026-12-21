# Переиндексация корпуса норм (`rebuild_laws_index.py`)

Инструмент перестраивает коллекцию `legal_laws` в Qdrant из корпуса норм в формате JSONL
(`artifacts/corpus/official-unverified/rag/laws.jsonl`).

Скрипт: `backend/scripts/rebuild_laws_index.py`.

## Что делает

- читает corpus JSONL;
- проверяет битые JSON-строки и обязательные поля (`code`, `article`, `text`);
- считает строки корпуса, уникальные статьи и ожидаемое число чанков;
- строит эмбеддинги через фабрику приложения (`build_embedding_provider`) и пишет в Qdrant через `index_law_chunks`;
- поддерживает `--dry-run` (без записи), `--verify` (сверка ожидаемых чанков с точками коллекции), `--recreate` (очистка коллекции перед записью);
- пишет JSON-отчёт без текстов норм (`--report`).

Скрипт не скачивает данные, не вызывает Ollama напрямую и не использует облачные модели. Фактический провайдер
эмбеддингов определяется настройками (`EMBEDDING_PROVIDER`).

## Команды

Запускать из `backend/` (как и другие backend-скрипты проекта):

```powershell
cd D:\courtdraft-ai-t1079\backend

# Проверка корпуса без записи в индекс
D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\rebuild_laws_index.py `
  --corpus ..\artifacts\corpus\official-unverified\rag\laws.jsonl `
  --mode memory `
  --dry-run `
  --report ..\artifacts\law_index_rebuild_report.json `
  --json

# Переиндексация (режим Qdrant берётся из .env/QDRANT_MODE, если --mode не задан)
D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\rebuild_laws_index.py `
  --corpus ..\artifacts\corpus\official-unverified\rag\laws.jsonl `
  --report ..\artifacts\law_index_rebuild_report.json

# Переиндексация с полной очисткой коллекции legal_laws
D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\rebuild_laws_index.py `
  --corpus ..\artifacts\corpus\official-unverified\rag\laws.jsonl `
  --recreate

# Только/после индекса: сверка ожидаемых чанков и точек в коллекции
D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\rebuild_laws_index.py `
  --corpus ..\artifacts\corpus\official-unverified\rag\laws.jsonl `
  --verify
```

Полезные флаги:

- `--corpus PATH` — путь к JSONL корпусу (по умолчанию `artifacts/corpus/official-unverified/rag/laws.jsonl`).
- `--mode local|memory|server` — режим Qdrant; по умолчанию берётся из `.env` / `QDRANT_MODE`.
- `--batch-size N` — размер батча индексации (по умолчанию 32).
- `--dry-run` — ничего не пишет в Qdrant.
- `--verify` — сравнивает ожидаемое число чанков с количеством точек в коллекции.
- `--recreate` — удаляет и пересоздаёт коллекцию `legal_laws` перед записью.
- `--report PATH` — JSON-отчёт (без текстов норм).
- `--json` — печать отчёта в stdout.

## Коды возврата

- `0` — успешно (и при `--verify` расхождений нет).
- `3` — `--verify` обнаружил расхождение (ожидаемые чанки != точки в коллекции).
- `2` — ошибка входа (нет файла, битая JSON-строка, отсутствуют обязательные поля, пустой корпус, ошибка чтения).

## Идемпотентность

Повторный запуск без `--recreate` не размножает точки: `chunk_id` детерминирован (`{code}:art{article}:{order}`),
а `VectorStore.upsert` использует детерминированный point id от `chunk_id`.

`--recreate` нужен, когда корпус уменьшился/изменился так, что старые точки должны быть удалены. В этом режиме
коллекция `legal_laws` пересоздаётся перед индексацией.

## Порядок «импорт → переиндексация → law_coverage → поиск»

1. **Импорт норм в корпус** (offline, strict):

```powershell
cd D:\courtdraft-ai-t1079\backend
D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\import_laws.py `
  --input D:\data\gk_official.jsonl `
  --corpus ..\artifacts\corpus\official-unverified\rag\laws.jsonl `
  --report ..\artifacts\import_laws_report.json
```

2. **Переиндексация RAG-коллекции**:

```powershell
D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\rebuild_laws_index.py `
  --corpus ..\artifacts\corpus\official-unverified\rag\laws.jsonl `
  --recreate `
  --verify `
  --report ..\artifacts\law_index_rebuild_report.json
```

3. **Проверка покрытия критичных норм**:

```powershell
D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\law_coverage.py --json
```

4. **Поиск/контекст** — через приложение (RAG над `legal_laws`) после того, как индекс и покрытие проверены.
   Для smoke-проверки поиска используйте существующие диагностические скрипты/тесты проекта в MOCK/LOCAL режиме.

## Ограничения MOCK-эмбеддингов

- MOCK-эмбеддинги детерминированы и годятся для тестов пайплайна, идемпотентности и проверки индексации.
- MOCK **не даёт осмысленного семантического поиска**: близость векторов не отражает юридическую релевантность.
- Для реальной проверки качества поиска нужен локальный embedding provider (`EMBEDDING_PROVIDER=local`, модель через `.env`)
  и локальный Qdrant (`QDRANT_MODE=local/server` по конфигурации стенда).
- Режим/модель не зашиваются в код; переключение только через `.env` / настройки.
