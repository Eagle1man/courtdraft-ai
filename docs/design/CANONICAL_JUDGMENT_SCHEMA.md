# Canonical Judgment Schema (Phase 9, design-only)

Статус: проект (design-only). Код/миграции/тесты не менялись.
Дата: 2026-12-05.

Основание: ТЗ (writing-block (19).md), разделы 9 (Canonical Judgment Schema), 10 (Local Retrieval), 18 (Database/Storage), 20 (Benchmark/Evaluation); фактический код `backend/app/models/entities.py`, `backend/app/services/legal_corpus.py`, `legal_snapshot.py`, `court_practice.py`, `backend/app/corpus/*`; аудиты `docs/audit/DATA_FLOW_MAP.md`, `docs/audit/MODULE_INVENTORY.md`; дизайн `docs/design/CASE_INTELLIGENCE_DATA_MODEL.md`.

## 0. Цель и границы

Цель — нормализовать судебные акты (решения/определения/постановления/приказы) в единую каноническую структуру, пригодную для:
- локального корпуса судебной практики (`LEGAL KNOWLEDGE CORPUS`, не материалы текущего дела);
- доказательного retrieval с provenance (акт/страница/абзац/символьный span/цитата);
- анализа правовой аргументации (только как практика/контекст, не как факт текущего дела);
- benchmark по извлечению структуры и retrieval (ТЗ §20).

Границы (жёсткие):
- Система не придумывает факты, нормы, редакции, выводы суда. Отсутствующее поле = `null`/пусто + `extraction_status`/`review_required`.
- Судебный акт из корпуса практики **не является доказательством обстоятельств текущего дела** (ТЗ §9.3–9.4). Он может использоваться только как источник правовой аргументации/подхода с явной пометкой provenance.
- Никакого внешнего API/облака. Источники — локальные файлы/снимки/БД. Сетевой fetcher `app/corpus/official.py` остаётся offline-инструментом под явным контролем, не runtime-путь.
- PII в практике/демо не хранить в открытом виде; обезличивание обязательно для демо/обучающих наборов (но regex — не гарантия полноты).
- Не менять существующий основной pipeline; новый слой подключается через отдельный ingestion/index/retrieval adapter и feature-flag (default off).

## 1. Canonical Judgment Schema

Каноническая единица — `Judgment` (нормализованный судебный акт) + `JudgmentSection`/`JudgmentSourceSpan` (фрагменты и provenance). Схема логическая; физическое хранение — таблицы/JSON-артефакты (см. §4).

### 1.1 Верхний уровень (`Judgment`)

| Блок/поле | Тип (логический) | Обяз. | Описание / правило |
|---|---|---:|---|
| `judgment_id` | UUID | да | Внутренний стабильный ID записи. |
| `source_document_id` | UUID/null | нет | Ссылка на `CaseDocument`/`DocumentManifest`/внешний source artifact, если акт загружен как документ. |
| `source_artifact` | object | да | `{source_name, source_sha256, source_url?, locator?, storage_path?, snapshot_id?}`. Для локального корпуса `source_name` — относительный путь/идентификатор, не абсолютный путь машины. |
| `case_meta` | object | да | См. 1.2. |
| `procedural_history` | array | нет | См. 1.3. |
| `claims` | array | нет | См. 1.4. |
| `court_findings` | object | нет | См. 1.5 (установленные факты/обстоятельства). |
| `evidence_evaluation` | array | нет | См. 1.6 (оценка доказательств судом). |
| `legal_reasoning` | object | нет | См. 1.7 (мотивировка/применение норм). |
| `legal_norms` | array | нет | См. 1.8 (нормы, на которые ссылается акт). |
| `outcome` | object | нет | См. 1.9 (результат по требованиям). |
| `final_act` | object | нет | См. 1.10 (резолютивная часть). |
| `metadata` | object | да | См. 1.11. |
| `source_spans` | array | да | См. §3. Индекс всех span-ссылок, на которые ссылаются поля. |
| `extraction_status` | string | да | `parsed|partially_parsed|failed|review_required|manual_verified`. |
| `extraction_confidence` | float/null | нет | 0..1, только как техническая метрика извлечения, не юридическая достоверность. |
| `schema_version` | string | да | `judgment/1.0` (версия канонической схемы). |
| `normalizer_version` | string | да | Версия parser/normalizer. |

Правило пустых значений: неизвестно → `null`/`[]`; не извлекать по догадке; противоречивая структура → `review_required`.

### 1.2 `case_meta`

| Поле | Тип | Примечание |
|---|---|---|
| `court` | string/null | Полное/нормализованное наименование суда. |
| `court_level` | string/null | `first_instance|appeal|cassation|supervision|constitutional|other|null`. |
| `jurisdiction` | string | По умолчанию `RU`. |
| `case_number` | string/null | Номер дела как в акте. |
| `decision_date` | date/null | Дата вынесения; только ISO date. |
| `decision_type` | string/null | `judgment|ruling|decree|order|other|null` (решение/определение/постановление/приказ/иное). |
| `proceeding_type` | string/null | `civil|administrative|criminal|arbitration|other|null`. |
| `instance` | int/null | 1/2/3/4, если можно определить достоверно. |
| `judge` | string/null | ФИО/состав; для публичного корпуса — только если источник публичный и обработка разрешена; иначе маскировать/`null`. |
| `parties` | array | См. ниже. |
| `case_category` | string/null | Категория спора (сырой текст + нормализованный код при наличии). |
| `case_subject` | string/null | Предмет спора/требования кратко. |
| `is_public` | bool/null | Известен ли публичный статус источника. |
| `is_synthetic` | bool | По умолчанию `false`; синтетика маркируется явно. |

`parties[]`: `{role, name_masked, name_hash?, original_name_present: bool, procedural_status?, source_span_ids[]}`. `role` — `plaintiff|defendant|third_party|prosecutor|applicant|respondent|other`. Исходное имя не хранится в нормализованном публичном/демо корпусе; хранится маска/хэш/роль.

### 1.3 `procedural_history[]`

Элемент: `{event_order, event_date?, event_type, description, court?, document_ref?, source_span_ids[]}`.
`event_type` пример: `filing|hearing|postponement|evidence_submitted|expertise|appeal|cassation|other`. Не создавать событие, которого нет в тексте/источнике.

### 1.4 `claims[]`

Элемент: `{claim_id, claimant?, defendant?, claim_type?, subject, amount?, currency?, legal_basis_refs[], granted_status?, source_span_ids[]}`.
`granted_status`: `granted|partially_granted|denied|not_resolved|unknown|null`. `amount` — только если извлечено из акта; не вычислять.

### 1.5 `court_findings`

```text
court_findings:
  established_facts[]: {finding_id, text, fact_type?, materiality?, source_span_ids[]}
  disputed_facts[]:    {finding_id, text, disputed_by?, source_span_ids[]}
  court_position:      {text?, source_span_ids[]}
  undisputed_facts[]?: {finding_id, text, source_span_ids[]}
```

`court_findings` — это то, что **суд установил/указал** в акте. Это не факты текущего рабочего дела пользователя.

### 1.6 `evidence_evaluation[]`

Элемент: `{evaluation_id, evidence_name?, evidence_type?, party?, assessment, relevance?, admissibility?, credibility?, court_conclusion?, source_span_ids[]}`.
`assessment` — краткая нормализованная оценка (`accepted|rejected|partially_accepted|no_assessment|unknown`). Текстовая мотивация — в `court_conclusion`/span.

### 1.7 `legal_reasoning`

| Поле | Тип | Примечание |
|---|---|---|
| `issues[]` | array | Правовые вопросы: `{issue_id, question, answer_summary?, source_span_ids[]}`. |
| `reasoning_blocks[]` | array | `{block_id, topic?, text, cited_norm_ids[], cited_case_ids[], source_span_ids[]}`. |
| `court_conclusions[]` | array | Итоговые выводы суда: `{conclusion_id, text, supports_claim_ids[], source_span_ids[]}`. |
| `legal_tests[]` | array | Опционально: применённые тесты/условия (состав, срок, вина и т.п.), только если явно извлечены. |

### 1.8 `legal_norms[]`

Элемент (ссылка на норму в акте, не сама нормотворческая запись):
`{norm_ref_id, act_name?, act_code?, act_number?, article?, part?, point?, paragraph?, edition_date?, quoted_text?, citation_role?, source_span_ids[], resolved_provision_id?, resolved_edition_id?, resolution_status}`.

`resolution_status`: `resolved|ambiguous|not_found|not_checked|edition_unknown`.
Связь с legal corpus делается только через resolver (см. §2, §6); акт не «подтверждает» редакцию сам по себе.

### 1.9 `outcome`

| Поле | Тип | Примечание |
|---|---|---|
| `result` | string/null | `granted|partially_granted|denied|dismissed|returned|left_unchanged|changed|other|unknown`. |
| `claim_outcomes[]` | array | `{claim_id?, claim_summary?, result, amount_awarded?, source_span_ids[]}`. |
| `appeal_outcome` | string/null | Для апелляции/кассации. |
| `key_consequences[]` | array | Краткие последствия (взыскано/отказано/распределены расходы) с spans. |

### 1.10 `final_act`

| Поле | Тип | Примечание |
|---|---|---|
| `operative_part_text` | string/null | Текст резолютивной части (может быть длинным). |
| `operative_items[]` | array | `{item_no?, text, action_type?, source_span_ids[]}`. |
| `appeal_info` | string/null | Порядок/срок обжалования, если указан. |
| `effective_moment` | string/null | Когда вступает в силу, если указан. |

### 1.11 `metadata`

| Поле | Тип | Примечание |
|---|---|---|
| `source_type` | string | `local_file|local_db|official_portal_export|manual|synthetic|kb_jsonl|other`. |
| `source_status` | string | `official|official_consolidated|secondary_dataset|derived|synthetic|unverified`. |
| `license` | string/null | Лицензия/основание использования. |
| `import_batch_id` | string/null | ID batch/manifest импорта. |
| `snapshot_id` | string/null | Snapshot корпуса, из которого пришла запись. |
| `content_hash` | string | SHA-256 нормализованного исходного текста/записи. |
| `pii_status` | string | `not_checked|masked|raw_restricted|synthetic_clean`. |
| `language` | string | `ru`. |
| `parser_version` | string | Версия парсера/нормализатора. |
| `created_at` / `updated_at` | datetime(tz) | Аудит. |
| `limitations[]` | array | Явные ограничения (`metadata_only`, `no_full_text`, `pii_not_verified`, `edition_not_resolved`, etc.). |
| `quality_flags[]` | array | `missing_date`, `missing_case_number`, `missing_operative_part`, `low_parse_confidence`, `duplicate_candidate`. |

## 2. Маппинг на существующие модели и решение по legacy

### 2.1 `CourtDecision` (существующая таблица `court_decisions`)

Текущее состояние (`entities.py`): плоская запись — `court`, `case_number`, `decision_date`, `category`, `facts`, `decision`, `legal_position`, `source`, `is_synthetic`.

| Canonical | Текущее поле | Статус |
|---|---|---|
| `case_meta.court` | `court` | keep |
| `case_meta.case_number` | `case_number` | keep |
| `case_meta.decision_date` | `decision_date` | keep |
| `case_meta.case_category` | `category` | keep (legacy) |
| `court_findings` (грубо) | `facts` | keep as legacy summary; не считать каноническим extraction |
| `final_act/outcome` (грубо) | `decision` | keep as legacy summary |
| `legal_reasoning/legal_norms` (грубо) | `legal_position` | keep as legacy summary |
| `metadata.source_*` | `source` | keep, расширить metadata |
| `metadata.is_synthetic` | `is_synthetic` | keep |
| `source_spans`, `extraction_status`, `schema_version`, `normalizer_version` | нет | добавить в новой канонической сущности |
| `procedural_history/claims/evidence_evaluation/legal_norms[]/outcome` | нет | добавить |

Решение: **не ломать `CourtDecision`**. Он остаётся legacy/совместимым read-model для существующих сервисов (и для простых secondary-dataset записей). Канонический слой вводится новыми сущностями `judgments`/`judgment_sections`/`judgment_source_spans` (имена логические; финальные имена — при миграции по правилам §18 ТЗ). `CourtDecision` может получать optional link `canonical_judgment_id` (nullable FK) при backfill; отсутствие link допустимо.

### 2.2 Legal corpus (`LegalAct/Provision/Edition/SourceSnapshot`, `LawDocument`)

| Сущность | Роль сейчас | Роль в Canonical Judgment |
|---|---|---|
| `LawDocument` | Плоская норма (title/number/article/part/paragraph/text/effective_from/to/source/version). | Legacy/local lookup для RAG fallback и простых ссылок. Не источник edition truth. |
| `LegalAct` | НПА в нормализованном снимке. | Целевой объект для `legal_norms[].act_* / resolved act`. |
| `LegalProvision` | Статья/пункт/часть. | Целевой объект для `legal_norms[].resolved_provision_id`. |
| `LegalEdition` | Редакция/период действия/провенанс. | Целевой объект для проверки `edition_date`/применимости (`resolved_edition_id`, `resolution_status`). |
| `LegalSourceSnapshot` | Манифест снимка. | Provenance импорта норм; в judgment metadata не копируется целиком, только `snapshot_id/hash`. |

Маппинг `judgment.legal_norms[]`:

| Поле judgment.norm ref | Источник/резолв |
|---|---|
| `act_name/act_code/article/part/point` | извлечено из текста акта (parser/LLM), с source_span |
| `edition_date` | только если явно указано в акте; иначе `null` |
| `resolved_provision_id` | lookup в `legal_provisions` (code/article/part/point) |
| `resolved_edition_id` | lookup в `legal_editions` по provision + decision_date/edition_date policy |
| `resolution_status` | `resolved` только при однозначном совпадении; иначе `ambiguous/not_found/edition_unknown` |

Правило: отсутствие подтверждённой редакции не блокирует хранение ссылки, но блокирует статус «проверено по редакции».

### 2.3 Corpus pipeline (`app/corpus/models.py`)

| Corpus модель | Связь |
|---|---|
| `PracticeRecord` | Вход/промежуточный формат practice ingestion. Может быть преобразован в `Judgment` (metadata.source_type=`kb_jsonl`/`imported_practice`), но `PracticeRecord` не заменяет Judgment. |
| `NormRecord` | Вход для legal corpus/registry. Не является judgment. |
| `Provenance` | Переиспользовать паттерн (`source_name`, `source_sha256`, `locator`) как `source_artifact`/span locator. |
| `CorpusManifest` | Источник batch provenance (`import_batch_id`, license, outputs). |

### 2.4 Case Intelligence слой (`CaseAnalysisPackage`)

`judgments` **не входят** в `CaseAnalysisPackage` текущего дела. Связь только read-only: retrieval по практике может возвращать `judgment_id` + spans как внешний контекст для draft/verification. В `metadata/limitations` результата retrieval обязательно указывать `source_kind=legal_knowledge_corpus`.

## 3. Source spans / metadata (provenance)

### 3.1 Модель span

Единый формат ссылки (логический `SourceSpanRef`), совместимый с `DocumentSpan`/`CaseEvidenceSpan`:

| Поле | Тип | Описание |
|---|---|---|
| `span_id` | UUID | ID span записи. |
| `judgment_id` | UUID | Владелец. |
| `source_document_id` | UUID/null | Документ-источник (если есть). |
| `source_artifact_name` | string | Относительный источник/имя файла/snapshot object. |
| `source_artifact_sha256` | string | Хэш исходного артефакта/текста. |
| `locator` | string | Человекочитаемый локатор (`p.3:abs2`, `page=3;para=2;char=120-240`, `jsonl:line=...`). |
| `page` | int/null | Номер страницы. |
| `paragraph` | int/null | Абзац/блок. |
| `char_start` | int/null | Смещение в нормализованном тексте источника. |
| `char_end` | int/null | Конец смещения (exclusive). |
| `quote` | string | Цитата-фрагмент (короткая, но достаточная для проверки). |
| `text_hash` | string | SHA-256 quote/фрагмента. |
| `extractor_version` | string | Версия извлечения/парсера. |
| `extraction_method` | string | `native_text|ocr|html_parse|jsonl_import|manual|llm_extract`. |
| `confidence` | float/null | Техническая уверенность извлечения. |
| `review_required` | bool | Нужна ручная проверка. |
| `metadata` | JSON | bbox, heading, section_key, import_line, и т.п. |

Инварианты:
- Если есть `char_start/char_end` и доступен source text, то `source_text[start:end] == quote` (после согласованной нормализации пробелов; несоответствие = `review_required`, не silent fix).
- Любое существенное поле judgment (`claims`, `established_facts`, `reasoning_blocks`, `operative_items`, `legal_norms`) должно иметь `source_span_ids[]`. Поле без span — допустимо только как `review_required` и не используется как доказательный/цитируемый вывод.
- Span хранит **ссылку**, а не «истину»; текст акта-источника остаётся в storage/manifest.

### 3.2 Привязка к существующим provenance-паттернам

- `DocumentSpan`/`DocumentPage`/`CaseEvidenceSpan` — паттерн для загруженных документов дела.
- `Provenance` в `app.corpus.models` — паттерн для corpus JSONL/TXT/DOCX.
- `CourtDecision` сейчас не имеет spans; при миграции создаётся synthetic span только если есть исходный текст/файл; иначе `source_spans=[]` и `limitations+=['no_source_text']`.

## 4. Версионирование, локальный корпус, индексы, поиск

### 4.1 Версионирование

Версионируются три уровня:

1. **Schema version** (`schema_version`) — версия канонического контракта.
2. **Normalizer version** (`normalizer_version`/`parser_version`) — версия извлечения.
3. **Source/snapshot version** — `source_artifact_sha256`, `content_hash`, `snapshot_id`, `import_batch_id`.

Правила:
- Нельзя перезаписывать нормализованную запись «молча». Новый parse = новая версия `judgment_versions` или новый `normalized_at` + immutable version record.
- `judgment_id` стабилен для одной логической записи источника; версия extraction хранится отдельно (`judgment_version`/`analysis_artifact`).
- Изменение исходного файла = новый `source_artifact_sha256` и новая версия/запись; старая остаётся для аудита.
- Для DB-источников использовать `DateTime(timezone=True)`; порядок аудита — по автоинкрементному audit/version id, не по `created_at` (ограничение SQLite).

### 4.2 Локальный корпус (файлы + DB)

Предлагаемая раскладка (совместимо с ТЗ §18.2, существующие пути не ломать):

```text
data/
  judgments/
    raw/                 # исходные акты (если разрешено хранение)
    normalized/          # JSONL/JSON канонических записей
    manifests/           # manifest.json, import logs
    snapshots/           # immutable snapshots for benchmark/import
  corpus/                # существующий corpus build output (оставить)
  rag/
  audit/
  runs/
  metrics/
```

Форматы:
- **JSONL** — основной обменный формат импорта/экспорта и benchmark (`judgments.jsonl`, `judgment_spans.jsonl` или вложенные spans).
- **DB** — рабочий индекс/поиск/связи с provenance и legal resolver.
- **Manifest** — обязательный (`format`, `schema_version`, `normalizer_version`, `created_at`, `source_files[]`, `counts`, `license`, `limitations[]`).

### 4.3 Хранение в БД (логическая модель, без кода)

Минимальный состав (расширение существующей схемы, без дублирования `documents/case_documents`):

| Таблица (логич.) | Назначение | Ключевые поля |
|---|---|---|
| `judgments` | Канонический акт | id, source_document_id?, source_artifact_*, case_meta JSON, outcome JSON, final_act JSON, extraction_status, schema_version, normalizer_version, content_hash, is_synthetic, metadata JSON |
| `judgment_sections` | Секции/блоки | id, judgment_id, section_type (`case_meta/procedural_history/claims/court_findings/evidence_evaluation/legal_reasoning/legal_norms/outcome/final_act`), order, payload JSON, text, review_required |
| `judgment_source_spans` | Provenance spans | id, judgment_id, section_id?, source_document_id?, locator, page, paragraph, char_start, char_end, quote, text_hash, extractor_version, metadata JSON |
| `judgment_norm_refs` | Нормы из акта | id, judgment_id, act_code/name/article/part/point, edition_date?, cited_text?, resolution_status, resolved_provision_id?, resolved_edition_id?, metadata JSON |
| `judgment_case_refs` | Ссылки на другие дела | id, judgment_id, cited_case_number, cited_court?, cited_date?, relation_type?, source_span_id? |
| `judgment_versions` (опц.) | Версии extraction | id autoincrement, judgment_id, schema_version, normalizer_version, payload_hash, status, created_at |

Совместимость с §18 ТЗ: перед созданием таблиц проверить существующие Alembic migrations и не создавать параллельные сущности с тем же смыслом.

### 4.4 Индексы

Обязательные B-Tree индексы (портируемые SQLite/Postgres):
- `judgments(content_hash)` unique (или unique по `source_artifact_sha256 + normalizer_version + schema_version`).
- `judgments(decision_date)`, `judgments(court)`, `judgments(case_number)`.
- `judgments(proceeding_type, court_level, decision_type)` (составной или отдельные — по фактическим запросам).
- `judgment_sections(judgment_id, section_type, order)`.
- `judgment_source_spans(judgment_id)`, `(source_document_id)`, `(page, paragraph)`.
- `judgment_norm_refs(judgment_id)`, `(act_code, article)`, `(resolved_provision_id)`.
- `judgment_case_refs(judgment_id)`, `(cited_case_number)`.

Для SQLite не использовать JSONB/GIN. Текстовый поиск — через FTS5 virtual table (опционально, отдельная миграция/feature) или существующий BM25/векторный индекс; FTS не заменяет каноническое хранение.

### 4.5 Поиск

Минимальные режимы поиска (ТЗ §9.4):
- по категории/предмету спора (`case_meta.case_category/case_subject`, claims);
- по применённым нормам (`judgment_norm_refs`, resolved provision/edition);
- по правовой проблеме/мотивировке (`legal_reasoning` text/BM25);
- по результату (`outcome.result`);
- по ключевым обстоятельствам (`court_findings`/claims/evidence_evaluation);
- по суду/инстанции/дате/периоду.

Фильтры метаданных: `decision_date` range, `court_level`, `decision_type`, `proceeding_type`, `act_code/article`, `source_status`, `is_synthetic=false` (по умолчанию для пользовательского режима).

## 5. Ingestion / normalizer pipeline

### 5.1 Входы

| Вход | Формат | Примечание |
|---|---|---|
| Загруженный акт/файл | PDF/DOCX/TXT/HTML (локально) | Через существующий ingestion/extractor слой. |
| JSONL корпуса практики | `documents.jsonl`/`practice.jsonl` | Совместимо с `app.corpus`/`court_practice`. |
| Нормализованный judgment JSONL | канонический schema | Для повторного импорта/benchmark. |
| Локальный DB export | SQL dump/fixtures | Только локально. |

### 5.2 Шаги pipeline

```text
Source file/record
  -> Register source (manifest, sha256, license, source_status)
  -> Extract text/layout (native/OCR/HTML parser) + page map
  -> Structural parse (headings/sections: intro, facts, reasoning, operative part)
  -> Field extraction (deterministic rules + optional local LLM for proposal only)
  -> Schema validation (Pydantic/JSON schema equivalent at implementation phase)
  -> Span binding (каждое извлечённое поле привязать к page/paragraph/char offsets)
  -> PII policy (mask/restrict for demo/public corpus; raw restricted)
  -> Legal norm ref extraction + resolver (optional, non-blocking)
  -> Deduplicate (content_hash/source_sha256 + case_number/date/court heuristic)
  -> Persist (JSONL artifact + DB rows) + audit/manifest
  -> Index (BM25/FTS + embeddings optional) with provenance payload
```

Правила:
- LLM может предложить структуру/поля, но не является источником истины. Финальная запись проходит детерминированную валидацию.
- При ошибке извлечения поля: `null` + `review_required`/quality flag; не угадывать.
- Любая PII-маскировка логируется как операция над данными, без записи исходного PII в лог.
- `is_synthetic=true` проставляется при импорте synthetic/demo.

### 5.3 Валидация

- Обязательные: `judgment_id`, `schema_version`, `normalizer_version`, `metadata.source_type`, `metadata.source_status`, `source_artifact.source_sha256`, `extraction_status`.
- Даты: ISO date; `decision_date` не в будущем для non-synthetic без явного reason.
- Spans: `char_start <= char_end`; page/paragraph >= 1; quote не пустой для проверяемого span.
- Enum-поля: строка из допустимого набора (Pydantic на уровне приложения, не native DB enum).
- Дедуп: одинаковый `content_hash` + тот же normalizer/schema не создаёт дубликат; различие source hash фиксируется как новая версия источника.

### 5.4 Ошибки и режимы отказа

| Ситуация | Поведение |
|---|---|
| Не удалось извлечь текст | Запись не считается канонически распарсенной: `extraction_status=failed`, сохранить manifest/error, без выдуманных полей. |
| Частичная структура | `partially_parsed`, заполнить только подтверждённые поля, остальные `null`. |
| Не найдена резолютивная часть | `final_act=null`, `quality_flags+=missing_operative_part`. |
| Не удалось связать норму с редакцией | `resolution_status=edition_unknown/not_found`, не ставить `resolved`. |
| Дубликат | Зарегистрировать duplicate link, не удалять исходный артефакт. |
| PII риск не снят | `pii_status=raw_restricted`, запись не попадает в demo/public export. |

## 6. Retrieval adapter

### 6.1 Роль

`JudgmentRetrievalAdapter` (логический) предоставляет корпус судебной практики в unified retrieval, но не смешивает его с материалами текущего дела.

Интерфейс (контракт):
- вход: `query`, `case_id?`, `filters`, `top_k`, `candidate_k`, `mode`;
- выход: `candidates[]`, `selected[]`, `stats`, `provenance`, `limitations`.

`mode`: `bm25|dense|hybrid_rrf` (dense только при доступном local embedding provider).

### 6.2 Candidate pool

Этапы (совместимо с ТЗ §10.1):
1. BM25/FTS по `judgment_sections`/`legal_reasoning`/`claims`/`court_findings`.
2. Dense retrieval по embeddings секций (если включено).
3. Metadata filtering (`court_level`, `date range`, `act_code/article`, `category`, `is_synthetic`, `source_status`).
4. RRF fusion.
5. Optional local reranker.
6. Evidence/provenance validation (span/quote/source exists).
7. Candidate Evidence Pool + Final Selection.

Возвращаемые поля кандидата:
`judgment_id`, `section_type`, `section_id`, `score`, `retrieval_method`, `quote`, `page`, `paragraph`, `char_start`, `char_end`, `source_artifact_name`, `source_sha256`, `court`, `decision_date`, `case_number`, `source_status`, `limitations[]`.

### 6.3 Provenance и совместимость с текущим RAG

Совместимость:
- Текущий `court_practice.py` (BM25 по `backend/data/laws/kb-documents/documents.jsonl`) остаётся fallback/legacy adapter (`source=kb_jsonl_legacy`).
- Новый adapter работает по каноническим `judgments`/`judgment_sections`/индексу и возвращает тот же смысловой класс результата: secondary context, not verified law, not case evidence.
- `app/rag` не переписывается; добавляется отдельный источник кандидатов. В ответе retrieval явно ставится `corpus_kind=legal_knowledge_corpus`.
- Для законов продолжает использоваться legal corpus/resolver (`LegalAct/Provision/Edition`) с existing safety rules (`edition_not_verified` остаётся блокирующим для «проверено»).

### 6.4 Правила смешения

- Материалы дела (`CASE MATERIALS`) и практика (`LEGAL KNOWLEDGE CORPUS`) индексируются/фильтруются раздельно.
- Retrieval по практике не может подставлять `evidence_span_id` текущего дела.
- В промпт/контекст практика попадает отдельным блоком «Судебная практика (контекст, не доказательство фактов дела)».

## 7. Тесты и benchmark на тестовых актах

### 7.1 Unit/contract tests (будущая реализация)

- Schema validation: обязательные поля, nullability, enum/status, даты, неизвестные поля.
- Span integrity: offset bounds, quote match, locator format, page/paragraph.
- Normalizer determinism: одинаковый вход + версия => одинаковый `content_hash`/payload (кроме timestamp).
- Dedup/versioning: повторный импорт не плодит дубликаты; новая версия источника фиксируется.
- PII masking: ФИО/контакты/номера дел в demo/public export маскируются; исходный raw не логируется.
- Legal norm ref resolver: resolved/ambiguous/not_found/edition_unknown.
- Adapter provenance: каждый результат содержит `judgment_id`, source locator, quote/span, source_status.

### 7.2 Integration tests

- Импорт малого JSONL набора актов → normalized JSONL + DB rows + manifest.
- Импорт PDF/DOCX sample (локально) → sections + spans + extraction_status.
- Retrieval по норме/категории/дате → кандидаты только из corpus практики.
- Fallback: отсутствие judgment index => используется legacy `court_practice.py` (если включён), с явным limitation.
- Local-only: тест/проверка отсутствует сетевой egress в runtime path (mock network).

### 7.3 Golden dataset / benchmark (ТЗ §20)

Набор тестовых актов (локальный, обезличенный/синтетический где нужно):
- 10–30 актов разных типов: решение 1 инстанции, апелляционное определение, частичное удовлетворение, отказ, акт с бедной структурой/OCR.

Разметка на акт:
- секции (`case_meta`, `procedural_history`, `claims`, `court_findings`, `evidence_evaluation`, `legal_reasoning`, `legal_norms`, `outcome`, `final_act`);
- spans (`page/paragraph/char_start/char_end/quote`);
- нормализованные исходы (`granted/partial/denied/...`);
- ссылки на нормы и их разрешение.

Метрики (минимум для Phase 9):
- Section extraction: precision/recall/F1 по типам секций.
- Field extraction: exact/normalized match для ключевых полей (`court`, `case_number`, `decision_date`, `result`).
- Span accuracy: quote exactness, page accuracy, char offset accuracy.
- Norm ref extraction: precision/recall/F1 + edition resolution rate.
- Retrieval: Candidate Pool Recall/Precision, Final Selection Recall/Precision, MRR/nDCG (по §20.3).
- Performance: processing time, peak RAM, failure rate.

Baseline:
- A: legacy `court_practice.py` / плоский `CourtDecision`.
- B: deterministic parser only.
- C: deterministic + local LLM proposal + deterministic validation (если включено).

Правило: не смешивать macro/micro и единицы анализа; фиксировать dataset/normalizer/retrieval settings version.

## 8. Риски

| Риск | Влияние | Митигация |
|---|---|---|
| Synthetic/демо данные выглядят как реальные | Юридическая/этическая ошибка | `is_synthetic=true`, `source_status=synthetic`, визуальная маркировка в UI/API, отдельный storage/export. |
| Неверная редакция нормы | Неверная правовая ссылка | Раздельные поля `cited edition` и `resolved edition`; `resolution_status`; `edition_unknown` не повышать до verified. |
| PII в судебных актах | Утечка персональных данных | Маскирование перед экспортом/демо, `pii_status`, raw restricted storage, no PII in logs. |
| Галлюцинации LLM при extraction | Ложная структура/факты | LLM только proposal; deterministic schema/span validation; пустые поля вместо догадок; `review_required`. |
| Ошибочный парсинг PDF/OCR | Смещённые spans/цитаты | хранить `extraction_method`, confidence, page map; quote-match проверка; ручная проверка low-confidence. |
| Смешение корпуса практики и материалов дела | Ложная «доказанность» факта практикой | раздельные corpora/индексы/фильтры, явный `corpus_kind`, запрет на подмену evidence spans. |
| Дубли/конфликтующие версии актов | Неконсистентный retrieval | content hash dedup, version records, manifest/snapshot immutability. |
| Внешний egress через fetchers/embeddings | Нарушение local-only | runtime без `corpus/official.py` network path; embeddings только local/mock; network guard tests. |
| Производительность на 8 GB/CPU | Долгий импорт/индексация | batch processing, лимиты, фоновые jobs, деградация в BM25-only. |

## 9. Открытые вопросы

1. **Канонический ID источника**: что является стабильным ключом для актов из JSONL (`doc_id`/sha256/line locator)? Нужен единый `source_artifact_id`.
2. **Гранулярность хранения**: одна таблица `judgments` с JSON секциями vs нормализованные `judgment_sections/*` таблицы. Рекомендация для MVP: `judgments` + `judgment_sections` + `judgment_source_spans` + `judgment_norm_refs`.
3. **PII policy для реальных актов**: где проходит граница между локальным рабочим контуром и demo/export; нужен явный режим `raw_restricted`.
4. **OCR/layout**: используем ли существующий ingestion только для текста или добавляем page-bbox anchors для судебных актов (зависит от текущего extractor).
5. **Связь с `CourtDecision`**: делать backfill в новую таблицу с FK или оставить только adapter поверх legacy данных до отдельной миграции.
6. **FTS5 vs текущий BM25**: достаточно ли in-memory BM25 (`court_practice.py` стиль) для judgment sections, или нужен persistent FTS/index.
7. **Резолв норм**: на каком этапе выполнять (ingestion или lazy при retrieval) — баланс скорость/актуальность.
8. **Состав «gold» набора**: какие реальные/синтетические акты разрешены для benchmark в локальном контуре без нарушения лицензий/PII.

## Критерии готовности design (DoD для этого документа)

- Описана каноническая схема полей и статусов.
- Зафиксирован маппинг на `CourtDecision` и legal corpus модели.
- Определены правила provenance/span и запрет выдуманных полей.
- Определён pipeline ingestion/normalizer и режимы ошибок.
- Определён retrieval adapter без смешения с материалами дела.
- Зафиксированы тесты/benchmark и риски.
- Явно перечислены открытые вопросы перед реализацией.
