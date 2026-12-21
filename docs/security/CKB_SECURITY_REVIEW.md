# CKB Security Review (independent, read-only)

> **Superseded.** Current review: `docs/security/CKB_GATE3_SECURITY_REVIEW.md`.


Дата: 2026-12-06  
Режим: read-only audit (код/доки/скрипты), без изменений runtime/данных/миграций.  
Scope: CKB storage/repo/pipeline/publisher/query/materializer/verifier, benchmark skeleton, auth/access, core routes, scripts, GATE2/security/ops docs.

## Verdict

**GATE 3 (BUILD_ONLY code-closure): CONDITIONAL NO / NOT CLOSED.**

Причина: P0-F/P0-E закрыты только частично на уровне "не смонтировано / deny-by-default намерение", но не как полный runtime contract (нет CKB flags в `Settings`, route содержит runtime-ошибку и не имеет case-authz). P0-D закрыт частично (есть DB unique current + FS atomic rename + checksums), но нет формального rollback API/lock/idempotency enforcement и нет reconciliation на startup. P0-G закрыт в модели/части pipeline (truth_status default UNDETERMINED, exact-key consolidation, gap questions), но publish protocol не проверяет unresolved questions/conflicts/gaps. P0-A/P0-B в основном реализованы в storage/pipeline/verifier для BUILD_ONLY vertical slice, но есть ограничения (canonicalization boundary/quality depends on legacy pages; no end-to-end integration proof here).

**Can GATE 3 close for BUILD_ONLY?**  
**No, as-is.** Можно закрыть только после фиксации блокеров ниже (минимум: config/flag contract, non-mount proof + route hygiene, publish gate on unresolved questions/conflicts, explicit case-scope guard for any future entrypoints, publish lock/idempotency semantics, reconciliation tests/evidence).

## Evidence Reviewed

- GATE/arch/contract: `docs/architecture/CKB_GATE2_DECISION.md`, `docs/architecture/CASE_KNOWLEDGE_WIKI_ARCHITECTURE.md`, `docs/architecture/CASE_KNOWLEDGE_DATA_CONTRACT.md`.
- Security/ops audits: `docs/security/CKB_SECURITY_AUDIT.md`, `docs/security/CKB_PROMPT_INJECTION_TEST_PLAN.md`, `docs/operations/CKB_OPERATIONS_AUDIT.md`.
- CKB code: `backend/app/services/ckb/*`, `backend/app/models/ckb.py`, `backend/app/db/ckb_repository.py`, `backend/app/api/routes/case_knowledge.py`, `backend/alembic/versions/20261206_1200_c0b000000001_ckb_storage.py`.
- Existing controls: `backend/app/auth/access.py`, `backend/app/api/routes/core.py`, `backend/app/main.py`, `backend/app/config.py`.
- Benchmark: `scripts/ckb_benchmark.py`, `backend/tests/test_ckb_benchmark.py`.
- Scripts/runtime ops: `scripts/start.ps1`, `scripts/stop.ps1`, `scripts/health.ps1`, `scripts/install.ps1`, `scripts/migration_smoke.py`, `scripts/postgres_smoke.py`.

## Findings (severity-ordered)

### CKB-SEC-001 (High) — P0-E case isolation/authz not enforced for CKB endpoints; route is unsafe if mounted
- **Evidence:** `backend/app/api/routes/case_knowledge.py:57-113` defines read endpoints taking `case_id` and session, but no `Depends(get_principal)`, no role check, no `can_access_case()`, no case ownership/tenant filter. `backend/app/auth/access.py:11-24` shows `can_access_case()` exists but is OFF-default and unused by case routes; existing case API pattern is also unscoped (`docs/security/CKB_SECURITY_AUDIT.md` C1). `backend/app/main.py:264-297` does not include case_knowledge router (good).
- **Gap:** Any future mount of this router exposes case-scoped CKB status/query/preview by UUID without authz. Also session dependency only checks DB availability (`case_knowledge.py:67-75`), not authorization.
- **Required fix:** Before any mount: add principal dependency, explicit case lookup, `can_access_case()` (or stronger deny-by-default), 404/403 semantics that avoid cross-case existence leaks, audit-safe logging. Keep router unmounted until D-011 resolved.
- **Gate impact:** **P0-E / D-011 / GATE 3 BLOCKER** (for endpoint exposure); **BUILD_ONLY internal service-only use can proceed** only if entrypoints remain unmounted and no CLI/worker exposes them.

### CKB-SEC-002 (High) — P0-F flag/config gate is incomplete (no Settings contract; route guard inconsistent)
- **Evidence:** `backend/app/api/routes/case_knowledge.py:39-53` reads `case_knowledge_wiki_enabled/mode` via `getattr` defaults and blocks `active`; but endpoint handlers use `_deny_unless_explicitly_allowed()` (`case_knowledge.py:156-204`) which is **not defined** in module (rg shows no definition). `backend/app/config.py` has no CKB flags (rg `case_knowledge|ckb|CKB` returns none). `backend/app/main.py:264-297` has no CKB router mount.
- **Gap:** No formal config surface/default in Settings schema; route code is internally inconsistent and would fail at runtime if mounted (`NameError` for `_deny_unless_explicitly_allowed`). "Deny by default" is accidental/fragile rather than enforced by tested contract.
- **Required fix:** Add explicit Settings fields with default OFF and allowed modes (`off/build_only/shadow/manual_preview`) only; forbid `active`. Keep router unmounted. If route retained, replace undefined guard with a single deny-by-default dependency that checks D-011 + flag + mode. Add tests for "router not mounted" and "active rejected".
- **Gate impact:** **P0-F / GATE 3 BLOCKER**.

### CKB-SEC-003 (High) — P0-D publish atomicity/rollback/reconciliation incomplete
- **Evidence:** `backend/app/services/ckb/publisher.py:170-343` writes staging snapshot, verifies checksums, flushes DB candidate (`publish_wiki_version_candidate`), atomically renames CURRENT, then read-back verifies; on post-rename exception it attempts pointer rollback inline (`publisher.py:312-333`). DB side marks previous current as superseded and sets pointer (`backend/app/db/ckb_repository.py:260-307` partial view; behavior visible). Migration defines unique partial current index (`alembic/versions/20261206_1200_c0b000000001_ckb_storage.py:245-253`). Docstring mentions `rollback_current_pointer()` but no such function exists (`publisher.py:11`, rg confirms only mention).
- **Gaps:** No explicit lock acquisition / publish idempotency enforcement in publisher (idempotency key passed but not guarded by unique constraint usage beyond pointer field). No reconciliation routine for DB current vs FS CURRENT after crash. No previous_version_id set in publish method (candidate method does not show setting previous_version_id; only supersedes others). No transactional outbox/state machine for crash after DB commit but before pointer / after pointer before commit beyond best-effort local rollback. No test evidence in reviewed files for crash points.
- **Required fix:** Implement explicit publish lock/idempotency (DB-enforced), set/validate `previous_version_id`, persist publish state transitions, add reconciliation command/startup check (DB authoritative, fail closed on mismatch), add crash-point tests (before rename, after rename before commit, after commit before verify). Either implement named rollback helper or remove dead reference.
- **Gate impact:** **P0-D / GATE 3 BLOCKER** for publish-readiness; **BUILD_ONLY without publish can pass only if publish path is not used**.

### CKB-SEC-004 (High) — P0-G publish gate missing: unresolved questions/conflicts do not block publish
- **Evidence:** `backend/app/services/ckb/gap_resolver.py:70-199` creates open questions for unverified/ambiguous spans, missing event anchors, unresolved contradictions, assertions without evidence. `backend/app/services/ckb/consolidator.py:120-248` creates questions/identity decisions for duplicates/incomplete mentions. `backend/app/services/ckb/build_pipeline.py:751-758` creates gaps/questions during build. But `backend/app/services/ckb/publisher.py:210-343` publishes without checking open questions/conflicts/validation statuses.
- **Gap:** A snapshot can be published even when P0-G says unresolved questions block publication and conflicts unresolved. Build creates questions but publish does not enforce them.
- **Required fix:** Add publish preflight gate: fail closed when blocking questions exist (or when unresolved contradictions / non-verified publishable anchors / missing evidence for publishable assertions). Make gate deterministic and auditable (counts/IDs only).
- **Gate impact:** **P0-G / GATE 3 BLOCKER** for publish; BUILD_ONLY build artifact generation may continue if publish is disabled.

### CKB-SEC-005 (Medium) — CKB router/build endpoint contract is broken/unsafe by construction
- **Evidence:** `backend/app/api/routes/case_knowledge.py:156-169` calls `_deny_unless_explicitly_allowed()` but function is undefined; build endpoint also returns 403 via `post_ckb_build()` and comment says "pipeline not wired / D-011 unresolved" (`case_knowledge.py:136-143`). Router is not mounted (`main.py` no include).
- **Gap:** Dead/broken code can create false confidence and will error if imported/mounted. Also exposes "build" surface shape prematurely.
- **Required fix:** Remove router or keep a minimal stub not importable as runtime route; or define guard and add tests. Do not mount until D-011 and flags exist.
- **Gate impact:** **P0-F/P0-E hygiene; GATE 3 blocker until cleaned up**.

### CKB-SEC-006 (Medium) — Core render endpoint is a generic export bypass (non-CKB-specific but relevant)
- **Evidence:** `backend/app/api/routes/core.py:86-113` `/api/documents/render` exports arbitrary provided text via `export_docx` with no case_id, no case access check, no export gate, no CKB publication state check. Audit logs action with case_number only (`core.py:101-109`).
- **Gap:** If CKB preview/published artifacts are later routed through generic render/export patterns, it would bypass CKB gate/publish controls. Also current system already has this generic bypass.
- **Required fix:** Prohibit generic render for CKB snapshots. Any future CKB export/preview must use case-scoped authz + published-snapshot-only source + no raw unsanitized HTML/active content.
- **Gate impact:** **P0-E/GATE 5 concern**; not a BUILD_ONLY storage blocker but blocks safe exposure.

### CKB-SEC-007 (Medium) — PII/logging posture is mostly OK in CKB code, but audit/operational guarantees incomplete
- **Evidence:** CKB services/models/repo contain no logging of document text; they store hashes/IDs/statuses (`services/ckb/*`, `models/ckb.py`, `db/ckb_repository.py`). Existing audit chain is append-only hash chain but no redaction/scope controls (`backend/app/audit/chain.py`, per security audit). Core endpoints audit actions without raw text except case_number/title context (`core.py:71-84`, `101-109`).
- **Gap:** No explicit CKB audit events; if added later, risk of leaking text in metadata. No retention/redaction runbook.
- **Required fix:** Define CKB audit schema (IDs/status/counts/hashes only), forbid text/quotes/PII fields, add tests.
- **Gate impact:** **P0-E / GATE 5 blocker for exposure**.

### CKB-SEC-008 (Medium) — Source-of-truth / canonicalization boundary is narrower than design target
- **Evidence:** `backend/app/services/ckb/canonical_text.py:84-141` builds canonical text by joining `DocumentPage.text` with deterministic separators and hashes; no `text.find`. `source_verifier.py:41-107` fails closed on mismatch/ambiguity/missing offsets. Build pipeline creates versions from legacy pages and marks verified only when recomputed quote/hash match (`build_pipeline.py:287-349`).
- **Gap:** Canonical source is derived from existing `DocumentPage.text`, not from a separately persisted immutable raw source artifact/blob hash chain beyond page/text hash inputs. This is acceptable for a BUILD_ONLY projection but weaker than full P0-A target ("persisted canonical text SSOT" exists as CKB rows; raw source immutability still depends on upstream storage). Pages/spans missing => gaps.
- **Required fix:** Document this boundary explicitly; ensure version invalid/absent on missing page map/hash; add tests for page-map/version mismatch and rebuild determinism. Consider linking to immutable original file hash/blob.
- **Gate impact:** **P0-A/P0-B partially met for BUILD_ONLY; GATE 3 requires evidence/tests**.

### CKB-SEC-009 (Low) — Benchmark skeleton is fail-closed but has minor contract limitations
- **Evidence:** `scripts/ckb_benchmark.py` validates manifest fields, duplicate case/question keys, candidate case/question match, cross-case rejection (`validate_candidate`), dedup/merge deterministic, no real metrics claims (`real_metrics_claimed False`, claims HYPOTHESIS/UNKNOWN) (`scripts/ckb_benchmark.py:286-359`, `445-520`, `621-706`, `748-816`). Tests cover basic manifest/metric/merge/cross-case rejection (`backend/tests/test_ckb_benchmark.py`).
- **Gap:** It expects provider results as precomputed JSON fixtures (by design); no runtime isolation against loading huge files beyond normal JSON load; no schema version migration; no explicit PII guard for notes/metadata (benchmark is local/offline). Not a runtime security issue now.
- **Required fix:** Keep fixture-only/offline; add schema/version checks for provider payloads and optional size limits if used in CI.
- **Gate impact:** **No GATE 3 blocker**.

### CKB-SEC-010 (Low) — Injection/render safety is good in materializer, but no untrusted-input sanitizer in pipeline inputs
- **Evidence:** Materializer escapes/sanitizes text, disables links/URLs, rejects raw HTML/JS/active markdown links (`backend/app/services/ckb/wiki_materializer.py:49-156`, `520-536`). Publisher verifies snapshot checksums before publish/read (`publisher.py:118-149`, `313-351`). Pipeline reads legacy DB fields and does not execute/render HTML.
- **Gap:** Prompt-injection/data-only boundaries are not applicable to current no-LLM pipeline, but future extractor/query layers must follow `docs/security/CKB_PROMPT_INJECTION_TEST_PLAN.md`. Markdown is safe as rendered output, but source text may still contain malicious strings; this is expected.
- **Required fix:** Keep materializer tests; for future LLM extractor enforce data-only boundary and no quote-as-truth.
- **Gate impact:** **P0-G/future GATE 5**.

## P0 Status Matrix (review)

| P0 | Status | Evidence | Decision |
|---|---|---|---|
| P0-A Version/canonical SSOT | **Partially implemented** | `models/ckb.py:101-173`, `alembic ...ckb_storage.py:27-124`, `canonical_text.py:84-141`, `build_pipeline.py:287-349` | Needs tests/evidence for rebuild determinism and missing-hash/page-map fail-closed. |
| P0-B Anchor verification (no text.find) | **Implemented in verifier/pipeline** | `source_verifier.py:41-107`, `build_pipeline.py:351-447` | Good; add negative tests for ambiguous/fuzzy/offset mismatch in integration path. |
| P0-C Legacy bridge mapping | **Partially implemented** | `models/ckb.py` has `CkbLegacyMapping`; `build_pipeline.py` creates mappings in projection flow (observed in code) | Need matrix proof: no dual-write to legacy SSOT. |
| P0-D Atomic publish/CURRENT uniqueness | **Partially implemented** | `publisher.py:170-343`, migration unique current index `ckb_storage.py:245-253`, `ckb_repository.py:260-307` | Missing lock/idempotency/crash reconciliation/tests. |
| P0-E Case isolation/authz | **Not closed for endpoints/CLI/jobs** | `case_knowledge.py:57-204`, `auth/access.py:11-24`, `main.py` no mount | Unmounted is safe; any exposure blocked until D-011. |
| P0-F Flag gate default OFF/no ACTIVE/no wiring | **Partially implemented** | no main mount; route defaults getattr false/off; rejects active in helper | Missing Settings fields, broken guard, no runtime-tested contract. |
| P0-G No auto-truth/merge/resolve/publish unsafe | **Partially implemented** | `CkbTruthStatus.UNDETERMINED` in model, `gap_resolver.py`, `consolidator.py` exact-key only | Publish does not enforce unresolved questions/conflicts. |

## Commands Run (read-only)

```powershell
Get-ChildItem -Path 'D:\courtdraft-ai-t1079\docs' -Recurse -File | Select-Object -ExpandProperty FullName | Sort-Object
Get-ChildItem -Path 'D:\courtdraft-ai-t1079\backend\app\services\ckb' -File | Select-Object -ExpandProperty FullName | Sort-Object
Get-ChildItem -Path 'D:\courtdraft-ai-t1079\scripts' -File | Select-Object -ExpandProperty FullName | Sort-Object
Get-Content -Raw ... (GATE2/arch/data-contract/security/ops docs, CKB services, models, repo, route, core route, auth/access, config/main, migration, benchmark, key tests)
rg -n "case_knowledge|ckb|CKB" D:\courtdraft-ai-t1079\backend\app\config.py
rg -n "def publish_wiki_version_candidate|...|CkbPublicationPointer" backend/app/db/ckb_repository.py
rg -n "rollback_current_pointer|def publish_rendered|def read_published_manifest" backend/app/services/ckb/publisher.py
rg -n "_deny_unless_explicitly_allowed|rollback_current_pointer" backend/app/api/routes/case_knowledge.py backend/app/services/ckb/publisher.py
rg -n "from app.services.ckb|from app.db.ckb_repository|case_knowledge" backend/app --glob "*.py"
rg -n "def test" backend/tests/test_ckb_storage.py
```

No tests/linters/builds executed (review-only; no code changes).

## Risks / Unknowns

- **UNKNOWN:** No executed evidence in this review that migration applies cleanly on target SQLite/Postgres and that CKB tests pass on current branch.
- **UNKNOWN:** Actual runtime behavior under concurrent publish (no crash-point tests observed/reviewed).
- **UNKNOWN:** Whether any non-app scripts/CLI import CKB modules outside `backend/app` (none found in app imports; scripts not deeply audited for imports).
- **RISK:** Broken case_knowledge router may be accidentally mounted later and fail open/closed unpredictably.
- **RISK:** Existing system-wide case isolation gap (C1 in security audit) will inherit into CKB if copied.
- **RISK:** Generic `/api/documents/render` remains an export bypass pattern.

## Minimal Closure Checklist for GATE 3 (BUILD_ONLY)

1. Add explicit CKB config flags in `Settings` (default OFF, no ACTIVE) + tests.
2. Keep router unmounted; remove/fix broken guard; add "no CKB wiring" regression test.
3. Add publish preflight gate blocking unresolved questions/conflicts/non-verified anchors.
4. Add publish lock/idempotency + previous_version_id + reconciliation + crash-point tests.
5. Add case-scope authz contract for future endpoints/jobs/CLI (deny-by-default).
6. Confirm migration + targeted CKB tests + ruff/mypy green (separately, by implementation owner).