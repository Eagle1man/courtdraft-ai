# CASE KNOWLEDGE WIKI — Data Contract (GATE 2, design-only)

Дата: 2026-12-06  
Статус: **DRAFT for GATE 2 review (amended after independent review, P0-A..P0-G incorporated)** — код/миграции/конфиги/данные не менялись.  
Связанный документ: `docs/architecture/CASE_KNOWLEDGE_WIKI_ARCHITECTURE.md`.  
Review basis: `docs/architecture/CKB_ARCHITECTURE_REVIEW.md` (P0-A..P0-G, G-001..G-005).

## 0. Легенда и границы

- **CONFIRMED** — подтверждено текущим кодом/аудитом (`path:line` / `path:function`).
- **HYPOTHESIS** — проектный контракт; НЕ реализовано.
- **UNKNOWN** — требует owner/legal decision или дополнительной проверки.
- **NEW (proposed)** — сущность/поле/таблица отсутствует в текущей схеме.
- Контракт проектируется как additive и совместимый с ограничениями проекта: SQLite/PostgreSQL, no cloud, no production RAG/draft replacement.

## 1. Текущие данные, которые контракт должен учитывать (CONFIRMED)

| Existing entity/field area | Why it matters | Evidence |
|---|---|---|
| `DocumentManifest` / `DocumentIngestionJob` | lifecycle/lease/step metadata для ingestion; CKB build manifest должен быть отдельным, но совместимым по подходу. | `backend/app/models/entities.py:867`, `896` |
| `DocumentChunk` / `DocumentPage` / `DocumentSpan` | page/char/quote/hash/anchor provenance primitives. | `backend/app/models/entities.py:328`, `943`, `968` |
| `CaseEvidenceSpan` | case-bound evidence span, quote/page/anchor/locator_hash/confidence. | `backend/app/models/entities.py:998` |
| `CaseFact` / `CaseFactEvidenceLink` | fact/subject/predicate/object/time/confidence/evidence links + review fields. | `backend/app/models/entities.py:1035`, `1084` |
| `CaseEvent` / `CaseEventMention` / identity/merge logs | event/mention/confidence/review/identity decisions; existing merge logs already append-like. | `backend/app/models/entities.py:1286`, `1327`, `1403`, `1429` |
| `CaseDispute` / `CaseContradiction` + links | dispute/contradiction records with status/confidence/context links. | `backend/app/models/entities.py:1553`, `1639`, `1671`, `1723` |
| Chunk offsets (P0 risk) | `text.find` + cursor fallback; offset drift risk. | `backend/app/ingestion/chunking.py:123-133`, `412-425` |
| Source span resolver | deterministic resolve by normalized text; returns confidence/reason/candidates. | `backend/app/verification/source_span_resolver.py:138`, `223` |
| Document versions (P0 risk) | in-memory only, not SSOT. | `backend/app/services/document_versions.py:84`, `92` |
| Draft/EvidencePack integration | candidate adapter must be shape-compatible but not production-wired. | `backend/app/agents/evidence_pack.py:118`, `656`; `backend/app/services/draft_service.py:78`, `257` |

## 2. Общие правила контракта

### 2.1 Идентификаторы (stable IDs)

**HYPOTHESIS (NEW contract):** все CKB records используют стабильные строковые ID (UUID/ULID в строковом виде) и явные FK-поля.

| ID | Format | Scope / stability rule |
|---|---|---|
| `case_id` | existing UUID/string | Existing case identity. |
| `document_id` | existing UUID/string | Existing document identity. |
| `document_version_id` | stable version ID (NEW, DB SSOT) | Идентифицирует immutable version snapshot документа; **не** in-memory registry (`backend/app/services/document_versions.py:84,92`). |
| `canonical_text_version` | stable hash/version (NEW, DB SSOT) | Идентифицирует canonical normalized text; используется для offset validation. |
| `source_span_id` | UUID string (NEW/bridge) | Stable ID для CKB source span; bridge на legacy span возможен только через mapping (§12A). |
| `evidence_id` | UUID string | Generic evidence reference; maps to CKB source span / approved legacy mapping. |
| `assertion_id` | UUID string (NEW) | Stable assertion record ID; immutable primary key. |
| `event_id` | UUID string | Stable event identity; existing `CaseEvent.id` может быть bridge only via mapping. |
| `event_mention_id` | UUID string | Stable mention identity; existing `CaseEventMention.id` may bridge via mapping. |
| `entity_id` | UUID string (NEW) | Stable entity node ID within case. |
| `contradiction_id` | UUID string | Existing/new contradiction identity; bridge possible via mapping. |
| `question_id` | UUID string (NEW) | Unresolved question/gap ID. |
| `wiki_build_id` | UUID string (NEW) | One build attempt/run. |
| `wiki_version_id` | UUID string (NEW) | Published immutable wiki version/snapshot ID. |
| `run_id` | UUID string (NEW) | Execution/run record (build/extract/verify/publish/benchmark shadow). |

**HYPOTHESIS:** IDs are opaque; no semantic encoding. Relationships use IDs only, never text matching.

### 2.2 Case isolation and scoping (P0-E)

- **CONFIRMED risk:** case isolation не enforced в existing case routes (`backend/app/api/routes/cases.py:271,298`; `backend/app/auth/access.py:11`).
- **HYPOTHESIS (required):** every CKB record includes `case_id`; every read/write/query filters by `case_id`; cross-case links are validation errors (fail-closed). Authz guard is deny-by-default in shared/LAN.

### 2.3 Append-only history

- **CONFIRMED pattern:** event merge logs append (`backend/app/models/entities.py:1429`).
- **HYPOTHESIS:** CKB uses append-only history for assertions/events/conflicts/questions/publications:
  - no physical delete/overwrite of published historical rows;
  - corrections create new records with `supersedes_id` / `superseded_by_id` links;
  - current view is a deterministic projection over latest non-superseded, non-retracted published records.

### 2.4 SQLite/PostgreSQL compatibility

- **CONFIRMED project rule (AGENTS.md):** no JSONB, no native Enum, no SERIAL/BIGSERIAL dependency, use `DateTime(timezone=True)`.
- **HYPOTHESIS:** all new CKB tables use UUID/string PKs, `String` enums, JSON (not JSONB), timezone-aware timestamps, and batch-safe migrations (`render_as_batch` for SQLite). No DB-specific SQL functions required by contract.

## 3.0 Persisted version / canonical text SSOT (P0-A, NEW)

### 3.0.1 `ckb_document_versions` (NEW)

| Field | Type | Required | Notes |
|---|---|---|---|
| `document_version_id` | string UUID | yes | Immutable PK. |
| `case_id` | string UUID | yes | Scope. |
| `document_id` | string UUID | yes | Existing document. |
| `source_text_hash` | string SHA-256 | yes | Hash of source input text/blob used for this version. |
| `canonical_text_hash` | string SHA-256 | yes | Hash of canonical normalized text. |
| `canonical_text_version` | string | yes | Version key derived from canonical hash + normalizer version. |
| `parser_version` | string | yes | Parser/extractor version. |
| `ocr_version` | string/null | conditional | Required when OCR used. |
| `normalization_version` | string | yes | Canonicalization rules version. |
| `page_map_json` | JSON | yes | Ordered page map with `page_no`, `page_start_offset`, `page_end_offset`, separator metadata. |
| `page_count` | int | yes | Number of pages. |
| `char_count` | int | yes | Canonical text length. |
| `ingested_at` | timestamptz | yes | Ingestion time. |
| `created_at` | timestamptz | yes | Row creation. |
| `build_input_fingerprint` | string | yes | Deterministic fingerprint for snapshot selection. |
| `status` | enum string | yes | `draft|verified|invalid`. |

### 3.0.2 `ckb_canonical_texts` (NEW)

| Field | Type | Required | Notes |
|---|---|---|---|
| `canonical_text_id` | string UUID | yes | PK. |
| `case_id` | string UUID | yes | Scope. |
| `document_version_id` | string UUID | yes | FK to `ckb_document_versions`. |
| `canonical_text_version` | string | yes | Same key as version row. |
| `normalization_version` | string | yes | Must match version row. |
| `canonical_text` | text | yes | Canonical text used for offsets/quotes. |
| `canonical_text_hash` | string SHA-256 | yes | Must match version row and recomputed hash. |
| `page_map_json` | JSON | yes | Same ordered page map. |
| `created_at` | timestamptz | yes | Creation time. |

**Rules (P0-A):**
- In-memory `DocumentVersionRegistry` (`backend/app/services/document_versions.py:84,92`) is **forbidden** as CKB SSOT.
- Initialization/migration creates version rows from existing document/page/span data by deterministic job: compute source hash, build canonical text by P0-B, persist page map/hashes, map legacy spans.
- Missing hash/page map/normalization version => `status!=verified`; dependent anchors cannot be published.

## 3. SourceSpan contract (NEW, required)

### 3.1 Purpose

`SourceSpan` is the canonical evidence anchor for CKB assertions/events/conflicts/questions. It binds a quote to a case/document/version/text locator.

### 3.2 Fields (HYPOTHESIS)

| Field | Type | Required | Notes |
|---|---|---|---|
| `source_span_id` | string UUID | yes | Stable PK. |
| `case_id` | string UUID | yes | Case isolation boundary. |
| `document_id` | string UUID | yes | Existing document. |
| `document_version_id` | string UUID | yes | Immutable version snapshot. |
| `canonical_text_version` | string | yes | Hash/version id of canonical normalized text used for offsets. |
| `page_no` | int/null | conditional | Required when source is paged; null only for non-paged sources with explicit locator. |
| `paragraph_no` | int/null | no | Optional locator. |
| `char_start` | int/null | conditional | Start offset in canonical text. |
| `char_end` | int/null | conditional | End offset in canonical text; `end > start`. |
| `quote_exact` | text | yes | Exact quote as extracted from canonical source text. |
| `quote_normalized` | text | yes | Deterministic normalization used for matching. |
| `quote_sha256` | string | yes | Hash of exact quote/canonical slice for integrity checks. |
| `bbox_json` | JSON/null | no | Optional PDF bbox/page coordinates. |
| `locator_hash` | string/null | no | Bridge to existing evidence span locator hash (`CaseEvidenceSpan.locator_hash` exists). |
| `anchor_confidence` | float 0..1 | yes | Locator confidence (not truth confidence). |
| `validation_status` | enum string | yes | `unverified|verified|ambiguous|invalid|stale`. |
| `validator` | string | yes | e.g. `ckb_canonical_offset_verifier_v1`, `human_review`. |
| `validated_at` | timestamptz/null | no | Verification timestamp. |
| `source_kind` | enum string | yes | `document_page|chunk|ocr_page|manual_anchor|derived`. |
| `created_at/updated_at` | timestamptz | yes | Audit timestamps. |

### 3.3 Exact-quote / provenance rules (P0-A/P0-B)

- **CONFIRMED gap:** current offsets may drift (`backend/app/ingestion/chunking.py:123-133`, `412-425`) and quote may be truncated in evidence spans (see provenance audit P-009).
- **Deterministic canonicalization (HYPOTHESIS):**
  1. Load ordered `DocumentPage` rows by `page_no ASC, id ASC` for `document_version_id`.
  2. Build canonical text by joining page texts with explicit separator `\n\n[[CKB_PAGE_BREAK:{page_no}]]\n\n` (normalization-versioned).
  3. Persist `page_start_offset/page_end_offset` per page in `page_map_json`.
  4. Compute/validate span offsets only in canonical text.
  5. Recompute `quote_exact = canonical_text[char_start:char_end]`; `quote_sha256 = sha256(quote_exact_utf8)`.
- **Forbidden:** `text.find` + cursor fallback as source of verified/publishable anchors. Legacy `text.find` may be used only as diagnostic/import hint producing `unverified`.
- **Fail-closed:** ambiguous/fuzzy/missing page map/out-of-bounds/separator-version mismatch/quote mismatch/hash mismatch => `validation_status` is `unverified|ambiguous|invalid|stale` (never `verified`).
- **Verifier rule:** verifier recomputes quote from canonical text by offsets and compares to stored `quote_exact` and `quote_sha256`; no status promotion on mismatch.
- **Model quote rule:** LLM output may contain `quote_candidate` only as transient extraction field; it becomes `quote_exact` only after deterministic verification against canonical text/version.

## 4. Assertion contract (NEW)

### 4.1 Purpose

Assertion is a structured claim/statement record linked to evidence. It is not automatically a proven fact.

### 4.2 Fields (HYPOTHESIS)

| Field | Type | Required | Notes |
|---|---|---|---|
| `assertion_id` | string UUID | yes | PK. |
| `case_id` | string UUID | yes | Scope. |
| `subject` | text | yes | Who/what the assertion is about. |
| `subject_entity_id` | string/null | no | Link to Entity. |
| `predicate` | text | yes | Relation/action/state. |
| `object` | text/null | conditional | Object/value; null allowed for unary predicates with explicit `object_type`. |
| `object_entity_id` | string/null | no | Link to Entity. |
| `assertion_type` | enum string | yes | `PARTY_POSITION`, `DOCUMENT_STATEMENT`, `COURT_FINDING`, `MODEL_INFERENCE`, `HUMAN_REVIEWED` (required set). |
| `modality` | enum string | yes | `asserted|denied|alleged|requested|ordered|unknown`. |
| `polarity` | enum string | yes | `positive|negative|unknown`. |
| `source_evidence_ids` | JSON array of IDs | yes | Non-empty for publishable assertions. |
| `event_id` | string/null | no | Link to Event when applicable. |
| `time_scope_json` | JSON/null | no | Structured time scope (see §8). |
| `valid_time` | timestamptz/null | no | When asserted fact was valid in world. |
| `recorded_at` | timestamptz | yes | When system recorded assertion. |
| `verification_status` | enum string | yes | `unverified|verified|ambiguous|contradicted|rejected`. |
| `truth_status` | enum string | yes | **Automatic pipeline value: `UNDETERMINED` only.** No auto-promotion. |
| `review_status` | enum string | yes | `pending|accepted|rejected|needs_review|superseded`; no automatic promotion. |
| `confidence` | float 0..1/null | no | Extraction confidence, not truth. |
| `supersedes_assertion_id` | string/null | no | Previous assertion version. |
| `provenance_json` | JSON | yes | extractor/version/build/span locator refs. |
| `created_by` | string | yes | `system|human:<id>`. |

**P0-G rule:** publishable assertion requires verified source anchors, no unresolved blocking question, and conservative statuses (`truth_status=UNDETERMINED`).

## 5. Event / EventMention contract (NEW contract, bridges existing tables)

### 5.1 EventMention

| Field | Type | Required | Notes |
|---|---|---|---|
| `event_mention_id` | string UUID | yes | PK (bridge via mapping only). |
| `case_id` | string UUID | yes | Scope. |
| `event_id` | string/null | no | Linked event after deterministic resolution. |
| `assertion_id` | string/null | no | Source assertion/statement. |
| `source_span_id` | string UUID | yes | Anchor. |
| `action` | text | yes | Normalized action. |
| `actor` | text/null | no | Actor label/entity ref. |
| `object` | text/null | no | Object label/entity ref. |
| `location` | text/null | no | Location. |
| `time_expression_raw` | text/null | no | Original text. |
| `time_start` | timestamptz/null | no | Normalized interval start. |
| `time_end` | timestamptz/null | no | Normalized interval end. |
| `time_granularity` | enum string | no | `exact|day|month|year|range|unknown`. |
| `time_precision` | enum string | no | `explicit|inferred|unknown`. |
| `identity_key_json` | JSON | yes | Deterministic exact-key payload used for candidate grouping. |
| `extraction_confidence` | float 0..1 | yes | Model/rule confidence (not merge authority). |
| `review_status` | enum string | yes | `pending|accepted|rejected|needs_review`. |

### 5.2 Event

| Field | Type | Required | Notes |
|---|---|---|---|
| `event_id` | string UUID | yes | PK (bridge via mapping only). |
| `case_id` | string UUID | yes | Scope. |
| `event_type` | string/enum | yes | Controlled taxonomy (owner-defined; UNKNOWN full list). |
| `title` | text | yes | Human-readable summary. |
| `action` | text | yes | Canonical action. |
| `status` | enum string | yes | `candidate|confirmed|rejected|superseded`. |
| `time_start/time_end` | timestamptz/null | no | Canonical interval. |
| `time_granularity/time_precision` | enum string | no | As above. |
| `location` | text/null | no | Canonical location. |
| `main_participant_entity_ids` | JSON array | no | Entity IDs. |
| `source_mention_ids` | JSON array | yes | Mention provenance. |
| `source_evidence_ids` | JSON array | yes | Span provenance. |
| `merge_status` | enum string | yes | `not_merged|merged|split|needs_review`. |
| `supersedes_event_id` | string/null | no | Temporal/supersession link. |
| `created_at/recorded_at` | timestamptz | yes | Audit. |

### 5.3 Identity / merge rules (P0-G)

- **CONFIRMED baseline:** event identity uses 90/60 thresholds and creates deterministic auto-link only for high confidence; no auto-merge; merge logs exist (`backend/app/services/event_identity.py:17-27,243-375,480-520`; `backend/app/models/entities.py:1403,1429` per audits).
- **HYPOTHESIS (contract):** candidate grouping may use normalized action/actor/object/time/location keys, but merge into one canonical event requires deterministic exact-key policy **and** provenance-complete anchors.
- **HARD RULE:** no probabilistic auto-merge without approved risk-owner policy (DECIDED D-003). If keys/provenance incomplete or conflicting => `candidate`/`needs_review`, not merge.

## 6. Entity contract (NEW)

| Field | Type | Required | Notes |
|---|---|---|---|
| `entity_id` | string UUID | yes | PK. |
| `case_id` | string UUID | yes | Scope. |
| `entity_type` | enum string | yes | `person|org|court|document|role|location|other` (initial; owner may extend). |
| `canonical_name` | text | yes | Display/canonical label. |
| `normalized_name` | text | yes | Deterministic normalization key. |
| `aliases_json` | JSON array | no | Known aliases. |
| `attributes_json` | JSON object | no | Structured attrs (role, side, ids). |
| `source_evidence_ids` | JSON array | yes | Provenance. |
| `resolution_status` | enum string | yes | `candidate|resolved|ambiguous|rejected`. |
| `merged_into_entity_id` | string/null | no | Append-only resolution. |

**UNKNOWN:** canonical entity dedup rules across spelling variants; requires owner policy.

## 7. Contradiction contract (NEW contract, bridges existing)

| Field | Type | Required | Notes |
|---|---|---|---|
| `contradiction_id` | string UUID | yes | PK (bridge via mapping only). |
| `case_id` | string UUID | yes | Scope. |
| `left_assertion_id` | string/null | no | Preferred CKB link. |
| `right_assertion_id` | string/null | no | Preferred CKB link. |
| `left_source_evidence_id` | string/null | no | Required if assertion link absent. |
| `right_source_evidence_id` | string/null | no | Required if assertion link absent. |
| `contradiction_type` | enum string | yes | `date|amount|party_role|event_presence|wording|status|other`. |
| `context_alignment` | enum string | yes | `same_event|same_document_version|same_party_context|different_context|unknown`. |
| `severity` | enum string | yes | `low|medium|high|critical`. |
| `status` | enum string | yes | `open|reviewed|resolved|dismissed|superseded`. |
| `detection_method` | enum string | yes | `rule|llm_assisted|human`. |
| `evidence_json` | JSON | yes | Explanation + anchor IDs. |
| `review_note` | text/null | no | Human note. |
| `created_at/updated_at` | timestamptz | yes | Audit. |

**P0-G rule:** contradiction cannot be auto-resolved. Different-context/ambiguous records stay `open`/`reviewed(needs_review)` and block publication of dependent assertions/events.

## 8. Supersession / temporal model

### 8.1 Time fields

| Field | Meaning |
|---|---|
| `valid_time` / `time_start` / `time_end` | When event/assertion was true in real world (if known). |
| `recorded_at` | When system recorded the row. |
| `document_date` | Date stated by source document (if known). |
| `ingested_at` | When source/document was ingested into case corpus. |
| `effective_from` / `effective_to` | For legal norm/version context only where applicable; no guessing. |

**CONFIRMED anchor:** event mentions already carry `time_expression_raw/time_start/time_end/time_precision` (`backend/app/models/entities.py:1327+` per fact/event audit). **UNKNOWN:** document_date extraction is not fully standardized.

### 8.2 Supersession

- **HYPOTHESIS:** supersession is explicit and append-only:
  - `supersedes_*_id` points to prior record;
  - new record gets new ID;
  - old record marked `superseded` or linked in status history;
  - both remain queryable by version/history.
- **HYPOTHESIS:** correction of false extraction creates `review_status=rejected` or `superseded` + new assertion; no silent mutation of published truth.

## 9. Unresolved Question / Gap contract (NEW)

| Field | Type | Required | Notes |
|---|---|---|---|
| `question_id` | string UUID | yes | PK. |
| `case_id` | string UUID | yes | Scope. |
| `build_id` | string UUID | yes | Build/run that produced it. |
| `question_type` | enum string | yes | `missing_evidence|ambiguous_anchor|conflict_unresolved|identity_unresolved|date_missing|source_missing|normalization_needed`. |
| `status` | enum string | yes | `open|answered|deferred|closed`. |
| `priority` | enum string | yes | `low|medium|high|critical`. |
| `question_text` | text | yes | Human-readable gap. |
| `related_assertion_ids` | JSON array | no | IDs. |
| `related_event_ids` | JSON array | no | IDs. |
| `related_source_span_ids` | JSON array | no | IDs. |
| `blocking_reason` | text/null | no | Why cannot be auto-resolved. |
| `recommended_action` | text/null | no | Internal action (no external fetch). |
| `created_at/resolved_at` | timestamptz | yes/no | Audit. |

**P0-G rule:** unresolved question blocks publication of dependent assertions/events.

## 10. Wiki build / version manifest contract (NEW)

### 10.1 Build/run manifest

| Field | Type | Required | Notes |
|---|---|---|---|
| `wiki_build_id` | string UUID | yes | Build ID. |
| `case_id` | string UUID | yes | Scope. |
| `run_id` | string UUID | yes | Execution record. |
| `status` | enum string | yes | `queued|running|validating|published|failed|rolled_back|partial`. |
| `mode` | enum string | yes | `build_only|shadow|manual_preview`. |
| `started_at/finished_at` | timestamptz | yes/no | Timing. |
| `input_snapshot_hash` | string | yes | Hash over case/document/version/span inputs. |
| `document_manifest_ids` | JSON array | yes | Input manifests. |
| `document_version_ids` | JSON array | yes | Input versions. |
| `source_hashes_json` | JSON | yes | Per-document hashes. |
| `component_versions_json` | JSON | yes | extractor/verifier/consolidator/materializer/adapter versions. |
| `renderer_version` | string | yes | Deterministic renderer version. |
| `schema_version` | string | yes | CKB contract/schema version. |
| `counters_json` | JSON | yes | assertions/events/entities/conflicts/questions/pages counts. |
| `error_json` | JSON/null | no | Failure details (no PII). |

### 10.2 Published version manifest

| Field | Type | Required | Notes |
|---|---|---|---|
| `wiki_version_id` | string UUID | yes | Published snapshot ID. |
| `case_id` | string UUID | yes | Scope. |
| `wiki_build_id` | string UUID | yes | Source build. |
| `publication_status` | enum string | yes | `staged|validated|published|rolled_back|superseded`. |
| `is_current` | bool/string enum | yes | Only one current published per case. |
| `previous_version_id` | string/null | no | Rollback chain. |
| `published_at` | timestamptz/null | no | Publish time. |
| `snapshot_path` | string | yes | Immutable snapshot location (relative). |
| `current_pointer` | string | yes | Logical CURRENT pointer name/path. |
| `manifest_sha256` | string | yes | Manifest checksum. |
| `content_checksum_json` | JSON | yes | File/page checksums. |
| `page_index_json` | JSON | yes | Page IDs/titles/paths/hashes. |
| `input_snapshot_hash` | string | yes | Same as build input. |
| `builder_version` | string | yes | Build orchestrator version. |
| `compat_notes` | text/null | no | Migration/compat notes. |

**HYPOTHESIS:** DB publication row is authoritative; filesystem CURRENT pointer is a derived atomic pointer that must match DB current version.

### 10.3 Publication atomicity (P0-D)

Required order:
1. Stage snapshot files + write manifest; fsync files/dir.
2. DB tx: lock/idempotency key `publish:{case_id}`; validate no conflicting current publish; insert/update version rows as `publish_pending`.
3. Atomic rename `CURRENT.tmp -> CURRENT` on same volume.
4. Read-back verify CURRENT + checksums + DB row.
5. Commit DB tx: mark published, set previous superseded, enforce single current.
6. On failure before rename: rollback tx / mark failed.
7. On failure after rename but before commit: restore previous CURRENT, rollback tx, mark failed.
8. Reconcile on startup: DB committed current is authority; FS mismatch creates incident/freeze, never ambiguous serve.

**Uniqueness:** one current published version per case via partial unique index/constraint (`case_id` where `is_current=true` and `publication_status='published'`) or equivalent SQLite-safe mechanism + lock.

## 11. Exact-quote and source-integrity rules

1. **No model-generated quote as source.** LLM may propose structured extraction, but source anchor is valid only after deterministic match to canonical text.
2. **Quote must resolve to versioned text.** Resolver uses `document_version_id + canonical_text_version + offsets/page/bbox`; existing `resolve_span()` (`backend/app/verification/source_span_resolver.py:223`) is a primitive, not full contract.
3. **Ambiguity fails closed.** Multiple candidates / fuzzy-only / missing anchor => `ambiguous` or `invalid`, never `verified`.
4. **Citation carries IDs.** Any consumer-facing citation includes `case_id`, `wiki_version_id` (if from wiki), `document_id`, `source_span_id`, and locator fields.
5. **Markdown is not citation authority.** Markdown may display quotes/anchors but DB/source span remains authority.

## 12. Minimal CKB table set (NEW, proposed)

No such tables exist now (CONFIRMED by absence in `backend/app/models/entities.py` and CKB audits). Proposed additive tables:

- `ckb_document_versions` (P0-A SSOT)
- `ckb_canonical_texts` (P0-A SSOT)
- `ckb_build_runs` (run/build lifecycle)
- `ckb_wiki_versions` (published snapshot versions)
- `ckb_publication_pointers` or current marker on version row
- `ckb_source_spans` (or bridge table to existing evidence spans)
- `ckb_assertions`
- `ckb_assertion_evidence_links`
- `ckb_events`
- `ckb_event_mentions`
- `ckb_event_identity_decisions` / append-only merge log (bridge possible)
- `ckb_entities` / `ckb_entity_mentions`
- `ckb_contradictions`
- `ckb_questions`
- `ckb_wiki_pages` (optional DB index of materialized pages)
- `ckb_legacy_mappings` (P0-C bridge mapping)

All NEW tables must include `case_id` where case-scoped and follow §2.4 compatibility rules.

## 12A. Bridge / anti-duplication matrix (P0-C)

| Existing entity | CKB role | Source of truth | Mapping / sync rule |
|---|---|---|---|
| `DocumentSpan` (`backend/app/models/entities.py:968`) | adapter-read / legacy input | Legacy span SSOT remains `DocumentSpan`; publishable CKB anchor SSOT = `ckb_source_spans`. | One-way import/projection with mapping (`legacy_table='document_spans'`, legacy_id, ckb_source_span_id). No dual truth. |
| `CaseEvidenceSpan` (`backend/app/models/entities.py:998`) | adapter-read / bridge | CKB publishable anchor SSOT = `ckb_source_spans`; legacy trace evidence SSOT remains `CaseEvidenceSpan`. | One-way projection/import by ID mapping; CKB never silently overwrites legacy row. |
| `CaseFact` (`backend/app/models/entities.py:1035`) | adapter-read only | CKB SSOT = `ckb_assertions`. | No dual-write. Optional read adapter for comparison/migration only. |
| `CaseFactEvidenceLink` (`backend/app/models/entities.py:1084`) | adapter-read only | CKB SSOT = `ckb_assertion_evidence_links`. | No dual-write; import creates new mapped rows. |
| `CaseEvent` (`backend/app/models/entities.py:1286`) | bridge candidate | CKB SSOT for published CKB events = `ckb_events`. | Explicit mapping table/field; no silent bidirectional sync. |
| `CaseEventMention` (`backend/app/models/entities.py:1327`) | bridge candidate | CKB SSOT for published mentions = `ckb_event_mentions`. | Explicit mapping; preserve original mention IDs. |
| `CaseDispute` (`backend/app/models/entities.py:1553`) | adapter-read / context only | Existing `CaseDispute` remains SSOT. | Read-only reference; forbidden duplicate CKB dispute truth. |
| `CaseContradiction` (`backend/app/models/entities.py:1671`) | bridge candidate | CKB SSOT for published contradictions = `ckb_contradictions`. | Explicit mapping/import; no dual-write. |
| `CasePartyPosition` (audit-referenced, no confirmed CKB table target) | adapter-read only | Existing party-position source remains SSOT outside CKB. | Forbidden duplicate until owner decision; projection/reference only. |

## 13. Owner decisions (GATE/phase impact)

| ID | Status | GATE 2 impact | Phase impact | Conservative default now |
|---|---|---|---|---|
| D-001 | DECIDED | Must hold. | All | DB SSOT, Markdown derived. |
| D-002 | DECIDED | Must hold. | All | OFF default, no ACTIVE. |
| D-003 | DECIDED | Must hold. | All | No probabilistic auto-merge. |
| D-004 | NEEDS_OWNER | No design block; blocks final schema finalization. | BUILD_ONLY/Phase C | Use assertion contract with required types. |
| D-005 | NEEDS_OWNER | No design block; blocks merge beyond exact-key. | BUILD_ONLY/Phase C | Deterministic exact-key + provenance-complete only. |
| D-006 | NEEDS_OWNER | No design block. | Phase C | `truth_status=UNDETERMINED`, no auto-approval. |
| D-007 | NEEDS_OWNER | No design block. | BUILD_ONLY/Phase C | Conflicts not auto-resolved. |
| D-008 | NEEDS_OWNER | No design block. | BUILD_ONLY/Phase C | Append-only supersession. |
| D-009 | NEEDS_OWNER | No design block. | MANUAL_PREVIEW | No user-visible missing-evidence claims beyond safe template TBD. |
| D-010 | NEEDS_OWNER | No design block. | Phase C | No review promotion automation. |
| D-011 | NEEDS_OWNER | Blocks non-dev/shared exposure. | Before SHADOW/MANUAL_PREVIEW | Deny-by-default case-scope authz. |
| D-012 | NEEDS_OWNER | Blocks credibility claims. | Before A/B/C claims | No benchmark proof claims. |
| D-013 | NEEDS_OWNER | Blocks production-like shadow operation. | Before shadow ops | No prod-like deployment claim. |
| D-014 | BLOCKED | Hard block. | Non-single-user exposure | Forbidden. |
| D-015 | BLOCKED | Hard block. | All | Forbidden. |

## 14. P0 closure matrix

| P0 | Gap | Contract amendment | How to verify |
|---|---|---|---|
| P0-A | G-001 no persisted version/canonical text SSOT | §§3.0, 2.1, 12 | Schema has `ckb_document_versions`/`ckb_canonical_texts`; migration populates rows; missing hash/page map fails closed. |
| P0-B | G-002 find/cursor offsets drift | §3.3, §11 | Canonical builder/page-map tests; verifier recomputes quote by offsets/hash; fallback/ambiguous cannot become verified. |
| P0-C | G-005 dual truth/bridge ambiguity | §12A, §2.1 | One SSOT per entity; mapping table required; no dual-write paths. |
| P0-D | G-003/G-004 atomic publish/CURRENT uniqueness | §10.3 | Crash-point tests, unique current constraint, lock/idempotency, reconciliation. |
| P0-E | case isolation/authz bypass | §§2.2, 10-12 rules | case_id required everywhere; deny-by-default authz; no generic render path; audit metadata only. |
| P0-F | flag gate | architecture §6 + this contract constraints | default OFF; no ACTIVE; no prod wiring; runtime fail-closed. |
| P0-G | unsafe auto-truth/merge/resolve/publish | §§4,5.3,7,9 | tests enforce UNDETERMINED/no auto-approval/exact-key merge only/conflicts unresolved/questions block publish. |

## 15. GATE 2 checklist (data contract)

| Check | PASS/FAIL | Notes |
|---|---|---|
| Stable IDs defined for case/document/version/evidence/assertion/event/entity/contradiction/question/wiki_build/wiki_version/run. | PASS | §2.1. |
| P0-A persisted `ckb_document_versions`/`ckb_canonical_texts` defined as DB SSOT; in-memory registry forbidden as SSOT. | PASS (design) | §3.0. |
| P0-B deterministic canonical text/page-map offset algorithm defined; `text.find`+cursor fallback forbidden for verified anchors. | PASS (design) | §3.3. |
| SourceSpan contract defined (canonical text version, page/paragraph/char offsets, exact/normalized quote, bbox, validation status). | PASS | §3. |
| Assertion contract defined with required assertion types and truth/review/verification fields; `truth_status` default `UNDETERMINED`. | PASS | §4. |
| Event/EventMention contract defined with identity keys/tolerances and no auto-merge without policy. | PASS | §5. |
| Entity contract defined. | PASS | §6. |
| Contradiction contract defined with context alignment. | PASS | §7. |
| Supersession/temporal model defined. | PASS | §8. |
| Unresolved Question/Gap contract defined. | PASS | §9. |
| Wiki build/version manifest contract defined (hashes, component versions, counters, renderer, publication status, previous version, checksum). | PASS | §10. |
| P0-C bridge/anti-duplication matrix defined with one SSOT per entity. | PASS (design) | §12A. |
| P0-D publication atomicity/rollback/CURRENT uniqueness defined. | PASS (design) | §10.3. |
| P0-E case isolation/authz/data-only audit constraints defined. | PASS (design) | §§2.2,11,14. |
| P0-F flag gate/no ACTIVE/no prod wiring constraints defined. | PASS (design) | §§0,13, architecture §6. |
| P0-G conservative defaults defined (no auto-truth/merge/resolve/publish). | PASS (design) | §§4,5.3,7,9. |
| Exact-quote rules prohibit model-generated quote as source. | PASS | §§3.3,11. |
| SQLite/PostgreSQL compatibility and append-only history defined. | PASS | §§2.3,2.4. |

### Условие реализации

**Реализация SUBAGENT 7–12 разрешается только после закрытия всех P0-A..P0-G в коде/тестах/миграциях/ревью.** До закрытия P0 допустимы только design-only amendments.

### Что нельзя реализовывать до утверждения GATE 2 / owner decisions

- Миграции/таблицы CKB без утверждённого контракта и owner decisions по D-004..D-013.
- Любая запись `truth_status` как подтверждённая истина автоматическим pipeline.
- Probabilistic event merge/auto-link beyond approved deterministic policy.
- Publication без versioned source anchors, manifest/checksum и rollback chain.
- Любое использование Markdown/model-generated quote как authoritative source.
- Использование in-memory `DocumentVersionRegistry` или `text.find`+cursor fallback как verified provenance source.
- Любой CKB endpoint без case-scope authz/deny-by-default и PII-safe audit.
