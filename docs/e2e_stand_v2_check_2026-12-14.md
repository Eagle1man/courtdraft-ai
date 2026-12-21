# Проверка стенда v2 (порт 8087) — 2026-12-14

Фактический отчёт об обновлении рабочего стенда v2 и технической проверке
демо-дела 2-115/2026. Боевой стенд 8086 не затрагивался; данные дел и
персональные данные в отчёт не включены.

## Развёртывание

- ВМ: `100.106.122.50`, пользователь `orlov`.
- Каталог стенда v2: `/home/orlov/courtdraft-v2`, ветка `feat/fav-eir`.
- Env: `/home/orlov/courtdraft-v2/.env.e2e-civil`
  (`PRODUCT_PROFILE=civil`, `STORAGE_DIR=data/cases/civil-e2e`,
  `QDRANT_PATH=data/qdrant/civil-e2e`,
  `DATABASE_URL=sqlite+aiosqlite:////home/orlov/courtdraft-v2/data/cases/civil-e2e/courtdraft.db`,
  `OLLAMA_BASE_URL=http://127.0.0.1:11435`).
- Было: `fb700af6db00d4d09078da3b1f52b3d6106d33b5`.
- Способ: собран `git bundle create ... HEAD` локально из
  `6b94c52ffebe8c416753af11fd9ca073db3635a1`, залит на ВМ в `/tmp`,
  выполнен `git fetch` в `refs/heads/import-bundle` и
  `git reset --hard 6b94c52ffebe8c416753af11fd9ca073db3635a1` в
  `/home/orlov/courtdraft-v2`. Untracked-файлы стенда (`.env.e2e-civil`,
  `data/...`) сохранены.
- Развёрнутый коммит: `6b94c52ffebe8c416753af11fd9ca073db3635a1`
  («Патент: программа названа «Помощник в суде» во всех разделах»).
- Зависимости: стенд использует venv
  `/home/orlov/courtdraft-profiles/.venv/bin/python`. Проверено:
  `lxml`, `numpy`, `fastapi`, `sqlalchemy`, `docx` импортируются
  (установка не потребовалась). Миграций Alembic в диффе `fb700af..HEAD`
  нет.
- Предстартовая проверка: `compileall` по `app` и
  `import app.main` — OK.
- Перезапуск: остановлен старый процесс 8087 (pid 1133278), запущен новый
  `uvicorn app.main:app --host 127.0.0.1 --port 8087` (pid 1787976) с
  загруженным `.env.e2e-civil`, лог `/tmp/courtdraft-v2-8087.log`.
- Ollama loopback-прокси `127.0.0.1:11435` проверен — запущен
  (pid 1052962), перезапуск не потребовался.

## Health

`GET http://127.0.0.1:8087/api/health` (с ВМ) → HTTP 200:

- `status`: `OK`, `version`: `1.0.0`, `environment`: `runtime`.
- Компоненты: Backend, Profile (`civil`), Python, Storage, Database
  (SQLite), Qdrant, LLM (`ollama / meno-lite-q4`), Ollama
  (`http://127.0.0.1:11435`), Embeddings (`bge-m3, dim=1024`), GPU — все
  `OK`; `warnings`: `[]`.

## Проверки сценария на деле 2-115/2026

Идентификаторы: `case_id=ef627236-3d6c-423f-b9af-de19c4a8b484`,
`draft_id=3042a5eb-aaf3-4ab2-9828-c27ba0a41a98` (версия 6).

| Проверка | Фактический результат |
|---|---|
| `GET /api/cases/ef627236-...` | 200; номер 2-115/2026, `document_count=3` |
| `GET /api/cases/ef627236-.../draft` | 200; `status=DRAFT`, `document_kind=judgment`, `current_version=6`, секций 6; verification `REVIEW_REQUIRED`, 15 замечаний |
| `POST /api/drafts/3042a5eb-.../reverify` | 200; `status=REVIEW_REQUIRED`, 15 замечаний, `claims_checked=6`, `unsupported_claims=0` |
| `GET /api/drafts/3042a5eb-.../claims` | 200; версия 6; summary: `total=30, supported=10, insufficient=0, not_applicable=20, review_required=0` |
| `POST /api/drafts/3042a5eb-.../export-docx?mode=final` | 409; `detail.code=final_export_blocked`, reasons: 3 |
| `POST /api/drafts/3042a5eb-.../export-docx?mode=draft` | 200; `application/vnd.openxmlformats-officedocument.wordprocessingml.document`, 39 919 байт |

Замечания reverify (те же в карточке черновика):

- HIGH — 9: `LAW_NOT_FOUND` — 6, `NORM_EDITION_UNVERIFIED` — 2,
  `RESOL_AWARD_EXCEEDS_CLAIM` — 1;
- MEDIUM — 6: `EVIDENCE_NOT_ASSESSED` — 1, `FORBIDDEN_REF` — 1,
  `INCOMPLETE` — 3, `UNSUPPORTED_CLAIM` — 1.

Секции черновика: `introductory` — review/needs_review (3 gaps),
`descriptive` — ready (2 citations), `objections` — ready (0),
`established` — ready (3 citations), `motivating` — review/needs_review
(2 citations, 4 gaps), `operative` — review/needs_review (2 citations,
1 gap).

Причины отказа `mode=final` (дословно из ответа): проверка не пройдена
(`REVIEW_REQUIRED`); незакрытых замечаний уровня HIGH: 9; проект не
принят человеком (статус `DRAFT`).

DOCX в `mode=draft`: валидный zip, 18 записей, `word/document.xml`
корректный OOXML; первым абзацем документа присутствует юридическое
предупреждение «ПРОЕКТ ДОКУМЕНТА. Не является судебным актом. Требует
проверки и подписания уполномоченным специалистом.».

## Провенанс цитат и claims

- В `claims` 10 утверждений имеют `evidence` (всего 22 ссылки); у всех 22
  заполнен `document_id` и `provenance_complete=true`, `exact=true`.
  `paragraph` заполнен у 9 из 22; `page_number` — у 0 из 22 (исходники
  `.txt`, разбивки на страницы нет — номер не выдумывается).
- Верхнеуровневые поля claim `provenance` (`{}`) и `proof_evidence` (`[]`)
  пусты: фактические ссылки на источники лежат в `evidence[]`.
- Citations разделов черновика (`sections[].citations`, 9 записей)
  сохранены как строки с именами документов; структурированных полей
  `document_id`/`page` у citations разделов нет.

## Остающийся проблемный момент

- Черновик версии 6 показывает `REVIEW_REQUIRED` с 9 HIGH-замечаниями
  (в т.ч. `LAW_NOT_FOUND` и `NORM_EDITION_UNVERIFIED`); финальная выгрузка
  обоснованно заблокирована до устранения замечаний и принятия проекта
  человеком.
- Citations разделов в API — только строки-имена документов без
  `document_id`/`page`; провенанс с `document_id` есть лишь в `evidence[]`
  утверждений (`claims`), номер страницы отсутствует из-за txt-материалов.
