# M5: Core API и аутентификация

## Режимы

- `AUTH_MODE=off` (по умолчанию): все существующие эндпоинты и интерфейс
  работают без токенов. `/api/auth/*` возвращают 409 — это честно говорит,
  что защиты нет, и не ломает демо.
- `AUTH_MODE=local`: JWT HS256, роли `admin / lawyer / viewer`, аудит и
  ограничение частоты. Секрет только из `SESSION_SECRET` в `.env`, не менее
  32 символов; пустой или короткий секрет при local — ошибка конфигурации.
  `SECRET_KEY` не используется для подписи токенов.

## Токены

`POST /api/auth/bootstrap` создаёт первого admin, только если таблица
пользователей пуста и разрешён `AUTH_ALLOW_BOOTSTRAP_ADMIN`.
`POST /api/auth/login` отдаёт access (15 мин) и refresh (7 дней); refresh
хранится в `user_sessions` хешем, `POST /api/auth/refresh` ротирует пару —
старый refresh после этого недействителен.

Роли в БД остаются строкой, не Enum — переносимость SQLite/PostgreSQL.

## Эндпоинты (/api)

| Метод | Путь | Права |
|---|---|---|
| POST | `/auth/bootstrap`, `/auth/login`, `/auth/refresh` | — (только local, иначе 409) |
| GET/POST | `/cases`, `/cases/{id}` | чтение — все, создание — admin/lawyer |
| POST | `/cases/{id}/messages` | SSE, admin/lawyer |
| POST | `/agents/run` | admin/lawyer, 201 + `run_id` |
| GET | `/runs/{id}` | авторизованный пользователь |
| POST | `/search` | admin/lawyer (в off-режиме — все), citation + статус источника |
| POST | `/documents/render` | admin/lawyer, DOCX по ГОСТ Р |
| GET | `/health`, `/manifest`, `/ready` | без токена |
| POST/GET | `/hitl/runs`, `/hitl/runs/{id}` | admin/lawyer, пауза перед генерацией |
| GET | `/audit?verify_chain=true` | только admin |

Ошибки: 401 без/по неверному токену, 403 при нехватке роли, 404 для
неизвестного дела/прогона, 422 при невалидных полях, 429 при лимите.

## Аудит

`data/audit/audit.jsonl` — append-only: каждая запись содержит `seq`, `ts`,
`actor`, `role`, `action`, `case_id`/`run_id`, `status`, `prev_hash`, `hash`.
`hash = sha256(canonical_json(record без hash))`. `verify()` построчно
проверяет цепочку; подмена средней строки даёт `ok=false` и `broken_at`.
В файл не попадает текст документа — только идентификаторы и статусы.
Каталоги `data/runs/` и `data/audit/` в `.gitignore`.

Ограничение MVP: в off-режиме RBAC не проверяется, поэтому не выставлять
сервис в LAN без `AUTH_MODE=local`.
