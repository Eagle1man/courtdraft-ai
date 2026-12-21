# CKB API/CLI audit (read-only)

> **Superseded audit.** Current documents: `docs/design/CKB_API_CONTRACT.md`, `docs/design/CKB_CLI.md`.


Дата: 2026-06-12 (по окружению). Scope: conventions API/CLI и точки интеграции для Case Knowledge Base / Wiki (`CKB`) без изменения production-поведения.

## Результат (кратко)

- **CONFIRMED.** CKB/Wiki-флагов в коде/`.env.example` сейчас нет (поиск `CASE_KNOWLEDGE|WIKI|ckb|knowledge_wiki` по `backend/app`, `.env.example`, `README.md` — пусто). Добавление нужно делать по существующему паттерну feature-flag в `Settings` + условный `include_router` в app factory.
- **CONFIRMED.** API строится на FastAPI app factory `create_app()` (`backend/app/main.py:85-365`), роутеры подключаются в `create_app` (`backend/app/main.py:264-297`), профиль/флаги читаются из `app.state.settings` (`backend/app/main.py:233`, `:378`).
- **CONFIRMED.** Общие conventions: prefix `/api/...`, Pydantic v2 schemas (`ConfigDict(extra="forbid")` для входов где задано), `Depends(get_session)`/`SessionDep`, RBAC через `Depends(get_principal)`/`require_roles(...)`, rate limit через `slowapi` limiter, ошибки через `HTTPException` (иногда dict detail для структурированных блокеров).
- **CONFIRMED.** Долгие операции уже используют job-pattern: in-memory `JobRegistry` + persisted `JobRecord` + `BackgroundTasks` + polling `GET /api/jobs/{job_id}` (`backend/app/api/routes/drafts.py:352-365`, `:500-700`, `:724-757`; `backend/app/services/jobs.py`; `backend/app/db/repositories.py:628-860`; `backend/app/models/entities.py:767-819`).
- **HYPOTHESIS (safe integration).** CKB build/index можно реализовать как отдельный router `api/routes/case_knowledge.py` с feature-flag gate, переиспользуя `session_scope/db`, `CaseService`/repos, job registry/persistence, audit log, auth deps; default OFF => router не подключается и поведение не меняется.

## Изученные файлы

- `backend/app/main.py` (app factory, lifespan, middleware, router wiring, exception handlers)
- `backend/app/api/routes/__init__.py`
- `backend/app/api/routes/cases.py`
- `backend/app/api/routes/system.py`
- `backend/app/api/routes/claims.py`
- `backend/app/api/routes/criminal.py`
- `backend/app/api/routes/drafts.py` (частично: до ~760 строки; job generation/polling/evidence/gaps)
- `backend/app/api/routes/agents.py`
- `backend/app/api/routes/core.py`
- `backend/app/api/routes/auth.py`
- `backend/app/api/routes/audit.py`
- `backend/app/api/routes/masking.py` (только ссылка из criminal)
- `backend/app/config.py`
- `backend/app/schemas/case.py`
- `backend/app/schemas/draft.py` (частично)
- `backend/app/auth/rbac.py`
- `backend/app/auth/access.py`
- `backend/app/ratelimit.py`
- `backend/app/db/repositories.py` (Case/Document/Draft/Job/Passport/Deviation части)
- `backend/app/services/case_service.py`
- `backend/app/services/jobs.py`
- `backend/app/services/job_state.py`
- `backend/app/services/job_recovery.py`
- `backend/app/models/entities.py` (частично: enums/base/Case/Document/Draft/Verification/JobRecord/UserSession)
- `backend/scripts/demo.py` (CLI pattern)
- `scripts/health.ps1` (script pattern)
- `.env.example`

Команды чтения/поиска (без изменений): `Get-ChildItem`, `Get-Content`, `rg -n ...` (локальные).

## 1) Текущие conventions API/CLI

### App factory / wiring
- **CONFIRMED.** `create_app(settings: Settings | None = None) -> FastAPI` создаёт приложение, ставит `app.state.settings = cfg`, включает CORS/GZip, регистрирует limiter и exception handlers, подключает роутеры (`backend/app/main.py:85-365`).
- **CONFIRMED.** Роутеры подключаются явно в `create_app`; feature-gated роутеры подключаются условно (`hitl` при `cfg.hitl_enabled`, `agents` при `cfg.orchestrator_enabled`, `criminal` по профилю/флагу) (`backend/app/main.py:264-297`). Это прямой паттерн для CKB flag.
- **CONFIRMED.** Глобальные обработчики: `RateLimitExceeded -> 429 {"detail": ...}` (`backend/app/main.py:239-245`), общий `Exception -> 500` с detail только при `cfg.debug` (`backend/app/main.py:352-365`).

### Route/dependency conventions
- **CONFIRMED.** Роутеры используют `APIRouter(prefix="/api/...", tags=[...])` (`cases.py:54`, `claims.py:17`, `criminal.py:28`, `drafts.py:100`, `agents.py:20`, `core.py:27`, `auth.py:24`, `audit.py:14`, `system.py:19`).
- **CONFIRMED.** DB session: локальная зависимость `get_session()` проверяет `db.available`, иначе 503, затем `async with session_scope(db.factory) as session: yield session`; алиас `SessionDep = Annotated[AsyncSession, Depends(get_session)]` (`backend/app/api/routes/cases.py:70-87`; аналог в `drafts.py:108-120`).
- **CONFIRMED.** Auth/RBAC: `get_principal` возвращает `None` при `AUTH_MODE=off`, иначе требует Bearer access JWT и активного пользователя; `require_roles(*roles)` пропускает в off-mode, в local-mode проверяет роль (`backend/app/auth/rbac.py:42-85`). Для write-операций используется `Writer = Annotated[Principal | None, Depends(require_roles("admin", "lawyer"))]` (`cases.py:56`, `agents.py:24`, `core.py:29`).
- **CONFIRMED.** Case access helper в criminal использует `_ensure_access(case, student_code)` (`criminal.py:187-193` вызывает helper из masking/routes; сам паттерн виден по usage). В cases endpoints есть проверка `student_code` query против `case.student_code` и `404` для archived/missing (`cases.py:139-155`, `:300-314`, `:377-389`, `:403-418`).
- **CONFIRMED.** Rate limit применяется точечно декоратором `@limiter.limit(...)` на отдельных endpoints (`core.py:61,87`, `auth.py:79,128`); глобально включается флагом `limiter.enabled = cfg.rate_limit_enabled` (`main.py:236`).

### Schema/response conventions
- **CONFIRMED.** Pydantic v2 модели в `app/schemas/*`, входные часто `extra="forbid"` (`schemas/case.py:27-65, 68-75, 183-197`; `schemas/draft.py:105-150, 381-398`).
- **CONFIRMED.** Ответы обычно возвращают Pydantic model или dict; ошибки — `HTTPException(status_code=..., detail=str|dict)`.
- **CONFIRMED.** Для draft generation при `wait=false` возвращается `202` + `DraftJobOut`/job payload; при `wait=true` возвращается готовый `DraftOut` (`drafts.py:500-723`). Job polling: `GET /api/jobs/{job_id}` возвращает in-memory payload или fallback из `JobRecord` (`drafts.py:724-757`).
- **CONFIRMED.** Системные endpoints: `/api/health`, `/api/info`, `/api/ready` (`backend/app/api/routes/system.py:25-79`), plus root/api-root в `main.py`.

### Error/status conventions
- **CONFIRMED.** Используются стандартные коды: 401 auth, 403 RBAC/license, 404 not found, 409 conflict/state, 413 too large, 415 unsupported type, 422 validation/domain, 429 rate limit, 500 internal (debug-detail gated), 503 unavailable (`cases.py`, `drafts.py`, `core.py`, `auth.py`, `system.py`, `main.py`).
- **CONFIRMED.** `detail` бывает строкой или структурой (draft generation blocked возвращает dict с `message/hard_blockers/blocked_sections/requirements`, `drafts.py:705-716`).

### CLI/script conventions
- **CONFIRMED.** Python backend scripts: `argparse`, `sys.path.insert` на `backend/`, `asyncio.run(main())`, печать в stdout/файлы, exit code !=0 при ошибке (`backend/scripts/demo.py:1-120`).
- **CONFIRMED.** PowerShell scripts используют `scripts/lib.ps1`, русский вывод, проверки портов/health через HTTP (`scripts/health.ps1:1-103`).
- **CONFIRMED.** Скрипты ориентированы на локальный запуск; есть demo/eval/export/check/build-команды, naming `verb_noun.py` / `*.ps1`.

## 2) Как добавить CKB build/status/query/evidencepack endpoints без изменения production

**CONFIRMED (паттерн) + HYPOTHESIS (применение к CKB).**

1. **Config flag (default OFF).** Добавить в `Settings` (`backend/app/config.py`) явные поля, например:
   - `case_knowledge_wiki_enabled: bool = False`
   - `case_knowledge_wiki_mode: str = "off"` или enum (`off|shadow|on`) — но только если реально нужно >2 состояний.
   По аналогии с `case_ingest_enabled`, `hitl_enabled`, `orchestrator_enabled`, `criminal_enabled`, `rag_laws_enabled` (все default off/безопасные значения; `config.py:265-347`, `:382-427`).
2. **.env.example.** Добавить переменные с default OFF и комментарием, что фича экспериментальная/не влияет на production по умолчанию (`.env.example` уже следует этому стилю).
3. **Router isolation.** Создать новый `backend/app/api/routes/case_knowledge.py` с `APIRouter(prefix="/api/cases", tags=["case-knowledge"])` или `/api/case-knowledge` (см. риски нейминга ниже). Не импортировать/не подключать без флага.
4. **Wiring в app factory.** В `create_app()` подключать router только при `cfg.case_knowledge_wiki_enabled` (паттерн как `hitl/orchestrator/criminal`, `main.py:276-297`). Это гарантирует отсутствие новых путей в production при default OFF.
5. **Runtime guard внутри endpoint (defense in depth).** Дополнительно проверять flag и возвращать 404/409/503 с понятным detail, если endpoint вызван при выключенной фиче (аналогично `criminal.analyze` проверяет `cfg.criminal_enabled`, `criminal.py:179-182`).
6. **No behavior change for existing routes.** Не менять существующие routes/schemas/DB models по умолчанию; новые таблицы/миграции — только под CKB feature и с безопасным rollout (additive). Не менять default profile/router registration.
7. **Tests.** Добавить тесты: router not mounted when flag off; mounted/works when on; auth/rate-limit/case isolation; job status transitions.

Предлагаемый минимальный surface (GATE 2, additive):
- `POST /api/cases/{case_id}/knowledge/build` -> 202 + job id (async build/index)
- `GET /api/cases/{case_id}/knowledge/build/{job_id}` или reuse `/api/jobs/{job_id}` + filter by case/kind
- `GET /api/cases/{case_id}/knowledge/status` -> latest build/index status summary
- `POST /api/cases/{case_id}/knowledge/query` -> query result with citations/provenance
- `GET /api/cases/{case_id}/knowledge/evidence-pack` (или `/evidencepack`) -> normalized evidence pack

**UNKNOWN.** Точный финальный path naming должен быть согласован с существующим продуктовым API (в коде нет CKB-конвенции).

## 3) Где включать feature flag, чтобы default OFF

- **CONFIRMED.** Место объявления: `backend/app/config.py` в `Settings` (pydantic-settings), дефолт `False`/`off`.
- **CONFIRMED.** Место wiring: `backend/app/main.py:create_app()` — условный `app.include_router(...)` (как `hitl_enabled`, `orchestrator_enabled`, `criminal_enabled`).
- **CONFIRMED.** Место runtime-проверки: в самом роуте (как `criminal.py:179-182`) и/или в dependency.
- **CONFIRMED.** Место документирования: `.env.example` (дефолт off) + при необходимости README/architecture.
- **HYPOTHESIS.** Для GATE 2 достаточно одного bool `CASE_KNOWLEDGE_WIKI_ENABLED=false`; mode (`off/shadow/on`) добавить только если нужен shadow-build без выдачи query/evidencepack.

## 4) Как отдавать статусы QUEUED/RUNNING/PARTIAL/VALIDATING/PUBLISHED/FAILED/CANCELLED

**CONFIRMED (существующий статусный механизм).**
- Draft/facts jobs: in-memory `Job.state` = `PENDING|RUNNING|DONE|FAILED` (`backend/app/services/jobs.py:29-35`, `:38-79`).
- Persisted DB `JobRecord.state` — string (`backend/app/models/entities.py:767-819`), repo updates arbitrary fields (`backend/app/db/repositories.py:687-697`).
- Polling endpoint возвращает job payload с `state/progress/stage/queue_position/eta_seconds/error/result_*` (`drafts.py:352-365`, `:724-757`).
- Есть recovery: interrupted jobs помечаются FAILED/переводятся в PENDING по политике (`repositories.py:786-860`, `services/job_recovery.py`).

**GAP / HYPOTHESIS для CKB.** Требуемые CKB-статусы шире текущих (`QUEUED/RUNNING/PARTIAL/VALIDATING/PUBLISHED/FAILED/CANCELLED`).
- Минимальный безопасный путь без ломки существующих job API: завести отдельный CKB job/status DTO + хранить CKB-статус в `JobRecord.state` (string) и/или `payload/result` JSON; не менять semantics существующих draft/facts job.
- Маппинг (предложение):
  - `QUEUED` = создана запись, worker не взял.
  - `RUNNING` = ingest/index/build выполняется.
  - `PARTIAL` = часть документов/чанков проиндексирована, но есть non-fatal ошибки; артефакт неполный, query может быть ограничен.
  - `VALIDATING` = build завершён, идёт проверка целостности/ссылок/provenance/evidence coverage.
  - `PUBLISHED` = валидированный snapshot опубликован для query/evidencepack.
  - `FAILED` = фатальная ошибка, опубликованного нового snapshot нет.
  - `CANCELLED` = отменено пользователем/системой до публикации.
- Для совместимости с текущим `/api/jobs/{job_id}` можно добавить поля `status` (CKB enum) и `legacy_state` или encode в `state` + `stage`; но лучше отдельный CKB endpoint, чтобы не менять существующий контракт.
- **UNKNOWN.** Нужна ли отмена (`CANCELLED`) в GATE 2 и кто имеет право отменять; текущий jobs API отмены не имеет.

## 5) Auth / case isolation / rate limits для новых endpoint

**CONFIRMED существующие механизмы.**
- Auth mode: `AUTH_MODE=off|local` (`config.py:85-101, 115-147`, `auth/access.py:7-25`).
- RBAC: `get_principal`, `require_roles` (`auth/rbac.py`). Off-mode => principal None и доступ разрешён зависимостью (кроме явных запретов внутри endpoint).
- Case isolation сегодня неполная/смешанная:
  - `cases` router требует principal на router-level через `dependencies=[Depends(get_principal)]` (`main.py:269`) и `Writer` на write endpoints (`cases.py:222,314,337,428,604`).
  - Есть проверка `student_code` query на чтение/доступ к case/docs (`cases.py:300-314`, `:377-389`, `:403-418`, `:689-705`).
  - `can_access_case()` проверяет `owner_id/admin` в local mode, но не видно широкого применения в routes (`auth/access.py:11-25`).
  - `claims` endpoints (`claims.py`) **не имеют auth dependency** и проверяют только существование case.
  - `drafts` endpoints (`drafts.py`) используют `SessionDep`/case existence, но в просмотренных секциях нет явного RBAC/principal/case ownership check.
- Rate limiting: `slowapi` limiter, key=`get_remote_address`, включается `RATE_LIMIT_ENABLED` (`ratelimit.py`, `main.py:236-245`); лимиты точечно на auth/core (`auth.py:79,128`, `core.py:61,87`).

**HYPOTHESIS (требования для CKB endpoints).**
- Все CKB endpoints должны требовать `get_principal` + case access check.
- Write/build endpoints: `require_roles("admin","lawyer")` (как cases write/agents/core write operations).
- Read/query/status/evidence-pack: минимум authenticated principal в local mode; дополнительно enforce case ownership/student_code policy.
- Обязательная проверка case exists/not archived и принадлежности до запуска build/query/export.
- Rate limits: отдельные лимиты на expensive endpoints (build/query/evidencepack), например как `/api/search` и `/api/documents/render`; build — строгий (anti-abuse), query — умеренный.
- Для multi-tenant/local mode не полагаться только на `student_code` query; использовать единый helper (`can_access_case`/service-level check).

**RISK.** Текущая модель isolation неоднородна; добавление CKB endpoints без централизованного guard может усилить утечку данных между делами/пользователями.

## 6) CLI-команды build/query/benchmark и безопасные границы

**CONFIRMED (существующие CLI patterns).**
- Backend CLI scripts живут в `backend/scripts/*.py`, запускаются как `python.exe scripts/<name>.py ...` из backend env; используют argparse/asyncio и прямой доступ к app services (`backend/scripts/demo.py`).
- Есть build/check/eval scripts (`build_corpus_rag.py`, `build_law_index.py`, `eval_*`, `check_*`).

**HYPOTHESIS (безопасные CKB CLI команды).**
- `backend/scripts/ckb_build.py --case-id <uuid> [--mode shadow|publish] [--max-docs N] [--dry-run]`
  - Безопасные границы: только локальная БД/файлы case; уважать `case_ingest_max_documents`; не отправлять данные в cloud; dry-run без публикации; логировать только IDs/счётчики.
- `backend/scripts/ckb_query.py --case-id <uuid> --query "..." [--top-k N] [--json]`
  - Только чтение опубликованного snapshot; top_k ограничен; вывод с цитатами/источниками; без мутаций.
- `backend/scripts/ckb_benchmark.py --cases <path|ids> --gold <path> [--limit N] [--offline]`
  - Offline/local-only; использует синтетические/обезличенные данные; пишет метрики в `data/`/stdout; не трогает production snapshot без явного флага.
- Общие границы: явный `--case-id`/`--all` подтверждение; no destructive defaults; запрет network/cloud unless existing provider config explicitly allows and feature requires (для CKB по умолчанию запрет); respect feature flag; redact PII in logs.

**UNKNOWN.** Есть ли выделенный CLI framework/entrypoint (`python -m app...`) — сейчас pattern script-based.

## 7) Риски и минимальный API-контракт для GATE 2

### Риски
- **R1 (Auth/isolation drift).** Не все существующие endpoints одинаково защищены; CKB может стать data-leak surface. *Mitigation:* единый dependency (`get_principal` + case access check + archived check), deny by default.
- **R2 (Status model mismatch).** Текущий job state machine уже (`PENDING/RUNNING/DONE/FAILED`) уже используется draft/facts/recovery (`jobs.py`, `job_recovery.py`). Расширение без совместимости сломает polling/UI. *Mitigation:* отдельный CKB status enum/endpoint или additive mapping.
- **R3 (Duplicate/competing builds).** Сейчас draft имеет `find_active` по case/kind (`repositories.py:713-735`). Для CKB нужен аналогичный guard по `case_id+kind=ckb_build`.
- **R4 (Production behavior change).** Неправильный wiring сделает endpoint доступным по умолчанию. *Mitigation:* flag default OFF + router not included + runtime 404/409.
- **R5 (Heavy indexing on 8GB CPU).** Build может нагрузить машину. *Mitigation:* reuse background job + concurrency slot/queue, лимиты max docs/chars/batch, progress/stage.
- **R6 (Provenance loss).** Query/evidencepack без обязательных source refs нарушит продуктовый инвариант. *Mitigation:* response schema требует citations (`document_id/page/paragraph/anchor/quote/span` как есть в системе).
- **R7 (PII/logging).** Документы/вопросы могут содержать PII. *Mitigation:* не логировать тексты/query/document bodies; только IDs/статусы/метрики.

### Минимальный API-контракт (GATE 2, proposal)

**CONFIRMED constraints:** default OFF, no production behavior change, case isolation, no PII in logs.

1. `POST /api/cases/{case_id}/knowledge/build`
   - Auth: `require_roles("admin","lawyer")` + case access.
   - Request: `{ "mode": "full|incremental", "force": false }` (small, optional).
   - Response `202`: `{ "job_id": "uuid", "case_id": "uuid", "kind": "ckb_build", "status": "QUEUED", "started_at": "...", "progress": 0 }`.
   - Errors: 401/403/404/409(active build)/429/503.

2. `GET /api/cases/{case_id}/knowledge/build/{job_id}`
   - Auth: principal + case access.
   - Response `200`: `{ "job_id","case_id","kind","status","stage","progress","error","created_at","started_at","finished_at","published_snapshot_id","stats":{...}}`.
   - Status enum: `QUEUED|RUNNING|PARTIAL|VALIDATING|PUBLISHED|FAILED|CANCELLED`.

3. `GET /api/cases/{case_id}/knowledge/status`
   - Auth: principal + case access.
   - Response `200`: latest snapshot/build summary, `feature_enabled`, `published`, `last_error`, `documents_indexed`, `chunks_indexed`, `updated_at`.

4. `POST /api/cases/{case_id}/knowledge/query`
   - Auth: principal + case access.
   - Request: `{ "query": "...", "top_k": 10, "filters": {...optional...} }`.
   - Response `200`: `{ "query","items":[{"text","score","source":{document_id,filename,page,paragraph,anchor,chunk_id},"citations":[...]}],"degraded":false }`.
   - 409 if no published snapshot; 422 invalid query.

5. `GET /api/cases/{case_id}/knowledge/evidence-pack`
   - Auth: principal + case access.
   - Response `200`: `{ "case_id","snapshot_id","status","items":[...], "generated_at" }` (provenance required per item).
   - 409 if not published.

CLI (GATE 2 minimal): `ckb_build.py`, `ckb_query.py`, `ckb_benchmark.py` (offline/local, explicit case scope).

## Команды/результаты

- `Get-ChildItem ...routes/scripts` — перечислены route/script файлы (OK).
- `Get-Content ...` для ключевых файлов — прочитаны (OK; часть вывода в PowerShell отображалась mojibake, но структура/ссылки сверены).
- `rg -n "CASE_KNOWLEDGE|WIKI|ckb|knowledge_wiki" ...` — совпадений не найдено (OK, exit 1 = no matches).
- `rg -n` для router wiring/auth/rate-limit/JobRepository — получены точечные строки (OK).
- Тесты/линтеры/полный pytest не запускались (по инструкции).

## Изменённые файлы

- `docs/audit/CKB_API_CLI_AUDIT.md` (этот отчёт).

## Риски

- Фактический риск дрейфа auth/case-isolation в существующих endpoints (`claims/drafts` не показывают явного RBAC/case-access guard в просмотренных секциях; cases используют student_code query pattern). Для CKB это высокий риск.
- Статусы CKB шире текущей job state machine; нужна аккуратная совместимость.
- В отчёте часть line-level контекста бралась через PowerShell `Get-Content` с mojibake отображением; ссылки на ключевые места дополнительно подтверждены `rg -n`.

## UNKNOWN

- Есть ли уже где-то внешний контракт/ожидания по именам CKB endpoints (кроме задачи) — в репозитории не найдено.
- Нужен ли CKB в `/api` root manifest (`core.py:/api/manifest`) и в каком формате.
- Требуется ли отдельная таблица `case_knowledge_builds/snapshots` или достаточно `JobRecord.payload/result` + существующих case_ingest таблиц.
- Нужна ли поддержка `CANCELLED` в GATE 2 и механизм отмены фонового процесса.
- Какой точный auth policy для read-only query в off/local mode при shared machine (сейчас есть смешение student_code/owner_id patterns).
- Нужно ли включать CKB routes в профиль `criminal`/`civil` оба или только один.