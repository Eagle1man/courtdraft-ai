# Аудит длин токенов: `staging/drtulu.jsonl`

| Поле | Значение |
|---|---|
| Дата проверки | 2026-12-03 |
| Целевой файл | `staging/drtulu.jsonl` |
| Токенизатор | `allenai/DR-Tulu2-4B` (запрошен) |
| Окружение | backend venv, `HF_HUB_DISABLE_XET=1` (запрошено) |
| Режим | Только чтение |

## Результат

**Аудит не выполнен: файл `staging/drtulu.jsonl` отсутствует в рабочем дереве.**

Подсчёт длин токенов, статистики (min/p50/p95/max), порогов `>2560`/`>3200` и количества строк, которые будут обрезаны, невозможен без исходного файла.

## Доказательства поиска файла

- `glob("**/drtulu.jsonl")` — совпадений нет.
- `Get-ChildItem -Recurse -Filter '*drtulu*' -File` — найден только `docs/COMPLIANCE_DRTULU.md` и `analysis/audits/AUDIT_DRTULU_ROLES.md`; файла данных `drtulu.jsonl` нет.
- `Get-ChildItem staging -ErrorAction SilentlyContinue` — каталог `staging` в корне отсутствует/пуст.
- `Get-ChildItem -Directory -Filter '*staging*' -Recurse` — каталогов `staging` не найдено.
- Поиск по содержимому/именам в репозитории (`grep drtulu\.jsonl`) — упоминания есть только в аудит-отчётах (`analysis/audits/AUDIT_DRTULU_ROLES.md`, `analysis/audits/AUDIT_ID_UNIQUENESS.md`), где также зафиксировано отсутствие файла.

## Проверка окружения (backend venv)

Проверены типовые пути:

| Путь | Существует |
|---|---:|
| `backend/.venv/Scripts/python.exe` | нет |
| `backend/venv/Scripts/python.exe` | нет |
| `.venv/Scripts/python.exe` | нет |

При наличии файла для точного подсчёта требуется доступный Python из backend venv с установленными зависимостями токенизации (`transformers`/`tokenizers`) и доступом к токенизатору `allenai/DR-Tulu2-4B` (или его локальному кэшу), запуск с `HF_HUB_DISABLE_XET=1`.

## Запрошенные метрики

| Метрика | Значение |
|---|---:|
| Всего строк | N/A (файл отсутствует) |
| min tokens | N/A |
| p50 tokens | N/A |
| p95 tokens | N/A |
| max tokens | N/A |
| Строк с длиной > 2560 | N/A |
| Строк с длиной > 3200 | N/A |
| Строк, которые будут обрезаны | N/A (не задан порог обрезки; при порогах 2560/3200 см. строки выше после появления файла) |

## Ошибки

1. **[MISSING_FILE]** `staging/drtulu.jsonl` отсутствует — подсчёт токенов невозможен.
2. **[ENV_NOT_FOUND]** Backend venv не найден по проверенным стандартным путям — запуск токенизации в запрошенном окружении не подтверждён.

## Что нужно для повторного аудита

1. Разместить `staging/drtulu.jsonl` в ожидаемом пути.
2. Указать/подготовить backend venv с Python и пакетами для токенизации.
3. Повторить подсчёт командой в backend venv с `HF_HUB_DISABLE_XET=1`, используя токенизатор `allenai/DR-Tulu2-4B`.
4. Зафиксировать фактический порог обрезки (если он отличается от 2560/3200) и пересчитать количество обрезаемых строк.
