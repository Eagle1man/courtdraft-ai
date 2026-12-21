# CKB Incremental Update Plan (design-only)

Дата: 2026-12-06  
Статус: design-only (без изменения кода/миграций/данных)  
Scope: только план инкрементального обновления CKB.  

## 0) Основание и прочитанные источники

Прочитано (фактические источники в репозитории):
- `docs/architecture.md` (контекст слоёв/ограничений; CKB-специфичных §2/§4 нет, это общий архитектурный doc).
- `docs/architecture/CASE_KNOWLEDGE_WIKI_ARCHITECTURE.md` — §§2A P0-A/P0-B/P0-D/P0-E/P0-F/P0-G, §3.1, §4, §5, §6 (использовано как "architecture §2/§4" для CKB).
- `docs/architecture/CASE_KNOWLEDGE_DATA_CONTRACT.md` — §§3.0, 3.3, 8, 9, 10, 10.3, 11, 12 (использовано как "data contract §8/§10" для CKB).
- `docs/audit/CKB_STORAGE_AUDIT.md`.
- `docs/audit/CKB_PROVENANCE_AUDIT.md`.
- `backend/app/models/ckb.py`.
- `backend/app/services/document_versions.py`.
- `backend/app/services/case_evidence_ingestion.py`.

Запрошено также: `spec §7.9`. В репозитории `docs/spec.md` / `*spec*.md` не найдено (поиск по `docs/**/spec*` пустой). Внешний spec упоминается в CKB docs как `COURTDRAFT_CASE_KNOWLEDGE_WIKI_OPENCODE_SPEC.md`, но файла в репозитории нет. Поэтому требования §7.9 не подтверждены по тексту spec; план опирается на CKB architecture/data-contract/audit артефакты и фактический код.

## 1) Baseline (CONFIRMED)

### Что уже есть
- **CKB ORM/storage слой есть, но не wired**: `backend/app/models/ckb.py` объявляет `ckb_document_versions`, `ckb_canonical_texts`, `ckb_source_spans`, `ckb_build_runs`, `ckb_wiki_versions`, `ckb_publication_pointers`, assertions/events/conflicts/questions/links/legacy_mappings. Комментарий модуля: "только storage... без API, без pipeline, без wiring in production".
- **Persisted version SSOT модель частично подготовлена (P0-A schema):** `CkbDocumentVersion` содержит `source_text_hash`, `canonical_text_hash`, `canonical_text_version`, `parser_version`, `ocr_version`, `normalization_version`, `page_map_json`, `build_input_fingerprint`, `status`; unique по `(document_id, source_text_hash, canonical_text_hash, normalization_version, parser_version)`. `CkbCanonicalText` one-to-one по `document_version_id`. `CkbSourceSpan` привязан к `case_id/document_id/document_version_id/canonical_text_version` и имеет `quote_exact/quote_normalized/quote_sha256/char_start/end/locator_hash/validation_status`.
- **In-memory version registry не SSOT (CONFIRMED):** `backend/app/services/document_versions.py` — in-memory `DocumentVersionRegistry`, без DB/pipeline wiring; пригоден только как reference/utility, не для CKB authority (совпадает с P0-A).
- **Ingestion уже делает dedupe по content hash manifest:** `CaseEvidenceIngestionService.register_upload()` считает `source_hash = sha256(data)`, ищет существующий manifest по `(case_id, source_hash)`; дубликат возвращает existing manifest (`duplicate=True`) без новой обработки/версии (`case_evidence_ingestion.py:162-206`). Для нового содержимого создаётся новый `DocumentManifest` c `document_version=1`, job, затем шаги save/extract/persist/index/finalize.
- **Persisted ingestion artifacts:** manifest/pages/spans/chunks + dual-write в `CaseEvidenceSpan` (`finalize`, строки ~748-943). Валидация integrity опциональна (`case_evidence_integrity_enabled`), пишет metadata `source_version/text_hash/integrity`; source hash/version не являются first-class колонками CKB SSOT.
- **Provenance риски (CONFIRMED, из аудита):** offsets chunking основаны на эвристическом поиске (`text.find`/cursor fallback) в ingestion/chunking path; quote может обрезаться до 2000 символов в span row при полном offset диапазоне; нет канонической DB-цепочки version/canonical text для publishable CKB anchors.
- **Публикация/atomicity контракт определён в design:** P0-D в architecture/data-contract задаёт staging -> fsync -> DB tx/lock -> atomic `CURRENT.tmp -> CURRENT` rename -> read-back verify -> DB commit -> rollback/reconciliation; DB — authority.

### Что отсутствует для incremental update
- Нет CKB build orchestrator/pipeline/publisher/query/wiring.
- Нет persisted CKB document-version/canonical-text ingestion adapter (P0-A code closure).
- Нет canonical page-map offset builder/verifier (P0-B code closure).
- Нет publish protocol implementation/lock/reconciliation (P0-D code closure).
- Нет DB миграции/применения CKB таблиц в этом плане (и не делаем).
- Нет policy owner decisions по merge/conflict/question publication blocking details.

## 2) New document version flow (design)

Цель: при загрузке новой версии документа детерминированно определить change-set и подготовить CKB build input без silent overwrite.

### 2.1 Detect change (вход)
1. **Upload identity (существующий уровень):** `(case_id, source_hash=sha256(raw bytes))` через manifest dedupe.
2. **CKB identity (новый уровень, design):** для `case_document_id` вычисляется `CkbDocumentVersion` fingerprint:
   - `source_text_hash` (hash исходного extracted source по правилу P0-A; точный источник байтов/текста фиксируется контрактом),
   - `canonical_text_hash` (hash canonical normalized text),
   - `canonical_text_version`,
   - `parser_version`,
   - `ocr_version`,
   - `normalization_version`,
   - `page_map_json` hash/structure.
3. **Классификация результата:**
   - `NOOP_DUPLICATE`: тот же raw `source_hash` в case и тот же актуальный CKB version/build input fingerprint -> не создавать новую CKB version/build.
   - `NEW_SOURCE_SAME_CANONICAL` (возможно при metadata/packaging различии, но одинаковый canonical text): новый manifest/raw record допустим по storage policy, но CKB canonical version может быть reuse; требуется owner policy (см. UNKNOWN).
   - `NEW_CANONICAL_VERSION`: изменился canonical text/hash/page map/normalization/parser/OCR result -> создать новый `ckb_document_versions` + `ckb_canonical_texts`.
   - `REEXTRACTION_VERSION`: raw тот же, но parser/ocr/normalization version изменился и canonical мог измениться -> rebuild через P0-A/P0-B, сравнить canonical hash; только при изменении canonical/anchors считать data-changing.

### 2.2 Persist version / canonical text
Для `NEW_CANONICAL_VERSION` / успешной reextraction:
- Создать `ckb_document_versions` row (append-only, immutable).
- Создать `ckb_canonical_texts` row (one-to-one by `document_version_id`, unique).
- Сохранить ordered `page_map_json` с `page_no/page_start_offset/page_end_offset/separators policy version`.
- Сохранить `build_input_fingerprint` как детерминированный hash от (`case_id`, `document_id`, `document_version_id`, `source_text_hash`, `canonical_text_hash`, `canonical_text_version`, parser/ocr/normalization versions, page_map hash).
- Статус version: `draft|verified|invalid` (per model). Verified только после P0-B verifier pass.

### 2.3 Persist/validate source spans (anchor rebinding)
- Source spans для новой version создаются только через canonical builder/verifier (P0-B). Нельзя переносить старые offsets без перепроверки.
- Для каждого span: пересчитать `quote_exact` = `canonical_text[char_start:char_end]`, `quote_sha256`, `locator_hash`, `validation_status`.
- Любая неоднозначность/вне границ/hash mismatch/page-map mismatch => `unverified|ambiguous|invalid|stale`, не publishable anchor.

### 2.4 Affected records (impact set)
Изменение document version поражает только case-scoped records, связанные с affected spans/derived records:
- `ckb_source_spans` для old document version: помечаются `stale`/неактуальными для нового build (без удаления).
- `ckb_assertion_evidence_links` / assertions, у которых evidence set потерял verified anchors или получил конфликтующие anchors.
- `ckb_event_mentions`/`ckb_events`, если mention anchor stale/invalid или время/участник извлекались из изменённого span.
- `ckb_contradictions`, где одна/обе стороны опираются на stale/invalid/superseded assertions/events.
- `ckb_questions`: создать/переоткрыть вопросы `ambiguous_anchor|source_missing|conflict_unresolved|date_missing` по affected records; закрывать только при новом verified resolution.
- Materialized wiki pages, содержащие affected record IDs/span IDs.

### 2.5 Output of version flow
Результат шага — `VersionChangeSet` (design object, не код):
- `case_id`
- `old_document_version_id` / `new_document_version_id`
- `change_type` (`noop|new_version|reextraction_changed|reextraction_noop`)
- `affected_span_ids_old`
- `rebuilt_span_ids_new`
- `unresolved_anchor_ids`
- `affected_assertion_ids`
- `affected_event_ids`
- `affected_conflict_ids`
- `affected_question_ids`
- `affected_page_kinds/page_ids`
- `input_snapshot_hash_before/after`

## 3) Dependency graph and invalidation rules

### 3.1 Dependency graph (case-scoped)

```text
CaseDocument
  -> CkbDocumentVersion (immutable)
    -> CkbCanonicalText (immutable, 1:1)
      -> CkbSourceSpan (anchor, version-bound)
        -> CkbEntityMention
        -> CkbEventMention -> CkbEvent
        -> CkbAssertionEvidenceLink -> CkbAssertion
        -> CkbContradiction (via assertions/events)
        -> CkbQuestion (via spans/assertions/events/build)
        -> Wiki page fragments (by record/span IDs)

CkbBuildRun
  -> staged/published CkbWikiVersion
    -> publication pointer CURRENT
```

Дополнительные зависимости:
- Assertion может зависеть от subject/object entity и event (`subject_entity_id`, `object_entity_id`, `event_id`).
- Event может зависеть от merge/supersede relations (`merged_into_event_id`, `supersedes_event_id`) и identity decisions.
- Contradiction зависит от left/right assertion/event.
- Question зависит от build + related assertion/event/span IDs.

### 3.2 Invalidation rules (fail-closed)

| Изменение | Invalidation |
|---|---|
| Raw file hash новый, canonical hash новый | Новая document version; old spans не переиспользуются как verified для new version; rebuild affected records. |
| Raw hash новый, canonical hash тот же | No canonical invalidation; возможен reuse CKB version после deterministic compare (owner policy). |
| Raw hash тот же, parser/OCR/normalization изменился | Reextract/rebuild candidate only; invalidate/publish only if canonical text/page map/anchors changed. |
| Span offset/quote/hash mismatch при rebind | Span `invalid/ambiguous/stale`; dependent assertions/events/conflicts/questions помечаются review-required / blocked from publication. |
| Assertion evidence anchor стал stale/invalid | Assertion не auto-publish as verified support; создать question/conflict review state; supersede/rebuild assertion in new build. |
| Event mention anchor stale/invalid | Event mention `stale` candidate; event identity/merge не пересчитывать молча; unresolved identity => question. |
| Contradiction side stale/invalid | Contradiction `open`/needs review, не auto-resolve. |
| Question unresolved | Блокирует публикацию зависимых records/pages (P0-G/data-contract §9). |
| Publication pointer/manifest mismatch | Freeze serving current ambiguous state; reconciliation required (P0-D). |

### 3.3 Case isolation invariant
Все traversal/invalidation queries обязаны фильтроваться по `case_id`. Любой record/span/version/build/wiki version без case scope match — hard error (fail-closed), не cross-case fallback.

## 4) Full rebuild vs incremental

### 4.1 Recommended mode by phase

| Mode | Когда допустим | Плюсы | Риски/ограничения |
|---|---|---|---|
| Full rebuild (prototype default) | Первый CKB prototype, малый объём case, нет доказанной anchor stability | Проще корректность, меньше риска пропустить зависимость | Дороже по CPU/времени; требует идемпотентности и deterministic manifest |
| Incremental rebuild | После закрытия P0-A/P0-B/P0-D и наличия стабильного version/anchor graph | Быстрее на новых версиях документов, меньше пересчёта | Легко пропустить скрытую зависимость; требует строгого diff/invalidation |

### 4.2 First prototype decision (design recommendation)
- **Первый prototype: full rebuild per case build**, но с инкрементальным *детектом изменений* (skip build when `input_snapshot_hash` unchanged).
- То есть "incremental trigger, full deterministic rebuild": новый upload/changed version запускает новый build run, но builder пересобирает CKB projection для case целиком из текущего source-of-truth snapshot.
- Это удовлетворяет требованию "first prototype allowed full rebuild" и снижает риск неполной инвалидации.

### 4.3 What must be true to call update incremental (real incremental mode)
Реальный incremental mode разрешён только когда выполнены все условия:
1. **P0-A closed:** persisted `ckb_document_versions/ckb_canonical_texts` используются как SSOT; нет in-memory authority.
2. **P0-B closed:** canonical page-map offsets детерминированы; нет `text.find`+cursor fallback для publishable anchors; verifier fail-closed.
3. **P0-D closed:** atomic publish + unique current + lock/idempotency + reconciliation tests.
4. **Stable dependency graph:** assertions/events/conflicts/questions/wiki fragments имеют явные ссылки на `source_span_id`/record IDs/version/build IDs.
5. **Deterministic input snapshot:** `input_snapshot_hash` считается только из case-scoped versioned inputs (sorted IDs/hashes/versions).
6. **Idempotent rebuild:** повтор того же build input даёт тот же staged manifest/checksums или no-op.
7. **No replace-for-case in CKB truth:** append-only/supersession, без delete+insert истории.
8. **Impact completeness tests:** new version/changed quote/OCR update/partial failure доказаны тестами.
9. **Owner decisions fixed:** merge/conflict/question blocking and publish policy.

## 5) Diff generation (new/changed/superseded/conflicts/questions)

### 5.1 Diff inputs
- Previous published snapshot: `CkbWikiVersion` (`is_current=true`, `publication_status=published`) + manifest/checksum/page index + build run.
- New staged build: new `CkbBuildRun` + staged `CkbWikiVersion` + materialized page set in staging.

### 5.2 Diff levels
1. **Input diff (cheap):** compare sorted `document_version_ids` + source/canonical hashes/page-map hashes.
2. **Anchor diff:** old vs new spans by logical locator (`document_id`, `page_no/paragraph_no`, normalized locator key, quote hash) but bound to new version; classify `unchanged|moved|changed|new|missing|ambiguous`.
3. **Record diff:** assertions/events/conflicts/questions by deterministic business key:
   - assertion key candidate: `(case_id, assertion_type, subject_norm, predicate_norm, object_norm, time_scope_norm, polarity, modality)` + evidence signature;
   - event key: existing deterministic exact-key rule (P0-G) only;
   - conflict key: `(case_id, contradiction_type, left_ref, right_ref, context_signature)`;
   - question key: `(case_id, question_type, blocking_subject_ref, normalized_question_text)`.
4. **Page diff:** compare rendered page checksums/paths from `page_index_json`.

### 5.3 Diff output contract (design)
`CkbBuildDiff`:
- `new_records`: record IDs present only in staged build.
- `changed_records`: same logical key, changed payload/evidence/status.
- `superseded_records`: old published record replaced by new record (explicit link).
- `unchanged_records`: same logical key + same evidence/hash.
- `new_conflicts` / `resolved_or_superseded_conflicts` / `unresolved_conflicts`.
- `new_questions` / `reopened_questions` / `resolved_questions`.
- `affected_pages`: added/changed/removed pages by path + checksum.
- `risk_flags`: ambiguous anchors, missing canonical text, stale evidence, unresolved conflicts/questions.

### 5.4 Presentation rule
Diff публикуется как machine-readable manifest section + human-readable wiki/report page, но source of truth остаётся DB build/version records. Нельзя выводить "changed" только по тексту Markdown без record-level причины.

## 6) Supersession / append-only (no history deletion)

### 6.1 Rules
- **No physical delete** for CKB history tables (`document_versions`, `canonical_texts`, `source_spans`, `assertions`, `events`, `conflicts`, `questions`, `build_runs`, `wiki_versions`, publication pointers history/audit where applicable).
- Новая версия факта/события/конфликта = новая row + явная связь supersession.
- Старые rows остаются queryable по `wiki_version_id/build_id/history`.
- Correction: `review_status=rejected` или `superseded` + новая assertion; не silent mutation published truth.

### 6.2 Existing model support / gaps
Поддержано уже:
- `CkbAssertion.supersedes_assertion_id` / `superseded_by_assertion_id`.
- `CkbEvent.supersedes_event_id` / `merged_into_event_id` + `CkbEventIdentityDecision` (append-only by design).
- `CkbWikiVersion.previous_version_id`, `is_current`, `publication_status`.
- `CkbPublicationPointer.current_wiki_version_id`.

Gaps (design): нет явных supersession полей для `CkbConflict`/`CkbQuestion`/`CkbSourceSpan` (кроме status). Для incremental mode нужно договориться: либо добавить поля в будущей миграции (вне этого плана реализации), либо моделировать supersession через build/version status + relation tables. До owner/DB decision — использовать append-only build snapshots и status transitions, не удаляя rows.

## 7) Atomic publication and rollback for incremental build

Следовать P0-D (architecture §2A/§4, data-contract §10.3).

### 7.1 Publish sequence
1. Построить build run (`ckb_build_runs`) и staged artifacts (DB rows + staging snapshot dir `.../<case_id>/.staging/<wiki_build_id>/`).
2. Записать snapshot files + manifest/checksums/page index; fsync files/dir.
3. Валидировать staged DB+files: case scope, hashes, P0-B anchors, P0-G gates, no unresolved blockers for dependent publish.
4. Открыть DB transaction: получить publish lock/idempotency (`publish:{case_id}` / `ckb_publication_pointers.publish_lock_token` + `publish_idempotency_key`), проверить отсутствие конфликтующего current publish.
5. Записать/обновить `ckb_wiki_versions` как `validated/publish_pending` (staged state), не переключая current.
6. Атомарно переключить FS pointer `CURRENT.tmp -> CURRENT` (same volume). Если rename не атомарен/не поддержан — fail build, no publish.
7. Read-back verify: CURRENT -> manifest -> checksums/page hashes -> DB version.
8. Commit DB tx: `ckb_wiki_versions` published/current, previous current -> superseded, `ckb_publication_pointers.current_wiki_version_id` обновлён, audit event записан.
9. Post-commit reconciliation no-op.

### 7.2 Rollback
- **Fail before rename:** rollback DB tx; mark build/version failed/partial; staging remains quarantined for debug; CURRENT unchanged.
- **Fail after rename before DB commit:** restore previous CURRENT, rollback DB tx, mark build failed; do not mark new version published.
- **Fail after DB commit:** reconciliation by DB committed current as authority; if FS mismatch, freeze serving ambiguous state and require repair.
- **Data rollback policy:** preferred soft rollback = switch pointer to previous published version (if checksums valid). Schema downgrade not part of runtime rollback.

### 7.3 Incremental-specific publish rule
Incremental build публикует только **целый новый immutable snapshot** (полный snapshot version), а не частичный in-place patch текущего snapshot. Incremental относится к вычислению change-set/build work, не к частичной публикации файлов.

## 8) Idempotency, concurrency, case isolation

### 8.1 Idempotency keys
- Upload/manifest dedupe: existing `(case_id, source_hash)` in manifests + CKB version unique key.
- Build run: `ckb_build_runs` unique `(case_id, idempotency_key)`; idempotency key = hash of (`case_id`, mode, input_snapshot_hash, builder/component versions, policy version).
- Publish: `ckb_publication_pointers.publish_idempotency_key` + lock token; повтор того же publish request после success = no-op.
- Materialization: deterministic file names/order/content checksums for same input snapshot.

### 8.2 Concurrency
- **One active build per case (design rule):** before build create/claim active run; enforce via DB uniqueness/lease pattern (current model has no explicit active unique constraint except idempotency key; needs implementation decision in code phase).
- **One active publish per case:** lock in `ckb_publication_pointers` within DB tx; partial unique index on `ckb_wiki_versions(case_id)` where `is_current=true and publication_status='published'` prevents two current published rows.
- **Optimistic concurrency for SQLite:** use short tx + compare-and-set updates; on conflict return retryable conflict error.
- **Postgres:** same logical contract; may use row lock on pointer row, but contract must stay portable.

### 8.3 Case isolation
- Mandatory `case_id` in every CKB service method/query/job payload.
- All selects/updates/deletes include `case_id` and join/verify same-case ownership for related IDs.
- No global lookup by hash/span/document/version without case scope in CKB path.
- Link creation must validate that both ends belong to same `case_id`.
- Publish/read paths use `case_id`-scoped pointer/current version only.
- Audit/log payloads contain IDs/status/hashes/counts only (no PII/document text).

## 9) Tests (design matrix)

| ID | Scenario | Setup | Expected result |
|---|---|---|---|
| T1 | New document version | Upload same case doc with changed bytes/content | New manifest/version path detected; new `ckb_document_version`+`ckb_canonical_text` created; affected spans rebuilt; old assertions/events remain in history, impacted ones superseded/reviewed; diff shows new/changed records. |
| T2 | Changed quote / anchor drift | Same logical doc but extracted text shifts offsets; quote no longer matches old offsets | P0-B verifier marks old anchor stale/invalid for new version; no silent rebind by `text.find` fallback; dependent records get question/review; publish blocked for affected unresolved anchors. |
| T3 | OCR update | Same source image/PDF scan, OCR version changes text | Reextraction creates candidate version; if canonical hash/page map changed => new version + impact rebuild; if unchanged => no-op; OCR version recorded. |
| T4 | Partial failure mid-build | Failure after staging rows/files but before publish commit/rename (and separate case after rename before commit) | No current pointer switch on first case; previous CURRENT served. On second case restore previous CURRENT + rollback DB tx + build marked failed. No history deletion. |
| T5 | Duplicate hash upload | Upload identical bytes twice for same case | Second upload returns duplicate/no-op; no new CKB build/version unless policy requires metadata-only rebuild; idempotent result. |
| T6 | Duplicate hash different case | Same bytes uploaded to another case | Case-isolated manifest/version/build; no cross-case reuse of CKB records/pointers. |
| T7 | Rollback to previous published version | Publish v2, detect bad verification/reconciliation | Pointer switches back to v1 only if v1 checksums valid; v2 remains stored as failed/rolled_back/superseded history; no row deletion. |
| T8 | Concurrent build same case | Two build requests same input_snapshot_hash | One active/build record wins; other gets no-op/already-running/already-built by idempotency key. |
| T9 | Concurrent build different cases | Parallel builds | No lock contention beyond case scope; isolated snapshots/pointers. |
| T10 | Concurrent publish same case | Two publish attempts same build | Single current published version; second is idempotent no-op or conflict without corruption. |
| T11 | Re-run same build input | Same case/doc versions/component versions | Same `input_snapshot_hash` => no-op or identical staged manifest/checksums. |
| T12 | Supersession correctness | Corrected assertion/event after new version | Old row kept; new row linked via supersedes fields; wiki diff shows superseded/changed; history query returns both. |

Минимальные test types для реализации позже: unit (hash/fingerprint/diff key), integration (DB tx publish/rollback), migration/schema tests (SQLite+Postgres), failure-injection for rename/commit crash points.

## 10) What cannot be implemented until P0-A/B/D and owner decisions

### Blocked by P0-A (persisted version/canonical SSOT)
- Любая production incremental CKB build, использующая version identity.
- Надёжный diff по canonical text/page map.
- Persisted reextraction comparison (same raw, changed parser/OCR/normalization).

### Blocked by P0-B (exact offsets/fail-closed anchors)
- Verified anchor rebinding для new document versions.
- Safe invalidation/supersession на уровне source spans/quotes.
- Automatic publish eligibility for records with evidence anchors.

### Blocked by P0-D (atomic publication/rollback)
- Safe publication of incremental snapshots.
- CURRENT pointer switch, reconciliation, crash recovery.
- Rollback to previous snapshot with operational guarantees.

### Blocked by owner decisions / policy
- Что считать "same logical document" при одинаковом имени но разных bytes/source_hash (new version chain vs separate document).
- Policy для `same raw hash, changed OCR/parser result`: auto reextract or manual trigger.
- Merge policy beyond deterministic exact-key (P0-G says only exact-key + provenance-complete).
- Conflict resolution workflow and who can mark resolved.
- Whether unresolved questions block only dependent pages/records or whole-case publication.
- Retention/quarantine for staging snapshots and rolled-back builds.
- Auth/case-access hardening mode for shared/LAN (P0-E related).

## 11) Risks

- **HIGH:** Non-atomic/partial publication can expose mixed snapshot (P0-D open in code).
- **HIGH:** Offset drift from legacy `text.find`/cursor fallback can create false unchanged/changed anchors (P0-B open).
- **HIGH:** No persisted canonical SSOT means incremental diff would be guesswork (P0-A open).
- **MEDIUM:** CKB models exist but no migration/wiring/runtime path; plan may drift during implementation.
- **MEDIUM:** `ckb_document_versions` unique key excludes `ocr_version` and page-map hash; may miss reextraction identity differences unless fingerprint rules are explicit.
- **MEDIUM:** No explicit active-build uniqueness in schema; concurrent builds can race without lease/unique guard.
- **MEDIUM:** Contradiction/question supersession fields are absent; history may rely on status/build snapshots only.
- **MEDIUM:** Case isolation partly application-level in legacy tables; CKB path must not reuse unsafe global lookups.
- **LOW:** Duplicate/conflicting index patterns in legacy schema increase migration noise; CKB additive migration must stay minimal.

## 12) UNKNOWN

- Текст внешнего spec `COURTDRAFT_CASE_KNOWLEDGE_WIKI_OPENCODE_SPEC.md` (включая §7.9) отсутствует в репозитории.
- Применены ли CKB ORM модели как миграции в реальной БД (в репозитории виден только ORM слой; migration presence not confirmed here).
- Есть ли существующий CKB build worker/service за пределами прочитанных файлов (по baseline — не wired; полный поиск не выполнялся).
- Точный owner policy для same-name/different-hash document reupload.
- Ожидаемый объём кейса и latency budget для full rebuild vs incremental.
- Нужен ли cross-case dedupe/reference для identical evidence blobs (по умолчанию для CKB следует считать нет).
- Формат CURRENT pointer на Windows/Linux и поддержка atomic rename на целевом FS.
- Какой snapshot storage root будет каноническим (`data/ckb/...` предлагается design docs, не подтверждено кодом).

## 13) Acceptance criteria

1. Документ существует только как `docs/design/CKB_INCREMENTAL_UPDATE_PLAN.md`; код/миграции/данные не изменены.
2. Описан flow новой версии документа: detect change -> persist version/canonical text -> validate/rebind spans -> compute affected assertions/events/conflicts/questions.
3. Описан dependency graph и правила invalidation от source span/document version до wiki pages.
4. Зафиксировано правило: первый prototype допускает full rebuild; перечислены условия, когда можно называть режим incremental.
5. Описан diff контракт: new/changed/superseded records, conflicts, questions, affected pages.
6. Зафиксирован append-only/supersession подход без удаления истории.
7. Описана атомарная публикация и rollback по P0-D, включая crash points.
8. Описаны idempotency/concurrency/case isolation механизмы и инварианты.
9. Дана test matrix для new version, changed quote, OCR update, partial failure, duplicate hash, rollback, concurrency.
10. Явно перечислены блокеры P0-A/P0-B/P0-D и owner decisions.
11. Все непроверенные пункты вынесены в UNKNOWN, без подмены фактов догадками.
