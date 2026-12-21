# CASE KNOWLEDGE WIKI — Архитектура (GATE 2, design-only)

Дата: 2026-12-06  
Статус: **DRAFT for GATE 2 review (amended after independent review, P0-A..P0-G incorporated)** — код/миграции/конфиги/данные не менялись.  
Основание: внешний spec `COURTDRAFT_CASE_KNOWLEDGE_WIKI_OPENCODE_SPEC.md`; `docs/audit/CKB_AUDIT_SYNTHESIS.md`; `docs/audit/CKB_BASELINE.md`; `docs/audit/CKB_WORKPLAN.md`; 20 CKB-аудитов; independent review `docs/architecture/CKB_ARCHITECTURE_REVIEW.md` (CONDITIONAL PASS, P0-A..P0-G, G-001..G-005).

## 0. Легенда и ограничения

- **CONFIRMED** — подтверждено кодом/аудитом с `path:line` или `path:function`.
- **HYPOTHESIS** — проектное решение (design), не реализовано и не подтверждено runtime.
- **UNKNOWN** — нет доказательства в read-only аудите; требует проверки/решения владельца.
- **NEW (proposed)** — компонент/таблица/модуль не существует сейчас; создавать только после GATE 2 и owner decisions.
- Жёсткие ограничения: local-only; no cloud LLM/embedding; DB — source of truth; Markdown — materialized read-only view; `CASE_KNOWLEDGE_WIKI_ENABLED=false` by default; режимы только `OFF|BUILD_ONLY|SHADOW|MANUAL_PREVIEW` (без `ACTIVE`); не заменять production RAG, Draft Orchestrator, prompts, preflight, evaluator, `DRAFT_STRUCTURED_OUTPUT_ENABLED`; shadow adapter возвращает candidate EvidencePack/context и не подменяет production; probabilistic event linking / auto-merge без утверждённой risk-owner policy запрещены.

## 1. Подтверждённый baseline (CONFIRMED)

| Область | Факт | Evidence |
|---|---|---|
| Feature flags / defaults | `auth_mode=off`, `llm_provider=mock`, `embedding_provider=mock`, `qdrant_mode=memory`, `draft_structured_output_enabled=false`, `case_ingest_enabled=false`; local-first defaults. | `backend/app/config.py:101`, `backend/app/config.py:118`, `backend/app/config.py:151-152`, `backend/app/config.py:319-327`, `backend/app/config.py:381`, `backend/app/config.py:405` |
| Router wiring | Роутеры подключаются в `create_app()`; feature-gated routers уже есть для HITL/orchestrator/criminal; CKB router отсутствует. | `backend/app/main.py:264-297` |
| EvidencePack (production) | Rule-based `EvidencePack` строится из `CaseDocument.text` (regex extraction + per-document quota), не retrieval-based. | `backend/app/agents/evidence_pack.py:118`, `backend/app/agents/evidence_pack.py:656` (`build_evidence_pack`); `backend/app/services/draft_service.py:78` (`DraftService.build_pack`) |
| Draft integration | Draft строит/сохраняет pack, применяет law context, dual-write trace best-effort, генерирует/верифицирует draft. | `backend/app/services/draft_service.py:78`, `109`, `177`, `257` |
| Retrieval | Dense Qdrant + in-memory BM25 + RRF + optional rerank; BM25 preload в singleton только для `legal_laws`; `/api/search` не принимает case/document filters. | `backend/app/rag/retrieval.py:233-399` (BM25/RRF), `backend/app/rag/shared.py:65` (`get_retriever`), `backend/app/api/routes/core.py:62` (`search`) |
| Section retrieval | Trace-aware BM25 over spans/facts + optional dense over `case_documents` filtered by case; есть sync BM25-only wrapper. | `backend/app/services/section_retrieval.py:113-176`, `233-435` (per `docs/audit/CKB_RETRIEVAL_EVIDENCEPACK_AUDIT.md`) |
| Provenance primitives | `DocumentChunk`/`DocumentPage`/`DocumentSpan`/`CaseEvidenceSpan` содержат page/char/quote/hash/anchor поля. | `backend/app/models/entities.py:328`, `943`, `968`, `998` |
| Chunk offsets (P0 risk) | Offsets вычисляются через `text.find` с cursor fallback (риск drift/approx). | `backend/app/ingestion/chunking.py:123-133`, `412-425`; подтверждено также `docs/audit/CKB_PROVENANCE_AUDIT.md` |
| Source span resolver | Есть deterministic locator `resolve_span()` (exact/normalized, reason/confidence/candidates); это не version/hash-aware provenance contract. | `backend/app/verification/source_span_resolver.py:138`, `223` |
| Case evidence ingestion | Additive manifest/job/lease/retry/step pipeline; dedup by `(case_id, source_hash)`; pages/spans/dual-write evidence spans. | `backend/app/services/case_evidence_ingestion.py:169-203`, `770-938`, `1035-1139`, `1337-1458` (per provenance/storage audits) |
| Trace/fact/event/dispute storage | ORM содержит trace spans/facts/links, event mentions/events/identity/merge logs, disputes/contradictions/position links. | `backend/app/models/entities.py:998`, `1035`, `1084`, `1286`, `1327`, `1403`, `1429`, `1553`, `1578`, `1610`, `1639`, `1671`, `1723` |
| Fact/event/dispute gaps | Fact dual-write best-effort; event builder/registry и dispute analyzer есть, но обязательный runtime draft path/полная wiring не подтверждены аудитом. | `backend/app/services/fact_service.py` (`save_registry`, per CKB_FACT_EVENT_CONFLICT_AUDIT), `backend/app/services/event_registry.py` (exists), `backend/app/services/event_builder.py` (exists), `backend/app/services/dispute_analyzer.py:479` (`analyze_disputes`) |
| Access control | `can_access_case()` не enforced в case routes/repo; auth default off; audit endpoint admin-only но не case-scoped. | `backend/app/auth/access.py:11`, `backend/app/api/routes/cases.py:271`, `298` (no access check), `backend/app/api/routes/audit.py:14-35` (per security audit) |
| Export risk | Generic `/api/documents/render` вызывает `export_docx` без export gate/case verification. | `backend/app/api/routes/core.py:86-113` (render path uses `export_docx`, no gate) |
| Document versions (P0 risk) | `DocumentVersionRegistry` in-memory (`_versions` dict), не DB SSOT. | `backend/app/services/document_versions.py:84`, `92`, `136-229` |
| Jobs/workers | Case evidence worker есть; CKB build/index worker отсутствует. | `backend/app/services/case_evidence_worker.py:1-225` (per ops/storage audits); CKB worker — no evidence found |
| Ops/backup | Нет backup/restore/runbook/log rotation/CURRENT pointer/checksum publish protocol. | `scripts/start.ps1:30-101`, `scripts/health.ps1:29-108`, `docs/operations/CKB_OPERATIONS_AUDIT.md` |

## 2. Архитектурное решение (GATE 2)

### 2.1 Source of truth / materialization

- **CONFIRMED constraint:** DB — источник истины; Markdown/Wiki — derived/materialized view; Markdown не authoritative store и не заменяет RAG (spec + `docs/audit/CKB_MARKDOWN_SEARCH_FEASIBILITY.md`, `docs/audit/CKB_AUDIT_SYNTHESIS.md`).
- **HYPOTHESIS:** CKB пишет структурированные записи в DB (version/canonical text, build manifest, assertions, events, entities, conflicts, questions, evidence links, publication records), затем materializer детерминированно рендерит Markdown snapshot из published DB snapshot.
- **HYPOTHESIS:** любой Markdown-файл содержит machine-readable anchors/ID ссылки на DB records (`case_id`, `wiki_version_id`, `page_kind`, record IDs, `source_span_ids`), но не является местом ручного редактирования истины.
- **HYPOTHESIS:** read/search по Markdown (если появится) работает только по published snapshot и помечается как derived view; citation resolution возвращается в DB/source spans.

### 2.2 Что переиспользуем (без изменения поведения)

| Existing component | Reuse in CKB | Constraint |
|---|---|---|
| `DocumentManifest/DocumentPage/DocumentSpan/CaseEvidenceSpan` (`backend/app/models/entities.py:867,943,968,998`) | Provenance/index substrate для CKB source spans и citation anchors. | Additive reads/adapters only; не ломать existing ingestion. |
| `case_evidence_ingestion` + `case_evidence_worker` (`backend/app/services/case_evidence_ingestion.py`, `backend/app/services/case_evidence_worker.py`) | Шаблон build job lifecycle (lease/retry/steps/heartbeat) или интеграция отдельным CKB job kind. | Не менять production path; CKB jobs отдельным флагом/очередью. |
| `source_span_resolver.resolve_span()` (`backend/app/verification/source_span_resolver.py:223`) | Локатор/валидатор candidate match внутри canonical text (primitive). | **P0-B:** недостаточен как verified anchor source; не использовать `text.find`/fuzzy fallback для publishable anchors. |
| `case_trace_context` / evidence links / fact-event models (`backend/app/models/entities.py:998-1760`) | Источник trace данных и migration bridge для initial adapters. | Учитывать dual-write/legacy drift; CKB contract должен быть явным; см. P0-C matrix. |
| `rag.store/retrieval` (`backend/app/rag/retrieval.py`, `backend/app/rag/store.py`, `backend/app/rag/shared.py:65`) | Остаются production RAG path; CKB использует параллельно только shadow/benchmark adapter. | Не менять default behavior `get_retriever()`/draft retrieval; no production replacement. |
| `drafting/evidence_context.py` + EvidencePack shape (`backend/app/agents/evidence_pack.py:118`) | Совместимый формат candidate evidence context. | CKB adapter не подменяет existing pack builder. |
| `export_gate.py` / audit chain patterns (`backend/app/services/export_gate.py`, audit routes/services) | Паттерны gate/audit для publication/preview/export. | Generic `/api/documents/render` (`backend/app/api/routes/core.py:86-113`) **запрещён** как CKB publish/export path (P0-E). |

### 2.3 Новые компоненты (NEW, proposed)

| Component | Responsibility | Запрещено |
|---|---|---|
| CKB Build Orchestrator | Планирует build для case, создаёт build run, управляет стадиями, пишет manifest/status. | Не вызывать draft generation, не менять RAG index. |
| Corpus Snapshot Reader | Читает immutable snapshot входных документов/версий/страниц/spans для case. | Не читать mutable rows без snapshot boundary. |
| CKB Version/Canonical Text Service | Создаёт/читает persisted `ckb_document_versions` и `ckb_canonical_texts`; fail-closed при отсутствии hash/page map. | Использовать in-memory `DocumentVersionRegistry` как SSOT. |
| CKB Extractor | Извлекает candidate assertions/entities/events/mentions/questions из source spans через local adapter. | Не писать в Markdown; не публиковать без verification. |
| Gap Resolver | Фиксирует missing evidence/conflicts/needs_review; планирует дозапрос только внутри case corpus. | Внешние источники/network fetch. |
| Source Verifier | Проверяет anchor в canonical text по offsets/hash; пересчитывает `quote_exact`. | Принимать model-generated quote как source; использовать `text.find`+cursor fallback как verified anchor. |
| Assertion/Event/Conflict Analyzer | Нормализует assertions, строит event mentions/candidates, конфликтные/темпоральные связи. | Probabilistic auto-merge без owner policy. |
| Deterministic Consolidator | Дедуп/merge только по deterministic exact-key + provenance-complete rules; unresolved -> review/question. | Удалять историю; silent overwrite; merge при конфликте anchors. |
| Wiki Materializer | Рендерит Markdown страницы из published DB snapshot и manifest. | Быть source of truth; raw HTML/JS/remote active content. |
| Publication Manager | staging -> validation -> checksum -> atomic CURRENT switch -> rollback metadata. | In-place overwrite published snapshot. |
| Read-only Query Service | Читает published snapshot/DB projection по `case_id` (+ version). | Side effects/build/write. |
| CKB EvidencePack Adapter (shadow) | Формирует **candidate** EvidencePack/context из CKB snapshot для benchmark/shadow. | Подмена `build_evidence_pack()`/`DraftService.build_pack()`/production draft path. |

## 2A. P0 amendments (review closure, mandatory before implementation)

### P0-A — Persisted provenance/version SSOT

- **NEW DB entities (HYPOTHESIS, required):** `ckb_document_versions` и `ckb_canonical_texts` (см. data contract §§3.0, 12). Они являются DB SSOT для version/canonical text.
- **Запрет:** in-memory `DocumentVersionRegistry` (`backend/app/services/document_versions.py:84,92,136-229`, CONFIRMED) **не используется** как SSOT для CKB. Допускается только одноразовый migration/read adapter для импорта legacy metadata, без записи обратно как authority.
- **Минимальные поля:** immutable `document_version_id`, `case_id`, `document_id`, `source_text_hash`, `canonical_text_hash`, `canonical_text_version`, `parser_version`, `ocr_version`, `normalization_version`, ordered `page_map_json`, `page_count`, `char_count`, `created_at`/`ingested_at`, `build_input_fingerprint`.
- **Инициализация/миграция (HYPOTHESIS):** для каждого existing `DocumentManifest`/`CaseDocument`/pages+spans создаётся CKB version row детерминированным job’ом: вычислить `source_text_hash` из исходного текста/артефакта; построить canonical text по P0-B; сохранить page map и hash; связать существующие spans/pages через mapping table.
- **Fail-closed:** отсутствие `source_text_hash`/`canonical_text_hash`/page map/версии нормализации => version row не `verified`; build/publish для зависимых anchors запрещён.

### P0-B — Exact offsets / fail-closed anchors

- **Детерминированный алгоритм (HYPOTHESIS):**
  1. Взять `DocumentPage` для `document_version_id`, отсортировать по `page_no ASC, id ASC`.
  2. Построить `canonical_text` как конкатенацию `page.text` с явным разделителем `\n\n[[CKB_PAGE_BREAK:{page_no}]]\n\n` (separator фиксирован версией normalizer).
  3. Для каждой страницы сохранить `page_start_offset`, `page_end_offset` в `page_map_json`.
  4. Любой span offset (`char_start/char_end`) вычисляется/валидируется **только** в этом `canonical_text`.
  5. `quote_exact` = `canonical_text[char_start:char_end]`; `quote_sha256` = SHA-256 от `quote_exact` в UTF-8.
- **Запрет:** `text.find` + cursor fallback (`backend/app/ingestion/chunking.py:123-133,412-425`, CONFIRMED risk) **запрещён** как источник verified/publishable anchors. Может использоваться только как legacy diagnostic/import hint, результат помечается `unverified` и не публикуется.
- **Fail-closed:** ambiguous match, fuzzy-only match, missing page map, offset out of bounds, separator/version mismatch, quote/hash mismatch => `validation_status=unverified|ambiguous|invalid|stale` (не `verified`).
- **Verifier:** пересчитывает `quote_exact` из canonical text по offsets, сравнивает с stored `quote_exact` и `quote_sha256`; при mismatch статус не повышается.

### P0-C — Bridge / anti-duplication matrix (one source of truth)

| Existing entity | CKB role | Source of truth | Sync rule |
|---|---|---|---|
| `DocumentSpan` (`backend/app/models/entities.py:968`) | adapter-read / legacy input | Existing `DocumentSpan` remains source for legacy chunk spans; CKB canonical anchor truth = `ckb_source_spans`. | Read-only import/projection into `ckb_source_spans`; no dual truth. |
| `CaseEvidenceSpan` (`backend/app/models/entities.py:998`) | adapter-read / bridge | CKB `ckb_source_spans` is SSOT for publishable CKB anchors; `CaseEvidenceSpan` remains legacy trace evidence. | One-way projection/import by ID mapping; CKB never silently overwrites legacy row. |
| `CaseFact` (`backend/app/models/entities.py:1035`) | adapter-read only | CKB `ckb_assertions` is SSOT for CKB assertions. | No dual-write. Optional read adapter for migration/benchmark comparison. |
| `CaseFactEvidenceLink` (`backend/app/models/entities.py:1084`) | adapter-read only | CKB `ckb_assertion_evidence_links`. | No dual-write; import creates new link rows mapped by IDs. |
| `CaseEvent` (`backend/app/models/entities.py:1286`) | bridge candidate | CKB `ckb_events` SSOT for CKB publication; legacy `CaseEvent` may be referenced by mapping. | Explicit mapping table/field; no silent bidirectional sync. |
| `CaseEventMention` (`backend/app/models/entities.py:1327`) | bridge candidate | CKB `ckb_event_mentions` SSOT for CKB publication. | Explicit mapping; import preserves original mention IDs. |
| `CaseDispute` (`backend/app/models/entities.py:1553`) | adapter-read / context only | Existing dispute table remains SSOT for dispute workflow; CKB may reference but not duplicate truth. | Read-only reference; no CKB duplicate dispute row. |
| `CaseContradiction` (`backend/app/models/entities.py:1671`) | bridge candidate | CKB `ckb_contradictions` SSOT for CKB publication. | Explicit mapping/import; no dual-write. |
| `CasePartyPosition` (referenced by audits; not a confirmed CKB table target) | adapter-read only / forbidden duplicate | Existing party-position source remains SSOT outside CKB until owner decision. | No CKB duplicate table in GATE 2; use references/projections only. |

**Правило:** одна сущность = один SSOT. Любой bridge — явный mapping (`legacy_table`, `legacy_id`, `ckb_id`, `mapping_version`, `imported_at`) и read-only projection или controlled one-way import.

### P0-D — Publication atomicity

**Точный порядок (HYPOTHESIS, required):**
1. Создать staging snapshot dir `.../<case_id>/.staging/<wiki_build_id>/` и staged DB rows (`status=staged`).
2. Материализовать Markdown/manifest во staging dir; записать файлы; выполнить `fsync` файлов и каталога.
3. Валидировать staged DB+files (P0-B/P0-G/checksums/case scope).
4. Открыть DB transaction: проверить lock/idempotency key; убедиться, что CURRENT не изменился конфликтно; записать `ckb_wiki_versions` (`validated`/`publish_pending`) и publication attempt.
5. Атомарно переименовать `CURRENT.tmp` -> `CURRENT` (same filesystem/volume). Если rename не поддерживается атомарно в среде — fail build (no publish).
6. Выполнить read-back verify (`CURRENT` -> manifest -> checksums -> DB version).
7. Зафиксировать DB transaction: версия `published`, previous `superseded`, `is_current` переключён.
8. После commit — audit event (IDs/status/hashes only).

**Сбой/поведение:**
- Сбой до шага 5: rollback DB tx, оставить staging как `failed/partial`, CURRENT не трогать.
- Сбой после DB commit невозможен в этой модели; DB commit идёт после rename+read-back verify. Если verify после rename (шаг 6) провалился до commit: откатить `CURRENT` на previous, rollback DB tx, пометить build `failed`.
- Сбой после commit: no-op reconciliation; published version уже консистентна.

**Reconciliation при старте (HYPOTHESIS):** сравнить DB current version и FS `CURRENT`; если mismatch — mark incident, freeze publishing, prefer last DB-committed published version and require manual/automated repair; never serve ambiguous CURRENT.

**Уникальность одного CURRENT на case:** partial unique index/constraint на `ckb_wiki_versions(case_id) WHERE is_current=true AND publication_status='published'` (или эквивалент для SQLite) + advisory lock/idempotency key `publish:{case_id}`. Параллельный publish запрещён.

### P0-E — Case isolation / authz

- Обязательный `case_id` scope для всех CKB endpoints/CLI/jobs/query/materializer/read models.
- Authz guard на всех CKB путях: deny-by-default в shared/LAN; reuse/extend `can_access_case` policy (`backend/app/auth/access.py:11` exists but currently not enforced in case routes — CONFIRMED risk).
- Generic `/api/documents/render` (`backend/app/api/routes/core.py:86-113`, CONFIRMED ungated) запрещён для CKB publish/export/preview; CKB использует отдельный case-scoped gated path.
- Audit logs: только IDs/status/hashes/counts/timestamps/correlation IDs; без PII и без raw document text.

### P0-F — Flag gate

- `CASE_KNOWLEDGE_WIKI_ENABLED=false` by default.
- Router not mounted when OFF (`main.py` conditional wiring pattern exists, CONFIRMED at `backend/app/main.py:276-297`).
- Runtime guard fail-closed when OFF (service/job/query refuse operation).
- No `ACTIVE` mode.
- No wiring in `DraftService`/RAG/orchestrator/preflight/evaluator/`DRAFT_STRUCTURED_OUTPUT_ENABLED`.

### P0-G — Conservative defaults

- `truth_status=UNDETERMINED` only for automatic pipeline; no auto-approval/promotion to truth.
- `review_status` не повышается автоматически.
- Event merge only deterministic exact-key + provenance-complete; иначе candidate/REVIEW.
- Conflicts not auto-resolved; unresolved/different-context conflicts block dependent publication.
- Unresolved questions block publication of dependent records.

## 3. Компоненты и интерфейсы (HYPOTHESIS)

### 3.1 Build pipeline (internal write path)

```text
Case corpus (DB/source spans)
  -> Corpus Snapshot Reader
  -> Version/Canonical Text Service (P0-A/P0-B)
  -> Extractor (local, structured JSON contract)
  -> Gap Resolver
  -> Source Verifier (offset+hash recompute, fail-closed)
  -> Assertion/Event/Conflict Analyzer
  -> Deterministic Consolidator (P0-G)
  -> DB staging records + build manifest
  -> Wiki Materializer (from staged DB snapshot)
  -> Publication Manager (P0-D atomic publish)
  -> Published snapshot (DB pointer + immutable Markdown snapshot)
```

Интерфейсные контракты (design-level, NEW):

- `CorpusSnapshotReader.read(case_id, as_of_build_id=None) -> CaseCorpusSnapshot` (read-only DB).
- `VersionCanonicalTextService.ensure(case_id, document_ids) -> VersionedCorpus` (DB SSOT; fail-closed).
- `CkbExtractor.extract(snapshot, policy) -> list[ExtractedRecord]` (local adapter; structured schema only).
- `GapResolver.resolve(snapshot, extracted) -> GapResolutionResult` (no external fetch).
- `SourceVerifier.verify(snapshot, records) -> VerificationResult` (anchor must resolve by offsets/hash in canonical text).
- `AssertionEventConflictAnalyzer.analyze(records) -> AnalysisResult` (assertions/events/entities/conflicts/questions).
- `DeterministicConsolidator.consolidate(case_id, build_id, analysis) -> ConsolidationResult` (append-only, no silent overwrite).
- `WikiMaterializer.render(published_snapshot) -> RenderedArtifactSet` (deterministic bytes/order).
- `PublicationManager.publish(build_id) -> PublicationResult` (atomic pointer switch + reconciliation metadata).

### 3.2 Query path (read-only)

```text
GET/POST CKB query (case-scoped, authz)
  -> Read-only Query Service
  -> Published manifest/pointer (CURRENT or explicit version)
  -> DB projection + optional derived search index
  -> Response: case_id, wiki_version_id, record_ids, source_span_ids, verification/review statuses
```

Правила:
- **P0-E:** case isolation + authz + deny-by-default in shared/LAN.
- **HYPOTHESIS:** query принимает `case_id` и optional `wiki_version_id`; default = CURRENT published version.
- **HYPOTHESIS:** никакого fallback на staging/mutable rows; no side effects.

### 3.3 Shadow EvidencePack adapter (no production replacement)

```text
Production: DraftService.build_pack() -> build_evidence_pack() -> DraftService.generate()/verify
Shadow:     published CKB snapshot -> EvidencePackShadowAdapter -> candidate EvidencePack/context -> benchmark/eval artifact
```

- **CONFIRMED:** production builder — `build_evidence_pack()` (`backend/app/agents/evidence_pack.py:656`) вызывается `DraftService.build_pack()` (`backend/app/services/draft_service.py:78`).
- **HYPOTHESIS:** adapter возвращает совместимый candidate shape (`EvidencePack`/context) с provenance `source="ckb_shadow"`, но не подключается к `DraftService.generate()` (`backend/app/services/draft_service.py:257`) по умолчанию.
- **HYPOTHESIS:** подключение только отдельным benchmark/shadow harness или новым mode/flag после GATE 2; default OFF.

## 4. Транзакционная публикация snapshot (P0-D)

Публикация — единственный путь появления CURRENT (подробно в §2A P0-D). Краткий контракт:
- staging files + fsync;
- DB tx с lock/idempotency key;
- `CURRENT.tmp` -> atomic rename;
- read-back verify;
- DB commit;
- rollback/reconciliation rules fixed.

**UNKNOWN:** точный FS layout под Windows/Linux, права, retention/quarantine policy, нужен ли отдельный lockfile.

## 5. Read-only enforcement и case isolation (P0-E)

### 5.1 Подтверждённые риски

- **CONFIRMED:** case routes не проверяют owner/tenant через `can_access_case`; repo list/get не scoped by owner (`backend/app/api/routes/cases.py:271-470`, `backend/app/db/repositories.py:53-117` per security audit; `backend/app/auth/access.py:11` defines unused guard).
- **CONFIRMED:** audit route admin-only, но не case-scoped (`docs/security/CKB_SECURITY_AUDIT.md`, `backend/app/api/routes/audit.py:14-35`).
- **CONFIRMED:** generic document render route не gated by export gate/case verification (`backend/app/api/routes/core.py:86-113`).
- **CONFIRMED:** auth off by default (`backend/app/config.py:118`).

### 5.2 CKB enforcement (mandatory)

- Все CKB endpoints/CLI/service calls принимают `case_id` и проверяют access до чтения/записи.
- Все DB queries в CKB-path include `case_id` filter; link tables проверяют same-case invariant.
- Query service использует только published snapshot + read-only DB transaction.
- Materializer/publisher пишет только в `data/ckb/<case_id>/.staging` и `.../snapshots`; consumer не имеет write path.
- Audit logs — только IDs/status/counts/hashes/timestamps/correlation IDs; без document text/PII.
- `AUTH_MODE=off` остаётся dev-only риск; CKB в shared/LAN без auth/case-isolation hardening считается **BLOCKED**.

## 6. Режимы CKB (flags/modes, P0-F)

- **CONFIRMED existing pattern:** feature flags в `Settings` и conditional router wiring (`backend/app/config.py`, `backend/app/main.py:276-297`).
- **NEW (proposed) config:**
  - `case_knowledge_wiki_enabled: bool = false` (default OFF, mandatory).
  - `case_knowledge_wiki_mode: Literal["off","build_only","shadow","manual_preview"] = "off"`.
- **Mode semantics (HYPOTHESIS):**
  - `OFF`: no CKB routes/jobs/writes (router not mounted, runtime fail-closed).
  - `BUILD_ONLY`: build+validate+store DB artifacts; no publish pointer, no query exposure.
  - `SHADOW`: publish immutable snapshot allowed for shadow read-only query/benchmark only; no production draft wiring.
  - `MANUAL_PREVIEW`: read-only preview endpoint/UI for human review; still no production draft replacement.
  - `ACTIVE`: **запрещено в этом ТЗ** (не включать).

## 7. Benchmark A/B/C (без изменения evaluator)

- **CONFIRMED constraint:** evaluator/gold set не менять под CKB; existing evaluation v6/v7/v15 не ломать (`docs/evaluation/CKB_EVALUATION_AUDIT.md`, `docs/evaluation/CKB_BENCHMARK_HARNESS_AUDIT.md`).
- **HYPOTHESIS design:**
  - **A (baseline):** existing RAG/current EvidencePack path (`backend/app/services/draft_service.py:78` -> `backend/app/agents/evidence_pack.py:656` + existing retrieval).
  - **B (CKB-only shadow):** CKB shadow adapter читает published CKB snapshot и формирует candidate EvidencePack/context.
  - **C (RAG+CKB shadow):** sidecar/benchmark merge candidates A+B (детерминированный merge/RRF) в benchmark harness; production не меняется.
- Метрики фиксировать по spec: coverage, source-span accuracy, assertion accuracy, event recall/precision, conflict detection, supersession correctness, gap detection, citation validity, query grounding, wiki consistency, latency.
- Каждый benchmark-run сохраняет manifest: case_id, wiki_version_id, input hashes, mode, adapter version, timestamps (metadata only, no PII).

## 8. Границы файлов/каталогов и владение (SUBAGENT 7–12, no-overlap)

| Subagent | Allowed ownership (future) | Must not touch |
|---|---|---|
| 7. DB/Storage | `backend/app/models/ckb_*.py` (new) или isolated package; `backend/app/db/ckb_*`; new Alembic revision(s) for CKB tables only; DB-focused tests. | `api/routes/*`, `rag/*`, `drafting/*`, `services/draft_service.py`, existing migration history edits. |
| 8. Pipeline/Extraction | `backend/app/services/ckb/` (build/extract/gap/verify/analyze/consolidate), isolated runner/harness glue; pipeline tests. | ORM schema files (except import/use), router wiring, evaluator/gold datasets. |
| 9. Wiki Materializer/Query | `backend/app/services/ckb/wiki_materializer.py`, `publisher.py`, `query_service.py`, new flag-gated router `backend/app/api/routes/case_knowledge.py`; render/query tests. | production draft/rag modules, existing case route behavior, DB schema. |
| 10. EvidencePack Shadow Adapter | `backend/app/services/ckb/evidencepack_adapter.py`, benchmark/shadow scripts under one agreed location (`backend/scripts/ckb_*` or `scripts/ckb_*`), adapter tests. | `agents/evidence_pack.py`, `services/draft_service.py`, orchestrator, prompts. |
| 11. Tests/Benchmark | `backend/tests/test_ckb_*`, `backend/tests/fixtures/ckb_*`, `docs/evaluation/CKB_*` run reports, benchmark harness scripts. | production logic, gold source-of-truth, evaluator formulas. |
| 12. Security/Ops/Runbook | `docs/operations/CKB_*`, `docs/security/CKB_*` addenda, deploy/runbook scripts only for CKB worker/backup if approved. | unrelated app runtime logic, data migrations. |

Coordination rules (HYPOTHESIS): one owner per file; shared contract = this architecture doc + `docs/architecture/CASE_KNOWLEDGE_DATA_CONTRACT.md`; interface changes only via spec update before code. `config.py`/`main.py` wiring changes are coordinator-only shared files.

## 9. Риски и ограничения из аудитов

- **Provenance/offsets (HIGH, CONFIRMED):** chunk offsets use `text.find` + cursor fallback; page offsets/quote truncation drift risk; no canonical text/version/hash end-to-end contract. (`backend/app/ingestion/chunking.py:123-133,412-425`; `docs/audit/CKB_PROVENANCE_AUDIT.md`). Mitigation: P0-A/P0-B.
- **Case isolation/auth (HIGH, CONFIRMED):** case routes lack owner/tenant enforcement; `can_access_case` unused; auth off by default; audit not case-scoped. (`backend/app/config.py:118`; `backend/app/auth/access.py:11`; `backend/app/api/routes/cases.py:271,298`; `docs/security/CKB_SECURITY_AUDIT.md`). Mitigation: P0-E.
- **Injection (HIGH, CONFIRMED):** ingestion warning-only; renderers must not allow raw HTML/JS/active links; prompt/query must keep data-only boundary. (`docs/security/CKB_PROMPT_INJECTION_TEST_PLAN.md`, `docs/security/CKB_SECURITY_AUDIT.md`).
- **Backup/rollback (HIGH, CONFIRMED):** no backup/restore/runbook/CURRENT pointer/checksum publish protocol. (`docs/operations/CKB_OPERATIONS_AUDIT.md`). Mitigation: P0-D + P1 ops.
- **No CKB gold/eval (HIGH, CONFIRMED):** no CKB gold set/splits/adjudication/A-B-C runner; existing eval not proof. (`docs/evaluation/CKB_EVALUATION_AUDIT.md`, `docs/evaluation/CKB_BENCHMARK_HARNESS_AUDIT.md`).
- **Performance (MEDIUM, CONFIRMED/HYPOTHESIS):** 8GB CPU budget unknown for CKB; no per-run latency/token/call ledger; small local defaults. (`backend/app/config.py:159-176,372-379,400-415` per perf audit; `docs/audit/CKB_PERFORMANCE_BUDGET_AUDIT.md`).
- **Storage/concurrency (MEDIUM, CONFIRMED):** replace-for-case patterns; no DB uniqueness for active CKB build; SQLite/Postgres differences. (`docs/audit/CKB_STORAGE_AUDIT.md`). Mitigation: P0-D unique CURRENT.

## 10. Решения владельца / risk owner (DECIDED / NEEDS_OWNER / BLOCKED)

| ID | Решение | Status | Owner | GATE 2 impact | Phase impact |
|---|---|---|---|---|---|
| D-001 | DB source of truth; Markdown derived/materialized; no production RAG replacement. | DECIDED | Product/Tech | Blocks implementation if violated. | All phases. |
| D-002 | `CASE_KNOWLEDGE_WIKI_ENABLED=false` default; modes only `OFF/BUILD_ONLY/SHADOW/MANUAL_PREVIEW`; `ACTIVE` запрещён. | DECIDED | Product/Tech | Blocks implementation if violated. | All phases. |
| D-003 | Probabilistic event linking / auto-merge beyond deterministic policy запрещены. | DECIDED | Product/Legal risk | Blocks implementation if violated. | All phases. |
| D-004 | Canonical model: assertion vs fact mention vs party position vs court finding vs model inference. | NEEDS_OWNER | Product + Legal risk + Tech | Does not block GATE 2 design; **blocks schema finalization before SUBAGENT 7/8**. | BUILD_ONLY / Phase C. |
| D-005 | Event identity keys, anchor completeness, auto-merge/review thresholds. | NEEDS_OWNER | Legal risk + Tech | Does not block GATE 2; **blocks event merge beyond deterministic exact-key**. | BUILD_ONLY / Phase C. |
| D-006 | Confidence is not truth; truth/review status taxonomy. | NEEDS_OWNER | Product + Legal risk | Does not block GATE 2; conservative default applies (`UNDETERMINED`, no auto-approval). | Phase C / human review. |
| D-007 | Contradiction context alignment matrix and publication threshold. | NEEDS_OWNER | Legal risk + Domain | Does not block GATE 2; conservative default applies (no auto-resolve). | BUILD_ONLY / Phase C. |
| D-008 | Supersession/false/correction model; valid_time/recorded_at/document_date/ingested_at semantics. | NEEDS_OWNER | Product + Legal risk + Data | Does not block GATE 2; append-only conservative default applies. | BUILD_ONLY / Phase C. |
| D-009 | Missing-evidence wording / volume-of-search disclosure. | NEEDS_OWNER | Legal/compliance + UX | Does not block GATE 2/BUILD_ONLY internals. | MANUAL_PREVIEW / user-visible. |
| D-010 | Human review workflow, roles, audit obligations. | NEEDS_OWNER | Product + Compliance | Does not block GATE 2; blocks any auto-approval/review promotion. | Phase C / review UI. |
| D-011 | Case access model for local mode (owner_id/student_code/role) and CKB endpoint scope. | NEEDS_OWNER | Product + Security | **Blocks shared/LAN and any non-dev CKB exposure; blocks endpoint implementation without deny-by-default scope.** | Before SHADOW/MANUAL_PREVIEW. |
| D-012 | Gold set/adjudication owner and labeling protocol. | NEEDS_OWNER | Evaluation owner + Legal/domain | Does not block GATE 2; **blocks benchmark credibility claims**. | Before A/B/C claims. |
| D-013 | CKB deploy topology (in-process vs separate worker) and backup/retention/RPO-RTO. | NEEDS_OWNER | Ops | Does not block design; **blocks production-like shadow operation**. | Before shadow operation. |
| D-014 | Enable CKB in shared/LAN before case isolation/auth hardening. | BLOCKED | Security | Hard block. | Any non-single-user exposure. |
| D-015 | Use Markdown/wiki as authoritative evidence source or auto-publish unresolved facts. | BLOCKED | Product/Legal | Hard block. | All phases. |

## 11. P0 closure matrix

| P0 | Gap | Amendment (this doc) | Evidence / как проверить | Status before impl |
|---|---|---|---|---|
| P0-A | G-001 no persisted version/canonical text SSOT | §2A P0-A; data contract §§3.0,12 | Проверка: в схеме есть `ckb_document_versions`/`ckb_canonical_texts` с hash/version/page map; миграция создаёт rows; отсутствие hash => fail. Code risk anchor: `backend/app/services/document_versions.py:84,92`. | MUST CLOSE |
| P0-B | G-002 `text.find`+cursor fallback / non-exact offsets | §2A P0-B; data contract §3 | Проверка: unit tests на canonical builder/page map/offset recompute; no verified anchor from fallback; ambiguous/missing page map => non-verified. Code risk anchor: `backend/app/ingestion/chunking.py:123-133,412-425`. | MUST CLOSE |
| P0-C | G-005 bridge/dual truth | §2A P0-C; data contract §12A | Проверка: migration/code review показывает один SSOT на сущность; mapping table используется; no dual-write. Anchors: `backend/app/models/entities.py:968,998,1035,1084,1286,1327,1553,1671`. | MUST CLOSE |
| P0-D | G-003/G-004 publish atomicity/CURRENT uniqueness | §2A P0-D, §4 | Проверка: integration test crash points (before rename, after rename before commit, after commit), DB unique current constraint, lock/idempotency, reconciliation. | MUST CLOSE |
| P0-E | case isolation/authz bypass | §2A P0-E, §5 | Проверка: CKB routes/jobs/query reject missing/foreign case access; no generic render path; audit has no PII. Anchors: `backend/app/auth/access.py:11`, `backend/app/api/routes/core.py:86-113`, `backend/app/api/routes/cases.py:271,298`. | MUST CLOSE |
| P0-F | flag gate/default OFF | §2A P0-F, §6 | Проверка: config default false; router absent when OFF; runtime guard fail-closed; no ACTIVE; no DraftService/RAG wiring. Anchors: `backend/app/config.py:118,151-152,381,405`, `backend/app/main.py:264-297`. | MUST CLOSE |
| P0-G | unsafe auto-truth/merge/publish | §2A P0-G; data contract §§4,5,7,9 | Проверка: tests enforce `truth_status=UNDETERMINED`, no auto-approval, exact-key merge only, conflicts unresolved, dependent questions block publish. | MUST CLOSE |

## 12. GATE 2 checklist (architecture)

| Check | PASS/FAIL | Notes |
|---|---|---|
| DB declared source of truth; Markdown declared derived/materialized. | PASS | §§2.1, 3.2, 5.2. |
| Existing modules/tables to reuse identified; new components separated. | PASS | §§1, 2.2, 2.3. |
| P0-A persisted version/canonical text SSOT defined (no in-memory registry SSOT). | PASS (design) | §2A P0-A; data contract §§3.0,12. |
| P0-B exact offsets/fail-closed anchor algorithm defined (no `text.find`+cursor fallback as verified source). | PASS (design) | §2A P0-B; data contract §3. |
| P0-C bridge/anti-duplication matrix defined (one SSOT per entity). | PASS (design) | §2A P0-C; data contract §12A. |
| P0-D publication atomicity/rollback/CURRENT uniqueness defined. | PASS (design) | §2A P0-D, §4. |
| P0-E case isolation/authz/audit/deny-by-default defined. | PASS (design) | §2A P0-E, §5. |
| P0-F flag gate/default OFF/no ACTIVE/no prod wiring defined. | PASS (design) | §2A P0-F, §6. |
| P0-G conservative defaults defined (no auto-truth/merge/resolve/publish). | PASS (design) | §2A P0-G; data contract §§4,5,7,9. |
| Modes/flags defined; default OFF; ACTIVE not enabled. | PASS | §6. |
| Shadow EvidencePack adapter defined as candidate/non-production. | PASS | §3.3. |
| A/B/C benchmark defined without evaluator changes. | PASS (design) | §7. |
| File/ownership boundaries for SUBAGENT 7–12 defined. | PASS | §8. |
| Risks from audits carried forward. | PASS | §9. |
| Owner/legal decisions listed with GATE/phase impact. | PASS | §10. |

### Условие реализации

**Реализация SUBAGENT 7–12 разрешается только после закрытия всех P0-A..P0-G в коде/тестах/миграциях/ревью.** До закрытия P0 допустимы только design-only amendments.

### Что нельзя реализовывать до утверждения GATE 2 / owner decisions

- Любой production wiring CKB в `DraftService`, RAG retriever, prompts, preflight, evaluator или `DRAFT_STRUCTURED_OUTPUT_ENABLED`.
- Любой режим `ACTIVE` или default-on флаг.
- Probabilistic event merge/linking, auto-truth promotion, auto-publication unresolved facts.
- Любой CKB endpoint без case-scope authz и audit policy.
- Перезапись published snapshots in-place; публикация без manifest/checksum/rollback pointer.
- Использование Markdown как source of truth или citation source вместо DB/source spans.
- Использование in-memory `DocumentVersionRegistry` или `text.find`+cursor fallback как verified provenance source.
