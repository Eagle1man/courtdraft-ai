# MODULE_INVENTORY — Evidence / Fact / Event слой (Phase 0, A2)

Дата: 2026-12-05  
Область аудита: только инвентаризация (код/тесты не менялись).

Источники (прочитано):
- `backend/app/models/entities.py` (модели: `DocumentManifest`, `DocumentPage`, `DocumentSpan`, `CaseEvidenceSpan`, `CaseFact`, `CaseAmountItem`, `Case`, `CaseDocument`, `DocumentChunk`, `EvidenceItem`, `CaseAnalysis`, `FactRegistry`, + ingestion/job модели)
- `backend/app/db/case_evidence.py` (репозитории evidence/ingestion/legal)
- `backend/app/db/repositories.py` (упоминания `EvidenceRepository`, `FactRegistryRepository` — по grep)
- `backend/app/services/case_evidence_ingestion.py`
- `backend/app/services/case_evidence_worker.py`
- `backend/app/services/case_evidence_trace.py`
- `backend/app/services/fact_service.py`
- `backend/app/services/case_service.py` (grep по evidence)
- `backend/app/extraction/__init__.py`, `fact_extractor.py`, `schemas.py`, `deterministic.py`
- `backend/app/agents/evidence_pack.py` (builder Evidence Pack)
- `backend/app/validation/evidence.py` (проверка цитат/противоречий реестра фактов)
- `backend/app/api/routes/facts.py`
- `backend/app/api/routes/cases.py` (grep: upload/register/list/get документов, wiring `case_ingest_enabled`)
- `backend/app/api/routes/drafts.py` (grep: `/cases/{case_id}/evidence`, list_evidence)
- Тесты: `backend/tests/test_case_facts.py`, `test_fact_extraction.py`, `test_evidence_validation.py`, `test_evidence_spread.py`, `test_evidence_head.py`, `test_evidence_assessment.py`, `test_verify_draft_artifact.py` (наличие)
- ТЗ: `C:\Users\diorl\AppData\Local\Temp\opencode\uploads\ffa675e6-fb72-4320-b307-da766b15b746\writing-block (19).md` (разделы 3,4,5,6,8,16)

## 1. Карта текущего слоя (факт)

### 1.1 Документы и ingestion / provenance

| Компонент | Файл | Назначение (факт) |
|---|---|---|
| `CaseDocument` | `backend/app/models/entities.py:266` | Документ дела: filename/type/mime/page_count/text/metadata/sha256; связь с `DocumentChunk`. Есть свойства `text_source`, `injection_warning` из `metadata_json`. |
| `DocumentChunk` | `backend/app/models/entities.py:326` | Чанк документа с provenance: `page`, `paragraph`, `character_start/end`, `anchor`, `chunk_index`, `case_id`. |
| `DocumentManifest` | `backend/app/models/entities.py:860` | Манифест загрузки (case evidence ingestion): original/stored filename, storage_path, source_hash, file_size, status, duplicate/version, case_document_id, page_count, extractor/ocr/embedding versions, error. |
| `DocumentIngestionJob` | `backend/app/models/entities.py:889` | Durable job очереди ingestion: scope/step/status/attempts/max_attempts/lease_owner/lease_until/error/payload/result. |
| `DocumentProcessingStep` | `backend/app/models/entities.py:915` | Журнал шагов ingestion job (step/status/attempt/timestamps/error/details). |
| `DocumentPage` | `backend/app/models/entities.py:936` | Извлечённая страница: page_number/label/text/text_hash/extraction_method/ocr_confidence/needs_review/metadata_json (offsets в metadata). |
| `DocumentSpan` | `backend/app/models/entities.py:961` | Фрагмент/цитата с привязкой к странице и символам: page_id/page_number/char_start/end/bbox/quote/text_hash/extractor_version/metadata_json. |
| `CaseEvidenceSpan` | `backend/app/models/entities.py:991` | Доказательный span для trace/fact/amount linkage: ссылки на document/manifest/page/span/chunk, source_ref/page/char/quote/text_hash/extraction_method/confidence/status/metadata_json. |
| `CaseEvidenceSpanRepository` | `backend/app/db/case_evidence.py:406` | CRUD: replace_for_case (опционально по source), add_many, delete_for_case_source, list_for_case. Удаление по `metadata.source` делается через ORM (портируемость SQLite/Postgres). |
| `DocumentManifestRepository` | `backend/app/db/case_evidence.py:30` | find_by_hash, create/list/update/count. |
| `DocumentIngestionJobRepository` | `backend/app/db/case_evidence.py:82` | create/get/update/find_active/find_latest/list/claim_next/renew_lease/release_lease/schedule_retry/requeue_expired. Claim совместим с SQLite (select + conditional update). |
| `DocumentProcessingStepRepository` | `backend/app/db/case_evidence.py:311` | create/update/list/latest_for_step/has_completed. |
| `DocumentPageRepository` / `DocumentSpanRepository` | `backend/app/db/case_evidence.py:352`, `:376` | replace_for_manifest + list_for_manifest. |
| `CaseEvidenceIngestionService` | `backend/app/services/case_evidence_ingestion.py` | Регистрация upload, дедуп по `(case_id, source_hash)`, лимит документов, сохранение blob, durable job/steps, step-wise resumable ingestion (`save_original`→`extract`→`persist_document_chunks`→`index`→`finalize`), запись pages/spans, dual-write ingestion spans в `CaseEvidenceSpan`. |
| `case_evidence_worker.py` | `backend/app/services/case_evidence_worker.py` | Worker loop: requeue_expired -> claim_next -> process_job; heartbeat loop; CLI `--once/--max-jobs/...`. |
| `case_evidence_trace.py` | `backend/app/services/case_evidence_trace.py` | Dual-write/adapters: EvidencePack -> CaseEvidenceSpan + amount candidates; FactRegistry -> CaseFact/CaseAmountItem; reconciliation amount conflicts/duplicates/components-total; ingestion spans -> CaseEvidenceSpan. Feature gate `_trace_enabled` (включается при `case_ingest_enabled` или `legal_verification_enabled`). |
| API upload wiring | `backend/app/api/routes/cases.py` (grep ~479-568) | При `case_ingest_enabled` использует `CaseEvidenceIngestionService.register_upload/ingest_registered_document`; иначе legacy `ingest_document`. Дедуп возвращает 409. Лимит документов проверяется. |

### 1.2 Evidence Pack (in-memory, для draft/verification)

| Компонент | Файл | Назначение (факт) |
|---|---|---|
| `EvidenceItem` (dataclass) | `backend/app/agents/evidence_pack.py:75` | In-memory факт пакета: category/text/source_document/source_type/page/chunk_anchor/amounts/order; `citation`, `to_dict()`. |
| `EvidencePack` | `backend/app/agents/evidence_pack.py:118` | In-memory пакет: case meta, items, participants, amounts, dates, gaps, documents (full texts), court/case_number from docs, jurisdiction, law_context, trace_context. |
| `build_evidence_pack()` | `backend/app/agents/evidence_pack.py:656` | Строит пакет из `CaseDocument`; извлекает суммы/даты/участников, классифицирует предложения по категориям (`claims/objections/evidence/...`), лимит `PER_DOCUMENT_LIMIT=6` на документ/категорию, сохраняет порядок `order`. |
| `EvidenceItem` (DB model, legacy) | `backend/app/models/entities.py:393` | Таблица `evidence_items`: case_id/category/content/source(JSON)/confidence/requires_review. Отдельная сущность от `CaseEvidenceSpan` и от dataclass `EvidenceItem` в evidence_pack. |
| `EvidenceRepository` | `backend/app/db/repositories.py:349` (grep) | replace_for_case / list_for_case / count_for_case для DB `EvidenceItem`. |
| API evidence list | `backend/app/api/routes/drafts.py` (grep ~1290-1312) | `GET /api/cases/{case_id}/evidence` -> `EvidencePackOut` из DB evidence items (`service.list_evidence`). |

### 1.3 Fact extraction / registry (snapshot)

| Компонент | Файл | Назначение (факт) |
|---|---|---|
| `FactRegistry` (DB snapshot) | `backend/app/models/entities.py:530` | Снимок реестра фактов дела: case_id/status/model/documents/duration_sec/payload(JSON)/summary(JSON). |
| `CaseFact` (DB trace fact) | `backend/app/models/entities.py:1028` | Нормализованный факт с доказательной базой: fact_type/normalized_value/party_role/event_date/status/confidence/source/evidence_span_ids/legacy_source/metadata_json. |
| `CaseAmountItem` (DB) | `backend/app/models/entities.py:1050` | Денежная позиция: value_minor_units/currency/amount_type/source_role/claimant_id/period_from/to/included_in_total_id/status/evidence_span_ids/legal_basis/metadata_json. |
| Extraction schemas | `backend/app/extraction/schemas.py` | `ExtractionPayload/Raw*` (ответ LLM), `CaseRegistry/CaseFact/CaseAmount/CaseDate/CaseClaim/CaseParticipant/Contradiction/MissingInformation/SourceRef`, статусы `FactStatus/ExtractionStatus`, парсинг money/date/role/party. |
| `fact_extractor.py` | `backend/app/extraction/fact_extractor.py` | Извлечение через LLM JSON (`extract_facts` single/categories), сборка `CaseRegistry` с проверкой parse/quote locate, merge_registries, детерминированный fallback для amounts через `deterministic.extract_amounts`. |
| `deterministic.py` | `backend/app/extraction/deterministic.py` | Детерминированное извлечение сумм из текста с классификацией kind и quote. |
| `validation/evidence.py` | `backend/app/validation/evidence.py` | `check_quote` (EXACT/NORMALIZED/ABSENT), `verify_registry` (обновляет статусы фактов, issues), `detect_contradictions` (amount same kind different values = blocking; date diff = non-blocking), `apply_contradictions`. |
| `fact_service.py` | `backend/app/services/fact_service.py` | Фоновое извлечение: читает дело/документы короткой сессией -> извлекает вне транзакции -> сохраняет snapshot `FactRegistry`; вызывает `verify_registry/apply_contradictions`; dual-write trace (`dual_write_fact_registry`) best-effort. |
| `CaseFactRepository` / `CaseAmountItemRepository` | `backend/app/db/case_evidence.py:458`, `:491` | replace_for_case_source/add/list для trace facts и amount items. |
| API facts | `backend/app/api/routes/facts.py` | `POST /api/cases/{case_id}/facts` (async job, 409 если выключено/нет документов, дедуп active job), `GET /api/cases/{case_id}/facts` (последний snapshot). |
| Schema API | `backend/app/schemas/facts.py` (наличие) | Pydantic-схемы ответа facts/job (не детализировано в этом отчёте). |

### 1.4 Анализ/верификация, связанная с evidence

| Компонент | Файл | Назначение (факт) |
|---|---|---|
| `CaseAnalysis` (DB) | `backend/app/models/entities.py:366` | JSON-поля facts/claims/objections/evidence/procedural_history/disputed_facts/established_facts/unresolved_questions + `is_mock`. Нет provenance-ссылок на span/fact IDs. |
| `verification/engine.py` (упоминание) | `backend/app/verification/engine.py` (по тестам/ТЗ; не читался целиком) | Проверка draft; тесты используют `verify_draft`. Расширение claim-level verification предусмотрено ТЗ §16.4. |
| `verification/evidence_assessment.py` | `backend/app/verification/evidence_assessment.py` (есть, тест `test_evidence_assessment.py`) | Оценка доказательств/вопросы (по тестам: pleading-as-evidence, expert_unassessed, assessment table). |
| `DraftClaim` / claim-level registry | не найдено в `backend/app` | В коде не найден класс/модель `DraftClaim` (по ТЗ §16.2). |

## 2. Маппинг сущностей ТЗ -> текущее состояние

Легенда статуса: **есть** / **частично** / **нет**.

| Сущность ТЗ (разд. 3/4/5/6/8/16) | Статус | Существующая таблица/класс | Сервис/репозиторий/API | Тесты (найдено) | Чего не хватает для Phase 1–7 |
|---|---|---|---|---|---|
| `Document` (ТЗ §3.2: file_hash/storage_path/versions/processing_status/metadata) | частично | `CaseDocument` (`entities.py:266`) — filename/type/text/sha256/page_count/metadata_json; `DocumentManifest` (`entities.py:860`) — source_hash/storage_path/status/versions/duplicate/case_document_id. | Ingestion: `CaseEvidenceIngestionService` + repos `DocumentManifestRepository`; upload wiring в `api/routes/cases.py`. Legacy register/list/get docs в `cases.py` + `DocumentRepository`. | Косвенно: `test_case_facts.py` (upload), `test_evidence_spread/head` работают с `CaseDocument`. Спец. тестов manifest/job/worker в списке `*evidence*/*fact*` не видно. | Нет единой канонической сущности Document по ТЗ (две модели: CaseDocument + Manifest). Нет явного `text_version`, `parser_version` в CaseDocument; версии в Manifest частично. Нет immutable storage policy/audit связки как отдельного контракта. Нет `DocumentVersionRegistry`/`PageAnchorResolver`/`SourceSpanResolver` (ТЗ §3.4). |
| `EvidenceFragment` (ТЗ §3.3: quote+offsets+page+paragraph+type/confidence/verification_status/source_version) | частично | `DocumentSpan` (`entities.py:961`) — quote/char_start/end/page/bbox/text_hash/extractor_version. `DocumentChunk` (`entities.py:326`) — anchor/page/paragraph/char offsets. `CaseEvidenceSpan` (`entities.py:991`) — trace span + status/confidence + links. DB `EvidenceItem` (`entities.py:393`) — грубый контент/категория/source JSON (не fragment-level provenance). | `DocumentPageRepository/DocumentSpanRepository/CaseEvidenceSpanRepository`; `CaseEvidenceIngestionService._build_page_rows/_build_span_rows`; `case_evidence_trace.dual_write_*`. | Нет прямых unit-тестов на provenance-инварианты span (`source_text[start:end]==quote`, versioned offsets). Есть косвенные evidence-pack тесты (`test_evidence_spread.py`, `test_evidence_head.py`). | Не соответствует ТЗ-имени/контракту: нет `evidence_id/fragment_type/verification_status` как в §3.3/3.5 (есть `status` свободной строкой). Нет обязательной проверки provenance (`assert source_text[char_start:char_end]==quote`) и resolver-ов (§3.4). `bbox` не заполняется. `source_version` не формализован. Нет статусов EXTRACTED/SOURCE_VERIFIED/HUMAN_VERIFIED/REJECTED/REVIEW_REQUIRED/SOURCE_UNAVAILABLE как enum/контракт. |
| `Fact` (ТЗ §4.1: subject/predicate/object/event_id/party_position_ids/evidence_ids/verification_status/...) | частично | Extraction `CaseFact` (`extraction/schemas.py`) — факт с `source/status/confidence/party/fact_type/value` (плоская модель). DB `CaseFact` (`entities.py:1028`) — normalized_value/party_role/event_date/status/source/evidence_span_ids/legacy_source/metadata_json. DB `FactRegistry` (`entities.py:530`) — snapshot JSON всего реестра. | `extract_facts/build_registry/merge_registries` (`extraction/fact_extractor.py`), `verify_registry/apply_contradictions` (`validation/evidence.py`), `fact_service.run_fact_job`, `CaseFactRepository`, API `/api/cases/{id}/facts`. | `test_fact_extraction.py`, `test_case_facts.py`, `test_evidence_validation.py`. | Нет ТЗ-структуры Fact (subject/predicate/object, event_id, party_position_ids, evidence_ids как стабильные связи на доменные EvidenceFragment). `evidence_span_ids` в DB заполняются пустыми в trace из fact_registry (`case_evidence_trace.py` строит facts с `evidence_span_ids: []`). Нет версионирования факта/lineage. Статусы отличаются от ТЗ §4.4/§3.5 семантики. |
| `Event` (ТЗ §4.2/4.3: Event + EventMention + identity profile) | нет | Не найдено моделей/таблиц `Event`, `EventMention`, `EventTypeProfile`. | Не найдено сервисов/репозиториев. | Не найдено. | Нужны модели Event/EventMention, правила identity (§4.3), связи fact↔event, хранение альтернативных дат (document/factual/received) без схлопывания. |
| `EventMention` | нет | Не найдено. | Не найдено. | Не найдено. | Нужна сущность упоминания события с provenance к EvidenceFragment/Span. |
| `PartyPosition` (ТЗ §4/5: позиция стороны, отдельная от факта/доказательства/вывода) | нет (только косвенно) | Косвенно: `CaseParticipant` (роль/имя) в `entities.py`; `CaseFact.party`/`party_role`; EvidencePack categories `claims/objections`; `CaseAnalysis.claims/objections` JSON. | `evidence_pack._classify` формирует категории claims/objections; extraction/fact_service не создаёт PartyPosition сущность. | Косвенно `test_evidence_spread/head` (категоризация). | Нужна отдельная сущность PartyPosition с ID, связями на evidence/fact/event/dispute, статусом спора/утверждения; сейчас позиции растворены в тексте/JSON. |
| `Dispute` (ТЗ §5: карта спора, статусы NOT_DISPUTED_BY_PARTIES/...) | нет | Не найдено модели `Dispute`. Есть только `CaseAnalysis.disputed_facts` (JSON) и `Contradiction` в extraction schema. | Не найдено Dispute Analyzer сервиса. | Не найдено тестов на dispute map. | Нужна модель Dispute со связями plaintiff/defendant positions, evidence, facts/events, unresolved_questions, review_required, статусами §5.3; тестовый размеченный набор (§5.5). |
| `Contradiction` (ТЗ §6: relation types, ссылки на fact/evidence обеих сторон, detection_method) | частично | Pydantic `Contradiction` в `extraction/schemas.py` (kind/values/sources/blocking). В `CaseFact`/`CaseAmountItem` reconciliation создаются fact-записи `amount_conflict/amount_duplicate` (через trace). | `validation/evidence.detect_contradictions/apply_contradictions` (формальные расхождения сумм/дат). `case_evidence_trace.reconcile_case_amounts` (конфликты/дубли/связка компонентов с total). | `test_evidence_validation.py` покрывает detect/apply contradictions на registry. | Не покрывает ТЗ §6: нет сущности Contradiction с `fact_id_a/b`, `evidence_id_a/b`, `relation_type` (SUPPORTS/CONTRADICTS/...), `detection_method/confidence/explanation/review_required`. Нет семантического уровня (§6.2). Нет API/хранилища отдельной таблицы противоречий. |
| `LegalNorm` (ТЗ §3.1 сущность; §17+ контекст права) | частично (инфраструктурно) | `LawDocument` (`entities.py:570`) — article/part/paragraph/text/effective_from/to/source/version. Legal corpus: `LegalAct/LegalProvision/LegalEdition/LegalSourceSnapshot` (`entities.py` конец файла, видны классы). | Репозитории `LegalAct/Provision/Edition/SourceSnapshotRepository` (`db/case_evidence.py:524+`). `legal_sources`/`legal_corpus` сервисы существуют в дереве (`services/legal_*.py`). | Тестов, специфичных для LegalNorm entity как части Evidence/Fact слоя, в целевом наборе не найдено. | Нет связки LegalNorm с Fact/Claim/Dispute как типизированной сущности ТЗ §3.1; для Phase 7 нужен claim-level link на versioned legal source (§16). |
| `AnalysisConclusion` (ТЗ §3.1) | нет (только surrogate) | Суррогат: `CaseAnalysis` (`entities.py:366`) — JSON сводка + `is_mock`; `FactRegistry.summary/payload` snapshot. | `case_service`/draft flow используют CaseAnalysis/EvidencePack; отдельного conclusion registry нет. | Не найдено прямых тестов AnalysisConclusion. | Нужна отдельная сущность аналитического вывода с provenance/статусом/версией, отделённая от доказательства и позиции стороны; сейчас выводы/гипотезы не типизированы. |

## 3. Проверка требований из prompt

### 3.1 Provenance / offsets / status

- **Есть (частично):** `DocumentChunk` хранит `page/paragraph/character_start/character_end/anchor` (`entities.py:326-357`). `DocumentSpan` хранит `page_number/char_start/char_end/quote/text_hash/extractor_version/bbox` (`entities.py:961-989`). `DocumentPage` хранит `text_hash`, `extraction_method`, `ocr_confidence`, `needs_review`, offsets в `metadata_json` (строятся в `CaseEvidenceIngestionService._build_page_rows`). `CaseEvidenceSpan` хранит статус (`status`, default `extracted`), confidence, source_ref, links.
- **Нет/не доведено:** единый контракт статусов ТЗ §3.5 (`EXTRACTED/SOURCE_VERIFIED/HUMAN_VERIFIED/REJECTED/REVIEW_REQUIRED/SOURCE_UNAVAILABLE`) не реализован как enum/валидация. Нет проверок целостности provenance (`source_text[start:end] == quote`, проверка версии текста) и нет `SourceSpanResolver/EvidenceIntegrityValidator/DocumentVersionRegistry/PageAnchorResolver` (§3.4). В ingestion spans `char_start/end` берутся из chunk offsets (страничная/чанковая эвристика), но формальная верификация отсутствует.

### 3.2 Связи fact ↔ evidence

- **Есть (частично):** DB `CaseFact.evidence_span_ids` и `CaseAmountItem.evidence_span_ids` поля существуют (`entities.py:1046-1047`, `1076`). `CaseEvidenceSpan` ссылается на document/manifest/page/span/chunk.
- **Фактический gap:** при dual-write из extraction registry факты/суммы создаются с `evidence_span_ids: []` и только `legacy_source` (`case_evidence_trace._fact_rows_from_registry`, строки ~172-216). Для EvidencePack dual-write создаются `CaseEvidenceSpan` строки, но amount items из pack получают `evidence_span_ids` только если переданы извне (в текущем вызове не передаются). `EvidencePack` (draft agent) использует source_document/page/chunk_anchor текстово, не ID `CaseEvidenceSpan`.
- **Итог:** связь fact↔evidence в БД предусмотрена полями, но end-to-end линковка из fact extraction в конкретные span IDs не реализована.

### 3.3 Event identity

- **Не найдено.** Нет `Event`, `EventMention`, `EventTypeProfile`, нет identity keys/tolerance/forbidden merge conditions. Даты в extraction (`CaseDate`) и trace (`CaseFact` с `event_date`) не моделируют разделение даты документа/фактического действия/получения документа.

### 3.4 Dispute / contradiction

- **Contradiction (частично):** формальные противоречия сумм/дат в `validation/evidence.py` (детерминированно). Amount reconciliation conflicts/duplicates в `case_evidence_trace.py` (детерминированно, пишет `CaseFact` source=`amount_reconciliation`).
- **Dispute:** не найдено. Нет сущности/сервиса/статусов ТЗ §5.3, нет карты спора с позициями сторон и unresolved questions как доменной модели.

### 3.5 UCR (Unified Case Representation)

- **Не найдено как UCR по ТЗ §8.** Есть суррогаты: `CaseAnalysis` (JSON blob в БД, mock flag) и in-memory `EvidencePack`/`CaseRegistry` snapshot (`FactRegistry.payload`). Нет `CaseAnalysisPackage` с версиями, явными ID-связями между Document/EvidenceFragment/Fact/Event/PartyPosition/Dispute/Contradiction/LegalNorm, статусами пакета и quality metrics.

## 4. Главные gaps для Phase 1–7 (приоритизировано)

1. **P0 (Phase 1/3): канонический EvidenceFragment + provenance contract.** Нужна модель/контракт по ТЗ §3.3-3.5 (source_version, verification_status enum, fragment_type, нормализация/offset policy) и проверки §3.4 (`SourceSpanResolver`, `EvidenceIntegrityValidator`, `DocumentVersionRegistry`, `PageAnchorResolver`) + unit tests.
2. **P0 (Phase 1/2): единая модель Document identity/versioning.** Сейчас `CaseDocument` и `DocumentManifest` дублируют роль документа; нужны явные правила: immutable original, file_hash/source_hash, версии parser/ocr/text, связь manifest<->document без расхождений.
3. **P0 (Phase 2): нормальный Fact слой с evidence links.** `CaseFact` (DB) не получает `evidence_span_ids` из extraction; `extraction.schemas.CaseFact` плоский. Нужна связка Fact -> EvidenceFragment IDs + статусы §4.4/§3.5 и lineage/версионирование.
4. **P0 (Phase 3): Event/EventMention + identity rules.** Полностью отсутствует (§4.2-4.3). Без этого нельзя корректно дедуплицировать упоминания и строить dispute/contradiction по событиям.
5. **P0 (Phase 4): PartyPosition + Dispute модели.** Позиции сторон сейчас только текстовые категории/JSON. Нужны сущности и связи на facts/evidence/events/claims/objections (§5).
6. **P0/P1 (Phase 5): Contradiction detector по ТЗ §6.** Нужна отдельная сущность с fact/evidence IDs обеих сторон, relation_type, detection_method/confidence/explanation/review_required; текущая реализация покрывает только формальные числовые/датовые расхождения.
7. **P0 (Phase 6): UCR / CaseAnalysisPackage (§8).** Нет типизированного пакета с версионированием и графом связей; `CaseAnalysis` JSON недостаточен.
8. **P0 (Phase 7): Claim-level source integrity (§16).** Нет `DraftClaim`/claim registry и сквозной трассировки draft claim -> fact/evidence/legal source. Текущее verification/evidence_assessment покрывает лишь часть проверок.
9. **Тестовый gap:** нет видимых тестов на ingestion manifest/job/worker/pages/spans/trace dual-write; существующие тесты покрывают extraction schema, quote/contradiction validation, evidence pack slicing и API facts snapshot.

## 5. Ограничения аудита

- Поиск по `backend/app/models/entities.py` на ключи `Event|Mention|PartyPosition|Dispute|Contradiction|LegalNorm|AnalysisConclusion|UCR` дал только `Contradiction` в `CaseAnalysis` JSON-поле (строка ~380) и `Contradiction` в extraction schema (отдельный файл).
- Файл ТЗ прочитан из указанного пути; извлечение секций делалось через временный файл в `%TEMP%` (без изменения репозитория).
- Не проверялся runtime/БД/миграции выполнением; выводы основаны на статическом чтении кода и тестов.
