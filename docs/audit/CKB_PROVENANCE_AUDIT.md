# CKB Provenance Audit (Evidence & Provenance)

Дата: 2026-12-06  
Режим: read-only аудит кода (без изменений кода/миграций/данных/зависимостей, без git/network, без полного pytest)

## 1) Краткий результат

- **CONFIRMED (база есть):** ingestion фиксирует provenance на уровне чанков/страниц/span-строк: `document_id`, `page`, `paragraph`, `character_start/end`, `anchor/section`, `chunk_index`, `text_hash`, версии экстрактора/чанкера/OCR, `source_hash` манифеста. Для case-evidence spans пишутся `DocumentPage`/`DocumentSpan` и dual-write в `CaseEvidenceSpan`.
- **CONFIRMED (критический разрыв):** offsets не являются устойчиво доказуемыми относительно канонического текста из-за эвристического поиска позиций (`text.find(...)`) в `chunking.build_blocks`; при несовпадении поиск откатывается к `cursor`, что может дать неверные `char_start/char_end`.
- **CONFIRMED:** существует детерминированный `source_span_resolver.resolve_span()` (exact/normalized + reason/confidence/candidates), но он **не используется** в ingestion/chunking для подтверждения span; используется точечно в `case_evidence_trace`/`evidence_link_builder` (матчинг цитат факта/спана), а не для записи provenance извлечения.
- **CONFIRMED:** quote/source quote и модельный/генерируемый текст концептуально разведены в drafting-контрактах (`ClaimCitation.refs.quote`, `source_quote`, `needs_review`, `citation_status`), но фактическая привязка к реальному source text зависит от переданных карт `sources_by_evidence_id`/`evidence_by_id`; автоматической верификации против БД/хэша источника нет.
- **CONFIRMED:** проверка целостности источника (`verification/source_integrity.py`) делает только нормализованный substring-match по переданному словарю `sources: {name: text}`; нет проверки `document_id`, page, offsets, source hash/version.
- **CONFIRMED:** `document_versions.DocumentVersionRegistry` есть, но **in-memory only** и не подключён к DB/ingestion pipeline. В БД нет таблицы версий извлечённого текста; есть только поля manifest (`source_hash`, `document_version`, `extractor_version`, `ocr_version`, metadata versions) и metadata в span/evidence.
- **CONFIRMED:** дедуп/повторная загрузка в case-evidence ingestion привязана к `(case_id, source_hash)`; дубликат возвращается как существующий manifest (`duplicate=True`) без новой версии. Для другого содержимого создаётся новый manifest/document flow; явной цепочки superseded/active version для extracted text нет.

## 2) Область и метод

Проверены (код):
- Ingestion/extraction/chunking: `backend/app/ingestion/extract.py`, `backend/app/ingestion/ocr.py`, `backend/app/ingestion/chunking.py`, `backend/app/ingestion/pipeline.py` (импорт/контекст), `backend/app/services/case_evidence_ingestion.py`.
- Provenance/verification: `backend/app/verification/source_span_resolver.py`, `backend/app/verification/source_integrity.py`, `backend/app/verification/evidence_integrity.py` (использование в ingestion).
- Drafting citation/grounding: `backend/app/drafting/claim_grounding.py`, `backend/app/drafting/citation_contract.py`, `backend/app/drafting/evidence_context.py`.
- Versioning/reupload: `backend/app/services/document_versions.py`, `backend/app/services/case_evidence_trace.py`, `backend/app/services/evidence_link_builder.py`, `backend/app/services/evidence_links.py` (по ссылкам/usage).
- ORM/migrations: `backend/app/models/entities.py`, `backend/alembic/versions/20261007_1810_0c875f68a577_initial_schema.py`, `backend/alembic/versions/20261205_1704_8c79e5eefc4b_baseline_missing_orm_tables.py`, `backend/app/db/repositories.py`, `backend/app/db/case_evidence.py`.

Ограничения:
- Полный pytest не запускался.
- Реальные документы/PII не открывались и не цитировались.
- Поведение на реальных PDF/OCR артефактах не подтверждалось исполнением; только статический анализ.

## 3) Что уже работает (можно переиспользовать для CKB)

1. **Детерминированный resolver span-цитаты** — `backend/app/verification/source_span_resolver.py` (`resolve_span`, `SpanResolution`).
   - Поддерживает `exact`/`normalized` матч, возвращает `char_start/end`, `method`, `confidence`, `reason`, `candidates`.
   - Нормализация ограниченная и прозрачная (кавычки/пробелы/ё-е/casefold), offset mapping обратно в original haystack (`_build_normalized`).
   - Есть защита от ambiguous multi-match (`ambiguous_exact_match` / `ambiguous_normalized_match`).
   - Подходит как базовый примитив для CKB quote anchoring (при корректном выборе haystack/canonical text).

2. **Provenance-поля уже есть в схемах данных** (CONFIRMED):
   - `DocumentChunk`: `document_id/case_id/chunk_index/page/paragraph/character_start/character_end/anchor/text` (`entities.py:328-362`, initial migration).
   - `DocumentPage`: `manifest_id/case_document_id/page_number/page_label/text/text_hash/extraction_method/ocr_confidence/metadata_json` (`entities.py:943-966`).
   - `DocumentSpan`: `manifest_id/case_document_id/page_id/chunk_index/page_number/page_label/char_start/char_end/bbox/quote/text_hash/extractor_version/metadata_json` (`entities.py:968-995`).
   - `CaseEvidenceSpan`: ссылки на `document_id/manifest_id/page_id/span_id/chunk_id`, `page_number/char_start/char_end/quote/text_hash/extraction_method/confidence/status/metadata_json` (`entities.py:998-1032`).
   - `CaseFactEvidenceLink`/`CaseAmountEvidenceLink`: связь факт/сумма -> evidence span + `link_role/quote_match_status/confidence/metadata_json` (`entities.py:1045+`, baseline migration).

3. **Ingestion сохраняет page/offset metadata и версии обработчика** — `case_evidence_ingestion.py`.
   - `DocumentPage` rows содержат `char_start/char_end/offsets_available/bbox_available/versions` (`_build_page_rows`, ~1337-1411).
   - `DocumentSpan` rows содержат `chunk_index`, page, char offsets, quote slice (`[:2000]`), `text_hash`, `extractor_version`, metadata anchor/section/paragraph/offset flags (`_build_span_rows`, ~1412-1458).
   - Manifest metadata фиксирует `text_source` и versions (`extractor/ocr/provenance/embedding_model`) (`_version_metadata`, ~1159-1177; persist/finalize updates).

4. **Evidence integrity hook уже встроен в finalize** — `case_evidence_ingestion.py:770-938`.
   - Вычисляет `source_text_hash = compute_text_hash(extracted.text)`.
   - Формирует `source_version` из `source_hash + document_version + text_hash + extractor_version`.
   - Валидирует span rows через `validate_fragment` и пишет `integrity`/`source_version` в metadata span/evidence.
   - Понижает/помечает статус (`SOURCE_VERIFIED`/`REVIEW_REQUIRED`/`SOURCE_UNAVAILABLE`) в `CaseEvidenceSpan` при наличии verdict.

5. **Контракт цитирования/grounding для draft claims уже существует** — `drafting/citation_contract.py`, `drafting/claim_grounding.py`, `drafting/evidence_context.py`.
   - Есть формальная модель claim/ref IDs/status/needs_review.
   - Есть проверки существования ID, соответствия case/document, согласованности page/char offsets/quote с evidence объектом (внутри переданных карт).
   - `evidence_context` запрещает ссылки на ID вне переданного контекста (в т.ч. смешение case_id).

## 4) Дефекты / риски (по severity)

### CRITICAL

#### P-001 — Offsets чанков вычисляются через эвристический `text.find(...)`, возможен неверный provenance
- **Статус:** CONFIRMED
- **Где:**
  - `backend/app/ingestion/chunking.py:122-176` (`build_blocks`): позиция страницы ищется по `page.text[:80]` через `text.find(..., cursor)`, при miss -> `start = cursor`; позиция блока ищется по `raw_block[:60]`, при miss -> `block_start = position`.
  - `backend/app/ingestion/chunking.py:224-251`: chunk текст берётся как `text[buffer[0].char_start : buffer[-1].char_end]` и эти же offsets сохраняются в `Chunk`.
  - `backend/app/services/case_evidence_ingestion.py:635-681`: chunks из этого механизма сохраняются в `DocumentChunk` и затем в `DocumentSpan` (`_build_span_rows` использует `chunk.character_start/end`).
- **Почему критично:** provenance offsets могут указывать не на тот фрагмент (особенно при повторяющихся коротких префиксах, нестандартных разделителях, частичном несовпадении после нормализации/склейки). Это ломает доказуемость цитаты и трассировку факта к источнику.
- **Проявление/риск:** `source[start:end] == quote` может быть ложным даже для «родного» чанка; UI/верификация могут подсветить неверный участок.
- **Тест, который должен доказать исправление (предложение):**
  - Unit: `chunk_text()` на тексте с повторяющимися абзацами/одинаковыми префиксами и страницами с одинаковым началом; assert для каждого chunk `extracted.text[chunk.character_start:chunk.character_end] == chunk.text` (или эквивалент для канонического текста) и монотонность/корректность page mapping.
  - Unit: случай, где `raw_block[:60]` не находится из-за нормализационных расхождений, не должен silently fallback к неверному cursor (должен использовать детерминированный offset-tracking).

#### P-002 — Нет канонической, неизменяемой привязки `quote -> (doc_version, canonical_text_hash, offsets)` на момент извлечения
- **Статус:** CONFIRMED
- **Где:**
  - `DocumentChunk` хранит offsets/anchor, но не хранит `text_hash`, `source_version`, `manifest_id`, `page_id/span_id` (`entities.py:334-362`).
  - `DocumentSpan` хранит `text_hash` и `extractor_version`, но не хранит `source_hash`/`source_version`/версию нормализации (`entities.py:968-995`, `_build_span_rows` ~1412-1458).
  - `CaseEvidenceSpan` получает `source_version`/integrity в metadata только в finalize-path case-evidence ingestion (`case_evidence_ingestion.py:873-907`), не как обязательные поля схемы.
  - `document_versions.py` registry не используется для записи/разрешения версий в БД (поиск usage: только импорт `NORMALIZATION_VERSION/compute_text_hash` в `case_evidence_ingestion.py`).
- **Почему критично:** после переизвлечения/смены парсера/OCR нельзя строго доказать, против какой версии текста была валидна цитата; ссылки становятся «плавающими».
- **Тест, который должен доказать исправление (предложение):**
  - Integration: ingest -> сохранить span/quote -> переизвлечь тот же документ новой версией парсера/текста -> старый span остаётся разрешимым по своей версии (`source_version/text_hash`) и помечается stale только по правилам версии, а не теряется.

### HIGH

#### P-003 — Два разных механизма page offsets (extract vs chunking) не согласованы
- **Статус:** CONFIRMED
- **Где:**
  - `extract._extract_pdf` считает `page_offsets` по конкатенации `clean_text(page_text)` и `\n\n` (`extract.py:236-270`) и сохраняет в `ExtractedDocument.page_offsets`.
  - `chunking.build_blocks` игнорирует `ExtractedDocument.page_offsets` и заново ищет страницы через `text.find(page.text[:80], cursor)` (`chunking.py:122-139`).
  - OCR путь (`_apply_ocr`) также сам считает offsets (`extract.py:317-358`), но chunking снова пересчитывает поиском.
- **Риск:** расхождение page->char mapping между extraction и chunking; неверная страница/offset в provenance.
- **Тест, который должен доказать исправление (предложение):**
  - Unit: PDF-like `ExtractedDocument` с заранее заданными `pages/page_offsets` и повторяющимися началами страниц; chunking должен использовать переданные offsets (или эквивалентно детерминированно совпасть) и сохранять корректный `page`.

#### P-004 — Нормализация extraction разрушает связь с исходными координатами/байтами (OCR bbox/исходный layout не сохраняются)
- **Статус:** CONFIRMED
- **Где:**
  - `extract.clean_text()` удаляет невидимые символы, нормализует пробелы/переводы строк (`extract.py:567-583`); используется для PDF pages, HTML, JSON, DOCX assembled text.
  - OCR (`ocr.py`) возвращает только текст и confidence/метаданные страниц; bbox/word coordinates не извлекаются (`ocr.py:235-246`, `316-349`).
  - `DocumentSpan.bbox` поле есть (`entities.py:991`), но ingestion всегда пишет `bbox=None` и `bbox_available=False` (`case_evidence_ingestion.py:1438-1454`).
  - `DocumentPage.metadata_json` ставит `bbox_available=False` (`case_evidence_ingestion.py:1374-1393, 1401-1409`).
- **Риск:** невозможно программно восстановить точную позицию на исходном скане/странице PDF; provenance ограничен «очищенным текстом».
- **Тест, который должен доказать исправление (предложение):**
  - OCR fixture с известными координатами слов/блоков: ingestion должен сохранить bbox/координатную привязку на уровне span/page (или явно пометить отсутствие) и round-trip до UI/trace.

#### P-005 — `source_integrity` не проверяет provenance (offset/page/hash/version), только basename+substring
- **Статус:** CONFIRMED
- **Где:** `backend/app/verification/source_integrity.py`.
  - Поиск документа только по basename без регистра (`_basename`, `_find_document`, 126-144).
  - Проверка только `normalized_quote in normalized_source` (`147-188`).
  - Нет параметров/полей для `document_id`, `page`, `char_start/end`, `source_hash`, `version`.
- **Риск:** ложноположительное подтверждение (цитата найдена в другом документе с тем же basename или в другом месте), невозможность доказать точный span.
- **Тест, который должен доказать исправление (предложение):**
  - Unit: два источника с одинаковым basename/разными путями и разным содержимым -> проверка должна требовать устойчивый ID.
  - Unit: quote есть в тексте, но вне заявленного page/offset диапазона -> fail.
  - Unit: source hash/version mismatch -> fail/stale.

#### P-006 — Дедуп/реингест по hash не моделирует версии документа и не связывает старые/новые provenance
- **Статус:** CONFIRMED
- **Где:**
  - `case_evidence_ingestion.register_upload`: дедуп по `manifests.get_by_case_source_hash(case_id, digest)`; возвращает existing manifest + `duplicate=True`, без новой обработки/версии (`case_evidence_ingestion.py:162-206`).
  - Новый manifest создаётся с `document_version=1` всегда (`~222-229`), нет инкремента версий по «логическому документу/имени».
  - `persist` шаг: `find_by_sha256` и reuse existing document; иначе создаёт новый `CaseDocument` (`~593-633`).
  - `DocumentRepository.find_by_sha256` ищет по `sha256` (и case_id) без понятия version chain (`repositories.py:153-181`).
- **Риск:** нельзя отследить историю пере-загрузок изменённого документа как версий одного документа; при одинаковом имени/разном содержимом появляются несвязанные сущности; при одинаковом содержимом повторная загрузка полностью скрывается дедупом (даже если нужен новый контекст/метаданные).
- **Тест, который должен доказать исправление (предложение):**
  - Integration: загрузить файл v1, затем v2 (тот же filename, другой контент) -> обе версии доступны, provenance ссылается на конкретную версию.
  - Integration: повтор v1 -> идемпотентность без потери ссылки на версию и с явным duplicate linkage.

### MEDIUM

#### P-007 — `resolve_span` используется не для подтверждения извлечённых offsets, а offsets вообще не валидируются на match в ingestion
- **Статус:** CONFIRMED
- **Где:**
  - `resolve_span` определён в `verification/source_span_resolver.py`, но в ingestion pipeline не вызывается (по usage: только `evidence_link_builder.py`, `case_evidence_trace.py`).
  - В `case_evidence_ingestion._build_span_rows` offsets/quote просто копируются из chunk без проверки `source_text[start:end] == quote` (`1412-1458`).
  - Валидация в finalize использует `validate_fragment` (evidence_integrity), но это отдельный контур и результат хранится в metadata/status; сам chunk/span offsets не перепривязываются.
- **Риск:** система хранит «провенанс-поля», но не гарантирует их истинность на этапе извлечения.
- **Тест, который должен доказать исправление (предложение):**
  - Unit/integration: при несовпадении quote/offset resolver/validator должен либо перепривязать span к подтверждённому диапазону, либо пометить `REVIEW_REQUIRED/UNVERIFIABLE` и не выдавать как confirmed.

#### P-008 — Citation/grounding проверяет согласованность только внутри переданных объектов, без криптографической привязки к источнику
- **Статус:** CONFIRMED
- **Где:**
  - `claim_grounding.py` сравнивает quote с `source_text` из `sources_by_evidence_id`/`evidence_by_id` (`_source_for_evidence`, `_ground_one_claim`) — без hash/version документа.
  - `citation_contract.py` проверяет совпадение quote/offset/page с evidence object, но не с оригинальным документом/версией (`_validate_ref`).
  - `evidence_context.py` валидирует только допустимость ID в контексте.
- **Риск:** подмена содержимого source map на уровне приложения может пройти как «supported», если внутренняя консистентность соблюдена.
- **Тест, который должен доказать исправление (предложение):**
  - Unit: grounding должен падать/требовать review при `source_hash`/`text_hash` mismatch между evidence и актуальной версией документа.

#### P-009 — `DocumentSpan.quote` обрезается до 2000 символов, а offsets указывают на полный chunk
- **Статус:** CONFIRMED
- **Где:** `case_evidence_ingestion._build_span_rows` (`quote = text[:2000]`, но `char_start/char_end` берутся из полного chunk) (`1435-1450`).
- **Риск:** quote и offsets описывают разные диапазоны; восстановление точной цитаты по offsets даст текст длиннее quote, а по quote нельзя проверить полный span.
- **Тест, который должен доказать исправление (предложение):**
  - Unit: для chunk > 2000 символов либо quote должен соответствовать offsets, либо offsets/quote должны быть нормализованы согласованно (например, явный `quote_truncated` + отдельные поля полного диапазона).

#### P-010 — `CaseEvidenceSpan` dual-write из ingestion не несёт source_version/text_hash/offset provenance в явных полях
- **Статус:** CONFIRMED
- **Где:** `case_evidence_trace.dual_write_ingestion_spans()` создаёт rows с `quote/text_hash/page/char_start/end` и metadata (`chunk_index/extractor_version/manifest_id`), но без `source_version`, без `document_version`, без integrity полей (`case_evidence_trace.py:761-820`).
  - В ingestion finalize потом делается отдельный проход по `CaseEvidenceSpan` и дозаполняется metadata `source_version`/`integrity` при совпадении `chunk_index` (`case_evidence_ingestion.py:845-907`).
- **Риск:** хрупкая двухфазная схема (зависит от пост-обновления по `chunk_index`); возможна потеря метаданных при частичном сбое/изменении потока.
- **Тест, который должен доказать исправление (предложение):**
  - Integration: имитировать сбой после dual-write до metadata enrichment -> записи должны оставаться явно `unverified`/без ложного verified статуса и быть пригодны к дозаполнению идемпотентно.

### LOW

#### P-011 — `source_span_resolver.resolve_span` возвращает offsets относительно переданного haystack, а не документа/страницы целиком
- **Статус:** CONFIRMED (ограничение API)
- **Где:** `source_span_resolver.py:223-238` (докстринга: «Offsets are returned relative to the searched text»), выбор haystack = `page_text or source_text` (`247`).
- **Риск:** вызывающий код может ошибочно сохранить page-relative offset как document-relative.
- **Тест, который должен доказать исправление (предложение):**
  - Unit: resolver с `page_text` должен возвращать offset в page_text; адаптер CKB должен конвертировать в document-level offset с проверкой границ страницы.

#### P-012 — Evidence link matching использует quote containment без проверки page/offset контекста
- **Статус:** CONFIRMED
- **Где:** `case_evidence_trace.resolve_fact_evidence_links()` ищет совпадение `resolve_span(span.quote, fact_quote)` по всем span дела и принимает только уникальный match (`case_evidence_trace.py:496-523`).
  - Нет фильтра по документу/странице/близости/версии источника, кроме case_id на выборке spans.
- **Риск:** при повторяющихся формулах/фразах возможны ложные non-links (ambiguous) или будущие ложные links при ослаблении условия уникальности.
- **Тест, который должен доказать исправление (предложение):**
  - Unit: одинаковая цитата в двух документах/страницах -> результат `ambiguous`/needs_review, не auto-link без контекста.

## 5) Ответы на ключевые вопросы аудита

### 5.1 Устойчивость `document_id`, `page`, `char_start`, `char_end`, `paragraph_id`
- **`document_id`:** частично устойчив. `CaseDocument.id` есть и используется в chunks/spans links (`entities.py:273+`, ingestion persist). Но version chain отсутствует; один и тот же «логический» документ при изменённом содержимом получает другой/новый документный поток неявно.
- **`page`:** хранится в `DocumentChunk.page`, `DocumentSpan.page_number/page_label`, `CaseEvidenceSpan.page_number/page_label`; в PDF/OCR берётся из номера страницы extraction (`extract.py`, chunking `page_for`). Устойчивость зависит от корректности page segmentation и offset mapping.
- **`char_start/char_end`:** сохраняются в chunks/spans/evidence spans, но вычисление в chunking эвристическое (P-001/P-003) => не гарантировано устойчиво/точно.
- **`paragraph_id`:** отдельного стабильного ID нет. Есть `paragraph` (номер) в `DocumentChunk` и `metadata_json.paragraph` в span rows; номер зависит от разбиения `build_blocks` по `\n\n` и пропуску heading (`chunking.py:145-176`). Не является глобально устойчивым идентификатором.

### 5.2 Где выполняется normalization и к какому тексту относятся offsets
- **Extraction normalization:** `extract.clean_text()` (удаление invisible chars, нормализация whitespace/newlines) вызывается для PDF page text, OCR cleaned text, DOCX assembled text, HTML/JSON result (`extract.py:247,309,453,478,498,567-583`).
- **OCR normalization:** OCR engine возвращает текст; `case_evidence_ingestion` перед OCR-страницы в cleaned form (`_apply_ocr` делает `clean_text(page.text)`), дополнительно Tesseract path схлопывает пробелы (`ocr.py:317`).
- **Chunking:** работает по уже извлечённому `text` и `pages[].text` (cleaned), строит offsets поиском по этому тексту (`chunking.py:118-176`).
- **Span resolver:** отдельная нормализация для сравнения (`source_span_resolver._normalize_char/_build_normalized`) не меняет исходник; offsets возвращаются в координатах исходного переданного haystack.
- **Source integrity:** нормализует только для сравнения (`source_integrity._normalize_text`), не возвращает offsets.

**Вывод (CONFIRMED):** offsets в chunks/spans относятся к **очищенному/склеенному extracted text**, а не к исходным байтам файла и не к координатам OCR layout. Для PDF это текст после `pypdf.extract_text()` + `clean_text()` и join `\n\n`.

### 5.3 Можно ли программно восстановить точную цитату `source[start:end] == quote`
- **В теории по модели данных:** да, поля есть (`char_start/end`, `quote/text`).
- **Фактически сейчас:** **не гарантировано**.
  - Chunking может сохранить неверные offsets при fallback поиска (P-001).
  - Span quote в ingestion режется до 2000 символов, а offsets — полного chunk (P-009).
  - Для normalized-match в resolver инвариант exact equality для исходной quote не обещается (и это нормально), но тогда нужна явная фиксация canonical matched span.
  - Для OCR/сканов нет координатного восстановления на изображении.

### 5.4 Учитываются ли OCR coordinates / page mapping
- **Page mapping:** частично да (page numbers, page offsets metadata в page rows; page_number в spans/chunks).
- **OCR coordinates/bbox:** нет (CONFIRMED). `bbox` всегда `None` при построении span rows; OCR даёт confidence/avg confidence/warnings, но не bbox (`ocr.py`, `case_evidence_ingestion._build_span_rows/_build_page_rows`).

### 5.5 Различаются ли source quote и model-generated summary
- **В drafting контрактах:** да, модель данных различает `text` claim и `refs.quote/source_quote` (`citation_contract.py:98-169`), а также статусы/needs_review.
- **В grounding:** проверка сравнивает `ref.quote` с source text evidence (`claim_grounding.py:420-512`) и не подменяет quote summary-текстом.
- **В evidence extraction/linking:** `CaseFact.legacy_source` может содержать quote/excerpt/text из fact registry; `CaseEvidenceSpan.quote` хранит текст span. Разделение есть, но семантика `quote` в разных сущностях не унифицирована единым контрактом CKB (риск путаницы при будущих доработках).
- **Source integrity:** проверяет только переданную quote строку, не отличает происхождение (человек/модель) — это задача вызывающего слоя.

### 5.6 Проверяется ли source hash/version
- **Частично (case-evidence ingestion):** да, в metadata/процессе finalize считаются `text_hash` (`compute_text_hash`) и `source_version` (комбинация source_hash + document_version + text_hash + extractor_version) (`case_evidence_ingestion.py:773-805`).
- **В хранимых ORM полях как first-class contract:** нет единой обязательной схемы. `DocumentManifest` хранит `source_hash/document_version/extractor_version/ocr_version`, но не `text_hash/source_version` отдельными колонками. `DocumentSpan/CaseEvidenceSpan` не имеют колонок source_version/hash.
- **В source_integrity / citation_contract / claim_grounding:** проверка hash/version отсутствует.
- **DocumentVersionRegistry:** считает/хранит версии в памяти, но не персистится и не участвует в runtime DB path.

### 5.7 Как обрабатываются повторно загруженные/изменённые документы
- **Case-evidence ingestion:** дедуп по `(case_id, source_hash)` в manifest; duplicate -> возвращается существующий manifest/job=null/duplicate=True (`case_evidence_ingestion.register_upload`). Новый upload с тем же содержимым не создаёт новую версию.
- **Изменённое содержимое (другой hash):** новый manifest (новый ID) создаётся; document создаётся/переиспользуется по `sha256` в пределах case (`find_by_sha256`), chunks/pages/spans пишутся по manifest/document пути. Но нет явной связи "новая версия того же документа".
- **Storage:** исходник сохраняется в content-addressed путь `case_id/sha256__filename` (`storage/case_files.py`), что хорошо для дедупа по содержимому, но не решает version lineage.

### 5.8 Сохраняются ли версии извлечённого текста
- **Нет отдельной DB-истории версий extracted text (CONFIRMED).**
- `CaseDocument.text` хранит текущий извлечённый текст документа (перезаписываемая модель по документу).
- `DocumentPage.text` хранится по manifest и заменяется для manifest (`replace_for_manifest`), но manifest сам дедуплицируется по source_hash.
- `DocumentSpan.quote/text_hash` привязаны к manifest/span ingestion, но нет версии нормализации/исходного текста как сущности и нет цепочки старых/новых извлечений одного логического документа.
- `document_versions` есть только как in-memory utility.

## 6) Матрица подтверждения полей provenance (ORM/миграции)

| Сущность | Поля provenance / версии | Подтверждение | Комментарий |
|---|---|---|---|
| `CaseDocument` | `filename, document_type, mime_type, page_count, text, metadata, sha256` | `entities.py:266-326`, initial migration `case_documents` | Нет `source_version`, нет `text_hash`, нет ссылки на manifest/version chain. |
| `DocumentChunk` | `document_id, case_id, chunk_index, page, paragraph, character_start, character_end, anchor, text` | `entities.py:334-362`, initial migration `document_chunks` | Нет hash/version/extractor metadata. |
| `DocumentManifest` | `source_hash, file_size, status, is_duplicate, document_version, extractor_version, ocr_version, embedding_model, metadata_json, case_document_id` | `entities.py:867-895`, baseline migration | Есть базовые version fields, но нет `text_hash` колонки; `document_version` не инкрементируется. |
| `DocumentPage` | `manifest_id, case_document_id, page_number, page_label, text, text_hash, extraction_method, ocr_confidence, metadata_json` | `entities.py:943-966`, baseline migration | Offset/bbox только в metadata (флаги/значения), не отдельные колонки. |
| `DocumentSpan` | `manifest_id, case_document_id, page_id, chunk_index, page_number, char_start/end, bbox, quote, text_hash, extractor_version, metadata_json` | `entities.py:968-995`, baseline migration | Нет source_version/source_hash/document_version. |
| `CaseEvidenceSpan` | `document_id, manifest_id, page_id, span_id, chunk_id, page_number, char_start/end, quote, text_hash, extraction_method, confidence, status, metadata_json` | `entities.py:998-1032`, baseline migration | Хорошая связность ID, но version/hash provenance в metadata, не в контрактных колонках. |
| `CaseFact` | `evidence_span_ids`, `legacy_source`, `source`, `status`, `confidence` | `entities.py:1035+`, baseline migration | Ссылка на evidence IDs есть, но не на canonical source version/offset напрямую. |
| `CaseFactEvidenceLink` | `fact_id, evidence_span_id, link_role, quote_match_status, confidence, metadata_json` | `entities.py:1045+`, baseline migration | Полезно для CKB explainability; нет source_version колонок. |

## 7) Что можно переиспользовать для CKB (практически)

- **Reuse as-is (с оговорками):** `verification/source_span_resolver.resolve_span()` как детерминированный matcher цитаты -> span candidate (добавить адаптер page/doc offset).
- **Reuse as data contracts:** ORM IDs/связи `CaseDocument/DocumentPage/DocumentSpan/CaseEvidenceSpan/CaseFactEvidenceLink`.
- **Reuse with hardening:** `case_evidence_ingestion` metadata версияции (`_version_metadata`, `source_version` в finalize) и integrity hook (`validate_fragment`) как прототип CKB provenance envelope.
- **Reuse partially:** `citation_contract` / `claim_grounding` / `evidence_context` для проверки ссылочной целостности и запрета out-of-context citations; расширить на hash/version/canonical text.

## 8) Рекомендуемые доказательные тесты для будущего фикса (не реализовывать сейчас)

1. `test_chunk_offsets_roundtrip_exact` — каждый chunk: `canonical_text[start:end] == chunk.text`.
2. `test_chunk_offsets_stable_with_duplicate_prefixes` — повторяющиеся начала страниц/абзацев не ломают offsets/page.
3. `test_pdf_page_offsets_single_source_of_truth` — chunking использует тот же page-offset map, что extraction.
4. `test_ocr_provenance_has_page_and_status_without_fake_bbox` — OCR без bbox явно помечается; при наличии bbox сохраняется.
5. `test_source_integrity_requires_stable_id_and_span` — basename недостаточен; проверка по document/version/page/offset/hash.
6. `test_manifest_reupload_same_hash_idempotent_version_linked` — повторная загрузка того же содержимого.
7. `test_manifest_reupload_changed_content_creates_new_version` — изменённый файл получает новую version lineage.
8. `test_span_quote_not_truncated_mismatch_offsets` — согласованность quote и offsets.
9. `test_grounding_fails_on_source_hash_mismatch` — stale/mismatch source version.
10. `test_case_evidence_trace_link_ambiguous_same_quote` — неоднозначные цитаты не автолинкуются.

## 9) UNKNOWN / не подтверждено

- **UNKNOWN:** фактическое поведение на реальных PDF/DOCX/сканах из кейсов (не запускались ingestion/verification на данных).
- **UNKNOWN:** полнота и корректность `app.verification.evidence_integrity.validate_fragment` (файл не анализировался детально в этом отчёте; видно только использование).
- **UNKNOWN:** есть ли другие runtime-пути записи provenance помимо `case_evidence_ingestion` (например, legacy `ingestion/pipeline.py` в прод-контуре) — требует трассировки роутов/воркеров.
- **UNKNOWN:** насколько `CaseEvidenceSpan.status/source_version` используется потребителями (UI/API/верификация) для блокировки stale citations.
- **UNKNOWN:** поведение в PostgreSQL/SQLite на реальных миграциях и наличие drift между ORM и фактической БД в окружении (миграции просмотрены статически).

## 10) Итог по риску для CKB

Текущая база даёт полезные строительные блоки (ID-связи, span resolver, частичная version metadata), но **не обеспечивает строгую доказуемость provenance end-to-end**. Для CKB потребуется единый канонический контракт: `document_version + canonical_text_hash + page + char_start/end (+bbox когда есть) + quote_hash`, с проверкой на запись и на чтение, и строгой версионностью переизвлечений.
