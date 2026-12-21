# CKB Wiki Rendering/Publication Audit

> **Superseded audit.** Current implementation: `backend/app/services/ckb/`.


Дата: 2026-12-06
Область: read-only аудит существующего renderer/export кода для возможного переиспользования в детерминированном CKB Wiki (Markdown snapshot publication).
Ограничения: без изменений кода, без git/сети, без полного pytest, без PII. Markdown-search feasibility не дублируется (см. `docs/audit/CKB_MARKDOWN_SEARCH_FEASIBILITY.md`).

## Легенда

- CONFIRMED — подтверждено кодом/файлом с `path:line`.
- HYPOTHESIS — обоснованное предложение, но в репозитории не реализовано/не проверено запуском.
- UNKNOWN — нет подтверждения в изученных файлах; требуется отдельная проверка.

## 1. Что есть сейчас (renderer/export surface)

### 1.1 DOCX export (детерминированный, шаблонный)

- CONFIRMED: `backend/app/services/export_docx.py:1-182` реализует детерминированную сборку DOCX через `python-docx` (`export_docx`, строки 102-182). Вход: `title`, `text`, `case_number`, `court`, `document_kind`, `sections`; выход: `bytes` (`io.BytesIO`, 180-182).
- CONFIRMED: форматирование фиксировано константами/функциями: шрифт Times New Roman 14 pt (`FONT`, `SIZE`, 27-28), поля/интервалы/абзац (`_set_paragraph`, 48-58; `_configure_section`, 74-83), нумерация страниц PAGE field (`_add_page_number`, 61-71), заголовок по эвристике uppercase (`_is_heading`, 86-96).
- CONFIRMED: два режима рендера: по секциям `sections[]` (name/text) или fallback по строкам `text` с эвристикой заголовка (141-177). В конец всегда добавляется дисклеймер «Проект подготовлен ИИ…» (166-177).
- CONFIRMED: HTML/Markdown escaping не применяется, т.к. вывод не HTML/MD, а DOCX paragraph runs; пользовательский текст попадает как `run.text` (`p.add_run(...)`, 132-165). Это безопасно для DOCX-инъекций скриптов, но не является HTML sanitizer.

### 1.2 Export gate (блокировки перед экспортом)

- CONFIRMED: `backend/app/services/export_gate.py:10-27` блокирует экспорт при `p0_count > 0` или `is_stale` (кроме `mode == "draft"`). Ошибка — `ExportBlockedError` с сообщением для 409.
- CONFIRMED: маршрут экспорта черновика применяет gate перед генерацией DOCX: `backend/app/api/routes/drafts.py:944-1005` (`/drafts/{draft_id}/export-docx`, mode по умолчанию `draft`, строки 944-990). P0 считается по CRITICAL issues из последней verification + `broken_numbers(text)` (977-988). Для DOCX берутся `latest.text` и опционально `latest.sections/citations` (957-967, 992-995).
- CONFIRMED: есть отдельный generic render endpoint `POST /api/documents/render` (`backend/app/api/routes/core.py:86-113`), который принимает произвольные `title/text/case_number/court/document_kind` и напрямую вызывает `export_docx` без `assert_export_allowed` и без case-bound verification.

### 1.3 Draft template/skeleton (детерминированные формы)

- CONFIRMED: `backend/app/services/draft_template.py:1-252` содержит детерминированные regex-чеклисты наличия обязательных элементов (`_CHECKLISTS`, 13-97), `check_draft()` (100-130), текстовые skeleton-шаблоны (`_SKELETONS`, 133-227) и `draft_skeleton()` (230-252).
- CONFIRMED: это проверка/скелет по строковым шаблонам, не Markdown wiki renderer и не HTML renderer. Результат — plain text / structured signal (`note: "structured signal; not a legal determination"`, 129).

### 1.4 Draft/claim deterministic rendering (structured text)

- CONFIRMED: `backend/app/drafting/sections.py:1-150` — чистая функция переразметки отредактированного текста по прежним section headings (`resplit_sections`, 92-150). Поведение детерминировано: ищет точные uppercase-заголовки (`_slice_by_headings`, 65-89), при невозможности сопоставления возвращает один раздел `edited` с `needs_review=True` (108-124, 131-146).
- CONFIRMED: `backend/app/drafting/claim_render.py:1-231` рендерит `ClaimModel` в текст детерминированно, без LLM (`render_claim`, 42-89). Возвращает `RenderedClaim(text, sections, findings, p0_count)`; секции имеют стабильные ключи (`header/plaintiff/defendant/price/title/factN/legal_basis/preamble/request_head/request/total/attachments/signature`, 45-70).
- CONFIRMED: `claim_render` включает дисклеймер не добавляет; дисклеймер добавляется DOCX export слоем (`export_docx.py:167-177`). Это важно для разделения «контент» vs «канал публикации».

### 1.5 Draft output contract / citations

- CONFIRMED: `backend/app/drafting/draft_output_schema.py:1-330` задает строгий Pydantic-контракт для LLM draft output (`DraftAnswer`, 213-277; `answer_json_schema`, 291-293; `validate_draft_answer`, 311-330). Extra поля запрещены (`extra="forbid"` в моделях), строки нормализуются.
- CONFIRMED: `backend/app/drafting/citation_contract.py:1-452` валидирует claim citations против facts/evidence/documents maps (`validate_claim_citations`, 395-452), проверяет существование ID, принадлежность case, соответствие quote/page/offsets (`_validate_ref`, 196-327).
- CONFIRMED: `backend/app/agents/draft_agent.py` формирует секции/цитаты и хранит provenance-поля (`SectionDraft` включает key/name/text/citations/needs_review/gaps/model/prompt/completion/generation_status/raw_response, 150-199; `DraftResult.sources()` нормализует citation base, 244-269).

### 1.6 Хранение версий/артефактов (существующие паттерны)

- CONFIRMED: версии черновика хранятся в БД (`DraftVersion.text/author/comment/citations`, `backend/app/models/entities.py:459-489`), уникальность `(draft_id, version)` (483-485). `citations` — JSON list.
- CONFIRMED: файловое хранение оригиналов делает безопасную нормализацию имени и atomic write (`tmp.write_bytes` + `replace`) в `backend/app/storage/case_files.py:55-91`; путь проверяется на traversal (`resolve`, 94-107).
- CONFIRMED: `backend/app/services/document_versions.py:1-219` дает in-memory fingerprint/versioning по `source_hash/text_hash/parser/ocr/normalization_version` (`compute_text_hash`, 49-56; `DocumentVersion.fingerprint`, 75-88; registry `register/latest/resolve/is_stale`, 115-219). Это не publisher Wiki, но есть паттерн детерминированной версии контента.
- CONFIRMED: `backend/app/services/legal_snapshot.py:1-387` использует manifest hash (`_snapshot_manifest`, 31-42), детерминированный `snapshot_id = local-laws-{manifest_hash[:16]}` (53), идемпотентный upsert/skip при уже существующем snapshot (197-206, 350-385), фиксирует `retrieved_at`, `coverage_stats`, `limitations`, `metadata` (135-171, 319-385).

### 1.7 Frontend/export surface

- CONFIRMED: frontend не содержит отдельного `*export*` файла (`Get-ChildItem frontend/src -Recurse -Filter *export*` — пусто). Экспорт инициируется через API endpoint из backend routes (см. 1.2).
- UNKNOWN: есть ли UI-кнопка экспорта в конкретных frontend компонентах (по имени файла не найдено; содержимое UI не сканировалось глубоко).

## 2. Оценка по требованиям CKB Wiki

### 2.1 Что можно переиспользовать для детерминированного Markdown

- CONFIRMED (переиспользуемые паттерны):
  - Детерминированная сборка документа из структурированных секций (`export_docx.py:141-165`; `claim_render.py:42-89`) — переносима на Markdown renderer как чистая функция `model/sections -> markdown`.
  - Детерминированная нормализация/пересборка секций (`drafting/sections.py:92-150`).
  - Контракт structured output + валидация (`draft_output_schema.py`, `citation_contract.py`) как входной gate перед материализацией wiki-страницы.
  - Контент-хеширование/manifest/snapshot identity (`document_versions.py:36-56,75-88`; `legal_snapshot.py:31-53,135-171`).
  - Atomic file write и safe path resolve (`storage/case_files.py:78-107`).
  - Export/generation gate идея (`export_gate.py:10-27`, `drafts.py:973-990`) — для publish gate CKB.

- HYPOTHESIS: для CKB Wiki лучше добавить отдельный чистый модуль типа `services/wiki_render_markdown.py` (без LLM, без DB), а `export_docx.py` оставить DOCX-адаптером. Причина: текущий DOCX renderer смешивает представление и неподходящую для Markdown/HTML семантику (абзацы Word), но логика “title + sections + disclaimer + metadata block” переиспользуема.

- UNKNOWN: есть ли в репозитории уже согласованный формат CKB Wiki страниц (front matter/имена файлов/таксономия) — в `docs/audit` есть CKB_* аудиты, но не найдено реализации renderer/publisher.

### 2.2 Stable IDs / backlinks / источники на каждой странице

- CONFIRMED (существующие ID/ссылочные примитивы):
  - Draft/DraftVersion имеют UUID + версию (`models/entities.py:423-488`), version уникальна в draft (`ix_versions_draft_version`, 483-485).
  - Citation contract оперирует `claim_id/fact_id/evidence_id/document_id/page/quote/offsets` (`drafting/citation_contract.py:76-151`).
  - Draft output schema допускает `section_id`, `claim_id`, `citation.document_id/page/quote/start/end/evidence_id` (`draft_output_schema.py:96-211`).
  - DocumentVersion дает стабильный fingerprint от нормализованного содержимого (`services/document_versions.py:75-88`).

- HYPOTHESIS (рекомендуемая схема для CKB Wiki, не реализовано):
  - `page_id`: стабильный детерминированный ID от канонического ключа сущности, например `ckb:{case_id}:{entity_type}:{canonical_key}` -> sha256/ulid-like slug (но только детерминированно).
  - `snapshot_id`: `wiki-{manifest_hash[:16]}` по аналогии с legal snapshot (`legal_snapshot.py:53`).
  - `source_ref`: на каждой странице обязательный блок “Источники” со списком `{document_id, version_id/source_hash, page, quote_span?, evidence_id?, claim_id?}`; для фактов/утверждений без source span рендерить явный маркер `ТРЕБУЕТ ПРОВЕРКИ`.
  - Backlinks: генерировать детерминированно из обратного индекса (`target_page_id -> sorted(source_page_id, anchor_id)`), не из LLM.

- UNKNOWN: в текущих stored citations DraftVersion нет гарантированного `document_id` (в export/API используется `sections/citations` как list, а `DraftResult.sources()` работает со строками citation base; `drafts.py:963-967`, `draft_agent.py:244-269`). Для CKB Wiki потребуется нормализация ссылок в структурированный формат.

### 2.3 Escaping пользовательского текста, запрет HTML/JS/iframe/автоссылок

- CONFIRMED: текущий DOCX renderer не эскейпит HTML/Markdown, потому что не генерирует HTML/Markdown (`export_docx.py:156-165` пишет plain text в DOCX run). Для CKB Markdown/HTML это недостаточно.
- CONFIRMED: в ingestion есть sanitization для prompt-injection (`backend/app/ingestion/injection.py` упоминается в baseline; факт наличия файла подтвержден перечнем `app/ingestion`), но это не HTML sanitizer для публикации.

- HYPOTHESIS (обязательные правила для CKB Wiki renderer):
  - Рендерить только детерминированный Markdown из trusted builder; не пропускать сырой HTML.
  - Эскейпить пользовательский текст перед вставкой в Markdown (минимум: `\`, backticks, `[]()#*_<>|`, HTML-sensitive `<>&"`), и/или использовать код-блоки/inline-code только где безопасно.
  - Запретить raw HTML блоки/inline (`<script>`, `<iframe>`, `<img onerror>`, `javascript:`) — валидатор выходного Markdown/AST.
  - Автоссылки отключить на уровне рендера/пост-валидации: не превращать произвольные URL в активные ссылки, кроме разрешенного allowlist-схем (`https:`/`http:`) и только из нормализованных source metadata; `javascript:`, `data:`, `file:` запрещать.
  - Любые поля, не прошедшие валидацию, публиковать как текстовый literal/placeholder, а не как ссылку/HTML.

- UNKNOWN: какой Markdown renderer/viewer будет использоваться для чтения CKB Wiki (GitHub-like, internal UI, static site). От этого зависит финальная модель escaping (Markdown-only vs Markdown+HTML sanitizer).

### 2.4 Snapshot/version directory, checksum, atomic publish, CURRENT pointer, rollback

- CONFIRMED (переиспользуемые паттерны): manifest hash + snapshot_id + idempotent upsert (`legal_snapshot.py:31-53,197-206,350-385`); atomic file replace (`case_files.py:88-90`); version fingerprint (`document_versions.py:75-88`).
- CONFIRMED: текущего wiki publisher/CURRENT pointer/rollback в изученных файлах нет.

- HYPOTHESIS (безопасная публикационная схема, локальная FS):
  1. Собирать snapshot в staging dir: `.../wiki/.staging/<snapshot_id>/...` (полный детерминированный набор страниц + `manifest.json`).
  2. `manifest.json` содержит: `snapshot_id`, `created_at_utc`, `source_snapshot_ids[]`, `page_count`, `files[]` с `path`, `sha256`, `bytes`, `page_id`, `content_type`.
  3. checksum: SHA-256 по нормализованному содержимому файла (LF, UTF-8, без случайных timestamps в теле); manifest hash считается по канонически отсортированному списку записей.
  4. Atomic publish: после полной записи staging выполнить `os.replace(staging_dir, snapshots_dir/<snapshot_id>)` в пределах одного FS; затем atomically обновить `CURRENT` pointer.
  5. `CURRENT` pointer: отдельный файл `.../wiki/CURRENT` с именем snapshot_id; запись через temp+rename (`CURRENT.tmp` -> `CURRENT`).
  6. Rollback: переключить `CURRENT` на предыдущий валидный snapshot_id из `HISTORY`/manifest index; не удалять текущий snapshot до подтверждения.
  7. Никогда не писать прямо в опубликованный snapshot; публикация только через новый immutable snapshot dir.

- Риски реализации (HYPOTHESIS): Windows/разные FS могут ломать atomic rename across volumes; нужна same-volume staging. Также нужно исключить частично опубликованный snapshot при сбое до CURRENT switch.

### 2.5 Read-only enforcement для query/consumer

- CONFIRMED: в коде нет CKB query/consumer слоя. Есть только общие паттерны API routes (`backend/app/api/routes/*`) и сервисы.
- CONFIRMED: export endpoints сейчас выполняют запись/чтение в рамках существующей логики; `/drafts/{id}/export-docx` читает draft/version/case и проверяет gate (`drafts.py:944-990`), но не публикует wiki snapshot.

- HYPOTHESIS (enforcement для будущего CKB Wiki consumer):
  - Query API должен использовать только read operations: читать `CURRENT`, затем manifest и файлы snapshot; никаких write/replace/delete.
  - Отдельный publisher/job имеет единственное право писать в `wiki/.staging` и `wiki/snapshots` и обновлять `CURRENT`.
  - В коде разделить интерфейсы: `WikiSnapshotReader` (read-only) vs `WikiPublisher` (write). Consumer зависит только от reader.
  - HTTP слой: query endpoints только GET; publish/build endpoints отсутствуют в public API или защищены отдельным internal/admin флагом и не вызываются LLM tool path.
  - FS permissions/process boundary (операционно): read-only mount/ACL для consumer процесса. (UNKNOWN в текущем repo, требует ops-реализации.)

### 2.6 Детерминизм (сортировки, timestamps, локали)

- CONFIRMED источники недетерминизма/вариативности в текущем стеке:
  - DOCX page number field зависит от viewer/Word пересчета поля (`export_docx.py:61-71`) — bytes DOCX могут быть стабильны, но отображаемый номер страницы определяется рендерером.
  - `export_docx` не вставляет timestamp, но имя файла в API зависит от номера дела (`drafts.py:999-1000`) — детерминировано при том же input.
  - `legal_snapshot.py` пишет `retrieved_at=datetime.now(UTC)` и `created/updated` через DB defaults/upsert (`legal_snapshot.py:158-171, 319-345`) — не детерминировано по времени.
  - `DocumentVersion.register` по умолчанию ставит `created_at=_utcnow()` (`document_versions.py:136-157`).
  - `DraftVersion.created_at`/DB timestamps зависят от времени создания записи (`models/entities.py:459+`, TimestampMixin).
  - Порядок секций в draft agent определяется шаблоном/маршрутом и данными (`agents/draft_agent.py`, section builders) — детерминизм зависит от upstream данных.

- HYPOTHESIS (для CKB Wiki): детерминизм должен определяться как “одинаковый входной snapshot + одинаковый builder version => байт-в-байт идентичный Markdown/manifest”. Для этого:
  - сортировать страницы, секции, ссылки, backlinks, теги, source refs лексикографически по стабильному ключу;
  - фиксировать `builder_version` и `schema_version` в manifest;
  - не включать wall-clock timestamps в содержимое страниц; если нужен timestamp, хранить его отдельно в metadata публикации и исключать из content hash или фиксировать как входной параметр;
  - нормализовать newlines (`\n`), UTF-8, Unicode NFC/NFKC правило выбрать одно и зафиксировать;
  - не использовать locale-dependent formatting для дат/чисел; использовать ISO-8601 и заранее определенный формат.

- UNKNOWN: требуется ли в CKB wiki человекочитаемая “дата публикации” внутри страницы (это конфликтует с byte-identical determinism, если не задавать её как вход).

## 3. Риски

| Риск | Severity | Основание | Рекомендация |
|---|---|---|---|
| Нет Markdown/HTML sanitizer/renderer для wiki | High | Экспорт есть только в DOCX (`export_docx.py:1-182`), escape для MD/HTML отсутствует | CONFIRMED/HYPOTHESIS: сделать отдельный deterministic Markdown renderer + validator запрета raw HTML/JS/URL schemes |
| Generic `/api/documents/render` обходит export gate | High | `core.py:86-113` вызывает `export_docx` без `assert_export_allowed`/verification | CONFIRMED: не использовать этот путь для CKB publish; для CKB ввести отдельный gated publisher |
| Ссылки/цитаты в draft часто строковые, не структурированные ID | Medium | `DraftResult.sources()` нормализует строку citation (`draft_agent.py:244-269`), export принимает sections как list | CONFIRMED: перед wiki materialization нормализовать citations в structured refs (`document_id/page/quote/evidence_id`) |
| Нестабильные timestamps в snapshot/version metadata | Medium | `legal_snapshot.py:158-171`, `document_versions.py:136-157` используют текущее время | HYPOTHESIS: разделить content hash и publish metadata; timestamps передавать как вход/metadata |
| Частичная публикация при сбое записи | Medium | Текущих snapshot publish/CURRENT механизмов нет | HYPOTHESIS: staging + manifest + atomic rename + CURRENT.tmp->CURRENT |
| Path traversal/небезопасные имена файлов | Medium | Уже учтено для uploads (`case_files.py:55-107`) | CONFIRMED pattern to reuse: safe filename + resolve внутри root |
| Локаль/форматирование дат/чисел дадут дрейф | Low/Medium | В render-коде есть ручное форматирование дат/сумм (`claim_render.py`, `money` helpers) | HYPOTHESIS: зафиксировать единый форматтер и canonical serialization |
| DOCX page count/визуальный layout не битово-стабилен в viewer | Low | PAGE field вычисляется Word (`export_docx.py:61-71`) | CONFIRMED: не использовать DOCX как критерий wiki byte-determinism |

## 4. Тесты стабильности (предлагаемые)

- HYPOTHESIS (unit, детерминизм): один и тот же входной CKB model -> одинаковый Markdown bytes и одинаковый `manifest_hash` (2+ прогона).
- HYPOTHESIS (unit, порядок): перестановка входных коллекций в недетерминированном порядке -> тот же результат после canonical sort.
- HYPOTHESIS (unit, escaping): вход с `<script>`, `<iframe>`, `javascript:`, Markdown links/images, backticks, brackets, HTML entities не создает raw HTML/active JS; вывод проходит validator.
- HYPOTHESIS (unit, backlinks): при наличии ссылок A->B,C строится стабильный обратный индекс B<-A, C<-A; порядок детерминирован.
- HYPOTHESIS (unit, source refs): каждая страница содержит обязательный блок источников; отсутствие source span помечается `ТРЕБУЕТ ПРОВЕРКИ`.
- HYPOTHESIS (integration, atomic publish): симуляция сбоя между staging и CURRENT switch не оставляет частично активный snapshot; `CURRENT` указывает либо старый, либо новый валидный snapshot.
- HYPOTHESIS (integration, rollback): после публикации v2 rollback на v1 переключает только `CURRENT` и сохраняет оба immutable snapshot dirs.
- HYPOTHESIS (security): consumer/query path не создает/не изменяет файлы snapshot (read-only FS or mocked write guard).
- HYPOTHESIS (golden): snapshot fixtures для small case/wiki model сравниваются байт-в-байт с эталонным каталогом.

## 5. Что можно безопасно переиспользовать прямо сейчас

- CONFIRMED: `export_docx.py` — только как reference для deterministic document assembly (не как wiki renderer).
- CONFIRMED: `sections.py` / `claim_render.py` / `draft_template.py` — как reference/pattern для deterministic text assembly и section keys.
- CONFIRMED: `draft_output_schema.py` + `citation_contract.py` — как validation contracts/gates для структурированных данных.
- CONFIRMED: `document_versions.py` fingerprint/hash pattern, `legal_snapshot.py` manifest/snapshot_id/idempotency pattern, `case_files.py` safe path + atomic replace pattern.
- HYPOTHESIS: `export_gate.py` можно обобщить до `publish_gate` (блокировка при P0/stale/missing provenance).

## 6. UNKNOWN / пробелы для следующего аудита

- UNKNOWN: целевой формат CKB Wiki (plain Markdown files, MkDocs/Docusaurus, internal viewer) и где будет жить publisher/consumer код.
- UNKNOWN: требования к URL/slug схеме страниц и human-readable navigation.
- UNKNOWN: нужна ли криптоподпись manifest или достаточно SHA-256 checksums.
- UNKNOWN: политика хранения старых snapshots (retention/GC) и допустимый размер.
- UNKNOWN: будет ли wiki строиться из Draft/ClaimModel или из CKB domain entities (fact/event/conflict/assertion), которых в текущем коде как wiki-слоя нет.

## 7. Итог

- CONFIRMED: в репозитории есть детерминированные text/DOCX renderers и контракты валидации/цитирования, но нет CKB Wiki renderer/publisher/snapshot manager.
- CONFIRMED: самые полезные reuse-точки — чистые deterministic builders (`claim_render`, `sections`), validation contracts (`draft_output_schema`, `citation_contract`), hash/manifest/idempotency (`document_versions`, `legal_snapshot`) и atomic/safe file ops (`case_files`).
- HYPOTHESIS: минимально безопасный путь для CKB Wiki — отдельный deterministic Markdown publisher с immutable snapshots, manifest checksums, CURRENT pointer, строгим escaping/HTML-ban и read-only consumer.