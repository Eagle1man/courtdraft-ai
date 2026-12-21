# Приём и обработка документов

## Конвейер

### Основной ingestion-пайплайн (`backend/app/ingestion/pipeline.py`)

- `ingest_document(...)` — основной асинхронный конвейер обработки одного документа (`pipeline.py`). Шаги по коду/комментариям:
  1. **Валидация размера**: пустой файл → `IngestionError`; размер > `cfg.max_upload_bytes` → `IngestionError` (`pipeline.py:83-91`).
  2. **SHA256 + дедуп**: `hashlib.sha256(data).hexdigest()`; дубль ищется внутри дела через `DocumentRepository.find_by_sha256(..., case_id=case_id)`; при дубле — `IngestionError` (`pipeline.py:93-104`).
  3. **Извлечение текста**: `extract_text(filename, data, mime_type=..., settings=cfg)`; при `ExtractionError` пишет audit `document.extraction_failed` и поднимает `IngestionError` (`pipeline.py:114-127`).
  4. **Детектор prompt-injection (regex)**: `find_injection(extracted.text)` из `app.ingestion.injection`; находки пишутся в `extracted.metadata["injection"]`, добавляется warning (`pipeline.py:129-139`).
  5. **Смысловой guard (опционально)**: если `cfg.injection_guard_enabled`, вызывается `guard_check(...)` из `app.ingestion.injection_guard`; недоступность guard не отклоняет документ, только warning; при `score >= cfg.injection_guard_threshold` добавляется finding `kind="смысловой фильтр"` и warning (`pipeline.py:141-178`).
  6. **OCR warning**: если `extracted.metadata["ocr"]["used"]`, добавляются предупреждения о возможных ошибках OCR (`pipeline.py:180-190`).
  7. **Классификация типа**: `resolved_type = document_type or guess_document_type(filename, extracted.text)` (`pipeline.py:192-193`).
  8. **Сохранение оригинала**: `save_original(cfg, case_id, sha256, filename, data)`; ошибка хранения оригинала не отменяет ingestion, пишет warning (`pipeline.py:195-208`).
  9. **Сохранение документа**: `DocumentRepository.add(CaseDocument(...))` с `text`, `metadata_json`, `sha256`, `page_count` (`pipeline.py:210-227`).
  10. **Структурный чанкинг**: `chunk_text(extracted.text, document_id=str(document.id), pages=extracted.pages, settings=cfg)`; чанки сохраняются через `documents.replace_chunks(document.id, chunk_rows)` как `DocumentChunk` (`pipeline.py:229-264`).
  11. **Эмбеддинги и индекс**: `_index_chunks(...)` строит эмбеддинги батчами `settings.embedding_batch_size`, пишет в `VectorStore`/Qdrant коллекцию `CollectionName.DOCUMENTS`; отказ индексации не откатывает сохранённый документ/чанки, добавляет warnings (`pipeline.py:266-385`).
  12. **Audit**: `audit.log("document.ingested", ...)` с filename/type/chars/chunks/indexed/warnings (`pipeline.py:278-290`).

- `reindex_case(...)` — пересборка чанков/индекса по всем документам дела: удаляет векторы дела из коллекции `DOCUMENTS`, заново чанкует, `replace_chunks`, индексирует (`pipeline.py:388-459`). Ограничение: при реиндексе передаёт `pages=[]` ("страницы не восстановлены из БД намеренно", `pipeline.py:421`).

### Case Evidence ingestion / trace path (`backend/app/services/case_evidence_ingestion.py`)

- `CaseEvidenceIngestionService` — аддитивный/трассируемый путь ingestion под feature flag `case_ingest_enabled` (`case_evidence_ingestion.py:1-7,93-95`). Обеспечивает manifest+dedup, durable job/steps, lease/heartbeat/retry/backoff, возобновление по шагам.
- Регистрация/очередь: `enqueue_upload(...)`, `register_upload(...)` создают/находят `DocumentManifest` по `(case_id, source_hash)`, проверяют лимит `case_ingest_max_documents`, сохраняют blob через `save_original`, создают `DocumentIngestionJob` (`case_evidence_ingestion.py:117-241`).
- Предел документов: `check_document_limit(...)` считает максимум из manifest count и document count, чтобы не двойнить обработанные документы (`case_evidence_ingestion.py:96-109`).
- Шаги обработки заданы константами: `save_original`, `extract`, `persist_document_chunks`, `index`, `finalize` (`case_evidence_ingestion.py:54-58`). Версии: `EXTRACTOR_VERSION="extract.v1"`, `CHUNKER_VERSION="chunk.v1"`, `SPAN_EXTRACTOR_VERSION`, `PROVENANCE_VERSION="provenance.v1"`, `PIPELINE_VERSION` (`case_evidence_ingestion.py:60-64`).
- Persist/finalize (по видимым фрагментам): строит page rows (`_build_page_rows`, `:1123`) и span rows (`_build_span_rows`, `:1198`), пишет через `DocumentPageRepository.replace_for_manifest` и `DocumentSpanRepository.replace_for_manifest` (`:640,756-759`); после сохранения spans делает dual-write в `CaseEvidenceSpan` через `dual_write_ingestion_spans(...)` (`:760-792+`, `case_evidence_trace.py:642-692`).

### Модули `app/ingestion/` и ответственность

| Модуль | Ответственность (по docstring/коду) |
|---|---|
| `pipeline.py` | Основной ingestion: upload/validation/SHA256/extract/classify/chunk/embed/index/save; `IngestionResult`, `IngestionError`, `reindex_case`. |
| `extract.py` | Извлечение текста из PDF/DOCX/TXT/MD/HTML/JSON; `Page`, `ExtractedDocument`, `ExtractionError`, `detect_mime_type`, `guess_document_type`, `extract_text`, `clean_text`. |
| `chunking.py` | Структурный чанкинг с provenance: `Chunk`, `build_blocks`, `chunk_text`, sentence/word spans, overlap. |
| `ocr.py` | Локальный OCR PDF: Tesseract и OCRia-nano (liteparse); `OcrUnavailableError`, `ocr_document`, `ocr_pdf`, `ocria_pdf`, `availability`. |
| `injection.py` | Regex-детектор prompt-injection фраз в документах; `find_injection`. |
| `injection_guard.py` | Опциональный смысловой фильтр prompt-injection (Prompt Guard/ONNX/transformers); `GuardUnavailableError`, `GuardVerdict`, `availability`, `guard_check`. |
| `llm_guard.py` | Экспериментальная классификация INJECTION/BENIGN через локальную Ollama-модель; метка, не калиброванная вероятность. |
| `case_card.py` | Извлечение номера дела/суда из материалов (regex/эвристики), без модели. |
| `passport.py` | Паспорт дела `case-passport/3.1`: модели/валидация/парсинг дат/маркеры пробелов; арифметические инварианты проверяются на входе. |
| `slots.py` | Типизированные слоты из строк-полей документа; `SlotResult`, валидаторы адреса/суда, `extract_slots`, реэкспорт `table_units`. |
| `jurisdiction.py` | Определение вида судопроизводства (арбитраж/гражданское/уголовное) по материалам regex-маркерами; `JurisdictionVerdict`. |
| `sudact.py` | Разбор карточки СудАкт и правила вежливого/ограниченного сбора; не ingestion пользовательских файлов дела. |
| `guard_eval.py` | Разметка/метрики для смыслового фильтра инструкций; загрузка JSONL-набора, precision/recall пороги. |

## Форматы и OCR

### Поддерживаемые форматы (`backend/app/ingestion/extract.py`)

- `detect_mime_type(...)` поддерживает расширения: `pdf`, `docx`, `txt`, `md`, `html/htm`, `json` (`extract.py:72-85`).
- `extract_text(...)` маршрутизирует: PDF → `_extract_pdf` (+ OCR fallback), DOCX → `_extract_docx`, HTML/XHTML → `_extract_html`, JSON → `_extract_json`, остальное → `_extract_plain` (`extract.py:167-203`).
- Пустой извлечённый текст → `ExtractionError` с сообщением о скане/отсутствии текстового слоя (`extract.py:195-201`).
- Лимит символов: `MAX_CHARS_PER_DOCUMENT = 2_000_000`; фактический limit учитывает `settings.max_upload_mb` (`extract.py:30-31,180-181`).

### Извлечение по форматам

- **PDF**: `pypdf.PdfReader`, постраничное `page.extract_text()`, `clean_text`; сохраняет `pages`, `page_offsets`, `page_count`, `metadata.encrypted/text_source=native` (`extract.py:223-270`).
- **DOCX**: `python-docx`, обход `iter_inner_content()` по абзацам и таблицам в порядке документа; заголовки помечаются `#`; таблицы рендерятся текстом через `_render_table` с сохранением строк/ячеек и вложенных таблиц; метаданные `paragraphs/tables/table_rows` (`extract.py:361-463`).
- **HTML**: удаляет script/style/noscript, блочные теги → переносы, убирает теги, `html.unescape`, `clean_text` (`extract.py:466-484`).
- **JSON**: `json.loads`, затем pretty JSON `ensure_ascii=False, indent=2`, `clean_text`; метаданные `root_type` (`extract.py:487-504`).
- **TXT/MD/plain**: декодирование с перебором кодировок (`utf-8`, `utf-8-sig`, `cp1251`, `koi8-r`, `latin-1`) и эвристикой `_looks_like_russian`; Markdown упрощается `_strip_markdown`, но заголовки сохраняются (`extract.py:210-219,509-609`).

### OCR (`backend/app/ingestion/ocr.py`, `extract.py`)

- PDF OCR fallback: если `len(result.text.strip()) < cfg.ocr_min_chars`, вызывается `_apply_ocr(...)` (`extract.py:183-185`).
- Если OCR отключён (`config.ocr_enabled == False`) и текст пустой — `ExtractionError` с причиной; если текст есть, возвращается native (`extract.py:286-293`).
- Движки: Tesseract (`ocr_pdf`) и OCRia-nano через liteparse (`ocria_pdf`), выбор в `ocr_document` по `settings.ocr_backend` (`ocr.py:165-264`).
- Tesseract: проверка бинарника/языков/tessdata, рендер страниц PyMuPDF, `pytesseract.image_to_string`, confidence через `image_to_data`; ограничение `max_pages`; предупреждения при малом тексте/обрезке страниц (`ocr.py:62-360`).
- OCRia-nano: проверка локальных весов/models dir, без сети; рендер страниц в PNG, `LiteParse(...).parse(...)`, опциональный markdown для таблиц (`ocr.py:150-251`).
- Недоступность OCR → `OcrUnavailableError`; `_apply_ocr` превращает его в `ExtractionError` при пустом тексте или сохраняет причину в metadata при частичном native тексте (`extract.py:295-307`, `ocr.py:40-42`).

## Provenance и смещения

### Чанки (`backend/app/ingestion/chunking.py`, `backend/app/models/entities.py`)

- `Chunk` содержит: `index`, `text`, `document_id`, `page`, `paragraph`, `character_start`, `character_end`, `section`, `anchor`; есть `citation()` (`chunking.py:39-69`).
- `build_blocks(...)` режет по `\n\n`, обновляет `current_section` по markdown-заголовкам, считает `char_start/char_end` по исходному тексту документа через `text.find(...)`; определяет страницу по page spans (`chunking.py:114-177`).
- `chunk_text(...)` собирает фрагменты из блоков с лимитом `cfg.chunk_size` и overlap `cfg.chunk_overlap`; длинные блоки режутся по предложениям/словам (`chunking.py:179-442`).
- Текст чанка формируется как `header + text[first.char_start:last.char_end]`, где `header = f"{section}\n\n"` при наличии секции; `character_start/end` указывают на body-срез исходного текста (`chunking.py:221-250`).
- **Гарантия смещений:** код прямо заявляет цель "цитату можно проверить через text[start:end]" и берёт body срезом исходного текста (`chunking.py:221-224,305-312`). Однако полное `Chunk.text` может включать префикс `section\n\n`, который **не входит** в `[character_start, character_end]`. Следовательно, `original_text[chunk.character_start:chunk.character_end] == chunk.text` **не гарантируется** при непустой `section`; гарантируется соответствие body-срезу исходного документа. НЕТ явной проверки/инварианта в runtime-коде pipeline/chunking; есть косвенное свидетельство теста `backend/tests/test_chunk_offsets.py` (по grep), содержимое теста: **НЕ ПРОВЕРЕНО**.
- В БД чанки сохраняются как `DocumentChunk` с полями provenance: `page`, `paragraph`, `character_start`, `character_end`, `anchor`, плюс `chunk_index`, `text`, `document_id`, `case_id` (`entities.py:326-359`, запись в `pipeline.py:243-258`).

### Страницы/смещения извлечения

- `ExtractedDocument` хранит `text`, `pages`, `page_count`, `metadata`, `page_offsets` (позиции страниц в полном тексте) (`extract.py:54-69`).
- PDF native: `page_offsets` заполняются с учётом разделителя `\n\n` между страницами (`extract.py:248-270`).
- OCR PDF: при применении OCR создаются новые `pages`, `page_offsets`, metadata `text_source=ocr` и OCR-детали (`extract.py:340-358`).

### Case Evidence manifests/pages/spans (`backend/app/models/entities.py`, `backend/app/services/case_evidence_ingestion.py`, `backend/app/db/case_evidence.py`)

- `DocumentManifest` хранит загрузку/обработку исходного документа: `case_id`, `original_filename`, `stored_filename`, `storage_path`, `media_type`, `source_hash`, `file_size`, статус, дубль/версия, `case_document_id`, `page_count`, версии extractor/ocr/embedding, error, metadata (`entities.py:860-887`).
- `DocumentPage` хранит страницу: `manifest_id`, `case_document_id`, `page_number`, `page_label`, `text`, `text_hash`, `extraction_method`, `ocr_confidence`, `needs_review`, `metadata_json` (`entities.py:936-958`).
- `DocumentSpan` хранит цитату/фрагмент: `manifest_id`, `case_document_id`, `page_id`, `chunk_index`, `page_number`, `page_label`, `char_start`, `char_end`, `bbox`, `quote`, `text_hash`, `extractor_version`, `metadata_json` (`entities.py:961-988`).
- `CaseEvidenceIngestionService._build_page_rows(...)` заполняет `char_start/char_end` в metadata и top-level поля page, `text_hash`, `extraction_method`, OCR confidence, `bbox_available=False` (`case_evidence_ingestion.py:1123-1195`).
- `_build_span_rows(...)` берёт из `Chunk`: `chunk_index`, `page_number`, `page_label`, `char_start`, `char_end`, `bbox` (если есть атрибут), `quote=text[:2000]`, `text_hash`, `extractor_version`, metadata с anchor/section/paragraph/offsets_available/bbox_available/versions (`case_evidence_ingestion.py:1198-1241`).
- `DocumentPageRepository.replace_for_manifest` и `DocumentSpanRepository.replace_for_manifest` делают replace-all для manifest (`db/case_evidence.py:352-400`).
- `CaseEvidenceSpan` — нормализованный доказательный фрагмент для фактов/расчётов: ссылки на `document_id/manifest_id/page_id/span_id/chunk_id`, `source_ref`, page/char offsets, `quote`, `text_hash`, `extraction_method`, `confidence`, `status`, `metadata_json` (`entities.py:991-1025`). Dual-write из ingestion spans: `case_evidence_trace.dual_write_ingestion_spans(...)` копирует quote/offsets/page/page_id/span_id/chunk_index и помечает `metadata_json.source="ingestion_span"` (`case_evidence_trace.py:642-692`).

## Маскирование и PII

### Общий masking-модуль (`backend/app/masking/*`)

- `models.py`: `PIIFinding` (публичная находка без сырого `value`), `Detection` (внутреннее совпадение с сырым `value`, только в памяти), `MaskingPolicy`, `MaskingResult`, `MaskingError` (`masking/models.py`). Категории по умолчанию: `person, phone, email, address, birth_date, passport, snils, inn, bank_account, card, case_number, rpo` (`models.py:68-86`).
- `detector.py`: regex-детектор PII; категории и шаблоны для ФИО/инициалов, телефона, email, даты рождения, паспорта, СНИЛС, ИНН, счёта, карты, номера дела, РПО, адреса; использует `fingerprint` HMAC-SHA256, `token_label`, дедуп перекрытий (`detector.py:17-206`). Дизайн: консервативный, ложные срабатывания/пропуски возможны, итог за человеком (docstring).
- `text.py`: `TokenAllocator`, `mask_text(...)` заменяет PII на стабильные токены `<LABELN>`, поддерживает `max_passes`; после замены делает residual detect и при остатке бросает `MaskingError` (fail-closed) (`text.py:14-111`). `assert_external_safe(...)` блокирует внешнюю отправку при обнаружении PII, `metadata` не отключает проверку (`text.py:114-141`).
- `documents.py`: `mask_document_bytes(...)` поддерживает DOCX, PDF, HTML, JSON, plain text; имена маскированных файлов нормализуются в `masked_document<suffix>`; JSON маскируется рекурсивно по значениям/ключам; HTML по text nodes/attrs (`documents.py:1-214`).
- `service.py`: `MaskingService`/`MaskingStore` — preview/apply flow, хранение артефактов маскирования в `storage/masking/<case>/<run_id>/`, `report.json`, HMAC preview token, требование подтверждения и approved finding IDs (`masking/service.py:39-270`).
- Прочие файлы masking: `audit.py`, `docx.py`, `pdf.py`, `reindex.py` присутствуют (`git ls-files`), но детально **НЕ ПРОВЕРЕНО** в этом аудите.

### Criminal vault (`backend/app/criminal/vault.py`)

- `CaseVault` — обратимая псевдонимизация для уголовного контура: токены `[ЛИЦО-N]`, `[ДЕЛО-N]`, `[ОРГ-N]`, `[АДРЕС-N]`, `[ТЕЛ-N]`, `[ДОК-N]`, `[ИДЕНТ-N]`, `[ДАТА:D±N]` (`vault.py:1-37,492-515`).
- Даты заменяются смещениями от случайной эпохи дела; известные offsets хранятся в vault, неизвестные смещения не восстанавливаются (`vault.py:7-9,303-373,502-513,618-620`).
- Детектор vault ищет ФИО/контекстные имена, организации, адреса, телефоны, идентификаторы, номера дел, номера документов, даты в форматах dd.mm.yyyy/ISO/словесных (`vault.py:40-121,348-418`).
- `mask(...)` применяет замену по известным entries/variants, затем проверяет остатки через `app.criminal.policy.residual_pii` и `app.masking.assert_external_safe`; неизвестные токены вида `[...]` помечаются как leak `unknown_token` (`vault.py:419-491`).
- `unmask(...)` восстанавливает только известные токены данного дела; неизвестные токены/смещения оставляет и фиксирует проблемы (`vault.py:493-515`).
- Хранение: зашифрованный контейнер с magic `CDV1`, солью, ключом, выведенным через scrypt из секрета; атомарная запись, запрет plaintext `.key` (`vault.py:35-276,622-665`).

## Точки интеграции для датасетов

- **Сырые/нормализованные тексты документов**: `CaseDocument.text` и metadata (`entities.py:265-323`), извлечение через `extract_text` даёт `ExtractedDocument` с `pages/page_offsets/metadata` (`extract.py:54-69,167+`).
- **Структурные чанки с provenance**: `DocumentChunk` хранит `text`, `page`, `paragraph`, `character_start`, `character_end`, `anchor` (`entities.py:326-359`); создаются в `pipeline.ingest_document`/`reindex_case` (`pipeline.py:243-258,427-443`).
- **Case Evidence trace**: `DocumentManifest`, `DocumentPage`, `DocumentSpan`, `CaseEvidenceSpan` дают более явную модель provenance/версий/статусов обработки (`entities.py:860-1025`, `case_evidence_ingestion.py:1123-1241,744-792+`).
- **Аудит и предупреждения**: audit events `document.extraction_failed`, `document.ingested`; warnings в `IngestionResult` (`pipeline.py:120-127,278-305`).
- **Prompt-injection сигналы**: regex findings `extracted.metadata["injection"]`, guard verdict `extracted.metadata["injection_guard"]`; могут быть полезны как негативные/рискованные примеры, но требуют осторожной интерпретации (детектор узкий, guard опционален) (`pipeline.py:129-178`, `injection.py`, `injection_guard.py`).
- **PII/masking**: для обезличивания датасетов есть `app.masking` (preview/apply/fail-closed/assert_external_safe) и `app.criminal.vault` (reversible pseudonymization для уголовного контура). Категории и поведение различаются; нужно выбирать под data policy (`masking/models.py`, `masking/detector.py`, `masking/text.py`, `criminal/vault.py`).
- **Source grounding для фактов**: есть сущности/репозитории `CaseFact.evidence_span_ids`, `CaseAmountItem.evidence_span_ids`, `CaseEvidenceSpan`, `DocumentSpan` (`entities.py:961-1071`, `db/case_evidence.py:376-520+`). `case_evidence_trace.py` пишет spans/facts/amounts dual-write из evidence pack и fact registry, но в видимых фрагментах факт/amount строки из registry часто имеют `evidence_span_ids=[]`, а pack spans не имеют `char_start/char_end` (`case_evidence_trace.py:76-219,642-692`). Для валидатора source grounding уровня "факт → точный span в исходном тексте" требуется дополнительная проверка связки и заполненности: **частично готово, не подтверждено как end-to-end invariant**.

## Риски

- **Chunk offset != полный chunk text при section header**: `Chunk.text` получает `section\n\n + body`, а `character_start/end` указывают на body в исходном тексте (`chunking.py:221-250`). Наивная проверка `text[start:end] == chunk.text` будет ложноположительной.
- **Два пути ingestion**: legacy `pipeline.ingest_document` сохраняет `CaseDocument/DocumentChunk`, трассируемый `CaseEvidenceIngestionService` сохраняет manifests/pages/spans/jobs. Непонятно без дополнительной проверки, какой путь является каноническим для текущих API/всех кейсов: **риск расхождения контрактов данных**.
- **Reindex теряет страницы**: `reindex_case` передаёт `pages=[]`, поэтому provenance по странице/смещениям после реиндекса может деградировать (`pipeline.py:421`).
- **OCR/guard недоступность не фатальна**: это правильно для сохранности документа, но создаёт риск незамеченных OCR-ошибок/инъекций, если downstream не учитывает warnings/metadata (`pipeline.py:141-190,295-307`).
- **PII-детекция regex-based**: `app.masking.detector` и `criminal.vault` — эвристики; возможны пропуски/ложные срабатывания. В masking есть fail-closed residual check, в vault — residual_pii + external guard, но гарантия не абсолютная (`masking/detector.py` docstring, `text.py:100-105`, `vault.py:471-491`).
- **Source spans для фактов не выглядят полностью замкнутыми**: `DocumentSpan/CaseEvidenceSpan` есть, но связка fact -> evidence_span_ids -> проверяемый char span в исходном документе требует подтверждения на реальном потоке извлечения фактов; в registry dual-write видны пустые `evidence_span_ids` (`case_evidence_trace.py:181-182,213`).
- **Секреты по умолчанию в masking**: `MaskingService.secret` fallback `"change-me-in-production"` если `settings.secret_key` пуст (`masking/service.py:126-129`); `mask_text/assert_external_safe` имеют дефолтный secret параметр — риск неверного использования вне сервиса.

## НЕ ПРОВЕРЕНО

- Полная реализация `CaseEvidenceIngestionService.process_job/claim_next/_record_step_failure` и фактическая запись `DocumentPage/DocumentSpan` в runtime (читались ключевые фрагменты, не весь файл до конца).
- Содержимое и актуальность теста `backend/tests/test_chunk_offsets.py`; подтверждено только существование по grep.
- Реальная интеграция `app/ingestion/pipeline.py` и `app/services/case_evidence_ingestion.py` в API/routes/workers: какой путь используется в прод/текущем UI.
- Полные репозитории/схемы БД, миграции Alembic для manifest/page/span/evidence таблиц и индексы/ограничения.
- Детали `masking/docx.py`, `masking/pdf.py`, `masking/audit.py`, `masking/reindex.py`; качество редактирования PDF/DOCX и сохранение layout.
- Полная логика `case_evidence_trace.dual_write_from_evidence_pack/dual_write_from_fact_registry` по связыванию фактов с конкретными `evidence_span_ids`.
- Наличие end-to-end source grounding валидатора, который проверяет `source_text[start:end] == quote/raw_span` для фактов датасета/реестра.
- Поведение при сканах/плохих PDF на реальных файлах; только кодовые пути проверены.