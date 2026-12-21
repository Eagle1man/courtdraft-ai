# CKB Fact / Event / Entity / Contradiction Audit

Date: 2026-03-17  
Scope: read-only audit of existing fact/event/entity/claim/contradiction/knowledge-graph code.  
Constraint honored: no code/model/migration/policy changes, no git, no network, no full pytest, no PII copied.

Status labels: `CONFIRMED` = directly observed in code/docs; `HYPOTHESIS` = plausible but not fully proven by code path; `UNKNOWN` = not established from inspected artifacts.

## 1) Executive result

- `CONFIRMED`: The system currently has **two parallel fact representations**: extraction snapshot (`app/extraction/schemas.py`: `CaseRegistry`/`CaseFact`/`CaseClaim`/`Contradiction`) and trace DB (`app/models/entities.py`: `CaseFact`, `CaseEvidenceSpan`, `CaseAmountItem`, link tables). `FactRegistry` DB row stores only the extraction snapshot JSON + summary (`FactRegistry.payload/summary`, `entities.py:537-575`; write path `services/fact_service.py:save_registry`).
- `CONFIRMED`: The **current unit of analysis is mixed**. Extraction/LLM operates on document chunks/text and emits snapshot facts/claims/amounts/dates (`fact_extractor.extract_facts` -> `build_registry` -> `CaseRegistry`). Trace layer stores normalized fact rows (`CaseFact`) but still mostly fact mentions/attributes, not canonical events. Event layer exists separately (`CaseEventMention`/`CaseEvent`) and is built deterministically from trace `CaseFact`+`CaseEvidenceSpan` by `services/event_builder.py`, then optionally registered by `services/event_registry.py`.
- `CONFIRMED`: Event identity is deterministic and conservative (`services/event_identity.py`: `IDENTITY_VERSION=v1`, `DEFAULT_AUTO_MERGE_THRESHOLD=90`, `DEFAULT_REVIEW_THRESHOLD=60`, date/amount tolerances default `0`). `event_registry` also has its own built-in fallback matcher (`_evaluate_identity_builtin`) and adapter to common identity; it does **not** auto-merge into an existing event except manual link/merge paths (`add_mention` creates candidate event or returns REVIEW/NO_MERGE/conflict).
- `CONFIRMED`: Cross-side assertion linkage is modeled only partially. Party positions/disputes exist as DB models (`CasePartyPosition`, `CaseDispute`, link tables) and dispute analysis exists as pure rule-first code (`services/dispute_analyzer.py`), but there is no observed persistence/service/API wiring for party positions/disputes/contradictions in routes; contradiction detector is pure and not wired to DB persistence.
- `CONFIRMED`: Negation/correction/supersession/temporal-qualification are not first-class in the active model. `FactStatus` has no negated/corrected/superseded state (`extraction/schemas.py:FactStatus`); `CaseFact` has no supersession/event/subject-predicate-object fields (`entities.py:CaseFact`). `CaseEventMention` stores multiple date kinds (`document_date/factual_action_date/received_date/event_date_from/to`) but `CaseEvent` stores only primary/interval dates and no assertion modality.
- `CONFIRMED`: Event-level “gold” exists as fixture-based deterministic test cases (`backend/tests/fixtures/events/cases.json`, `fixtures/event_runtime/cases.json`, tests `test_event_fixtures.py`, `test_event_runtime_fixtures.py`, `test_event_identity*.py`, `test_event_registry.py`). No event-level extraction quality gold/eval harness comparable to fact extraction was observed.
- `CONFIRMED` risk: over-merge/under-merge controls exist in identity rules, but practical risks remain because event builder coarsens semantics (many fact types map to generic `date_recorded`/`fact_recorded`), actor extraction is heuristic, and registry/identity has duplicate/adapter logic.
- `CONFIRMED`: No migrations/schemas were changed. Only this report file is created.

## 2) What is the unit of analysis now

### 2.1 Extraction snapshot layer (legacy/active for fact extraction)

- `CONFIRMED` Input unit: `TextChunk` (`services/fact_service.py:TextChunk`) built from `DocumentChunk` rows or raw document text chunked by `ingestion.chunking.chunk_text`.
- `CONFIRMED` Extraction unit: LLM JSON payload -> `ExtractionPayload` (`extraction/schemas.py`) containing participants/amounts/dates/claims/facts.
- `CONFIRMED` Normalized snapshot unit: `CaseRegistry` with `CaseFact`, `CaseAmount`, `CaseDate`, `CaseClaim`, `Contradiction`, `MissingInformation` (`extraction/schemas.py:CaseRegistry`). `CaseFact` fields are minimal: `fact_id, fact_type, value, party, source, status, confidence` (no subject/predicate/object, no event_id, no negation/correction).
- `CONFIRMED` Persistence: one `FactRegistry` DB row per extraction run (`services/fact_service.py:save_registry`), `payload=registry.model_dump(mode="json")`, `summary=summarize(...)`. This is a snapshot, not a per-fact relational assertion store.
- `CONFIRMED` Source anchoring in snapshot: `build_registry` locates quote by substring in chunks (`fact_extractor._locate`) and sets status `SOURCE_MATCHED` or `UNSUPPORTED` (`fact_extractor.build_registry`).

### 2.2 Trace/relational fact layer (additive)

- `CONFIRMED` DB fact unit: `CaseFact` (`entities.py:1035-1054`) stores `fact_type`, `normalized_value(JSON)`, `party_role`, `event_date`, `status`, `confidence`, `source`, `evidence_span_ids(JSON)`, `legacy_source(JSON)`, `metadata_json(JSON)`.
- `CONFIRMED` Evidence unit: `CaseEvidenceSpan` (`entities.py:998-1033`) with `document_id/manifest_id/page_id/span_id/chunk_id`, `source_ref`, page/char offsets, `quote`, `text_hash`, `extraction_method`, `confidence`, `status`, `metadata_json`.
- `CONFIRMED` Amount unit: `CaseAmountItem` (`entities.py:1056-1081`) with minor units/currency/type/period/source_role/evidence_span_ids/legal_basis.
- `CONFIRMED` Link units: `CaseFactEvidenceLink` (`entities.py:1084+`) and `CaseAmountEvidenceLink` exist; `CasePartyPosition*Link`, `CaseDispute*Link`, `CaseDisputeContradictionLink` also exist.
- `CONFIRMED` Dual-write: `save_registry()` best-effort calls `case_evidence_trace.dual_write_fact_registry()` which replaces `fact_registry` source facts/amounts and runs amount reconciliation (`case_evidence_trace.dual_write_fact_registry`). It also tries to resolve fact->evidence links when enabled (`resolve_fact_evidence_links`).

### 2.3 Event layer (Phase 3 D2)

- `CONFIRMED` Event mention candidate unit: `event_builder.EventMentionInput` (dataclass, `services/event_builder.py`, imported from `event_registry`) built from trace `CaseFact` + `CaseEvidenceSpan`.
- `CONFIRMED` Event mention DB unit: `CaseEventMention` (`entities.py:1327-1382`) stores mention text/quote, source anchors, document/factual/received/from/to dates, amount/currency, actor/counterparty/location, confidence, extraction method/model, status, normalization/raw payload.
- `CONFIRMED` Event DB unit: `CaseEvent` (`entities.py:1286-1324`) stores `event_type`, title/summary, status, confidence, primary date/interval, primary amount/currency, location, participant_ids, identity_key/version, merge metadata, attributes_json, review flags.
- `CONFIRMED` `build_mentions_from_facts()` emits only facts with resolvable evidence spans/provenance by default (`event_builder.build_mention_report`: skips `non_event_fact_type`, `missing_provenance`).
- `CONFIRMED` `event_registry.add_mention()` is conservative: finds candidates by case+event_type, evaluates identity, marks mention REVIEW/linked/conflicted; creates a new `CaseEvent` candidate only when no same-event candidate and no conflict and provenance exists. It does not auto-merge into existing event; manual `link_mention_to_event` / `merge_events` / `split_event` exist.

### 2.4 Claim layer

- `CONFIRMED` Extraction claim unit: `CaseClaim(subject, amount, source)` in `CaseRegistry` (`extraction/schemas.py`), no claim_id, no party linkage, no status, no evidence_ids.
- `CONFIRMED` DB: no `CaseClaim` table/model observed (`entities.py` class list has no CaseClaim). `CaseAnalysis.claims` is JSON list (`entities.py:CaseAnalysis`).
- `CONFIRMED/HYPOTHESIS` “Claim” in dispute analysis is represented as `PartyPositionInput.position_kind == "claim"` (`dispute_analyzer.py` constants), not as extraction `CaseClaim`; these models are not connected by observed code.

## 3) Repeated mentions of the same event

- `CONFIRMED` Deterministic identity module: `services/event_identity.py` (`normalize_event_mention`, `build_identity_key`, `score_event_match`, `decide_event_identity`).
- `CONFIRMED` Identity key (`build_identity_key`): `v1|{event_type}|date:{...}|amount:{currency}:{minor_units}|actor:{sorted actors or none}|location:{...}|{sha256(raw)[:16]}` where raw includes version/case/event_type/date/amount/actor/location/anchor_state (`complete|incomplete`). Key is stable for equivalent normalized mention, but function itself does not enforce “do not merge incomplete”; caller/score does.
- `CONFIRMED` Registry dedupe: `_find_duplicate_mention` checks same case + same evidence_span_id + same event_type + same normalized mention text (`event_registry.py`).
- `CONFIRMED` Candidate search: `_load_candidate_events` selects same case and same `event_type` only (`event_registry.py`). No amount/date window prefilter.
- `CONFIRMED` Decision policy in `event_identity.py`: blockers -> `NO_MERGE` for hard conflicts (`different_case`, `different_event_types`, `conflicting_dates`, `conflicting_amounts`, `conflicting_actors`, `incomparable_date_kinds`) else `REVIEW` for missing-data blockers; no blockers -> `AUTO_MERGE` >=90, `REVIEW` >=60, else `NO_MERGE`.
- `CONFIRMED` Registry policy in `add_mention()`: duplicate -> return existing; best candidate score is used; if decision is conflict -> mark mention/event conflicted/needs_review; if REVIEW -> needs_review; if not `AUTO_MERGE` or candidate lacks provenance -> create new candidate event (no auto-link to existing). Manual merge/link/split are explicit APIs.
- `CONFIRMED` Event builder identity is not used for merging; it only builds mention inputs. Repeated facts/spans can produce repeated mention inputs unless deduped downstream by registry duplicate rule.

## 4) Identity keys / tolerances actually used

- `CONFIRMED` `event_identity.py` defaults: `DEFAULT_AUTO_MERGE_THRESHOLD=90`, `DEFAULT_REVIEW_THRESHOLD=60`, `DEFAULT_DATE_TOLERANCE_DAYS=0`, `DEFAULT_AMOUNT_TOLERANCE_MINOR_UNITS=0`.
- `CONFIRMED` Scoring components (`score_event_match`): event_type +20, date +30, actors +25 (exact) / +12 (partial overlap, not exact), amount +20, location +5, provenance +5. Max 100.
- `CONFIRMED` Hard blockers / safety checks: different_case, missing_event_type/different_event_types, missing_provenance, no_anchors, conflicting_dates, incomparable_date_kinds, conflicting_actors (when both explicit but different), conflicting_amounts/currency mismatch. Missing/incomparable data generally yields REVIEW, not auto-merge.
- `CONFIRMED` Date comparison: compares same semantic field first (`factual_action_date`, then `document_date`, then `received_date`); if either side has no dates -> missing; if dates exist only in different kinds -> `incomparable_date_kinds` blocker.
- `CONFIRMED` Amount comparison: missing -> missing; different currency -> conflict; absolute minor-unit delta compared to tolerance.
- `CONFIRMED` Actor comparison: normalized set equality -> match; partial overlap -> partial (12 points, marks `actors_exact` missing); disjoint non-empty -> `conflicting_actors` blocker.
- `CONFIRMED` Event registry built-in fallback (`_evaluate_identity_builtin`) uses simpler rules: same normalized event_type +20, exact primary date +30 else conflict/missing, exact amount +20 else conflict/missing, actor match by substring in event title/summary only (+15) and otherwise missing/unproven; then thresholds 80/40. It is used when common identity import/shape fails (`_evaluate_identity` try/except).
- `HYPOTHESIS` Fallback path can diverge from `event_identity.py` decisions (different thresholds and weaker actor/date semantics), creating inconsistent review/merge behavior when adapter path fails.

## 5) Cross-side assertion linkage

- `CONFIRMED` Data model exists for party positions: `CasePartyPosition` has `case_id`, participant/role/kind/side, assertion_text, source_quote, document_id, primary_evidence_span_id, status/confidence/metadata (`entities.py:1451-1480`).
- `CONFIRMED` Position links exist: `CasePartyPositionEvidenceLink` (position, evidence_span, link_role, unique by position/span/role) and `CasePartyPositionFactLink` (position, fact, link_role).
- `CONFIRMED` Dispute model exists: `CaseDispute` (`dispute_key`, type, title/description, status, review_required, confidence, metadata) and links to positions/facts/evidence/contradictions (`entities.py:1553-1670`).
- `CONFIRMED` Dispute analyzer (`services/dispute_analyzer.py`) is deterministic rule-first: groups positions by normalized subject key, requires same case, computes sides/conflict/admission, requires references (position ids and fact/evidence ids) for disputed statuses, outputs `DisputeCandidate` with status (`disputed/partially_disputed/conflicting_evidence/not_disputed_by_parties/insufficient_information/requires_human_review`) and `review_required=True` always.
- `CONFIRMED` Dispute analyzer does not infer facts/events, does not access DB/LLM, and treats unknown fact/evidence references as unresolved.
- `CONFIRMED` No observed API routes/services persisting party positions or disputes (`rg` in routes found none). No observed builder from extraction claims/facts to `CasePartyPosition` rows.
- `CONFIRMED` Extraction-level “cross-side” signal is weak: `CaseFact.party` normalized to plaintiff/defendant/court/other (`extraction/schemas.normalize_party`); claims have no party field. `CaseFact` DB has `party_role` but no assertion polarity/link to opposing position.

## 6) Negations, corrections, clarifications, temporal information

- `CONFIRMED` Negation: no explicit negation field/modality in `ExtractionFact`, DB `CaseFact`, `CaseEventMention`, or `CaseEvent`. Dispute analyzer treats position kinds `denial/dispute/objection/contradiction/counterclaim` as conflict signals, but there is no extraction/population path observed.
- `CONFIRMED` Corrections/supersession: no `superseded_by`, `corrects_fact_id`, `version`, `is_active` fields in fact/event models. Design doc proposes `superseded_by_fact_id`/soft-delete for Phase 2 (`docs/design/EVENT_IDENTITY_RULES.md`) but DB model does not contain them.
- `CONFIRMED` Clarifications: no clarification relation type; only free-text metadata/summary fields.
- `CONFIRMED` Temporal info:
  - Extraction snapshot `CaseDate` has kind/value/raw/source (`extraction/schemas.py`).
  - DB `CaseFact.event_date` is a single optional date; dual-write stores `date:*` facts with `event_date` and `normalized_value.kind/value/raw` (`case_evidence_trace._fact_rows_from_registry`).
  - Event mention stores `document_date`, `factual_action_date`, `received_date`, `event_date_from/to` (`entities.py`, `event_registry.EventMentionInput`).
  - Event stores `primary_date`, `primary_date_from/to` only.
  - Event identity picks primary date by priority factual_action_date > document_date > received_date (`event_identity._primary_date`); incomparable date kinds become blocker/review.
- `CONFIRMED` Temporal scope JSON proposed in design (`EVENT_IDENTITY_RULES.md` 1.4) is not implemented in DB.

## 7) Event-level gold/evaluation

- `CONFIRMED` Fixture datasets exist: `backend/tests/fixtures/events/cases.json` and `backend/tests/fixtures/event_runtime/cases.json`.
- `CONFIRMED` Tests use fixtures for deterministic behavior checks:
  - `test_event_fixtures.py` computes identity keys/decisions with a local reference evaluator and checks expected decisions/blockers/provenance.
  - `test_event_runtime_fixtures.py` runs real `event_identity`/`event_builder` behavior against fixtures (`importlib.import_module` for builder).
  - `test_event_identity.py`, `test_event_identity_adapter.py`, `test_event_identity_integration.py`, `test_event_registry.py`, `test_event_builder.py`, `test_event_shadow_runtime.py` exist (names observed).
- `CONFIRMED` Fixture expectations are rule/identity oriented (merge/split/review/no_merge, blockers, provenance), not extracted-from-real-document event quality metrics.
- `UNKNOWN` No observed precision/recall/F1 evaluation harness for event extraction/matching against human-labeled case events. No CI/command in inspected files shows event gold scoring.
- `CONFIRMED` Other gold exists for different domains (`docs/gold-site/sample-facts.json`), not event identity.

## 8) Over-merge / under-merge risk

### Over-merge risks

- `CONFIRMED` `event_builder._normalize_event_type()` maps unknown fact types to slug or `date_recorded/fact_recorded` and has limited mapping table; different semantic facts can collapse into coarse event_type when normalized.
- `CONFIRMED` Actor extraction is heuristic (`party_role` or first participant-like field; counterparty first other participant or recipient/to) (`event_builder._extract_actor/_extract_counterparty`). This can produce missing/incorrect actors, affecting identity.
- `CONFIRMED` Registry candidate search is broad (same case + event_type only) and then relies on scorer; good for safety but means many comparisons; actual merge is still conservative.
- `CONFIRMED` Manual `merge_events`/`link_mention_to_event` can force linkage (audit logged) when provenance exists; this is an operator-driven merge path (review-required by process, not technically blocked).
- `HYPOTHESIS` If fallback builtin identity is used (adapter failure), lower thresholds (80/40) and weaker actor matching can increase over-merge risk relative to v1 scorer.

### Under-merge risks

- `CONFIRMED` Default tolerances are strict (0 days, 0 minor units). Any date/amount difference becomes conflict/missing/incomparable depending on fields.
- `CONFIRMED` Different date kinds only are treated as incomparable (`incomparable_date_kinds` -> NO_MERGE/blocked by policy), preventing unsafe merge but increasing under-merge.
- `CONFIRMED` `add_mention()` never auto-merges into existing event; it only links to newly created event in same call or returns review/conflict. This is conservative and can leave duplicates as separate candidate events.
- `CONFIRMED` Duplicate dedupe only catches same evidence_span_id + same event_type + same normalized mention text; same event mentioned in different spans/documents is not deduped at mention-ingest level.
- `CONFIRMED` Builder skips facts without resolvable provenance spans (`missing_provenance`), so events cannot be formed from unanchored facts.
- `CONFIRMED` Amounts with ambiguous integer semantics are heuristically interpreted as major units in builder (`_extract_amount_minor_units`), which may miss or distort amount identity and cause under-merge.

## 9) ORM fields present / missing for CKB data contract

### Present (useful base)

- `CONFIRMED` Provenance/evidence: `CaseEvidenceSpan` has doc/page/char/quote/hash/source_ref/confidence/status/metadata (`entities.py:998-1033`).
- `CONFIRMED` Trace fact: `CaseFact` has type, normalized_value JSON, party_role, event_date, status, confidence, source, evidence_span_ids JSON, legacy_source, metadata (`entities.py:1035-1054`).
- `CONFIRMED` Fact/amount evidence links: `CaseFactEvidenceLink`, `CaseAmountEvidenceLink` with role/match_status/confidence/metadata and uniqueness.
- `CONFIRMED` Event mention: rich mention anchors and date/amount/actor/counterparty/location/confidence/raw/normalization (`entities.py:1327-1382`).
- `CONFIRMED` Event: type/status/primary dates/amount/location/participant_ids/identity_key/version/merge fields/review fields (`entities.py:1286-1324`).
- `CONFIRMED` Identity audit: `CaseEventIdentityDecision`, `CaseEventMergeLog`.
- `CONFIRMED` Party position + links to evidence/facts; dispute + links to positions/facts/evidence/contradictions; contradiction record.
- `CONFIRMED` Extraction snapshot: `FactRegistry.payload` preserves raw normalized extraction output for audit/debug.

### Missing / misaligned for CKB contract

- `CONFIRMED` Assertion-level first-class entity (separate from fact mention and event): missing. `CaseFact` mixes fact mention/value and status; no assertion_id per speaker/utterance, no modality, no polarity, no speech-act.
- `CONFIRMED` Subject-predicate-object / canonical statement fields on DB fact: missing (`subject_text/predicate/object_text/normalized_statement`) despite design expectation (`EVENT_IDENTITY_RULES.md`).
- `CONFIRMED` Event linkage from fact/assertion: missing `event_id` on `CaseFact`; no fact->event link table.
- `CONFIRMED` Party position linkage on fact: missing `party_position_ids` on DB fact; no claim/assertion entity linked to position.
- `CONFIRMED` Supersession/versioning: missing `superseded_by_*`, `is_deleted`, `version`, `corrects_*`, `effective_*` on facts/assertions/events.
- `CONFIRMED` Contradiction shape mismatch: DB `CaseContradiction` has no `event_id_a/b`, no explanation text field (has metadata/source refs), but service dataclass `ContradictionCandidate` includes `event_id_a/b` and `explanation_human` (`services/contradiction_detector.py`). No persistence mapper observed.
- `CONFIRMED` `CaseDispute` is thinner than analyzer output: analyzer returns `subject_matter/summary/unresolved_questions/source_basis/position_ids/fact_ids/evidence_ids`, DB has title/description/metadata but no explicit unresolved_questions field and no structured subject_matter field.
- `CONFIRMED` No CaseClaim DB table; extraction claim lacks party/claim_id/status/evidence links.
- `CONFIRMED` Event mention has no participant IDs/role-normalized actor entity refs; only free-text actor/counterparty.
- `CONFIRMED` No unique constraint for event identity key per case/event_type scope (identity_key indexed but not unique). Duplicate event rows are possible by design/implementation drift.
- `CONFIRMED` No explicit “mention->assertion” or “assertion->event_role” relation; event builder carries source_fact_id in attributes but DB has no FK.

## 10) Recommended CKB data contract (conceptual, no migration)

### Assertion (atomic statement as stated by a source)

- Required: `assertion_id`, `case_id`, `source_evidence_span_id` (or equivalent provenance anchor), `source_document_id`, `speaker_party_role/participant_id` (if known), `assertion_type` (`claim/fact_report/denial/admission/correction/procedural_statement/other`), `predicate`, `subject_text`, `object_text/value_json`, `normalized_statement`, `polarity` (`affirm/deny/uncertain`), `modality` (`alleged/admitted/found_by_court/unknown`), `time_scope_json`, `confidence_extraction`, `status` (`extracted/source_matched/needs_review/conflicted/superseded/rejected`).
- Links: `evidence_span_ids` (many), `event_mention_id?`, `event_id?`, `claim_id?`, `supersedes_assertion_id?`, `contradiction_ids?`.
- Rule: no assertion without provenance anchor; unresolved/ambiguous provenance => `needs_review`/`source_unavailable`.

### Event (canonical real-world/procedural occurrence candidate)

- Required: `event_id`, `case_id`, `event_type` (controlled vocabulary), `canonical_summary`, `status` (`candidate/confirmed/conflicted/needs_review/rejected/merged`), `time_primary_json` (kind + factual/document/received/from/to), `location_json/text`, `identity_key`, `identity_version`, `review_required`.
- Optional: `amount_json`, `participant_roles_json`, `merge_group_id`, `merged_into_event_id`.
- Links: `mention_ids`, `assertion_ids`, `evidence_span_ids` (derived), `dispute_ids`.
- Rule: event can exist as candidate only when backed by >=1 mention with provenance; confirmation requires human/review policy.

### Entity (participant/object/legal actor)

- Required: `entity_id`, `case_id` (or global + case link), `entity_type` (`person/org/court/document/contract_object/other`), `canonical_name`, `normalized_name`, `role_hints`.
- Links: `participant_id?`, mention/assertion references, position references.
- Rule: do not auto-merge entities across cases without strong identifier; prefer case-local entities with optional cross-case mapping table.

### Contradiction (conflict record)

- Required: `contradiction_id`, `case_id`, `relation_type` (`DIRECT/TEMPORAL/QUANTITATIVE/ROLE/ATTRIBUTIVE/LEGAL_REFERENCE/NORMATIVE/...`), `left_ref` (assertion/event/evidence/position ref), `right_ref`, `detection_method` (`rule/manual/llm_assisted/hybrid`), `status` (`candidate/confirmed/rejected/resolved/needs_context`), `severity`, `review_required`, `explanation_human`, `explanation_structured_json`.
- Provenance: `left_evidence_anchor`, `right_evidence_anchor` mandatory.
- Rule: no contradiction without two anchors and same-case refs.

### Supersession / correction

- Required relation: `supersession_id`, `case_id`, `from_assertion_id`, `to_assertion_id`, `relation_type` (`corrects/clarifies/retracts/replaces/updates_temporal_scope`), `reason`, `source_evidence_span_id`, `created_by/method`, `review_required`.
- Rule: never delete superseded assertion silently; mark status `superseded` and keep lineage.

## 11) Defects (evidence-based)

1. `CONFIRMED` **Dual representation drift**: extraction snapshot (`FactRegistry.payload`) and trace DB (`CaseFact`) are separate; dual-write is best-effort and can skip/fail without blocking snapshot save (`fact_service.save_registry`, `case_evidence_trace.dual_write_fact_registry`). Risk: UI/API and downstream logic may read different “facts”.
2. `CONFIRMED` **Event builder not integrated into fact extraction flow**: `event_builder.build_and_register_mentions` exists but `fact_service` does not call it; event registry has no routes. Risk: event layer remains dormant/incomplete.
3. `CONFIRMED` **No first-class assertion/claim linkage**: extraction `CaseClaim` has no party/status/id/evidence links; DB has no CaseClaim; disputes use PartyPositionInput but no production persistence path observed.
4. `CONFIRMED` **Weak identity semantics for fact->event mapping**: builder maps many fact types to `date_recorded/fact_recorded`; actors/locations/dates heuristically extracted from JSON; amount integer ambiguity handled heuristically.
5. `CONFIRMED` **Event identity fallback divergence**: `event_registry` has builtin scorer with different thresholds/logic than `event_identity.py` when adapter fails.
6. `CONFIRMED` **No auto-merge to existing events**: `add_mention()` creates new event or marks review/conflict; can fragment same event across mentions/docs.
7. `CONFIRMED` **Duplicate protection is narrow**: only same evidence_span_id + event_type + normalized mention_text.
8. `CONFIRMED` **Cross-side assertion model not operationalized**: PartyPosition/Dispute/Contradiction tables exist but no observed route/service pipeline to populate them from extracted materials.
9. `CONFIRMED` **Contradiction system split/mismatch**: legacy `validation.evidence.detect_contradictions` (amount/date on CaseRegistry) vs new `services.contradiction_detector` (fact/event/evidence, richer types) with no DB persistence adapter; DB `CaseContradiction` lacks event IDs/explanation.
10. `CONFIRMED` **No supersession/negation/correction model**: cannot represent “отказался”, “уточнил”, “исправил ранее указанную сумму/дату” as structured lineage.
11. `CONFIRMED` **Provenance gaps in linking**: `resolve_fact_evidence_links` links by quote text match only when exactly 1 span match; no offsets/page/doc disambiguation, no candidate storage, no review queue. Ambiguous/missing cases silently remain unlinked.
12. `CONFIRMED` **Event-level evaluation is fixture-only**: no real-case labeled gold for event extraction/identity quality.

## 12) Decisions requiring project owner / legal risk owner

1. **Canonical unit for CKB**: adopt `assertion` (source-bound statement) as primary unit, with `event` as aggregate entity; prohibit treating raw chunk text or coarse extraction fact as canonical event.
2. **Merge policy (EIR-COST compatible, no probabilistic auto-linking)**: confirm that auto-merge is allowed only for deterministic exact/normalized matches with provenance and no conflicts; all ambiguous cases go to `needs_review` queue.
3. **Supersession/legal meaning**: define allowed relation types (`corrects`, `clarifies`, `retracts`, `denies`, `admits`, `partially_admits`) and whether court findings override party assertions in UI only or also in status fields.
4. **Temporal precedence**: confirm priority and display rules when `factual_action_date`, `document_date`, `received_date`, and interval dates differ; define when difference is conflict vs normal metadata.
5. **Cross-side linkage minimum evidence**: define minimum provenance/party attribution needed before creating dispute/contradiction records visible to users.
6. **Contradiction publication threshold**: decide which contradiction types may be shown automatically (`amount/date/reference`) vs only after human review (`role/attributive/normative/semantic`).
7. **Event confirmation authority**: decide who can confirm/merge/split/reject events and whether audit log is sufficient for legal traceability.
8. **Identity tolerance changes**: any non-zero date/amount tolerance or fuzzy actor/location matching requires explicit owner sign-off due to over-merge risk.
9. **Retention of legacy snapshots**: decide whether `FactRegistry.payload` remains source-of-truth for legacy UI while CKB assertion/event store is introduced (dual-read strategy).

## 13) Recommended next safe steps (design-only)

- Define a single CKB contract document mapping existing tables/rows to Assertion/Event/Entity/Contradiction/Supersession without deleting legacy tables.
- Add design for assertion/event linkage tables and supersession table (nullable/additive migration plan only, separate phase).
- Define deterministic resolver contract for fact->span and mention->event with explicit candidate/review statuses (no probabilistic linking).
- Add event extraction/identity evaluation protocol (labeled cases, PII-safe) before enabling any auto-merge beyond current conservative rules.

## 14) Inspected files (evidence)

- `backend/app/models/entities.py` (model classes and fields, especially `CaseFact`, `CaseEvidenceSpan`, `CaseEvent*`, `CasePartyPosition*`, `CaseDispute*`, `CaseContradiction*`, `FactRegistry`, `CaseAnalysis`)
- `backend/app/extraction/schemas.py` (ExtractionPayload/CaseRegistry/CaseFact/CaseClaim/Contradiction/MissingInformation)
- `backend/app/extraction/fact_extractor.py` (extract/build/merge, source matching, status assignment)
- `backend/app/extraction/deterministic.py` (presence referenced by fact_extractor import)
- `backend/app/services/fact_service.py` (fact extraction job, snapshot persistence, dual-write hook)
- `backend/app/services/case_evidence_trace.py` (dual-write facts/amounts/spans, reconcile, resolve_fact_evidence_links)
- `backend/app/services/event_builder.py` (fact+span -> EventMentionInput, provenance gating)
- `backend/app/services/event_identity.py` (normalization, identity key, scoring, decision)
- `backend/app/services/event_registry.py` (mention registration, dedupe/candidate search, link/merge/split)
- `backend/app/services/dispute_analyzer.py` (deterministic dispute candidates)
- `backend/app/services/contradiction_detector.py` (deterministic contradiction candidates)
- `backend/app/services/evidence_links.py` (fact/amount evidence link functions, signatures)
- `backend/app/validation/evidence.py` (legacy quote verification and contradiction detection on CaseRegistry)
- `backend/app/api/routes/facts.py` (facts API; no event/dispute routes observed)
- `backend/app/schemas/facts.py` (API schema for fact registry snapshot)
- `backend/tests/test_event_fixtures.py`, `backend/tests/fixtures/events/cases.json` (event fixture evaluation shape)
- `backend/tests/fixtures/event_runtime/cases.json` (runtime fixture presence)
- `docs/design/EVENT_IDENTITY_RULES.md` (intended contract; gaps vs code)
- `docs/design/DISPUTE_MODEL.md` (intended dispute/position/contradiction model)
- `docs/design/FACT_TRACE_INTEGRATION_PLAN.md` (intended resolver/linking integration)

## 15) Commands / results

- `Get-ChildItem -Path backend/app -Recurse -Name | Where-Object { $_ -match 'extraction|fact|event|dispute|contradiction|entities' }` — listed relevant source files.
- `Select-String -Path backend/app/models/entities.py -Pattern "^class "` — confirmed ORM classes/line anchors.
- `Select-String -Path backend/app/services/case_evidence_trace.py -Pattern "def "` — confirmed trace/dual-write/link/reconcile functions.
- `Select-String -Path backend/app/validation/evidence.py -Pattern "def "` / `evidence_links.py` — confirmed legacy verification and link service presence.
- `Get-ChildItem -Path backend/tests ...` / `docs ...` — confirmed fixture and design-doc presence.
- `Get-Content` (targeted ranges) on listed files — inspected implementation details.
- No tests run (per instruction). No git commands. No network.

## 16) UNKNOWN / limits

- `UNKNOWN` Whether event runtime is enabled in deployed environments (`event_registry`/`event_builder` integration points outside inspected files were not found, but not exhaustively searched).
- `UNKNOWN` Whether there are background jobs/workers calling `event_builder.build_and_register_mentions` outside `backend/app` inspected scope.
- `UNKNOWN` Full migration history alignment (Alembic files not inspected) beyond ORM models.
- `UNKNOWN` Real-world quality of identity decisions on production data (no event-level gold metrics observed).
- `UNKNOWN` Legal-owner-approved semantics for negation/correction/supersession and contradiction publication thresholds.
