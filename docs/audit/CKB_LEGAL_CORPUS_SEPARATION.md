# CKB — разделение legal corpus (нормы / практика / факты дела)

Дата: 2026-12-06  
Область: read-only аудит (`backend/app/services/legal_*`, `backend/app/law/*`, `backend/app/rag/laws.py`, `backend/app/verification/laws.py`, `backend/app/verification/legal_refs.py`, `backend/app/verification/legal_audit.py`, `backend/app/services/court_practice.py`, модели/миграции/legal DB).  
Ограничения: без изменений кода, без git/сети, без полного pytest, без PII.  
Связанный контекст (не дублируется): `docs/audit/CKB_RETRIEVAL_EVIDENCEPACK_AUDIT.md`, `docs/audit/CKB_BASELINE.md`.

Маркировка: **CONFIRMED** — подтверждено кодом; **HYPOTHESIS** — вероятно по структуре, но не доказано runtime-проверкой; **UNKNOWN** — недостаточно данных.

## 1) Как сейчас отделены нормы, судебная практика и факты дела

### Нормы (legal corpus / law registry)
- **CONFIRMED.** Нормативный корпус хранится отдельно от дела в таблицах `legal_acts`, `legal_provisions`, `legal_editions`, `legal_source_snapshots` (`backend/app/models/entities.py:1157-1235`). В моделях нет `case_id`/FK на case-сущности.
- **CONFIRMED.** Два пути загрузки в один и тот же DB-контур:
  - Нормализованный snapshot (`manifest.json` + `provisions.jsonl`, полный/структурированный импорт): `read_normalized_snapshot()`/`load_normalized_legal_snapshot()` (`backend/app/services/legal_corpus.py:147-436`).
  - Локальный metadata-only snapshot из `data/laws/*.json`: async `load_local_legal_snapshot()` (`backend/app/services/legal_snapshot.py:53-189`) и sync SQLite-импорт `load_local_legal_snapshot_sync()` (`backend/app/services/legal_snapshot.py:192-464`).
- **CONFIRMED.** Доступ к нормам абстрагирован adapter-слоем: `LegalSourceAdapter` protocol (`search_provisions/get_provision/get_source_metadata`, `backend/app/services/legal_sources.py:73-89`), реализации `LocalLawRegistryAdapter` (файловый JSON registry), `DbLocalSnapshotAdapter` (read-only SQLite snapshot), комбинированный `LocalLegalAdapter` (DB-first, fallback registry) (`legal_sources.py:148-1006`).
- **CONFIRMED.** Разрешение редакции/даты вынесено в `EditionResolver` (`legal_sources.py:1010-1184`) и возвращает честные статусы `resolved|edition_unverified|date_unresolved|missing|source_conflict`.

### Судебная практика
- **CONFIRMED.** Практика — отдельный локальный корпус, не DB legal-таблицы и не case-факты: `backend/app/services/court_practice.py` читает `backend/data/laws/kb-documents/documents.jsonl` (`court_practice.py:17-20,176-218`), строит in-memory BM25 индекс по параграфам (`_load_index`, `court_practice.py:179-218`).
- **CONFIRMED.** Результат помечен как вторичный контекст: `source_status="secondary_dataset"`, `note="court-practice context; not verified law"` (`court_practice.py:264-275`).
- **CONFIRMED.** Нет полей редакции нормы/effective_from/to/act/provision linkage; provenance ограничен `doc_id/doc_type/title/sha256/mtime/score/passage` (`court_practice.py:265-274`).

### Факты дела
- **CONFIRMED.** Case-факты/доказательства живут в case-контуре (EvidencePack, trace_context, case registries/amount ledger и др.), отдельно от legal corpus. `EvidencePack` содержит case-метаданные/участников/суммы/даты/документы/`trace_context`; legal-контекст в нём — только текстовые блоки `law_context: list[str]` (`backend/app/agents/evidence_pack.py:118-176`).
- **CONFIRMED.** `legal_audit` может принимать `trace_context` и прикладывать ссылки на trace refs (`amount_item/fact/evidence_span`) в provenance вердикта (`backend/app/verification/legal_audit.py:366-430,686-694,779-787`), но не записывает нормы в case-таблицы и не копирует case-факты в legal corpus.
- **CONFIRMED.** `rag/laws.materials_law_context()` извлекает упоминания норм из материалов дела (`pack.documents/items`) и возвращает текстовый контекст + provenance tag; это мост "материалы дела -> ссылка на норму", а не запись нормы в факт дела (`backend/app/rag/laws.py:364-421`).

## 2) Поля источника, редакции, effective_from/to, территории, даты

### Модели БД (нормативный корпус)
- **CONFIRMED. `LegalAct`** (`entities.py:1157-1171`): `act_id` (unique), `jurisdiction` (default `RU`), `act_type`, `code` (index), `act_number`, `act_date`, `title`, `source_metadata(JSON)`.
- **CONFIRMED. `LegalProvision`** (`entities.py:1173-1192`): `act_id` FK->`legal_acts.id` CASCADE, `provision_id` (unique), `article/part/point/paragraph`, `text`, `text_hash`, `metadata` JSON.
- **CONFIRMED. `LegalEdition`** (`entities.py:1194-1219`): `provision_id` FK->`legal_provisions.id` CASCADE, `edition_id` (unique), `effective_from`, `effective_to`, `consolidation_status`, `source_status`, `history_available`, `source_name`, `source_url`, `source_artifact_sha256`, `retrieved_at`, `extractor_version`, `record_hash`, `limitations(JSON)`, `metadata(JSON)`.
- **CONFIRMED. `LegalSourceSnapshot`** (`entities.py:1221-1235`): `snapshot_id` (unique), `provider`, `retrieved_at`, `manifest_hash`, `coverage_stats(JSON)`, `limitations(JSON)`, `metadata(JSON)`.
- **CONFIRMED.** Миграция создаёт эти таблицы/индексы/FK (`backend/alembic/versions/20261205_1704_8c79e5eefc4b_baseline_missing_orm_tables.py`, строки с `legal_acts/legal_provisions/legal_editions/legal_source_snapshots`).

### Нормализованный импорт (полный/структурированный)
- **CONFIRMED.** Manifest валидирует: `snapshot_id/provider/source_url/retrieved_at/official_status/license/acts/limitations/metadata`, hash provisions и manifest hash (`legal_corpus.py:147-221`).
- **CONFIRMED.** Статусы ограничены allowlist: `source_status` ∈ {official, official_consolidated, secondary_dataset, derived, unverified}; `official_status` ∈ {official, official_consolidated, secondary, unverified} (`legal_corpus.py:41-52,173-177,469-473`).
- **CONFIRMED.** Provision несёт `effective_from/effective_to`, `source_status/consolidation_status`, source name/url/artifact hash, limitations, metadata; вычисляет `text_hash`, `record_hash`, `edition_id` (включает даты+hash текста) (`legal_corpus.py:76-129`).
- **CONFIRMED.** Импорт идемпотентен по `snapshot_id+manifest_hash`; другой контент под тем же snapshot_id -> `SnapshotIntegrityError` (`legal_corpus.py:280-300`).
- **CONFIRMED.** Импорт пишет provenance/ограничения: неофициальный источник/отсутствие artifact hash/непроверенная история добавляют limitations (`legal_corpus.py:364-395,397-416`).

### Metadata-only local snapshot
- **CONFIRMED.** Загружает только метаданные из JSON (`text=""`, `metadata_only_no_full_text`) и ставит честные ограничения: `local_registry_metadata_only`, `no_full_provision_text`, `history_unverified`, `not_official_pravo_gov_snapshot`; `source_status="secondary_dataset"` (`legal_snapshot.py:98-160,176-180,387-412`).
- **CONFIRMED.** effective_from/to берутся из `valid_from/valid_to` JSON через `_parse_date`; history_available = bool(vf or vt) (`legal_snapshot.py:115-159,347-358`).

### Разрешение редакции/источника (runtime)
- **CONFIRMED.** `LegalProvisionHit` содержит source/edition/coverage поля (`code/article/part/point/text/title/source_name/source_url/retrieved_at/effective_from/effective_to/source_status/consolidation_status/history_available/limitations/metadata/record_hash`) (`legal_sources.py:37-71`).
- **CONFIRMED.** Официальность/подтверждённость считаются только по явным статусам: official/official_consolidated и derived_consolidation/official_consolidated (`legal_sources.py:22-34`).
- **CONFIRMED.** DB adapter выбирает редакцию по покрытию `as_of` (`_edition_covers`, `_select_edition`) и честно помечает: отсутствие edition, missing history, text missing, snapshot limitations; конфликт источников даёт `source_conflict` (`legal_sources.py:139-145,533-708`).
- **CONFIRMED.** DB adapter учитывает варианты/историю (`history_variants`, `selected_variant`, indicative date selection) и добавляет limitation `as_of_selection_indicative_portal_label_date` (`legal_sources.py:784-876,684-690`).
- **CONFIRMED.** `EditionResolver` не подтверждает дату без явного bool `in_force_on_date`; для `resolved` требует `in_force_on_date is True`, verified consolidation и official source (`legal_sources.py:1094-1170`).

### Поля, которых не хватает для «полной» юридической применимости
- **CONFIRMED/ограничение.** Территория/юрисдикция фиксируется только грубо (`LegalAct.jurisdiction`, default RU) (`entities.py:1164`), без региона/суда/ОКАТО/специальной территориальной силы.
- **CONFIRMED/ограничение.** Нет формальной модели вида документа (кодекс/ФЗ/подзаконный акт) кроме строк `act_type`/metadata; нет отдельного поля "дата публикации/регистрации/вступления в силу акта как источника редакции", кроме `effective_from/to` и metadata.
- **CONFIRMED/ограничение.** Для metadata-only snapshot `act_number/act_date/source_url` часто пустые, text пустой (`legal_snapshot.py:80-107`).

## 3) Можно ли переиспользовать legal retrieval через явный интерфейс в CKB

**CONFIRMED (частично да).**
- Уже есть явный protocol `LegalSourceAdapter` (`legal_sources.py:73-89`) — это естественная точка переиспользования для CKB read-side.
- `get_default_legal_adapter()` возвращает `LocalLegalAdapter` (локальный, DB-first + registry fallback) (`legal_sources.py:1187-1193`).
- `EditionResolver` принимает adapter и даёт нормализованный verdict по дате/источнику (`legal_sources.py:1019-1184`) — пригоден как "norm resolution service".
- RAG-слой (`rag/laws.py`) уже использует adapter fallback для snapshot-контекста (`rag/laws.py:489-527`) и умеет добавлять provenance tags (`rag/laws.py:245-294,529-538`).

**HYPOTHESIS (нужна доработка интерфейса для CKB).** Для CKB EvidencePack лучше не переиспользовать напрямую строковый `law_context: list[str]` из EvidencePack/`rag/laws.format_law_context()`, а ввести структурированный интерфейс/DTO (citation key + resolution/provenance + optional excerpt + source IDs), поверх существующего adapter+resolver.

**Ограничения текущего интерфейса (CONFIRMED):**
- `LegalSourceAdapter` async, но реальные local реализации в основном sync (`get_provision_sync/search_provisions_sync`) и DB adapter читает SQLite напрямую (`legal_sources.py:259-279,951-1006`) — не единый async DB session контракт.
- `get_default_legal_adapter()` игнорирует не-`local` provider по смыслу и всё равно возвращает local adapter (`legal_sources.py:1187-1193`) — интерфейс конфигурации шире фактической реализации.
- Нет метода "resolve by provision_id/edition_id/snapshot_id"; только поиск/получение по code/article(+part/point)+as_of.

## 4) Где есть риск смешать норму/практику с фактами или выводами модели

1. **CONFIRMED (контекстная инъекция норм как текст).** `EvidencePack.law_context` — это `list[str]` без структурированной provenance-связки (`agents/evidence_pack.py:162-170`), а RAG возвращает форматированные блоки текста (`rag/laws.py:296-323,436-538`). Риск: downstream-модель/код трактует блок как "применимую норму", игнорируя provenance-тег.
2. **CONFIRMED (материалы дела -> правовой контекст).** `materials_law_context()` берёт нормы, упомянутые в материалах дела, и формирует блок "Нормы, упомянутые в материалах дела..." (`rag/laws.py:364-421`). Это полезный мост, но риск: упоминание стороной в материалах может быть воспринято как подтверждённая применимость.
3. **CONFIRMED (эвристический legal audit).** `legal_audit` классифицирует issue по ключевым словам, делает issue↔norm domain mapping и выводит `coverage_status` как heuristic, не proof (`verification/legal_audit.py:61-110,351-496,524-579`). Риск: `likely_applicable/partial/covered` прочитают как юридическое подтверждение.
4. **CONFIRMED (trace linkage heuristic).** `legal_audit` связывает citation с trace_context по типам фактов/сумм/первым spans без строгого semantic matching (`verification/legal_audit.py:366-430`). Риск: ложная связь "норма подтверждена фактами дела".
5. **CONFIRMED (смешение источников данных в одном adapter).** `LocalLegalAdapter` прозрачно смешивает DB snapshot и file-registry fallback (`legal_sources.py:953-1006`). Это удобно, но риск: provenance/полнота различаются, а потребитель видит один интерфейс.
6. **CONFIRMED (metadata-only snapshot выглядит как edition).** `legal_snapshot` пишет edition rows с `source_status=secondary_dataset`, `history_unverified`, `text=""` (`legal_snapshot.py:137-159,365-397`). Риск: downstream воспринимает наличие edition как подтверждённую редакцию.
7. **CONFIRMED (две разные системы парсинга ссылок).** `verification/legal_refs.py` (ограниченный набор кодов ГК/ГПК/НК/КАС/АПК/ТК/СК, `parse_refs/check_existence/check_applicability`) (`legal_refs.py:26-146`) vs `verification/legal_audit.py` (более широкий набор кодов + part/point + as_of + process gate + edition resolver) (`legal_audit.py:22-110,200-272,284-523`). Риск: противоречивые verdicts в разных пайплайнах.
8. **CONFIRMED (court practice не отделена контрактом от "правовой нормы").** Court practice возвращается как plain passages (`court_practice.py:239-276`) с предупреждением только в поле `note`; формального типа "norm/practice/fact" в общем контракте нет.
9. **HYPOTHESIS (prompt-level риск).** Поскольку `law_context` и court-practice контекст могут попадать в prompt как текст, модель может смешать "норму", "практику" и "факт дела" в одном утверждении без сохранения типизированной ссылки. (Косвенно подтверждается формой данных; прямой путь сборки prompt в этом аудите не раскрывался полностью.)
10. **CONFIRMED (качество/дрейф).** В `legal_audit.build_legal_audit_report()` snapshot_meta вычисляется дважды (повторный блок) (`legal_audit.py:621-633,647-653`) — небольшой индикатор дрейфа; не источник смешения сам по себе, но усложняет поддержку.

## 5) Как CKB EvidencePack должен ссылаться на нормы, не копируя их в Case Wiki

**Рекомендация (HYPOTHESIS, архитектурная, на базе CONFIRMED-интерфейсов):**

1. **Case Wiki хранит только case facts/assertions/events/positions** с evidence spans на документы дела (source_document/page/chunk/span IDs). Не хранить тексты норм как "факты дела" и не дублировать legal corpus records.
2. **CKB EvidencePack хранит норму как ссылку (reference), а не как копию сущности.** Минимальный reference payload:
   - citation key: `code`, `article`, `part`, `point`, `paragraph` (если есть), `raw_citation`;
   - resolution context: `as_of` (дата релевантности), `case_jurisdiction`/process context;
   - corpus IDs/provenance: `act_id`/`act_external_id`, `provision_id` (DB/external), `edition_id`, `snapshot_id`, `manifest_hash`, `record_hash`, `source_artifact_sha256`;
   - status/provenance: `resolution_status`, `source_status`, `consolidation_status`, `history_available`, `effective_from`, `effective_to`, `limitations`, `source_name/url`, `retrieved_at`;
   - usage role: `cited_by_party | cited_by_court | candidate_for_issue | applied_by_model_suggestion | practice_context` (role, не факт применимости).
3. **Текст нормы — только как опциональный excerpt/evidence view**, получаемый по reference из legal corpus на момент рендера/проверки, с provenance tag; canonical source остаётся в legal corpus.
4. **Практику** ссылать отдельным типом reference (`practice_doc_id`, `paragraph/hash/score`, `source_status=secondary_dataset`, `note`), никогда не как `LegalProvision`.
5. **Связь "факт дела ↔ норма"** оформлять отдельным link-объектом (claim/issue/fact_id -> legal_reference_id + relation + confidence/status), чтобы не превращать норму в property факта и не выводить применимость молча.
6. **Для CKB resolver-интерфейс** сделать явный read API/adapter метод уровня: `resolve_citation(citation, as_of, jurisdiction) -> {reference, excerpt?, provenance, limitations}`; внутри использовать `LegalSourceAdapter` + `EditionResolver` (`legal_sources.py:73-89,1010-1184`).

## 6) Тесты / проверки, которые нужны

### Уже есть (CONFIRMED по именам/содержимому)
- `backend/tests/test_legal_sources.py` — проверяет fail-closed resolver поведение (unverified/date unresolved/not explicit confirmation/secondary derived not resolved и т.п.).
- `backend/tests/test_law_corpus.py` — парсинг/нарезка law corpus chunking.
- `backend/tests/test_rag_laws.py` — индексация/поиск/контекст норм, provenance tagging, fallback/persistence.
- `backend/tests/test_laws.py`, `backend/tests/test_legal_refs_matrix.py`, `backend/tests/test_law_norm_ref.py`, `backend/tests/test_verification_law_forms.py`, `backend/tests/test_system_laws_and_totals.py` — parsing/registry/verification смежные кейсы.

### Нужны для CKB/legal separation (рекомендации)
- **Unit (resolver/adapter contract):** единый контракт для `LocalLawRegistryAdapter`, `DbLocalSnapshotAdapter`, `LocalLegalAdapter` на одинаковый citation+as_of (status, provenance fields, limitations, no silent upgrade to verified).
- **Unit (snapshot immutability):** повторный импорт того же `snapshot_id` с другим hash -> ошибка; одинаковый hash -> skipped/no-op (`legal_corpus.py` path).
- **Unit (metadata-only vs full-text coexistence):** DB adapter выбирает full-text/non-metadata snapshot при наличии обоих; provenance/limitations не теряются.
- **Unit (source conflict):** конфликтующие editions/record hashes -> `source_conflict` и fail-closed verdict.
- **Unit (parser consistency):** согласовать/зафиксировать различия `legal_refs.parse_refs` vs `legal_audit.parse_citations` (поддерживаемые коды, part/point, ranges) отдельными golden tests.
- **Integration (RAG context):** `law_context`/materials context всегда содержит provenance tag или структурированный provenance object; отсутствие verified edition не маркируется как verified.
- **Integration (audit + trace):** trace_context linkage не повышает support/applicability выше допустимого при missing/untraced/conflict evidence; причины отражаются в verdict.
- **Contract test (CKB boundary):** case-fact object не содержит norm text as canonical fact; legal reference хранит только IDs/provenance/excerpt metadata.
- **Negative test (court practice separation):** practice passages cannot be serialized/stored as legal norm references (`act/provision/edition` ids absent) and keep `secondary_dataset/not verified law` marker.

## 7) Рекомендации для GATE 2

1. **Зафиксировать каноническую модель разделения сущностей (P0).** `Case Fact/Evidence` ≠ `Legal Norm Reference` ≠ `Court Practice Reference` ≠ `Model Inference`. Отдельные DTO/таблицы/типы ссылок.
2. **Сделать LegalReference DTO обязательным интерфейсом для CKB EvidencePack.** Не передавать нормы в CKB только как `law_context: list[str]`; текст — опциональный excerpt, источник истины — legal corpus IDs + resolver provenance.
3. **Нормализовать provenance contract.** Единый обязательный набор полей: `source_status`, `consolidation_status`, `history_available`, `effective_from/to`, `as_of`, `snapshot_id/manifest_hash/record_hash`, `resolution_status`, `limitations`.
4. **Унифицировать citation parsing/resolution entrypoint.** Один сервис для extraction+normalization+resolution (сейчас есть расхождение между `legal_refs` и `legal_audit`).
5. **Явно развести practice и norms в API/схемах.** Типизированное поле `reference_kind = legal_norm | court_practice | case_evidence`; запрет на маппинг practice в legal provision IDs.
6. **Fail-closed по умолчанию в продуктовых потребителях.** Если `resolution_status != resolved` или источник/консолидация не подтверждены — UI/генерация помечают "требует проверки", без авто-повышения статуса.
7. **Не копировать legal corpus в Case Wiki.** В Case Wiki только ссылки/IDs и роль ссылки в рассуждении; тексты норм подтягиваются из legal corpus по ID.
8. **Подготовить migration-safe адаптерный контракт.** Для GATE 2 определить, будет ли CKB использовать sync adapter (как сейчас) или async DB-session adapter; текущее прямое чтение SQLite в `DbLocalSnapshotAdapter` (`legal_sources.py:266-279`) — технический долг для переносимости.

## Короткий итог

- **CONFIRMED:** Нормы уже выделены в отдельный legal corpus (act/provision/edition/snapshot) с provenance и fail-closed resolver; практика выделена в отдельный локальный BM25-корпус с пометкой secondary/not verified law; факты дела живут в case-контуре.
- **CONFIRMED:** Основная граница сейчас соблюдается на уровне хранения, но на уровне потребления есть текстовые мосты (law_context/materials context/audit verdicts), где возможна смысловая подмена "ссылка/контекст" -> "подтверждённая применимость".
- **HYPOTHESIS:** Для CKB безопасный путь — structured legal references + отдельные practice references + links от case facts к references, без копирования норм в Case Wiki.