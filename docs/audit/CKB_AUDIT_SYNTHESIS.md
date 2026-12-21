# CKB — Audit Synthesis и GATE 1

> **Superseded GATE 1 synthesis.** Current documents: `docs/architecture/CKB_GATE2_DECISION.md`, `docs/testing/CKB_GATE3_DECISION.md`.


Дата: 2026-12-06  
Baseline: `docs/audit/CKB_BASELINE.md`  
План: `docs/audit/CKB_WORKPLAN.md`  
Статус: **GATE 1 — PASS**; GATE 2 — NOT PASSED (архитектура ещё не утверждена).

## 1. Что проверено

Получены и приняты 20 read-only отчётов:

- repository/provenance/retrieval/facts/storage/API: 0, 1, 2, 3, 0b, 0c, 2b;
- security/local runtime/injection/operations/performance: 4, 4b, 4c, 4d, 4e;
- legal risk/corpus separation: 3b, 3c;
- evaluation/tests/corpus/benchmark: 5, 5b, 5c, 5d;
- agent output/wiki rendering: 9b, 9c.

Координатор выборочно сверил ключевые утверждения с кодом:

- CKB-флагов, CKB-тестов и wiki-кода в `backend/app`/`backend/tests` нет;
- offsets действительно используют `text.find(...)` с fallback на cursor
  (`backend/app/ingestion/chunking.py:123-149`);
- BM25 индексируется только для `legal_laws`
  (`backend/app/rag/shared.py:81`), а не для `case_documents`;
- `can_access_case`/owner-guard в case/draft/claims routes не найден;
- `POST /api/documents/render` вызывает `export_docx` без export gate
  (`backend/app/api/routes/core.py:86-113`);
- `validate_claim_citations` вызывается с пустыми
  `facts_by_id/evidence_by_id/documents_by_id`
  (`backend/app/services/draft_service.py:708-713`);
- `DocumentVersionRegistry` — in-memory dict без БД
  (`backend/app/services/document_versions.py:3,92`);
- event identity v1: 90/60, при этом `event_registry` имеет отдельный
  builtin fallback.

Product-код, миграции, конфиги и данные не изменялись. `git status` содержит
только новые audit-документы.

## 2. Подтверждённая картина

### 2.1. Два ingestion-пути

- legacy `app.ingestion.pipeline` — основной;
- case-evidence ingestion с manifest/job/lease/retry — additive и флаговый.

### 2.2. EvidencePack

Строится rule-based из всех `CaseDocument.text` дела
(`DraftService.build_pack` → `build_evidence_pack`), а не из
верифицированных spans. Retrieval и EvidencePack — разные контуры.

### 2.3. Retrieval

Qdrant + in-memory BM25 + RRF (+ rerank). Для `case_documents` BM25
фактически не прогрет; `/api/search` не передаёт case/document filters.
Section retrieval использует trace context + optional dense.

### 2.4. Факты, события, конфликты

Единица анализа смешанная: chunk / fact mention / assertion / event.
Event identity детерминированная (90/60), auto-merge ограничен;
negation/correction/supersession не first-class. Dispute/contradiction
модели есть, но эксплуатационный wiring не подтверждён.

### 2.5. Provenance

Есть `document_id/page/paragraph/char_start/char_end/anchor`, evidence span
и source resolver. Но exact quote reconstruction не гарантирован:
offsets эвристические, page mapping считается двумя способами, OCR bbox не
сохраняется, version lineage отсутствует.

### 2.6. Storage

ORM в целом переносим SQLite↔PostgreSQL. Есть evidence/fact/event/dispute/
contradiction/job/lease таблицы. Нет CKB manifest/version/assertion/entity/
question/wiki-publication таблиц. `replace_for_case`/delete+insert ломают
историю; DB-гарантии одного активного build нет.

### 2.7. Wiki

Готового Case Wiki renderer/publisher/CURRENT/rollback нет. DOCX export не
является Markdown/HTML-safe. `POST /api/documents/render` обходит export
gate. Timestamps `now(UTC)` мешают byte-identical публикации.

### 2.8. Security

`AUTH_MODE=off` по умолчанию; case isolation в routes/repo не guaranteed;
audit не case-scoped; XLSX/PPTX/EML не поддержаны; injection guard в
ingestion warning-only; URL-scheme sanitizer отсутствует.

### 2.9. Evaluation

CKB gold set, splits, adjudication и A/B/C runner отсутствуют. Существующие
v6/v7/v15-метрики нельзя напрямую сравнивать с CKB. Минимальный gold set
покрывает 0/10 сценариев полностью, 6/10 частично, 3/10 отсутствуют.

### 2.10. Operations

Нет backup/restore/runbook/log rotation для CKB; compose ссылается на
отсутствующие Dockerfile; удаление кейса не подтверждает очистку Qdrant/
derived artifacts.

## 3. Разрешённые расхождения

1. **«CKB уже есть»** — нет. Термин и код отсутствуют; есть только
   смежные сущности.
2. **«Markdown заменит RAG»** — нет. Markdown-only = NO; допустим только
   derived read-only индекс/shadow provider после GATE 2.
3. **«Case isolation есть»** — частично: FK/фильтры есть, enforcement в
   routes/repo не guaranteed.
4. **«Event linking можно включить»** — нет. Детерминированные правила есть,
   но probabilistic linking без risk owner запрещён.
5. **«CKB task types известны из кода»** — 9b не нашёл внешний spec в
   workspace и пометил mapping как UNKNOWN. Координатор передаст spec
   архитектору; это не дефект кода.
6. **«Тесты зелёные, значит CKB готова»** — нет. Baseline зелёный, но
   CKB-тестов/флагов/режимов нет.

## 4. GATE 1 checklist

- [x] все 20 отчётов получены;
- [x] ключевые утверждения выборочно сверены с `path:line`;
- [x] расхождения перечислены и разрешены;
- [x] CONFIRMED/HYPOTHESIS/UNKNOWN разделены;
- [x] product-код/миграции/конфиги/данные не изменены;
- [x] baseline tests/lint/types известны;
- [x] blockers для GATE 2 сформулированы.

**GATE 1: PASS.**

## 5. Решения, обязательные до GATE 2

Без владельца проекта/юридического risk owner нельзя фиксировать:

1. единицу анализа: assertion как primary, event как aggregate;
2. event identity keys и допустимость auto-merge;
3. `confidence` ≠ truth; `truth_status=UNDETERMINED` по умолчанию;
4. conflict dimensions/context alignment;
5. supersession/valid_time/recorded_at/document_date/ingested_at;
6. формулировки missing evidence: «не обнаружен в проверенном корпусе»;
7. human review state machine и audit trail;
8. политику case access (owner_id/student_code/role) и retention;
9. состав gold set и adjudication owner;
10. режим после прототипа: `BUILD_ONLY` или `SHADOW`, не `ACTIVE`.

## 6. Ограничения для GATE 2

Архитектура обязана:

- оставить БД источником истины, Markdown — материализацией;
- ввести append-only history и supersession без удаления;
- гарантировать exact quote по canonical text + version/hash;
- обеспечить case isolation и read-only published snapshot;
- публиковать Wiki атомарно с manifest/checksum/rollback;
- не менять production RAG, prompts, Draft Orchestrator, preflight,
  evaluator и `DRAFT_STRUCTURED_OUTPUT_ENABLED`;
- оставить `CASE_KNOWLEDGE_WIKI_ENABLED=false` по умолчанию;
- использовать только локальный runtime.

## 7. Следующее действие

GATE 1 PASS. Запускается SUBAGENT 6 — Architecture & Data Contract.
Ему передаются все 20 отчётов и внешний spec. Результат:

- `docs/architecture/CASE_KNOWLEDGE_WIKI_ARCHITECTURE.md`;
- `docs/architecture/CASE_KNOWLEDGE_DATA_CONTRACT.md`.

До review и утверждения этих документов волна реализации 7–12 не
запускается.