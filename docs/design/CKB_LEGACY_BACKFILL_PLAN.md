# CKB Legacy Backfill Plan (design-only)

Дата: 2026-12-06  
Статус: design-only (без реализации, без миграций данных, без изменения runtime-кода)  
Scope: детерминированный one-way backfill legacy provenance/evidence/fact/event данных в CKB storage contract.

## 0. Основание и границы

Источники (read-only):
- `docs/architecture/CASE_KNOWLEDGE_DATA_CONTRACT.md` §3.0, §3.3, §12A
- `docs/audit/CKB_PROVENANCE_AUDIT.md`
- `docs/audit/CKB_STORAGE_AUDIT.md`
- `backend/app/models/entities.py` (legacy: `DocumentPage`, `DocumentSpan`, `CaseEvidenceSpan`, `CaseFact`, `CaseFactEvidenceLink`, `CaseEvent`, `CaseEventMention`, `CaseContradiction`)
- `backend/app/models/ckb.py` (target: `CkbDocumentVersion`, `CkbCanonicalText`, `CkbSourceSpan`, `CkbAssertion*`, `CkbEvent*`, `CkbContradiction`, `CkbLegacyMapping` и др.)
- `backend/app/ingestion/chunking.py` (drift: `text.find` + cursor fallback)
- `backend/app/verification/source_span_resolver.py` (diagnostic matcher, не used in ingestion)
- `backend/app/services/document_versions.py` (in-memory registry; forbidden as CKB SSOT)
- `backend/app/services/case_evidence_ingestion.py` (legacy ingest/manifest/span/page build)

Жёсткие ограничения:
- Только этот документ. Код/миграции/данные не меняются.
- Без git/network. Без PII в логах/артефактах плана.
- CKB default OFF; backfill не включает feature flag и не публикует CKB.
- No dual-write. No silent overwrite legacy. CKB SSOT только там, где это разрешено §12A.
- In-memory `DocumentVersionRegistry` и `text.find`+cursor fallback запрещены как verified/publishable SSOT.
- Fail-closed: при сомнении статус `unverified|ambiguous|invalid|stale`, не `verified`.

## 1. Целевое отображение legacy -> CKB

### 1.1 Матрица источников и целей (P0-C)

| Legacy source | CKB target | Режим | SSOT после backfill | Комментарий |
|---|---|---|---|---|
| `DocumentManifest` + `CaseDocument` + `DocumentPage` | `ckb_document_versions`, `ckb_canonical_texts` | one-way import/build | CKB version/canonical SSOT = `ckb_document_versions`/`ckb_canonical_texts` (P0-A) | Legacy документы/manifest остаются legacy SSOT метаданных файла; canonical text/version для CKB — только CKB. |
| `DocumentSpan` | `ckb_source_spans` (+ mapping) | one-way import/projection | Publishable anchor SSOT = `ckb_source_spans`; legacy span SSOT = `DocumentSpan` | Legacy span не переписывается. CKB span получает validation_status по результату deterministic verification. |
| `CaseEvidenceSpan` | `ckb_source_spans` (+ mapping) | one-way import/projection/bridge | Publishable anchor SSOT = `ckb_source_spans`; trace evidence SSOT = `CaseEvidenceSpan` | Используется как bridge для trace/fact links; при конфликте с DocumentSpan не "чинит" silently. |
| `CaseFact` | `ckb_assertions` (+ mapping) | adapter-read/import candidate | CKB assertions SSOT = `ckb_assertions` (только для импортированных CKB rows) | No dual-write. Legacy `CaseFact` не удаляется и не считается автоматически эквивалентом CKB assertion. |
| `CaseFactEvidenceLink` | `ckb_assertion_evidence_links` (+ mapping) | one-way import | CKB SSOT = `ckb_assertion_evidence_links` | Создаётся только если assertion и source_span успешно замаплены и проходят проверки совместимости case/document. |
| `CaseEvent` | `ckb_events` (+ mapping) | bridge candidate, explicit | Published CKB events SSOT = `ckb_events` | Без silent bidirectional sync. Импорт только с provenance и lifecycle mapping. |
| `CaseEventMention` | `ckb_event_mentions` (+ mapping) | bridge candidate, explicit | Published CKB mentions SSOT = `ckb_event_mentions` | Сохраняем legacy mention ID в mapping/provenance_json. |
| `CaseContradiction` | `ckb_contradictions` (+ mapping) | bridge candidate, explicit | Published CKB contradictions SSOT = `ckb_contradictions` | Только если обе стороны можно безопасно отнести к CKB assertions/events; иначе unresolved question/gap record в отчёте backfill, не публикация. |
| `CaseDispute` | не импортируется как CKB truth | adapter-read/context only | Existing `CaseDispute` SSOT | §12A: forbidden duplicate CKB dispute truth. |
| `CasePartyPosition` | не импортируется как CKB truth | adapter-read only | Existing source SSOT outside CKB | §12A: forbidden duplicate until owner decision. |

### 1.2 Что создаём в CKB

Минимальный P0 backfill (без owner decisions) создаёт только:
- `ckb_document_versions`
- `ckb_canonical_texts`
- `ckb_source_spans`
- `ckb_legacy_mappings`

Опциональный phase-later backfill (после решения по shape/merge policy, но с детерминированным импортом) может создавать:
- `ckb_assertions` из `CaseFact` (только как imported projection с `truth_status=UNDETERMINED`, `review_status=pending|needs_review`, `verification_status` по evidence)
- `ckb_assertion_evidence_links`
- `ckb_events` / `ckb_event_mentions` из legacy event tables
- `ckb_contradictions` только при полной ссылочной разрешимости

`ckb_build_runs`/`ckb_wiki_versions` backfill не создаёт как published wiki. Backfill-run фиксируется отдельным run manifest (см. §6).

## 2. Детерминированный canonical text builder и page map

### 2.1 Вход

Для каждого `case_document_id` (и/или manifest) выбирается детерминированный snapshot:
- `DocumentPage` rows для документа, отфильтрованные по выбранному manifest scope (см. §4.4).
- Порядок страниц: `page_number ASC, id ASC`.
- Нормализация текста страницы: **не пере-извлекать** из файлов; использовать уже сохранённый `DocumentPage.text` как source input для canonical builder, но фиксировать `source_text_hash` от детерминированно собранного raw page-join payload.
- `normalization_version` фиксирован константой backfill (например `ckb_norm_v1`) и записывается в version/canonical rows.

### 2.2 Алгоритм canonicalization (P0-B)

1. Собрать ordered pages: `P1..Pn`.
2. Для каждой страницы взять `page_text = page.text or ""` (без изменения содержимого).
3. Построить canonical text конкатенацией:
   - `prefix = ""`
   - для page `i` (1-based in ordered list): добавить `page_text`; если не последняя — добавить separator `\n\n[[CKB_PAGE_BREAK:{page_no}]]\n\n`.
4. Построить `page_map_json` (ordered list), для каждой страницы:
   - `page_no`
   - `page_id` (legacy DocumentPage.id)
   - `page_label`
   - `page_start_offset` (offset в canonical_text)
   - `page_end_offset` (offset конца page_text в canonical_text, exclusive)
   - `separator_after` (bool)
   - `separator_start_offset` / `separator_end_offset` (если separator есть)
   - `source_char_start` / `source_char_end` из `metadata_json` если есть (diagnostic only)
   - `offsets_available` / `bbox_available` из metadata
5. Вычислить:
   - `canonical_text_hash = sha256(canonical_text_utf8)`
   - `source_text_hash = sha256(source_payload_utf8)` где `source_payload` — детерминированный JSON/concatenation из `(case_id, document_id, manifest_id, page_id, page_number, page_text_hash, page_text)` в том же порядке.
   - `canonical_text_version = "{normalization_version}:{canonical_text_hash}"`
   - `build_input_fingerprint = sha256(case_id|document_id|source_text_hash|canonical_text_hash|normalization_version|parser_version|ocr_version|"")`.
6. Сохранить `ckb_document_versions` + `ckb_canonical_texts` в одной транзакции.

### 2.3 Правила drift / text.find fallback / OCR bbox

| Ситуация | Поведение | Статус/результат |
|---|---|---|
| `DocumentPage` отсутствуют, но есть legacy text/document metadata | Не строить "угаданный" canonical text из недостоверных источников | version не создаётся; backfill item = `invalid/missing_pages`; publishable anchors не создаются |
| `page_map_json` не построен / offsets не вычислены | Fail-closed | `ckb_document_versions.status != verified`; spans не публикуемые |
| Legacy span имеет `char_start/end` и quote | Проверить `canonical_text[char_start:char_end] == quote_exact_candidate` и hash | только при точном совпадении возможен `verified` (при прочих валидных условиях) |
| Legacy span quote обрезан (`DocumentSpan.quote` до 2000) / длина не совпадает с offsets | Не считать verified; попытка deterministic recovery только если диапазон внутри страницы и slice даёт полный текст | обычно `invalid`/`unverified`; не публиковать |
| Offsets отсутствуют/вне границ/пересекают page separator некорректно | Не использовать `text.find` для verified | `invalid` или `ambiguous` |
| `text.find` дал бы позицию (diagnostic) | Разрешено только как diagnostic/import hint в отчёте или metadata backfill tool, **не** как запись verified span | CKB span `validation_status=unverified`, `validator=legacy_text_find_hint_v1`, `anchor_confidence` низкая |
| Несколько совпадений quote в canonical text | Не выбирать автоматически | `ambiguous` |
| OCR использовался, bbox отсутствует | Это допустимо для text anchor; bbox не выдумывать | span может быть `verified` только по текстовым offsets+quote; `bbox_json=null` |
| OCR confidence низкая/страница помечена needs_review | Не повышать trust | `anchor_confidence` ограничить, validation_status не выше `unverified` без точной offset/quote проверки |
| DocumentPage metadata содержит offsets, но они расходятся с вычисленным page_map | page_map из canonical builder — SSOT; legacy offsets только diagnostic | расхождение фиксируется в отчёте, статус версии/якорей fail-closed |

### 2.4 Deterministic verifier для legacy span

Для каждого кандидата:
1. Нормализовать quote в `quote_normalized` по нормализатору CKB (версия нормализации фиксирована).
2. Проверить границы offsets относительно canonical_text и page_map.
3. Вычислить `recomputed = canonical_text[char_start:char_end]`.
4. Вычислить `quote_sha256 = sha256(recomputed_utf8)`.
5. Сравнить:
   - `recomputed == quote_exact`
   - stored/expected hash совпадает
   - page_no соответствует page_map диапазону
6. Результат:
   - exact pass => `verified`
   - mismatch/obscured/truncated/unknown => `invalid` или `unverified`
   - multiple candidate positions без offsets => `ambiguous`
   - missing canonical/page map/version/hash => `stale`/`invalid` (не verified)

`source_span_resolver.resolve_span()` может использоваться только в диагностическом отчёте (dry-run) для классификации причин расхождений; его результат не повышает статус до verified.

## 3. Mapping table и правила one-way import

### 3.1 `ckb_legacy_mappings`

Использовать существующую таблицу `ckb_legacy_mappings` (`backend/app/models/ckb.py`).

Ключ идентификации mapping (логический):
- `case_id`
- `legacy_table`
- `legacy_id`
- `ckb_table`
- `ckb_id`
- `mapping_type`

Рекомендуемые `mapping_type` значения (string, deterministic):
- `import_version`
- `import_canonical_text`
- `import_source_span`
- `import_assertion`
- `import_assertion_evidence_link`
- `import_event`
- `import_event_mention`
- `import_contradiction`
- `diagnostic_skip` (только в отчёте; не обязательно писать в БД)

Обязательные правила:
- Mapping пишется только после успешной записи CKB row (в той же транзакции).
- Mapping не даёт права перезаписывать legacy row.
- Повторный запуск читает mapping и пропускает уже импортированное (idempotency).
- Для одного legacy row допускается несколько mapping rows только если они в разные CKB targets/types и это явно отражено в плане (например `DocumentSpan -> ckb_source_spans` и diagnostic relation). Для primary import — один active mapping на `(case_id, legacy_table, legacy_id, ckb_table, mapping_type)`.

### 3.2 One-way import / no dual-write

- Legacy таблицы читаются только SELECT.
- CKB таблицы получают только INSERT новых rows (или upsert только по детерминированному natural key backfill-run, если принято отдельно; по умолчанию избегать upsert).
- Запрещено:
  - обновлять `DocumentSpan`/`CaseEvidenceSpan`/`CaseFact`/`CaseEvent*` данными из CKB;
  - писать CKB IDs обратно в legacy rows;
  - синхронизировать статусы в обе стороны.

## 4. Идемпотентность, resume, partial failure, rollback, case isolation

### 4.1 Идемпотентность

Идемпотентность достигается комбинацией:
- deterministic natural keys / fingerprints:
  - version: `(document_id, source_text_hash, canonical_text_hash, normalization_version, parser_version)` + unique constraint уже в schema
  - canonical text: `document_version_id` unique
  - source span: deterministic `locator_hash` (см. ниже) + unique business key в backfill logic
  - mapping: unique constraint в `ckb_legacy_mappings`
- проверка existing mapping перед импортом
- запись "backfill checkpoint" как артефакт отчёта (JSON/CSV) вне БД или как CKB build-run record в состоянии failed/partial (без publish)

Рекомендуемый deterministic `locator_hash` для imported spans:
`sha256(case_id|document_version_id|canonical_text_version|page_no|char_start|char_end|quote_sha256|source_kind|legacy_table|legacy_id)`.

### 4.2 Resume

Backfill запускается по case_id батчами:
- unit of work = один case (или один document version внутри case).
- порядок: `cases.id ASC` / `documents.id ASC` / `pages.page_number ASC` / legacy row `created_at,id` deterministic.
- checkpoint хранит: `case_id`, last successful entity type, last successful legacy id, counters, error summary.
- resume пропускает rows, для которых уже есть mapping нужного `mapping_type`.

### 4.3 Partial failure

- Ошибка на одном legacy row: не валить весь case; пометить row как `failed` в отчёте, продолжать следующий row.
- Ошибка на version/canonical text для документа: все зависимые spans этого document_version помечаются `blocked_by_version` в отчёте и не импортируются как verified.
- Ошибка на записи mapping после CKB row: транзакция откатывается (row+mapping вместе) => нет orphan mapping.
- Ошибка валидации: импорт допускается только в fail-closed виде (`unverified/ambiguous/invalid/stale`) или как skip; по умолчанию skip для structural invalid.

### 4.4 Rollback

Поскольку это design-only план, rollback выполняется только вручную/скриптом в тестовой БД по mapping/run scope:
- идентифицировать строки по `ckb_legacy_mappings.case_id` и `mapping_type`/`legacy_table`/time window backfill-run.
- удалять только CKB rows, на которые ссылаются mapping rows данного backfill-run.
- порядок удаления обратный зависимостям: links/mentions -> assertions/events -> source_spans -> canonical_texts -> document_versions -> mappings.
- legacy данные не трогаются.
- перед удалением сделать dry-run count report.

### 4.5 Case isolation

- Все SELECT/INSERT включают `case_id`.
- Запрещены global lookups без case scope (`find_by_sha256`-style режимы недопустимы для CKB backfill).
- Любой join/resolve между legacy и CKB проверяет совпадение `case_id`.
- Mapping unique key включает `case_id`.
- Backfill runner принимает явный `--case-id` или детерминированный список case_id; cross-case batch не смешивает транзакции.

## 5. Fail-closed статусы и политика публикации

### 5.1 Статусы

`ckb_source_spans.validation_status`:
- `verified` — offsets/page_map/hash/quote_exact пересчитаны и совпали; version/canonical валидны.
- `unverified` — данных недостаточно или использован только diagnostic hint (включая legacy text.find hint); не publishable.
- `ambiguous` — несколько возможных привязок или конфликт page/offset кандидатов.
- `invalid` — нарушены границы, quote mismatch, обрезанный quote без восстановления, неверный page range.
- `stale` — версия/canonical hash/normalization mismatch, source changed, missing version linkage.

`ckb_document_versions.status`:
- `verified` — canonical/page_map/hash/normalization presence валидны.
- `draft` — построено, но есть неполные provenance условия (например OCR uncertainty) и не подтверждено.
- `invalid` — отсутствуют обязательные поля/страницы/маппинг.

### 5.2 Что не публикуется

Не публикуется и не считается publishable evidence:
- любой span не `verified`;
- span без `document_version_id`/`canonical_text_version`/`quote_exact`/`quote_sha256`;
- span, чей `ckb_document_versions.status != verified`;
- assertions/events, у которых нет полного verified evidence chain по политике CKB;
- результаты, полученные через `text.find` fallback, fuzzy match, manual guess, truncated quote recovery без точного подтверждения;
- любые CKB wiki pages/versions (`is_current/published`) — backfill не публикует wiki.

## 6. Порядок миграции на тестовой БД, dry-run, counts, verification queries

### 6.1 Порядок (тестовая БД)

1. **Preflight (read-only):**
   - проверить наличие CKB таблиц (`ckb_*`, включая `ckb_legacy_mappings`).
   - проверить feature flag `CASE_KNOWLEDGE_WIKI_ENABLED=false`.
   - снять baseline counts по legacy таблицам и существующим CKB rows.
2. **Dry-run (no writes):**
   - построить canonical texts/page maps в памяти процесса backfill;
   - прогнать verifier для spans/facts/events;
   - сформировать отчёт counts + reasons.
3. **Migration transaction policy:**
   - schema migration отдельно (вне этого плана, уже должна существовать);
   - data backfill выполнять отдельным job/script в тестовой БД.
4. **Apply pass 1 (versions/canonical):** import `DocumentPage` -> versions/canonical + mappings.
5. **Apply pass 2 (source spans):** import `DocumentSpan` then `CaseEvidenceSpan` (или детерминированно по документу) -> `ckb_source_spans` + mappings.
6. **Apply pass 3 (optional bridges):** facts/events/mentions/contradictions only if enabled by explicit mode.
7. **Post-checks:** counts, integrity verification queries, spot-check audit report.
8. **Rollback rehearsal:** на копии тестовой БД удалить imported rows по mappings и убедиться, что legacy untouched.

### 6.2 Dry-run артефакты

Dry-run должен выдавать machine-readable отчёт (JSON) + краткий summary (Markdown) без PII:
- totals by case/document
- candidate/imported/skipped/failed counts by entity
- skip reasons taxonomy
- validation_status distribution
- hash/page-map coverage
- list of legacy IDs only (UUID), без quote/text payload

### 6.3 Counts (минимум)

Legacy counts:
- `case_documents`, `document_manifests`, `document_pages`, `document_spans`, `case_evidence_spans`, `case_facts`, `case_fact_evidence_links`, `case_events`, `case_event_mentions`, `case_contradictions`

CKB counts:
- `ckb_document_versions`, `ckb_canonical_texts`, `ckb_source_spans`, `ckb_assertions`, `ckb_assertion_evidence_links`, `ckb_events`, `ckb_event_mentions`, `ckb_contradictions`, `ckb_legacy_mappings`

Control counts:
- legacy rows with mapping / without mapping / skipped by reason
- spans by `validation_status`
- versions by `status`
- orphan CKB rows without mapping (should be zero for backfill scope)

### 6.4 Verification queries (test DB, SQL templates)

Примеры проверок (адаптировать под диалект SQLite/PostgreSQL):

```sql
-- 1) Orphan mappings (CKB row missing)
-- выполнить по каждому ckb_table через join; ожидание: 0

-- 2) CKB source spans without version/canonical
SELECT COUNT(*) FROM ckb_source_spans s
LEFT JOIN ckb_document_versions v ON v.id = s.document_version_id
LEFT JOIN ckb_canonical_texts t ON t.document_version_id = v.id
WHERE v.id IS NULL OR t.id IS NULL;

-- 3) Verified spans must have offsets/hash/text
SELECT COUNT(*) FROM ckb_source_spans
WHERE validation_status = 'verified'
  AND (char_start IS NULL OR char_end IS NULL OR char_end <= char_start
       OR quote_exact = '' OR quote_sha256 = '' OR canonical_text_version = '');

-- 4) Verified spans must reference verified version
SELECT COUNT(*) FROM ckb_source_spans s
JOIN ckb_document_versions v ON v.id = s.document_version_id
WHERE s.validation_status = 'verified' AND v.status <> 'verified';

-- 5) Duplicate mapping for same legacy row/type
SELECT case_id, legacy_table, legacy_id, ckb_table, mapping_type, COUNT(*)
FROM ckb_legacy_mappings
GROUP BY case_id, legacy_table, legacy_id, ckb_table, mapping_type
HAVING COUNT(*) > 1;

-- 6) Case isolation mismatch
SELECT COUNT(*) FROM ckb_source_spans s
JOIN ckb_document_versions v ON v.id = s.document_version_id
WHERE s.case_id <> v.case_id;

-- 7) Backfill coverage (example for document_spans)
SELECT COUNT(*) FROM document_spans ds
LEFT JOIN ckb_legacy_mappings m
  ON m.legacy_table = 'document_spans' AND m.legacy_id = CAST(ds.id AS TEXT) AND m.case_id = ds.case_id
WHERE m.id IS NULL;
```

Дополнительно (application-level verification script): recompute quote by offsets from `ckb_canonical_texts.canonical_text` and compare with `quote_exact` + `quote_sha256` for all imported spans.

## 7. Что нельзя делать без owner decisions

Без owner decisions (D-004..D-013) запрещено:
- финализировать mapping legacy facts/positions/disputes в финальную бизнес-таксономию assertions (D-004).
- выполнять probabilistic merge/dedupe событий/утверждений/сущностей; только exact deterministic mapping где безопасно (D-005).
- поднимать `truth_status` выше `UNDETERMINED` автоматически (D-006).
- auto-resolve contradictions/disputes (D-007).
- auto-supersede/assert lifecycle beyond explicit imported provenance metadata (D-008).
- показывать пользователю missing-evidence/gap claims как продуктовый вывод (D-009).
- auto-promote review statuses (D-010).
- любой non-dev/shared exposure без case-scope authz/PII-safe audit (D-011).
- делать credibility/benchmark claims по результатам backfill (D-012).
- считать окружение production-like/shadow-ready (D-013).

Блокеры hard-stop:
- D-014 (shared/multi-user before authz+PII gates) — запрещено.
- D-015 (prod CKB before gates) — запрещено.

Практическое следствие: backfill implementation PR (будущий) ограничивается P0-A/B/C storage import + dry-run/report; bridge для facts/events/contradictions включается только отдельными флагами режима и не публикует данные.

## 8. Тестовый план для backfill (unit/integration)

### 8.1 Unit tests (будущие)

1. **Canonical builder deterministic**
   - same pages input => same canonical_text/page_map/hash.
   - page order `page_number ASC, id ASC` respected.
   - separator/page boundaries reflected in page_map.

2. **Page map offsets**
   - `page_start/end` match actual slices in canonical text.
   - separator offsets present and excluded from page text ranges.

3. **Span verifier pass/fail**
   - exact offset+quote => `verified`.
   - truncated quote (2000) => `invalid` or `unverified` (no verify).
   - offset mismatch but unique text.find diagnostic => remains `unverified` (diagnostic only).
   - multiple candidates => `ambiguous`.
   - out-of-bounds / separator-crossing / missing page_map => `invalid`.
   - hash mismatch / normalization mismatch => `stale` or `invalid`.

4. **Legacy mapping idempotency**
   - same input twice => no duplicate mappings/rows.
   - mapping natural key stable.

5. **No text.find promotion**
   - resolver/text.find diagnostic cannot produce `verified`.

6. **Case isolation guard**
   - legacy row from case A cannot map to CKB version/span of case B.

### 8.2 Integration tests (будущие, test DB)

1. **Dry-run no-write**
   - run dry-run on fixture DB; assert no new CKB rows/mappings.

2. **Apply import versions/canonical**
   - creates `ckb_document_versions` + `ckb_canonical_texts` + mappings.
   - rerun is no-op.

3. **Apply import spans**
   - imports `DocumentSpan`/`CaseEvidenceSpan` as CKB spans.
   - invalid/truncated/drift rows become fail-closed statuses, not verified.

4. **Partial failure / resume**
   - inject failure on one row/document; rerun resumes from checkpoint; no orphan mapping.

5. **Rollback rehearsal**
   - delete imported CKB rows by mapping scope; legacy counts unchanged.

6. **Provenance recomputation**
   - for every `verified` span: recomputed quote/hash from canonical text matches stored values.

7. **Case isolation**
   - two-case fixture; counts/mappings strictly separated; no cross-case links.

8. **No dual-write**
   - legacy tables row hashes/count snapshots unchanged before/after backfill.

### 8.3 Test fixtures (минимум)

- нормальный paged document с корректными offsets;
- документ с legacy drift (text.find mismatch / cursor fallback symptom);
- span с `quote` обрезанным до 2000;
- duplicate quote in two locations;
- OCR-like page without bbox;
- missing DocumentPage rows;
- два case с одинаковыми quote/text.

## 9. Риски

| Риск | Severity | Проявление | Митигация |
|---|---|---|---|
| Legacy offsets drift (P-001/P-003) | High | массовый `invalid/unverified` при backfill | fail-closed + dry-run отчёт; не использовать text.find для verified |
| Truncated legacy quote (P-009) | High | невозможность подтвердить quote_exact по offsets | статус invalid/unverified; отдельная ручная/owner review очередь вне CKB publish |
| Отсутствие page map / canonical source | High | нельзя построить verified anchors | version `invalid/draft`, spans blocked |
| Нет stable source/version hash в legacy | Medium | сложность дедупа/lineage | deterministic source payload hash + mapping + explicit limitations в отчёте |
| Dual truth accidental writes | High | расхождение legacy/CKB | one-way import, SELECT-only legacy, no dual-write tests |
| Cross-case contamination | Critical | утечка/неверная привязка evidence | case_id везде, scoped queries, verification queries, tests |
| Partial rerun duplicates | Medium | дубли CKB rows | deterministic locator_hash + mapping unique + transaction |
| OCR pages without bbox/low confidence | Medium | слабая геопривязка | bbox nullable, text proof required, confidence cap |
| Large case performance | Low/Medium | долгий backfill на SQLite | батчи по document, checkpoint/resume, индексы уже есть |
| Owner-decision-dependent semantics | Medium | неверная интерпретация facts/events/conflicts | импортировать только P0-A/B/C anchors по умолчанию; bridges behind explicit mode |

## 10. UNKNOWN / открытые вопросы

- UNKNOWN: формат хранения original page text source-of-truth для старых документов (всегда ли `DocumentPage.text` достаточно для canonical builder без повторной экстракции).
- UNKNOWN: есть ли runtime code paths, которые мутируют legacy spans/pages после ingest (кроме replace-for-manifest) — влияет на stale detection.
- UNKNOWN: какой `parser_version`/`ocr_version` брать для legacy rows, если metadata отсутствует (нужна константа `legacy_unknown_v1` + fail-closed status).
- UNKNOWN: достаточно ли `DocumentSpan.quote`/`CaseEvidenceSpan.quote` для доказуемого импорта; ожидается большой процент unverified.
- UNKNOWN: нужен ли отдельный backfill-run table или достаточно `ckb_build_runs` с mode=`build_only` и отдельным типом в payload (schema сейчас не содержит явного run-type).
- UNKNOWN: как обрабатывать legacy rows без `case_document_id`/page link consistency (требует data audit перед apply).
- UNKNOWN: будут ли владельцы принимать импорт `CaseEvent`/`CaseContradiction` в CKB до решения D-005/D-007/D-008.

## 11. Критерии PASS (для будущей реализации/прогона)

Backfill считается PASS (в тестовой БД) только если:

1. **Scope/guardrails**
   - Выполнен только design-approved P0 import scope.
   - Legacy таблицы не изменены (row counts/snapshots/hash check по ключевым полям неизменны).
   - CKB feature flag остаётся OFF; опубликованных wiki versions не создано.

2. **P0-A canonical SSOT**
   - Для каждого импортированного документа создан `ckb_document_version` + `ckb_canonical_text`.
   - `page_map_json`, hashes, normalization_version присутствуют.
   - Нет записей `verified` при отсутствующих обязательных полях.

3. **P0-B provenance correctness**
   - Для всех `ckb_source_spans.validation_status='verified'` пересчёт `canonical_text[start:end]` совпадает с `quote_exact` и `quote_sha256`.
   - Ни один span не получил `verified` через `text.find` fallback.

4. **P0-C anti-duplication**
   - Все импортированные CKB rows имеют mapping в `ckb_legacy_mappings`.
   - Нет dual-write в legacy.
   - Нет orphan mappings / orphan backfill CKB rows.

5. **Idempotency/resume**
   - Повторный запуск на тех же данных не создаёт дублей (counts stable).
   - Resume после искусственной ошибки завершает импорт без ручной правки данных.

6. **Case isolation**
   - Все CKB rows и mappings имеют корректный `case_id`.
   - Verification queries не показывают cross-case ссылок.

7. **Fail-closed**
   - Все проблемные/неподтверждённые кейсы помечены `unverified/ambiguous/invalid/stale` или skipped with reason.
   - Нет publishable evidence из недостоверных anchor.

8. **Dry-run/report**
   - Dry-run сформировал counts и reason taxonomy без PII.
   - Apply report содержит UUID-only references и сверяемые totals.

## 12. Рекомендуемый минимальный объём первой реализации (когда будет разрешено)

1. Только P0-A/P0-B/P0-C для `ckb_document_versions`, `ckb_canonical_texts`, `ckb_source_spans`, `ckb_legacy_mappings`.
2. Только dry-run + explicit apply mode + report.
3. Без импорта assertions/events/contradictions в CKB truth до owner decisions.
4. Без API/UI/flag enablement/publish.
