# Реальная практика: что импортировано (2026-12-11)

## Источник

Список дел — файл пользователя `19.11/Источники-новых-дел.xlsx` (18 дел:
`real-11` … `real-28`). Ссылки сохранены в репозитории как публичный список
источников: [`docs/practice/sudact_sources.jsonl`](./sudact_sources.jsonl).
Тексты решений в git не попадают.

## Как забирали

`backend/scripts/fetch_sudact_practice.py` — один явный проход по списку:

- только GET, один запрос на URL, пауза `--delay` (по умолчанию 1 с);
- капча/блокировка не обходятся: запись уходит в отчёт как `captcha`;
- ничего не выдумывается: если поле не найдено в тексте — оно пустое;
- выход — JSONL формата `scripts/import_practice.py`.

```powershell
cd backend
D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\fetch_sudact_practice.py `
  --sources ..\docs\practice\sudact_sources.jsonl `
  --output ..\artifacts\corpus\sudact_import\sudact_practice_import.jsonl `
  --report ..\artifacts\corpus\sudact_import\sudact_fetch_report.json
```

## Результат забора

- `total=18`, `fetched=18`, `issues=0` (см. `artifacts/corpus/sudact_import/sudact_fetch_report.json`).
- У всех 18 дел заполнены `case_ref`, `court`, `region`, `decision_date`,
  `source_url`, минимум одна статья.
- Суд и регион берутся из шапки страницы («Суд (регион) — Категория»),
  дата — из заголовка, номер дела — из «Дело № …».

## Импорт в Practice RAG

```powershell
cd backend
$env:QDRANT_MODE='local'; $env:QDRANT_PATH='data/qdrant/civil'; $env:EMBEDDING_PROVIDER='mock'
D:\courtdraft-ai\backend\.venv\Scripts\python.exe -m scripts.import_practice `
  --input ..\artifacts\corpus\sudact_import\sudact_practice_import.jsonl `
  --allow-host sudact.ru --allow-host zakonrf.info `
  --report ..\artifacts\corpus\sudact_import\import_report.json
```

Факт: `parsed=18`, `imported=18`, `duplicates=0`, `rejected=0`, `errors=0`.
Повторный импорт того же набора даёт `duplicates=18` (дедуп по
`case_ref + decision_date + instance` работает).

## Что лежит в индексе

`data/qdrant/civil` (локально, в git не попадает): коллекция `legal_cases`,
**18 дел → 196 чанков**. Проверено чтением payload: `case_ref`, `court`,
`region`, `decision_date`, `article`, `official=true`, `source_url` на месте.

## Ограничения (честно)

- Эмбеддинги при локальном импорте — `mock` (детерминированный хеш). Для
  осмысленного поиска на стенде нужен `EMBEDDING_PROVIDER=local` (bge-m3).
- `kind` = `UNKNOWN`: скрипт не угадывает «за/против» по тексту решения.
- Это **практика судов общей юрисдикции** (18 гражданских дел). Пленумы и
  обзоры в `legal_cases` не попадают — они не «дела».
- Практика — персональные данные: индекс и выгрузки хранятся только локально
  (`data/`, `artifacts/` в `.gitignore`).

## Точечный импорт только 2 записей `zakonrf.info` (без полного прогона)

Использовать, когда в общем JSONL уже есть импортированные записи, а нужно догрузить только отклонённые по host.

Dry-run (без записи в Qdrant, но с проверкой allowlist/валидации; выполнять в maintenance window, если `QDRANT_PATH` локальный и занят backend):

```powershell
cd backend
$env:QDRANT_MODE='local'; $env:QDRANT_PATH='data/qdrant/civil'; $env:EMBEDDING_PROVIDER='local'
D:\courtdraft-ai\backend\.venv\Scripts\python.exe -m scripts.import_practice `
  --input ..\artifacts\corpus\sudact_import\sudact_practice_import.jsonl `
  --allow-host sudact.ru --allow-host zakonrf.info `
  --only-source-host zakonrf.info `
  --dry-run `
  --report ..\artifacts\corpus\sudact_import\import_report_zakonrf_only_dry_run.json
```

Реальный импорт (только после dry-run с ожидаемым результатом, в maintenance window):

```powershell
cd backend
$env:QDRANT_MODE='local'; $env:QDRANT_PATH='data/qdrant/civil'; $env:EMBEDDING_PROVIDER='local'
D:\courtdraft-ai\backend\.venv\Scripts\python.exe -m scripts.import_practice `
  --input ..\artifacts\corpus\sudact_import\sudact_practice_import.jsonl `
  --allow-host sudact.ru --allow-host zakonrf.info `
  --only-source-host zakonrf.info `
  --report ..\artifacts\corpus\sudact_import\import_report_zakonrf_only.json
```

Примечания:
- `--allow-host zakonrf.info` обязателен для official-записей с этого домена (дефолтный allowlist не ослабляется).
- `--only-source-host zakonrf.info` фильтрует записи по домену/поддомену (`www.zakonrf.info` подходит) после валидации и до эмбеддингов/записи.
- Для ещё более узкого отбора можно добавить `--only-case-ref "<номер дела>"` (repeatable).
- Перед реальным импортом на локальном Qdrant остановить backend, использующий тот же `QDRANT_PATH`; после импорта — запустить и проверить `/api/health`.
