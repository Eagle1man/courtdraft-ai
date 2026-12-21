# CURRENT_RUNTIME_MAP (Phase 0, A1)

Дата аудита: 2026-12-05 (по окружению агента).  
Область: фактический runtime path и точки входа. Код/конфиги/тесты не менялись.

## Источники (прочитано)

- `backend/app/main.py`
- `backend/app/api/routes/system.py`
- `backend/app/api/routes/cases.py`
- `backend/app/api/routes/drafts.py`
- `backend/app/services/draft_service.py`
- `backend/app/agents/draft_agent.py`
- `backend/app/agents/evidence_pack.py` (точечно: `template_name_for_case`, сигнатуры/импорты по пути)
- `backend/app/agents/pipeline.py` (точечно: наличие `run_pipeline`)
- `backend/app/answer_contract/draft_preflight.py`
- `backend/app/verification/engine.py` (точечно: `verify_draft`)
- `backend/app/verification/recheck.py` (точечно: наличие `recheck_version`)
- `backend/app/services/job_recovery.py`
- `backend/app/services/jobs.py` (точечно: `JobState/Job/JobRegistry`)
- `backend/app/services/export_gate.py`
- `docs/CURRENT_ARCHITECTURE.md`
- ТЗ: `C:\Users\diorl\AppData\Local\Temp\opencode\uploads\ffa675e6-fb72-4320-b307-da766b15b746\writing-block (19).md` (разделы 0, 1, 15, 23, 28, 29)

Не проверено запуском: реальный HTTP runtime, docker/compose, миграции на живой БД, фактические ответы эндпоинтов. Только статический анализ кода/доков.

## 1) Точка входа FastAPI, lifespan, роутеры, условия

### Точка входа
- `backend/app/main.py`: `create_app(settings: Settings | None = None) -> FastAPI` (стр. ~85) создаёт приложение.
- Глобальный экземпляр: `app = create_app()` (стр. ~369).
- Локальный запуск: `if __name__ == "__main__": uvicorn.run("app.main:app", host=os.getenv("HOST","127.0.0.1"), port=int(os.getenv("PORT","8000")), reload=False, log_level="info")` (стр. ~372-381).

### Lifespan (`lifespan`, `@asynccontextmanager`, main.py ~114-216)
Порядок при старте:
1. `cfg.ensure_dirs()` — создание каталогов данных.
2. `check_local_only(cfg)` + лог `describe_check(cfg)` (`app.fav.startup`).
3. Если `await db.connect(cfg)` успешно:
   - `ensure_schema()` (`app.db.bootstrap`), лог URL (`describe_url(db.url)`).
   - `check_schema_drift()`; при расхождении только логирует ошибку + `MIGRATE_HINT` (не падает).
   - Восстановление заданий в отдельной DB-сессии (`session_scope(db.factory)`):
     - если `cfg.job_resume_enabled`: `JobRepository(session).claim_interrupted(max_attempts=cfg.job_resume_max_attempts)` -> список `recovered`.
     - иначе: `JobRepository.mark_interrupted()` (лог предупреждения).
     - всегда: `JobRepository.fail_orphaned(kind="facts", error=...)` для orphaned extraction jobs.
   - если `recovered` не пустой: `app.state.jobs_recovery = asyncio.create_task(resume_interrupted(cfg, recovered), name="jobs-recovery")` (фон, не блокирует старт).
4. Если БД недоступна: warning, приложение стартует в degraded-режиме без БД-зависимых возможностей (по коду/комментарию).
5. Лог старта режима (`cfg.app_env/llm_provider/embedding_provider`), при не-real режиме логирует MOCK.

Порядок при остановке:
- отменяет `app.state.jobs_recovery` task (если есть и не done), ждёт `CancelledError`.
- `close_store()` (`app.rag.shared`) — закрытие файлового Qdrant клиента.
- `db.disconnect()`.

Best-effort/устойчивость:
- drift схемы только логируется; readiness `/api/ready` отдельно вернёт 503 при drift.
- ошибки разбора прерванных jobs ловятся и логируются (`except Exception` в startup-блоке recovery).

### Конфигурация приложения (`create_app`)
- Лицензия офлайн проверяется на сборке app: `check_license_auto(cfg.license_file)` (`app.licensing`).
  - если `cfg.license_required` и лицензия не активна: warning, но приложение создаётся (ограничение генерации проверяется в route).
- `app.state.settings = cfg`.
- Rate limit: `limiter.enabled = cfg.rate_limit_enabled`; handler `RateLimitExceeded -> 429`.
- Middleware: `CORSMiddleware` (origins из `cfg.cors_origin_list`), `GZipMiddleware(minimum_size=1024)`.
- Глобальный exception handler: логирует exception, возвращает 500; текст исключения только при `cfg.debug`.

### Подключённые роутеры и условия (`create_app`)
Всегда:
- `system.router`
- `distillation.router` (всегда; сам route отвечает 409 при выключенной платформе — по комментарию)
- `cases.router` с зависимостью `Depends(get_principal)`
- `masking.router`, `feedback.router`, `auth.router`, `audit.router`, `core.router`

Условно:
- `hitl.router` — только если `cfg.hitl_enabled` (`HITL_ENABLED`).
- `agents.router` — только если `cfg.orchestrator_enabled`.
- Профиль/флаги:
  - если `cfg.product_profile is ProductProfile.CRIMINAL` (`criminal_profile`): подключается только `criminal.router`.
  - иначе (гражданский профиль): подключаются `claims`, `passport`, `drafts`, `facts`, `speech`, `demo`.
  - дополнительно в гражданском профиле: `criminal.router` подключается если `cfg.criminal_enabled` (обратная совместимость).

Прочие endpoint'ы в `main.py`:
- `GET /api` (служебный индекс), `GET /` (redirect на `/app/` или JSON), `GET /app` redirect при наличии фронта.
- Статика фронта монтируется на `/app` только если `cfg.frontend_available` (`_NoCacheStaticFiles`, `Cache-Control: no-store`).

## 2) Фактический путь `POST /api/cases/{id}/draft`

Endpoint: `backend/app/api/routes/drafts.py` -> `generate_draft(...)` (стр. ~492), prefix роутера `/api`, итоговый путь: `POST /api/cases/{case_id}/draft`.

### 2.1 API-вход и предусловия (синхронно в HTTP-запросе)

1. **Создание сервиса/проверка БД-сессии**
   - `get_session()` (drafts.py): если `db.available` false -> `503`; иначе `session_scope(db.factory)` yield `AsyncSession`.
   - `service = DraftService(session)`.
2. **Проверка дела**
   - `case = await service.cases.get(case_id)`.
   - Ошибка чтения -> `503`.
   - Нет дела -> `404`.
3. **Проверка поддерживаемости шаблона по типу дела (до постановки job)**
   - `template_name_for_case(case.case_type)` (`app.agents.evidence_pack`).
   - `DraftTemplateUnsupportedError` -> `422`.
4. **Нормализация вида документа**
   - `effective_document_kind = normalize_document_kind(payload.document_kind, template_name=payload.template_name, claim_data=payload.claim_data)`.
5. **Лицензионный gate на генерацию (до job)**
   - если `cfg.license_required` (default true по коду): `check_license_auto(cfg.license_file)`; если не active -> `403`.
6. **Дедупликация активного job (только не-wait режим)**
   - если не `wait`: `JobRepository(session).find_active(case_id, kind="draft")`.
   - если active найден: возвращает текущий `DraftJobOut` (берёт in-memory job через `jobs.get()` для queue view; если в памяти нет, использует запись БД/пустой view).
7. **Назначение модели**
   - `assignment = await ModelRouter(session, cfg).assign(case_id)`.
   - `await session.commit()` (фиксирует назначение до фоновой задачи).
8. **Ветка `wait=false` (асинхронная постановка job)**
   - `job_kind = "claim" | "judgment"` по `effective_document_kind`.
   - `job = await jobs.create(case_id, kind=job_kind)` (in-memory registry, `app.services.jobs`).
   - DB запись job: `JobRepository.create(...)` + `JobRepository.update(payload={document_kind, claim_data})` + `session.commit()`.
   - `background.add_task(run_generation, job.id, case_id, payload.actor, cfg, assignment.model, payload.template_name, effective_document_kind, payload.claim_data)`.
   - HTTP ответ `202` с `DraftJobOut` (включая queue/progress/stage из in-memory view).
9. **Ветка `wait=true` (синхронно в запросе, тестовый/спец режим)**
   - строит provider: `build_llm_provider(cfg, model=assignment.model)`.
   - вызывает `await service.generate(...)` напрямую.
   - ошибки мапятся: `CaseNotReadyError -> 409`, `DraftGenerationBlocked -> 422` (с detail: hard_blockers/blocked_sections/requirements), `DraftTemplateUnsupportedError -> 422`.
   - `await session.refresh(draft)`; возвращает `DraftOut` (200/модель ответа FastAPI по схеме).

### 2.2 Background/job исполнение (`run_generation`, drafts.py)

Функция: `run_generation(job_id, case_id, actor, cfg, model, template_name, document_kind, claim_data)` (async). Запускается через FastAPI `BackgroundTasks` из endpoint; также может вызываться при восстановлении (`job_recovery.resume_one`).

Поведение:
- нормализует `effective_document_kind`.
- `jobs.update(job_id, stage="queued", progress=0)`.
- берёт слот генерации: `async with _generation_slots()` где `_generation_slots()` = `asyncio.Semaphore(max(1, get_settings().generation_max_concurrency))` (per-event-loop dict). Это ограничивает **локальную конкурентность процесса**.
- после захвата слота: перевод job в `RUNNING` (`jobs.update` + `persist_job_state` в БД).
- выполняет генерацию в новой DB-сессии: `async with session_scope(db.factory) as session: DraftService(session).generate(...)`.
- по успеху: обновляет job в памяти (`saving` -> `done`, result_draft_id/version/verification_status) и в БД (`persist_job_state`).
- по ошибкам:
  - `CaseNotReadyError | DraftTemplateUnsupportedError | DraftGenerationBlocked` -> job `FAILED`, error сохраняется (best-effort статусизация ошибки, не 500 в фоне).
  - прочие `Exception` -> лог `logger.exception`, job `FAILED`, error усечён до 400 символов.

Best-effort/границы:
- `persist_job_state()` пишет в БД отдельно (best-effort persistence статуса; реализация в `app.services.job_state`, не читалась подробно).
- In-memory `jobs` и DB `JobRepository` синхронизируются вручную (две системы состояния).

### 2.3 `DraftService.generate()` (основной orchestration, draft_service.py)

Сигнатура: `async def generate(...) -> tuple[Draft, DraftVersion, VerificationReport, EvidencePack]`.

Фактический порядок:
1. **Загрузка дела** (`CaseRepository.get`) -> `LookupError` если нет.
2. **Определение шаблона по типу дела**: `default_template_name = template_name_for_case(case.case_type)`.
3. **Сбор EvidencePack**: `pack = await self.build_pack(case_id)`.
4. **Определение answer_kind** (`claim`/`judgment`) для подмешивания ответов судьи.
5. **Подмешивание сохранённых ответов судьи** (`_judge_answers`) через `apply_answers_to_pack` (если есть). Логирует количество применённых ответов.
6. **Подмешивание review_hints** (если переданы) в `pack.gaps` (через `replace`).
7. **Commit перед тяжёлой/внешней частью**: `await self._session.commit()` (чтобы не держать SQLite write lock во время LLM/embedding операций).
8. **Применение правового контекста к пакету**: `await self.apply_law_context(pack)` (вне транзакции/после commit по дизайну).
9. **Сохранение EvidencePack**: `saved = await self.save_pack(case_id, pack)`; затем `commit()`.
   - `save_pack()` пишет `EvidenceItem` через `EvidenceRepository.replace_for_case`.
   - затем пытается dual-write trace (`case_evidence_trace.dual_write_evidence_pack`) в `try/except` (best-effort; при ошибке warning и trace=`{enabled:0,error...}`).
   - пишет audit `evidence.saved`.
10. **Выбор effective template/document kind** (явный `document_kind`/`template_name`/`claim_data`/default).
11. **Загрузка шаблона**: `template = load_template(name=effective_template_name)`.
   - fallback: если claim-документ и шаблон `civil_claim` не найден, используется пустой template `{name, sections:[]}`; иначе исключение пробрасывается.
12. **Draft preflight (условно)**
   - если `cfg.answer_contract_enabled` и не `skip_answer_contract`:
     - `draft_preflight(pack, case_id, document_kind=effective_document_kind)` (`app.answer_contract.draft_preflight`).
     - `blocked_sections = template_blockers(draft_preflight_report)`.
     - логирует решение/доступные/заблокированные секции/предупреждения.
     - `assert_draft_can_generate(draft_preflight_report)` -> бросает `DraftGenerationBlocked` только при `decision == BLOCKED`; `READY_WITH_GAPS` не блокирует.
   - preflight-решение сохраняется в `draft_preflight_decision` (иначе `"SKIPPED"`).
13. **Загрузка trace context (best-effort)**
   - `load_case_trace_context(self._session, case_id)` в `try/except`; при ошибке warning, `trace_context=None`.
   - если trace_context dict: добавляет блок `[TRACE_LEDGER_SUMMARY]` в `pack.law_context` (best-effort через `contextlib.suppress`).
   - `commit()` после чтения trace context (комментарий: снять SQLite lock до генерации).
14. **Генерация + verification (ветвление по режиму)**
   - **Ветка A: claim** (`effective_document_kind == "claim"`)
     - загружает passport (`_load_claim_passport`, из БД или из материалов; может persist discovered passport) + `commit()`.
     - `draft_result = await generate_claim_draft(...)` (`app.drafting.claim_draft`).
     - `report = verify_claim_draft(...)`.
     - если паспорт есть: строит deviations (`build_deviations`) и `DeviationRepository.replace_for_case(...)`.
   - **Ветка B: multi-agent (non-claim)** (`cfg.multi_agent_enabled`)
     - `pipeline = await run_pipeline(pack, template, provider, settings=cfg, trace_context=trace_context)` (`app.agents.pipeline`).
     - `draft_result = pipeline.draft`, `report = pipeline.verification`, `harness = pipeline.harness` (если есть).
   - **Ветка C: обычный draft (non-claim, non-multi-agent)**
     - `draft_result = await generate_draft(pack, template, provider=provider, blocked_sections=blocked_sections)` (`app.agents.draft_agent`).
     - `report = verify_draft(draft_result, pack, trace_context=trace_context)` (`app.verification.engine`, синхронно).
     - если `cfg.model_harness_enabled`: пытается `run_harness_capabilities(...)` (`app.harnesses.integration`) в `try/except` (best-effort; при ошибке пишет harness error структуру и warning).
15. **Audit/metrics после генерации (best-effort, не ломает генерацию)**
   - `_record_run_audit_and_metrics(...)` обёрнут в `try/except` внутри метода; пишет лог document audit и run metrics JSON в `storage_dir/run_metrics` (если настроено).
16. **Persist draft/version/verification**: `_persist(...)` (см. ниже), затем audit `draft.generated`.
17. Возврат `(draft, version, report, pack)`.

### 2.4 Внутри `agents.draft_agent.generate_draft()` (генерация секций)

Функция: `async def generate_draft(...) -> DraftResult` (draft_agent.py). Это генератор секций (не persistence).

Фактический порядок (по коду):
1. Выбор LLM provider:
   - если `provider is None`: выбирает route model через `resolve_route(TaskKind.SECTION_DRAFT, cfg)` и при необходимости копирует settings с `ollama_model`; строит provider `build_llm_provider(cfg)`.
   - иначе использует переданный provider.
   - response cache (`get_response_cache`) включается только когда provider не передан явно.
2. Формирует `sections_to_do` из template (`only_sections` фильтр).
3. Строит section routes: `route_sections(template.sections, allowed_model_sections=cfg.allowed_model_sections, blocked_sections=blocked_sections, only_sections=only_sections)`.
   - сопоставляет routes и sections 1:1; для секций без route добавляет fallback route `RouteKind.RULES` с reason `fallback: раздел не вернул роутер`.
4. Предварительный retrieval trace context по секциям (`retrieve_section_trace_async`) через `asyncio.gather` (best-effort; ошибки -> пусто).
5. Цикл по секциям (последовательно):
   - `RouteKind.SKIP` -> создаёт `SectionDraft` с `generation_status="PREFLIGHT_BLOCKED"`, `needs_review=True`, пустой текст, без LLM.
   - `RouteKind.RULES` -> детерминированные builders (`_build_intro/_descriptive/_established/_motivating/_objections/_operative_section`) без LLM.
   - иначе (model path):
     - `build_section_prompt(section, pack, section_retrieval=...)`; опционально добавляет GraphRAG context (`cfg.graphrag_enabled`, `KnowledgeGraph.from_pack(pack).context_for(...)`).
     - до 2 prompt-попыток (основной + якорный prompt с `SECTION_ANCHORS`).
     - LLM вызов через provider (`cache.generate(...)` или `llm.generate(...)`), `LLMRequest(role=GENERATION, temperature=0.1, max_tokens=resolve_max_tokens(...))`.
     - postprocess (`_postprocess`), проверка unusable reason.
     - sanity checks: `mark_unsourced_amounts`, `mark_unsourced_dates`; для `motivating` доп. `motivating_shortcoming`.
     - проверка purpose/сумм (`check_amounts_by_purpose`, только `AMOUNT_WRONG_PURPOSE` добавляется в gaps).
     - при bad output пробует следующий prompt.
6. **Локальный repair loop (после попыток генерации секции, в model path)**:
   - если `section_generation_status` в `{"OUTPUT_TRUNCATED", "EMPTY_OUTPUT"}`: вызывает `repair_section(...)` (`app.draft_orchestrator.repair`) с async `_regenerate` callback (ещё один LLM вызов на попытку repair, max_attempts=2).
   - при `FIXED` перепостпроцессит/перепроверяет суммы/даты; при неудаче оставляет текст/пометки review (по веткам кода).
7. Если текст пустой: section получает error/gap `раздел не сформирован...` (needs_review через gaps/flags).
8. Post-loop:
   - добавляет proof gaps в motivating (`proof_gaps(pack.items)`).
   - `_strip_markers()` для всех секций.
   - fallback builders для пустых `established/motivating` без `error` (заменяет на детерминированно собранный текст с gaps).
   - агрегирует `result.model` из секционных моделей, считает `total_latency_ms`.
9. Возвращает `DraftResult` (без сохранения в БД).

Примечание: repair здесь локальный (per-section) и conditional; отдельного cross-section orchestrator шага в этой функции не видно (cross-section модуль есть в пакете, но прямой вызов в прочитанном участке не подтверждён).

### 2.5 Verification

- Для claim-ветки: `verify_claim_draft(...)` (`app.drafting.claim_draft`), синхронность по сигнатуре не подтверждалась отдельно.
- Для обычной ветки: `verify_draft(draft, pack, trace_context=...)` (`app.verification.engine`, sync def) — rule-based проверка; вызывается после генерации, до persist.
- Для multi-agent ветки: verification приходит из `run_pipeline(...)` (внутренности pipeline не читались).

Отдельно есть API reverify:
- `POST /api/drafts/{draft_id}/reverify` (drafts.py) -> `DraftService.reverify(draft_id)` (в service читался далее по файлу; использует `recheck_version` из `app.verification.recheck`, sync). Это вне основного generate path.

### 2.6 Audit / metrics / persist / export gate

- **Audit/metrics (best-effort, generation path):** `DraftService._record_run_audit_and_metrics()` собирает `DocumentAuditRequest` (`app.draft_orchestrator.document_audit.audit_document`), считает source integrity на cited documents (`app.verification.source_integrity.check_source_integrity`), пишет run metrics (`app.llm.run_metrics.write_run_metrics`) в `storage_dir/run_metrics`; все исключения глушатся с warning.
- **Persist:** `DraftService._persist()` создаёт/обновляет `Draft`, добавляет `DraftVersion` (author `ai`), добавляет `Verification` запись (status/issues/claims_checked/unsupported_claims/sections_checked). В issues дополнительно кладёт meta-объекты (`__legal_audit__`, `__claim_proofs__`, `__claim_proof_summary__`, `__harness_capabilities__`) если есть.
- **Audit log (DB):** `AuditRepository.log(...)` вызывается для `evidence.saved`, `draft.generated` и др.
- **Export gate (не в generation, а в export):** `POST /api/drafts/{draft_id}/export-docx` (drafts.py) считает P0 из verification issues + `broken_numbers(text)`, проверяет stale verification; вызывает `assert_export_allowed(...)` (`app/services/export_gate.py`).
  - `mode="draft"` пропускает gate.
  - иначе блокирует (409) если `p0_count > 0` или `is_stale`.

## 3) Где каждый шаг (файл + функция/класс), sync/async/background, best-effort

| Шаг | Файл / функция(класс) | Режим | Best-effort / жёсткий |
|---|---|---|---|
| FastAPI app сборка | `backend/app/main.py:create_app` | sync (инициализация) | жёсткий для сборки app; license не active не роняет app |
| Lifespan startup/shutdown | `main.py:lifespan` | async | recovery/drift/logging частично best-effort; DB connect мягкий |
| DB connect/schema | `app/db/session.py` (используется), `app/db/bootstrap.py:ensure_schema/check_schema_drift` | async | отсутствие БД не роняет старт; drift только лог/ready 503 |
| Recovery interrupted jobs | `app/services/job_recovery.py:resume_interrupted/resume_one/_saved_work`; вызов `drafts.run_generation` | async background task | ошибки отдельных jobs собираются; `_saved_work` ошибки -> warning |
| Draft API endpoint | `backend/app/api/routes/drafts.py:generate_draft` | async HTTP | жёсткие проверки -> 4xx/503 |
| Job queue in-memory | `app/services/jobs.py:JobRegistry.create/get/update/queue_view` | async (lock) | in-memory only; теряется при рестарте процесса |
| Job persistence | `app/db/repositories.py:JobRepository.*`; `app/services/job_state.py:persist_job_state` | async DB | используется для recovery/polling; persist вызывается в отдельных местах (часть критична для наблюдаемости) |
| Background generation | `drafts.py:run_generation` + `FastAPI.BackgroundTasks.add_task` | background task (в процессе) | исключения переводятся в FAILED состояние |
| Concurrency gate | `drafts.py:_generation_slots` / `run_generation` | async semaphore | локальный лимит процесса (`generation_max_concurrency`) |
| EvidencePack build | `draft_service.py:DraftService.build_pack` -> `agents.evidence_pack.build_evidence_pack` | async wrapper / sync build (build не awaited) | жёсткий; нет документов -> `CaseNotReadyError` |
| Law context | `draft_service.py:apply_law_context` -> `rag.laws.law_context_for_case/materials_law_context` | async | зависит от RAG/настроек; вызывается вне транзакции |
| Save evidence + trace dual-write | `draft_service.py:save_pack` -> `EvidenceRepository.replace_for_case`, `case_evidence_trace.dual_write_evidence_pack`, `AuditRepository.log` | async | trace dual-write best-effort (try/except) |
| Draft preflight | `draft_service.py:generate` -> `answer_contract.draft_preflight.draft_preflight/assert_draft_can_generate/template_blockers` | sync | `BLOCKED` жёстко блокирует; `READY_WITH_GAPS` нет |
| Trace context load | `services.case_trace_context.load_case_trace_context` | async | best-effort (try/except) |
| Generation (claim) | `drafting.claim_draft.generate_claim_draft/verify_claim_draft` | async/sync (по вызову) | жёсткий в рамках ветки |
| Generation (multi-agent) | `agents.pipeline.run_pipeline` | async | жёсткий; внутренняя деградация не проверена |
| Generation (default) | `agents.draft_agent.generate_draft` | async | много локальных fallback/repair веток; LLM ошибки по секциям обрабатываются |
| Section routing | `draft_orchestrator.router.route_sections` | sync | fallback route при несовпадении |
| Section retrieval (trace) | `services.section_retrieval.retrieve_section_trace_async` | async (`gather`) | best-effort |
| Local repair | `draft_orchestrator.repair.repair_section` + callback в `draft_agent` | async | best-effort улучшение; может остаться UNFIXED |
| Verification (default) | `verification.engine.verify_draft` | sync | жёсткий шаг pipeline (результат сохраняется) |
| Harness post-check (non-pipeline) | `harnesses.integration.run_harness_capabilities` | async | best-effort (try/except) |
| Audit/metrics | `draft_service._record_run_audit_and_metrics` -> `draft_orchestrator.document_audit.audit_document`, `verification.source_integrity.check_source_integrity`, `llm.run_metrics.write_run_metrics` | sync/IO | полностью best-effort (внешний try/except) |
| Persist draft/version/verification | `draft_service._persist`, `DraftRepository.add_version/add_verification` | async DB | жёсткий для завершения generate |
| Export DOCX | `api/routes/drafts.py:export_draft_docx` -> `services.export_docx.export_docx` | async HTTP | жёсткий на чтение данных |
| Export gate | `services.export_gate.assert_export_allowed` | sync | жёсткий при mode!=draft (409 на блокерах/stale) |

## 4) Ветки claim / multi-agent / harness и их условия

### Claim
- Включение ветки в `DraftService.generate()`: `if effective_document_kind == "claim": ...`
- `effective_document_kind` вычисляется из явного `document_kind`, иначе `claim` если `template_name == "civil_claim"` или передан `claim_data`, иначе `judgment`.
- Дополнительно в API: `normalize_document_kind(...)` используется для job kind/payload и routing логики запроса.
- Claim-ветка использует `generate_claim_draft` + `verify_claim_draft` + deviations из паспорта; **не** использует default `generate_draft()`/`verify_draft()`/harness блок из default ветки.

### Multi-agent
- Включение: только в non-claim ветке, если `cfg.multi_agent_enabled` истинен: `elif cfg.multi_agent_enabled: run_pipeline(...)`.
- Источник: `app.agents.pipeline.run_pipeline` (код pipeline не детально аудирован).

### Harness
- В non-claim/non-multi-agent ветке: после `verify_draft()` запускается только если `cfg.model_harness_enabled`.
- Выполнение best-effort: исключение логируется, в результат кладётся структура harness с ошибкой.
- В multi-agent ветке harness может прийти из `pipeline.harness` (условия внутри pipeline не проверены).
- В `_persist()` meta `__harness_capabilities__` пишется только если передан `harness` и `harness.get("enabled")`.

### Сопутствующие ветки, влияющие на путь
- `wait=true` в endpoint: синхронная генерация в HTTP-запросе, без BackgroundTasks/job записи.
- `job_resume_enabled`: влияет на startup recovery (`claim_interrupted` vs `mark_interrupted`).
- `answer_contract_enabled` + `skip_answer_contract`: включает draft preflight.
- `rag_laws_enabled`: включает RAG-поиск норм в `apply_law_context`.
- `graphrag_enabled`: добавляет graph context в section prompt (draft_agent).
- `license_required`: блокирует POST generate (403) до постановки job.
- `rate_limit_enabled`: включает limiter.
- `product_profile` / `criminal_enabled` / `orchestrator_enabled` / `hitl_enabled`: определяют набор подключённых роутеров.

## 5) Флаги/настройки, которые меняют путь (по факту использования)

| Флаг/настройка | Где используется | Эффект |
|---|---|---|
| `APP_ENV` / `is_real_mode` | `main.py` логирование; косвенно по проекту | режим логируется; MOCK/real поведение провайдеров задаётся конфигом |
| `LLM_PROVIDER`, `EMBEDDING_PROVIDER` | `main.py` логирование; провайдеры строятся через фабрики (`build_llm_provider`/настройки) | выбор провайдера (в коде пути построения провайдера в фабрике не детально читался) |
| `LICENSE_REQUIRED`, `LICENSE_FILE` | `main.py` (startup warning), `drafts.generate_draft` (403), `services.claim_service` (отдельно) | блокировка генерации/части функций |
| `RATE_LIMIT_ENABLED` | `main.py` | включает/выключает limiter |
| `HITL_ENABLED` | `main.py` | подключение HITL router |
| `ORCHESTRATOR_ENABLED` | `main.py` | подключение agents router |
| `PRODUCT_PROFILE`, `CRIMINAL_ENABLED` | `main.py` | набор роутеров (drafts/facts/speech/demo/claims/passport vs criminal) |
| `JOB_RESUME_ENABLED`, `JOB_RESUME_MAX_ATTEMPTS` | `main.py` lifespan | recovery прерванных jobs |
| `GENERATION_MAX_CONCURRENCY` (через `get_settings()` в drafts) | `drafts._generation_slots` | лимит одновременных генераций в процессе |
| `ANSWER_CONTRACT_ENABLED` | `draft_service.generate` | включает draft preflight |
| `RAG_LAWS_ENABLED`, `RAG_LAWS_CONTEXT_CHARS` | `draft_service.apply_law_context` | подмешивание норм из RAG/материалов |
| `MULTI_AGENT_ENABLED` | `draft_service.generate` | ветка `run_pipeline` |
| `MODEL_HARNESS_ENABLED` | `draft_service.generate` | post-harness для default ветки |
| `GRAPHRAG_ENABLED` | `draft_agent.generate_draft` | graph context в prompt |
| `ALLOWED_MODEL_SECTIONS`, `draft_max_tokens*` и др. | `draft_agent.generate_draft`/router/model settings | маршрутизация/лимиты генерации |
| `STORAGE_DIR` | `_record_run_audit_and_metrics` | запись run metrics JSON |
| `FRONTEND_DIR` / `frontend_available` | `main.py` | раздача UI `/app` |

## 6) Расхождения с ТЗ и риски для Phase 1+

### Фактические расхождения/наблюдения относительно ТЗ (разделы 0/1/15/23/28/29)

1. **Target architecture из ТЗ ещё не является runtime-центром.** Фактический путь генерации строится вокруг `DraftService.generate()` + `EvidencePack` + `draft_agent`/`verify_draft`; `Case Analysis Package`/unified case representation в runtime path не найдено (в ТЗ это целевая эволюция, Phase 7/8 shadow mode).
2. **Section routing уже существует, но как текущий router, а не новая state-machine из ТЗ 15.3.** В коде используется `route_sections()` (`draft_orchestrator.router`) и локальные fallback/repair решения внутри `draft_agent.generate_draft`.
3. **Preflight есть, но это `draft_preflight` (answer-contract preflight), а не отдельный слой Case Intelligence preflight из целевой схемы ТЗ.** Включается флагом `ANSWER_CONTRACT_ENABLED`.
4. **Source integrity/audit есть частично и best-effort.** В generation path есть document audit + source integrity проверка ссылок на cited documents и run metrics (`DraftService._record_run_audit_and_metrics`), но шаг не блокирует генерацию и не является claim-level source integrity для каждого утверждения текста.
5. **Export gate реализован на экспортe DOCX, не как этап generation pipeline.** Это совпадает с фактическим кодом (`/drafts/{id}/export-docx`), но в текстовом описании ТЗ его легко воспринимать как часть общего пайплайна.
6. **Фоновая обработка — in-process BackgroundTasks + in-memory JobRegistry, с DB persistence.** Это не внешняя очередь/воркер. Перезапуск опирается на recovery механизм, но in-memory состояние теряется.
7. **Мульти-агентный и harness контуры присутствуют как опциональные ветки, но не являются базовым default path.** Default non-claim путь: `generate_draft()` -> `verify_draft()` -> optional harness.

### Риски для Phase 1+ (миграция к целевой архитектуре ТЗ)

- **Двойной источник истины по состоянию job:** in-memory `jobs` + DB `JobRepository` + `persist_job_state` синхронизируются вручную; риск рассинхрона статусов/прогресса/повторного resume.
- **In-process BackgroundTasks:** нет изоляции воркера/очереди/надёжного distributed lock; ограничение concurrency только локальным semaphore.
- **Сильная связанность DraftService с текущим EvidencePack-потоком:** внедрение Case Analysis Package (shadow mode) потребует аккуратной точки интеграции без ломки текущего runtime path.
- **Preflight semantics ограничены текущей моделью (`READY/READY_WITH_GAPS/BLOCKED`) и шаблонным маппингом секций:** расширение на richer case intelligence может потребовать совместимого контракта.
- **Best-effort audit/metrics/trace:** полезно для наблюдаемости, но не даёт строгих гарантий полноты provenance/аудита для Phase 1+ требований ТЗ.
- **Проверка source integrity в audit сейчас coarse-grained (по cited document names, quote пустой):** не покрывает claim-level доказуемость с точными span/offset.
- **Ветка claim отделена от default draft pipeline:** будущие изменения верификации/provenance/harness нужно синхронизировать между ветками, иначе поведение разъедется.
- **Схема БД проверяется на drift только логом на старте; runtime может продолжить работать и падать позже на запросах.** Для Phase 1+ (новые сущности/миграции) это повышает риск скрытых несовместимостей.

## Короткие факты (для handoff)

- Entry point: `backend/app/main.py` (`create_app`, `lifespan`, `app = create_app()`).
- Draft generate endpoint: `POST /api/cases/{case_id}/draft` -> `drafts.generate_draft` (202 + background job по умолчанию; `wait=true` синхронно).
- Background executor: FastAPI `BackgroundTasks` + local semaphore + in-memory `jobs` + DB `JobRepository`.
- Core pipeline: `DraftService.generate()` = build pack -> answers/hints -> apply law context -> save pack/trace -> preflight (optional) -> trace context -> generate+verify (claim/multi-agent/default) -> audit/metrics best-effort -> persist.
- Default generation: `agents.draft_agent.generate_draft()` делает route_sections, per-section rules/model generation, локальный repair, post-fallbacks.
- Export gate находится на `POST /drafts/{draft_id}/export-docx`, а не внутри generate.
- Recovery после рестарта: `lifespan` -> `JobRepository.claim_interrupted/fail_orphaned` -> `asyncio.create_task(resume_interrupted)` -> `run_generation`.
