# Импорт судебной практики (Practice RAG)

Инструмент: `backend/scripts/import_practice.py`.

Импортирует **только реальные судебные акты с проверяемым источником**.
Синтетические/примерные акты не создаются: пустой вход даёт `0 импортировано`.

## Вход

Поддерживаются два источника (можно указать один или оба):

- `--input <file>` — JSON-массив объектов или JSONL (один JSON-объект на строку).
- `--bundle <knowledge.json>` — пакет корреспондента `*.knowledge.json`
  (`KnowledgeBundle.practice`).

Для `--bundle` поле `case_ref` берётся из `case_no` (если задано), иначе из `doc_ref`
(обратная совместимость со старыми пакетами).

## Обязательные поля акта

| Поле | Требование |
|---|---|
| `case_ref` | непустая строка (номер/референс дела) |
| `court` | суд |
| `article` | хотя бы одна нормативная ссылка (`ст. ...`) |
| `instance` | инстанция |
| `region` | регион |
| `official` | `true`/`false` |
| `kind` | `FOR_US` / `CONTRA`, иначе `UNKNOWN` (поле обязательно для `--input`) |
| `decision_date` | дата в ISO (`YYYY-MM-DD`) |
| `summary` и/или `text` | непустой текст |

Для `official=true` обязательно:

- `source_url` — `http/https` URL источника;
- хост `source_url` входит в allowlist проекта (из `correspondent/adapters/base.py`)
  или передан через `--allow-host`.

## Валидация и дедупликация

- Отсутствие обязательного поля → запись отклоняется с кодом `missing:<field>`.
- `official=true` без источника → `rejected:unofficial_without_source`.
- Чужой хост источника → `rejected:source_host_not_allowed`.
- Нет allowlist и нет `--allow-host` для official-записи → `rejected:allowlist_required`.
- Дата в будущем → `future:decision_date`.
- Дубликат по ключу `case_ref + decision_date + instance` (внутри входа или уже в индексе)
  → `duplicate`, второй документ не создаётся.
- `article` нормализуется по пробелам/регистру токенов; смысл не переписывается.

## Запуск

Из каталога `backend`:

```powershell
# Проверка без записи в индекс
python -m scripts.import_practice --input acts.jsonl --dry-run --report report.json

# Импорт в коллекцию practice (legal_cases по умолчанию)
python -m scripts.import_practice --input acts.json --allow-host sudact.ru --report report.json

# Импорт из пакета корреспондента
python -m scripts.import_practice --bundle ..\exchange\results\pkg.knowledge.json --dry-run
```

Параметры:

- `--input <file>` — JSON/JSONL.
- `--bundle <file>` — `*.knowledge.json`.
- `--dry-run` — полная валидация и дедуп, без записи в индекс.
- `--report <file>` — JSON-отчёт.
- `--collection <name>` — коллекция Qdrant (по умолчанию `legal_cases`).
- `--limit <N>` — максимум записей.
- `--allow-host <host>` — дополнительный разрешённый хост (можно несколько).

## Забор текстов из списка ссылок

`backend/scripts/fetch_sudact_practice.py` делает один явный проход по
JSONL-списку `{case_id, url}` и пишет import-ready JSONL: паузы между
запросами, капча не обходится, недостающие поля остаются пустыми.

```powershell
cd backend
D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\fetch_sudact_practice.py `
  --sources ..\docs\practice\sudact_sources.jsonl `
  --output ..\artifacts\corpus\sudact_import\sudact_practice_import.jsonl `
  --report ..\artifacts\corpus\sudact_import\sudact_fetch_report.json
```

Фактический прогон по 18 делам и результат импорта описаны в
[`practice/PRACTICE_IMPORT_RESULT.md`](./practice/PRACTICE_IMPORT_RESULT.md).

## Отчёт

`--report` пишет JSON без текстов документов:

```json
{
  "tool": "import_practice/1",
  "dry_run": false,
  "collection": "legal_cases",
  "counts": {
    "parsed": 10,
    "imported": 8,
    "duplicates": 1,
    "rejected": 1,
    "errors": 0
  },
  "issues": [
    {"case_ref": "2-1/2024", "code": "missing:region", "index": 3}
  ]
}
```

Коды причин: `missing:*`, `invalid:*`, `future:decision_date`,
`rejected:unofficial_without_source`, `rejected:source_host_not_allowed`,
`rejected:allowlist_required`, `duplicate`.

## Предупреждение

Импортируются только реальные акты с источником. Поле `official=true`
означает, что источник проверяем (URL на разрешённом хосте). Отсутствие
маркировки/поля не заменяется догадкой; неподтверждённые записи отклоняются.
Տ