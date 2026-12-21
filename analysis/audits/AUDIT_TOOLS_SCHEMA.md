# Аудит схемы tools: `staging/drtulu.jsonl`

| Поле | Значение |
|---|---|
| Дата проверки | 2026-12-03 |
| Целевой файл | `staging/drtulu.jsonl` |
| Режим | Только чтение (файл не найден; отчёт создан по запросу) |
| Каталог отчёта | `analysis/audits/` (существовал; ранее: `AUDIT_DRTULU_ROLES.md`, `AUDIT_ID_UNIQUENESS.md`, `AUDIT_SPLIT_LEAKAGE.md`) |

## Результат

**Файл `staging/drtulu.jsonl` не найден в рабочем дереве.**

Проверка содержимого (ровно 2 tools `search`/`webterminal`, корректность parameters, отсутствие лишних/неизвестных tools) не выполнена, так как отсутствует объект аудита.

## Доказательства поиска

- `glob("staging/drtulu.jsonl")` — совпадений нет.
- `glob("**/*drtulu*")` (рекурсивно) — найдено только: `analysis/audits/AUDIT_DRTULU_ROLES.md`, `docs/COMPLIANCE_DRTULU.md`.
- `Get-ChildItem staging` в корне репозитория — каталог `staging` отсутствует / пуст (код выхода 1).
- Рекурсивный поиск `*.jsonl` (первые 30 результатов) — 30 файлов в `artifacts/`, `backend/data/`, `backend/tests/data/`, `data/`; файлов с именем `drtulu.jsonl` нет.
- Поиск по содержимому/именам `drtulu|search.*webterminal|webterminal.*search` в `*.py,*.md,*.json,*.jsonl,*.yaml,*.yml` — совпадения есть в документации/анализе (`docs/DR_TULU_TOOL_PROTOCOL.md`, `docs/DR_TULU2_PLAN.md`, `analysis/*`), но не указывают на наличие `staging/drtulu.jsonl`.

## Ожидаемая схема tools (справочно, из `docs/DR_TULU_TOOL_PROTOCOL.md`)

Проверяемый контракт по задаче: ровно 2 tools — `search`, `webterminal`.

| Tool | Ожидаемые parameters | required | Лишние/неизвестные |
|---|---|---|---|
| `search` | `query: string` | `["query"]` | не должны присутствовать |
| `webterminal` | `command: string` | `["command"]` | не должны присутствовать |

Допустимый набор имён tools: **ровно** `{search, webterminal}`. Любой другой tool name = лишний/неизвестный.

> Примечание: ожидаемая схема приведена как справочник для повторного аудита; фактическая валидация файла не проводилась.

## Проверяемые критерии (не применены)

| Критерий | Статус | Детали |
|---|---|---|
| Ровно 2 tools: `search`, `webterminal` | N/A | Файл отсутствует |
| `search.parameters` корректны (`query: string`, required) | N/A | Файл отсутствует |
| `webterminal.parameters` корректны (`command: string`, required) | N/A | Файл отсутствует |
| Нет лишних/неизвестных tools | N/A | Файл отсутствует |
| Нет лишних/неизвестных параметров | N/A | Файл отсутствует |

## Счётчики

| Метрика | Значение |
|---:|---:|
| Файлов проверено | 0 |
| Всего строк/записей JSONL | 0 |
| Валидных записей JSON | 0 |
| Невалидных записей JSON | 0 |
| Записей с определением tools | 0 |
| Всего tool definitions найдено | 0 |
| Уникальных имён tools | 0 |
| Tools `search` найдено | 0 |
| Tools `webterminal` найдено | 0 |
| Лишних/неизвестных tools | 0 |
| Записей с некорректными parameters | 0 |
| Ошибок схемы | 0 |

## Ошибки

1. **[MISSING_FILE]** `staging/drtulu.jsonl` отсутствует. Аудит схемы tools невозможен.

## Рекомендация

Разместить `staging/drtulu.jsonl` по ожидаемому пути и повторить аудит: подтвердить ровно 2 tools (`search`, `webterminal`), корректность `parameters`/`required`, отсутствие лишних или неизвестных tools и параметров.
