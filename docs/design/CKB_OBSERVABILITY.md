# CKB Observability / Audit Event Design (design-only)

Дата: 2026-12-06  
Статус: design-only (без изменения кода/конфигов/логики)  
Область: observability, structured events, metrics, logging policy, traceability, diagnostics для будущего CKB.

## Статусы

- **CONFIRMED** — подтверждено текущим кодом/доками.
- **HYPOTHESIS** — предлагаемый контракт для CKB; требует реализации/утверждения.
- **UNKNOWN** — нельзя подтвердить без owner-решения, реализации CKB или замеров.

## Источники (прочитано)

- `docs/audit/CKB_PERFORMANCE_BUDGET_AUDIT.md`
- `docs/operations/CKB_OPERATIONS_AUDIT.md`
- `docs/architecture/CASE_KNOWLEDGE_WIKI_ARCHITECTURE.md` (§4 публикация, §5 read-only/case isolation, §6 modes/flags, §11 P0 matrix)
- `docs/architecture/CASE_KNOWLEDGE_DATA_CONTRACT.md` (§10 build/run manifest, §10.2 published version manifest, §10.3 atomicity, §12A bridge/anti-duplication)
- `backend/app/audit/chain.py` (append-only JSONL hash chain, fields, verify)
- `backend/app/services/jobs.py` (in-memory job registry, states/progress/ETA)
- `backend/app/llm/run_metrics.py` (draft run metrics JSON sidecar, PII-safe aggregation shape)
- `backend/app/harnesses/run_manifest.py` (run manifest + index.jsonl, hashes/versions/settings snapshot)

## 0) Контекст и ограничения

- **CONFIRMED:** CKB-компоненты в `backend/app` отсутствуют; ближайшие существующие паттерны — jobs/job recovery, audit chain, harness runtime traces, run manifest, draft run metrics (`CKB_*` audits, code).
- **CONFIRMED:** текущий audit chain пишет только IDs/status/actor/role/action/case_id/run_id/status/ts/seq/hash/prev_hash; текст документов не пишет (`backend/app/audit/chain.py:1-102`).
- **CONFIRMED:** run manifest пишет non-secret metadata (prompt ids/versions/hashes, model identity, settings snapshot, input/output hashes/refs, env versions) в `runs/<run_id>.json` + `index.jsonl` (`backend/app/harnesses/run_manifest.py:1-214`). Вызовов `build_manifest/write_manifest` вне модуля нет (perf audit).
- **CONFIRMED:** draft run metrics пишет агрегаты без текстов документов (`backend/app/llm/run_metrics.py:1-182`).
- **CONFIRMED:** job registry in-memory, состояния PENDING/RUNNING/DONE/FAILED, нет persisted latency/token ledger (`backend/app/services/jobs.py:1-237`, perf audit).
- **HYPOTHESIS:** CKB observability должен использовать те же принципы: append-only evidence, IDs/hashes/counts only, no raw text/PII, fail-closed на budget/validation/publish.

## 1) Event schema (build/extract/verify/consolidate/publish/query/rollback)

### 1.1 Общий envelope (для всех CKB событий)

**HYPOTHESIS:** каждое CKB событие записывается как structured JSON event (NDJSON/DB row) с единым envelope. Минимальный envelope совместим с требованиями аудита и трассировки.

| Поле | Тип | Обяз. | Описание / правило |
|---|---|---:|---|
| `event_id` | UUID/ULID string | yes | Уникальный ID события (idempotency key для ретраев записи). |
| `event_type` | string enum | yes | `ckb.build.*`, `ckb.extract.*`, `ckb.verify.*`, `ckb.consolidate.*`, `ckb.publish.*`, `ckb.query.*`, `ckb.rollback.*`. |
| `event_version` | string/int | yes | Версия схемы события (напр. `1`). |
| `ts` | RFC3339 UTC | yes | Время события. |
| `case_id` | UUID string | yes | Scope дела; обязателен для case-scoped CKB (арх. §5). |
| `run_id` | UUID/string | yes | ID выполнения пайплайна/запроса (корреляция с run manifest/job). |
| `build_id` | UUID/string | cond | `wiki_build_id` для build-пайплайна; для query может быть null, но `query_id` обязателен. |
| `wiki_version_id` | UUID/string/null | cond | Известен на publish/query/rollback; на ранних build-стадиях может быть null. |
| `stage` | enum string | yes | `build|extract|verify|consolidate|publish|query|rollback`. |
| `status` | enum string | yes | `started|completed|failed|partial|skipped|blocked|rolled_back`. |
| `severity` | enum string | yes | `info|warning|error|critical` (операционный, не юридический). |
| `actor_type` | enum string | yes | `system|worker|api|admin|scheduler|user` (без PII). |
| `actor_id` | string | no | Неперсональный ID (service/worker id/role id). Не email/ФИО. |
| `correlation_id` | string | yes | Сквозной ID запроса/джоба/цепочки (HTTP request id / job id / trace id). |
| `causation_id` | string/null | no | `event_id` причины (для retry/rollback/child stages). |
| `idempotency_key` | string | cond | Для publish/rollback/retry-критичных действий (`publish:{case_id}:{build_id}` и т.п.). |
| `timings` | object | yes | См. 1.2. |
| `counts` | object | yes | См. 1.3 (stage-specific; неизвестные поля не ставить). |
| `error` | object/null | cond | Только при failed/blocked/partial. См. 1.4. |
| `versions` | object | yes | Версии компонента/схемы/модели/рендера. |
| `hashes` | object | yes | Хэши входов/артефактов/манифестов (без сырого текста). |
| `refs` | object | no | Только IDs/пути-маркеры/имена артефактов (без содержимого). |
| `result_summary` | object | no | Короткий machine-readable итог (без PII/текста). |

### 1.2 Timings (общий формат)

| Поле | Тип | Обяз. | Примечание |
|---|---|---:|---|
| `started_at` | RFC3339 UTC | yes | Начало стадии/операции. |
| `finished_at` | RFC3339 UTC/null | cond | null для `started`. |
| `duration_ms` | integer >= 0 | cond | Для terminal events; вычисляется из perf_counter/clock. |
| `queue_wait_ms` | integer >= 0 | no | Для async jobs. |
| `stage_timings_ms` | object<string,int> | no | Разбивка подэтапов (`load_input_ms`, `llm_ms`, `db_ms`, `fs_ms`). |

**HYPOTHESIS:** duration фиксируется по monotonic clock (`time.perf_counter`) для точности; wall-clock timestamps — для корреляции.

### 1.3 Counts / payload по стадиям

Общее правило: counts — только числа/enum/ID-списки размеров; **без** текстов документов, цитат, промптов, имён, адресов.

| Stage | Обязательные/рекомендуемые counts | Stage-specific refs/hashes (IDs/hash only) |
|---|---|---|
| `build` | `input_documents`, `input_document_versions`, `input_spans`, `input_pages_total?`, `reused_documents?`, `output_assertions`, `output_events`, `output_entities`, `output_conflicts`, `output_questions`, `warnings_count`, `errors_count` | `input_snapshot_hash`, `document_manifest_ids[]`, `document_version_ids[]`, `source_hashes_json_ref/hash` (per-manifest hash), `component_versions_json`. |
| `extract` | `documents_seen`, `chunks_seen`, `spans_seen`, `candidate_assertions`, `candidate_events`, `candidate_entities`, `llm_calls`, `llm_failures`, `retries`, `parse_failures` | `extractor_version`, `normalization_version?`, `model_route_id/hash`, `prompt_id/version/hash` refs (через manifest/ref). |
| `verify` | `assertions_checked`, `assertions_verified`, `assertions_unverified`, `assertions_rejected`, `anchors_checked`, `anchors_valid`, `anchors_invalid`, `anchors_ambiguous`, `conflicts_detected`, `questions_opened`, `llm_calls`, `retries` | `verifier_version`, rule versions/hashes, evidence refs count, checked `assertion_id` ranges/counts (не payload). |
| `consolidate` | `input_assertions`, `merged_groups`, `merged_assertions`, `superseded_assertions`, `conflicts_total`, `conflicts_unresolved`, `questions_total`, `questions_blocking_publish`, `entities_resolved`, `identity_decisions` | `consolidator_version`, merge policy version/hash, decision-log ref (IDs). |
| `publish` | `snapshot_files`, `snapshot_bytes?`, `pages_total`, `manifest_entries`, `current_pointer_swaps`, `validation_errors`, `rollback_performed` (0/1) | `wiki_version_id`, `previous_version_id`, `snapshot_path` (relative), `manifest_sha256`, `content_checksum_json` hash/ref, `current_pointer`. |
| `query` | `query_terms_count?` no (может раскрывать текст запроса) -> **запрещено**; использовать `query_hash`, `query_length_chars` optional bucketized; `candidates_retrieved`, `candidates_returned`, `grounded_items`, `ungrounded_items`, `blocked_items`, `llm_calls`, `retries` | `adapter_version`, `wiki_version_id`, `index_version/hash`, `result_hash`. |
| `rollback` | `affected_versions`, `pointer_swaps`, `files_restored`, `files_quarantined`, `validation_errors`, `db_rows_updated` | `from_wiki_version_id`, `to_wiki_version_id`, `manifest_sha256`, `reconciliation_status`. |

**UNKNOWN:** финальный список CKB entity counters зависит от реализованной схемы (сущности из data contract §12 пока proposed).

### 1.4 Error object (no PII)

| Поле | Тип | Обяз. | Примечание |
|---|---|---:|---|
| `error_code` | string | yes | Machine-readable код (`BUDGET_EXHAUSTED`, `ANCHOR_AMBIGUOUS`, `PUBLISH_LOCK_CONFLICT`, `CURRENT_MISMATCH`, `CHECKSUM_MISMATCH`, `DB_TX_FAILED`, `FS_RENAME_FAILED`, `VALIDATION_FAILED`, `UNAUTHORIZED`, `CASE_SCOPE_MISMATCH`). |
| `error_class` | string | no | Класс/категория (`timeout`, `validation`, `integrity`, `storage`, `auth`, `dependency`). |
| `retryable` | bool | no | Для операторов/воркеров. |
| `budget_kind` | string/null | no | `llm_calls|input_tokens|output_tokens|wall_clock_ms|docs|pages|artifact_bytes|db_size|wiki_size`. |
| `limit` | number/string/null | no | Только лимит/число, не пользовательский текст. |
| `actual` | number/string/null | no | Фактическое значение. |
| `stage_detail` | string/null | no | Короткий enum/detail code, не stacktrace с данными. |
| `message_safe` | string | no | Без PII/сырого текста; шаблонное сообщение. |

**HYPOTHESIS:** raw exception/stacktrace хранится только в dev-диагностике с redaction и отдельным доступом; в CKB event ledger не пишется.

### 1.5 Минимальные примеры (shape, не реальные данные)

```json
{"event_type":"ckb.verify.completed","event_id":"...","case_id":"...","run_id":"...","build_id":"...","wiki_version_id":null,"stage":"verify","status":"completed","timings":{"started_at":"2026-12-06T10:00:00Z","finished_at":"2026-12-06T10:00:03Z","duration_ms":3000},"counts":{"assertions_checked":10,"assertions_verified":7,"assertions_unverified":2,"assertions_rejected":1,"anchors_checked":10,"anchors_valid":7,"anchors_invalid":1,"anchors_ambiguous":2,"conflicts_detected":1,"questions_opened":2,"llm_calls":0,"retries":0},"error":null,"correlation_id":"...","versions":{"verifier_version":"ckb-verify@1","schema_version":"ckb@1"},"hashes":{"input_snapshot_hash":"sha256:...","rules_hash":"sha256:..."}}
```

```json
{"event_type":"ckb.publish.failed","stage":"publish","status":"failed","case_id":"...","run_id":"...","build_id":"...","wiki_version_id":"...","correlation_id":"...","timings":{"started_at":"...","finished_at":"...","duration_ms":120},"counts":{"snapshot_files":42,"pages_total":8,"validation_errors":1,"rollback_performed":1},"error":{"error_code":"CURRENT_MISMATCH","error_class":"integrity","retryable":false,"message_safe":"Current pointer does not match committed DB version"},"versions":{"builder_version":"...","renderer_version":"...","schema_version":"ckb@1"},"hashes":{"manifest_sha256":"sha256:...","input_snapshot_hash":"sha256:..."}}
```

## 2) Metrics (latency, LLM, counts, publish/rollback, size; micro/macro)

### 2.1 Micro-metrics (per stage/event/run)

| Metric | Unit | Source | CONFIRMED/HYPOTHESIS |
|---|---|---|---|
| `ckb.stage.duration_ms` | ms | monotonic timer around build/extract/verify/consolidate/publish/query/rollback | HYPOTHESIS (pattern exists in harness runtime `duration_ms`). |
| `ckb.llm.calls_total` | count | increment per provider/adapter call | HYPOTHESIS (provider usage exists, total call counter missing). |
| `ckb.llm.retries_total` | count | retry attempts by provider/runtime | HYPOTHESIS (harness attempts exist). |
| `ckb.llm.latency_ms` | ms | per LLM call | CONFIRMED source exists (`LLMResponse.latency_ms`). |
| `ckb.llm.prompt_tokens_total` | tokens | `prompt_eval_count`/`usage.prompt_tokens` | CONFIRMED source exists. |
| `ckb.llm.completion_tokens_total` | tokens | `eval_count`/`usage.completion_tokens` | CONFIRMED source exists. |
| `ckb.llm.total_tokens_total` | tokens | sum or provider total | CONFIRMED source exists. |
| `ckb.llm.finish_reason` | enum/count | provider finish reason | CONFIRMED source exists. |
| `ckb.candidates.total` | count | candidate assertions/events/entities/mentions before verify/consolidate | HYPOTHESIS. |
| `ckb.assertions.verified_total` | count | verify result | HYPOTHESIS. |
| `ckb.assertions.unverified_total` | count | verify result | HYPOTHESIS. |
| `ckb.assertions.rejected_total` | count | verify result | HYPOTHESIS. |
| `ckb.anchors.valid/invalid/ambiguous_total` | count | source anchor validation | HYPOTHESIS (aligns with fail-closed P0-B). |
| `ckb.conflicts.total` | count | contradiction detector/consolidator | HYPOTHESIS. |
| `ckb.conflicts.unresolved_total` | count | unresolved after consolidate/publish check | HYPOTHESIS. |
| `ckb.questions.total` | count | gap/question generator | HYPOTHESIS. |
| `ckb.questions.blocking_publish_total` | count | publish gate | HYPOTHESIS (policy must be owner-approved). |
| `ckb.publish.success_total` | count | publish committed | HYPOTHESIS. |
| `ckb.publish.failure_total` | count | publish failed/rolled back | HYPOTHESIS. |
| `ckb.rollback.total` | count | rollback/reconciliation actions | HYPOTHESIS. |
| `ckb.current_mismatch_total` | count | DB CURRENT != FS CURRENT | HYPOTHESIS. |
| `ckb.budget_exhausted_total{budget_kind}` | count | budget guard failures | HYPOTHESIS. |

### 2.2 Macro-metrics (per case/snapshot/system)

| Metric | Unit | Source | Notes |
|---|---|---|---|
| `ckb.build.duration_ms` | ms | build run started/finished | End-to-end build. |
| `ckb.query.duration_ms` | ms | query started/finished | End-to-end query. |
| `ckb.verify.duration_ms` | ms | verify stage timer | Stage latency. |
| `ckb.run.cost.llm_calls` | count | aggregated per run/case | Missing today; required for budget. |
| `ckb.run.cost.input_tokens` | tokens | aggregated per run/case/stage | Missing today. |
| `ckb.run.cost.output_tokens` | tokens | aggregated per run/case/stage | Missing today. |
| `ckb.snapshot.size_bytes` | bytes | staged/published snapshot size | HYPOTHESIS. |
| `ckb.snapshot.pages_total` | count | materializer manifest | HYPOTHESIS. |
| `ckb.db.size_bytes` | bytes | SQLite file/WAL/SHM or Postgres DB size | HYPOTHESIS (not implemented). |
| `ckb.wiki.size_bytes` | bytes | `data/ckb/<case_id>/snapshots/...` total | HYPOTHESIS. |
| `ckb.index.size_bytes` | bytes | Qdrant/local index path or API stats | HYPOTHESIS/UNKNOWN by deployment mode. |
| `ckb.entities.count` | count | DB/materialized manifest | Macro sanity check. |
| `ckb.unresolved_conflicts.count` | count | current snapshot/report | Publish/readiness signal. |
| `ckb.open_questions.count` | count | current snapshot/report | Readiness signal. |
| `ckb.publish.success_rate` | ratio | successful publishes / attempts | Windowed macro metric. |

### 2.3 Aggregation dimensions (low-cardinality only)

Разрешённые dimensions: `stage`, `status`, `mode` (`build_only|shadow|manual_preview`), `provider`, `model_id` (bounded allowlist), `error_code`, `budget_kind`, `component`, `schema_version`.

Запрещённые dimensions/labels: `case_title`, `document_name`, raw query text, citation text, prompt text, user names, free-form exception messages.

### 2.4 Storage shape (proposed)

**HYPOTHESIS:** хранить метрики в двух формах:
- **Event ledger** (source of truth для аудита операции): NDJSON append-only `data/ckb/events/<yyyy-mm>/ckb-events.jsonl` или DB table `ckb_observability_events` (additive, no PII).
- **Run summary** (удобная агрегация): `runs/ckb/<run_id>.metrics.json` по паттерну `run_metrics.py` + ссылка в run manifest/index.

Минимальный run summary:

```json
{
  "run_id": "...", "case_id": "...", "build_id": "...", "wiki_version_id": null,
  "mode": "build_only", "status": "partial",
  "timings": {"total_ms": 12345, "build_ms": 1000, "extract_ms": 5000, "verify_ms": 2000, "consolidate_ms": 1000, "publish_ms": 0},
  "llm": {"calls": 12, "retries": 1, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
  "counts": {"candidates": 0, "verified": 0, "unverified": 0, "rejected": 0, "conflicts": 0, "questions": 0},
  "budgets": {"exhausted": [{"kind":"llm_calls","limit":20,"actual":20,"stage":"extract"}]},
  "hashes": {"input_snapshot_hash":"sha256:..."}
}
```

## 3) Logging policy (no raw text/PII; IDs/status/hashes only; retention)

### 3.1 Правила

1. **No raw text/PII by default.** Не логировать тексты документов, цитаты, промпты с данными дела, ответы LLM, user query text, ФИО/адреса/контакты, содержимое evidence spans. (**CONFIRMED project rule**: docs/AGENTS-style constraints in audits; chain stores IDs/status only.)
2. **IDs/status/hashes/counts only.** Разрешены: `case_id`, `run_id`, `build_id`, `wiki_version_id`, `document_id`, `document_version_id`, `source_span_id`, `assertion_id`, `event_id` (CKB), stage/status/error_code, counts, durations, sizes, SHA256 hashes, versions.
3. **Safe error strings.** `message_safe` только шаблонный/enum-like; exception type/code допускается, но не оригинальное сообщение, если оно может содержать путь с именем пользователя/фрагмент данных. Для неожиданных исключений использовать `error_code=INTERNAL_ERROR`, `error_class=internal`.
4. **Query privacy.** Не писать raw query. Допустимо `query_hash=sha256(normalized_query)` + `query_length_chars`/bucket + структурный тип запроса (`by_event|by_entity|by_assertion|by_doc`), если тип вычислен без хранения текста.
5. **Path redaction.** В событиях/логах хранить относительные пути внутри storage (`originals/<case_id>/...` запрещено с исходным именем файла; использовать storage key/hash). Абсолютные OS-пути не писать в user-visible API.
6. **Correlation IDs.** Всегда включать `correlation_id`; для HTTP — request id; для worker/job — job id + worker id; для publish — idempotency key.
7. **Separation of logs.** Operational logs (stdout/file) != audit chain != CKB event ledger. Audit chain — минимальный юридически/операционно значимый trail; CKB event ledger — детальная телеметрия без PII.
8. **Fail-closed redaction.** Если поле может содержать PII/текст, поле не включается (allowlist schema), а не "редактируется на месте" best-effort.
9. **Access control.** CKB diagnostics endpoints/файлы под тем же case-scope/auth guard, что и CKB routes (арх. §5). `AUTH_MODE=off` — только single-user dev.
10. **No secrets.** Никогда не писать API keys, токены, cookies, DSN с паролем, auth headers.

### 3.2 Retention (proposed, needs owner decision)

| Артефакт | Предложение | Статус |
|---|---|---|
| Audit chain (`data/audit/audit.jsonl`) | Бессрочно/долго; ротация только с сохранением hash-chain continuity (архив по периодам + manifest). | HYPOTHESIS; сейчас rotation отсутствует (CONFIRMED). |
| CKB event ledger | 90 дней hot + архив 1 год (или по политике организации), без PII. | UNKNOWN owner policy. |
| Run manifests / run metrics | 180 дней или N последних на case/build; агрегаты хранить дольше событий. | UNKNOWN. |
| Operational stdout/file logs | 14-30 дней + size rotation. | HYPOTHESIS; сейчас ротации нет (CONFIRMED ops audit). |
| Debug traces with payloads | Не включать по умолчанию. Если включены в dev — отдельный каталог, короткий TTL (<=7 дней), без shared access. | HYPOTHESIS. |

**UNKNOWN:** юридически требуемые сроки хранения для audit/CKB evidence logs.

## 4) Traceability: как восстановить почему assertion был published/rejected

### 4.1 Идентификаторы сквозной цепочки

**HYPOTHESIS (по data contract):** минимальная цепочка для publish/reject:

`case_id -> build_id/run_id -> input_snapshot_hash -> document_id/document_version_id -> source_span_id/canonical_text_version -> assertion_id/candidate_id -> verification_result_id/event_id -> contradiction_id/question_id? -> wiki_build_id/wiki_version_id/publication_status`.

### 4.2 Reconstruction procedure (детерминированная)

1. **Найти публикацию/сборку:** по `case_id` и `wiki_version_id` (или `build_id`) получить `ckb_wiki_versions`/manifest и `ckb_build_runs` (§10). Проверить `publication_status`, `is_current`, `manifest_sha256`, `input_snapshot_hash`.
2. **Проверить целостность публикации:** сравнить DB current/version row с CURRENT pointer и checksum manifest (арх. §4, data contract §10.3). Несовпадение = incident `CURRENT_MISMATCH`/`CHECKSUM_MISMATCH`, serve ambiguous запрещён.
3. **Найти assertion:** по `assertion_id` получить assertion row + `assertion_evidence_links` + `source_span_id` (+ bridge mapping если использовался legacy span, §12A).
4. **Доказать источник:** по `source_span_id` получить versioned locator (`document_id`, `document_version_id`, `canonical_text_version`, page/offset/bbox/quote_hash). Валидность подтверждается только deterministic anchor verification (P0-B); model-generated quote не источник.
5. **Найти verification/gate решение:** по событиям `ckb.verify.*` / verification result refs для `assertion_id` получить `status` (`verified/unverified/rejected/ambiguous`), `error_code/reason_code`, rule versions, counts. Причина должна быть machine-readable.
6. **Найти consolidation/publish блокеры:** проверить `ckb_contradictions`/questions/merge decisions (`identity_decisions`), события `ckb.consolidate.*` и `ckb.publish.*`. Если assertion не попал в published snapshot — зафиксировать terminal reason: `not_verified`, `anchor_ambiguous`, `conflicting_unresolved`, `budget_exhausted`, `superseded`, `blocked_by_policy`, `publish_failed`.
7. **Связать с audit chain:** найти audit-chain записи по `case_id/run_id` (`action`/`status`) для человеческого/системного действия (start/approve/reject/publish/rollback). Audit chain даёт tamper-evident хронологию; CKB event ledger даёт детализацию стадии.
8. **Воспроизвести среду:** из run manifest взять model/provider identity, prompt ids/hashes, settings snapshot, component/schema versions, input/output hashes. Это объясняет "каким кодом/моделью/правилами" получено решение.

### 4.3 Почему published/rejected (обязательные reason codes)

| Outcome | Required reason codes (examples) |
|---|---|
| Published | `ANCHOR_VERIFIED`, `VERIFICATION_PASSED`, `NO_BLOCKING_CONTRADICTION` (или owner-approved policy code), `PUBLISH_COMMITTED`. |
| Rejected/Not published | `ANCHOR_MISSING`, `ANCHOR_AMBIGUOUS`, `ANCHOR_INVALID`, `QUOTE_HASH_MISMATCH`, `VERSION_MISMATCH`, `VERIFICATION_FAILED`, `CONTRADICTION_UNRESOLVED`, `QUESTION_BLOCKING_PUBLISH`, `BUDGET_EXHAUSTED`, `CASE_SCOPE_MISMATCH`, `MANUAL_REVIEW_REQUIRED`, `PUBLISH_VALIDATION_FAILED`, `ROLLED_BACK`. |

**HYPOTHESIS:** один terminal outcome на assertion/build должен иметь ровно один primary reason code + optional secondary codes.

### 4.4 Relation to audit chain

- **CONFIRMED:** `append()` в `backend/app/audit/chain.py` уже даёт tamper-evident JSONL (seq/prev_hash/hash/fsync) с полями actor/role/action/status/case_id/run_id.
- **HYPOTHESIS:** CKB использует audit chain для high-value действий, а CKB event ledger — для детальных stage events.
  - Audit chain actions (пример): `ckb.build.started|completed|failed`, `ckb.publish.requested|committed|failed|rolled_back`, `ckb.rollback.requested|completed|failed`, `ckb.query.blocked` (только важные/security события).
  - `run_id` в audit chain = CKB build/run id; `case_id` = case scope.
  - Детальный `event_id`/`build_id`/`wiki_version_id` фиксируется в CKB event ledger; audit chain хранит только минимальный факт действия.
- **HYPOTHESIS:** для строгой связки добавить в CKB ledger поле `audit_seq`/`audit_hash` (если событие зеркалится в audit chain). Обратная ссылка из audit chain в CKB ledger через `run_id` достаточна для MVP.
- **UNKNOWN:** нужен ли отдельный DB audit table для CKB или достаточно file chain + DB job/run records.

## 5) Alerting thresholds / owner decisions (no invented legal thresholds)

Юридические/доказательственные пороги не задаются здесь. Операционные алерты допустимы только как технические SLO/SLA/инциденты.

| Alert | Trigger (proposed) | Severity | Owner decision needed |
|---|---|---|---|
| CKB publish failure | любой `ckb.publish.failed` | critical | Кто on-call/owner оповещения. |
| CURRENT mismatch | `CURRENT_MISMATCH` или DB current != FS pointer | critical | Процедура freeze/serve block/reconcile. |
| Checksum mismatch | manifest/content checksum mismatch | critical | Блокировка чтения/publish и процедура восстановления. |
| Rollback performed | `rollback_performed=1` или `ckb.rollback.completed` | high | Кто подтверждает post-rollback состояние. |
| Budget exhaustion spike | `BUDGET_EXHAUSTED` > N за окно | high | N/окно/budget policy. |
| Stale build/job lease | running job heartbeat просрочен > lease threshold | high | Lease/heartbeat thresholds (частично есть для ingest: lease seconds). |
| Queue backlog | queued jobs > N или oldest wait > T | medium | N/T по режиму. |
| Query latency regression | p95 `ckb.query.duration_ms` > T | medium | T по CPU-only / RTX 3050 профилю; нужен baseline. |
| Build latency regression | p95 `ckb.build.duration_ms` > T | medium | T по корпусу/железу; нужен baseline. |
| Unverified ratio spike | `unverified/candidates` > X% | medium | X — owner decision; не legal threshold. |
| Conflict unresolved spike | `conflicts_unresolved > 0` blocks publish? | policy/medium | Policy owner: блокировать publish или только предупреждать. |
| Partial/failed run rate | failed+partial rate > X% за окно | medium | X/окно. |
| Audit chain broken | `verify()` returns ok=false | critical | Incident owner и stop-the-line процедура. |
| Disk/storage growth | DB/wiki/index/storage free < threshold | high | Thresholds и retention. |

**UNKNOWN / owner decisions:** on-call канал (Telegram/email/local log only), окна агрегации, SLO по latency, допустимый % partial/unverified, блокирует ли unresolved conflict publish, retention/rotation, кто имеет право rollback.

## 6) Health checks and diagnostic commands

### 6.1 Health checks (proposed)

| Check | Что проверяет | Тип |
|---|---|---|
| `ckb_config` | `case_knowledge_wiki_enabled/mode` валидны; `ACTIVE` отсутствует; default OFF | config |
| `ckb_db_schema` | CKB tables/migrations present; no schema drift for CKB tables | DB |
| `ckb_case_scope_guard` | routes/query service enforce `case_id` + access guard (runtime self-check / startup assertion) | security |
| `ckb_current_pointer` | DB current version == FS CURRENT pointer == readable manifest | integrity |
| `ckb_manifest_checksum` | manifest sha256 and content checksums valid | integrity |
| `ckb_audit_chain` | `audit.chain.verify()` ok | integrity |
| `ckb_event_ledger_writable` | ledger path writable; no silent append failure | ops |
| `ckb_storage_capacity` | free space for DB/wiki/index/logs above threshold | ops |
| `ckb_worker_heartbeat` | build worker heartbeat fresh (if async worker enabled) | ops |
| `ckb_last_publish_status` | last publish not failed/mismatched | ops |
| `ckb_query_readonly` | query path opens read-only snapshot/transaction (design invariant; tested) | security |

**CONFIRMED existing pattern:** `/api/health` возвращает component statuses; `/api/ready` отдаёт 503 при ERROR/schema drift. CKB checks должны быть feature-gated: когда CKB OFF, компонент `ckb` = `disabled`/not required.

### 6.2 Diagnostic commands (proposed, no PII)

```powershell
# Existing baseline
.\scripts\health.ps1

# Proposed CKB diagnostics (scripts/CLI names are design targets)
python -m app.services.ckb_diagnostics health --case-id <uuid>
python -m app.services.ckb_diagnostics verify-audit --path data/audit/audit.jsonl
python -m app.services.ckb_diagnostics verify-current --case-id <uuid>
python -m app.services.ckb_diagnostics verify-manifest --case-id <uuid> --wiki-version-id <uuid>
python -m app.services.ckb_diagnostics show-run --run-id <uuid> --json
python -m app.services.ckb_diagnostics list-events --case-id <uuid> --stage publish --limit 100
python -m app.services.ckb_diagnostics reconcile-current --case-id <uuid> --dry-run
python -m app.services.ckb_diagnostics export-metrics --run-id <uuid> --out data/runs/ckb/
```

**HYPOTHESIS:** все команды выводят только IDs/status/hashes/counts/paths relative to storage root; `--dry-run` по умолчанию для reconcile/rollback.

## 7) Tests / validation for event schema and PII redaction

### 7.1 Schema validation tests

- **Event envelope schema test:** валидный event проходит JSON Schema/Pydantic validation; отсутствующие обязательные поля (`event_id/case_id/run_id/stage/status/correlation_id/timings/versions/hashes`) падают.
- **Stage-specific schema tests:** build/extract/verify/consolidate/publish/query/rollback имеют required counts/refs; неизвестный stage/status/error_code отклоняется (или явно помечается versioned extension).
- **Enum stability tests:** `status`, `stage`, `error_code`, `budget_kind` сериализуются стабильно.
- **Backward-compat test:** старые события читаются новым reader при bump `event_version`.
- **Idempotency test:** повторная запись того же `event_id`/idempotency key не дублирует terminal publish/rollback event.

### 7.2 PII / raw-text redaction tests

- **Allowlist field test:** сериализованный event содержит только разрешённые ключи; неожиданные ключи (`text`, `quote`, `prompt`, `content`, `query`, `name`, `address`, `phone`, `email`) вызывают fail.
- **Raw text leak test:** fixtures с "опасными" строками в входных объектах (документ/цитата/ФИО) дают event без этих строк; проверка по substring scan на fixture secrets/PII markers.
- **Query redaction test:** query event сохраняет `query_hash`/bucketed length/type, но не raw query.
- **Exception redaction test:** исключения с потенциально чувствительным message превращаются в safe `error_code/message_safe` без исходного текста.
- **Path redaction test:** абсолютные пути и оригинальные имена файлов не попадают в event/manifest/log.
- **Audit chain PII test:** audit append/read path не содержит полей с текстом документа; только IDs/status.

### 7.3 Traceability/reconstruction tests

- **Publish reason reconstruction:** по fixture можно восстановить chain `build -> verify -> publish -> wiki_version`.
- **Reject reason reconstruction:** rejected/unverified assertion имеет primary reason code и ссылку на source_span_id/version.
- **Current mismatch detection:** расхождение DB current и FS CURRENT даёт `CURRENT_MISMATCH` event + health failure.
- **Checksum mismatch detection:** повреждённый manifest/file checksum даёт fail-closed status.
- **Rollback trace:** rollback event содержит `from/to_wiki_version_id`, counts, status, correlation/idempotency.

### 7.4 Metrics correctness tests

- Duration/count/token aggregation tests на synthetic runs (без реального LLM).
- Budget exhaustion emits `BUDGET_EXHAUSTED` with `budget_kind/limit/actual/stage`.
- No-negative-counters invariant (`duration_ms >= 0`, counts >= 0).

### 7.5 Operational validation

- `verify()` audit chain on sample CKB audit log (existing mechanism).
- Schema lint command for event ledger (`read jsonl -> validate schema -> report line numbers`).
- Golden fixtures for event examples in tests (stable serialization).

## 8) Integration points

| Точка | Текущее состояние (CONFIRMED) | CKB integration (HYPOTHESIS) |
|---|---|---|
| `backend/app/audit/chain.py` | Append-only hash chain JSONL (`append/read_all/verify`), IDs/status only. | Использовать для high-value CKB actions (build/publish/rollback/security blocks). Не писать PII/текст. Добавить согласованные action names. |
| `backend/app/services/jobs.py` | In-memory job states PENDING/RUNNING/DONE/FAILED, ETA/progress. | CKB build/query jobs эмитят stage events на transitions; job status остаётся UI-совместимым, details — в CKB ledger/manifest. |
| `backend/app/services/job_recovery.py` | Recovery/requeue semantics for jobs/ingest. | При recovery/requeue писать `ckb.*.requeued`/`failed` с reason code, без PII. |
| `backend/app/services/case_evidence_ingestion.py` + worker | Step/lease/heartbeat/retry pattern. | Переиспользовать паттерн step timings/counters/lease для CKB build worker. |
| `backend/app/harnesses/run_manifest.py` | Run manifest/index, prompt/model/settings/input/output hashes. | Расширить inputs/outputs refs для `build_id/wiki_version_id/input_snapshot_hash`; писать manifest на каждый CKB run. |
| `backend/app/harnesses/runtime.py` trace | duration/attempts/usage/evidence refs in trace. | Источник micro-metrics для LLM/verification stages. |
| `backend/app/llm/run_metrics.py` | Safe JSON metrics sidecar pattern. | Шаблон для CKB run summary writer (no PII). |
| `backend/app/api/routes/system.py` + `services/health_service.py` | `/api/health`, `/api/ready`. | Добавить feature-gated `ckb` component checks (config/pointer/checksum/audit chain/storage). |
| `docs/architecture/CASE_KNOWLEDGE_DATA_CONTRACT.md` §10/10.3 | Build/version manifest and atomic publish contract. | Event fields должны ссылаться на `wiki_build_id/wiki_version_id/manifest_sha256/input_snapshot_hash/current_pointer`. |
| `docs/architecture/CASE_KNOWLEDGE_WIKI_ARCHITECTURE.md` §4/§5/§6 | Atomic publish, case isolation, feature flags default OFF. | Observability обязана уважать case-scope, no-ACTIVE, no production wiring, fail-closed on mismatch. |

## 9) Risks

- **R1 PII leakage (HIGH).** Без allowlist можно случайно залогировать query/quote/prompt/exception с данными дела. Митигация: allowlist schema + redaction tests + no raw text fields.
- **R2 In-memory-only observability (MEDIUM/HIGH).** Потеря контекста при рестарте (уже CONFIRMED для job registry/traces). Митигация: persisted event ledger + run summary + manifest.
- **R3 Schema drift / unverifiable history (MEDIUM).** Неверсионированные события ломают диагностику. Митигация: `event_version` + schema tests + backward compat.
- **R4 Metric blind spots (MEDIUM).** Нет per-run call/token/latency aggregation (CONFIRMED gap). Митигация: stage timers + LLM usage aggregator.
- **R5 False confidence (HIGH).** Метрики/логи могут выглядеть "зелёными" при partial/ambiguous evidence. Митигация: explicit statuses/reason codes (`partial`, `unverified`, `ambiguous`, `budget_exhausted`), no auto-truth.
- **R6 Current pointer mismatch undetected (HIGH).** Без проверки DB/FS/CURRENT возможна тихая рассинхронизация. Митигация: publish/read health checks + mismatch events.
- **R7 Log growth / no retention (MEDIUM).** Audit/event logs без ротации растут (CONFIRMED for current logs/audit). Митигация: retention + rotation + disk alerts.

## 10) UNKNOWN

- Финальная CKB runtime topology (in-process vs separate build/query worker) и место записи event ledger (DB vs file).
- Финальная схема CKB таблиц/ID (`assertion_id`, `verification_result_id`, etc.) до реализации SUBAGENT 7/8.
- Owner policy: блокирует ли `conflicts_unresolved > 0` или `questions_blocking_publish > 0` публикацию в SHADOW/MANUAL_PREVIEW.
- Юридически допустимые формулировки reason codes для user-visible статусов (нужен legal/compliance owner).
- SLO/пороги latency/backlog/error-rate для CPU-only и RTX 3050 профилей (нужны baseline замеры).
- Retention/RPO/RTO для audit/event/manifests/snapshots.
- Нужна ли отдельная DB-таблица для observability events или достаточно JSONL + run summary.
- Какой уровень детализации допустим в локальном dev при `AUTH_MODE=off` без риска утечки.

## 11) Final summary (for coordinator)

- **Design:** предложен единый CKB event envelope + stage-specific schemas для build/extract/verify/consolidate/publish/query/rollback; метрики micro/macro; PII-safe logging; traceability chain до source span/version; health/diagnostics; schema+redaction tests.
- **Risks:** PII leakage, in-memory loss, schema drift, blind spots по cost/latency, false-green partial results, CURRENT mismatch, log growth.
- **UNKNOWN:** topology/storage of ledger, final IDs/schema, owner policies for publish blocking/retention/SLO, legal wording.
- **Integration points:** `audit.chain` (tamper-evident actions), `jobs/job_recovery` (lifecycle), `case_evidence_worker` patterns (steps/lease/heartbeat), `run_manifest` (reproducibility), `run_metrics` (safe summary), `/api/health` (feature-gated checks), CKB data contract §10/10.3 (build/version/publish anchors).
