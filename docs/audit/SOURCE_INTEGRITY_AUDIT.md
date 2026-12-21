# Аудит source integrity / provenance / claim support (Phase 0, пакет A4)

Дата: 2026-12-05 (по окружению).
Область: read-only аудит кода/тестов CourtDraft AI.
Ограничение: код/конфиги/тесты не менялись. Проверка без git и сети.

## Источники фактов

Код:
- `backend/app/verification/engine.py` (`verify_draft`, `VerificationReport`, `IssueType`)
- `backend/app/verification/source_integrity.py` (`SourceRef`, `check_source_integrity`, `check_claim_support`, `evaluate_claims`)
- `backend/app/verification/proof.py` (`verify_claim_proofs`, binding/support/coverage/NLI)
- `backend/app/verification/claims.py` (`split_claims`, `build_claims`, `check_completeness`, `summarize_claims`)
- `backend/app/verification/legal_audit.py` (`parse_citations`, `evaluate_citation`, `build_legal_audit_report*`)
- `backend/app/draft_orchestrator/document_audit.py` (`audit_document`, `format_audit`)
- `backend/app/draft_orchestrator/cross_section.py` (`validate_document`, `ConsistencyCode`)
- `backend/app/services/draft_service.py` (`generate`, `_record_run_audit_and_metrics`, `_persist`)
- `backend/app/agents/draft_agent.py` (цитаты/пробелы/маркер `needs_review`, `SECTION_ANCHORS`, `_pick_citations`)
- `backend/app/harnesses/capabilities/c11_final_audit.py` (harness-аудит)
- `backend/app/verification/norm_linter.py` (использует `legal_audit`)

Тесты:
- `backend/tests/test_verify_draft_citations.py`
- `backend/tests/test_source_integrity.py`
- `backend/tests/test_document_audit.py`

ТЗ (локальный файл, прочитан частично из-за проблем вывода кириллицы в shell; использованы видимые разделы/фрагменты):
- `C:\Users\diorl\AppData\Local\Temp\opencode\uploads\ffa675e6-fb72-4320-b307-da766b15b746\writing-block (19).md`
- Видимые разделы: `3.4 Проверка provenance`, `9 Canonical Judgment Schema`, `16 SOURCE INTEGRITY ДЛЯ СГЕНЕРИРОВАННОГО АКТА`, `25 Тестирование`.

## 1. Что реально проверяется

### 1.1 Основной verification engine (`verify_draft`)

`backend/app/verification/engine.py` — основной rule-based верификатор (`verify_draft(draft, pack, ..., trace_context=None, gap_answers=None)`).

Проверяется/формируется:
- Утечки/служебный текст: `check_materials(pack.documents.values())` -> `MATERIAL_LEAK`; `check_output(...)` -> `FORBIDDEN_OUTPUT` (engine.py, блок Guardrails).
- Наличие документа-источника для citations секций: только если citation похожа на имя файла/путь (`/`, `\`, расширение, короткая строка), и только существование документа по basename/casefold в `pack.documents` или `source_document` evidence items. Нет совпадения basename -> `MISSING_SOURCE` (HIGH). Если строка цитаты встречается как текст в нормализованном источнике, она трактуется как цитата, а не имя файла, и не помечается missing doc (engine.py:1558-1635).
- Дубликат присуждения одной суммы в резолютивке: `_duplicate_awards(operative_text)` -> `RESOL_TOTAL_MISMATCH` CRITICAL (engine.py:1540-1556).
- Числа/даты/суммы/реквизиты/сроки/юрисдикция/квалификация/процессуальные ограничения/доказательства/персоны/резолютивные проверки и др. через набор rule-check функций (imports в начале engine.py; issues добавляются в report). Это проверка согласованности с материалами/правилами, но не claim-level source span proof.
- Таблица «обстоятельство — доказательства»: `report.facts = subject_of_proof(pack.items)` (engine.py:1507-1511). Это данные отчёта, не issue.
- Оценка доказательств: `report.assessment = assessment_of(draft_text)` + `check_evidence_assessment(...)` -> `PLEADING_AS_EVIDENCE`/`EXPERT_UNASSESSED`/`EVIDENCE_NOT_ASSESSED` (engine.py:1513-1538).
- Заявления сторон о давности/снижении неустойки по материалам категорий `objections/protocol_findings/disputed_facts` -> `STATEMENT_LIMITATION`/`STATEMENT_PENALTY_REDUCTION` (engine.py:1433-1505).

Не проверяется в `verify_draft`:
- Текстовая цитата/quote против текста источника (`QUOTE_NOT_FOUND` прямо не выставляется; комментарий в коде: «Не помечаем QUOTE_NOT_FOUND»).
- Source spans/offsets (`char_start/char_end/page/quote hash`) для draft citations.
- Claim registry с привязкой каждого существенного утверждения к evidence/fact/legal reference.
- Семантическая поддержка утверждения (NLI/entailment).
- Актуальность редакции нормы как часть engine-статуса (legal_audit не вызывается).

### 1.2 Модуль source integrity (`source_integrity.py`)

`backend/app/verification/source_integrity.py` содержит изолированный механизм:
- `check_source_integrity(ref, sources)`: ищет документ по basename/casefold (`_find_document`), пустая quote -> `EMPTY_QUOTE`, нормализует quote/source (`_normalize_text`: кавычки, casefold, ё->е, пробелы) и проверяет `normalized_quote in normalized_source` -> `VALID`/`QUOTE_NOT_FOUND`/`DOCUMENT_NOT_FOUND`.
- `check_claim_support(...)`: claim поддержан только если есть хотя бы одна `VALID` ссылка; `contradicted_by` даёт `CONTRADICTED` (приоритет); пустой claim -> `UNVERIFIABLE`; иначе `UNSUPPORTED`.
- `evaluate_claims(...)`: пакетная проверка.

Это реальная проверка quote/document existence + простая claim-support логика, но она не встроена в `verify_draft`.

### 1.3 Document audit (`document_audit.py`)

`backend/app/draft_orchestrator/document_audit.py`:
- Выполняет `validate_document` (cross-section) из `cross_section.py`.
- Выполняет `check_source_integrity` для каждого `SourceRef` из `citations`.
- Выполняет `check_claim_support` для каждого claim (`claim`, `refs`, опционально `contradicted_by`).
- Считает `source_integrity_valid/checked`, `claims_supported/checked`.
- Формирует `blocking_reasons` для cross-section blocking issues, невалидных source results и claim results != SUPPORTED.
- `review_required = cross_section.review_required or has_invalid_sources or has_unsupported_claims`.

`cross_section.py` (`validate_document`) проверяет структуру/согласованность секций: missing/empty/duplicate/order, суммы/даты/повторы абзацев, противоречия сумм/дат по маркерам. Это не source provenance, но входит в `audit_document`.

### 1.4 Claim extraction/checks (`claims.py`)

`backend/app/verification/claims.py`:
- `split_claims(text)`: эвристическое разбиение на фрагменты по предложениям/маркерам/числам.
- `build_claims(text, documents, section)`: извлекает суммы/даты, ищет строки в документах (`_documents_with`, подстрока). Для найденных evidence — `SUPPORTED`; для missing numbers/dates — `INSUFFICIENT_EVIDENCE` + `review_required`; для утверждений без чисел/дат и без evidence — `NOT_APPLICABLE`.
- `check_completeness(...)`: проверяет наличие требуемых сумм в тексте (missing -> `INSUFFICIENT_EVIDENCE` CRITICAL review claim).

Не является claim registry по ТЗ 16.2; это утилита для эвристической проверки/endpoint-ов.

### 1.5 Claim proof binding (`proof.py`)

`backend/app/verification/proof.py` (`verify_claim_proofs`) строит proof-claims из draft text (`extract_proof_claims`) и пытается привязать к `trace_context`:
- Amount: матч по `amount_ledger` value_minor_units, затем anchor в trace spans; конфликт ledger -> CONTRADICTED/needs review.
- Date: lexical поиск даты в span quote.
- Legal reference: lexical поиск в span quote; support/coverage остаются `INSUFFICIENT_CONTEXT` (нужны edition resolution + NLI/legal proof).
- Text/fact/other: сначала факт->span link по overlap, затем lexical overlap с span quote; semantic support помечается `INSUFFICIENT_CONTEXT` (NLI unavailable).
- Возвращает `summary` и `fail_closed` (`needs_review`, `has_blocking`).

Проверка зависит от наличия `trace_context` (spans/ledger/facts). Без trace anchors чаще будет unbound/insufficient_context.

### 1.6 Legal audit (`legal_audit.py`)

`backend/app/verification/legal_audit.py`:
- Парсит legal citations (`parse_citations`), классифицирует issue tags, делает process gate (ГПК/АПК mismatch).
- Резолвит существование/редакцию через `EditionResolver`/legal adapter/snapshot metadata.
- Формирует verdicts: existence/edition/applicability/support/coverage/process + reasons/provenance.
- `fail_closed`: needs_review/has_blocking при missing/mismatch/source_conflict/date/edition unresolved и т.п.
- NLI: при `legal_nli_enabled` всё равно fallback `nli_local_model_unavailable` (честный insufficient_context).

### 1.7 Draft agent (цитаты/quote handling)

`backend/app/agents/draft_agent.py`:
- Цитаты секции формируются как список строк `source_document` из EvidencePack (`_pick_citations`), не quote spans.
- Для LLM-секций evidence context содержит `[Источник: ...]` + текст excerpt; модель получает инструкцию «не придумывать факты/номера/даты/ФИО/договоры, отсутствующие в evidence».
- Unsourced amounts/dates маркируются (`mark_unsourced_amounts/dates`) и добавляются в gaps; секция получает `needs_review`.
- Маркеры `ТРЕБУЕТ ПРОВЕРКИ СПЕЦИАЛИСТОМ` удаляются из текста перед возвратом (`_strip_markers`), но gaps/needs_review остаются.
- Есть repair loop для model sections с bad output/truncation; не проверяет цитаты/quote.

## 2. Что enforced (блокирует/влияет на статус), а что best-effort/логируется

### Enforced в основном pipeline генерации

`backend/app/services/draft_service.py`:
- `generate()` строит pack, запускает preflight (`build_draft_preflight`) и получает `blocked_sections` (fail-closed preflight). Блокированные секции передаются в `generate_draft` / pipeline.
- Для non-multi-agent пути: `draft_result = generate_draft(...)`; затем `report = verify_draft(draft_result, pack, trace_context=trace_context)`; затем `_record_run_audit_and_metrics(...)`; затем `_persist(...)` пишет draft/version/verification.
- Для multi-agent пути: verification берётся из pipeline (`pipeline.verification`).
- Статус verification (`report.status`) сохраняется в `Verification` (`_persist` -> `drafts.add_verification(status=report_status, issues=...)`).
- `verify_draft` сам выставляет статус: `BLOCKED` если есть blocking gaps после `find_gaps/apply_answers`; иначе `REVIEW_REQUIRED` если есть CRITICAL или любой не-LOW issue; LOW не блокирует PASS (engine.py:1657-1667).

Следствие: enforced на уровне отчёта/статуса verification — правила `verify_draft` (включая MISSING_SOURCE для citation-doc names, guardrails, numeric/procedure/etc.). Это влияет на сохранённый статус и UI/экспортные решения вне этого файла (экспортный gate в коде не проверялся здесь).

### Best-effort / не блокирует генерацию

- `_record_run_audit_and_metrics()` вызывает `audit_document` и пишет run metrics, но весь блок обёрнут в `try/except`, при ошибке только warning: `"Document audit/metrics skipped"` (draft_service.py:525-645). Результат `audit_document` не влияет на `report.status`, не блокирует `_persist`, не меняет draft.
- В этом же блоке source integrity проверяется только как существование документа по имени (`SourceRef(document=document, quote="")`) для referenced docs; quote integrity не проверяется.
- В `audit_document` передаются `citations=[]` и `claims` формируются только для секций с `needs_review`/`gaps` как `(section text, [])` без SourceRef (draft_service.py:550-613). Это ограниченный surrogate-check.
- `proof.py` / `legal_audit.py` не вызываются из `DraftService.generate()` напрямую. Они могут использоваться harness capability `c11_final_audit` (опционально, при включённом harness), который возвращает отдельный payload; основной `VerificationReport` от engine не обогащается этим путём в `generate()`.
- `draft_agent` помечает unsourced amounts/dates/gaps и может делать needs_review, но после генерации итоговый статус дела/верификации определяется `verify_draft` + persist логикой; `_strip_markers` удаляет видимый маркер из текста.

### Частично enforced (косвенно)

- Отсутствие evidence/ключевых документов может блокировать ещё на preflight (`build_draft_preflight` даёт `blocked_sections`/decision) — это до verification.
- Draft agent может подставить rule-built fallback для `established/motivating` при пустом тексте (не source integrity check, а деградация качества).

## 3. Есть ли claim registry и привязка каждого существенного утверждения к источнику

### Claim registry (как сущность ТЗ §16.2)

Не найдено как реализованный реестр DraftClaim с полями вида `draft_id/section_id/claim_type/fact_ids/evidence_ids/legal_reference_ids/source_status/verification_status/review_required` для каждого существенного утверждения сгенерированного проекта.

Что есть вместо этого:
- `backend/app/verification/claims.py`: ad-hoc эвристические `Claim` объекты (`app.verification.contracts.Claim`) из текста; поддержка проверяется подстрочным совпадением чисел/дат в документах.
- `backend/app/verification/proof.py`: ad-hoc proof-claims (amount/date/legal_reference/fact/other) с binding к trace_context spans/ledger; не registry и не привязка к fact_ids/evidence_ids предметной модели.
- `backend/app/verification/source_integrity.py`: проверка переданных `SourceRef`/claims, но реестр не хранит и не строит.
- `VerificationReport` хранит `facts` (`subject_of_proof`) и `assessment`, но не claim registry.

### Привязка каждого существенного утверждения к источнику

Не найдено сквозной enforced-привязки каждого существенного утверждения draft к источнику.

Фактическое состояние:
- Секции draft содержат `citations: list[str]` (имена документов) (`draft_agent.SectionDraft`, `_pick_citations`).
- `verify_draft` проверяет только существование документа по имени citation (и то при filename-like форме). Не проверяет, что конкретное утверждение в тексте подтверждено этой цитатой.
- `source_integrity.check_claim_support` умеет проверять утверждение только если ему переданы refs; в основном pipeline refs не передаются.
- `proof.verify_claim_proofs` может давать claim-level binding при наличии trace_context, но не встроен в основной verification/status path.

## 4. Где возможны ложные PASS/ложные дефекты

### Возможные ложные PASS

1. Цитата указана на существующий документ, но текст утверждения/цитаты не подтверждён документом. `verify_draft` проверяет только наличие документа для filename-like citations и явно не проверяет quote (`engine.py:1558-1560`, `test_verify_draft_citations.py`).
2. Citation — не имя файла, а произвольная строка/цитата: `verify_draft` может пропустить её как не-file-like; либо если строка найдена в нормализованном тексте источника, она считается цитатой и не валидируется по quote/source integrity (`engine.py:1593-1613`).
3. Утверждение без цифр/дат и без filename-like citation может пройти без claim-level support проверки: engine не делает semantic/factual entailment; document_audit не запускается с реальными claims/refs.
4. `source_integrity` в draft_service вызывается с `quote=""`, поэтому `EMPTY_QUOTE` не возникает как проверка цитаты; фактически проверяется только доступность документа по имени.
5. `document_audit` находит unsupported pseudo-claims (review sections с пустыми refs), но результат только логируется/пишется в метрики; основной verification status не меняется.
6. `proof.verify_claim_proofs`/`legal_audit` могут быть не запущены (нет harness/trace_context/settings), поэтому отсутствие claim-proof/legal-audit не делает основной PASS блокирующим.
7. LOW issues в engine не блокируют PASS (`engine.py:1663-1665`).
8. Subject-of-proof (`report.facts`) формируется как таблица, но сам по себе не добавляет blocking issue при uncovered фактах; в draft_agent uncovered добавляется в gaps motivating, но это зависит от генерационного пути и не является evidence-span proof.

### Возможные ложные дефекты / шум

1. Filename-like citation на существующий источник, но basename не сопоставился из-за нестандартного формата имени (редко при текущей нормализации, но логика зависит от basename/extension/short-name heuristic) -> `MISSING_SOURCE`.
2. Любая секция с `needs_review`/`gaps` попадает в surrogate-claims для `document_audit` как `(text, [])` и будет помечена `UNSUPPORTED` в audit report/metrics, даже если проблема не в source support (это шум метрики, не статус verification).
3. `_record_run_audit_and_metrics` считает source_valid по всем referenced docs, включая случаи без индекса/quote; при missing document логирует warning, но это не различает «цитата-строка» vs «имя файла» кроме эвристики в engine.
4. `claims.build_claims` помечает текстовые утверждения без чисел/дат и без evidence как `NOT_APPLICABLE` (может скрывать отсутствие источника); но при наличии числа/даты без подстроки в документах даёт `INSUFFICIENT_EVIDENCE` даже если факт подтверждён иной формой записи.
5. `proof.verify_claim_proofs` при отсутствии trace/NLI даёт много `INSUFFICIENT_CONTEXT`/unbound (ожидаемо fail-closed), что может быть шумным при использовании в harness.
6. Legal audit помечает unresolved edition/date/source conflict/missing как fail-closed needs_review/blocking; при неполном локальном snapshot это корректно по fail-closed, но будет давать дефекты/review.

## 5. Пробелы для Phase 2, 7, 11 и требования §16

Сопоставление с видимыми требованиями ТЗ:

### §3.4 (Проверка provenance)
Видимый фрагмент ТЗ требует проверку quote/offsets (`char_start >= 0`, `char_end > char_start`, `char_end <= len(source_text)`, `source_text[char_start:char_end] == quote`) и запрет fallback на «цитата похожа»; также упомянуты `SourceSpanResolver`, `EvidenceIntegrityValidator`, `DocumentVersionRegistry`, `PageAnchorResolver`.

Пробел:
- В draft verification path нет проверки offset/span/quote equality. `source_integrity.py` проверяет только нормализованное вхождение quote в текст документа, без offsets/page/version.
- Не найдено `SourceSpanResolver/EvidenceIntegrityValidator/DocumentVersionRegistry/PageAnchorResolver` в проверенном контуре (`rg` по коду не запускался глобально на все имена, но в целевых файлах/использованиях не видно; прямой реализации в audit-контуре нет).
- `SectionDraft.citations` — строки, не source spans.

### §9 (Canonical Judgment Schema)
Видимый фрагмент требует каноническую схему судебного акта, source_spans, extraction_status, разделение case materials/legal knowledge corpus.

Пробел:
- Текущий draft/verification контур не оперирует canonical judgment schema с source_spans. VerificationReport не содержит source spans.
- Legal/case provenance разделены частично по модулям, но не как canonical judgment schema с обязательными source_spans.

### §16 (Source integrity для сгенерированного акта)
Видимые требования: типы утверждений, Claim Registry (`DraftClaim`), статусы SUPPORTED/DISPUTED/UNSUPPORTED/CONTRADICTED/REVIEW_REQUIRED/NOT_APPLICABLE, claim-level verification, цепочка Draft -> Claim -> Evidence/Fact/Legal Norm -> Source Span, правило «каждое factual assertion должно быть подтверждено source span или помечено неподтверждённым».

Пробел:
- Нет Claim Registry/цепочки claim->evidence/fact/legal_norm->source_span в основном pipeline.
- Нет обязательного claim-level verification в `verify_draft`.
- Нет статусов привязки на уровне каждого factual assertion в итоговом отчёте engine.
- `proof.py` частично близок (claim extraction + binding + fail_closed), но не покрывает full TZ schema, не подключён к основному статусу и зависит от trace_context/NLI/edition resolution.

### §25 (Тестирование)
Видимый фрагмент требует unit tests на SourceSpanResolver/EvidenceIntegrityValidator и др.

Пробел:
- Есть unit tests на `source_integrity` и `document_audit`, но нет тестов на span resolver/offset validator (классы не найдены в контуре).
- Нет теста, подтверждающего quote-level integrity в основном `verify_draft` (наоборот, есть тест, фиксирующий отсутствие QUOTE_NOT_FOUND для quote-string citation).

### Пробелы по фазам

Phase 2 (Evidence/Provenance hardening): нет source spans/offset verification в draft citations; нет version/page anchor checks; quote integrity не enforced в engine.
Phase 7 (Claim/Support registry): нет централизованного claim registry и покрытия всех существенных утверждений; есть разрозненные heuristics (`claims.py`, `proof.py`, subject_of_proof).
Phase 11 (End-to-end enforcement/gates): document_audit/proof/legal_audit не являются единым fail-closed gate для основного verify status; результаты частично best-effort/optional.

## 6. Конкретные файлы/функции для изменений (кандидаты)

Primary enforcement:
- `backend/app/verification/engine.py` — `verify_draft()`: сейчас единственная точка формирования VerificationReport/статуса. Нужно решать, где подключать quote/span/claim-level checks.
- `backend/app/verification/source_integrity.py` — `SourceRef`/`check_source_integrity()`/`check_claim_support()`: расширение до offsets/page/span/version, строгий режим, статусы несовпадения.
- `backend/app/draft_orchestrator/document_audit.py` — `audit_document()`: сейчас audit-композиция, но не wired как gate; входные citations/claims surrogate.
- `backend/app/services/draft_service.py` — `_record_run_audit_and_metrics()`, `generate()`, `_persist()`: wiring audit/proof/legal_audit в статус/блокировку/сохранение.

Claim/proof model:
- `backend/app/verification/claims.py` — `split_claims()/build_claims()/check_completeness()`: эвристики, не registry.
- `backend/app/verification/proof.py` — `verify_claim_proofs()`: уже есть claim-level binding/fail-closed, но зависит от trace_context и не integrated.
- `backend/app/verification/contracts.py` (не читался в этом аудите; требуется при имплементации) — текущие Claim/EvidenceReference модели.
- `backend/app/verification/legal_audit.py` / `backend/app/verification/norm_linter.py` — legal citation/provenance checks; интеграция в общий gate.

Draft/citation production:
- `backend/app/agents/draft_agent.py` — `_pick_citations()`, `SectionDraft.citations`, формирование evidence context: citations как имена документов, без quote/offset.
- `backend/app/agents/evidence_pack.py` (не читался подробно; нужен для source spans/metadata) — источник evidence metadata.
- `backend/app/services/case_evidence_trace.py` / trace_context producers (упоминается в draft_service) — источник span/ledger для proof.

Harness/optional path:
- `backend/app/harnesses/capabilities/c11_final_audit.py` — уже объединяет verify_draft + claim_proofs + legal_audit, но optional.
- `backend/app/harnesses/integration.py`, `backend/app/agents/pipeline.py` — точки включения harness.

Тесты для обновления при доработке:
- `backend/tests/test_verify_draft_citations.py` (сейчас фиксирует только missing document name behavior)
- `backend/tests/test_source_integrity.py`
- `backend/tests/test_document_audit.py`
- Потребуются новые тесты на span/offset provenance и claim-level enforcement (в т.ч. под §3.4/§16/§25).

## Краткое резюме

Текущий основной контур проверяет source integrity только частично: `verify_draft` ловит отсутствие filename-like citation документа в `pack.documents` и множество содержательных rule-based несоответствий, но не проверяет quote/offset/span и не делает claim-level support proof. Модули `source_integrity.py`, `claims.py`, `proof.py`, `legal_audit.py` содержат полезные заготовки, однако в основной путь генерации либо не подключены, либо подключены best-effort (document_audit только лог/метрики, claim proofs/legal audit в основном через optional harness). Реестра утверждений с привязкой каждого существенного факта к source span/fact/legal reference не найдено.

## Top-5 gaps

1. **Нет enforced quote/span provenance в основном verify path.** `verify_draft` не проверяет цитату/offset; `source_integrity` не используется для quote checks в DraftService (`quote=""`).
2. **Нет Claim Registry и обязательной привязки каждого существенного утверждения к источнику (§16).** Есть только эвристики (`claims.py`) и optional proof-binding (`proof.py`).
3. **Document audit не gate.** `audit_document` вызывается после verify, с `citations=[]` и surrogate claims; ошибки только логируются/метрикуются.
4. **Claim proof/legal audit не встроены в основной статус verification.** `verify_claim_proofs` и `legal_audit` доступны, но используются в harness/norm_linter/API-путях, не как единый fail-closed контракт engine.
5. **Цитаты draft — только имена документов, без source spans/страниц/offsets/версий источника (§3.4/§9).** Это блокирует доказуемую provenance-цепочку до уровня конкретного утверждения.
