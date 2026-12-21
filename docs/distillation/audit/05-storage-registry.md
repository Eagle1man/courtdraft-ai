# Хранение и версионирование

## Таблицы и модели

- `backend/app/models/entities.py:Base` — базовый класс; `type_annotation_map` включает `JSON` (не `JSONB`).
- `backend/app/models/entities.py:CaseStatus`, `DocumentType`, `DraftStatus`, `VerificationStatus`, `IssueType`, `Severity`, `DraftAuthor`, `DocumentManifestStatus`, `IngestionJobStatus` — строковые enum/статусы (`StrEnum`/`String`), расширяемость по данным.
- `backend/app/models/entities.py:TimestampMixin` — `created_at`/`updated_at` с `DateTime(timezone=True), server_default=func.now()`.
- **Дела/документы/происхождение:** `Case`, `Participant`, `CaseDocument` (`sha256`, `text`, `metadata_json`, `text_source`/`injection_warning` properties), `DocumentChunk` (provenance: `page`, `paragraph`, `character_start/end`, `anchor`, индексы `ix_chunks_doc_index`, `ix_chunks_case_id`).
- **Анализ/доказательства:** `CaseAnalysis`, `EvidenceItem`, `FactRegistry` (снимок реестра фактов: `payload`, `summary`, `model`, `documents`, `duration_sec`, `status`).
- **Черновики/проверка:** `Draft`, `DraftVersion` (полный текст версий, `citations`, unique `draft_id+version`), `_save_rules_provenance` listener, `Verification` (`draft_version`, `status`, `issues`, `claims_checked`, `unsupported_claims`, `sections_checked`).
- **Ingestion/manifest/trace:** `DocumentManifest` (`case_id`, `original_filename`, `stored_filename`, `storage_path`, `media_type`, `source_hash`, `file_size`, `status`, `is_duplicate`, `document_version`, `metadata_json`, `case_document_id`, `page_count`, `extractor_version`, `ocr_version`, `embedding_model`, `error`), `DocumentIngestionJob` (lease/retry: `scope`, `step`, `status`, `attempts`, `max_attempts`, `lease_owner/until`, `payload`, `result`), `DocumentProcessingStep` (журнал шагов), `DocumentPage`, `DocumentSpan` (`char_start/end`, `bbox`, `quote`, `text_hash`, `extractor_version`), `CaseEvidenceSpan` (связь доказательства с manifest/page/span/chunk, `source_ref`, `quote`, `text_hash`, `extraction_method`, `status`, `metadata_json`), `CaseFact`, `CaseAmountItem`.
- **Правовые снимки:** `LegalAct`, `LegalProvision` (`text_hash`), `LegalEdition` (`effective_from/to`, `consolidation_status`, `source_status`, `history_available`, `source_artifact_sha256`, `retrieved_at`, `extractor_version`, `record_hash`, `limitations`, `metadata_json`), `LegalSourceSnapshot` (`snapshot_id`, `provider`, `retrieved_at`, `manifest_hash`, `coverage_stats`, `limitations`, `metadata_json`).
- **Аудит/обратная связь/задачи:** `AuditEntry` (автоинкрементный `id`, `case_id`, `action`, `actor`, `details` JSON; комментарий о порядке по `id` из-за точности времени SQLite), `FeedbackSample`, `Feedback`, `JobRecord` (`kind`, `state`, `attempts`, `payload`, `result_draft_id/version`, `verification_status`).
- **Прочее:** `CasePassportRecord`, `CaseDeviation`, `DraftGapAnswer`, `User`, `UserSession`, `AuthEvent`.
- **Отсутствуют в моделях БД:** таблицы/сущности Dataset Registry, Model Registry, Training Run, Evaluation Run, Distillation Task/Example/Dataset Version/Model Version из ТЗ CDTP. Проверено поиском по `backend/app/models/entities.py` и `rg ModelRegistry|DatasetRegistry|distillation` — совпадений для registry-моделей нет.

## Миграции и диалекты

- `backend/alembic.ini` — `script_location = alembic`, URL не задаётся в ini (комментарий: берётся из `.env` в `env.py`), `file_template` с датой/временем/rev/slug.
- `backend/alembic/env.py:_database_url` — URL из `config.get_main_option("sqlalchemy.url")` или `build_database_url(get_settings())`; `run_migrations_offline`/`do_run_migrations`/`run_migrations_online` настраивают `render_as_batch=is_sqlite(url)`, `compare_type=True`; async engine через `create_async_engine`.
- `backend/alembic/versions/` — 8 миграций: `20261007_1810_0c875f68a577_initial_schema.py`, `20261008_1520_4a19f2c7e8b1_verification_sections_checked.py`, `20261103_1200_9b3e64d1c7aa_case_student_code.py`, `20261103_1300_c71d5aa40e63_case_is_archived.py`, `20261104_1200_d4f1a7c93b20_jobs_table.py`, `20261105_0900_a1c7f3e9d240_job_attempts.py`, `20261106_1200_c3f81a5b7d02_case_fact_registries.py`, `9c2f1a7d4b60_passport_and_deviations.py`. Содержимое миграций не анализировалось построчно — **НЕ ПРОВЕРЕНО** покрытие ими всех текущих таблиц/полей, включая ingestion/legal/fav-related таблицы.
- `backend/app/db/session.py:build_database_url` — приоритет: явный `DATABASE_URL`, иначе в development при не-настроенном PostgreSQL fallback на `sqlite+aiosqlite:///<storage_dir>/courtdraft.db`; иначе PostgreSQL DSN из `POSTGRES_*`. `_looks_unconfigured` сравнивает с дефолтами Settings.
- `backend/app/db/session.py:is_sqlite`, `create_engine_and_session` — SQLite: `connect_args={"timeout": 60}`; PostgreSQL: `pool_size=5`, `max_overflow=5`, `pool_pre_ping=True`, `pool_recycle=1800`. `expire_on_commit=False`, `autoflush=False`.
- `backend/app/db/session.py:_configure_sqlite` — PRAGMA `foreign_keys=ON`, `journal_mode=WAL`, `synchronous=NORMAL`, `busy_timeout=60000`; `isolation_level=None`; событие `begin` выполняет `BEGIN IMMEDIATE`.
- `backend/app/db/session.py:create_all` — создаёт все таблицы через `Base.metadata.create_all` (для тестов/демо, не боевая миграционная стратегия). `check_connection` делает `SELECT 1`. `describe_url` скрывает пароль.
- `backend/app/db/bootstrap.py:ALEMBIC_VERSION_TABLE`, `schema_needs_creation` — если есть `alembic_version`, create_all пропускается. `ensure_schema` создаёт схему только для пустой не-Alembic БД. `check_schema_drift` сравнивает колонки моделей и БД, возвращает missing; `MIGRATE_HINT` предлагает `alembic stamp ...`/`upgrade head`.
- Переносимость моделей заявлена в `backend/app/models/entities.py` (UUID, DateTime tz, String вместо Enum, JSON вместо JSONB). Реальная совместимость PostgreSQL runtime/миграций на живой БД — **НЕ ПРОВЕРЕНО**.

## Audit trail

- **DB audit:** `backend/app/models/entities.py:AuditEntry` — таблица `audit_entries`, `id` autoincrement Integer (порядок надёжнее `created_at` в SQLite), `case_id` FK SET NULL, `action`, `actor`, `details: JSON`, `created_at/updated_at` через mixin. `backend/app/db/repositories.py:AuditRepository.log` записывает действие без содержимого документов; `list_for_case` сортирует по `id desc`; `count_by_action` считает записи по action.
- **File hash-chain audit:** `backend/app/audit/chain.py` — append-only JSONL. `GENESIS` = 64 нуля; `_canonical` — JSON sort_keys/separators; `_last` читает последнюю запись; `append` пишет `seq`, `ts` UTC ISO seconds, `actor/role/action/case_id/run_id/status`, `prev_hash`, `hash=sha256(canonical)`, делает `fsync`; `verify` проверяет `prev_hash`, `hash`, `seq`, возвращает `ok/checked/broken_at`. Ограничение: фиксирует только переданные идентификаторы/статусы, не payload документов.
- **Ingestion step audit:** `backend/app/models/entities.py:DocumentProcessingStep` + `backend/app/db/case_evidence.py:DocumentProcessingStepRepository` (`create/update/list_for_job/latest_for_step/has_completed`) — журнал шагов обработки документа.
- **Auth audit:** `backend/app/models/entities.py:AuthEvent`.
- **Не обнаружено:** единый audit trail для датасетов/обучения/моделей/teacher-запросов; WORM-хранилище; подпись записей; внешний неизменяемый журнал. Наличие использования `audit.chain.append` в сервисах/API — **НЕ ПРОВЕРЕНО** (в этом аудите прочитан только модуль).

## Файловое хранилище

- `backend/app/storage/case_files.py:originals_root` — `<storage_dir>/originals`, mkdir. `_safe_name` санитизирует имя, обрезает до 180. `case_dir` — каталог дела.
- `backend/app/storage/case_files.py:save_original` — сохраняет `<sha256[:12]>_<safe_name>` в каталог дела, атомарно через `.part`+`replace`, не перезаписывает существующий файл; возвращает относительный путь от корня originals.
- `backend/app/storage/case_files.py:resolve` — проверяет traversal (`startswith` root resolve), возвращает файл или `None`. `delete_case_files`, `case_size_bytes`, `storage_summary` (cases/bytes/free_bytes).
- `backend/app/models/entities.py:CaseDocument.sha256` — хэш для дублей/неизменности. `backend/app/db/repositories.py:DocumentRepository.find_by_sha256` ищет дубликат по `sha256` в пределах дела.
- `backend/app/models/entities.py:DocumentManifest` хранит file/storage metadata и версионирование обработчиков (`document_version`, `extractor_version`, `ocr_version`, `embedding_model`, `source_hash`, `storage_path`). `backend/app/db/case_evidence.py:DocumentManifestRepository` — CRUD/find/list/count; `DocumentIngestionJobRepository` — очередь/lease/retry/requeue.
- `backend/app/services/legal_corpus.py:load_snapshot` ожидает `manifest.json` и `provisions.jsonl`, проверяет hash файлов/провизий/manifest (`manifest_hash`, `provisions_sha256`, `files_sha256`); `LegalCorpusError` при несовпадении. Это хранение правового снимка, не distillation dataset registry.
- Реальное размещение больших текстов вне БД для `CaseDocument.text` упомянуто комментарием в `entities.py:CaseDocument` («Фаза 5»), но механизм — **НЕ ПРОВЕРЕНО**.

## Корпус и датасеты

- **Corpus import pipeline:** `backend/app/corpus/models.py` — `Provenance` (source_name relative, source_sha256, locator, encoding), `RawRecord`, `NormRecord` (`identity`, `record_id` sha256), `PracticeRecord`, `SourceFile`, `Duplicate`, `OutputFile`, `CorpusManifest` (`format=courtdraft-corpus-manifest/v1`, `corpus_version`, `created_at`, `license`, `files`, `counts`, `codes`, `training_allowed`, `warnings`, `outputs`, `as_dict`), `ImportResult`. `parse_date` — строгий разбор без догадок.
- `backend/app/corpus/pipeline.py:ImportOptions/build_corpus/write_corpus/install_registry` — пайплайн: license check, read/classify, dedupe, anonymize practice, build registry, build outputs (`rag/laws.jsonl`, `rag/practice.jsonl`, optional `finetune/cpt_*`, `registry/*`, `provenance.jsonl`, `duplicates.jsonl`, `manifest.json`), atomic write через tmp dir + `os.replace`; corpus_version = sha256(pipeline+license+file hashes).
- `backend/app/corpus/registry.py:build_registry` — собирает реестр норм УК/УПК, требует `title/effective_from/text`, отклоняет несколько редакций одной статьи без явного выбора; выдаёт `RegistryBuild(files/articles/warnings)`.
- `backend/app/corpus/dedupe.py:content_key`, `dedupe_norms`, `dedupe_practice` — дедуп по нормализованному отпечатку; конфликт одинаковой редакции с разным текстом = ошибка.
- **Datasets parsing utilities:** `backend/app/datasets/court_decisions.py` — разбор/очистка/секции судебных решений (не API, подготовка данных). `backend/app/datasets/law_corpus.py` — разбор кодексов на статьи/чанки. `backend/app/datasets/__init__.py` экспортирует court_decisions helpers. Нет Dataset Registry, версий датасетов, train/val/test split-ов, manifest по задаче дистилляции.
- **Data dirs:** `data/demo/manifest.json` присутствует; `data/demo/output/result.json`, `data/passport_eval/case-*/expected.json` — fixtures/eval data. `data/cases/originals/...` содержит сохранённые оригиналы. Полный инвентарь `data/` и наличие distillation dataset artifacts — **НЕ ПРОВЕРЕНО** (glob был усечён).

## FAV-слой

- `backend/app/fav/schema.py` — контракты FAV (Pydantic, `extra="forbid", frozen=True`): `LABEL_SCHEMA_VERSION="fav-labels-1.0"`, `VALIDATOR_VERSION="fav-validator-1.0"`, enums `LabelSource/LinkStatus/DependencyKind/DatePrecision/DateKind/ReviewAction/TargetKind/DecisionMethod`, `ALLOWED_LINK_TRANSITIONS/can_transition`, модели `TextSpan`, `FactDate`, `SourceDocument`, `TextVersion`, `AnnotationVersion`, `FactMention`, `UniqueEvent`, `EventLink`, `EventLinkDecision`, `ReviewEvent`, `GoldMention/GoldLink/GoldEvent`, проверки `assert_gold_annotation`, `assert_gold_separation`. Инвариант `text[start:end]==quote` в схеме не проверяется — по комментарию должен проверяться хранилищем при записи.
- `backend/app/fav/store.py:FavStore` — append-only JSONL в root: `mentions.jsonl`, `events.jsonl`, `links.jsonl`, `reviews.jsonl`; `append_*` пишет одну JSON-строку под `threading.Lock`; `_read` валидирует каждую строку через Pydantic модель. Нет удаления/перезаписи, нет версий датасета, нет manifest/hash/split.
- `backend/app/fav/ids.py` — детерминированные `uuid5` ID (`mention_id`, `event_id`, `link_id`, `review_id`) в фиксированном namespace.
- **Соотношение с БД:** FAV — файловый/контрактный слой разметки фактов/событий; БД хранит доменные сущности дела (`CaseFact`, `CaseEvidenceSpan`, `FactRegistry`, `Feedback`, `AuditEntry` и др.) с другими схемами и назначением. Прямой маппинг FAV JSONL ↔ SQL таблицы/репозитории в просмотренных файлах не обнаружен. Интеграция FAV с сервисами/API/пайплайном обучения — **НЕ ПРОВЕРЕНО**.

## Чего не хватает для Dataset/Model Registry

- **Dataset Registry (ТЗ §6):** нет моделей/таблиц/сервисов реестра датасетов; нет версионированных каталогов `data/distillation/datasets/<task>/<version>/{train,validation,test}.jsonl`; нет `manifest.json` формата датасета с `dataset_id/version/task_type/counts/splits/source_distribution/difficulty_distribution/teacher_distribution/created_at/hashes/parent_version`; нет enforced split по `case_id`, near-duplicate/leakage checks, seed разбиения, immutable test set policy.
- **Model Registry (ТЗ §10):** нет модели/таблицы реестра моделей-адаптеров; нет полей `model_id/base_model/adapter/training_method/dataset_id/dataset_hash/training_config_hash/evaluation_id/status/created_at`; нет статусов `BASELINE/TRAINING/STAGING/ACCEPTED/REJECTED/DEPRECATED`; нет promote/rollback workflow.
- **Связанные реестры (ТЗ §9, §15):** нет Error Registry, Task Registry persistence, Teacher metadata storage, Evaluation reports registry, Training run registry. `AuditEntry` и `audit.chain` не покрывают lineage датасета/модели/эксперимента.
- **Хэши/происхождение:** точечные hash/provenance есть (`CaseDocument.sha256`, `DocumentManifest.source_hash`, `DocumentSpan.text_hash`, legal `text_hash/record_hash/manifest_hash`, corpus `CorpusManifest`/output SHA256, FAV deterministic IDs), но нет единого механизма data lineage/version manifest для distillation artifacts.
- **Хранилище артефактов:** нет определённого хранилища для больших датасетов/адаптеров/чекпойнтов/оценок вне git; политика хранения и retention — **НЕ ПРОВЕРЕНО**.

## Риски

- **Два audit-контура:** DB `AuditEntry` и file `audit.chain` существуют параллельно; без явной политики возможны расхождения, неполное покрытие событий или неверные ожидания по неизменяемости.
- **SQLite/PG расхождения:** код учитывает часть рисков (`render_as_batch`, FK pragma, WAL, busy timeout, BEGIN IMMEDIATE, DateTime tz, JSON не JSONB), но полная parity на миграциях/конкурентности/типах — **НЕ ПРОВЕРЕНО**.
- **bootstrap/create_all vs Alembic:** `ensure_schema` использует `create_all` только для пустой не-Alembic БД; drift check ловит missing columns, но не все классы drift/индексов/ограничений. Риск тихого расхождения при ручных изменениях.
- **Corpus manifest не равен Dataset Registry:** `corpus.CorpusManifest` и legal snapshot manifests решают provenance/целостность источников, но не дают train/val/test split, case-level leakage control, task schema/versioning для distillation.
- **FAV JSONL без dataset governance:** append-only и Pydantic-валидация есть, но нет неизменяемых версий датасета, hash manifest, split-а, блокировки теста, lineage parent_version.
- **PII/секреты в данных:** модели/комментарии предупреждают о PII, но фактические контуры обезличивания для будущих Teacher/датасетов в storage/registry слое не реализованы; риск утечки при будущей интеграции CDTP.
- **Отсутствие model/dataset registry:** без них нельзя воспроизводимо доказать, на каких данных обучена модель, какой hash/config использован, и безопасно делать staging/rollback/promote (прямое требование ТЗ §6/§10).

## НЕ ПРОВЕРЕНО

- Содержимое всех Alembic-миграций и их соответствие текущим моделям, особенно DocumentManifest/Ingestion/Legal/CaseEvidence таблицам.
- Реальное использование `app/audit/chain.py:append/verify` в сервисах/API и расположение audit JSONL-файла в runtime.
- Наличие/отсутствие distillation/data registry артефактов вне `backend/app`, `data`, `docs` (другие диски, внешние storage, CI artifacts).
- Runtime PostgreSQL совместимость, поведение миграций и блокировок на production-подобной конфигурации.
- Политики retention/backup/доступа для `data/cases/originals`, БД, audit/logs, будущих датасетов и model artifacts.
- Механизм выноса больших `CaseDocument.text` в ФС (упомянут в комментарии, реализация не подтверждена).
- Интеграция FAV JSONL с БД/сервисами/экспортом датасетов и проверка `text[start:end]==quote` на фактическом пути записи.