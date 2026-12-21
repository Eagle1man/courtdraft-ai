# API contracts (OpenAPI)

Проверочный тест: `backend/tests/test_openapi_contracts.py` (ASGI/TestClient, без БД).

Запуск:

- `cd backend && D:\courtdraft-ai\backend\.venv\Scripts\python.exe -m pytest tests\test_openapi_contracts.py -q --maxfail=5`

## Базовые точки

- OpenAPI JSON: `GET /openapi.json` (FastAPI).
- Swagger UI: `/docs`.
- Сборка приложения: `app.main.create_app(settings)`; роутеры подключаются в `app/main.py`.

## Ключевые эндпоинты

| Метод | Путь | Назначение | Успех | Ошибки (факт) |
|---|---|---|---|---|
| GET | `/api/health` | Проверка состояния | 200 `HealthResponse` | - |
| GET | `/api/cases` | Список дел | 200 `CaseListOut` | 422 невалидный query, 503 при недоступности БД (зависимость `get_session`) |
| POST | `/api/cases` | Создать дело | 201 `CaseOut` | 409 конфликт, 422 невалидный payload, 503 БД |
| POST | `/api/cases/{case_id}/documents` | Зарегистрировать документ (мета) | 201 `DocumentOut` | 403/404/409/422/503 |
| GET | `/api/cards` | Список карточек (фильтры `case_id`, `type`, `status`) | 200 `CardOut[]` | 503 БД |
| POST | `/api/cards` | Создать карточку | 201 `CardOut` | 422 невалидный payload, 503 БД |
| GET | `/api/cards/{card_id}` | Карточка по id | 200 `CardOut` | 404, 503 БД |
| POST | `/api/cards/{card_id}/action` | Действие confirm/edit/reject/link/flag | 200 `CardOut` | 404, 409 (конфликт состояния), 422 (невалидный payload), 503 БД |
| GET | `/api/cards/{card_id}/graph` | Карточка + связи | 200 `CardGraphOut` | 404, 503 БД |
| GET | `/api/practice/judge` | Статистика практики по суду/судье (совместимость; предпочтителен POST) | 200 `JudgePracticeResponse` (опорные неполные ответы) | 422 невалидные query |
| POST | `/api/practice/judge` | Статистика практики по суду/судье (предпочтительно: ФИО в JSON-теле, не в URL) | 200 `JudgePracticeResponse` | 422 невалидное тело |
| POST | `/api/criminal/cases/{case_id}/analyze` | Криминальный AI-анализ (только для криминального контура) | 200 результат анализа | 404 (нет дела/контур отключён), 409 (не criminal или нет текстов), 503 (vault/БД недоступны) |

## `/api/practice/judge` (контракт)

Параметры query (фактическая сигнатура `app/api/routes/practice.py`):
- `court` — **обязательный** (`string`, min_length=1, max_length=300).
- `judge` — необязательный (`string`, default `""`).
- `article` — необязательный (`string`, default `""`).
- `year_from` — необязательный (`integer|null`, ge=1900, le=2100).
- `year_to` — необязательный (`integer|null`, ge=1900, le=2100).

Поведение:
- При `year_from > year_to` возвращается 422.
- При пустом/неизвестном источнике сервис возвращает 200 с пустым валидным ответом (`total=0`, `disclaimer` заполнен, `empty_reason` задан) — fail-open.
- Схема ответа: `JudgePracticeResponse` (`app/schemas/practice.py`). Поля контракта присутствуют в схеме всегда: `court`, `judge`, `judge_matched`, `article`, `year_from`, `year_to`, `total`, `outcomes`, `outcome_reported`, `appeal`, `appeal_reported`, `motivations`, `items`, `disclaimer`, `empty_reason`, `notes`.

## Карточки (`/api/cards`)

Схемы: `app/cards/schemas.py` (`CardOut`, `CardGraphOut`, `CardCreate`, `CardActionIn`).

Поля `CardOut`, используемые фронтендом `frontend/pipeline.js`:
- `id`, `type`, `title`, `status`, `priority`, `created`, `data`, `source_refs`, `links`, `needs_check`.

Конфликтные ситуации:
- `confirm` без `source_refs` -> 409.
- `reject` без `payload.reason` -> 422.
- `link` без `payload.to` -> 422.
- Несуществующая карточка/дело -> 404.

## Криминальный контур

- Роутер: `app/api/routes/criminal.py`, префикс `/api/criminal`.
- Подключение: роутер монтируется при `product_profile=criminal` или `criminal_enabled=true` (`app/main.py`). При не подключённом контуре путь отсутствует в OpenAPI и даёт штатный 404 FastAPI.
- При подключённом роутере и `criminal_enabled=false` эндпоинт возвращает 404 (`"Криминальный контур отключён"`).
- Документированные коды ошибок для `POST /api/criminal/cases/{case_id}/analyze`: 200/404/409/503/422.

## Соответствие схеме (фактическое)

- `POST /api/criminal/cases/{case_id}/analyze` возвращает 404/409/503 и эти ответы задекларированы в OpenAPI (`responses={404,409,503}` в декораторе роута).
- Контракт фиксируется тестом `backend/tests/test_openapi_contracts.py`; при изменении сигнатуры роута тест и этот документ нужно обновлять вместе.

## Проекты судебных актов (drafts)

### `GET /api/drafts/{draft_id}`

Возвращает проект (draft) по его id.

- Параметры пути: `draft_id` (UUID).
- Ответ `200`: `DraftOut` — та же схема, что у `GET /api/cases/{case_id}/draft` (`id`, `case_id`, `status`, `template_name`, `document_kind`, `current_version`, `created_at`, `updated_at`, `text`, `sections[]` с citations/gaps/needs_review, `sources`, `verification`, `metadata`, `is_draft`, `disclaimer`).
- Ответ `404`: проект не найден (`{"detail":"Проект не найден"}`).
- Ответ `422`: невалидный UUID.
- Ответ `503`: БД недоступна (зависимость `get_session`).

Отличие от `GET /api/cases/{case_id}/draft`:
- адресация по `draft_id`, а не по `case_id`;
- при отсутствии проекта возвращает `404`, а не `null/200`;
- при отсутствии дела маршрут не нужен — достаточно id проекта.

### `GET /api/drafts/{draft_id}/verification`

Возвращает последний сохранённый результат проверки проекта.

- Параметры пути: `draft_id` (UUID).
- Ответ `200`: `VerificationOut` (поля `status`, `issues[]`, `claims_checked`, `unsupported_claims`, `sections_checked`, `is_stale`, `document_status`, `legal_audit`, `claim_proofs`, `claim_proof_summary`, `p0_count`, `blocking`).
- Ответ `404`: проект не найден (`{"detail":"Проект не найден"}`) или проверка ещё не выполнялась (`{"detail":"Проверка для этого проекта ещё не выполнялась"}`).
- Ответ `422`: невалидный UUID.
- Ответ `503`: БД недоступна.

Отличие от `POST /api/drafts/{draft_id}/reverify`:
- GET только читает сохранённый результат и **не запускает** перепроверку;
- `POST /api/drafts/{draft_id}/reverify` выполняет проверку заново по текущей версии и сохраняет новый результат.

Источник данных тот же, что у reverify/гейта экспорта: запись `Verification` для проекта (последняя по времени), статус устаревания (`is_stale`) вычисляется относительно `draft.current_version`.

Авторизация/доступ: как у соседних маршрутов `draft_id` (без дополнительного ослабления проверок).

## Ограничения проверки в текущем workspace

- Прямой импорт `app.main.create_app()` в этом workspace может падать из-за несвязанной ошибки в `backend/app/verification/engine.py` (это вне рамок данного контракта). Контрактные тесты собирают минимальное FastAPI-приложение из целевых роутеров (`system/cases/cards/practice/criminal`) для проверки схемы без затрагивания сломанной цепочки.
