# CKB API contract (design, GATE 2)

Дата: 2026-06-12. Статус: **design-only, не реализация**. Код/роутеры/конфиги не менялись.

## 0. Основание и границы

Источники (прочитано):
- `docs/architecture/CASE_KNOWLEDGE_WIKI_ARCHITECTURE.md` (§3.2, §5, §6, §10, §11) — query path read-only, case isolation/P0-E, modes/flags/P0-F, D-011/D-013/D-014/D-015.
- `docs/architecture/CASE_KNOWLEDGE_DATA_CONTRACT.md` (§2.2, §10, §10.3, §11, §13) — case isolation, build/version manifest, publish atomicity, citation/source-integrity rules.
- `docs/audit/CKB_API_CLI_AUDIT.md` — фактические API/CLI conventions и safe integration pattern.
- `backend/app/api/routes/*` (cases/drafts/system/core/auth/audit/claims/criminal/agents) — conventions: prefixes, deps, errors, job polling.
- `backend/app/auth/rbac.py`, `backend/app/auth/access.py` — `get_principal`, `require_roles`, `can_access_case`.
- `backend/app/services/jobs.py` — in-memory `JobRegistry` (`PENDING/RUNNING/DONE/FAILED`), queue/ETA/progress.
- `backend/app/config.py` — feature-flag pattern, default OFF, `AUTH_MODE`.

Примечание по запросу «spec §11/§12»: отдельного файла `spec*.md` в репозитории не найдено. Использованы нормативные CKB-документы архитектуры/контракта данных (включая §10–§11) и аудиты. Если есть внешний spec с иной нумерацией, контракт нужно сверить.

Жёсткие ограничения (DECIDED/BLOCKED):
- **D-001/D-015:** DB — source of truth; Markdown/materialized wiki — производное; Markdown не источник цитирования/доказательств.
- **D-002/P0-F:** default OFF; только `OFF|BUILD_ONLY|SHADOW|MANUAL_PREVIEW`; `ACTIVE` запрещён.
- **D-003/P0-G:** no probabilistic auto-merge/auto-truth/auto-publication unresolved facts.
- **D-014/P0-E:** shared/LAN exposure без case isolation/auth hardening запрещён.
- **No production substitution:** CKB не подключается к `DraftService.generate()/verify()`, RAG retriever, prompts, preflight, evaluator.

## 1. Endpoint surface (case-scoped)

Все CKB endpoints case-scoped. Внешний prefix: `/api/cases/{case_id}/knowledge/...` (совместим с текущим `cases` router prefix и требованием P0-E «every CKB endpoint includes case_id»).

Router: новый изолированный `backend/app/api/routes/case_knowledge.py` (future), **не монтируется** когда feature выключен. Runtime guard внутри handler — defense in depth (аналог `criminal.analyze`).

| Method | Path | Mode gate | Назначение |
|---|---|---|---|
| POST | `/api/cases/{case_id}/knowledge/build` | `BUILD_ONLY`, `SHADOW`, `MANUAL_PREVIEW` | Запустить build/index/validation/publish pipeline для дела. Async job. |
| GET | `/api/cases/{case_id}/knowledge/builds/{job_id}` | same | Статус конкретной build-job (CKB status enum). |
| GET | `/api/cases/{case_id}/knowledge/status` | same | Текущий статус CKB по делу: latest build, current published snapshot, counters, feature/mode. |
| POST | `/api/cases/{case_id}/knowledge/query` | `SHADOW`, `MANUAL_PREVIEW` | Read-only query по опубликованному snapshot. |
| GET | `/api/cases/{case_id}/knowledge/preview` | `MANUAL_PREVIEW` (read-only preview) | Read-only preview published wiki pages/index для human review. |
| POST | `/api/cases/{case_id}/knowledge/evidencepack/candidate` | `SHADOW` (benchmark/harness only) | Собрать candidate EvidencePack/context из published CKB snapshot; **не production**. |

Не входит в GATE 2 / запрещено:
- любой endpoint без `case_id`;
- публичный/общий render path для CKB artifacts;
- mutation endpoint для staging/published snapshot содержимого;
- auto-publish unresolved facts / review promotion / truth promotion.

Совместимость с существующим job polling:
- Build создаёт `JobRecord(kind="ckb_build")` и in-memory job (если используется текущий registry) для наблюдаемости.
- Канонический статус для клиента — `GET /knowledge/builds/{job_id}` (CKB enum). `GET /api/jobs/{job_id}` может показывать совместимый legacy view (`state/stage/progress`) только как additive alias, без изменения semantics существующих draft/facts jobs.

## 2. Schemas (Pydantic-like) и статусы

### 2.1 Common enums

```python
class CkbMode(str, Enum):
    off = "off"
    build_only = "build_only"
    shadow = "shadow"
    manual_preview = "manual_preview"
    # ACTIVE запрещён (D-002).

class CkbBuildStatus(str, Enum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    PARTIAL = "PARTIAL"       # build завершился с non-fatal ошибками; артефакт не опубликован, но diagnostics доступны
    VALIDATING = "VALIDATING" # build собран, идут проверки целостности/provenance/coverage
    PUBLISHED = "PUBLISHED"   # immutable snapshot опубликован (CURRENT/manifest согласованы)
    FAILED = "FAILED"         # фатальная ошибка, публикации нет
    CANCELLED = "CANCELLED"   # отменено до публикации (только если реализован cancel; см. UNKNOWN)

class CkbPublicationStatus(str, Enum):
    none = "none"
    staged = "staged"
    validated = "validated"
    published = "published"
    rolled_back = "rolled_back"
    superseded = "superseded"

class CkbErrorCode(str, Enum):
    CKB_DISABLED = "CKB_DISABLED"
    CKB_MODE_FORBIDDEN = "CKB_MODE_FORBIDDEN"
    CASE_NOT_FOUND = "CASE_NOT_FOUND"
    CASE_ACCESS_DENIED = "CASE_ACCESS_DENIED"
    BUILD_NOT_FOUND = "BUILD_NOT_FOUND"
    BUILD_CONFLICT = "BUILD_CONFLICT"
    SNAPSHOT_NOT_PUBLISHED = "SNAPSHOT_NOT_PUBLISHED"
    SNAPSHOT_STALE = "SNAPSHOT_STALE"
    INVALID_REQUEST = "INVALID_REQUEST"
    PROVENANCE_INTEGRITY_ERROR = "PROVENANCE_INTEGRITY_ERROR"
    PUBLISH_ATOMICITY_ERROR = "PUBLISH_ATOMICITY_ERROR"
    RATE_LIMITED = "RATE_LIMITED"
    DEPENDENCY_UNAVAILABLE = "DEPENDENCY_UNAVAILABLE"
    INTERNAL_ERROR = "INTERNAL_ERROR"
```

### 2.2 Error schema

```python
class CkbErrorOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: CkbErrorCode
    message: str                 # безопасное сообщение, без PII/текста документов
    case_id: UUID | None = None
    job_id: UUID | None = None
    snapshot_id: UUID | None = None
    details: dict[str, str | int | bool | None] = Field(default_factory=dict)

# HTTPException.detail = CkbErrorOut.model_dump() для CKB-специфичных ошибок.
```

HTTP mapping:
- 400/422 — invalid request/schema/domain (`INVALID_REQUEST`).
- 401 — missing/invalid auth (`AUTH_MODE=local`).
- 403 — RBAC/case access denied (`CASE_ACCESS_DENIED`).
- 404 — case/build not found, или feature disabled в fail-closed режиме (`CKB_DISABLED`/`CASE_NOT_FOUND`/`BUILD_NOT_FOUND`; для disabled предпочтителен 404 чтобы не раскрывать surface, либо 409/503 по общей политике — NEEDS OWNER; см. §3).
- 409 — active build conflict / snapshot not published / mode forbids operation / integrity conflict.
- 429 — rate limit.
- 503 — DB/storage/index dependency unavailable.
- 500 — internal; detail без stacktrace/PII (debug-detail только по существующей политике `cfg.debug`).

### 2.3 Build request/response

```python
class CkbBuildRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["full", "incremental"] = "incremental"
    force: bool = False                      # explicit rebuild; не игнорирует budget/lock
    publish: bool = False                    # только для SHADOW/MANUAL_PREVIEW; BUILD_ONLY игнорирует/отвергает
    source_document_ids: list[UUID] | None = None  # optional subset; default = all case docs eligible
    max_documents: int | None = Field(default=None, ge=1, le=500)
    dry_run: bool = False                    # validate/plan only, no publish, no persistent snapshot mutation
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)

class CkbBuildAcceptedOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    job_id: UUID
    case_id: UUID
    kind: Literal["ckb_build"] = "ckb_build"
    status: CkbBuildStatus = CkbBuildStatus.QUEUED
    mode: Literal["full", "incremental"]
    requested_by: str | None = None          # username/subject id, not PII beyond account id
    created_at: datetime
    queue_position: int | None = None
    eta_seconds: int | None = None
    poll_url: str                            # /api/cases/{case_id}/knowledge/builds/{job_id}
```

### 2.4 Build status

```python
class CkbBuildStatsOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    documents_seen: int = 0
    documents_indexed: int = 0
    chunks_indexed: int = 0
    assertions_extracted: int = 0
    events_extracted: int = 0
    contradictions_found: int = 0
    open_questions: int = 0
    publish_blockers: int = 0
    duration_ms: int | None = None

class CkbBuildStatusOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    job_id: UUID
    case_id: UUID
    kind: Literal["ckb_build"] = "ckb_build"
    status: CkbBuildStatus
    stage: str = ""                          # queued|loading|extracting|linking|validating|publishing|done|failed
    progress: int = Field(default=0, ge=0, le=100)
    error: CkbErrorOut | None = None
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    queue_position: int | None = None
    eta_seconds: int | None = None
    requested_mode: Literal["full", "incremental"]
    effective_mode: CkbMode                  # resolved from config at execution time
    snapshot_id: UUID | None = None          # published or staged snapshot id
    publication_status: CkbPublicationStatus = CkbPublicationStatus.none
    input_snapshot_hash: str | None = None
    stats: CkbBuildStatsOut = Field(default_factory=CkbBuildStatsOut)
```

Status semantics:
- `QUEUED` — запись создана, worker не стартовал.
- `RUNNING` — ingestion/extraction/index/materialization.
- `PARTIAL` — обработка завершилась с non-fatal ошибками части документов; диагностика доступна; publish запрещён по умолчанию.
- `VALIDATING` — артефакт собран, выполняются P0-A/B/C/D/E/G проверки (hash/version/anchors/case-scope/publish preconditions).
- `PUBLISHED` — только после успешной атомарной публикации (data contract §10.3). Для `BUILD_ONLY` этот статус не достигается.
- `FAILED` — фатальная ошибка или провал integrity/publish precondition; нет нового current published snapshot.
- `CANCELLED` — явная отмена до публикации; staging очищен/помечен cancelled. Если cancel не реализован в GATE 2, статус не используется и endpoint cancel не добавляется.

### 2.5 Case CKB status

```python
class CkbCaseStatusOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case_id: UUID
    feature_enabled: bool
    mode: CkbMode
    latest_job: CkbBuildStatusOut | None = None
    current_snapshot_id: UUID | None = None
    current_snapshot_status: CkbPublicationStatus = CkbPublicationStatus.none
    current_snapshot_published_at: datetime | None = None
    current_wiki_version_id: UUID | None = None
    documents_indexed: int = 0
    chunks_indexed: int = 0
    last_error: CkbErrorOut | None = None
    stale: bool = False                      # docs changed after published snapshot
```

### 2.6 Query request/response

```python
class CkbQueryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(min_length=1, max_length=4000)
    top_k: int = Field(default=10, ge=1, le=50)
    snapshot_id: UUID | None = None          # explicit published version; default CURRENT published
    include_quotes: bool = True
    include_debug_scores: bool = False       # only non-PII numeric debug

class CkbSourceRefOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case_id: UUID
    snapshot_id: UUID
    wiki_version_id: UUID | None = None
    document_id: UUID
    document_version_id: UUID | None = None
    source_span_id: UUID | None = None
    page_no: int | None = None
    paragraph_no: int | None = None
    char_start: int | None = None
    char_end: int | None = None
    anchor_validation_status: Literal["verified", "ambiguous", "invalid", "stale", "unverified"] | None = None

class CkbCitationOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    citation_id: str                         # stable within response
    source: CkbSourceRefOut
    quote: str | None = Field(default=None, max_length=1000)  # exact verified quote only; no LLM-generated quote
    quote_sha256: str | None = None

class CkbQueryItemOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rank: int
    score: float | None = None
    record_type: Literal["assertion", "event", "entity", "document_chunk", "wiki_page"]
    record_id: UUID | str
    title: str | None = None
    text: str = Field(max_length=4000)       # bounded excerpt/snippet; not whole document
    citations: list[CkbCitationOut] = Field(default_factory=list)
    verification_status: str | None = None
    review_status: str | None = None
    truth_status: Literal["UNDETERMINED"] | None = None

class CkbQueryResponseOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case_id: UUID
    query_id: UUID
    snapshot_id: UUID
    wiki_version_id: UUID | None = None
    mode: CkbMode
    items: list[CkbQueryItemOut]
    degraded: bool = False
    warnings: list[str] = Field(default_factory=list)  # no PII, no doc text
```

Query invariants:
- только published snapshot (`CURRENT` или explicit `snapshot_id`), иначе 409 `SNAPSHOT_NOT_PUBLISHED`.
- no staging/mutable rows, no side effects.
- если citation/anchor не verified — item может вернуться только как non-authoritative diagnostic с явным статусом; по умолчанию query возвращает verified/eligible records (policy NEEDS OWNER, безопасный default = verified only).
- `query` не логируется raw; audit фиксирует hash/length/kind.

### 2.7 Preview response

```python
class CkbPreviewPageOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    page_id: str
    title: str
    path: str
    checksum_sha256: str | None = None

class CkbPreviewOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case_id: UUID
    snapshot_id: UUID
    wiki_version_id: UUID | None = None
    publication_status: CkbPublicationStatus
    pages: list[CkbPreviewPageOut]
    rendered_at: datetime | None = None
```

Preview отдаёт только метаданные/индекс опубликованных страниц или безопасный server-rendered excerpt; сырой filesystem path наружу не отдавать.

### 2.8 EvidencePack candidate (shadow adapter output)

```python
class CkbEvidenceCandidateItemOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    candidate_id: str
    fact_text: str = Field(max_length=4000)
    source: CkbSourceRefOut
    citations: list[CkbCitationOut] = Field(default_factory=list)
    verification_status: str | None = None
    review_status: str | None = None
    truth_status: Literal["UNDETERMINED"] | None = None
    mapping_confidence: float | None = Field(default=None, ge=0.0, le=1.0)

class CkbEvidencePackCandidateOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case_id: UUID
    snapshot_id: UUID
    wiki_version_id: UUID | None = None
    adapter: Literal["ckb_shadow_v1"] = "ckb_shadow_v1"
    source: Literal["ckb_shadow"] = "ckb_shadow"
    production_eligible: Literal[False] = False
    generated_at: datetime
    candidate_evidence_pack: dict[str, object]      # EvidencePack-compatible shape, versioned
    candidate_context: dict[str, object] = Field(default_factory=dict)
    diagnostics: dict[str, int | str | bool | None] = Field(default_factory=dict)
```

Contract invariants:
- output shape совместим по полям с candidate EvidencePack/context для benchmark harness, но имеет `source="ckb_shadow"` и `production_eligible=false`.
- adapter не вызывает `DraftService.generate()`, не пишет в draft graph, не подменяет `build_evidence_pack()`.
- используется только в `SHADOW`/benchmark harness или изолированном evaluation script.

## 3. Authz / RBAC / case isolation / deny-by-default / D-011

### 3.1 Existing facts (CONFIRMED)

- `AUTH_MODE=off|local`; local JWT access+refresh; off = no auth checks in dependencies that return None.
- `require_roles("admin","lawyer")` используется для write endpoints.
- Case isolation в текущих routes непоследовательна (`cases` использует student_code/owner patterns; `can_access_case()` существует, но не везде применён; часть endpoints проверяет только existence).
- D-011 (NEEDS_OWNER): case access model for local mode (owner_id/student_code/role) и CKB endpoint scope. D-014 блокирует shared/LAN exposure до hardening.

### 3.2 CKB contract (mandatory)

Deny-by-default:
- Если feature disabled (`case_knowledge_wiki_enabled=false` или mode `off`) — router не монтируется; runtime guard возвращает 404 `CKB_DISABLED` (не раскрывать surface).
- Если mode не разрешает операцию — 409 `CKB_MODE_FORBIDDEN`.
- Если principal отсутствует в local mode — 401.
- Если роль не разрешена — 403.
- Если case не существует/архивирован/не принадлежит scope — 404 или 403 по принятой политике D-011; безопасный default для design: 404 после access check, чтобы не leak existence (NEEDS OWNER).

RBAC matrix (proposed, pending D-011 finalization):

| Endpoint | Local mode roles | Off mode | Case access check |
|---|---|---|---|
| POST build | admin, lawyer | only single-user dev, still deny in shared/LAN | mandatory |
| GET build status | admin, lawyer, viewer | single-user dev | mandatory |
| GET case status | admin, lawyer, viewer | single-user dev | mandatory |
| POST query | admin, lawyer, viewer | single-user dev | mandatory |
| GET preview | admin, lawyer, viewer | single-user dev | mandatory |
| POST evidencepack/candidate | admin, lawyer | single-user dev; benchmark-only | mandatory |

Case isolation rules:
- `case_id` из path обязателен; body `case_id` (если появится) должен совпадать или отсутствовать.
- Все DB queries фильтруются по `case_id`.
- Проверка access до запуска build/query/preview/evidencepack.
- `student_code` query-param не является достаточной моделью для CKB; использовать централизованный helper (`can_access_case`/service-level guard) после решения D-011.
- Audit route для CKB действий должен быть case-scoped и не раскрывать чужие case IDs.

D-011 dependency:
- **BLOCKED for shared/LAN / non-dev exposure:** endpoint implementation cannot be considered safe until D-011 defines owner/tenant/role rules for local mode.
- **Can be implemented internally (single-user dev, flag off by default):** endpoint skeleton + deny-by-default guards + tests, but not enabled outside dev.

## 4. Feature flags / router mounting

### 4.1 Config (design)

```python
case_knowledge_wiki_enabled: bool = False   # default OFF, mandatory
case_knowledge_wiki_mode: Literal["off", "build_only", "shadow", "manual_preview"] = "off"
case_knowledge_max_build_docs: int = 500     # bounded by case_ingest_max_documents
case_knowledge_max_query_top_k: int = 50
case_knowledge_build_rate_limit: str = "2/minute"
case_knowledge_query_rate_limit: str = "30/minute"
```

Rules:
- Default in code and `.env.example`: disabled/off.
- `ACTIVE` is not accepted by schema/validator.
- Any unknown mode => startup/config validation error (fail closed).

### 4.2 Wiring (design)

In `create_app()`:
```python
if cfg.case_knowledge_wiki_enabled and cfg.case_knowledge_wiki_mode != "off":
    app.include_router(case_knowledge.router)
```

Additionally, in router handlers:
- reject when app settings missing/disabled/mode mismatch;
- reject when case access is not allowed.

No CKB router mounted => no OpenAPI entries for CKB in production default config.

## 5. Read-only query contract / version selection / no staging access

- Query service reads only published manifests/snapshots and DB rows marked as published/current for the same `case_id`.
- Version selection:
  - default: current published version for case;
  - optional `snapshot_id` / `wiki_version_id` only if that version is published and belongs to same case.
- Staging is inaccessible:
  - no endpoint accepts staging path/id;
  - service layer enforces `publication_status == published` (or equivalent current pointer check);
  - filesystem staging dir is internal.
- Read-only DB transaction / no mutation side effects.
- Response includes `case_id`, `snapshot_id`, `wiki_version_id`, record IDs, source span IDs/citations, verification/review statuses.
- No markdown-as-authority: citations resolve to DB/source spans.

## 6. Shadow adapter output contract / no production substitution

`POST /evidencepack/candidate` (or internal service called by benchmark harness) returns `CkbEvidencePackCandidateOut`.

Rules:
- Source is published CKB snapshot only.
- Output is candidate only: `source="ckb_shadow"`, `production_eligible=false`, adapter versioned.
- Candidate may be compared in benchmark A/B/C only.
- Forbidden: wiring into `DraftService.build_pack()`, `DraftService.generate()`, `build_evidence_pack()`, verifier, prompts, or runtime retrieval path.
- Any benchmark manifest stores only metadata: case_id, snapshot/wiki_version ids, input hashes, mode, adapter version, timestamps, counters; no PII/document text.

## 7. Idempotency, rate limits, budgets, audit events, PII

### 7.1 Idempotency

- `POST /build` accepts `Idempotency-Key` header and/or `idempotency_key` body field.
- Scope: same `case_id + endpoint + idempotency_key + normalized request hash`.
- If same key + same payload and active/recent job exists: return 202 with existing job.
- If same key + different payload: 409 `BUILD_CONFLICT`.
- Natural dedupe: at most one active `ckb_build` per case (`find_active` equivalent / DB unique guard for active status).

### 7.2 Rate limits / budgets

- Build: strict (`2/minute` default) + global concurrency budget (`generation_max_concurrency`/separate CKB budget).
- Query: moderate (`30/minute` default), bounded `top_k` and query length.
- Preview: moderate, metadata-only.
- EvidencePack candidate: strict, benchmark/internal use.
- Budgets: max documents/pages/chars/chunks per build from config; no unbounded full-case scan beyond configured limits.
- 429 responses must not include PII.

### 7.3 Audit events (append-only, metadata only)

Event types (proposed):
- `ckb.build.requested|queued|started|partial|validated|published|failed|cancelled`
- `ckb.query.executed`
- `ckb.preview.read`
- `ckb.evidencepack_candidate.generated`
- `ckb.access.denied`

Audit payload fields (allowed): `case_id`, `job_id`, `snapshot_id`, `wiki_version_id`, `actor_user_id`, `actor_role`, `mode`, `status`, `error_code`, `counts`, `duration_ms`, `input_snapshot_hash`, `query_hash`, `query_len`, `top_k`, `source="api"`. 
Forbidden in audit/logs: document text, query raw text, quotes, PII, prompts/responses, secrets.

### 7.4 PII / storage / secrets

- No PII in logs, audit, metrics labels, error details.
- Query text and document content may be processed in memory only; persisted artifacts store IDs/hashes/verified anchors per data contract.
- Secrets/tokens never logged.

## 8. OpenAPI outline and examples

### 8.1 OpenAPI outline

```yaml
openapi: 3.1.0
info:
  title: CourtDraft CKB (internal design)
  version: draft-0.1.0
x-feature-gate:
  enabled: CASE_KNOWLEDGE_WIKI_ENABLED=true
  mode: CASE_KNOWLEDGE_WIKI_MODE!=off
paths:
  /api/cases/{case_id}/knowledge/build:
    post:
      tags: [case-knowledge]
      summary: Start CKB build
      security: [{bearerAuth: []}]
      x-rbac: [admin, lawyer]
      x-case-scope: required
      responses:
        '202': {description: Build queued, content: {application/json: {schema: {$ref: '#/components/schemas/CkbBuildAcceptedOut'}}}}
        '401': {$ref: '#/components/responses/Unauthorized'}
        '403': {$ref: '#/components/responses/Forbidden'}
        '404': {$ref: '#/components/responses/NotFound'}
        '409': {$ref: '#/components/responses/Conflict'}
        '429': {$ref: '#/components/responses/RateLimited'}
  /api/cases/{case_id}/knowledge/builds/{job_id}:
    get:
      tags: [case-knowledge]
      summary: Get CKB build status
      x-rbac: [admin, lawyer, viewer]
  /api/cases/{case_id}/knowledge/status:
    get:
      tags: [case-knowledge]
      summary: Get case CKB status
      x-rbac: [admin, lawyer, viewer]
  /api/cases/{case_id}/knowledge/query:
    post:
      tags: [case-knowledge]
      summary: Query published CKB snapshot
      x-rbac: [admin, lawyer, viewer]
      x-mode: [shadow, manual_preview]
  /api/cases/{case_id}/knowledge/preview:
    get:
      tags: [case-knowledge]
      summary: Read-only published preview
      x-rbac: [admin, lawyer, viewer]
      x-mode: [manual_preview]
  /api/cases/{case_id}/knowledge/evidencepack/candidate:
    post:
      tags: [case-knowledge]
      summary: Build shadow EvidencePack candidate (no production substitution)
      x-rbac: [admin, lawyer]
      x-mode: [shadow]
components:
  securitySchemes:
    bearerAuth: {type: http, scheme: bearer, bearerFormat: JWT}
  schemas:
    CkbBuildRequest: {}
    CkbBuildAcceptedOut: {}
    CkbBuildStatusOut: {}
    CkbCaseStatusOut: {}
    CkbQueryRequest: {}
    CkbQueryResponseOut: {}
    CkbPreviewOut: {}
    CkbEvidencePackCandidateOut: {}
    CkbErrorOut: {}
```

### 8.2 Example requests/responses

Start build:
```http
POST /api/cases/9d2d4f7e-2d8d-4ab0-9e1d-8e2f0d4f0abc/knowledge/build
Authorization: Bearer <access>
Content-Type: application/json
Idempotency-Key: ckb-build-9d2d-20260612-001

{
  "mode": "incremental",
  "force": false,
  "publish": false,
  "max_documents": 200,
  "dry_run": false
}
```

```json
{
  "job_id": "5f6a5b8e-6c4b-4f19-9d2a-3b5fd0a9f111",
  "case_id": "9d2d4f7e-2d8d-4ab0-9e1d-8e2f0d4f0abc",
  "kind": "ckb_build",
  "status": "QUEUED",
  "mode": "incremental",
  "requested_by": "lawyer1",
  "created_at": "2026-06-12T10:00:00Z",
  "queue_position": 0,
  "eta_seconds": 120,
  "poll_url": "/api/cases/9d2d4f7e-2d8d-4ab0-9e1d-8e2f0d4f0abc/knowledge/builds/5f6a5b8e-6c4b-4f19-9d2a-3b5fd0a9f111"
}
```

Build status:
```http
GET /api/cases/9d2d4f7e-2d8d-4ab0-9e1d-8e2f0d4f0abc/knowledge/builds/5f6a5b8e-6c4b-4f19-9d2a-3b5fd0a9f111
Authorization: Bearer <access>
```

```json
{
  "job_id": "5f6a5b8e-6c4b-4f19-9d2a-3b5fd0a9f111",
  "case_id": "9d2d4f7e-2d8d-4ab0-9e1d-8e2f0d4f0abc",
  "kind": "ckb_build",
  "status": "VALIDATING",
  "stage": "validating",
  "progress": 90,
  "error": null,
  "created_at": "2026-06-12T10:00:00Z",
  "started_at": "2026-06-12T10:00:02Z",
  "finished_at": null,
  "queue_position": 0,
  "eta_seconds": 15,
  "requested_mode": "incremental",
  "effective_mode": "shadow",
  "snapshot_id": "7b2d4f7e-0000-4ab0-9e1d-8e2f0d4f0def",
  "publication_status": "staged",
  "input_snapshot_hash": "sha256:...",
  "stats": {
    "documents_seen": 42,
    "documents_indexed": 42,
    "chunks_indexed": 310,
    "assertions_extracted": 120,
    "events_extracted": 35,
    "contradictions_found": 2,
    "open_questions": 5,
    "publish_blockers": 0,
    "duration_ms": null
  }
}
```

Query:
```http
POST /api/cases/9d2d4f7e-2d8d-4ab0-9e1d-8e2f0d4f0abc/knowledge/query
Authorization: Bearer <access>
Content-Type: application/json

{
  "query": "дата передачи товара и акт приёмки",
  "top_k": 5
}
```

```json
{
  "case_id": "9d2d4f7e-2d8d-4ab0-9e1d-8e2f0d4f0abc",
  "query_id": "1f2d4f7e-3333-4ab0-9e1d-8e2f0d4f0222",
  "snapshot_id": "7b2d4f7e-0000-4ab0-9e1d-8e2f0d4f0def",
  "wiki_version_id": "8c2d4f7e-0000-4ab0-9e1d-8e2f0d4f0aaa",
  "mode": "shadow",
  "items": [
    {
      "rank": 1,
      "score": 0.91,
      "record_type": "assertion",
      "record_id": "a12d4f7e-0000-4ab0-9e1d-8e2f0d4f0bbb",
      "title": "Передача товара",
      "text": "Товар передан по акту от 10.03.2025.",
      "citations": [
        {
          "citation_id": "c1",
          "source": {
            "case_id": "9d2d4f7e-2d8d-4ab0-9e1d-8e2f0d4f0abc",
            "snapshot_id": "7b2d4f7e-0000-4ab0-9e1d-8e2f0d4f0def",
            "wiki_version_id": "8c2d4f7e-0000-4ab0-9e1d-8e2f0d4f0aaa",
            "document_id": "0a2d4f7e-0000-4ab0-9e1d-8e2f0d4f0ccc",
            "document_version_id": "1a2d4f7e-0000-4ab0-9e1d-8e2f0d4f0ddd",
            "source_span_id": "2a2d4f7e-0000-4ab0-9e1d-8e2f0d4f0eee",
            "page_no": 2,
            "paragraph_no": 3,
            "char_start": 120,
            "char_end": 156,
            "anchor_validation_status": "verified"
          },
          "quote": "Товар передан по акту от 10.03.2025.",
          "quote_sha256": "..."
        }
      ],
      "verification_status": "verified",
      "review_status": "pending",
      "truth_status": "UNDETERMINED"
    }
  ],
  "degraded": false,
  "warnings": []
}
```

Error example (no published snapshot):
```json
{
  "code": "SNAPSHOT_NOT_PUBLISHED",
  "message": "Для дела нет опубликованного CKB snapshot.",
  "case_id": "9d2d4f7e-2d8d-4ab0-9e1d-8e2f0d4f0abc",
  "job_id": null,
  "snapshot_id": null,
  "details": {"mode": "shadow"}
}
```

## 9. What is blocked by D-011/D-013 and what can be implemented internally

### Blocked by D-011 (case access model / local mode scope)
- Any shared/LAN exposure of CKB endpoints.
- Final RBAC/case-ownership policy for local mode (owner_id vs student_code vs role-only).
- Safe behavior for `AUTH_MODE=off` outside single-user dev.
- Decision on 404-vs-403 for foreign case existence leakage.
- Production-like multi-user rollout.

### Blocked by D-013 (deploy topology / backup / retention / RPO-RTO)
- Production-like shadow operation claims.
- Separate worker deployment contract (in-process BackgroundTasks vs dedicated worker).
- Backup/restore/retention/runbook for CKB snapshots/manifests/CURRENT pointer.
- RPO/RTO commitments and ops SLO.

### Blocked by other owners (not API-local)
- D-004..D-010: final schema semantics (assertion taxonomy, merge thresholds, truth/review workflow, contradiction/supersession semantics, missing-evidence wording, human review/approval).
- D-012: benchmark credibility claims/gold adjudication.
- P0-A..P0-D/P0-G implementation evidence in code/tests.

### Can be implemented internally now (design-compatible, low-risk)
- `docs/design/CKB_API_CONTRACT.md` (this document).
- Config schema draft for flags/defaults (code change later, separate task).
- Isolated router skeleton **not mounted by default**, with deny-by-default guards and 404 when disabled.
- Pydantic request/response schemas for CKB only.
- Case-scoped status/build-status read models over existing JobRecord/proposed CKB tables (additive).
- Internal benchmark CLI/scripts that use local fixtures and published snapshot IDs, no cloud, no PII logs.
- Tests for: router not mounted when OFF; 404/409 when disabled/mode-forbidden; RBAC; case access denial; idempotency; no staging access; no raw query/doc text in audit logs.

### Must not be implemented now
- Any production DraftService/RAG/preflight/prompt/evaluator wiring.
- Any default-on flag.
- Any `ACTIVE` mode.
- Any endpoint without case-scope authz.
- Any auto-truth/auto-merge/auto-publish behavior.

## 10. Risks

| Risk | Impact | Mitigation |
|---|---|---|
| Auth/case-isolation drift (D-011) | Data leak across cases | Deny-by-default; centralized case-access guard; 404/403 policy decided before enablement; no shared/LAN. |
| Status mismatch with existing jobs | Broken polling/UI/recovery assumptions | Separate CKB status enum + dedicated endpoint; additive legacy mapping only. |
| Feature flag accidentally enabled | Unreviewed surface exposed | Default OFF; router not mounted; config validator rejects `ACTIVE`; runtime guard. |
| Query reads staging/mutable rows | Non-reproducible/unsafe answers | Published-snapshot-only contract; explicit snapshot/version selection; no staging IDs. |
| Shadow adapter leaks into production | Product/legal risk | `source=ckb_shadow`, `production_eligible=false`, no DraftService wiring, benchmark-only path. |
| PII leakage in logs/audit | Compliance/privacy incident | Metadata-only audit; hash/length for query; no text/quotes in logs; bounded excerpts in responses only by policy. |
| Heavy build on 8 GB CPU | Timeouts/resource exhaustion | Async job, rate limit, concurrency budget, max docs/chars, progress/stage. |
| Non-atomic publish/read | Corrupt or mixed snapshot | P0-D manifest/checksum/CURRENT rules; API returns only published snapshot. |

## 11. UNKNOWN / blockers

- Отдельный `spec §11/§12` не найден в репозитории; нужно подтвердить внешний источник нумерации.
- D-011: финальная модель case access (owner_id/student_code/role) и поведение в local/off mode.
- D-013: deploy topology (in-process vs worker), backup/retention/RPO-RTO.
- Нужен ли `CANCELLED` в GATE 2 и есть ли безопасная отмена фоновой задачи.
- Точное имя endpoint для evidencepack candidate (`/evidencepack/candidate` vs `/evidence-pack/candidate`) — выбрать одно при реализации (предложение: kebab-case `/evidencepack/candidate` не использовать; лучше `/evidence-pack/candidate` или `/evidencepack-candidate` по API style guide проекта; NEEDS OWNER).
- Нужен ли `GET /knowledge/builds` (list) в GATE 2 или достаточно latest status + by-id.
- Политика 404 vs 403 при отсутствии доступа к чужому case.
- Формат совместимого legacy view в `/api/jobs/{job_id}` для CKB (если вообще нужен).

## 12. Gate impact

- **GATE 2 (design):** contract can be accepted as design artifact if P0 constraints are preserved (default OFF, case-scoped, read-only published query, no staging, no production substitution, no auto-truth/merge/publish).
- **Before implementation:** confirm D-011 scope for non-dev; confirm config names with owner of `config.py`; confirm status mapping with existing job/recovery semantics.
- **Before shared/LAN / shadow operation:** D-011 and D-013 must be resolved; D-014 remains hard block until case isolation/auth hardening is proven.
- **Before production-like claims:** P0-A..P0-G evidence required; D-012 for benchmark credibility; no ACTIVE mode.

## 13. Handoff

- Deliverable: `docs/design/CKB_API_CONTRACT.md`.
- This is a contract proposal only. No code, routers, configs, migrations, or runtime behavior changed.
- Recommended next owner split (per architecture §8): coordinator for shared config/main wiring; subagent 9 for router/query/preview surface; subagent 10 for shadow adapter; subagent 7/8 for storage/pipeline prerequisites; subagent 12 for security/ops gates.
