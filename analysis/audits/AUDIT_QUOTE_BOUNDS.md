# Аудит границ quote (span/start/end)

| Поле | Значение |
|---|---|
| Дата проверки | 2026-12-03 |
| Режим | Только чтение (исходные данные не изменялись) |
| Целевые данные | `staging/trajectories_normalized/*.jsonl` |
| Справочник позиций | `pilot/cases/<case>.json` |

## Результат

**Аудит заблокирован: целевые файлы отсутствуют в рабочем дереве.**

Проверка совпадения `span/start/end` с позицией `quote` в `pilot/cases/<case>.json` не выполнена, так как нет входных записей.

## Область проверки

| Путь / паттерн | Существует | Файлов |
|---|---:|---:|
| `staging/trajectories_normalized/*.jsonl` | нет | 0 |
| `pilot/cases/*.json` | нет | 0 |
| `analysis/audits/` | да (существовал до отчёта) | — |

## Доказательства поиска (только чтение)

- `glob("staging/trajectories_normalized/*.jsonl")` — совпадений нет.
- `glob("pilot/cases/*.json")` — совпадений нет.
- `glob("**/*trajectories*normalized*.jsonl")` — совпадений нет.
- Рекурсивный поиск каталогов `staging` / `pilot` — не найдены.
- Рекурсивный поиск `*.jsonl` (40 первых) — файлы траекторий `staging/trajectories_normalized` отсутствуют; найдены другие JSONL в `artifacts/`, `backend/data/`, `backend/tests/data/`, `data/`.
- Рекурсивный поиск `*.json`, путь содержит `pilot|cases` — найдено только `data/cases/eir/EIR-COST-1.0.approval.json`, `site/demo/cases.json` (не `pilot/cases/<case>.json`).
- `grep` по `*.jsonl` на паттерн `"span"/"start"/"end"` рядом с `"quote"` — совпадений нет.
- `analysis/TRAJECTORY_LEGAL_REVIEW.md` (2026-12-03) уже фиксирует отсутствие `staging/trajectories_normalized/*.jsonl`.

## Проверяемые критерии (не применены)

| Критерий | Статус | Детали |
|---|---|---|
| Наличие полей `span/start/end` в записи | N/A | Нет входных JSONL |
| `span/start/end` совпадают с позицией `quote` в `pilot/cases/<case>.json` | N/A | Нет входных JSONL и нет `pilot/cases/<case>.json` |
| Отсутствие полей `span/start/end` отмечено | N/A | Нет записей для разметки |

## Счётчики

| Метрика | Значение |
|---:|---:|
| Файлов `staging/trajectories_normalized/*.jsonl` | 0 |
| Записей проверено | 0 |
| Записей с `span/start/end` | 0 |
| Записей без `span/start/end` (отмечено) | 0 |
| Совпадений границ с `pilot/cases/<case>.json` | 0 |
| Несовпадений границ (invalid) | 0 |
| Ошибок чтения/парсинга | 0 |

## Invalid count

**Invalid count: 0** (проверка неприменима — входные данные отсутствуют; невалидных записей не обнаружено, так как записей нет).

## Рекомендация

После появления `staging/trajectories_normalized/*.jsonl` и `pilot/cases/<case>.json` повторить аудит: для каждой записи с `quote` и полями `span/start/end` проверить, что `case.json[start:end]` (или эквивалентный срез по схеме span) соответствует `quote`; записи без `span/start/end` явно помечать как `MISSING_BOUNDS`.
