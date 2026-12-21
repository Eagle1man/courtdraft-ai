# Аудит `<answer>` в `staging/drtulu.jsonl`

Дата проверки: 03.12.2026  
Область: только чтение исходных данных, запись только этого отчёта.

## Источник

- Ожидаемый файл: `staging/drtulu.jsonl`
- Фактический статус: **файл не найден**.

Проверки наличия:

- `glob staging/drtulu.jsonl` — не найден.
- `glob **/drtulu.jsonl` — не найден.
- `Get-ChildItem -Recurse -Filter drtulu.jsonl` — пусто.
- Каталог `staging/` в корне репозитория отсутствует (пустой результат `Get-ChildItem staging`).

## Критерии проверки (по запросу)

Для каждой строки/записи, содержащей `<answer>...`:

1. JSON внутри `<answer>` валиден.
2. Присутствуют ключи: `answer`, `citations`, `norms`, `needs_review`, `gaps`.
3. Типы значений корректны (ожидаемо: `answer` — string, `citations` — array, `norms` — array, `needs_review` — boolean, `gaps` — array).
4. Для negative-примеров: `needs_review === true` и `citations === []`.

Контракт подтверждён документацией проекта: `docs/DR_TULU_TOOL_PROTOCOL.md` (финальный `<answer>{json}</answer>`, поля `answer/citations/norms/needs_review/gaps`, negative: `needs_review=true`, `citations=[]`, `gaps`).

## Результат

| Метрика | Значение |
|---|---:|
| Файл найден | нет |
| Строк всего | 0 |
| Записей с `<answer>` | 0 |
| Валидный JSON в `<answer>` | 0 |
| Невалидный JSON в `<answer>` | 0 |
| Ошибки отсутствующих ключей | 0 |
| Ошибки типов | 0 |
| Negative записей | 0 |
| Нарушения negative (`needs_review!=true` или `citations!=[]`) | 0 |
| Прочие ошибки формата | 0 |

## Ошибки

| # | Строка | Тип | Детали |
|---:|---:|---|---|
| 1 | — | `file_missing` | `staging/drtulu.jsonl` отсутствует в рабочем дереве; аудит содержимого не выполнен. |

## Ограничения

- Проверка выполнена только чтением файловой системы; данные не изменялись.
- Поскольку целевой файл отсутствует, проверка валидности `<answer>` не могла быть проведена. Для полного аудита требуется разместить файл по пути `staging/drtulu.jsonl` или указать фактический путь.
