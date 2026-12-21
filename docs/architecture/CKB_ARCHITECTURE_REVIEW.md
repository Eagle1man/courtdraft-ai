# CKB — Architecture GATE 2 Review

> **Superseded review.** Current document: `docs/architecture/CKB_GATE2_DECISION.md`.


Дата: 2026-12-06  
Роль: независимый GATE 2 reviewer (read-only)  
Режим: код/миграции/конфиги/данные не менялись; проверяемые документы не редактировались; создан только этот отчёт.

## 1. Verdict

**VERDICT: CONDITIONAL PASS (design-only, GATE 2 не закрыт для реализации без amendments).**

Архитектура и data contract в целом задают правильное направление (DB SSOT, Markdown derived, shadow-only, local-only, no ACTIVE, append-only intent). Но есть P0-пробелы, которые блокируют безопасное начало реализации: неполный persisted version/canonical-text contract при подтверждённом in-memory `DocumentVersionRegistry` и offset-drift; недоопределённая транзакционная публикация DB↔FS/CURRENT; неполная мостовая модель между существующими trace/fact/event/span сущностями и новыми CKB-таблицами; недостаточная конкретизация auth/case-isolation enforcement для CKB endpoints/worker/query; отсутствие воспроизводимого benchmark/gold protocol. Production-like shadow/активация дополнительно BLOCKED owner decisions и ops/security prerequisites.

## 2. Изученные входы

### Спецификация / целевые документы
- `C:\Users\diorl\AppData\Local\Temp\opencode\uploads\27d7d991-97b1-4f2c-b35b-747fa83bf052\COURTDRAFT_CASE_KNOWLEDGE_WIKI_OPENCODE_SPEC.md` (прочитан полностью построчно через диапазоны: 1-771, 772-1542, 1543-1753; ключевые секции §1.3,2,3,6,7,10-17,21 проверены).
- `docs/architecture/CASE_KNOWLEDGE_WIKI_ARCHITECTURE.md`
- `docs/architecture/CASE_KNOWLEDGE_DATA_CONTRACT.md`

### Аудиты (20 CKB-аудитов + synthesis/baseline)
- `docs/audit/CKB_AUDIT_SYNTHESIS.md`
- `docs/audit/CKB_BASELINE.md`
- `docs/audit/CKB_REPOSITORY_RECONNAISSANCE.md`
- `docs/audit/CKB_PROVENANCE_AUDIT.md`
- `docs/audit/CKB_RETRIEVAL_EVIDENCEPACK_AUDIT.md`
- `docs/audit/CKB_FACT_EVENT_CONFLICT_AUDIT.md`
- `docs/audit/CKB_STORAGE_AUDIT.md`
- `docs/audit/CKB_API_CLI_AUDIT.md`
- `docs/audit/CKB_PERFORMANCE_BUDGET_AUDIT.md`
- `docs/audit/CKB_LEGAL_CORPUS_SEPARATION.md`
- `docs/audit/CKB_LEGAL_RISK_DECISIONS.md`
- `docs/audit/CKB_MARKDOWN_SEARCH_FEASIBILITY.md`
- `docs/audit/CKB_TEST_CORPUS_INVENTORY.md`
- `docs/audit/CKB_WIKI_RENDERING_AUDIT.md`
- `docs/audit/CKB_AGENT_OUTPUT_CONTRACT_AUDIT.md`
- `docs/security/CKB_SECURITY_AUDIT.md`
- `docs/security/CKB_LOCAL_MODEL_CAPABILITY.md`
- `docs/security/CKB_PROMPT_INJECTION_TEST_PLAN.md`
- `docs/evaluation/CKB_EVALUATION_AUDIT.md`
- `docs/evaluation/CKB_BENCHMARK_HARNESS_AUDIT.md`
- `docs/testing/CKB_TEST_GAP_AUDIT.md`
- `docs/operations/CKB_OPERATIONS_AUDIT.md`

### Точечная code-верификация (`path:line`, выборочно)
- `backend/app/config.py` — подтверждено отсутствие CKB-флагов (поиск `case_knowledge_wiki|CKB` = нет совпадений).
- `backend/app/main.py` — подтверждено отсутствие CKB router wiring (поиск `case_knowledge_wiki|CKB` = нет совпадений).
- `backend/app/agents/evidence_pack.py:656` — `build_evidence_pack(...)` (CONFIRMED).
- `backend/app/services/draft_service.py:78,109,257` — `build_pack/apply_law_context/generate` (CONFIRMED).
- `backend/app/api/routes/core.py:20,62,86-92` — `/api/search` и generic `/api/documents/render` вызывает `export_docx` без export gate (CONFIRMED).
- `backend/app/auth/access.py:11` — `can_access_case(...)` существует (CONFIRMED; использование в CKB-пути не доказано аудитами).
- `backend/app/verification/source_span_resolver.py:223` — `resolve_span(...)` (CONFIRMED).
- `backend/app/services/document_versions.py:84,92,136,157,229` — `DocumentVersionRegistry` с in-memory `self._versions` (CONFIRMED).
- `backend/app/ingestion/chunking.py:123-133,412-425` — `text.find` + cursor fallback (CONFIRMED).
- `backend/app/services/case_evidence_ingestion.py:121,162,169,222,508,593,613,774,905,958` — SHA256 source hash и дедуп по `(case_id, source_hash)`/manifest.source_hash (CONFIRMED).

## 3. Таблица GATE 2 (PASS / FAIL / CONDITIONAL)

| # | Пункт GATE 2 | Статус | Evidence | Комментарий |
|---|---|---|---|---|
| 1 | DB — source of truth, Markdown — derived/materialized, no RAG replacement | PASS (design) | Spec §1.3/5/7.7-7.8/12.1; `CASE_KNOWLEDGE_WIKI_ARCHITECTURE.md` §§2.1,3.2,4,5.2,7,11; `CASE_KNOWLEDGE_DATA_CONTRACT.md` §§0,3.3,10.3,11,13; `CKB_MARKDOWN_SEARCH_FEASIBILITY.md` вывод NO replacement. | Формулировка в docs корректная. Реального CKB-кода нет (поиск по backend/app пуст) — это ожидаемо для design-only. |
| 2 | Переиспользование существующих компонентов vs новые, без дублирования | CONDITIONAL | Арх. §§1,2.2,2.3,8; Data Contract §§1,12; code spot-check: EvidencePack/DraftService/source_span_resolver/chunking/document_versions/case_evidence_ingestion подтверждены. | Переиспользование перечислено верно, но bridge-правила неполные: риск параллельных truth-слоёв (`ckb_*` vs existing `CaseFact/CaseEvent/CaseEvidenceSpan/CaseDispute`). Нужен явный mapping/SSOT matrix и запрет dual-write без владельца. |
| 3 | Data contract: stable IDs, SourceSpan, Assertion, Event/Mention, Entity, Contradiction, Supersession/temporal, Question/Gap | CONDITIONAL | Data Contract §§2-10,12-13; Spec §6.1-6.8. | Базовые поля есть. Не хватает: обязательной модели получения persisted `document_version_id/canonical_text_version`; конкретных identity keys/tolerance/decision matrix для Event; context-alignment matrix для Contradiction; явной state machine для supersession/review; правила единичного authoritative `evidence_id` mapping (сейчас двусмысленно). |
| 4 | Persisted document version/canonical text: достаточно ли контракта при in-memory `DocumentVersionRegistry`; где хранится `document_version_id`/`canonical_text_version`; как получать exact offsets при текущем `text.find`+cursor fallback | FAIL (P0 gap) | Code: `document_versions.py:84,92,136,157,229` (in-memory); `chunking.py:123-133,412-425` (find+cursor); `source_span_resolver.py:223` (locator only). Audits: `CKB_PROVENANCE_AUDIT.md` P-001..P-004,P-007,P-009; `CKB_AUDIT_SYNTHESIS.md` §2.5. Contract §3 требует version/hash, но не определяет persisted storage/source. | Контракт недостаточен для реализации. Без DB-persisted version/canonical text и fail-closed span builder CKB не сможет гарантировать exact provenance. Текущий fallback offsets нельзя использовать как publishable CKB anchor source. |
| 5 | Публикация: DB transaction + filesystem CURRENT, checksum, rollback; порядок при сбое между DB commit и FS rename; уникальность одного CURRENT на case | CONDITIONAL | Arch §4; Contract §10; Ops audit §4/6; Wiki rendering audit §2.4. | Направление правильное, но протокол не атомарен на границе DB/FS. Не определены: порядок commit/rename, fsync, lock per case, crash recovery/idempotency, compare-and-swap CURRENT, поведение при partial publish, признак published-valid. Уникальность одного CURRENT на case заявлена, но нет DB-constraint/уникального индекса в контракте. |
| 6 | Read-only/case isolation/auth; что реально BLOCKED до owner decisions | CONDITIONAL | Arch §5, §10 D-011/D-014; Security audit C1-C3/H1/H4; API/CLI audit R1; code: `auth/access.py:11` exists but not enforced (per audits), `core.py:86-92` render без gate. | Design требует enforcement, но текущие security gaps подтверждены. До D-011/D-014 и реализации authz нельзя выставлять shared/LAN CKB endpoints. Read-only query должен быть отдельным path без side effects и без generic render bypass. |
| 7 | Флаги/режимы; default OFF; ACTIVE запрещён | PASS | Arch §6; Spec §12.1; config/main spot-check: CKB flags/routes отсутствуют сейчас. | Контракт режимов корректный (`OFF/BUILD_ONLY/SHADOW/MANUAL_PREVIEW`, ACTIVE запрещён). Нужно сохранить default OFF и не подключать router при OFF. |
| 8 | Shadow EvidencePack adapter: candidate, не production | PASS (design) | Arch §3.3, §7; Retrieval audit §7-9; code: `draft_service.py:78 -> evidence_pack.py:656` production path подтверждён. | Граница описана верно. Требуется запрет импорта/вызова из `DraftService`/prod routes и явный marker `source=ckb_shadow`/candidate. |
| 9 | Benchmark A/B/C: достаточно ли протокола, чего не хватает для воспроизводимости/gold set | CONDITIONAL | Arch §7; Spec §15; `CKB_EVALUATION_AUDIT.md`; `CKB_BENCHMARK_HARNESS_AUDIT.md`; `CKB_TEST_GAP_AUDIT.md`. | A/B/C направление есть, но протокол невоспроизводим: нет CKB gold set, splits, adjudication owner/process, manifest schema (case/question IDs, dataset/doc hashes, model/prompt/config/seed/code rev), формул numerator/denominator, raw artifact schema, dedupe/micro-macro rules в исполняемом harness. |
| 10 | Security: injection/data-only, sanitization, export/render bypass, logs/PII | CONDITIONAL | Security audit H1/H3/H4/M1-M6; Prompt injection plan; Wiki rendering audit risks; code: `core.py:86-92` generic render bypass. | Угрозы описаны корректно, но CKB-specific controls не доведены до implementable contract: allowlist URL schemes, markdown/HTML sanitizer, no-fetch/no-tool policy, redaction policy для audit/logs, PII fixtures/tests, fail-closed publish gate. |
| 11 | Operations: backup/restore/retention/RPO-RTO, worker topology | FAIL for production-like readiness (design gap) | `CKB_OPERATIONS_AUDIT.md` (no backup/restore/runbook/retention/CURRENT/checksum verification/orphan cleanup; no CKB worker); Arch §9/§10 D-013. | Для local design-only это фиксируемый gap, но для shadow/production-like gate недостаточно. Нужны runbook, backup scope, restore drill, retention, RPO/RTO, worker topology и observability. |
| 12 | File ownership SUBAGENT 7–12: нет ли пересечений/общих файлов | CONDITIONAL | Arch §8; API/CLI audit; Benchmark harness audit. | Явных пересечений по именам мало, но есть конфликтные зоны: shared interfaces/DTOs, location scripts (`backend/scripts` vs `scripts`), кто владеет router registration/config (`main.py`, `config.py`) — они вне ownership и должны быть coordinator-only; migration/repo interface dependency между 7 и 8/9/10 не расписана. |
| 13 | Owner decisions D-001..D-015: какие действительно блокируют GATE 2, а какие можно отложить до соответствующей фазы | CONDITIONAL | Arch §10; Legal risk decisions D1-D8; Security/Ops/Eval audits. | Реестр есть, но классификация слишком грубая. D-001..D-003 уже фиксируют рамку. Блокируют GATE 2 для реализации: D-011 (минимальная authz/case-scope модель) и контрактная фиксация fail-closed для D-014/D-015. Остальные можно частично отложить, но только с conservative defaults и явной пометкой blocked-scope. |
| 14 | Не выданы ли HYPOTHESIS за CONFIRMED; нет ли выдуманных таблиц/файлов; проверь ключевые `path:line` выборочно | CONDITIONAL | Арх/Data Contract используют CONFIRMED/HYPOTHESIS/UNKNOWN; spot-check ключевых path:line пройден (см. раздел 2). | Грубых выдуманных существующих файлов/таблиц не найдено. NEW таблицы помечены как proposed. Но есть формулировки, которые надо ужесточить: bridge на существующие `CaseEvent/CaseEvidenceSpan` не должен читаться как утверждённый production mapping; `event builder/registry/dispute analyzer` есть в коде, но wiring/production use не подтверждён — это корректно отражено, но в implementation plan нельзя считать их готовой интеграцией. |

## 4. Обязательные amendments до реализации (P0)

1. **P0-A Provenance/version SSOT (блокирует п.3/4/5/9).** Добавить в data contract DB-persisted сущности/поля: `document_version_id` (immutable), `canonical_text_version` (hash нормализованного текста/страниц), `source_text_hash`, `extractor_version/ocr_version/normalization_version`, связь с manifest/page/span, статус версии. Явно запретить in-memory registry как CKB SSOT (`document_versions.py` только не-SSOT reference).
2. **P0-B Exact offsets/fail-closed anchors.** Зафиксировать алгоритм формирования offsets: не `text.find` + cursor fallback; offsets считаются по каноническому тексту/versioned page map. Любая неоднозначность (`ambiguous`, cursor fallback, quote not found, hash mismatch) => `validation_status!=verified`, запись непубликуемая.
3. **P0-C Bridge/anti-duplication matrix.** Для каждого existing entity (`CaseEvidenceSpan`, `DocumentSpan`, `CaseFact*`, `CaseEvent*`, `CaseDispute/CaseContradiction`) указать: reuse-as-is / adapter-read / new CKB table / forbidden duplicate. Запретить второй source of truth и silent dual-write.
4. **P0-D Publication atomicity protocol.** Описать порядок: stage files -> fsync -> DB tx (build/version rows + current pointer candidate) -> atomic `CURRENT.tmp -> CURRENT` rename -> post-verify -> commit/mark published. Зафиксировать rollback для каждого сбоя (до DB commit, после DB commit до rename, после rename до verify). Добавить lock per `case_id` и unique invariant «один current published version на case».
5. **P0-E Case isolation/authz contract.** Для всех CKB endpoints/CLI/jobs/query/materializer: обязательный `case_id` scope, authz check (reuse/extend `can_access_case` policy), deny-by-default в shared mode. Явно запретить использование generic `/api/documents/render` и незащищённых case routes как шаблон.
6. **P0-F Mode/flag gate.** В контракте реализации зафиксировать: config default OFF, router not mounted when OFF, runtime guard fail-closed, no ACTIVE, no production DraftService/RAG/orchestrator/preflight/evaluator wiring.
7. **P0-G Data model decisions as conservative defaults.** До owner decisions D-004..D-008 разрешить только conservative schema: `truth_status=UNDETERMINED` only, `review_status` without auto-approval, event merge only deterministic exact-key/manual-review, contradiction unresolved by default, supersession append-only non-destructive.

## 5. Amendments до production-like shadow (P1)

1. **P1-A Reproducible A/B/C benchmark package.** Frozen manifest (case/question IDs, dataset version, split, doc hashes), metric formulas (micro/macro, numerators/denominators), dedupe key, raw/normalized artifact schema, runner commands, baseline capture.
2. **P1-B Gold/adjudication protocol.** Owner D-012, PII-safe synthetic/obfuscated dataset, adjudication rules, leakage controls, negative/gap/conflict cases (минимум 10 сценариев spec §15.4).
3. **P1-C Security hardening.** Prompt/data boundary templates, markdown/HTML/URL sanitization allowlist, no external fetch, no tool execution from docs, audit/log PII redaction tests, injection fixtures P0 from prompt-injection plan.
4. **P1-D Ops runbook.** Backup/restore for DB + originals + CKB snapshots/manifests/index metadata; restore drill; retention; RPO/RTO; stale lease/partial build recovery; orphan cleanup on case delete (including vector/derived CKB artifacts).
5. **P1-E Worker topology decision (D-013).** Отдельный worker/process contract, heartbeat/lease/retry/idempotency, no in-process-only production assumption for multi-worker.
6. **P1-F Observability/audit.** Build/query/publish logs metadata-only (IDs/status/counts/hashes/timings), correlation IDs, no raw document text/PII.

## 6. Противоречия / пробелы (severity)

| Severity | ID | Проблема | Evidence | Влияние |
|---|---|---|---|---|
| P0 | G-001 | Persisted `document_version_id/canonical_text_version` не определены как DB SSOT, при этом текущий version registry in-memory. | `document_versions.py:84,92`; Data Contract §3.2/10; Provenance audit P-002/P-003. | Нельзя доказуемо привязать span к версии текста; высокий риск citation drift. |
| P0 | G-002 | Текущие offsets ненадёжны (`text.find` + cursor fallback), контракт не запрещает их как source for verified anchors. | `chunking.py:123-133,412-425`; Provenance audit P-001/P-007/P-009. | Неверные source spans/цитаты могут быть опубликованы. |
| P0 | G-003 | DB↔FS publish ordering и rollback при частичном сбое не специфицированы. | Arch §4 (общий), Ops audit §4/6; Wiki rendering audit §2.4. | Возможен stale CURRENT, missing snapshot, расхождение DB pointer и FS. |
| P0 | G-004 | Не определён уникальный DB invariant «один CURRENT на case» и lock/idempotency публикации. | Data Contract §10 (`is_current` есть, но без enforcement spec); Storage audit concurrency gaps. | Двойная публикация/race при параллельных build/publish. |
| P0 | G-005 | CKB bridge на существующие сущности может создать дублирующий source of truth. | Data Contract §§2.1,5,7,12 (`bridge possible`), Fact/Event/Storage audits. | Дрейф фактов/событий/конфликтов между legacy и CKB. |
| P1 | G-006 | Case isolation/auth в текущем продукте не enforced; CKB дизайн требует, но migration path не расписан. | Security audit C1-C3; API/CLI audit R1; `access.py:11`; `core.py:86-92`. | Утечка данных между делами при shared/local-multi-user включении. |
| P1 | G-007 | Event identity/merge semantics не доведены до owner-approved matrix. | Fact/Event audit; Legal risk D2/D8; Contract §5.3. | Over-merge/under-merge юридически значимых событий. |
| P1 | G-008 | Contradiction context alignment и supersession/temporal semantics неполные. | Contract §§7-8; Legal risk D4/D5. | Ложные конфликты или потеря корректных обновлений/уточнений. |
| P1 | G-009 | Benchmark A/B/C не воспроизводим (нет gold/splits/manifest/формул). | CKB evaluation audit; benchmark harness audit; test gap audit. | Нельзя честно доказать пользу/безвредность CKB. |
| P1 | G-010 | Ops readiness отсутствует (backup/restore/retention/RPO-RTO/worker topology). | Ops audit §§2-7. | Невосстановимость, orphan data, непредсказуемый shadow runtime. |
| P2 | G-011 | Ownership таблица не фиксирует coordinator-only shared files (`config.py`, `main.py`, shared interfaces). | Arch §8; API/CLI audit. | Риск конфликтов при параллельной реализации. |

## 7. Что можно реализовывать после amendments, а что остаётся BLOCKED

### Можно реализовывать после закрытия P0 (только isolated shadow path)
- Additive schema/contract work для CKB manifest/build/version tables **после** P0-A..D,G и согласованного migration review (без правки существующих migration history).
- DB-only build pipeline в режиме `BUILD_ONLY` (no publish, no query API, no draft wiring) с fail-closed verification.
- Read-only internal repository/query prototypes только при выполненном P0-E (case scope + authz guard) и feature flag OFF by default.
- Deterministic materializer в staging (без CURRENT switch) для тестов reproducibility.
- Shadow adapter skeleton, возвращающий candidate context вне `DraftService`/prod routes.

### Остаётся BLOCKED
- Любой `ACTIVE` режим, любой default ON, любое подключение в production RAG/DraftService/prompts/preflight/evaluator/`DRAFT_STRUCTURED_OUTPUT_ENABLED`.
- Любой CKB endpoint в shared/LAN режиме до D-011/D-014 и фактического enforcement case isolation/auth.
- Автоматический event merge/linking сверх conservative deterministic exact-key policy; probabilistic merge без risk-owner decision (D-003/D-005).
- Публикация фактов/конфликтов как подтверждённых (`truth_status` != `UNDETERMINED`) без human/legal review workflow (D-006/D-010).
- Markdown/Wiki как authoritative evidence source или citation source вместо DB/source spans (D-001/D-015).
- Production-like shadow с обещанием восстановления/эксплуатационной готовности до P1-D/E (backup/restore/retention/RPO-RTO/worker topology).

## 8. Явный вывод по event linking и Markdown-as-source

### Event linking
- **Текущее состояние (CONFIRMED):** в коде есть event mention/builder/identity/registry primitives, но auto-merge conservative и обязательный runtime wiring не подтверждён; identity rules threshold-based и есть риск over/under-merge (`CKB_FACT_EVENT_CONFLICT_AUDIT.md`, `CKB_LEGAL_RISK_DECISIONS.md` D2).
- **Решение GATE 2:** разрешён только **deterministic, provenance-complete, case-scoped** linking как candidate/review flow. **Probabilistic/fuzzy auto-merge запрещён** до owner-approved policy (D-003/D-005) и тестов на over/under-merge. При неполных anchors/конфликте атрибутов — `needs_review`/`conflict`, не merge.

### Markdown-as-source
- **Текущее состояние (CONFIRMED):** Markdown search/render publication layer для CKB в продукте отсутствует; existing RAG — DB/Qdrant/BM25 + trace/EvidencePack paths; DOCX generic render bypass существует (`core.py:86-92`).
- **Решение GATE 2:** **Markdown не является source of truth и не заменяет RAG.** Markdown допустим только как derived/materialized, versioned, read-only snapshot из DB после успешной валидации/публикации. Любая цитата/ответ должен резолвиться в DB source span (`document_version_id/canonical_text_version/page/offsets/quote_exact`). Markdown-only retrieval может рассматриваться только как shadow/additional provider после gate.

## 9. Риски ревью / UNKNOWN

- UNKNOWN: полный текст исходного внешнего ТЗ сверх прочитанных секций не анализировался на наличие дополнительных мелких требований вне указанных разделов; указанные ключевые секции прочитаны полностью.
- UNKNOWN: фактическое состояние runtime данных/БД в окружении не проверялось (read-only аудит кода/доков).
- UNKNOWN: согласованные owner decisions D-004..D-013 отсутствуют; часть data semantics остаётся policy-blocked.
- Риск: существующие документы GATE 2 выглядят аккуратными, но без P0 amendments их можно ошибочно принять как implementation-ready.

## 10. Итог для координатора

- GATE 2 **не FAIL**, но и **не PASS для старта реализации без правок**.
- Статус: **CONDITIONAL PASS** при обязательном выполнении P0-A..P0-G в архитектуре/data contract до первой реализации SUBAGENT 7-12.
- После P0 можно начинать только isolated `BUILD_ONLY`/shadow-prep работы; production-like shadow и любые user-visible claims о полезности CKB блокированы P1 + owner decisions.