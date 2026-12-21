# Case Intelligence Data Model (Phase 1, пакет D5)

Статус: проект (design-only). Код/миграции/тесты не менялись.
Дата: 2026-12-05.

## 0. Контекст и границы

- Текущее состояние зафиксировано аудитом Phase 0: `docs/audit/PHASE_0_REPORT.md`, `MODULE_INVENTORY.md`, `TZ_COVERAGE.md`, `LOCAL_ONLY_AUDIT.md`.
- Канонический слой данных (согласованное решение): **trace-слой** `DocumentManifest` / `DocumentPage` / `DocumentSpan` / `CaseEvidenceSpan` / `CaseFact` / `CaseAmountItem`.
- Legacy-слой **не удаляется** и остаётся адаптером/совместимостью: `EvidenceItem` (DB) + in-memory `EvidencePack`/`EvidenceItem` (draft), `FactRegistry` (snapshot JSON), `CaseAnalysis` (JSON blob).
- Основной draft pipeline не меняется; новые сущности подключаются только через shadow/feature flags (default off).
- Ограничения БД (AGENTS.md, п.61): только `Uuid`, `JSON` (не `JSONB`), `String` (+ Pydantic-валидация вместо native Enum), `DateTime(timezone=True)`, `Date`. Никаких `SERIAL/BIGSERIAL`, `ALTER COLUMN` без batch.

## 1. Общая ERD-схема

Нотация: `PK` — первичный ключ, `FK` — внешний ключ, `?` — nullable, `[]` — JSON-массив/объект, `1—N` / `1—1` / `N—M (link)`.

### 1.1 Существующие сущности (as-is)

```text
Case 1--N CaseDocument 1--N DocumentChunk
Case 1--N DocumentManifest 1--N DocumentPage
DocumentManifest 1--N DocumentSpan
DocumentPage 1--N DocumentSpan (optional)
CaseDocument 0..1--N DocumentManifest (case_document_id)
CaseDocument 0..N DocumentPage/DocumentSpan/CaseEvidenceSpan (optional link)
DocumentSpan 0..1--N CaseEvidenceSpan
DocumentChunk 0..1--N CaseEvidenceSpan
Case 1--N CaseEvidenceSpan
Case 1--N CaseFact
Case 1--N CaseAmountItem
CaseAmountItem 0..1--N CaseAmountItem (included_in_total_id)

Legacy (параллельный контур, не канон):
Case 1--N EvidenceItem                (legacy evidence pack, DB)
Case 1--1 CaseAnalysis                (legacy JSON analysis)
Case 1--N FactRegistry                (legacy fact snapshot JSON)
Case 1--N Draft 1--N DraftVersion
Draft 1--N Verification

Legal (существующий registry):
LegalAct 1--N LegalProvision 1--N LegalEdition
LegalSourceSnapshot (standalone)
LawDocument (legacy flat law row, используется текущим RAG/law context)
```

### 1.2 Целевые сущности Case Intelligence (новые, канон)

```text
Case 1--N CaseAnalysisPackage (versioned UCR container)

CaseAnalysisPackage 1--N CasePartyPosition
CaseAnalysisPackage 1--N CaseEvent
CaseEvent 1--N CaseEventMention
CaseEventMention N--1 CaseEvidenceSpan   (provenance)
CaseEventMention N--1 DocumentSpan?      (optional direct source)
CaseEventMention N--1 CasePartyPosition? (who asserted/mentioned)

CaseAnalysisPackage 1--N CaseDispute
CaseDispute N--M CasePartyPosition       (through case_dispute_positions or JSON ids in phase-1 design)
CaseDispute N--M CaseFact                (through case_dispute_facts)
CaseDispute N--M CaseEvent               (through case_dispute_events)
CaseDispute N--M CaseEvidenceSpan        (through case_dispute_evidence)

CaseAnalysisPackage 1--N CaseContradiction
CaseContradiction N--1 CaseFact? (fact_id_a)
CaseContradiction N--1 CaseFact? (fact_id_b)
CaseContradiction N--M CaseEvidenceSpan (through case_contradiction_evidence)

CaseAnalysisPackage 1--N CaseClaim (draft-claim / analysis claim registry)
CaseClaim N--M CaseFact
CaseClaim N--M CaseEvidenceSpan
CaseClaim N--M LegalProvision/LegalEdition (through case_claim_legal_refs)

CaseFact N--M CaseEvidenceSpan           (existing evidence_span_ids JSON -> целевая link-table case_fact_evidence)
CaseAmountItem N--M CaseEvidenceSpan     (existing evidence_span_ids JSON -> целевая link-table case_amount_evidence)
```

Принцип: новые сущности **ссылаются на trace-слой** (`CaseEvidenceSpan`/`DocumentSpan`/`DocumentManifest`) и не дублируют provenance-поля документа/цитаты.

## 2. Сущности: назначение, поля, статусы, provenance, версии

Ниже: существующие (канон/legacy) + новые. Типы указаны в переносимом формате проекта.

### 2.1 Канонический trace-слой (существующий)

#### DocumentManifest (`document_manifests`) — есть
- Назначение: манифест загрузки/ingestion, дедуп и версия обработки файла.
- Ключевые поля: `id PK`, `case_id FK cases`, `original_filename`, `stored_filename`, `storage_path`, `media_type`, `source_hash`(sha256), `file_size`, `status`, `is_duplicate`, `document_version`, `metadata_json`, `case_document_id FK case_documents?`, `page_count?`, `extractor_version`, `ocr_version`, `embedding_model?`, `error`.
- Статусы: `queued|processing|completed|failed` (строка; сейчас соответствует `DocumentManifestStatus`).
- Provenance/версии: `source_hash`, `document_version`, `extractor_version`, `ocr_version`, `embedding_model`, `storage_path` (immutable blob путь).
- Связи: Case 1—N; CaseDocument 0..1—N; DocumentPage/Span 1—N.

#### DocumentPage (`document_pages`) — есть
- Назначение: извлечённая страница/лист как источник текстовых координат.
- Поля: `case_id FK`, `manifest_id FK`, `case_document_id FK?`, `page_number`, `page_label`, `text`, `text_hash`, `extraction_method`, `ocr_confidence?`, `needs_review`, `metadata_json` (offset map).
- Статус: явного нет; `needs_review` + `extraction_method`.
- Provenance: `manifest_id`, `page_number/label`, `text_hash`, offsets в metadata.

#### DocumentSpan (`document_spans`) — есть
- Назначение: минимальный фрагмент текста с координатами в странице/документе.
- Поля: `case_id FK`, `manifest_id FK`, `case_document_id FK?`, `page_id FK?`, `chunk_index?`, `page_number?`, `page_label`, `char_start?`, `char_end?`, `bbox? JSON`, `quote`, `text_hash`, `extractor_version`, `metadata_json`.
- Статус: нет явного verification status (gap к ТЗ §3.5).
- Provenance: ссылка на manifest/page/document + offsets + quote hash/version.

#### CaseEvidenceSpan (`case_evidence_spans`) — есть, канонический evidence-fragment для анализа
- Назначение: нормализованный evidence-fragment/ссылка на источник для facts/amounts/disputes/claims.
- Поля: `case_id FK`, `document_id FK case_documents?`, `manifest_id FK?`, `page_id FK?`, `span_id FK document_spans?`, `chunk_id FK document_chunks?`, `source_ref`, `page_number?`, `page_label`, `char_start?`, `char_end?`, `quote`, `text_hash`, `extraction_method`, `confidence?`, `status`, `metadata_json`.
- Статусы (текущее): `extracted` (строка). Целевое расширение (без native Enum): `extracted|source_verified|human_verified|rejected|review_required|source_unavailable`.
- Provenance: полная цепочка `case -> document/manifest -> page/span/chunk -> offsets/quote/hash`.
- Версии: через `manifest_id`/`text_hash`/`extractor_version` (в DocumentSpan/Manifest) + `metadata_json.source_version` (добавить конвенцию).

#### CaseFact (`case_facts`) — есть
- Назначение: нормализованный факт дела, пригодный для dispute/contradiction/claim-linking.
- Поля: `case_id FK`, `fact_type`, `normalized_value JSON`, `party_role?`, `event_date?`, `status`, `confidence?`, `source`, `evidence_span_ids JSON[]`, `legacy_source JSON`, `metadata_json`.
- Статусы (текущее): свободная строка (`extracted` и др.). Целевое: `extracted|source_verified|human_verified|rejected|review_required|conflicted`.
- Provenance: `evidence_span_ids` (сейчас gap: dual-write пустой), `legacy_source`, `source`.
- Версия: `created_at` + `metadata_json.fact_version`/`analysis_package_id` (целевая привязка).

#### CaseAmountItem (`case_amount_items`) — есть
- Назначение: нормализованная денежная позиция.
- Поля: `value_minor_units`, `currency`, `amount_type`, `source_role`, `claimant_id?`, `period_from/to?`, `included_in_total_id FK self?`, `status`, `evidence_span_ids JSON[]`, `legal_basis JSON`, `metadata_json`.
- Статусы: строка (`extracted|confirmed|conflicted|review_required` целевой набор).
- Provenance: `evidence_span_ids`, `legal_basis`, `metadata_json.source`.

### 2.2 Legacy-слой (адаптер, не канон)

#### EvidenceItem (`evidence_items`) — legacy DB
- Назначение: сохранённый legacy evidence-pack для существующих API/экранов.
- Поля: `case_id`, `category`, `content`, `source JSON`, `confidence?`, `requires_review`.
- Статус: нет; `requires_review` bool.
- Provenance: слабая (`source` JSON без обязательного span-id/offset контракта).
- Роль: read-compat / adapter output. Новая аналитика не должна писать каноническую истину только сюда.

#### FactRegistry (`case_fact_registries`) — legacy snapshot
- Назначение: снимок extraction payload/summary для UI и истории прогонов.
- Поля: `case_id`, `status`, `model`, `documents`, `duration_sec`, `payload JSON`, `summary JSON`.
- Статус: `needs_review|ok|failed` (фактический).
- Provenance: косвенная (внутри payload). Не канон факта.
- Роль: snapshot/аудит extraction, источник для backfill.

#### CaseAnalysis (`case_analyses`) — legacy blob
- Назначение: старый агрегированный анализ (facts/claims/objections/disputed... JSON).
- Поля: JSON списки + `is_mock`.
- Provenance: отсутствует на уровне ссылок.
- Роль: совместимость; заменяется `CaseAnalysisPackage` как канон.

### 2.3 Новые сущности (проект)

Все новые таблицы: `id UUID PK`, `created_at/updated_at DateTime(tz)`, `case_id UUID FK cases ON DELETE CASCADE` (кроме справочников), JSON только `JSON`.

#### CaseAnalysisPackage (`case_analysis_packages`) — UCR контейнер
- Назначение: версионированный пакет анализа дела (UCR) для shadow/сравнения/аудита.
- Ключевые поля: `case_id`, `package_version` (Integer), `status` (String), `source` (String: `shadow_v1|manual|migration`), `pipeline_version` (String), `input_hash` (String 64), `fact_registry_id FK case_fact_registries?`, `evidence_snapshot_hash` (String 64), `summary JSON`, `quality_metrics JSON`, `limitations JSON[]`, `is_shadow` (Boolean), `built_by` (String), `error` (Text).
- Статусы: `building|ready|failed|superseded|review_required`.
- Provenance: ссылки на исходные snapshot/hash/версии; сам пакет не хранит «сырые» доказательства, только связи/агрегаты.
- Версионирование: уникальность `(case_id, package_version)`; `latest` определяется по `package_version`/`created_at`; старые не удаляются.

#### CasePartyPosition (`case_party_positions`)
- Назначение: нормализованная позиция стороны/участника (утверждение, возражение, просьба).
- Поля: `package_id FK case_analysis_packages`, `party_role` (String), `participant_name` (String), `position_type` (String: `claim|objection|admission|request|argument|procedural_position`), `text` (Text), `normalized_text` (Text), `status` (String), `confidence` (Float?), `source` (String), `evidence_span_ids JSON[]` (phase 1) / link-table позже, `metadata_json`.
- Статусы: `extracted|source_verified|human_verified|rejected|review_required`.
- Provenance: evidence_span_ids + source (`evidence_pack|fact_registry|manual|llm_extract`).

#### CaseEvent (`case_events`)
- Назначение: каноническое событие дела (дедуплированная сущность).
- Поля: `package_id FK`, `event_type` (String), `title` (String), `event_date?` (Date), `date_from?`, `date_to?`, `date_precision` (String: `exact|day|month|year|range|unknown`), `actor` (String), `object` (String), `location` (String), `status` (String), `confidence` (Float?), `identity_key` (String 200), `attributes JSON`, `metadata_json`.
- Статусы: `candidate|confirmed|merged|rejected|review_required`.
- Provenance: через `CaseEventMention`.
- Версия: в рамках `package_id`; `identity_key` детерминирован.

#### CaseEventMention (`case_event_mentions`)
- Назначение: конкретное упоминание события в источнике (не событие!).
- Поля: `package_id FK`, `event_id FK case_events`, `evidence_span_id FK case_evidence_spans?`, `document_span_id FK document_spans?`, `manifest_id FK document_manifests?`, `mentioned_date?` (Date), `date_kind` (String: `document_date|event_date|received_date|unknown`), `actor` (String), `action` (String), `object` (String), `quote` (Text), `confidence` (Float?), `extraction_method` (String), `status` (String), `metadata_json`.
- Статусы: `extracted|source_verified|rejected|review_required`.
- Provenance: обязательна ссылка минимум на один source anchor (`evidence_span_id` или `document_span_id` или manifest+offset в metadata; целевое — `evidence_span_id NOT NULL` после backfill).

#### CaseDispute (`case_disputes`)
- Назначение: узел карты спора (что именно спорно и между кем).
- Поля: `package_id FK`, `dispute_type` (String: `fact|amount|qualification|procedure|evidence|other`), `subject` (String), `description` (Text), `status` (String), `plaintiff_position_id FK case_party_positions?`, `defendant_position_id FK case_party_positions?`, `court_position` (Text), `unresolved_questions JSON[]`, `review_required` (Boolean), `confidence` (Float?), `metadata_json`.
- Статусы ТЗ §5.3 (строкой): `NOT_DISPUTED_BY_PARTIES|DISPUTED_BY_PLAINTIFF|DISPUTED_BY_DEFENDANT|DISPUTED_BY_BOTH|COURT_CANNOT_DETERMINE|REQUIRES_EXPERTISE|REVIEW_REQUIRED`.
- Provenance: через link-таблицы к facts/events/evidence/positions.

#### CaseDisputeFact / CaseDisputeEvent / CaseDisputeEvidence (`case_dispute_*`)
- Назначение: явные связи dispute с каноническими сущностями.
- Поля: `dispute_id FK`, `fact_id/event_id/evidence_span_id FK`, `role` (String: `supports|contradicts|context|basis`), `metadata_json`.
- Уникальность: `(dispute_id, fact_id, role)` и аналоги.

#### CaseContradiction (`case_contradictions`)
- Назначение: формальное/семантическое противоречие с объяснением и доказательной привязкой.
- Поля: `package_id FK`, `contradiction_type` (String: `amount|date|party|event|legal_basis|semantic|procedural`), `relation_type` (String: `CONTRADICTS|SUPPORTS|DIFFERENT_CONTEXT|DUPLICATE|AMBIGUOUS|REQUIRES_REVIEW`), `severity` (String: `low|medium|high|critical`), `fact_id_a FK case_facts?`, `fact_id_b FK case_facts?`, `evidence_span_id_a FK case_evidence_spans?`, `evidence_span_id_b FK case_evidence_spans?`, `detection_method` (String: `deterministic_rule|llm|hybrid|manual`), `confidence` (Float?), `explanation` (Text), `status` (String), `review_required` (Boolean), `metadata_json`.
- Статусы: `detected|confirmed|rejected|resolved|review_required`.
- Provenance: обе стороны должны иметь ссылку на fact или evidence span (инвариант).

#### CaseClaim (`case_claims`) — claim registry (анализ/черновик)
- Назначение: атомарное утверждение, для которого можно проверить источник.
- Поля: `package_id FK?`, `draft_id FK drafts?`, `draft_version?`, `claim_kind` (String: `fact|legal|procedural|amount|conclusion`), `text` (Text), `normalized_text` (Text), `status` (String), `support_status` (String), `confidence` (Float?), `source_section` (String), `review_required` (Boolean), `metadata_json`.
- Статусы: `drafted|checked|supported|unsupported|contradicted|review_required`.
- Provenance: link-таблицы на facts/evidence/legal refs.

#### Link tables (целевые)
- `case_fact_evidence` (`case_fact_id`, `evidence_span_id`, `role`, `confidence?`).
- `case_amount_evidence` (`case_amount_item_id`, `evidence_span_id`, `role`).
- `case_claim_facts` (`claim_id`, `fact_id`, `role`).
- `case_claim_evidence` (`claim_id`, `evidence_span_id`, `role`).
- `case_claim_legal_refs` (`claim_id`, `legal_provision_id?`, `legal_edition_id?`, `law_document_id?`, `citation_text`, `relevance_note`).

Для MVP-фаз допускается начать с JSON id-массивов в новых таблицах, но только при наличии плана миграции в link-таблицы до Phase 7 (см. migration plan).

## 3. Маппинг legacy ↔ canonical

### 3.1 EvidenceItem (legacy) ↔ CaseEvidenceSpan (canonical)

| Legacy EvidenceItem | Canonical CaseEvidenceSpan | Правило |
|---|---|---|
| `case_id` | `case_id` | прямое |
| `category` | `metadata_json.legacy_category` | сохранить |
| `content` | `quote` (и `metadata_json.legacy_content` если quote нормализуется) | quote не выдумывать; если нет offset — `status=review_required` |
| `source.document_id` | `document_id` | прямое при валидном UUID |
| `source.page` | `page_number` | прямое |
| `source.anchor` | `source_ref` | прямое |
| `source.chunk_anchor` | `chunk_id`/`source_ref` lookup | best-effort резолв по chunk anchor |
| `confidence` | `confidence` | прямое |
| `requires_review` | `status=review_required` / metadata flag | bool -> status |
| нет | `span_id/page_id/manifest_id/char_start/end/text_hash` | обогащать через DocumentSpan/Chunk lookup; отсутствие не блокирует backfill |

Обратная совместимость: API/старый UI могут получать EvidenceItem как projection из CaseEvidenceSpan (`category/content/source/confidence/requires_review`).

### 3.2 CaseAnalysis (legacy) ↔ CaseAnalysisPackage (canonical)

| CaseAnalysis | CaseAnalysisPackage | Правило |
|---|---|---|
| `facts/claims/objections/evidence/...` JSON | `summary JSON` + нормализованные child rows | JSON сохраняется в `summary.legacy_analysis` |
| `is_mock` | `metadata_json.is_mock` / `source` | сохранить |
| `case_id` unique | `case_id + package_version` | создать `package_version=1` при backfill |
| нет | `status/input_hash/pipeline_version/quality_metrics` | вычислить/заполнить минимально |

CaseAnalysis остаётся read-only legacy до завершения shadow-проверки.

### 3.3 FactRegistry (legacy snapshot) ↔ CaseFact (canonical)

| FactRegistry.payload.* | CaseFact | Правило |
|---|---|---|
| `facts[].type/fact_type` | `fact_type` | прямое |
| `facts[].value/raw/normalized` | `normalized_value` | JSON-объект с `raw/normalized/unit/currency` |
| `facts[].party` | `party_role` | нормализовать строку |
| `facts[].date` | `event_date` | parse date или null |
| `facts[].status` | `status` | map в канонический статус |
| `facts[].confidence` | `confidence` | прямое |
| `facts[].source` | `legacy_source` | сохранить оригинал |
| `source.quote/page/anchor` | `CaseEvidenceSpan` + link | **P0 gap**: резолвить в span и записывать evidence links |
| registry id/model | `metadata_json.fact_registry_id/model` | provenance прогона |

FactRegistry не удаляется: это снимок extraction run. CaseFact — каноническая нормализованная проекция.

## 4. Разделение ответственности

### 4.1 Registry (канонические данные)
- `DocumentManifest/Page/Span/CaseEvidenceSpan`: provenance и evidence.
- `CaseFact/CaseAmountItem`: нормализованные факты/суммы.
- `CaseEvent/EventMention`: события и упоминания (не смешивать).
- `CasePartyPosition/CaseDispute/CaseContradiction`: позиции и аналитические связи.
- `CaseClaim` + links: проверяемые утверждения (draft/analysis).

Registry хранит **данные и связи**, не текстовое объяснение для пользователя.

### 4.2 Package (CaseAnalysisPackage / UCR)
- Версионированный контейнер результата анализа.
- Содержит: ссылки на snapshot/версии источников, агрегаты, quality metrics, статус сборки, ограничения.
- Не является источником истины для отдельных фактов; истина факта — в `CaseFact` + evidence links.
- Используется для shadow compare, аудита, воспроизводимости, экспорта отчёта.

### 4.3 Verification
- Читает registry/package, не мутирует исходные evidence/facts «молча».
- Пишет результаты в `Verification` (существующее) и/или `case_claims.support_status` + verification artifacts.
- Любая авто-правка статуса факта/спана должна быть явной, трассируемой (`status`, `metadata_json.verification`, audit entry).
- Verification не создаёт provenance; он только подтверждает/отклоняет существующую связь.

## 5. Инварианты целостности и индексы

### 5.1 Инварианты (должны проверяться кодом/тестами)

1. **Provenance evidence**: для `CaseEvidenceSpan` при `status in (source_verified,human_verified)` обязаны быть `document_id|manifest_id`, валидный source locator (`span_id` или `chunk_id` или `page_number+char_start+char_end`), и `quote` непустой.
2. **Offset integrity**: если есть `char_start/char_end` и доступен source text, то `0 <= start < end <= len(source_text)` и `source_text[start:end] == quote` (после нормализации пробелов — только как отдельный флаг, не silent pass).
3. **Fact traceability**: `CaseFact.status='source_verified'` запрещён без evidence links (целевое правило после backfill; переходный период — `review_required`).
4. **No event=mention collapse**: `CaseEventMention` всегда ссылается на `event_id`; `CaseEvent` не хранит quote как единственный источник.
5. **Contradiction symmetry of evidence**: у `CaseContradiction` должна быть заполнена сторона A и B (fact или evidence span) + `explanation`.
6. **Dispute links**: `CaseDispute` не может быть `DISPUTED_*` без хотя бы одной позиции стороны и одного evidence/fact/event linkage.
7. **Package immutability**: содержимое опубликованного `CaseAnalysisPackage` (status=`ready|superseded`) не редактируется in-place; новая сборка = новый `package_version`.
8. **Version binding**: ссылки на spans/facts внутри package должны принадлежать тому же `case_id`.

### 5.2 Индексы / уникальности (целевые)

Существующие индексы сохранить. Добавить:

- `document_manifests(case_id, source_hash)` unique where not null/обычный unique по бизнес-правилу дедупа (уже есть find_by_hash; закрепить индексом).
- `document_manifests(case_id, created_at)`.
- `document_pages(manifest_id, page_number)` unique.
- `document_spans(manifest_id, page_number, char_start, char_end, text_hash)` index (не unique из-за OCR дублей, но полезен для резолва).
- `case_evidence_spans(case_id, document_id, page_number, char_start, char_end)` index.
- `case_evidence_spans(case_id, status)`.
- `case_facts(case_id, fact_type, status)`.
- `case_facts(case_id, source)`.
- `case_amount_items(case_id, amount_type, status)`.
- `case_analysis_packages(case_id, package_version)` unique.
- `case_analysis_packages(case_id, status, created_at)`.
- `case_party_positions(package_id, party_role, position_type)`.
- `case_events(package_id, identity_key)` unique.
- `case_event_mentions(event_id)`, `(evidence_span_id)`.
- `case_disputes(package_id, status)`.
- `case_contradictions(package_id, status)`.
- `case_claims(draft_id, draft_version)`, `(package_id, status)`.
- link tables: unique по паре (`*_id`, `*_id`, `role`) + индексы по FK.

Для SQLite/Postgres: обычные B-Tree индексы; JSON-GIN не использовать (непортируемо в SQLite).

## 6. Открытые вопросы

1. **Канонический ID evidence для API**: использовать `case_evidence_spans.id` как внешний `evidence_id` или ввести стабильный публичный ID. Рекомендация: внешний = `case_evidence_spans.id`.
2. **Статусы строкой vs Enum**: в коде можно держать `StrEnum`, в БД — `String` (по правилу проекта). Нужно единое место валидации.
3. **Backfill evidence links для старых FactRegistry**: payload не всегда содержит точные offsets; допустим статус `review_required` при неполном резолве.
4. **Event identity key**: deterministic hash от нормализованных (`case_id|event_type|actor|object|date_bucket|amount_bucket`) — нужна финальная спецификация tolerances.
5. **Claim registry scope**: Phase 7 требует draft claims; нужно решить, хранить ли pre-draft claims в package (да, полезно для shadow) отдельно от draft_version.
6. **Document identity**: оставить duality `CaseDocument` + `DocumentManifest` с явным контрактом (`manifest.case_document_id`) или вводить новый `Document` surrogate. Рекомендация: не вводить третью сущность, закрепить контракт.
7. **Размер JSON в SQLite**: большие `summary/quality_metrics` допустимы, но нужен лимит и вынос тяжёлых артефактов в файл/артефакт-хранилище.
8. **Связь с LegalNorm**: для Phase 7 достаточно link на `LegalProvision/LegalEdition/LawDocument`; отдельная сущность `LegalNorm` не обязательна, если есть versioned legal refs.
