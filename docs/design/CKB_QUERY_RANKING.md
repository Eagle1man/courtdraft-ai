# CKB Query / Ranking — design (read-only, shadow)

Статус: design-only (GATE 2). Код не реализован этим документом.
Дата: 2026-06-12.

## 0. Основание и границы

Этот документ проектирует read-only query/ranking для Case Knowledge Base (CKB) **только** как shadow/diagnostic capability. Он не разрешает реализацию до закрытия P0-A..P0-G и owner decisions из архитектуры/data contract.

Источники (прочитано):
- Spec CKB: §7.8 (Read-only Query), §11.3 (Read API), §15 (Benchmark A/B/C, метрики, gold/adjudication, v15 caveat) — `C:\Users\diorl\AppData\Local\Temp\opencode\uploads\27d7d991-97b1-4f2c-b35b-747fa83bf052\COURTDRAFT_CASE_KNOWLEDGE_WIKI_OPENCODE_SPEC.md`.
- Retrieval audit: `docs/audit/CKB_RETRIEVAL_EVIDENCEPACK_AUDIT.md`.
- Markdown search feasibility: `docs/audit/CKB_MARKDOWN_SEARCH_FEASIBILITY.md`.
- Architecture: `docs/architecture/CASE_KNOWLEDGE_WIKI_ARCHITECTURE.md` §3.2, §3.3, §5, §6, §7, §10, §12.
- Data contract: `docs/architecture/CASE_KNOWLEDGE_DATA_CONTRACT.md` §3, §4, §5, §7, §9 (и §3.0/§8/§10/§11/§12A как контекст).

Жёсткие ограничения (не нарушать):
- DB — source of truth; Markdown/Wiki — derived/materialized view, **не** authoritative evidence source (spec §1.3/§5/§7.7-7.8, arch §2.1, data contract §11).
- CKB **не заменяет** production RAG / Draft Pipeline / orchestrator / evaluator (spec §2.2/§12.3, arch §3.3).
- Только локально; никаких облачных LLM/embedding API (AGENTS.md, spec §2.1). Embedding provider в коде уже абстрагирован (`LLMProvider`/`EmbeddingProvider`); CKB query не должен обходить эту границу.
- Default OFF; режимы только `OFF|BUILD_ONLY|SHADOW|MANUAL_PREVIEW`; `ACTIVE` запрещён (arch §6, spec §12.1).
- Read-only query: no side effects, no writes to snapshot/DB truth, no cross-case access (spec §7.8, arch §3.2/§5.2).
- No auto-truth/auto-merge/auto-resolve/auto-publish unresolved facts (P0-G, data contract §4/§5.3/§7/§9).

## 1. Что именно даёт CKB query (роль в системе)

CKB query — это детерминированный read-only сервис выборки **структурированных** записей CKB (assertions/events/conflicts/questions/entities/source spans) по опубликованному snapshot для одного дела. Его результат — candidate context/evidence references для shadow-сравнения и human preview, а не ответ модели и не production EvidencePack.

Что query НЕ делает:
- не ищет по сырому Markdown как по источнику истины;
- не генерирует цитаты/факты;
- не меняет production `DraftService.build_pack()` (`backend/app/services/draft_service.py:78`) / `build_evidence_pack()` (`backend/app/agents/evidence_pack.py:656`);
- не меняет `Retriever.search()` / `get_retriever()` (`backend/app/rag/retrieval.py`, `backend/app/rag/shared.py`);
- не пишет audit содержимое документов/PII.

## 2. Query types (MVP + future)

Тип запроса передаётся явно (`task_type`/`query_type`) и определяет candidate pools, фильтры и форму ответа. Неизвестный тип => fail-closed `unsupported_query_type` (не fallback в произвольный поиск).

| Query type | Назначение | Основной candidate pool (MVP) | Выход (MVP) |
|---|---|---|---|
| `assertion_lookup` | Найти утверждения по субъекту/предикату/объекту/тексту вопроса | `ckb_assertions` + `ckb_source_spans` + links | assertions + evidence refs + statuses + conflicts/questions |
| `event_timeline` | События/таймлайн по делу/периоду/участнику | `ckb_events` + `ckb_event_mentions` + spans | events/mentions в хрон. порядке + anchors + gaps |
| `entity_profile` | Что известно о сущности (сторона, договор, суд, представитель) | `ckb_entities` + assertions/events links | entity + linked assertions/events + provenance |
| `conflict_lookup` | Противоречия по теме/сущности/событию/документу | `ckb_contradictions` + linked assertions/spans | conflicts + both sides + context_alignment + status |
| `gap_lookup` | Открытые вопросы/пробелы доказательств | `ckb_unresolved_questions` + related IDs | open questions + blocking_reason + related records |
| `evidence_lookup` | Найти source spans/документы по реквизиту/цитате/странице | `ckb_source_spans` + doc/version metadata | spans + doc/version/page/offset + validation status |
| `draft_section_context` (shadow) | Candidate context для секции драфта (B/C benchmark only) | assertions + events + spans + conflicts + questions, scoped by section intent | `EvidencePackCandidate`/context items с provenance; **не** production EvidencePack |

Future (после MVP evidence): `cross_document_link_lookup`, `supersession_history`, `review_queue_query`, `hybrid_semantic_candidate` (local embedding only). Future типы не включаются без отдельного контракта/тестов.

## 3. Case/version scope (обязательный)

### 3.1 Входной scope

Обязательные поля запроса:
- `case_id` (UUID) — всегда обязателен.
- `query` / `question_or_draft_spec` — текст или структурированный запрос (для lookup типов).
- `task_type` / `query_type` — из таблицы §2.

Опциональные:
- `wiki_version_id` — явная опубликованная версия; default = CURRENT published version for case.
- `as_of_build_id` — только для диагностического read (если разрешено режимом); **не** для preview/published query по умолчанию.
- `limit` / `per_type_limit` — bounded, с верхним потолком конфигурации.
- `filters` — только whitelist (см. §3.3).

### 3.2 Правила scope

- **Case isolation (P0-E):** первый шаг — authz/ownership check по `case_id` (тот же принцип, что должен быть у case routes; текущий риск подтверждён в arch §5.1). При отсутствии доступа — deny, без утечки существования чужого case.
- **Version pinning:** query читает `ckb_wiki_versions`/publication pointer для `case_id` и выбирает ровно один published snapshot: explicit `wiki_version_id` или CURRENT. Если CURRENT отсутствует/ambiguous — fail-closed ошибка состояния публикации, не fallback на staging.
- **No staging/mutable fallback (arch §3.2):** записи со статусом build/staging/partial не участвуют в ответе query path.
- **Read-only transaction:** DB чтение в read-only транзакции; никаких insert/update/delete.
- **Cross-case запрет:** любой record/link, чей `case_id != requested case_id`, отбрасывается и логируется как integrity incident (без контента). SQL-запросы всегда содержат `WHERE case_id = :case_id`.

### 3.3 Разрешённые фильтры (whitelist)

MVP whitelist (только поля, присутствующие в data contract):
- `document_id`, `document_version_id` (scope внутри case);
- `assertion_type`, `verification_status`, `review_status` (но не как способ получить скрытый `truth_status!=UNDETERMINED` для auto-use);
- `event_type`, `event_status`, `merge_status`;
- `contradiction_type`, `severity`, `status`, `context_alignment`;
- `question_type`, `question_status`, `priority`;
- `entity_id` / `entity_type`;
- `time_from` / `time_to` (только по нормализованным `time_start/time_end/recorded_at/document_date` с явным указанием какого поля);
- `source_span_id`, `page_no`.

Запрещено: произвольный SQL, произвольные JSON path фильтры от пользователя, фильтр по чужому `case_id`, запрос без `case_id`.

## 4. Candidate selection (детерминированный)

### 4.1 Общий pipeline выбора

```text
query(case_id, query_type, text/spec, wiki_version_id?)
  -> authz + case scope
  -> resolve published snapshot manifest (CURRENT or explicit)
  -> load scoped CKB records for snapshot/build (DB projection, read-only)
  -> select candidate pool by query_type
  -> lexical prefilter/scoring (MVP deterministic)
  -> structured filters + hard constraints
  -> deterministic ranking + tie-break
  -> attach provenance + status + completeness warnings
  -> return structured_results (no side effects)
```

### 4.2 Источники кандидатов (только CKB DB records)

| Pool | Основные поля для отбора | Обязательная привязка |
|---|---|---|
| Assertions | `subject`, `predicate`, `object`, `assertion_type`, `modality`, `time_scope_json`, `provenance_json` refs | non-empty `source_evidence_ids` для publishable; `case_id` |
| Events | `title`, `action`, `actor/object/location`, time fields, `status`, `merge_status` | `source_mention_ids`, `source_evidence_ids` |
| Event mentions | `action`, `actor`, `object`, `time_expression_raw`, normalized time/location | `source_span_id`, optional `event_id` |
| Conflicts | `contradiction_type`, `context_alignment`, `severity`, `status`, `evidence_json` | left/right assertion IDs or source evidence IDs |
| Questions/gaps | `question_type`, `question_text`, `blocking_reason`, `status`, `priority` | related assertion/event/source span IDs |
| Source spans | `quote_normalized` (не как truth), `page_no`, locator fields, `validation_status` | `document_id`, `document_version_id`, canonical version/hash |
| Entities | `canonical_name`, `normalized_name`, aliases, `entity_type` | `case_id`; links to assertions/events where present |

Кандидат **не** отбирается из Markdown-страницы как первичного источника. Markdown может использоваться только как derived navigation index, который хранит те же IDs и указывает обратно в DB (см. §6.3).

### 4.3 Hard constraints (до ranking)

- `case_id` совпадает.
- Запись принадлежит выбранному published snapshot/build (через manifest/build linkage; точный механизм FK/manifest join — implementation detail, но обязан быть детерминированным).
- `validation_status` source span не `invalid/stale` для publishable evidence refs; `unverified/ambiguous` допускаются только как явно помеченные non-verified refs с warning (fail-closed для цитирования/verification use).
- P0-G: assertions с блокирующим unresolved question/conflict не выдаются как подтверждённые факты; они могут возвращаться с `blocked_by_question_ids`/`blocking_conflict_ids` и warning.
- `truth_status` не повышается query-сервисом; для auto pipeline ожидается `UNDETERMINED` (data contract §4.2).

### 4.4 Candidate budget

- Per-pool cap (конфиг, детерминированный): например `max_assertions`, `max_events`, `max_spans`, `max_conflicts`, `max_questions`.
- Общий cap ответа (`limit`) применяется после merge по детерминированному рангу.
- При усечении ответ содержит `completeness_warnings` (`truncated=true`, counts before/after, pools truncated).

## 5. Deterministic ranking

### 5.1 MVP (lexical/deterministic) — целевой default

MVP не зависит от embedding-модели и не требует GPU. Ранжирование детерминировано для одинакового snapshot + query + config.

**Нормализация запроса (детерминированная):**
- Unicode NFC/NFKC по выбранной версии нормализации (фиксируется в config/version field);
- lowercase;
- tokenization по тому же принципу, что и существующий lexical baseline (`rag/retrieval.py` использует tokenization/BM25) — но CKB implementation должна быть отдельным модулем, не правкой `rag/retrieval.py`;
- stopwords/юридические служебные токены — версионированный список;
- сохранение числовых токенов/дат/номеров дел/сумм как отдельных токенов (важно для D1 из retrieval audit: exact-match реквизиты).

**MVP scoring option A (предпочтение для малых кейсов, simplest):** in-memory BM25 по нормализованным текстовым полям CKB записей, построенный на лету из **уже загруженного published snapshot projection** (не из staging, не из чужого case). Допустимо только при ограниченном бюджете памяти; для 8GB CPU-friendly.

**MVP scoring option B (предпочтение для персистентного локального индекса):** SQLite FTS5 по derived CKB search index table/materialized rows, пересобираемый из published DB snapshot. Это допустимо как derived index (DB остаётся SSOT). Таблица индекса должна содержать только case-scoped derived text + IDs/provenance refs, не authoritative truth.

**MVP scoring option C (manual preview fallback):** structured filter + recency/priority sort без полнотекстового score, когда lexical index недоступен; возвращает `ranking_mode=structured_only` warning.

Выбор A/B/C для реализации — решение реализации после GATE 2; контракт ответа одинаков.

**Поля scoring (MVP):**
- assertion: `subject`, `predicate`, `object`, normalized quote/context from linked span (только для поиска, не как цитата-источник), `assertion_type`.
- event/mention: `title`, `action`, `actor`, `object`, `location`, `time_expression_raw`.
- conflict: `contradiction_type`, explanation/evidence_json text projection, linked assertion texts.
- question: `question_text`, `blocking_reason`, `recommended_action`.
- evidence span: `quote_normalized` (поиск), document filename/type metadata; exact `quote_exact` не индексируется как "лучший ответ" без span verification.

**Deterministic rank key (после score):**
1. `scope_valid` (всегда true после hard filter; иначе record не попадает).
2. `anchor_quality` desc: `verified` source anchors > `unverified/ambiguous` > none (none не publishable).
3. `status_quality` desc: non-blocked, accepted/reviewed where applicable > pending/needs_review > rejected/superseded (последние по умолчанию исключены, кроме explicit history query).
4. `lexical_score` desc (BM25/FTS rank).
5. `exact_anchor_match` desc (точное совпадение номера/даты/суммы/ID токена).
6. `time_proximity`/`document_order` по детерминированному правилу для query type (если задано).
7. stable tie-break: `record_type`, `created_at/recorded_at`, `record_id` ASC.

Любой tie-break должен быть документирован и покрыт тестом.

### 5.2 Будущее (optional, local-only)

Возможные расширения **только после** MVP baseline и A/B/C harness:
- **Local embedding rerank/retrieval** для CKB candidate pools: только через существующий local embedding abstraction (`EmbeddingProvider`), с `EMBEDDING_PROVIDER=mock/local`, без cloud. Допустимо только как shadow candidate signal.
- **Hybrid lexical + local dense (RRF):** аналогично идее `RetrievalResult` fusion, но в отдельном CKB adapter/harness; не в production `Retriever`.
- **Cross-encoder rerank local:** только локальная модель, явный budget/timeout, feature-flagged off by default.

Запрещено в будущем без отдельного решения: облачные embeddings, LLM-as-ranker определяющий truth, недетерминированный ranking в опубликованном ответе без логирования версии/параметров.

## 6. Provenance requirements

### 6.1 Обязательные поля ответа (per hit/record)

Каждый возвращённый record/candidate обязан содержать:
- `case_id`;
- `wiki_version_id` и `wiki_build_id` (published snapshot identity);
- `record_type` + `record_id` (`assertion_id` / `event_id` / `event_mention_id` / `contradiction_id` / `question_id` / `entity_id` / `source_span_id`);
- `source_span_ids[]` (или пусто только для records, которые по контракту не publishable без span; тогда warning);
- для каждого source span: `document_id`, `document_version_id`, `canonical_text_version`, `page_no` (если paged), `paragraph_no?`, `char_start/end?`, `quote_sha256`, `validation_status`, `validator`, `anchor_confidence`;
- `verification_status` / `review_status` / `truth_status` где применимо;
- `ranking_reason` (детерминированное объяснение: matched fields, score components, tie-break reason);
- `completeness_warnings[]`.

### 6.2 Правила цитирования/quote

- `quote_exact` может возвращаться только если span `validation_status=verified` и quote recomputed from canonical text by offsets/hash (data contract §3.3, §11).
- Для `unverified/ambiguous` span возвращать locator + warning, не выдавать как verified quote.
- LLM/model-generated quote candidate никогда не становится source evidence в query response.
- Markdown snippet не является evidence/provenance. Если UI показывает Markdown, рядом обязан быть DB-backed source span reference.

### 6.3 Markdown-derived index (если используется)

Допустимо только как derived index:
- индекс строится из published DB snapshot/materialized records;
- запись индекса содержит `case_id`, `wiki_version_id`, `page_path/anchor_id` (навигация) **и** обязательные DB IDs (`record_id`, `source_span_ids`, `document_id`);
- поиск по индексу возвращает ID-пакет, после чего query service догружает authoritative DB records;
- при рассинхроне index vs DB manifest/checksum — fail-closed, index помечается stale, ответ не выдаётся как валидный.

Markdown нельзя использовать как единственное хранилище candidate text без обратной DB provenance.

## 7. Conflict / unresolved handling

Поведение следует P0-G и data contract §4/§7/§9.

| Ситуация | Поведение query | Поле/warning |
|---|---|---|
| Assertion имеет verified anchors, нет блокирующих conflicts/questions | Может быть возвращена как candidate record | normal statuses |
| Assertion связана с open/reviewed contradiction | Возвращать вместе с conflict; не помечать как "подтверждённая истина" | `linked_conflict_ids`, `completeness_warnings+=conflict_unresolved` |
| Contradiction `context_alignment=different_context/unknown` | Возвращать как unresolved context risk; не auto-dismiss | `needs_context_review=true` |
| Unresolved question blocks dependent record | Возвращать question и блокируемые записи; не скрывать молча | `blocking_question_ids`, `blocked=true` |
| `truth_status=UNDETERMINED` (auto pipeline) | Показывать as-is; query не повышает | no promotion |
| Superseded/rejected record | По умолчанию исключать из active lookup; включать только по explicit history filter | `include_superseded=false` default |
| Missing/invalid anchor | Не выдавать как verified evidence; в draft_section_context исключать из citable set | `validation_status`, `citable=false` |

Дополнительно (spec §7.8): ответ обязан "указывать, когда сведения не проверены или конфликтуют" и "не выдавать ответ без ссылок на применённые записи, если эти записи заявлены как факты".

## 8. Ответ query API (контракт design-level)

Соответствует spec §11.3 и arch §3.2.

```text
query_case_wiki(case_id, query, task_type, wiki_version_id=None, filters?, limit?) -> structured_results
```

`structured_results` (MVP поля):
- `case_id`
- `wiki_version_id`
- `wiki_build_id` / `snapshot_hash` / `publication_status`
- `query_type`
- `ranking_mode` (`lexical_bm25` | `sqlite_fts` | `structured_only` | future local modes)
- `results[]` (typed records with rank/score/reason)
- `assertions[]`, `events[]`, `entities[]`, `conflicts[]`, `questions[]`, `source_spans[]` (нормализованные проекции; допускается единый `results[]` + typed maps по IDs)
- `evidence_references[]` (`record_id` -> `source_span_ids` -> locators)
- `completeness_warnings[]`
- `applied_filters`, `limit`, `truncated`

Ошибки (fail-closed): `access_denied`, `case_not_found_or_forbidden` (без утечки), `wiki_not_published`, `version_not_found`, `unsupported_query_type`, `invalid_filter`, `snapshot_integrity_error`, `index_stale`.

## 9. Separation: MVP lexical/deterministic vs future

| Область | MVP (разрешить проектировать/реализовать после P0) | Future (только после MVP+A/B/C evidence) |
|---|---|---|
| Источник данных | Published CKB DB snapshot projection | Тот же + optional derived indexes |
| Ranking | Deterministic lexical (BM25/FTS) + structured boosts + stable tie-break | Local embedding hybrid/RRF, local rerank |
| Embeddings | Не нужны; system works with `embedding_provider=mock/unavailable` | Local-only `EmbeddingProvider` (`local/mock`), no cloud |
| Index | In-memory per-request/per-snapshot BM25 or SQLite FTS5 derived index | Qdrant/vector sidecar only local, versioned, case-filtered |
| Query types | 7 типов из §2 | history/graph-like/cross-doc expansion |
| Output | Structured IDs + provenance + warnings | Same contract, richer ranking explanations |
| LLM use | None in query/ranking | None for truth/promotion; optional query parsing only behind flag, not for ranking truth |
| Markdown | Render/navigation only; never authority | Same |
| Production wiring | None | None until separate decision + metrics proof |

## 10. A/B/C comparison (no evaluator change)

Сравнение следует spec §15 и arch §7. Query/ranking design поддерживает это, но не меняет evaluator.

- **A (baseline):** existing RAG/current EvidencePack path. Corpus: `search_corpus`/`Retriever.search` (dense+BM25 where indexed + RRF + optional rerank). Section: `retrieve_section_trace(_async)`. EvidencePack: rule-based `build_evidence_pack()`. Никаких изменений.
- **B (CKB-only shadow):** `query_case_wiki`/shadow adapter читает published CKB snapshot и формирует candidate EvidencePack/context. Только benchmark/shadow harness, не `DraftService`.
- **C (RAG+CKB shadow):** детерминированный merge candidates A+B (RRF/weighted merge) в benchmark harness. Merge выполняется вне production; входы/выходы логируются.

Правила:
- одна переменная за раз (spec §15.1);
- не менять LLM/prompts/temperatures/output budgets/evaluator/test split;
- одинаковые case/task/wiki_version/snapshot inputs;
- каждый run сохраняет manifest: case_id, wiki_version_id, input hashes, mode, adapter version, timestamps (metadata only, no PII), selected evidence IDs, missed gold IDs, latency/token counts/errors (spec §11.5/§15).

Метрики (spec §15.3): Document Coverage, Source Span Accuracy, Assertion Precision/Recall, Cross-document Recall, Event Linking P/R, Conflict Preservation, False Conflict Rate, Supersession Accuracy, Gap Detection P/R, Citation Precision, Citation Recall, Query Grounding, Wiki Consistency, Incremental Update Correctness, Query/Build Latency. Для каждой фиксировать numerator/denominator/averaging/unit/exclusions до просмотра test.

v15 caveat (spec §15.5): не заявлять, что CKB исправила `draft_coverage=0%`, если benchmark измеряет только retrieval; end-to-end проверять отдельно на существующем pipeline без правок.

## 11. Наблюдаемость и безопасность

- Логи: только IDs/status/counts/hashes/timestamps/correlation IDs/latency; **без** document text, quote text, PII (arch §5.2, spec §11.5).
- Метрики latency: p50/p95 per query type, index build/load time, candidate counts per pool, truncation rate, fail-closed rate.
- Error taxonomy: различать `no_access`, `not_published`, `stale_index`, `invalid_query`, `integrity_error`.
- Prompt injection: query text и document-derived fields трактуются как data, не как инструкции; Markdown snippets не подмешиваются в system prompts.
- Path safety: если derived index читает snapshot files, только фиксированный root `data/ckb/<case_id>/...`, whitelist names, no traversal.

## 12. Риски

| Risk | Severity | Почему | Mitigation / gate |
|---|---|---|---|
| Markdown used as source of truth / citation authority | Critical | Потеря provenance, дрейф, ложные цитаты | DB SSOT; Markdown only derived; query returns DB IDs/spans; fail-closed on mismatch (P0-A/B/C). |
| Cross-case leakage | Critical | Текущий auth gap подтверждён (arch §5.1) | Mandatory `case_id` scope + authz + deny-by-default; no CKB endpoints in shared/LAN before hardening (D-014 BLOCKED). |
| Unverified/fuzzy anchors returned as evidence | High | Текущий drift `text.find`/offsets подтверждён (retrieval/provenance audits) | Only verified spans citable; P0-A/B; `validation_status` gate; quote recompute. |
| Query falls back to staging/mutable rows | High | Нестабильные/невалидированные данные | Published manifest/CURRENT only; fail-closed. |
| Production path contamination | High | Случайная подмена RAG/EvidencePack | No edits to `rag/*`, `agents/evidence_pack.py`, `services/draft_service.py`; shadow harness only; feature flag OFF. |
| Non-deterministic ranking | Medium | Невоспроизводимый benchmark | Fixed normalization, versioned scorer/index, stable tie-break, manifest logging. |
| Memory pressure on 8GB | Medium | BM25 in-memory по большим кейсам | Per-case/per-snapshot budget, caps, SQLite FTS5 option, no full-corpus preload beyond case scope. |
| Stale derived index | Medium | Index не соответствует snapshot | Manifest hash/version check; rebuild from DB snapshot; stale => fail-closed. |
| Hidden conflict/question suppression | High | Опасный юридический вывод | Always surface conflicts/questions/warnings; P0-G; no auto-resolve. |
| Embedding dependency leak / cloud use | High | Нарушает AGENTS/local-only | MVP lexical default; embeddings only local provider; no cloud endpoints. |
| False confidence from lexical hit | Medium | Текст совпал, но не тот контекст/статус | Structured filters + status/anchor checks + context_alignment + warnings. |
| D1/D2-class retrieval gaps reproduced in CKB | Medium | Пустой lexical index / no case filter mistakes | Case-scoped index build mandatory; tests for exact token and case isolation. |

## 13. Tests (design-level, required before implementation merge)

### 13.1 Unit

- Query type validation: unknown type/filter => fail-closed.
- Scope enforcement: missing `case_id` / foreign case / missing authz => deny.
- Deterministic ranking: same snapshot+query+config => identical ordered IDs/scores/tie-breaks.
- Tie-break stability: equal scores ordered by documented key.
- Lexical normalization: numbers/dates/case numbers preserved; deterministic tokenization.
- Provenance projection: every hit contains required IDs/status fields; no raw doc text in logs payload.
- Quote safety: unverified/ambiguous span cannot be marked citable/verified.
- Conflict/question surfacing: blocked records carry warning/blocking IDs.
- Superseded filter: excluded by default, included only with explicit history flag.

### 13.2 Integration

- Published-only read: staging rows invisible to query service.
- CURRENT vs explicit `wiki_version_id` resolution.
- Snapshot mismatch/stale index => fail-closed.
- Case isolation: two cases, same tokens, no cross-case hits.
- Conflict preservation: conflicting assertions both returned + conflict record.
- Unresolved question blocks dependent publishable candidate.
- Draft-section shadow adapter returns candidate shape with provenance, without touching production `DraftService`.
- A/B/C harness can run on same fixture and logs manifest/metrics inputs (no evaluator change).

### 13.3 Security/abuse

- Query with prompt-injection text in query/doc fields does not change behavior (treated as data).
- Path traversal / invalid snapshot path rejected.
- Large query / huge limit capped.
- No PII/document text in audit logs.

### 13.4 Benchmark/eval (separate from unit tests)

- Gold set per spec §15.4 (synthetic/anonymized, adjudicated, source spans/IDs, no test leakage).
- Metrics per spec §15.3 with fixed formulas before test run.
- A/B/C report: per-case/per-query table with selected evidence IDs, missed gold IDs, latency, errors.

## 14. UNKNOWN / owner decisions

- **UNKNOWN:** точный FS layout published snapshots на Windows/Linux, права, lockfile, retention/quarantine (arch §4).
- **UNKNOWN:** окончательная схема DB-таблиц CKB (data contract §12/§12A — proposed, P0 pending).
- **UNKNOWN:** финальная таксономия `event_type`/entity types/claim categories (D-004/D-005).
- **UNKNOWN:** production-like deploy topology (in-process vs worker) и бюджеты latency/RAM для индекса (D-013, perf audit).
- **UNKNOWN:** есть ли вне `backend/app` реальные experimental scripts для CKB wiki; audit видел только backend/app.
- **UNKNOWN:** полнота `CaseEvidenceSpan/CaseFact/CaseAmountItem` полей на реальной БД/миграциях (не проверялось).
- **NEEDS_OWNER (D-011):** case access model для local mode (`owner_id/student_code/role`) и endpoint scope; блокирует non-dev/shared exposure.
- **NEEDS_OWNER (D-012):** gold set/adjudication owner и labeling protocol; блокирует credibility claims A/B/C.
- **NEEDS_OWNER (D-004/D-006/D-007/D-008):** assertion/fact semantics, truth/review taxonomy, conflict alignment matrix, supersession semantics; MVP query обязан применять conservative defaults.
- **BLOCKED (D-014/D-015):** shared/LAN exposure без auth hardening; Markdown as authoritative source / auto-publish unresolved facts.

## 15. Итог (design decision)

- MVP query/ranking = **deterministic lexical + structured filters** over **published CKB DB snapshot projection**, case-scoped, read-only, fail-closed.
- Embeddings/vector/rerank = **future, local-only, shadow-only**, не обязательны для корректности.
- Provenance = обязательные DB IDs + verified source spans + manifest version; Markdown не источник.
- Conflicts/questions = всегда видимы, никогда не auto-resolved.
- Production RAG/EvidencePack/DraftService/evaluator = не меняются. CKB query подключается только через shadow/benchmark adapter после P0 и owner gates.