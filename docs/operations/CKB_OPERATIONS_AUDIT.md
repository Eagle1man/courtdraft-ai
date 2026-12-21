# CKB Operations / Backup / Restore Audit (read-only)

> **Superseded audit.** Current runbook: `docs/operations/CKB_RUNBOOK_DRAFT.md` (D-013 closed).


Дата аудита: 2026-12-06  
Область: `scripts/`, `docker-compose.yml`, `deploy/`, конфиг/хранилище/БД/логи/ingestion worker.  
Ограничения: только чтение кода/конфигов; без git/сети; полный pytest не запускался.

## Статус фактов

- **CONFIRMED** — подтверждено кодом/конфигом с `path:line`.
- **HYPOTHESIS** — правдоподобный вывод по коду, но не проверенный запуском.
- **UNKNOWN** — в репозитории нет подтверждения.

## 0) Контекст: что такое «CKB» в текущем репозитории

- **CONFIRMED:** строка/компонент `CKB`/`wiki_snapshot`/`stale CURRENT` в `backend/app` не найден (поиск `rg -n "CKB|ckb|knowledge_base|wiki_snapshot|build/query worker|stale CURRENT" backend/app --glob "*.py"` — пусто).
- **CONFIRMED:** ближайший реальный «build/indexing worker» — Case Evidence ingestion worker (`backend/app/services/case_evidence_worker.py:1-225`) и in-process job registry/recovery для draft/facts (`backend/app/services/jobs.py:1-237`, `backend/app/services/job_recovery.py:1-268`, `backend/app/main.py:143-192`).
- **HYPOTHESIS:** в вопросе «CKB build/query worker» означает будущий/внешний контур knowledge-base; для текущего репо операции нужно опирать на существующие ingestion/draft job механизмы и явно фиксировать отсутствие CKB-специфики.

## 1) Текущий запуск / остановка / health и как добавить CKB build/query worker

### Текущий запуск

- **CONFIRMED:** `scripts/start.ps1` запускает backend через `uvicorn` на `127.0.0.1:8000` из `backend/`, пишет stdout/stderr в `backend/.logs/backend.out.log` и `backend/.logs/backend.err.log`, ждёт готовности опросом `/api/health` до 30 сек (`scripts/start.ps1:30-69`). Frontend (если есть `frontend/package.json`) запускается через `npm run dev` на 3000, логи в `.logs/frontend.*.log` (`scripts/start.ps1:73-101`).
- **CONFIRMED:** `scripts/install.ps1` создаёт venv, ставит `pip install -e "$script:BackendDir[dev]"`, создаёт `.env` из `.env.example` (если нет), вызывает `get_settings().ensure_dirs()` (`scripts/install.ps1:65-110`).
- **CONFIRMED:** `scripts/lib.ps1` определяет корень проекта/venv python, читает режим из `.env` (`LLM_PROVIDER`/`EMBEDDING_PROVIDER`), делает HTTP-проверки через Python `urllib` из-за проблем Schannel (`scripts/lib.ps1:17-25`, `95-182`).
- **CONFIRMED:** runtime-точка входа backend — `app.main:app`; `__main__` запускает uvicorn на `127.0.0.1:8000` по умолчанию (`backend/app/main.py:372-381`).

### Текущая остановка

- **CONFIRMED:** `scripts/stop.ps1` останавливает слушателей порта 8000 по PID из `Get-NetTCPConnection`; frontend ищет по `node.exe` с `vite` и `courtdraft` в командной строке (`scripts/stop.ps1:15-65`). Ollama/PostgreSQL не трогает (`scripts/stop.ps1:6-8`, `65`).
- **CONFIRMED:** Docker/systemd вариант: `docker-compose.yml` содержит сервисы `postgres`, `qdrant`, `backend`, `frontend` (`docker-compose.yml:14-116`), но файл помечен как не предназначенный для dev-машины с Docker Toolbox 2019 (`docker-compose.yml:3-10`). Systemd unit-ы: generic backend 8081, civil 8081, criminal 8082 (`deploy/courtdraft-backend.service`, `deploy/courtdraft-civil.service`, `deploy/courtdraft-criminal.service`).

### Текущий health

- **CONFIRMED:** `GET /api/health` всегда возвращает 200 с полным отчётом; `GET /api/ready` возвращает 503 при ERROR/`schema_drift` (`backend/app/api/routes/system.py:29-72`).
- **CONFIRMED:** health проверяет backend/profile/python/storage + DB + Qdrant + LLM + Ollama + Embeddings + GPU; required/unavailable логика отделяет DEV от runtime (`backend/app/services/health_service.py:47-343`). LLM/embeddings строятся из переданных settings, не из глобального кеша (`backend/app/services/health_service.py:69-76`, `149-174`).
- **CONFIRMED:** DB health — реальный `SELECT 1` через драйвер (`backend/app/db/session.py:188-198`, `backend/app/services/health_service.py:235-265`). Qdrant health использует shared store (`backend/app/rag/shared.py:30-45`, `backend/app/services/health_service.py:175-233`).
- **CONFIRMED:** `/api/info` возвращает режим, провайдеры, флаги и лицензию (`backend/app/api/routes/system.py:40-44`, `backend/app/services/health_service.py:346-359`).

### Как добавить CKB build/query worker (операционно)

- **CONFIRMED (текущий паттерн worker):** Case Evidence worker — отдельный процесс/entrypoint `python -m app.services.case_evidence_worker` с аргументами `--once/--max-jobs/--poll-interval/--lease-seconds/--heartbeat-seconds/--worker-id` (`backend/app/services/case_evidence_worker.py:196-225`). Он берёт `settings`, создаёт engine/session factory, вызывает `create_all`, затем цикл `requeue_expired_leases -> claim_next -> process_job -> heartbeat` (`backend/app/services/case_evidence_worker.py:126-194`).
- **CONFIRMED (текущий lifecycle):** worker только idle-логирует, если `case_ingest_enabled=false` (`backend/app/services/case_evidence_worker.py:131-133`). Job processing читает bytes из manifest storage при `data=None`, обновляет lease/heartbeat, обрабатывает исключения с retry/fail (`backend/app/services/case_evidence_worker.py:35-100`, `backend/app/services/case_evidence_ingestion.py:1035-1139`).
- **HYPOTHESIS (минимальный безопасный способ добавить CKB workers):**
  1. Добавить отдельные entrypoint-модули по образцу `case_evidence_worker.py` (не встраивать в web-процесс): `ckb_build_worker.py` и `ckb_query_worker.py`/query service.
  2. Добавить отдельные systemd unit-ы рядом с `deploy/courtdraft-*.service` (или Docker services) с явными env (`DATABASE_URL`, `STORAGE_DIR`, `QDRANT_PATH`, `QDRANT_MODE`, feature flag). Не переиспользовать один порт/процесс с API.
  3. В `scripts/start.ps1`/`stop.ps1`/`health.ps1` добавить опциональные блоки под новый worker (PID/порт/health endpoint/лог-файлы), по аналогии с backend/frontend (`scripts/start.ps1`, `scripts/stop.ps1`, `scripts/health.ps1`).
  4. Для query worker предусмотреть отдельный `/health`/readiness и зависимость от DB/Qdrant/индекса; для build worker — heartbeat/progress/lease в БД.
- **UNKNOWN:** есть ли у CKB отдельная БД/очередь/индекс/контракт API — в репозитории не найдено.

## 2) Где хранятся БД, документы, embeddings, Wiki snapshots, логи; retention

### Данные и хранилища

| Что | Где хранится (по умолчанию) | Подтверждение | Retention/очистка |
|---|---|---|---|
| Основная БД (DEV default) | SQLite файл `storage_dir/courtdraft.db` (обычно `data/cases/courtdraft.db`) | **CONFIRMED** `backend/app/db/session.py:55-91` | **UNKNOWN/нет авто-очистки** (только код/миграции/ручное удаление). |
| Основная БД (runtime/явный) | `DATABASE_URL` или `POSTGRES_*` (`postgresql+asyncpg://...`) | **CONFIRMED** `backend/app/db/session.py:40-62`, `.env.example:156-177` | **UNKNOWN** (backup/retention не настроены в репо). |
| Оригиналы документов | `storage_dir/originals/<case_id>/<sha256[:12]>_<safe_name>` | **CONFIRMED** `backend/app/storage/case_files.py:31-79` | Удаляются при удалении дела (`delete_case_files`) (`backend/app/storage/case_files.py:96-102`, `backend/app/api/routes/cases.py:333-362`). Отдельной retention policy нет. |
| Текст документов/метаданные/версии/задачи/аудит БД | Таблицы SQLAlchemy/Alembic в основной БД | **CONFIRMED** модели/репозитории (`backend/app/models/entities.py`, `backend/app/db/*`, `backend/app/services/case_service.py:32-114`) | Зависит от FK/логики удаления; глобальной retention policy нет. |
| Embeddings / векторный индекс | Qdrant: `memory` (не переживает рестарт), `local` (`qdrant_path`, default `data/qdrant`), `server` (`qdrant_url`) | **CONFIRMED** `backend/app/config.py:319-325`, `backend/app/rag/store.py:143-165`, `.env.example:177-189` | **CONFIRMED:** memory теряется при рестарте (`backend/app/rag/store.py:159-161`, health detail). Для local/server авто-retention не найдена. |
| Audit log (append-only hash chain) | `audit_log_path` default `data/audit/audit.jsonl` | **CONFIRMED** `backend/app/config.py:132`, `backend/app/audit/chain.py:43-102` | Ротация/retention не реализованы; `read_all` берёт хвост по limit, но файл растёт (`backend/app/audit/chain.py:75-87`). |
| Runs/трассы | `runs_dir` default `data/runs` (создаётся) | **CONFIRMED** `backend/app/config.py:369`, `576-591` | **UNKNOWN/HYPOTHESIS:** каталог создаётся, но явная запись/очистка не подтверждена в этом аудите. |
| Response cache | in-memory по умолчанию; файл SQLite если задан `RESPONSE_CACHE_PATH` | **CONFIRMED** `backend/app/config.py:283-289`, `.env.example:130-137` | TTL/max entries настраиваются (`.env.example:131-133`); файловая очистка сверх настроек не подтверждена. |
| Логи backend/frontend (скрипты) | `backend/.logs/backend.out.log|err.log`, `.logs/frontend.out.log|err.log` | **CONFIRMED** `scripts/start.ps1:35-47`, `80-88` | Ротации нет (**CONFIRMED** по отсутствию ротации в скриптах). |
| Логи приложения | Python `logging.basicConfig(...)` в stdout/stderr; worker тоже basicConfig | **CONFIRMED** `backend/app/main.py:58-63`, `backend/app/services/case_evidence_worker.py:215` | Ротация/централизованный сбор не настроены в коде. |
| Wiki snapshots | Не найдено | **CONFIRMED** поиск по коду/конфигам пуст | **UNKNOWN**. |

### Важные наблюдения по хранению

- **CONFIRMED:** `ensure_dirs()` создаёт `storage_dir`, `documents_dir`, `demo_dir`, `laws_dir`, `templates_dir`, `runs_dir` и родителя `audit_log_path` (`backend/app/config.py:576-591`). `frontend_dir` не создаётся.
- **CONFIRMED:** относительные пути разрешаются от корня проекта (`backend/app/config.py:20-22`, `510-525`, `489-498`).
- **CONFIRMED:** `storage_summary()` считает размер originals и свободное место на диске storage (`backend/app/storage/case_files.py:112-136`), но не используется как retention/cleanup механизм.

## 3) Backup / restore и rollback миграций

### Backup / restore

- **CONFIRMED:** готовых backup/restore скриптов/процедур в `scripts/` и `deploy/` не найдено (просмотрены `scripts/`, `deploy/`, `docker-compose.yml`; специальных backup-скриптов нет).
- **CONFIRMED:** данные разнесены по нескольким местам: SQL БД, `storage_dir/originals`, Qdrant (`memory/local/server`), audit jsonl, runs/cache/logs. Единого snapshot/backup инструмента нет.
- **HYPOTHESIS (минимальный корректный backup для текущей архитектуры):**
  1. Остановить запись (backend/workers) или перевести в read-only окно.
  2. Для SQLite: копировать `courtdraft.db` + `-wal/-shm` согласованно (или после checkpoint/остановки процесса). Для PostgreSQL: `pg_dump`/snapshot.
  3. Скопировать `storage_dir/originals` (или весь `storage_dir`) и `qdrant_path` (если `QDRANT_MODE=local`).
  4. Скопировать `audit_log_path`, `runs_dir`, `RESPONSE_CACHE_PATH` (если задан), конфиг `.env`/секреты вне git.
  5. Зафиксировать версию кода и Alembic revision (`alembic current/heads`).
- **HYPOTHESIS (restore):** восстановить БД + originals + qdrant local + audit/runs/cache в те же пути/переменные окружения; затем проверить `/api/health`, `/api/ready`, выборочно кейсы/документы/поиск.
- **UNKNOWN:** проверенный restore runbook/автотест восстановления отсутствует.

### Rollback миграций

- **CONFIRMED:** Alembic настроен использовать URL из `DATABASE_URL`/`build_database_url(get_settings())`; offline/online работают; для SQLite включён `render_as_batch=True` (`backend/alembic/env.py:24-77`, `backend/alembic.ini:1-8`).
- **CONFIRMED:** `scripts/migration_smoke.py` проверяет на временной SQLite: один head, `upgrade head`, `current == head`, `alembic check` без drift, `downgrade base`, удаление temp DB (`scripts/migration_smoke.py:30-312`).
- **CONFIRMED:** `scripts/postgres_smoke.py` read-only по умолчанию; `--upgrade` разрешён только с `--confirm-empty-db` и только для пустой БД (`scripts/postgres_smoke.py:1-120`, `495-515`, `466-472`).
- **CONFIRMED:** при старте backend, если БД пустая и без `alembic_version`, делает `create_all`; если есть `alembic_version` — не трогает (`backend/app/db/bootstrap.py:31-76`). Drift (отсутствующие колонки) логируется и делает `/api/ready` неготовым (`backend/app/db/bootstrap.py:79-122`, `backend/app/main.py:131-141`, `backend/app/api/routes/system.py:62-71`).
- **CONFIRMED (риск):** подсказка по миграции hardcoded на `alembic stamp 4a19f2c7e8b1` (`backend/app/db/bootstrap.py:116-122`), тогда как в `backend/alembic/versions` есть более поздние ревизии (например `20261206_0604_4a42372ae6fa_...`). Это может привести к неверному ручному recovery.
- **HYPOTHESIS:** безопасный rollback production-миграции — только при наличии бэкапа + протестированного downgrade пути на копии; для SQLite downgrade/backup особенно рискованны из-за file locks/WAL и feature-specific данных.
- **UNKNOWN:** регулярная проверка downgrade/upgrade на PostgreSQL с реальными данными не подтверждена (есть только smoke на пустой/временной БД).

## 4) Восстановление после partial build, stale CURRENT, checksum mismatch

### Что есть в коде сейчас

- **CONFIRMED (draft/facts jobs, in-process + DB state):** состояние job хранится в БД (`jobs`), реестр в памяти — только процессный кеш; при старте незавершённые `PENDING/RUNNING` могут быть восстановлены (`claim_interrupted`) или помечены прерванными (`mark_interrupted`) в зависимости от `job_resume_enabled` (`backend/app/main.py:143-179`, `backend/app/services/jobs.py:1-119`, `backend/app/services/job_recovery.py:1-268`). Повтор защищён от дубля версии через `_saved_work` (`backend/app/services/job_recovery.py:78-187`).
- **CONFIRMED (ограничения recovery):** при `workers>1` реестр не общий; recovery рассчитан на один процесс (`backend/app/services/jobs.py:13-19`, `116-119`). `facts` orphaned задания не авто-возобновляются, а помечаются failed с причиной (`backend/app/main.py:165-179`).
- **CONFIRMED (case evidence ingestion):** manifest/job/steps/pages/spans хранятся отдельно; есть дедуп по `(case_id, source_hash)` (`backend/app/services/case_evidence_ingestion.py:169-203`). Job имеет lease owner/until, heartbeat, renew/release, retry/backoff, requeue expired (`backend/app/db/case_evidence.py:147-315`, `backend/app/services/case_evidence_ingestion.py:1066-1139`, `backend/app/services/case_evidence_worker.py:35-125`).
- **CONFIRMED (partial build recovery для case evidence):** обработка идёт пошагово (`save_original`, `extract`, `persist_document_chunks`, `index`, `finalize`) с записью step states; повторный вызов может пропускать завершённые шаги/использовать идемпотентные upsert/replace (`backend/app/services/case_evidence_ingestion.py:63-74`, `452-540`, `1035-1105`).
- **CONFIRMED (stale lease):** worker периодически делает heartbeat и перед запуском requeue expired leases (`backend/app/services/case_evidence_worker.py:35-125`, `148-169`). При ошибке: retry с backoff для не-IngestionError до max_attempts, иначе FAILED (`backend/app/services/case_evidence_ingestion.py:1106-1139`).
- **CONFIRMED (checksum):** source hash (SHA256) считается от байтов и используется как `manifest.source_hash`; дубликат возвращает существующий manifest/job (`backend/app/services/case_evidence_ingestion.py:120-203`). Blob сохраняется как `storage_path` (`originals/.../<sha256[:12]>_<name>`) (`backend/app/services/case_evidence_ingestion.py:251-265`, `backend/app/storage/case_files.py:55-94`).

### Что отсутствует / риск

- **CONFIRMED:** понятия `CURRENT` pointer / атомарного переключения текущего индекса/снапшота нет.
- **CONFIRMED:** явной проверки checksum исходного blob при чтении/переиндексации нет (читается файл по `storage_path`, hash не сверяется повторно) (`backend/app/services/case_evidence_ingestion.py:257-265`, `1035-1105`).
- **CONFIRMED:** термин `stale` в коде используется для draft verification (`is_stale` report version vs draft current version), а не для CKB pointer (`backend/app/api/routes/drafts.py:248-270`, `986-989`, `backend/app/services/export_gate.py:9-23`, `backend/app/verification/contracts.py:185-217`).
- **UNKNOWN:** процедура восстановления «stale CURRENT» для CKB невозможна описать по факту кода, т.к. CURRENT не реализован.
- **HYPOTHESIS:** для будущего CKB build нужен атомарный pointer (`CURRENT`/alias) + manifest/checksum версии индекса + двухфазная публикация (build new -> verify -> switch CURRENT -> retain previous).

## 5) Диагностика и runbook

### Что есть

- **CONFIRMED:** health endpoints `/api/health`, `/api/ready`, `/api/info` (`backend/app/api/routes/system.py:29-72`).
- **CONFIRMED:** `scripts/health.ps1` печатает компонентный статус, режим LLM/embeddings и GPU (`scripts/health.ps1:29-108`).
- **CONFIRMED:** startup логирует режим, подключение БД, schema drift, прерванные задания (`backend/app/main.py:118-201`).
- **CONFIRMED:** audit chain есть (append-only JSONL + hash chain + verify) (`backend/app/audit/chain.py:1-102`), но отдельного CLI/runbook для проверки/ротации не видно.
- **CONFIRMED:** migration smoke scripts есть (`scripts/migration_smoke.py`, `scripts/postgres_smoke.py`).
- **CONFIRMED:** в `docs/` есть operational/related docs (`docs/deployment-rtx3050.md`, `docs/RELEASE_NOTES.md`, `docs/design/SCHEMA_BASELINE_TEST_PLAN.md`), но каталога `docs/operations/` до этого аудита не было.

### Чего не хватает (runbook)

- **UNKNOWN/отсутствует:** единый runbook запуска/остановки/диагностики для API + worker-ов + Qdrant/Postgres + проверок индекса.
- **UNKNOWN/отсутствует:** runbook восстановления после сбоя ingestion (ручные команды requeue/retry/inspect failed jobs/manifests/steps).
- **UNKNOWN/отсутствует:** runbook backup/restore/проверки целостности после restore.
- **UNKNOWN/отсутствует:** runbook по инцидентам «индекс рассинхронизирован / checksum mismatch / stale CURRENT» (и сами механизмы).
- **HYPOTHESIS:** минимальный runbook должен включать: проверка `/api/health`+`/api/ready`, логи `backend/.logs/*`, состояние DB (`alembic current`), состояние очередей (`document_ingestion_jobs`, `jobs`), состояние Qdrant коллекций, проверка места на диске (`storage_summary`/OS), процедура restart worker/API.

## 6) Case deletion / retention и риски

- **CONFIRMED:** `DELETE /api/cases/{id}` удаляет запись дела в БД и затем удаляет originals с диска; перед удалением пишет audit event `case.deleted`; ответ 204 (`backend/app/api/routes/cases.py:333-362`). Удаление БД полагается на FK cascade, в коде явно отмечено (`backend/app/services/case_service.py:116-150`, комментарий про audit и cascade).
- **CONFIRMED:** `delete_case_files` удаляет каталог `storage_dir/originals/<case_id>` рекурсивно (`backend/app/storage/case_files.py:96-102`).
- **CONFIRMED:** audit log сохраняется в файле (`data/audit/audit.jsonl`) и не привязан к удалению кейса; DB audit entries при удалении кейса могут терять ссылку на case_id (по комментарию в коде) (`backend/app/services/case_service.py:126-145`, `backend/app/audit/chain.py:43-102`).
- **CONFIRMED:** originals cleanup не чистит векторные данные Qdrant / внешние индексы / cache / runs / возможные производные артефакты.
- **HYPOTHESIS (риск):** после удаления кейса возможны orphan vectors/metadata в Qdrant или рассинхрон индекса, т.к. явного вызова удаления по case_id в store из delete-case route не видно.
- **CONFIRMED:** storage dedup при загрузке — по SHA256 в пределах дела; повтор того же файла в другом деле допустим (`backend/app/api/routes/cases.py:548-555`, `620-630`).
- **UNKNOWN:** формальная политика retention (сроки хранения дел/логов/аудита/кэшей/снапшотов) не зафиксирована в коде/скриптах.

## 7) Что нужно для GATE 4/7 и что сейчас отсутствует

> **UNKNOWN:** определения GATE 4/7 в репозитории не найдены (`rg "GATE 4|GATE 7"` в `docs/` пуст). Ниже — операционный gap-анализ относительно вопросов задания.

### Минимум, который нужен (HYPOTHESIS)

**Для GATE 4 (операционная готовность build/indexing контура, по смыслу вопроса):**
- Процессный запуск/остановка/health для build worker(ов) (не только API).
- Наблюдаемость очереди: метрики/статусы queued/running/failed/stale-lease/retry.
- Идемпотентный resume partial build + безопасный requeue.
- Проверяемый checksum/manifest контракт для входных данных и индекса.
- Runbook диагностики и восстановления.

**Для GATE 7 (backup/restore/recovery readiness, по смыслу вопроса):**
- Документированный и проверенный backup/restore (БД + originals + векторный индекс + audit/runs/cache по политике).
- Проверенный rollback/forward recovery миграций на целевом диалекте (Postgres).
- Процедура восстановления после partial build / stale pointer / checksum mismatch.
- Retention policy + безопасное удаление/очистка (включая индексы и производные данные).

### Что отсутствует сейчас (CONFIRMED/UNKNOWN)

- **CONFIRMED:** нет CKB-специфичных build/query workers, нет `CURRENT` pointer, нет wiki snapshots.
- **CONFIRMED:** нет backup/restore скриптов и runbook.
- **CONFIRMED:** нет log rotation/централизованного сбора логов; логи только локальные файлы/stdout.
- **CONFIRMED:** нет автоматической проверки checksum blob при чтении/восстановлении; есть только hash для дедупликации.
- **CONFIRMED:** нет явной очистки Qdrant/derived artifacts при удалении кейса (риск orphan data).
- **CONFIRMED:** Docker compose ссылается на отсутствующие `backend/Dockerfile` и `frontend/Dockerfile` (`docker-compose.yml:61-65`, `92-96`; файлов нет).
- **CONFIRMED:** schema drift hint hardcoded на старую ревизию (`backend/app/db/bootstrap.py:116-122`).
- **UNKNOWN:** подтверждённые RPO/RTO, restore drills, retention сроки, мониторинг/алерты, эксплуатационные SLO воркеров.

## Команды / результаты (фактические)

- `Get-ChildItem -Name D:\courtdraft-ai-t1079\scripts` — получен список скриптов (включая `start.ps1`, `stop.ps1`, `health.ps1`, `install.ps1`, `migration_smoke.py`, `postgres_smoke.py`).
- `Get-ChildItem -Name D:\courtdraft-ai-t1079` / `Get-ChildItem -Name deploy` — подтверждены `docker-compose.yml`, `deploy/` (systemd units), отсутствие `docs/operations/` на момент старта.
- Прочитаны: `scripts/start.ps1`, `scripts/stop.ps1`, `scripts/health.ps1`, `scripts/install.ps1`, `scripts/lib.ps1`, `scripts/migration_smoke.py`, `scripts/postgres_smoke.py`, `docker-compose.yml`, `.env.example`, `deploy/*.service`, `backend/app/config.py`, `backend/app/main.py`, `backend/app/api/routes/system.py`, `backend/app/db/session.py`, `backend/app/db/bootstrap.py`, `backend/app/services/health_service.py`, `backend/app/services/jobs.py`, `backend/app/services/job_recovery.py`, `backend/app/services/case_service.py`, `backend/app/services/case_evidence_worker.py`, `backend/app/services/case_evidence_ingestion.py` (ключевые участки), `backend/app/db/case_evidence.py` (lease/requeue сигнатуры), `backend/app/storage/case_files.py`, `backend/app/rag/store.py`, `backend/app/rag/shared.py`, `backend/app/audit/chain.py`, `backend/app/api/routes/cases.py`, `backend/alembic.ini`, `backend/alembic/env.py`.
- Поиск: `rg -n "CKB|ckb|knowledge_base|wiki_snapshot|build/query worker|stale CURRENT" backend/app --glob "*.py"` — **нет совпадений**.
- Поиск: `rg -n "GATE 4|GATE 7|Gate 4|Gate 7" docs --glob "*.md"` — **нет совпадений**.
- Проверка наличия Dockerfile: `backend/Dockerfile` и `frontend/Dockerfile` — **отсутствуют**.
- Полный pytest **не запускался** (по ограничению задачи).

## Риски (операционные)

1. **CONFIRMED:** нет backup/restore/runbook — риск невосстановимой потери данных (БД/originals/Qdrant/audit) при сбое диска/ошибке миграции.
2. **CONFIRMED:** логи без ротации (`scripts/start.ps1`, logging basicConfig) — риск заполнения диска.
3. **CONFIRMED:** Docker compose нерабочий как spec сборки (нет Dockerfile) и помечен как не для текущей dev-машины.
4. **CONFIRMED:** schema drift hint hardcoded на старую Alembic revision — риск неправильного ручного восстановления.
5. **CONFIRMED:** case delete не чистит векторный индекс/derived artifacts — риск orphan data/рассинхрона поиска.
6. **CONFIRMED:** нет CURRENT pointer/checksum verification/reindex publish protocol для CKB — требования «stale CURRENT / checksum mismatch» сейчас нефальсифицируемы и не закрыты кодом.
7. **HYPOTHESIS:** multi-process запуск сломает in-memory job registry семантику; для production worker/query контуров нужен отдельный процессный контракт.

## UNKNOWN / что нужно подтвердить

- Определения GATE 4/7 и критерии приёмки.
- Фактическое наличие/расположение production PostgreSQL backup, расписания и restore drills.
- Политика retention для дел, originals, audit log, runs, cache, логов, векторных индексов.
- Наличие внешнего мониторинга/алертов (диск, очередь jobs, stale leases, failed ingest, health).
- Требуется ли поддержка Qdrant server snapshots / migration между `memory/local/server`.
- Нужен ли CKB как отдельный сервис/БД/индекс или как расширение текущего case-evidence/RAG контура.