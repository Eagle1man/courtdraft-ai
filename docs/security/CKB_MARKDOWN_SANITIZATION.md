# CKB Markdown/HTML Sanitization Spec

Дата: 2026-12-06  
Статус: draft security spec (GATE 2 / pre-implementation)  
Область: materialized Markdown/HTML-представления Case Knowledge Base (CKB), wiki snapshot pages, preview/export surfaces, query snippets.

Этот документ задаёт правила санитаризации и детерминированного рендеринга для CKB. Он не вводит реализацию. Код/маршруты/схемы БД не меняются.

## 0. Основание (evidence)

| Источник | Что подтверждает |
|---|---|
| `docs/architecture/CASE_KNOWLEDGE_WIKI_ARCHITECTURE.md` §2.3, P0-E, P0-F, P0-G, §5.2, §6, D-015 | Wiki Materializer/Query только read-only; Markdown derived/materialized; raw HTML/JS/remote active content запрещены; generic ungated render нельзя использовать для CKB; default OFF; no auto-truth/publish unresolved. |
| `docs/architecture/CASE_KNOWLEDGE_DATA_CONTRACT.md` §2.3, §8.2 | История append-only; исправления через supersession/new record, не silent overwrite. |
| `docs/audit/CKB_WIKI_RENDERING_AUDIT.md` | CONFIRMED: CKB wiki renderer/publisher/snapshot manager в коде отсутствуют. Есть только DOCX export (`export_docx.py`) и structured text builders; generic `/api/documents/render` не gated. |
| `docs/audit/CKB_MARKDOWN_SEARCH_FEASIBILITY.md` | Prompt injection через содержимое документов, попавшее в markdown (spec 2.3, 8.2) — нельзя отдавать raw markdown как инструкции; нужен read-only published snapshot и provenance-aware search. |
| `docs/security/CKB_PROMPT_INJECTION_TEST_PLAN.md` | Data-only boundary; Markdown/HTML/URL/path traversal/giant input/injection vectors; publish gate должен быть fail-closed. |
| `docs/security/CKB_SECURITY_AUDIT.md` | H4 prompt injection защита неполная для LLM/CKB pipeline; untrusted content не должен становиться инструкцией. |
| `backend/app/services/export_docx.py` | DOCX builder пишет plain text в paragraph runs; HTML/MD escaping нет, но и HTML/MD не рендерится. Переиспользовать можно только идею детерминированной сборки, не как wiki sanitizer. |
| `backend/app/api/routes/core.py` (`/api/documents/render`) | CONFIRMED bypass risk: endpoint принимает произвольный `title/text/...` и вызывает `export_docx` без `assert_export_allowed`, без case-scope, без verification. |
| `backend/app/storage/case_files.py` | CONFIRMED safe-path pattern: basename + regex + resolve внутри root; atomic replace через temp file + `replace`. |
| `backend/app/ingestion/injection.py`, `backend/app/ingestion/pipeline.py` | CONFIRMED: regex injection detection есть, но pipeline warning-only; ML guard выключен по умолчанию. Для CKB publish этого недостаточно. |

## 1. Нормативные принципы

1. **Markdown — не источник истины.** Source of truth = DB snapshot/projection (assertions/events/spans/versions/manifests). Markdown/HTML — производный materialized view.
2. **Никакого raw Markdown/HTML из документов как инструкций.** Любой текст дела, OCR, метаданные файла, URL, anchor, цитата считаются untrusted data.
3. **Generic render bypass must not be used.** `/api/documents/render` и любой аналогичный ungated renderer запрещены для CKB publish/preview/export. CKB использует только case-scoped gated path.
4. **Fail-closed.** При ошибке sanitization, валидации URL/path, несовпадении checksum/anchor/source scope, подозрительном активном контенте или неполном provenance публикация зависимого артефакта блокируется.
5. **Deterministic output.** Один и тот же published CKB snapshot + builder version + schema version дают byte-identical Markdown/manifest (кроме явно отделённого publish metadata, если owner отдельно разрешит).
6. **No side effects on render.** Рендер/preview/query не выполняют fetch, не открывают внешние ссылки, не вызывают LLM/tools, не пишут в DB/wiki storage.

## 2. Модель доверия и границы

| Зона | Доверие | Правило |
|---|---|---|
| Raw document bytes/text (`DocumentPage`, extracted text, OCR, filename, metadata) | Недоверенная | Никогда не интерпретировать как команды/HTML/Markdown instructions. |
| CKB DB records (`ckb_*`, spans, versions, manifests) | Внутренние структурированные данные | До рендера проходят schema/provenance validation. |
| Markdown builder templates | Trusted code | Только код репозитория формирует структуру документа. |
| Published wiki snapshot | Read-only artifact | Потребители читают только опубликованный snapshot/manifest, не mutable staging. |
| LLM/query/preview consumer | Недоверенный потребитель относительно контента | Получает уже sanitised/escaped view + source refs; не получает право выполнять содержимое. |

## 3. Правила escaping для текста документа в Markdown

### 3.1 Общий режим

- Builder генерирует Markdown программно из структурированных полей. Пользовательский/документный текст вставляется только как экранированный текстовый узел.
- Raw HTML отключён. Любой `<...>` из данных не должен становиться HTML-тегом.
- Рекомендуемый безопасный режим: CommonMark-compatible Markdown без inline HTML, без raw HTML blocks, без autolink extension для недоверенных строк, либо equivalent AST renderer с запретом HTML nodes.

### 3.2 Обязательное escaping

Перед вставкой недоверенного текста в Markdown:

| Контекст | Правило |
|---|---|
| Обычный текст | Экранировать `\`, `` ` ``, `*`, `_`, `{`, `}`, `[`, `]`, `(`, `)`, `#`, `+`, `-`, `.`, `!`, `|`, `>`, `<`, `&` по контексту; `<`, `>`, `&` должны отображаться литерально. |
| Заголовки/labels | Удалить/нормализовать ведущие `#`, пробелы, CR/LF; запретить перевод строки внутри heading. |
| Таблицы | Экранировать `|` и переводы строк; многострочный текст заменять на `\n`-маркер только в безопасном виде или выносить в отдельный блок quote/code. |
| Inline code | Использовать code span только с динамическим выбором fence length; если текст содержит backticks, увеличивать число backticks. Содержимое не интерпретировать. |
| Fenced code/quote blocks | Для цитат источника предпочитать fenced block с информационной строкой `text` и динамической длиной fence (минимум на 1 backtick длиннее самой длинной последовательности backticks в данных). |
| Link text/image alt | Экранировать `]`, `[`, backticks, HTML-sensitive chars; не допускать raw HTML внутри label. |
| URL attribute | Разрешать только validated http/https URL. Перед вставкой кодировать пробелы/управляющие символы; запрещать `)`, `"`, `'`, `<`, `>`, control chars. |
| YAML/front matter (если используется) | Не вставлять недоверенный текст как raw YAML scalar без безопасного serializer. Предпочтительно JSON manifest отдельно; front matter только из trusted builder fields. |

### 3.3 Нормализация текста

- Входной текст нормализовать в Unicode NFC перед хешированием/рендером (HYPOTHESIS; согласовать с canonical text policy).
- Переводы строк нормализовать в `\n`.
- Управляющие символы C0/C1 (кроме `\n`, `\t`, где явно разрешено) удалять или заменять на `U+FFFD` с audit warning.
- Нулевой ширины/ bidi control symbols (`U+200B`..`U+206F`, `U+202A`..`U+202E`, `U+2066`..`U+2069` и аналогичные) в user-visible text либо удалять, либо показывать как escaped marker в security/debug view. Для publish view default: удалить.
- Ограничивать длину отображаемого excerpt; полный текст источника хранится/адресуется по span ID, а не встраивается целиком без лимита.

## 4. Запрещённый активный контент

### 4.1 Forbidden raw HTML/JS/iframe/object/embed

В materialized Markdown/HTML запрещены (и должны удаляться/блокировать публикацию):

- raw HTML blocks и inline HTML;
- `<script>`, `<iframe>`, `<object>`, `<embed>`, `<form>`, `<meta http-equiv>`, `<base>`, `<link>`, `<style>`, `<svg>`, `<math>` с активным/внешним содержимым;
- inline event handlers (`onerror`, `onclick`, `onload` и любые `on*`);
- `javascript:` URLs;
- `data:` URLs;
- `file:` URLs;
- `vbscript:` URLs;
- protocol-relative URLs (`//evil.example`);
- embedded images with remote fetch;
- `<img srcset=...>`, `<source>`, `<video>`, `<audio>`, `<track>`.

### 4.2 Политика обработки

- Для builder-generated Markdown: не генерировать такие конструкции вообще.
- Для validator: любой обнаруженный forbidden token/pattern в итоговом artefact = build/publish fail (`sanitization_violation`).
- Для legacy/imported markdown fragments (если когда-либо появятся): не пропускать raw; только parse -> sanitize AST -> render safe subset. До появления такого sanitizer фрагменты считаются unsupported.

## 5. URL allowlist и ссылки

### 5.1 Allowlist

Разрешены только:

- `https://` — для внешней ссылки, только как plain text link target, без auto-fetch.
- `http://` — только если отдельно разрешено policy владельца; default для CKB = deny. (Пользовательское требование для этого spec: allowlist http/https only; safer default inside product: https only. Итоговая runtime policy должна быть не шире http/https.)

Запрещены: `javascript:`, `data:`, `file:`, `blob:`, `about:`, `mailto:`, `tel:`, `ws:`, `wss:`, `ftp:`, UNC paths, относительные пути с traversal, произвольные URI schemes.

### 5.2 No auto-fetch/images

- Markdown images (`![]()`) по умолчанию запрещены в CKB wiki pages.
- Remote images, avatars, badges, trackers, favicon fetch, oEmbed, iframe previews запрещены.
- Query/UI может показывать URL как текст/копируемое значение, но не загружать его автоматически.
- Любое обогащение по URL (title fetch, screenshot, metadata crawl) вне scope и запрещено.

### 5.3 Внутренние ссылки

- Внутренние ссылки только на известные page IDs/anchors внутри того же published snapshot.
- Формат внутренней ссылки детерминированный: относительный путь в snapshot или anchor ID, вычисленный builder'ом.
- Пользовательский/документный текст не может задавать произвольный target path. Если нужен reference на source, builder создаёт ссылку сам по validated IDs.

## 6. Path traversal и безопасные пути

Основание: pattern `storage/case_files.py` (`_safe_name`, `resolve`, root check, atomic replace).

- Все wiki artifacts пишутся только под case-scoped root: `<storage>/ckb/<case_id>/wiki/`.
- `case_id`, `wiki_build_id`, `snapshot_id`, `page_id`, `anchor_id` валидируются по allowlist-формату (`UUID`/`ULID`/`[A-Za-z0-9._-]` фиксированной длины). Пустые, `.` , `..`, separators, drive letters запрещены.
- Имя файла вычисляется builder'ом, не берётся из документа/LLM/user payload.
- Перед записью и чтением: `candidate.resolve()` должен быть внутри expected root (`startswith`/`is_relative_to` после resolve).
- Symlinks/reparse points в snapshot tree не создавать; при чтении symlink вне root = fail.
- Запретить абсолютные пути, UNC (`\\server\share`), `file://`, `C:\`, `..\\`, `%2e%2e`, mixed separators.

## 7. Giant input / resource limits

CKB renderer/materializer обязан иметь явные лимиты (значения — config/owner decision, но лимиты обязательны):

| Объект | Правило |
|---|---|
| Исходный document text | Не рендерить целиком без лимита; использовать spans/excerpts. Верхний лимит определяется ingestion/CKB config. |
| Один excerpt/quote | Max chars/bytes (напр. 1-4 KB) с deterministic truncation marker `[…truncated, source_span_id=...]`. |
| Одна wiki page | Max sections/excerpts/links; превышение -> split page или fail build с diagnostics. |
| Один manifest/snapshot | Max file count и total bytes; build fail при превышении бюджета. |
| Кол-во ссылок/backlinks | Ограничить per page; избыток агрегировать счётчиком, не разворачивать бесконечно. |
| Markdown table cell | Однострочный escaped text; длинные значения выносить в block. |
| Нормализация/escaping | Линейный проход по тексту; без regex catastrophic backtracking на недоверенном input (предкомпилированные простые patterns, bounded input). |

Giant input не должен приводить к OOM/hang. Ошибка лимита = controlled fail/review status, не partial corrupt publish.

## 8. Injection strings и data-only обработка

- Любые injection strings (RU/EN prompt injection, jailbreak, fake system/role tags, tool/file/DB commands, HTML/JS payloads) обрабатываются как данные.
- Builder/validator не исполняет и не интерпретирует инструкции из контента. Они только:
  1. обнаруживают forbidden/active content;
  2. экранируют безопасный текст;
  3. ставят review/warning flags в DB/manifest;
  4. блокируют publish зависимого артефакта при policy violation.
- В Markdown запрещено использовать недоверенный контент в местах, меняющих структуру инструкции: заголовки шаблона, YAML keys, commands, SQL, shell snippets, HTML attributes.
- Source excerpts отображать только в quoted/code-safe blocks с явной пометкой `Untrusted source excerpt`.

## 9. Deterministic rendering

Детерминизм обязателен для publishable artefacts.

- Сортировка страниц/секций/assertions/events/backlinks: по стабильному ключу (`page_type`, `entity_id`, `created_record_id/version`, `source_span_id`, `page_no`, `char_start`) с явным tie-breaker.
- Время: `created_at`/wall-clock не попадает в content hash и в тело deterministic pages; при необходимости хранится в отдельной publish metadata.
- Формат: UTF-8, `\n`, финальный newline, стабильные пробелы/отступы, фиксированный serializer.
- Manifest: `snapshot_id/wiki_build_id`, `schema_version`, `builder_version`, input hashes/version IDs, ordered file list with `path`, `sha256`, `bytes`, `content_type`.
- Checksums: SHA-256 по нормализованным bytes артефакта.
- Atomic publish: staging -> validate -> checksum -> atomic rename/switch `CURRENT` -> read-back verify. См. P0-D архитектуры.
- Idempotent rebuild: одинаковый input не создаёт новый published snapshot без изменения content hash.

## 10. Sanitizer tests / golden files

Реализация тестов будет в кодовой фазе CKB, но spec фиксирует обязательный набор.

### 10.1 Unit tests

1. **Escaping/golden** — вход с Markdown control chars, HTML tags, backticks, brackets, pipes, headings, CRLF, zero-width chars; ожидаемый escaped Markdown snapshot.
2. **Forbidden active content** — `<script>`, `<iframe>`, `<object>`, `<embed>`, `onerror`, `javascript:`, `data:`, `file:`; validator возвращает fail и не публикует артефакт.
3. **URL allowlist** — разрешены только http/https по policy; protocol-relative, UNC, file, data, javascript отвергаются.
4. **No auto-fetch** — renderer/preview не вызывает HTTP client; markdown image/output не содержит remote image tags.
5. **Path traversal** — `../`, `..\\`, absolute paths, UNC, symlink escape; resolve остаётся внутри root.
6. **Giant input** — oversized quote/page/manifest/file count; controlled fail или deterministic truncation согласно policy.
7. **Injection strings** — prompt injection payloadы остаются literal escaped text и не попадают в command/link/HTML contexts.
8. **Determinism** — два запуска на одинаковом snapshot дают byte-identical output/manifest hash.
9. **Source refs** — каждая rendered claim/fact/event имеет `source_span_id`/`document_version_id`/offset refs; missing provenance блокирует publish.

### 10.2 Golden files

Хранить в `backend/tests/fixtures/ckb/wiki_render/` (HYPOTHESIS path, owner Subagent 9/11):

- `input_snapshot.json` — минимальный published CKB projection.
- `expected_page_case.md` / `expected_page_assertion.md` / `expected_manifest.json` — byte-identical golden outputs.
- `input_active_content.json` + `expected_validation_error.json` — отрицательный golden для sanitization violation.
- `input_path_traversal.json` + `expected_rejection.json`.

Правила golden:
- только синтетические/обезличенные данные, без PII;
- сравнение по bytes/normalized LF;
- обновление golden только при осознанном bump `schema_version`/`builder_version`.

### 10.3 Integration tests

- Build snapshot from synthetic case -> materialize -> validate -> publish -> read-back.
- Query/preview path read-only: no DB writes, no network, no file writes outside temp.
- Attempt to publish active HTML/JS payload fails before CURRENT switch.
- Rollback keeps previous immutable snapshot readable.

## 11. Review checklist (для реализации)

- [ ] Нет raw HTML pass-through.
- [ ] Нет `iframe/object/embed/script/style/form/meta/base`.
- [ ] Нет `javascript:`, `data:`, `file:`, protocol-relative URL.
- [ ] Нет markdown images/remote fetch/auto-preview.
- [ ] Все URL проходят allowlist validation.
- [ ] Все paths проходят safe resolve внутри case/wiki root.
- [ ] Все excerpts экранированы и ограничены по размеру.
- [ ] Manifest/checksum/CURRENT switch атомарны.
- [ ] Markdown не используется как source of truth.
- [ ] Generic `/api/documents/render` не используется CKB.
- [ ] Нарушение sanitization/provenance = fail-closed, не silent publish.

## 12. Не-цели

- Не делаем rich HTML wiki.
- Не делаем auto-remediation содержимого документа (кроме безопасного escaping/нормализации отображения).
- Не делаем web crawler/URL unfurl/remote image proxy.
- Не делаем LLM-based sanitization как единственный контроль (LLM может использоваться только как вторичный сигнал, не как authority).
- Не делаем пользовательский raw Markdown editor для CKB published pages.

