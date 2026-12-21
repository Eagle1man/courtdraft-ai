# Проверки Definition of Done (8 ГБ RAM)

`scripts/check_all.py` — единый чанкованный раннер проверок для машины разработки
с ограниченной памятью. Он не запускает сервер, не ходит в сеть и не трогает ВМ.

## Зачем

Полный `pytest` одним процессом вместе с другими тяжёлыми процессами на машине
8 ГБ может завершиться `MemoryError`. Раннер режет pytest на отдельные чанки
(по одному тест-файлу на процесс), ставит таймаут на каждый шаг и сохраняет
логи, чтобы упавший чанк было видно отдельно.

## Запуск

Из корня репозитория, используя Python окружения backend:

```powershell
cd D:\courtdraft-ai-t1079
D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\check_all.py --list
D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\check_all.py
```

Полезные режимы:

```powershell
# Только выбранные шаги/группы
python scripts/check_all.py --only backend-ruff,backend-mypy

# Пропустить шаги
python scripts/check_all.py --skip docker-compose-config,frontend-node-check

# Один конкретный pytest-чанк
python scripts/check_all.py --only backend-pytest:test_api_health

# Явный таймаут (секунды)
python scripts/check_all.py --timeout 300 --pytest-timeout 300
```

Параметры:

- `--list` — показать план шагов и выйти.
- `--only` — запустить только указанные id/группы (через запятую).
- `--skip` — пропустить указанные id/группы.
- `--timeout` — таймаут обычного шага (ruff/mypy/node/docker), по умолчанию 300 с.
- `--pytest-timeout` — таймаут одного pytest-чанка, по умолчанию 300 с.
- `--maxfail` — `--maxfail` для каждого pytest-чанка, по умолчанию 5.
- `--jobs` — только `1` (последовательный режим, безопасный по памяти).
- `--logs-dir` — свой каталог для логов/summary.

## Набор шагов

План строится автоматически по репозиторию:

- `backend-ruff` — `ruff check app tests scripts` в `backend/`.
- `backend-mypy` — `mypy app --strict` в `backend/`.
- `backend-pytest:<test_file>` — по одному чанку на `backend/tests/test_*.py`.
- `correspondent-ruff` — `ruff check .` в `correspondent/`.
- `correspondent-mypy` — `mypy .` в `correspondent/`.
- `correspondent-pytest:<test_file>` — по одному чанку на `correspondent/tests/test_*.py`.
- `frontend-node-check:<file.js>` — `node --check` для каждого `frontend/*.js`.
- `docker-compose-config` — `docker compose config -q`, только если compose-файл есть.

Если `node` или `docker` не установлены, соответствующий шаг помечается `skipped`
с причиной, а не падает всем прогоном. Отсутствие compose-файла просто убирает
шаг `docker-compose-config` из плана.

## Логи и summary

Каждый запуск создаёт каталог:

```text
artifacts/checks/<YYYYMMDD-HHMMSS>/
  summary.json
  backend-ruff.log
  backend-pytest_test_api_health.log
  ...
```

`summary.json` содержит только метаданные запуска (без содержимого исходников):

- `overall` — `passed` или `failed`;
- `started_at` / `finished_at` — UTC-время;
- `selection` — какие `--only/--skip` применялись;
- `counts` — сколько `passed/failed/timeout/skipped`;
- `steps[]` — для каждого шага: `id`, `group`, `status`, `exit_code`,
  `duration_s`, `log_file`, `cmd`, `cwd`, `reason`.

Код возврата скрипта: `0` если нет `failed/timeout`, иначе `2`.

## Как читать результат

1. Смотреть итоговую строку `passed=... failed=... timeout=... skipped=...`.
2. Если есть `FAIL`/`TIME`, открыть соответствующий `.log` из `logs: ...`.
3. Для быстрого повтора только упавшего места использовать `--only <step-id>`.

Пример:

```powershell
python scripts/check_all.py --only backend-pytest:test_api_health
```

## Если снова MemoryError

1. Не запускать весь `pytest` одним процессом.
2. Перезапустить только проблемный чанк: `--only backend-pytest:<имя_файла>`.
3. Закрыть тяжёлые приложения (браузер, IDE индексаторы, лишние терминалы).
4. Убедиться, что используется `--jobs 1` (это значение по умолчанию).
5. Если падает конкретный большой тест-файл, запустить его отдельно с
   `-vv --maxfail=1` и проверить, не держит ли тест большие объекты в памяти.
6. Для диагностики памяти использовать `python scripts/memory_report.py`.
