# EVIDENCE_REGISTRY_SCHEMA — канонический слой Document / EvidenceFragment (Phase 1, D1)

Дата: 2026-12-05  
Статус: design-only (код/миграции/тесты не менялись)  
Область: provenance-контракт и каноническая схема реестра доказательств для CourtDraft AI.

## 0. Основание и границы

Источники:
- Аудит Phase 0: `docs/audit/MODULE_INVENTORY.md`, `SOURCE_INTEGRITY_AUDIT.md`, `DATA_FLOW_MAP.md`, `PHASE_0_REPORT.md`.
- Код: `backend/app/models/entities.py`, `backend/app/db/case_evidence.py`, `backend/app/services/case_evidence_ingestion.py`, `backend/app/services/case_evidence_trace.py`, `backend/app/validation/evidence.py`, `backend/app/extraction/*.py`, `backend/app/ingestion/chunking.py`, `backend/app/ingestion/pipeline.py`.
- ТЗ: `writing-block (19).md`, §3, §4.1, §16.

Согласованное решение (фиксируется):
- Канонический слой provenance/evidence trace — `DocumentManifest`, `DocumentPage`, `DocumentSpan`, `CaseEvidenceSpan`, `CaseFact`, `CaseAmountItem`.
- Legacy `EvidencePack` / `EvidenceItem` (dataclass/DB) / `CaseAnalysis` остаются адаптерами для текущего draft pipeline; **удаление не предлагается**.
- Новый код/поля проектируются аддитивно, с dual-read/dual-write адаптерами.

Ограничения проекта (обязательные):
- Только локальная обработка; материалы дела не покидают машину.
- Переносимость БД: только `Uuid`, `String`/`Text`, `Integer`, `Float`, `Boolean`, `Date`, `DateTime(timezone=True)`, `JSON`. Без `JSONB`, `SERIAL`/`BIGSERIAL`, native `Enum`.
- Совместимость с SQLite и PostgreSQL.
- Никаких выдуманных фактов/offsets/bbox. Если provenance не подтверждён — `REVIEW_REQUIRED`/`SOURCE_UNAVAILABLE`, а не «похожая цитата».

---

## 1. Каноническая схема (на базе существующих таблиц)

### 1.1 Роли сущностей (канон)

| Каноническая роль | Существующая таблица/модель | Роль в системе |
|---|---|---|
| Document (логическая карточка документа дела) | `CaseDocument` + `DocumentManifest` | `CaseDocument` — текст/метаданные для текущего draft/RAG/legacy; `DocumentManifest` — provenance-identity загрузки, версия обработки, blob ref, статус, дедуп. |
| Document page/versioned text unit | `DocumentPage` | Извлечённый текст страницы/логической страницы, hash, метод извлечения, OCR confidence, offsets в `metadata_json`. |
| Extracted span (низкоуровневый фрагмент) | `DocumentSpan` | Фрагмент из ingestion (обычно chunk/span страницы) с `quote`, `char_start/end`, `page_id`, `text_hash`, `extractor_version`. |
| **EvidenceFragment (канонический доказательный фрагмент)** | `CaseEvidenceSpan` | Единая точка ссылки для Fact/Amount/Claim/Verification. Содержит source ref, quote, offsets, page/manifest/document/span links, статус, confidence, metadata. |
| Fact | `CaseFact` | Нормализованный факт дела; должен ссылаться на `evidence_span_ids` (CaseEvidenceSpan IDs). |
| Amount item | `CaseAmountItem` | Денежная позиция с minor units; ссылается на `evidence_span_ids`. |
| Fact registry snapshot (legacy/read model) | `FactRegistry` | Снимок extraction payload/summary для UI/совместимости; не источник истины для provenance-графа. |

Принцип разделения:
- `DocumentSpan` — результат извлечения/чанкинга (технический provenance).
- `CaseEvidenceSpan` — доказательный фрагмент доменного уровня (EvidenceFragment по ТЗ). Все downstream-ссылки (Fact/Amount/будущий DraftClaim/Dispute) указывают на `CaseEvidenceSpan.id`.
- `EvidenceItem` (DB legacy) и `EvidencePack.EvidenceItem` (dataclass) — адаптеры, не канон.

### 1.2 Что уже есть (факт)

#### CaseDocument (`case_documents`)
Есть: `id`, `case_id`, `filename`, `document_type`, `mime_type`, `page_count`, `text`, `metadata_json`, `sha256`, timestamps.  
Сильные стороны: дедуп по SHA256 в рамках дела (legacy pipeline), текст для текущего draft/RAG.  
Ограничения: нет явных `text_version/parser_version/ocr_version/storage_path/status`; `metadata_json` неформализован.

#### DocumentManifest (`document_manifests`)
Есть: `case_id`, `original_filename`, `stored_filename`, `storage_path`, `media_type`, `source_hash`, `file_size`, `status`, `is_duplicate`, `document_version`, `metadata_json`, `case_document_id`, `page_count`, `extractor_version`, `ocr_version`, `embedding_model`, `error`.  
Сильные стороны: дедуп по `(case_id, source_hash)`, blob ref, версия обработки, связь с `CaseDocument`.  
Ограничения: `status` строка без контракта переходов; нет явного `text_hash/text_version_id/source_version`; `document_version` — целое без связи с hash текста.

#### DocumentPage (`document_pages`)
Есть: `manifest_id`, `case_document_id`, `page_number`, `page_label`, `text`, `text_hash`, `extraction_method`, `ocr_confidence`, `needs_review`, `metadata_json` (в ingestion кладутся `char_start/char_end/offsets_available/bbox_available/ocr_confidence/versions`).  
Сильные стороны: page-level provenance, OCR confidence, text hash.  
Ограничения: bbox не хранится отдельным полем/не извлекается; offsets в metadata не валидируются контрактом; нет `text_version`.

#### DocumentSpan (`document_spans`)
Есть: `manifest_id`, `case_document_id`, `page_id`, `chunk_index`, `page_number`, `page_label`, `char_start/end`, `bbox`, `quote`, `text_hash`, `extractor_version`, `metadata_json`.  
Сильные стороны: quote+offsets+page link+text_hash.  
Ограничения: bbox не заполняется; нет `verification_status/confidence/source_version/fragment_type`; не проверяется инвариант `source_text[start:end]==quote`.

#### CaseEvidenceSpan (`case_evidence_spans`) — канонический EvidenceFragment
Есть: ссылки `document_id/manifest_id/page_id/span_id/chunk_id`, `source_ref`, `page_number/page_label`, `char_start/end`, `quote`, `text_hash`, `extraction_method`, `confidence`, `status` (default `extracted`), `metadata_json`.  
Сильные стороны: уже используется как trace target; хранит IDs связей; dual-write из ingestion/evidence_pack.  
Ограничения: `status` не ограничен enum-контрактом; нет `source_version/document_version/hash_origin/normalization_version/quote_sha256/bbox`; нет обязательной валидации provenance; `source_ref` — строка имени/ссылки, не стабильный внешний ключ.

#### CaseFact / CaseAmountItem
Есть: `evidence_span_ids` (JSON list), `status`, `confidence`, `source/legacy_source/metadata_json`.  
Ограничения: extraction dual-write пишет `evidence_span_ids=[]`; нет обязательности ссылок по типу факта; нет `verification_status` по ТЗ-словарю; нет lineage/versioning.

### 1.3 Чего не хватает (gap к ТЗ §3.2–3.5)

| Область | Gap | Проектное решение (аддитивно) |
|---|---|---|
| Document identity/versioning | Нет единого канона Document; нет `text_version`, формализованного `parser_version` в `CaseDocument` | Канон Document = `DocumentManifest` (+ связь `case_document_id`). `CaseDocument` остаётся read/legacy projection. Добавить в manifest/version registry поля версии текста (см. 1.4). |
| Source version | `source_version` не формализован | Ввести `source_version` как детерминированную строку/структуру: `manifest_id + document_version + page_text_hash + extractor_version + normalization_version`. |
| Fragment type | Нет `fragment_type` | Добавить `fragment_type` (String) в `CaseEvidenceSpan` (или эквивалентный metadata-контракт на переходный период). |
| Verification status | Свободная строка `status` | Зафиксировать допустимые значения ТЗ + маппинг legacy; валидировать в сервисе/репозитории. |
| Offsets contract | Нет проверки `[start,end)` и соответствия quote | Ввести `SourceSpanResolver` + `EvidenceIntegrityValidator`; писать `resolution_status`/issues. |
| BBox/page anchors | `bbox` не заполняется, page anchor не нормализован | Добавить `bbox_json`/использовать `bbox` в `DocumentSpan`/`CaseEvidenceSpan`; ввести `PageAnchorResolver`. |
| OCR confidence | Есть только в `DocumentPage.ocr_confidence` | Протаскивать confidence в span metadata/поле `ocr_confidence` для evidence span. |
| Normalization | Нормализация есть в `validation/evidence.py`, но не привязана к версии | Ввести `normalization_version` и явный `match_mode` (`exact`/`normalized`/`absent`). |
| Immutable original | Blob хранится в FS, но контракт не зафиксирован | Зафиксировать: original immutable; новые extraction results создают новую version/manifest запись, не перезаписывают исходный blob. |

### 1.4 Целевая каноническая схема (логическая, совместимая с текущими таблицами)

Ниже — целевое состояние. Поля, помеченные **есть**, уже существуют; **добавить** — аддитивное расширение (миграция Phase 1+), без удаления старых.

#### A. DocumentManifest (канон Document identity/version)
Существующие: `id(Uuid)`, `case_id(Uuid)`, `original_filename`, `stored_filename`, `storage_path`, `media_type`, `source_hash(String64)`, `file_size(Integer)`, `status(String)`, `is_duplicate(Boolean)`, `document_version(Integer)`, `metadata_json(JSON)`, `case_document_id(Uuid?)`, `page_count(Integer?)`, `extractor_version`, `ocr_version`, `embedding_model`, `error`, timestamps.

Добавить (design):
- `parser_version` String(80), default "".
- `text_version` String(64/80), default "" — hash/идентификатор версии извлечённого текста документа.
- `original_storage_immutable` Boolean, default true (контракт; фактически true).
- `source_status` String(30), default "registered" (отдельно от processing status, опционально) **или** формализовать `status`.
- `normalized_at` DateTime TZ nullable.
- `content_fingerprint` String(64), default "" (например hash нормализованного полного текста; не заменяет `source_hash` оригинала).

Индексы (уточнить при миграции): `(case_id, source_hash)` уже используется логически; `(case_id, case_document_id)`; `(case_id, status)`.

#### B. DocumentPage (versioned page text)
Существующие: `manifest_id`, `case_document_id`, `page_number`, `page_label`, `text`, `text_hash`, `extraction_method`, `ocr_confidence`, `needs_review`, `metadata_json`.

Добавить (design):
- `text_version` String(64/80), default "".
- `source_text_hash` String(64), default "" (если отличается от normalized/hash policy).
- `bbox_available` Boolean, default false.
- `char_start` Integer nullable, `char_end` Integer nullable (дублировать из metadata в колонки для индекса/валидации; metadata оставить для совместимости).
- `parser_version` String(80), default "".

#### C. DocumentSpan (extracted low-level span)
Существующие: `manifest_id`, `case_document_id`, `page_id`, `chunk_index`, `page_number`, `page_label`, `char_start/end`, `bbox(JSON)`, `quote`, `text_hash`, `extractor_version`, `metadata_json`.

Добавить (design):
- `span_kind` String(40), default "chunk" (`chunk|sentence|paragraph|table_row|manual|ocr_block`).
- `source_version` String(120), default "".
- `normalization_version` String(40), default "norm_v1".
- `resolution_status` String(30), default "extracted" (технический статус привязки).
- `confidence` Float nullable.
- `ocr_confidence` Float nullable.

#### D. CaseEvidenceSpan (канонический EvidenceFragment)
Существующие поля сохраняются.

Добавить (design, минимально достаточный набор):
- `fragment_type` String(40), default "text_span".
- `source_version` String(120), default "".
- `document_version` Integer nullable.
- `quote_sha256` String(64), default "".
- `normalized_quote` Text, default "" (или JSON/metadata на переходный период).
- `normalization_version` String(40), default "norm_v1".
- `bbox` JSON nullable (или `bbox_json`).
- `ocr_confidence` Float nullable.
- `verification_status` String(30), default "extracted" (новое каноническое имя; `status` оставить как legacy alias до миграции кода).
- `verified_at` DateTime TZ nullable.
- `verified_by` String(100), default "" (`system:source_validator` / `user:<id>`).
- `resolution_error` Text, default "".
- `integrity_hash` String(64), default "" (hash канонического provenance payload).

Правило совместимости: до миграции кода читать/писать `status`; целевое имя — `verification_status`. В переходном периоде допускается зеркалирование (`status` == `verification_status`).

#### E. CaseFact (факт с evidence links)
Существующие: `evidence_span_ids(JSON)`, `status`, `confidence`, `source`, `legacy_source`, `metadata_json`.

Добавить (design): `verification_status` String(30), `fact_version` Integer default 1, `superseded_by` Uuid nullable, `event_id` Uuid nullable, `dispute_id` Uuid nullable (или link-table позже), `source_claim_text` Text default "".

#### F. CaseAmountItem
Добавить (design): `verification_status` String(30), `calculation_basis` JSON default dict, `source_fact_id` Uuid nullable.

### 1.5 Нормализация хранения (portable)

- Все ID — `Uuid` (в SQLite хранится как CHAR(32) SQLAlchemy Uuid).
- Списки ID (`evidence_span_ids`, `party_position_ids` в будущих сущностях) — `JSON` массив строк UUID.
- Статусы/типы — `String` + валидация в коде/схемах (не native Enum).
- Денежные значения — `Integer` minor units + `String(3)` currency.
- Даты/время — `Date` / `DateTime(timezone=True)`.
- Большие тексты — `Text`.
- Никаких PostgreSQL-only операторов в репозиториях для JSON-фильтрации (уже соблюдается в `CaseEvidenceSpanRepository.replace_for_case`).

---

## 2. Контракт provenance

### 2.1 Канонический инвариант (source-of-truth)

Для EvidenceFragment (`CaseEvidenceSpan`) со статусом `SOURCE_VERIFIED`/`HUMAN_VERIFIED`:

1. `quote` не пустой после trim.
2. `manifest_id`, `page_number` (или `page_id`) и offsets присутствуют.
3. Диапазон — полуоткрытый `[char_start, char_end)`.
4. `0 <= char_start < char_end <= len(source_text_version)`.
5. `source_text_version[char_start:char_end] == quote` **в той же версии текста**, к которой относятся offsets.
6. `text_hash`/`quote_sha256` соответствует `quote` и версии источника.
7. `source_version` разрешается в конкретный `DocumentManifest + page/text version`.

Если используется нормализованный текст для поиска/сопоставления:
- `match_mode = "normalized"` допускается только как промежуточный результат проверки;
- финальный `SOURCE_VERIFIED` возможен только после точной привязки к versioned source span (exact match) или после явной human verification с сохранением evidence о расхождении OCR/нормализации.
- Нормализованное совпадение **не** эквивалентно точному совпадению оригинала (ТЗ §3.4).

### 2.2 Версия source text

`source_text_version` определяется как:
- `manifest_id` + `document_version` + `page_id/page_number` + `page.text_hash` + `extractor_version` + `normalization_version`.

Рекомендованный формат `source_version` (строка, детерминированная):
`docv{document_version}:manifest:{manifest_id}:page:{page_number}:texthash:{page_text_hash}:norm:{normalization_version}`.

Правила:
- offsets валидны только внутри указанной версии.
- при переизвлечении/OCR/новом parser создаётся новая версия (новый manifest version или новый manifest), старые spans не переписываются «молча».
- оригинальный blob (`storage_path`, `source_hash`) immutable.

### 2.3 Нормализация

Базовая функция нормализации уже есть: `app.validation.evidence.normalize()` (lower, `ё->е`, унификация кавычек/тире, схлопывание пробелов).

Контракт:
- `normalization_version = "norm_v1"` фиксирует текущий алгоритм.
- Любое изменение алгоритма = новая версия (`norm_v2`) + миграционная переоценка/перепроверка.
- Нормализация применяется к копии текста для поиска; исходный `quote` и source span не мутируются.
- Для проверок хранить: `raw_quote`, `normalized_quote` (опционально), `match_mode`, `normalization_version`.

### 2.4 Offset policy

- Единица: Python/Unicode codepoint index в versioned `source_text` (текущее поведение Python slicing). Для MVP это фиксируется как контракт реализации.
- Диапазон: `[char_start, char_end)` (полуоткрытый), единый по проекту.
- Пустой диапазон запрещён.
- `char_end` не может превышать длину versioned source text.
- Если offsets неизвестны/ненадёжны (OCR без координат, PDF text extraction ambiguity) — offsets = `NULL`, статус не повышать выше `EXTRACTED`/`REVIEW_REQUIRED`; **не генерировать фиктивные offsets**.

### 2.5 Page/paragraph anchors

- `page_number` — номер страницы в версии извлечения (1-based, как в ingestion).
- `page_label` — оригинальная метка страницы (если есть).
- `page_id` — ссылка на `DocumentPage` (предпочтительно).
- `paragraph`/block anchor — хранить в metadata/span lineage; для chunk-derived spans использовать `chunk_id`/`chunk_index`.
- Для PDF с координатами: `bbox` в JSON (`{x1,y1,x2,y2,page_width,page_height,units}`) — опционально, но без выдумывания.

### 2.6 Provenance payload (минимум для EvidenceFragment)

```json
{
  "case_id": "uuid",
  "document_id": "uuid|null",
  "manifest_id": "uuid",
  "page_id": "uuid|null",
  "span_id": "uuid|null",
  "chunk_id": "uuid|null",
  "source_ref": "filename/original ref",
  "page_number": 1,
  "page_label": "1",
  "char_start": 120,
  "char_end": 180,
  "quote": "буквальная цитата",
  "quote_sha256": "...",
  "text_hash": "...",
  "source_version": "docv1:manifest:...:page:1:texthash:...:norm:norm_v1",
  "normalization_version": "norm_v1",
  "extraction_method": "native|ocr|rule|llm|evidence_pack.sentence",
  "extractor_version": "extract.v1+chunk.v1",
  "ocr_confidence": 0.98,
  "verification_status": "extracted|source_verified|...",
  "match_mode": "exact|normalized|absent|unresolved"
}
```

---

## 3. Ответственность компонентов (design)

### 3.1 DocumentVersionRegistry

Назначение: единый источник правды о версии документа/текста/страниц.

Входы:
- `case_id`, `manifest_id` / `document_id` / `source_hash`.
- Результат extraction (`ExtractedDocument`, page texts, offsets, OCR meta).
- Версии обработчиков (`extractor_version`, `ocr_version`, `parser_version`, embedding model).

Выходы:
- `DocumentManifest` (создан/найден/обновлён).
- Версионный контекст: `document_version`, `text_version`, `source_version` для страниц/спанов.
- Решение дедупликации (`duplicate`, `existing_manifest_id`).

Инварианты:
- Оригинал immutable: одинаковый `source_hash` в пределах дела не создаёт новый blob.
- Новый текст/парсер/OCR => новая версия текста (новый `text_version`; при существенном изменении — новый manifest version/manifest по политике).
- Нельзя переиспользовать offsets от другой версии текста.

Интерфейс (логический):
- `register_upload(...) -> RegisteredManifest`
- `resolve_source_version(manifest_id, page_number) -> SourceVersionInfo`
- `get_page_text(version_ref) -> VersionedText`

### 3.2 PageAnchorResolver

Назначение: сопоставить фрагмент с конкретной страницей/якорем страницы.

Входы:
- `manifest_id`, `page_number/page_label`, page offsets (`DocumentPage.char_start/end` или metadata), page text.
- Опционально bbox/paragraph anchor.

Выходы:
- `page_id`, нормализованный `page_number/page_label`, page-local/global offsets, `anchor_resolution` (`exact|derived|unresolved`).

Инварианты:
- Не угадывает страницу при неоднозначности; возвращает `unresolved` + reason.
- Если page offsets недоступны, global offsets не помечаются exact.
- `page_id` должен принадлежать тому же `manifest_id`.

Интерфейс (логический):
- `resolve_page(manifest_id, hint) -> PageAnchor`
- `to_global_offset(page_anchor, local_offset) -> int | None`
- `to_local_offset(page_anchor, global_offset) -> int | None`

### 3.3 SourceSpanResolver

Назначение: вычислить/проверить span в versioned source text.

Входы:
- `quote`, hint offsets (`char_start/end`), `page_anchor`, versioned page/document text.
- `normalization_version`, режимы поиска (`exact`, затем `normalized` как диагностический).

Выходы:
- `ResolvedSpan`: `char_start`, `char_end`, `match_mode`, `resolved_text`, `confidence`, `status_candidate`, `errors`.

Инварианты:
- Возвращает только spans в пределах versioned source text.
- `exact` подтверждается только равенством `source_text[start:end] == quote`.
- `normalized` никогда не подменяет `exact`; помечается как `needs_review`/diagnostic.
- При нескольких совпадениях без однозначного anchor — `ambiguous` (не auto-verify).

Интерфейс (логический):
- `resolve(quote, source_text, hint_offset=None, anchor=None) -> ResolvedSpan`
- `normalize(text, version) -> str`

### 3.4 EvidenceIntegrityValidator

Назначение: финальная проверка provenance перед повышением статуса EvidenceFragment.

Входы:
- `CaseEvidenceSpan`/DTO, versioned source text (через `DocumentVersionRegistry` + `PageAnchorResolver`).
- Политика допустимых статусов и режимов.

Выходы:
- `IntegrityResult`: `ok`, `status`, `match_mode`, `issues[]`, `normalized_match`, `exact_match`, `source_version`.

Инварианты:
- Не повышает статус до `SOURCE_VERIFIED`, если инвариант §2.1 не выполнен.
- Отсутствие source text/version => `SOURCE_UNAVAILABLE` или `REVIEW_REQUIRED` (по причине), но не `VERIFIED`.
- Логирует/возвращает причины (`quote_absent`, `offset_out_of_range`, `version_mismatch`, `ambiguous_match`, `ocr_low_confidence`).

Интерфейс (логический):
- `validate_span(span, source_context) -> IntegrityResult`
- `validate_case_spans(case_id, source="...") -> EvidenceIntegrityReport`

### 3.5 Ответственность существующих сервисов (уточнение)

- `CaseEvidenceIngestionService`: сохраняет manifest/pages/spans и технические offsets; **не** присваивает юридическую достоверность. Может выставлять только technical/extracted statuses.
- `case_evidence_trace.py`: dual-write/адаптеры между legacy и каноническим trace; не должен терять provenance и не должен «придумывать» evidence IDs.
- `validation/evidence.py`: фактический прототип проверок quote/contradictions; в Phase 1+ его логика оборачивается в `SourceSpanResolver`/`EvidenceIntegrityValidator` без изменения семантики.

---

## 4. Статусы EvidenceFragment и переходы

### 4.1 Статусы (строковый контракт, не native Enum)

Канонические значения (`CaseEvidenceSpan.verification_status` / временно `status`):

| Статус | Значение | Семантика |
|---|---|---|
| `EXTRACTED` | фрагмент извлечён | Есть quote/ссылка, но provenance не подтверждён полностью. |
| `SOURCE_VERIFIED` | источник подтверждён системой | `source_text[start:end]==quote` в versioned source, страница/версия разрешены. |
| `HUMAN_VERIFIED` | подтверждено человеком | Человек подтвердил привязку/читаемость/контекст фрагмента. |
| `REJECTED` | отклонён | Фрагмент ошибочный/нерелевантный/невалидный; не использовать как подтверждение. |
| `REVIEW_REQUIRED` | требуется проверка | Неоднозначность, normalized-only match, низкий OCR confidence, конфликт версий, неполные offsets. |
| `SOURCE_UNAVAILABLE` | источник недоступен | Нет исходника/страницы/версии текста для проверки. |

Legacy/технические статусы (только маппинг, не канон):
- `conflicted` (сейчас используется в amount reconciliation для amount items/facts) — не статус EvidenceFragment; для evidence маппить в `REVIEW_REQUIRED` с reason=`conflict`.
- Любой неизвестный статус -> `REVIEW_REQUIRED` + audit log (fail-closed).

### 4.2 Переходы

Допустимые переходы:

```text
EXTRACTED -> SOURCE_VERIFIED        (auto, integrity validator: exact ok)
EXTRACTED -> REVIEW_REQUIRED        (auto, ambiguous/normalized-only/low OCR/missing offsets)
EXTRACTED -> SOURCE_UNAVAILABLE     (auto, source/version missing)
EXTRACTED -> REJECTED               (human)

SOURCE_VERIFIED -> HUMAN_VERIFIED   (human)
SOURCE_VERIFIED -> REVIEW_REQUIRED  (auto/human, version drift or revalidation failed)
SOURCE_VERIFIED -> REJECTED         (human)

HUMAN_VERIFIED -> REVIEW_REQUIRED   (new source version / revalidation conflict)
HUMAN_VERIFIED -> REJECTED          (human)

REVIEW_REQUIRED -> SOURCE_VERIFIED  (auto after fix + exact revalidation)
REVIEW_REQUIRED -> HUMAN_VERIFIED   (human confirms with note)
REVIEW_REQUIRED -> REJECTED         (human)
REVIEW_REQUIRED -> SOURCE_UNAVAILABLE (source lost)

SOURCE_UNAVAILABLE -> EXTRACTED     (source restored but not validated)
SOURCE_UNAVAILABLE -> REVIEW_REQUIRED (source restored partially)

REJECTED -> REVIEW_REQUIRED         (human reopen only, with reason)
```

Запрещённые переходы (fail-closed):
- `EXTRACTED`/`REVIEW_REQUIRED`/`SOURCE_UNAVAILABLE` -> `HUMAN_VERIFIED` без audit trail.
- Любой статус -> `SOURCE_VERIFIED` без exact provenance check.
- Автоматический переход в `HUMAN_VERIFIED`.

### 4.3 Политика использования в downstream

- Fact/Amount/Claim может ссылаться на любой EvidenceFragment, но расчёт «подтверждено» учитывает только `SOURCE_VERIFIED`/`HUMAN_VERIFIED`.
- `EXTRACTED` и `REVIEW_REQUIRED` — допустимы как trace, но требуют флага `needs_review`/блокировки в claim verification.
- `REJECTED` и `SOURCE_UNAVAILABLE` не могут быть единственным основанием для supported factual assertion.

---

## 5. Связь EvidenceFragment ↔ Fact / Claim / Dispute

### 5.1 Общие правила

- Связь хранится через ID, не через копипасту текста.
- Текст/quote копируется в EvidenceFragment для проверки и отображения, но источник истины provenance — versioned source.
- Любая ссылка на evidence должна быть разрешима внутри того же `case_id`.

### 5.2 Fact ↔ EvidenceFragment

Текущее поле: `CaseFact.evidence_span_ids` (JSON list UUID строк).

Обязательность (целевой контракт):
- `fact_type` из документов/материалов дела (`fact`, `date:*`, amount-derived fact, procedural fact) => минимум 1 evidence_span_id **или** статус `unsupported/needs_review` с причиной.
- Производные факты reconciliation (`amount_conflict`, `amount_duplicate`, `amount_reconciliation`) могут иметь `evidence_span_ids=[]`, но обязаны иметь `metadata_json.source_items[]`/`item_ids` и `source="amount_reconciliation"`.
- LLM-extracted fact без evidence links не может быть `verified`/`source_verified`.

Хранение:
- `evidence_span_ids: [uuid, ...]` (JSON) — текущий MVP-механизм.
- `legacy_source` сохранять для обратной совместимости.
- Опционально Phase 2+: link-table `case_fact_evidence_links` (Uuid PK, fact_id, evidence_span_id, role, created_at) для строгих FK/индексов; пока не обязательно.

### 5.3 Amount ↔ EvidenceFragment

`CaseAmountItem.evidence_span_ids` обязательно для сумм, извлечённых из текста/таблицы.  
Для расчётных/агрегированных сумм — ссылки на исходные amount items/facts в metadata + опционально evidence spans, из которых взяты компоненты.

### 5.4 Claim (будущий DraftClaim, §16) ↔ Evidence/Fact/Legal

Текущего `DraftClaim` в БД нет (зафиксировано аудитом). Проектный контракт:

```text
DraftClaim (future)
  - claim_id (Uuid)
  - draft_id/version/section_id
  - claim_type (FACTUAL_ASSERTION/PARTY_POSITION/LEGAL_REFERENCE/...)
  - fact_ids (JSON list Uuid)
  - evidence_span_ids (JSON list Uuid)   # ссылки на CaseEvidenceSpan
  - legal_reference_ids (JSON list Uuid/str)
  - source_status / verification_status / review_required
```

Правила:
- `FACTUAL_ASSERTION` => >=1 `fact_id` или >=1 `evidence_span_id`; иначе `UNSUPPORTED`.
- `PARTY_POSITION` => ссылка на позицию/источник высказывания (evidence span) + `party_role`.
- `LEGAL_REFERENCE` => ссылка на versioned legal source (`legal_editions`/resolver result), не только текст цитаты.
- `ANALYTICAL_CONCLUSION` => ссылки на поддерживающие facts/claims + отдельный статус review.

### 5.5 Dispute / Contradiction (будущие) ↔ Evidence/Fact

Текущего Dispute нет; Contradiction есть только как Pydantic/JSON.

Проектный минимум:
- `Dispute` хранит `claimant_position_ids`, `respondent_position_ids`, `fact_ids`, `evidence_span_ids`, `status`.
- `Contradiction` хранит `fact_id_a/b`, `evidence_span_id_a/b` (или списки), `relation_type`, `detection_method`, `confidence`, `explanation`, `review_required`.
- EvidenceFragment не «становится» противоречием; он остаётся источником. Противоречие — отдельная сущность/запись.

---

## 6. Маппинг legacy ↔ canonical trace (без дублирования)

### 6.1 EvidencePack / evidence_pack.EvidenceItem (in-memory) -> CaseEvidenceSpan

| Legacy (EvidencePack item) | Canonical (CaseEvidenceSpan) | Примечание |
|---|---|---|
| `source_document` | `source_ref` + link `document_id` (через filename->CaseDocument map) | Уже реализовано частично в `dual_write_evidence_pack`. |
| `page` | `page_number` | Уже реализовано. |
| `chunk_anchor` | `metadata_json.chunk_anchor` (+ будущая привязка `chunk_id`) | Нужен явный resolver anchor->chunk_id. |
| `text` | `quote` | Текст может быть длинным excerpt; canonical quote должен быть проверяемым span. |
| `category/source_type/amounts/order/citation` | `metadata_json.*` | Сохранять для адаптера/UI. |
| (нет) | `span_id/page_id/manifest_id/char_start/end` | Заполнять через `SourceSpanResolver`/link to ingestion spans; не выдумывать offsets. |

Правило: EvidencePack остаётся read-model для draft агента. При включённом trace пишем canonical spans, но не удаляем EvidencePack builder.

### 6.2 DB EvidenceItem (`evidence_items`) -> CaseEvidenceSpan

| DB EvidenceItem | CaseEvidenceSpan | Правило |
|---|---|---|
| `category` | `metadata_json.legacy_category` / future `fragment_type` mapping | Не терять категорию. |
| `content` | `quote` (если это цитата/фрагмент) или `metadata_json.legacy_content` | Если content не буквальная цитата — не ставить `SOURCE_VERIFIED`. |
| `source` JSON | `source_ref`, `page_number`, links IDs, `metadata_json.legacy_source` | Разобрать безопасно, неизвестное оставить в metadata. |
| `confidence` | `confidence` | Прямой перенос. |
| `requires_review` | `verification_status` (`REVIEW_REQUIRED`/`EXTRACTED`) | `requires_review=true` => не выше `REVIEW_REQUIRED` без проверки. |

Стратегия: dual-write/adapter на чтение. `EvidenceRepository` остаётся для legacy API (`/api/cases/{id}/evidence`) до миграции клиента.

### 6.3 FactRegistry / extraction.schemas -> CaseFact / CaseAmountItem

| Extraction/Registry | Canonical | Gap/правило |
|---|---|---|
| `CaseFact.fact_id` (string) | `CaseFact.metadata_json.legacy_fact_id` | Не использовать как PK БД. |
| `CaseFact.source.quote` | evidence span quote/link | Нужен resolver quote->CaseEvidenceSpan.id. |
| `CaseFact.status` (`extracted/source_matched/verified/conflicted/unsupported/needs_review`) | `CaseFact.verification_status`/`status` | Нормализовать маппинг; `source_matched` != юридически подтверждено. |
| `FactRegistry.payload` | legacy snapshot | Сохранять; canonical facts живут в `case_facts`. |
| `CaseAmount.value` Decimal | `CaseAmountItem.value_minor_units` | Уже реализовано (`*_100`, ROUND_HALF_UP). |

### 6.4 CaseAnalysis (JSON) -> UCR/Claim layer

`CaseAnalysis` остаётся legacy snapshot для текущего UI/flow. Новые сущности (DraftClaim/Dispute/UCR package) не пишут в `CaseAnalysis` как источник истины; при необходимости формируется projection.

### 6.5 Политика недублирования

- Один и тот же source span не дублировать в `CaseEvidenceSpan` при одинаковом `case_id + manifest_id + span_id` или (`source_hash/text_hash + page + char_start/end + quote_sha256`).
- Для evidence_pack dual-write использовать `replace_for_case_source(case, "evidence_pack")` (уже есть).
- Для ingestion spans использовать `replace_for_case_source(case, "ingestion_span")` (уже есть).
- Для будущих адаптеров — явный `source` marker в `metadata_json.source`.

---

## 7. Тесты, которые должны доказать инварианты

Тесты ниже — design-список для реализации в Phase 1/2 (unit/integration). Имена ориентировочные.

### 7.1 Unit: provenance/normalization/resolution

1. `test_source_span_resolver_exact_match_ok`
   - `source_text[start:end] == quote` => `match_mode=exact`, status candidate `SOURCE_VERIFIED`.
2. `test_source_span_resolver_offset_out_of_range`
   - отрицательный/выходящий за длину диапазон => fail, no verify.
3. `test_source_span_resolver_normalized_match_not_exact`
   - совпадение только после `normalize()` => `match_mode=normalized`, `REVIEW_REQUIRED`, не `SOURCE_VERIFIED`.
4. `test_source_span_resolver_ambiguous_multiple_matches`
   - две одинаковые цитаты без anchor => `ambiguous`, `REVIEW_REQUIRED`.
5. `test_normalization_version_stability`
   - фикстура `norm_v1` даёт стабильный результат для кавычек/тире/ё/пробелов.
6. `test_page_anchor_resolver_maps_page_and_offsets`
   - page_number/label/offsets маппятся на `DocumentPage`.
7. `test_page_anchor_resolver_rejects_foreign_manifest`
   - `page_id` другого manifest не принимается.

### 7.2 Unit: integrity validator

8. `test_evidence_integrity_validator_verifies_exact_span`
   - полный валидный контекст => `SOURCE_VERIFIED`.
9. `test_evidence_integrity_validator_missing_source_text`
   - нет versioned text => `SOURCE_UNAVAILABLE`.
10. `test_evidence_integrity_validator_version_mismatch`
    - offsets от другой версии => `REVIEW_REQUIRED`/reject verify.
11. `test_evidence_integrity_validator_rejects_fabricated_offsets`
    - offsets есть, но quote не совпадает => no verify.
12. `test_evidence_integrity_validator_ocr_low_confidence_policy`
    - низкий OCR confidence => `REVIEW_REQUIRED` (policy threshold).

### 7.3 Integration: ingestion/trace/linking

13. `test_ingestion_persists_pages_and_spans_with_offsets`
    - manifest/pages/spans создаются; offsets/metadata консистентны.
14. `test_ingestion_span_dual_write_creates_case_evidence_spans`
    - `ingestion_span` rows имеют `manifest_id/span_id/page_id/quote/text_hash`.
15. `test_evidence_pack_dual_write_links_to_ingestion_span`
    - при совпадении документа/quote/order проставляются `span_id/page_id/manifest_id`.
16. `test_fact_registry_dual_write_links_evidence_span_ids`
    - extraction fact с source quote получает `evidence_span_ids` (после реализации resolver).
17. `test_amount_item_links_to_evidence_spans`
    - amount items из extraction/evidence pack имеют trace links.
18. `test_reindex_or_reextract_does_not_mutate_original_blob`
    - `source_hash` и storage blob неизменны; версия/manifest обновляется по правилам.

### 7.4 Regression/contract

19. `test_case_evidence_repo_replace_for_case_source_is_portable`
    - source-filter работает на SQLite и Postgres-совместимом пути (без JSON SQL operators).
20. `test_status_values_are_valid_strings`
    - только допустимые статусы; неизвестный -> fail-closed.
21. `test_legacy_evidence_api_still_reads_legacy_items`
    - адаптер не ломает `/api/cases/{id}/evidence`.
22. `test_claim_verification_blocks_unresolved_factual_assertion` (Phase 7)
    - factual assertion без source span/fact link => REVIEW_REQUIRED/UNSUPPORTED.

### 7.5 Минимальный набор для Phase 1 gate

Обязательный минимум перед включением канонического provenance enforcement:
- 1,2,3,4,8,9,10,11,13,14,15,20.

---

## 8. Открытые вопросы и риски

### Открытые вопросы

1. **Канонический ID для EvidenceFragment:** оставить `CaseEvidenceSpan.id` как `evidence_id` или ввести явный `evidence_fragment_id`/alias? (рекомендация: alias в API/домене, PK не менять).
2. **Где хранить нормализованный quote:** колонка `normalized_quote` vs `metadata_json`. Колонка удобнее для отладки/валидации, но потребует миграции.
3. **Политика versioning при переизвлечении:** новый `DocumentManifest` или increment `document_version` в существующем manifest? Нужна неизменяемость исторических spans.
4. **Единица offsets для PDF/OCR:** codepoint offsets по извлечённому тексту стабильны, но не равны PDF glyph coordinates; как хранить оба.
5. **Когда повышать `SOURCE_VERIFIED`:** автоматически только на exact text match или разрешать manual override при OCR артефактах.
6. **Dual-write факт->span линковка:** где резолвить цитату extraction в span (в `fact_service`, в trace service, или отдельном resolver job)?
7. **Legacy EvidenceItem API:** оставить как есть до Phase 7 или постепенно отдавать projection из `CaseEvidenceSpan`.
8. **Связь DraftClaim с текущим verification engine:** расширение `verify_draft()` (ТЗ §16.4) без второго движка — нужен контракт входных claim-объектов.

### Риски

| Риск | Уровень | Проявление | Митигация |
|---|---|---|---|
| Двойная модель Document (`CaseDocument` + `DocumentManifest`) | высокий | Расхождение hash/version/links | Явный канон: Manifest=identity/version, CaseDocument=projection; sync tests. |
| Ложная верификация по normalized match | высокий | «Похоже» пройдет как подтверждено | `normalized` != `SOURCE_VERIFIED`; exact-only для auto verify. |
| Потеря линковки fact->evidence | высокий | Факты есть, но не доказуемы | Обязательный resolver + тесты на непустые `evidence_span_ids`. |
| Переизвлечение ломает offsets | высокий | Старые spans указывают не туда | `source_version` + immutable versioned text refs. |
| Дублирование legacy/canonical данных | средний | Два источника истины расходятся | source markers, idempotent replace, dual-read adapters, no delete legacy. |
| Ограничения SQLite | средний | JSON filtering/конкурентность/ALTER TABLE | ORM-фильтрация, batch migrations, file-based tests. |
| OCR/сканы без bbox/точных offsets | средний | Нельзя честно подтвердить spans | `REVIEW_REQUIRED`/`SOURCE_UNAVAILABLE`, OCR confidence, human review. |
| Производительность bulk ingestion | средний | Дорогая валидация spans | Батчи, ленивые проверки, строгая проверка на статус-повышении. |

### Решение по умолчанию (если не принято иное)

- Канон EvidenceFragment = `CaseEvidenceSpan`.
- `CaseEvidenceSpan.status` трактовать как verification status до переименования.
- Auto-verify только exact match по versioned text.
- Любая неоднозначность = `REVIEW_REQUIRED` (fail-closed). 

## Краткое резюме (для handoff)

- Канонический provenance-слой уже частично существует (`DocumentManifest/Page/Span`, `CaseEvidenceSpan`, `CaseFact/AmountItem`); главный gap — формальный контракт проверки и линковка фактов на evidence IDs.
- `CaseEvidenceSpan` следует трактовать как канонический EvidenceFragment; `DocumentSpan` — технический extraction span; legacy `EvidencePack/EvidenceItem/CaseAnalysis` — адаптеры.
- Критичные доработки дизайна: versioned source text, строгий `[start,end)` + exact quote invariant, статусная машина EvidenceFragment, resolver/validator компоненты, и обязательная привязка Fact/Claim к evidence/legal source.
- Все расширения должны быть аддитивными и переносимыми (SQLite/Postgres, без JSONB/SERIAL/native Enum).