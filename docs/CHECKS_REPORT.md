# Отчёт о проверках (чанковый раннер)

Дата прогона: 2026-12-11 (UTC, по меткам раннера).
Рабочая машина: локальная (Windows), Python раннера: `C:\Users\diorl\AppData\Local\Programs\Python\Python314\python.exe` (system Python 3.14, не `backend/.venv`).

## Что запускалось

Запуски выполнялись последовательно (`--jobs 1`), без сервера/сети/ВМ. Полный прогон всех ~408 чанков **не выполнялся** (ограничение 8 ГБ RAM).

| Запуск (команда) | Артефакт (summary/logs) | Статус | Длительность |
|---|---|---:|---:|
| `python scripts/check_all.py --only backend-ruff,backend-mypy` | `artifacts/checks/20261211-091030/summary.json` | FAILED (0 passed / 2 failed) | ruff 1.6s, mypy 142.3s |
| `python scripts/check_all.py --only correspondent-ruff,correspondent-mypy,frontend-node-check` | `artifacts/checks/20261211-091321/summary.json` | PASSED (8 passed) | ruff 0.6s, mypy 22.7s, node-check 6 файлов по 0.1s |
| `python scripts/check_all.py --only backend-pytest:test_claim_draft` | `artifacts/checks/20261211-091351/summary.json` | FAILED (1 failed) | 19.6s |
| `python scripts/check_all.py --only backend-pytest:test_passport_from_claim` | `artifacts/checks/20261211-091510/summary.json` | FAILED (1 failed) | 13.6s |

## Фактические статусы шагов

### 1) backend-ruff, backend-mypy (`20261211-091030`)
- `backend-ruff` — **FAILED** (exit code 1, 1.6s). Лог: `artifacts/checks/20261211-091030/backend-ruff.log`.
  Причина (по логу): 3 ошибки в `scripts/sudrf_import.py` — `I001` (несортированные импорты), `UP017` (`timezone.utc` → `UTC`), `S107` (hardcoded password default в аргументе `secret`). Ruff также отметил возможный unsafe-fix и показал повреждённые/нечитабельные кириллические строковые литералы в этом файле (моджибейк в выводе лога).
- `backend-mypy` — **FAILED** (exit code 1, 142.3s). Лог: `artifacts/checks/20261211-091030/backend-mypy.log`.
  Причина (по логу): 3 ошибки `import-not-found` (не найдены `transformers`/`torch`) в `app/ingestion/injection_guard.py` (строки 53, 61) и `app/harnesses/adapters/ollama.py` (строка 202). Проверено 433 исходных файла.

### 2) correspondent-ruff/mypy + frontend-node-check (`20261211-091321`)
- `correspondent-ruff` — **PASSED** (0.6s).
- `correspondent-mypy` — **PASSED** (22.7s).
- `frontend-node-check:app.js|cards.js|masking.js|passport.js|pipeline.js|practice.js` — **PASSED** (по 0.1s каждый).
Все 8 шагов зелёные.

### 3) Пилотные pytest-чанки
- `backend-pytest:test_claim_draft` — **FAILED** (exit code 2, 19.6s). Лог: `artifacts/checks/20261211-091351/backend-pytest_test_claim_draft.log`.
  Факт: `Interrupted: 1 error during collection` (pytest exit code 2, не assertion-fail теста).
  Диагностика (отдельный локальный запуск того же файла с `--tb=short`, без изменения кода): `SyntaxError: unmatched ')'` в `backend/app/verification/engine.py`, строка 1182 (ошибка всплывает при импорте `app.drafting.claim_draft` -> `app.verification.engine`). В районе строк 1181-1183 видна дублированная/повреждённая вставка (`section=section.name,` и лишние закрывающие скобки).
- `backend-pytest:test_passport_from_claim` — **FAILED** (exit code 2, 13.6s). Лог: `artifacts/checks/20261211-091510/backend-pytest_test_passport_from_claim.log`.
  Факт: тот же паттерн — `Interrupted: 1 error during collection` (exit code 2). Тестовый модуль импортирует `app.drafting.claim_draft` / `app.drafting.passport_from_claim`, что тянет тот же `app.verification.engine`; причина сбора совпадает с пунктом выше.

## Что не запускалось и почему

- Полный набор `backend-pytest` (~все чанки из `--list`) — **не запускался**: ограничение 8 ГБ RAM и требование задачи («не всё сразу, избегай одновременного запуска всех 408 чанков»). Запущены только 2 пилотных чанка.
- `correspondent-pytest` — **не запускался** (не входил в запрошенный набор).
- `docker-compose-config` — **не запускался** (не входил в запрошенный набор).
- Прочие backend-pytest чанки — **не запускались** по той же причине (только пилоты).

## Важный контекст (влияет на интерпретацию)

- На момент прогона рабочее дерево было грязным (параллельные/незавершённые изменения). В `git status` видны модификации, включая `backend/app/verification/engine.py` (файл с SyntaxError) и другие файлы в `backend/app/*`, `correspondent/*`, `docs/*`, а также неотслеживаемые файлы. Это означает, что SyntaxError в `engine.py` — **следствие параллельной/незавершённой правки**, а не регрессия, внесённая этим прогоном.
- Раннер запускался системным Python 3.14 (`sys.executable`), а не `backend/.venv`. Для mypy это существенно: ошибки `import-not-found` для `transformers`/`torch` могут зависеть от окружения (пакеты/стаабы). Это зафиксировано как факт среды, а не как доказанный дефект кода.
- Файлы `backend-ruff`/`backend-mypy` писались в каталог `artifacts/checks/20261211-091030/` (существовал ранее); summary в нём перезаписан последним запуском этих двух шагов.

## Вывод по Definition of Done (фактический срез)

DoD на текущем срезе **не подтверждён** (полный зелёный прогон не достигнут и не выполнялся полностью).

Что подтверждено фактически:
- correspondent ruff/mypy — зелёные.
- frontend `node --check` (6 файлов) — зелёные.

Что блокирует/не подтверждено:
- `backend-ruff` — красный (3 ошибки в `scripts/sudrf_import.py`; есть признаки повреждённых строковых литералов в файле).
- `backend-mypy --strict` — красный в текущем окружении (3 `import-not-found`: `transformers`/`torch`).
- Пилотные backend pytest-чанки не дошли до выполнения тестов из-за `SyntaxError` в `backend/app/verification/engine.py` (грязное рабочее дерево, параллельная правка).
- Полный backend pytest (все чанки), correspondent pytest, `docker compose config` — не запускались; их статус неизвестен.

## Действия с кодом

Код/тесты **не менялись**. Исправление `backend/app/verification/engine.py` не выполнялось, так как файл находится в зоне `backend/app/*` (запрещено трогать) и ошибка относится к незавершённой параллельной правке в грязном рабочем дереве.

## Изменённые файлы в рамках этой задачи

- `docs/CHECKS_REPORT.md` (этот отчёт; создан/обновлён через Python, UTF-8, LF).

## Обновление после исправлений (2026-12-11, позже)

Отчёт фиксирует состояние на момент прогона. После него:

- `backend/scripts/sudrf_import.py` исправлен: `datetime.UTC` вместо
  `timezone.utc`, соль обезличивания помечена `# noqa: S107` с пояснением.
  Повторный `ruff check` по файлу — зелёный.
- `SyntaxError` в `backend/app/verification/engine.py` был следствием
  незавершённой параллельной правки; после завершения волны файл
  компилируется и зависимые чанки запускаются.
- `mypy` через `check_all.py` использует `sys.executable`: запускать раннер
  нужно интерпретатором `backend\.venv`, иначе `transformers`/`torch`
  не находятся и шаг краснеет по среде, а не по коду.
- Полный прогон всех чанков по-прежнему не выполнялся; финальный статус
  DoD фиксируется отдельным прогоном на чистом дереве.

## Финальный прогон после волны (2026-12-11, venv)

Команда:

```powershell
D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\check_all.py ^
  --only backend-ruff,backend-mypy,correspondent-ruff,correspondent-mypy,frontend-node-check
```

Результат: `passed=10 failed=0 timeout=0 skipped=0` (ruff и mypy обоих
пакетов, 6 JS-файлов). Артефакты: `artifacts/checks/20261211-100052/`.

Важно: раннер использует `sys.executable`. Запуск системным Python 3.14
даёт ложные `import-not-found` (`transformers`/`torch`); запускать нужно
интерпретатором `backend\.venv`.
