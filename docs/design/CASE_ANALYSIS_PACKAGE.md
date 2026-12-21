# Case Analysis Package (CAP) — проект контракта (Phase 1, пакет D4)

Статус: **design-only**, код не менялся.  
Дата: 2026-12-05.  
Основание: `docs/audit/*`, текущий runtime (`DraftService.generate`, EvidencePack, trace-слой, verification/audit), ТЗ `writing-block (19).md` §8, §9, §15, §16, §18.

## 0. Цель и границы

`CaseAnalysisPackage` (UCR / CAP) — каноническое структурированное представление дела для анализа, генерации и проверки. Пакет **не заменяет** текущий draft pipeline на Phase 1; он вводится как параллельный слой (Shadow Mode) и собирается из канонических registry-слоёв trace.

Жёсткие ограничения:
- Канонический слой данных — **trace/registry** (`DocumentManifest/Page/Span`, `CaseEvidenceSpan`, `CaseFact`, `CaseAmountItem`, legal registry). Legacy `EvidencePack` — **адаптер/представление** для текущих генератора и verification.
- Никаких выдуманных фактов/норм/цитат/событий. Отсутствие источника = gap/`UNVERIFIABLE`/`REVIEW_REQUIRED`, но не invented data.
- Каждый факт/утверждение/ссылка имеет provenance до исходного документа (document/page/char span/quote/version) или явно помечен как непроверяемый.
- Shadow Mode не меняет результат генерации, статус verification, экспорт и persisted draft/version.

## 1. `CaseAnalysisPackage`: полная схема

### 1.1 Верхний уровень

```yaml
CaseAnalysisPackage:
  package_id: uuid
  case_id: uuid
  schema_version: "cap/1.0"            # версия контракта
  package_version: int                  # монотонная версия пакета по делу
  source_snapshot_hash: str             # детерминированный hash входных registry-срезов
  created_at: datetime(tz)
  built_by: "cap_builder/v1"
  build_mode: "shadow" | "active"      # Phase 1: только shadow
  status: CREATED|PROCESSING|PARTIALLY_PROCESSED|READY_FOR_ANALYSIS|REVIEW_REQUIRED|FAILED|SUPERSEDED

  documents: [DocumentRef]
  evidence: [EvidenceFragmentRef]       # нормализованные ссылки на trace spans
  facts: [Fact]
  events: [Event]
  party_positions: [PartyPosition]
  disputes: [Dispute]
  contradictions: [Contradiction]
  legal_sources: [LegalSourceRef]
  claims: [DraftClaim]                  # claim registry для draft/verification (§16)
  candidate_decisions: [CandidateDecision]

  unresolved_questions: [UnresolvedQuestion]
  missing_information: [MissingInformation]
  quality_metrics: QualityMetrics
  provenance_index: ProvenanceIndex      # индексы для O(1) разрешения ID
  meta: PackageMeta
```

Примечание по хранению: канонические сущности живут в нормализованных таблицах/registry; CAP может храниться как версионированный snapshot (JSON `payload` + индексные поля) + ссылки на registry IDs. JSON-сериализация допустима только как транспорт/снимок, не как единственный источник истины.

### 1.2 Documents / Evidence

```yaml
DocumentRef:
  document_id: uuid                     # CaseDocument.id (legacy doc identity)
  manifest_id: uuid?                    # DocumentManifest.id (ingestion identity)
  case_id: uuid
  filename: str
  document_type: str
  mime_type: str
  file_hash: str?                       # CaseDocument.sha256 / manifest.source_hash
  storage_path: str?
  page_count: int?
  text_version: str?                    # hash/version of extracted text
  parser_version: str?
  ocr_version: str?
  processing_status: str
  source_available: bool

EvidenceFragmentRef:                    # канонический фрагмент = CaseEvidenceSpan (+ DocumentSpan/Page)
  evidence_id: uuid                     # CaseEvidenceSpan.id
  case_id: uuid
  document_id: uuid?
  manifest_id: uuid?
  page_id: uuid?
  span_id: uuid?                        # DocumentSpan.id
  chunk_id: uuid?
  page_number: int?
  page_label: str?
  char_start: int?                      # полуинтервал [char_start, char_end)
  char_end: int?
  quote: str
  text_hash: str
  extraction_method: str
  extractor_version: str?
  source_version: str                   # manifest/doc version + text hash
  confidence: float?
  verification_status: EXTRACTED|SOURCE_VERIFIED|HUMAN_VERIFIED|REJECTED|REVIEW_REQUIRED|SOURCE_UNAVAILABLE
  metadata: dict
```

Инвариант provenance: для `SOURCE_VERIFIED`/`HUMAN_VERIFIED` обязаны быть `document_id`, валидный диапазон, `quote`, и проверка `source_text[char_start:char_end] == quote` по указанной версии текста. Если проверить нельзя — статус не выше `EXTRACTED`/`REVIEW_REQUIRED`/`SOURCE_UNAVAILABLE`, координаты не выдумываются.

### 1.3 Facts / Events / Positions / Disputes / Contradictions

```yaml
Fact:
  fact_id: uuid                         # CaseFact.id или новый stable fact id
  case_id: uuid
  fact_type: str                        # amount/date/claim/procedural/...
  subject: str?
  predicate: str?
  object: str?
  normalized_statement: str
  normalized_value: dict
  party_role: str?
  event_id: uuid?
  event_date: date?
  amount: {value_minor_units:int, currency:str}? 
  evidence_ids: [uuid]                  # CaseEvidenceSpan IDs
  source_status: EXTRACTED|SOURCE_VERIFIED|HUMAN_VERIFIED|REJECTED|REVIEW_REQUIRED|SOURCE_UNAVAILABLE
  confidence: float?
  extraction_method: str                # deterministic/llm/manual/import
  version: int

Event:
  event_id: uuid
  case_id: uuid
  event_type: str
  event_date: date?
  date_qualifier: document_date|factual_date|received_date|unknown
  participants: [str]
  attributes: dict
  identity_key: str                     # детерминированный ключ по EventTypeProfile
  mention_ids: [uuid]
  fact_ids: [uuid]
  evidence_ids: [uuid]
  status: EXTRACTED|REVIEW_REQUIRED|SOURCE_VERIFIED

PartyPosition:
  position_id: uuid
  case_id: uuid
  party_role: plaintiff|defendant|third_party|court|other
  party_name: str?
  position_type: claim|objection|admission|procedural|other
  statement: str
  normalized_statement: str?
  fact_ids: [uuid]
  evidence_ids: [uuid]
  event_ids: [uuid]
  dispute_id: uuid?
  status: ASSERTED|DISPUTED|PARTIALLY_DISPUTED|WITHDRAWN|REVIEW_REQUIRED

Dispute:
  dispute_id: uuid
  case_id: uuid
  subject_matter: str
  claim_position_ids: [uuid]
  objection_position_ids: [uuid]
  fact_ids: [uuid]
  event_ids: [uuid]
  evidence_ids: [uuid]
  legal_source_ids: [uuid]
  status: NOT_DISPUTED_BY_PARTIES|DISPUTED|PARTIALLY_DISPUTED|INSUFFICIENT_INFORMATION|CONFLICTING_EVIDENCE|REQUIRES_HUMAN_REVIEW
  unresolved_questions: [str]
  review_required: bool

Contradiction:
  contradiction_id: uuid
  case_id: uuid
  fact_id_a: uuid?
  fact_id_b: uuid?
  evidence_id_a: uuid?
  evidence_id_b: uuid?
  relation_type: SUPPORTS|CONTRADICTS|PARTIALLY_SUPPORTS|MENTIONS_ONLY|UNRELATED|INSUFFICIENT_CONTEXT
  detection_method: rule|llm|hybrid|manual
  confidence: float?
  explanation: str
  review_required: bool
```

### 1.4 Legal sources / candidate decisions / meta

```yaml
LegalSourceRef:
  legal_source_id: uuid                 # legal act/provision/edition reference
  act_id: uuid?
  provision_id: uuid?
  edition_id: uuid?
  act_code: str                         # ГК/ГПК/АПК/...
  article: str
  part: str?
  point: str?
  edition_effective_from: date?
  edition_effective_to: date?
  as_of_date: date?                     # дата дела/события, на которую выбиралась редакция
  source_name: str
  source_url: str?
  source_artifact_sha256: str?
  quote: str?
  retrieval_method: registry|rag|manual
  applicability_status: RESOLVED|NOT_FOUND|EDITION_UNKNOWN|DATE_UNKNOWN|REVIEW_REQUIRED

CandidateDecision:
  candidate_id: uuid
  case_id: uuid
  kind: operative_outcome|qualification|limitation|procedure|other
  proposed_text: str
  basis_claim_ids: [uuid]
  basis_fact_ids: [uuid]
  basis_evidence_ids: [uuid]
  basis_legal_source_ids: [uuid]
  confidence: float?
  status: CANDIDATE|REVIEW_REQUIRED|REJECTED|ACCEPTED_FOR_DRAFT
  constraints: dict

PackageMeta:
  case_type: str
  document_kind: judgment|claim|other
  template_name: str?
  filing_date: date?
  builder_versions: {trace_schema:str, cap_schema:str, extractor:str?}
  feature_flags: {shadow_cap:bool, claim_registry:bool}
  source_counts: {documents:int, evidence:int, facts:int, claims:int}
```

## 2. Claim Registry (§16.2)

### 2.1 Схема `DraftClaim`

```yaml
DraftClaim:
  claim_id: uuid
  case_id: uuid
  draft_id: uuid?
  draft_version: int?
  package_id: uuid
  package_version: int
  section_id: str                       # ключ секции/anchor
  paragraph_index: int?
  sentence_index: int?
  claim_type: FACT|AMOUNT|DATE|LEGAL_REFERENCE|PROCEDURAL|PARTY_ROLE|OTHER
  text: str
  normalized_text: str
  materiality: LOW|MEDIUM|HIGH|CRITICAL

  fact_ids: [uuid]
  evidence_ids: [uuid]                  # CaseEvidenceSpan IDs
  legal_source_ids: [uuid]
  source_spans: [SourceSpanRef]         # конкретные quote/offset refs

  support_status: SUPPORTED|UNSUPPORTED|CONTRADICTED|UNVERIFIABLE
  verification_status: PENDING|VERIFIED|REVIEW_REQUIRED|REJECTED
  contradicted_by_claim_ids: [uuid]
  contradicted_by_evidence_ids: [uuid]
  review_required: bool
  review_reason: str?
  checked_by: rule|hybrid|human
  checked_at: datetime(tz)?
```

```yaml
SourceSpanRef:
  evidence_id: uuid?
  document_id: uuid?
  source_version: str?
  page_number: int?
  char_start: int?
  char_end: int?
  quote: str
  locator_quality: exact|normalized|unresolved
```

### 2.2 Статусы и семантика

- `SUPPORTED` — есть валидная привязка к источнику(ам): факт/доказательство и (для legal claim) legal source; для quote-claims проходит source integrity.
- `UNSUPPORTED` — утверждение есть, но валидной подтверждающей привязки нет.
- `CONTRADICTED` — есть валидный конфликт с доказательством/фактом/другим claim.
- `UNVERIFIABLE` — источник недоступен/нет координат/нет данных для проверки (fail-closed в отчёте, не PASS).

Отображение в существующий verification status (переходный период): любой `UNSUPPORTED|CONTRADICTED|UNVERIFIABLE` для material claim => минимум `REVIEW_REQUIRED`; `CONTRADICTED`/критичный `UNSUPPORTED` по сумме/процессу/юрисдикции/норме => `BLOCKED` по политике движка.

### 2.3 Привязка claim → evidence/fact/legal source/source span

Правила привязки (детерминированные, без угадывания):
1. **Amount/Date claim**: сначала матч по `CaseAmountItem`/`CaseFact(normalized_value)` и их `evidence_span_ids`; затем точный/нормализованный поиск в `EvidenceFragmentRef.quote` в пределах кейса. Без span/fact — `UNVERIFIABLE`/`UNSUPPORTED`.
2. **Fact claim**: ссылка на `fact_id` обязательна, факт обязан иметь `evidence_ids`.
3. **Legal reference claim**: ссылка на `legal_source_id` (provision+edition) и provenance нормы (source snapshot/artifact hash). Если редакция/дата не подтверждена — `REVIEW_REQUIRED`/`UNVERIFIABLE`, не `SUPPORTED`.
4. **Procedural/party claim**: привязка к fact/position/evidence из материалов дела; отсутствие источника не заменяется «здравым смыслом».

### 2.4 Где хранится

Phase 1 (design): логическая модель + snapshot в составе CAP.  
Целевая реализация (последующие фазы, без выполнения сейчас):
- таблица `case_claims` (доменная модель `DraftClaim`) с FK на `cases/drafts/draft_versions/case_analysis_packages`;
- таблица связей `draft_claim_sources` (claim_id, source_kind, source_id, span fields, locator_quality);
- индексы по `case_id`, `draft_version_id`, `support_status`, `section_id`.
- в `Verification.issues` допускается временный meta-блок `__claim_registry__`/`__draft_claims__` для совместимости, но каноника — registry-таблица/пакет.

## 3. Версионирование, audit trail, JSON schema/валидация, детерминированная сборка

### 3.1 Версионирование

- `package_version` инкрементируется только при изменении source snapshot дела (новый/изменённый документ, переингест, новый trace/fact/legal snapshot, новый builder schema).
- `source_snapshot_hash` = стабильный hash от отсортированных входов: manifest/document hashes, page/span hashes, fact/amount/legal IDs+versions, schema_version, builder version, as_of_date.
- Любой rebuild с тем же `source_snapshot_hash` и `schema_version` даёт эквивалентный пакет (см. детерминизм).
- `SUPERSEDED` ставится предыдущему `READY_FOR_ANALYSIS/REVIEW_REQUIRED` пакету при успешной сборке новой версии.
- Claim registry версионируется связкой (`package_version`, `draft_id`, `draft_version`): reverify/generation новой версии создаёт новый набор claims, старый не переписывается.

### 3.2 Audit trail

Писать в существующий `AuditRepository` (без текста документов/PII, только IDs/счётчики/статусы):
- `cap.built` — case_id, package_id, package_version, source_snapshot_hash, status, counts, duration_ms.
- `cap.shadow_compared` — package_id, draft_version, diff_summary (counts only), has_blocking_diffs.
- `claim_registry.built` — draft_id, version, claims_total/supported/unsupported/contradicted/unverifiable.
- `claim_registry.review_required` — reason codes/counts.

Связь с run metrics: расширить run-metrics payload полями `cap_package_version`, `cap_status`, `claim_registry_*` (additive).

### 3.3 JSON schema / валидация

Контракт фиксируется Pydantic-моделями (аналогично `draft_orchestrator.models`) + экспорт JSON Schema (`cap.schema.json`, versioned). Валидация:
- schema validation (типы, обязательные поля, enum).
- referential integrity: каждый `*_id` разрешается в индексе пакета/registry.
- provenance validation: span offsets/quote/version согласованы; `[char_start,char_end)` валиден.
- legal validation: `as_of_date`/edition period не противоречат; неизвестность => REVIEW_REQUIRED.
- claim validation: material claim без source/evidence/legal ref не может быть `SUPPORTED`.

### 3.4 Детерминированная сборка

Сборка `CAPBuilder.build(case_id, *, as_of_date, document_kind, template_name)`:
1. Читает registry-слои одним согласованным snapshot (IDs/versions/hashes).
2. Сортирует сущности по стабильному ключу (created/id/type).
3. Нормализует тексты только для matching-полей; исходную `quote` не переписывает.
4. Генерирует ID только для отсутствующих derived-объектов через детерминированный UUIDv5 от (`case_id`, `kind`, canonical source ids).
5. Не использует LLM/случайность/текущее время в содержательных полях (кроме `created_at`, который берётся из clock-инъекции).
6. Вычисляет `source_snapshot_hash`; при совпадении с последним пакетом возвращает existing (no-op).

## 4. Сравнение с текущим `EvidencePack`

| Аспект | Текущий `EvidencePack` | `CaseAnalysisPackage` (CAP) |
|---|---|---|
| Природа | In-memory dataclass (`agents/evidence_pack.py`), строится из `CaseDocument.text` | Версионированный канонический пакет, собирается из trace registry |
| Источник истины | Текст документов + regex-классификация | `CaseEvidenceSpan/DocumentSpan/Page/Manifest`, `CaseFact/AmountItem`, legal registry |
| Provenance | `source_document/page/chunk_anchor/citation` (грубое) | `evidence_id + document/manifest/page/span + char offsets + quote + text_hash + source_version` |
| ID | Нет стабильных ID фактов/позиций/споров | Стабильные UUID для всех сущностей и связей |
| Факты/события/позиции/споры/противоречия | Частично: `items/categories/amounts/dates/gaps` | Типизированные сущности + связи + статусы |
| Claim registry | Нет (есть эвристики в verification) | `DraftClaim` с support/verification статусами и source spans |
| Legal context | `law_context: list[str]` + ad-hoc RAG/материалы | `LegalSourceRef` с edition/as_of_date/provenance/applicability |
| Версионирование | Нет package version/hash; сохраняется как legacy `EvidenceItem` rows | `package_version`, `source_snapshot_hash`, `SUPERSEDED`, audit trail |
| Связь с генерацией | Прямой вход `generate_draft()` | Через адаптер `EvidencePackAdapter.from_cap(cap)`; direct CAP позже |
| Совместимость | Используется runtime сейчас | Shadow Mode, additive, не ломает legacy |

### Что переносится без потери
- Реквизиты дела (`case_number`, `court_name`, `category`, `filing_date`, `jurisdiction`).
- Категоризированные фрагменты (`claims/objections/evidence/protocol_findings/established_facts/legal_position/disputed_facts`) как view над `PartyPosition/Fact/EvidenceFragmentRef`.
- `amounts/dates/gaps/participants`.
- `documents` (имя->текст) для legacy-кода, но как производный cache из канонических документов.
- `law_context` текстовый блок (для обратной совместимости) + структурированный `legal_sources`.
- `trace_context` summary (уже есть) заменяется/дополняется `provenance_index`/`quality_metrics`.

### Что добавляется
- Стабильные ID и явные связи.
- Source spans с версией текста.
- Event/PartyPosition/Dispute/Contradiction модели.
- Claim Registry (§16).
- Package version/hash/status/quality metrics.
- Явные unresolved questions/missing information/candidate decisions.

### Как не ломать legacy
- `EvidencePack` остаётся входом для `draft_agent.generate_draft`, `verify_draft`, `draft_preflight`, `apply_law_context`.
- Ввести `EvidencePackAdapter` (новый код в будущей фазе): `CAP -> EvidencePack` с сохранением текущих полей.
- Текущий `build_evidence_pack()` остаётся рабочим; CAP builder не вызывается в default path.
- `save_pack()` продолжает писать legacy `EvidenceItem` и dual-write trace как сейчас.

## 5. Контракт Shadow Mode

### 5.1 Подача параллельно

- Feature flag: `CAP_SHADOW_ENABLED=false` (default). Дополнительно `CAP_SHADOW_PERSIST=false`, `CAP_CLAIM_REGISTRY_SHADOW=false`.
- Точка запуска: только после успешной загрузки trace/pack данных, в отдельном `try/except`; результат не передаётся в генератор/верификатор.
- Выполнение: in-process async task с тем же лимитом генерации не связано; отдельный timeout/budget (`CAP_SHADOW_TIMEOUT_MS`).
- Вход: `case_id`, `document_kind`, `template_name`, `as_of_date=pack.filing_date`, registry snapshot.

### 5.2 Comparison report

`CAPComparisonReport` (лог/артефакт, не влияет на статус):
- `case_id`, `draft_id?`, `package_id`, `source_snapshot_hash`.
- counts diff: docs/evidence/facts/amounts/dates/claims/positions/disputes/contradictions.
- coverage: % legacy evidence items mapped to evidence_ids; % amounts mapped to amount_items; % claims with source spans.
- mismatches: missing_in_cap / missing_in_legacy / value_conflicts (IDs/paths only, без текста документов).
- `blocking_for_rollout`: bool (только для отчёта rollout).

### 5.3 Failure isolation

- Любая ошибка CAP/shadow: warning + audit `cap.shadow_failed` + metric counter; основной `generate()` продолжается.
- Shadow не делает commit критичных runtime-данных до основного persist; при отдельной записи использует собственную транзакцию/сессию.
- Нельзя менять `pack`, `draft_result`, `report.status`, `Verification` payload основной ветки из shadow.
- Timeout/cancel shadow не отменяет generation.

## 6. Точка интеграции в `DraftService.generate()` без изменения результата

Текущий порядок (`draft_service.py`, упрощённо): build pack -> judge answers/hints -> commit -> apply law context -> save_pack (+trace dual-write) -> preflight -> load trace context -> enrich pack.law_context -> commit -> generate/verify -> audit/metrics best-effort -> persist.

Предлагаемая точка (shadow only, additive):
1. **После** `trace_context = await load_case_trace_context(...)` и enrichment `pack.law_context` (строки ~368-423), когда уже есть trace+pack snapshot.
2. **До** выбора claim/multi-agent/default ветки генерации (до строки ~424), но в изолированном блоке.
3. Вызов: `_run_cap_shadow(...)` / `cap_shadow.maybe_build(...)` под `if cfg.cap_shadow_enabled:` внутри `try/except`.
4. Результат shadow сохраняется только в shadow-хранилище/лог/metrics; в `_persist()` и в `report` не попадает.
5. Опционально после `_persist()` можно собрать claim-registry comparison по уже полученному `draft_result`/`report` (тоже shadow-only), но это не меняет сохранённый verification.

Псевдоконтракт (design):

```text
trace_context = load_case_trace_context(...)
enrich pack.law_context with trace summary
commit()
if cap_shadow_enabled:
    try: shadow_cap = build_cap_from_trace(pack, trace_context, settings)
         shadow_report = compare_cap_vs_pack(shadow_cap, pack)
         log/audit metrics only
    except: warn, continue
... existing generation/verification/persist unchanged ...
```

Это сохраняет текущий runtime path и результат: generation по-прежнему использует `EvidencePack`.

## 7. Инварианты

1. **ID resolution**: каждый `document_id/evidence_id/fact_id/event_id/position_id/dispute_id/legal_source_id/claim_id` в пакете разрешается в `provenance_index` или канонической таблице; dangling ID = ошибка сборки (`FAILED`/issue).
2. **Claim source**: каждый `DraftClaim` имеет >=1 валидную source-ссылку (`evidence_ids`/`source_spans`/`fact_ids`/`legal_source_ids` по типу) либо `support_status=UNVERIFIABLE` + `review_required=true` + reason.
3. **No invention**: builder не создаёт факты/события/нормы/цитаты без registry-источника; отсутствующее значение = `null`/gap.
4. **Provenance integrity**: `SOURCE_VERIFIED` span => валидные offsets и quote match по source version.
5. **Version integrity**: `source_snapshot_hash` соответствует входному snapshot; старые пакеты не мутируются.
6. **Isolation**: shadow CAP не влияет на `DraftResult`, `VerificationReport.status`, export gate, persisted draft/version.
7. **Legal edition safety**: legal claim/reference без подтверждённой редакции на `as_of_date` не помечается `SUPPORTED`.
8. **Determinism**: одинаковый snapshot + schema + builder version => одинаковый CAP (кроме audit timestamps).

## 8. Тесты (design, будущая реализация)

### 8.1 Schema / version
- `test_cap_schema_validates_minimal_package()` — валидный пакет проходит Pydantic/JSON Schema.
- `test_cap_schema_rejects_invalid_status_or_missing_required()` — enum/required.
- `test_cap_version_increments_on_source_change()` / `same_snapshot_noop()`.

### 8.2 ID resolution
- `test_cap_rejects_dangling_fact_evidence_id()`.
- `test_cap_rejects_claim_with_unknown_section_or_package()`.
- `test_cap_index_resolves_all_refs()`.

### 8.3 Claim registry
- `test_claim_supported_requires_source_span_or_fact_evidence()`.
- `test_claim_without_source_is_unverifiable()`.
- `test_legal_claim_requires_edition_or_review_required()`.
- `test_amount_claim_binds_to_amount_item_and_span()`.

### 8.4 Shadow no-change
- `test_generate_shadow_cap_does_not_change_draft_text_or_status()` (snapshot existing result with flag off/on).
- `test_generate_shadow_cap_failure_does_not_fail_generation()` (builder raises).
- `test_shadow_cap_not_persisted_in_verification_payload_by_default()`.
- `test_export_gate_behavior_unchanged_with_shadow_cap()`.

### 8.5 Determinism
- `test_cap_build_is_deterministic_for_same_snapshot()` (hash/IDs/content except created_at injected).

## 9. Открытые вопросы / риски

1. **Канонический document ID**: сейчас есть `CaseDocument` и `DocumentManifest` (+ `case_document_id`). Нужно зафиксировать первичный ID для CAP (рекомендация: `manifest_id` как ingestion identity, `document_id` как legacy/runtime identity, оба обязательны в mapping).
2. **Пробел evidence_span_ids у CaseFact/AmountItem**: dual-write пишет пустые IDs (`case_evidence_trace._fact_rows_from_registry`) — без этого CAP не сможет честно связать факт и span; нужно закрыть до claim-level integrity.
3. **Отсутствие Event/PartyPosition/Dispute/Contradiction таблиц**: Phase 1 может хранить только derived view в snapshot; полноценные registry требуют отдельных миграций.
4. **Source version/offset проверка**: текущие offsets частично чанковые; `SourceSpanResolver/EvidenceIntegrityValidator` отсутствуют. Риск ложного `SOURCE_VERIFIED`.
5. **Производительность/память на CPU-only 8 GB**: builder должен читать registry порциями и не грузить все тексты документов повторно.
6. **Совместимость claim-ветки и default-ветки**: verification сейчас разный (`verify_claim_draft` vs `verify_draft`); claim registry должен быть единым контрактом.
7. **Dual storage risk**: legacy `EvidenceItem` + trace spans + CAP snapshot могут разойтись; нужен один reconciliation job/метрика.
8. **Политика статусов**: маппинг `SUPPORTED/UNSUPPORTED/CONTRADICTED/UNVERIFIABLE` в `PASS/REVIEW_REQUIRED/BLOCKED` должен быть единым и fail-closed для material claims.
9. **PII/безопасность**: CAP/сравнение/аудит не должны логировать тексты документов и персональные данные; только IDs, hash, counts, reason codes.
10. **Rollout**: включать только shadow flag на dev, затем сравнение на эталонных делах; переключение на adapter-вход для generation — отдельное решение после benchmark/regression.
