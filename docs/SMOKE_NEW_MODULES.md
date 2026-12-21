# Smoke: новые модули (MOCK)

Локальный смоук-проверка связки новых модулей без ВМ, без сети и без реальных моделей.

Скрипт: `backend/scripts/smoke_new_modules.py`  
Тесты: `backend/tests/test_smoke_new_modules.py`

## Что проверяется

Сценарий поднимает приложение в процессе через `httpx.ASGITransport` с `MOCK`-настройками и временной SQLite (как существующие e2e-скрипты). Реальная LLM/эмбеддинги не используются.

| Шаг | Проверка | Ожидание |
|---|---|---|
| `health` | `GET /api/health` | `200`, общий статус `OK` или `DEGRADED`, без `ERROR` по обязательным компонентам |
| `create_case` | `POST /api/cases` | `201`, возвращён `case_id` |
| `cards_list` | `GET /api/cards` | `200`, валидный JSON-список (может быть пустым) |
| `practice_judge` | `GET /api/practice/judge` | `200`, валидный ответ со статистикой (`total`, `judge_matched`, `articles`, `instances`); пустой результат допустим. Используются фактические параметры API: `court` (обязательный), `judge`, `article` |
| `criminal_analyze_refusal` | `POST /api/criminal/cases/{id}/analyze` | любой корректный ответ без `500` (при `criminal_enabled=false` ожидается `404` «модуль выключен») |
| `bridge_build_task` | `correspondent_bridge.py build-task` | код `0`, создан подписанный `task.json` ненулевого размера во временном каталоге |
| `bridge_status` | `correspondent_bridge.py status` | код `0`, JSON-статус по временному exchange |

Смоук не передаёт тексты документов в отчёт и не логирует содержимое дел.

## Запуск

Из каталога `backend`:

```powershell
D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\smoke_new_modules.py
```

С JSON-отчётом:

```powershell
D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\smoke_new_modules.py --json ..\artifacts\smoke\new_modules.json
```

Код возврата: `0` — все шаги PASS, `2` — есть FAIL.

## Как читать отчёт

JSON-отчёт (`artifacts/smoke/new_modules.json`) содержит:

- `mode` — всегда `MOCK`;
- `started_at` / `finished_at` — время запуска;
- `steps[]` — результат каждого шага: `name`, `passed`, `status_code`, `detail`, `data` (только безопасные ключевые поля, без текстов документов);
- `summary` — `total`, `passed`, `failed`, `result` (`PASS`/`FAIL`).

Быстрая проверка: `summary.result == "PASS"` и `summary.failed == 0`.

## Что смоук НЕ проверяет

- **Качество юридического текста** и корректность выводов — это eval/gold (`docs/gold-site/`, eval-скрипты, acceptance).
- Реальную работу LLM/эмбеддингов, Ollama, GPU, внешний RAG/поиск.
- Полный пользовательский UI end-to-end в браузере (смоук проверяет API-контракт и живость маршрутов).
- Сетевые интеграции, ВМ, SSH, внешние источники.
- Бизнес-корректность карточек/практики на реальных данных (только отсутствие 500 и валидная форма ответа).

## Ограничения

- `practice_judge` проверяет фактический контракт маршрута (`court`, `judge`, `article`); поле `judge_key` в API не используется.
- Уголовный смоук проверяет корректный отказ/ответ без 500; полноценный анализ требует включённого контура, дела `criminal` и документов.
- `correspondent_bridge` проверяется только безопасными локальными командами `build-task` и `status` на временном exchange (без ingest в боевой RAG).
