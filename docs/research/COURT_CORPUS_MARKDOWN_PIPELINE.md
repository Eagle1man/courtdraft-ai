# Внешний offline pipeline: судебные решения → Markdown-корпус

Дата: 2026-12-07
Статус: design-only. Внешний инструмент вне продукта; корпус вне git.
Метки: CONFIRMED — подтверждено файлами репозитория; HYPOTHESIS — проектное
предложение; UNKNOWN — не проверено.

## 0. Границы

- LOCAL ONLY, без облака; ПДн не в git и не наружу.
- CKB не заменяет RAG; Markdown — derived view; цитата без `source_span_id`
  запрещена; `ACTIVE` запрещён; endpoints без D-011.
- Firecrawl не входит в продукт/зависимости/runtime/MCP.
- Pipeline — отдельный offline-контур: не импортируется в `backend/`,
  не добавляется в `pyproject.toml`/`package.json`, не вызывается из runtime.
- Единственный мост в продукт — ручной ревьюируемый импорт provenance-
  связанных артефактов (см. п.8).

## 1. Архитектура

```text
D:\court-corpus-tools\
  config\      sources.yaml, selectors.yaml, pii_rules.yaml
  pipeline\    discover, fetch, normalize, dedup, redact, metadata, package
  schemas\     manifest.schema.json, document.frontmatter.schema.json
  runs\        журналы запусков без текста документов

D:\courtdraft-datasets\court-decisions\
  raw\  normalized\  redacted\  manifests\  indexes\
  quarantine\  pii-mapping\  logs\
```

Поток: discovery → fetch (Firecrawl Local) → HTML→Markdown → metadata →
dedup → PII-redaction → quality gate → атомарная запись + manifest.

Инварианты:
- идемпотентность: повторный запуск не создаёт дубликат;
- fail-closed: битый/неполный/PII-неясный документ — в `quarantine`;
- логи без текста: только URL, doc_id, хэши, счётчики, reason codes;
- каждый Markdown знает `source_url`, `fetched_at`, версии инструментов,
  `content_hash`.

## 2. Формат Markdown

YAML front matter: `schema_version`, `doc_id`, `source` (source_id,
source_url, fetched_at, fetch_tool, версия, http_status), `document`
(doc_type, court, instance, decision_type, case_number, даты, judges,
parties, law_refs), `integrity` (raw/normalized/redacted/canonical sha256),
`provenance`, `quality` (status, warnings, флаги tos/license/pii review).

Тело: преамбула, установленные обстоятельства, мотивировочная, резолютивная,
приложения. Один смысловой абзац — один блок с `block_id`. Нераспознанные
секции — нейтральный заголовок + warning. Таблицы — Markdown; при поломке
исходный фрагмент в fenced block + warning.

Привязка к будущим span:
- `block_id` стабилен;
- sidecar `*.blocks.jsonl`: block_id, char_start/end, text_sha256, page_hint,
  source_xpath/selector, paragraph_index;
- цитата хранится точным диапазоном, не пересказом;
- без успешного маппинга — `unresolved_provenance`, в CKB не публиковать.

## 3. Дедупликация и версионирование

| Уровень | Ключ | Действие |
|---|---|---|
| Exact URL | canonical source URL | skip / re-fetch по политике |
| Exact content | raw/canonical sha256 | duplicate_exact |
| Same decision, другой сайт | case_number + date + court + type + similarity | possible_duplicate, ручная проверка |
| Near-dup | SimHash/MinHash + порог | candidate_near_dup, review |
| Новая версия | logical key тот же, canonical hash другой | new_version, `supersedes` |

Правила:
- авто-merge только для exact dup; near-dup/cross-source — связь
  `possible_duplicate` + ручная проверка;
- версии не удаляются, старые immutable;
- четыре hash: raw, normalized, redacted, canonical_text;
- manifest append-only (JSONL) + периодический snapshot + checksums.

## 4. PII

| Категория | Действие |
|---|---|
| ФИО, инициалы | `[PERSON_n]` |
| Адреса | `[ADDR_n]` |
| Паспорт/ИНН/СНИЛС/ОГРН/телефон/email/счета | `[ID_n]`/`[CONTACT_n]` |
| Даты рождения | `[DATE_PII_n]` |
| Номера дел/актов/статей | НЕ редактировать |
| Суммы, проценты, периоды | НЕ редактировать |
| Суды/госорганы | обычно сохранять |

Regex-first + словари ролей + ручная выборка. NER — опционально, локально.
Mapping — отдельно от redacted, зашифровано, вне git. В логах/manifest только
токены и hash. После redaction — сверка сумм/дат/номеров статей/дел с
normalized; расхождение → quarantine.

## 5. Качество

Проверки: минимальная длина, обязательные маркеры («установил», «решил»),
обрезка, пагинация, JS-render, кодировка/мусор, boilerplate, язык/домен.
HTTP/transport статус и MIME сохраняются. Front matter валидируется схемой.
Извлечённые court/date/case_number должны встречаться в тексте; иначе null.
Quarantine с reason code, не молчаливый пропуск.

Метрики пилота: pass/quarantine/duplicate/fetch_failed; заполненность
case_number/date/court; наличие резолютивной части; PII-review-required;
длина; near-dup.

## 6. Хранение

Каталоги по `YYYY\MM\<source_id>\<doc_id>`; manifest.jsonl и snapshot;
checksums.sha256; индексы by_case_number/by_url/by_hash (производные, SQLite
или JSONL). Атомарная запись tmp→rename. Backup: redacted/manifests/indexes/
schemas/config; raw/normalized — только в зашифрованном хранилище.

Запрет git: корпус физически вне репозитория; отдельный `.gitignore`;
никаких symlink/junction из репозитория; pre-run guard отказывается писать
внутрь git worktree CourtDraft; не копировать документы в `backend/`,
`frontend/`, `docs/`, `demo/`.

## 7. Пилот

20–50 документов из 1–2 источников; 2–3 типа актов; минимум 3 случая с
пагинацией/сложной вёрсткой и 3 с явными ПДн; полностью offline.

Критерии успеха:
- fetch ≥ 90% без фатальных ошибок;
- ≥ 80% pass-документов с резолютивной частью и датой/номером/судом
  (или явный null + warning);
- 100% exact-dup найдены, cross-source помечены;
- 0 подтверждённых утечек ПДн при ручной выборке 20%;
- 100% совпадение сумм/дат/статей/номеров дел normalized ↔ redacted;
- повторный запуск идемпотентен;
- 0 файлов корпуса внутри git.

Стоп: утечка ПДн; массовая обрезка > 20%; невозможно извлечь ключевые поля
в > 50%; Firecrawl Local не воспроизводим; ToS/лицензия запрещают сбор.

## 8. Связь с CKB

```text
redacted corpus (вне репо)
  -> human review (ПДн, ToS, полнота)
    -> импорт в DB как source documents + provenance
      -> CKB build из DB (BUILD_ONLY/SHADOW)
        -> fail-closed query/merge
          -> human preview
            (ACTIVE запрещён)
```

Обязательно: DB = source of truth; CKB строит из published DB projection,
не читает корпус напрямую; corpus `block_id/char offsets` — вход для
маппинга, но не замена DB-span; обратная запись в корпус запрещена; режимы
только OFF/BUILD_ONLY/SHADOW/MANUAL_PREVIEW; конфликты не разрешаются
автоматически.

## 9. Anti-patterns

- корпус/сырые решения в репозитории или git;
- Firecrawl/скрейпер в `backend/pyproject.toml`, runtime, MCP;
- отправка документов/фрагментов в облачный LLM/API;
- Markdown-корпус как источник истины;
- авто-импорт corpus в CKB/DB без human review;
- угадывание court/date/case_number;
- in-place перезапись без версии/checksum;
- молчаливая обрезка неполных документов;
- PII mapping рядом с redacted без шифрования/разграничения;
- заявление «PII удалены полностью» на одном regex;
- LLM-дедуп без детерминированного следа;
- авто-слияние near-dup/cross-source;
- логирование текста решений/ПДн;
- права pipeline на запись в репозиторий/БД продукта;
- `ACTIVE`/endpoints до D-011/D-012/D-014.

## 10. Что проверить перед реализацией (UNKNOWN)

Фактическая локальная установка и интерфейс Firecrawl Local; ToS/лицензия/
robots конкретных источников; пагинация и JS-рендеринг выбранных сайтов;
достаточность regex-PII на реальных текстах.
