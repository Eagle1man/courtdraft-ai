# CKB — Storage & DB Audit (read-only)

> **Superseded audit.** Current implementation: `backend/app/models/ckb.py`.


Дата: 2026-12-06  
Ветка/коммит (по состоянию рабочей копии): `feat/fav-eir` / `ac717eb` (см. `docs/audit/CKB_BASELINE.md:7-14`).  
Scope: только аудит хранения/схемы/транзакций для CKB. Код/миграции/данные/конфиг не менялись. Полный `pytest` не запускался.

Пересечения (не дублирую): общий обзор репозитория — `docs/audit/CKB_REPOSITORY_RECONNAISSANCE.md`; фазовый baseline/gates — `docs/audit/CKB_BASELINE.md`, `docs/audit/CKB_WORKPLAN.md`; provenance/identity-семантика — `docs/audit/CKB_PROVENANCE_AUDIT.md`, `docs/audit/CKB_FACT_EVENT_CONFLICT_AUDIT.md` (этот отчёт фиксирует только storage/DB последствия).

## 1) ORM-конвенции и схема (CONFIRMED)

### Базовые конвенции
- Declarative Base + типовая карта: `Base` с `type_annotation_map = {dict[str, Any]: JSON, list[Any]: JSON}` (`backend/app/models/entities.py:55-59`).
- Общий mixin времени: `TimestampMixin.created_at/updated_at` = `DateTime(timezone=True)`, `server_default=func.now()`, `onupdate=func.now()` (`backend/app/models/entities.py:213-224`). Комментарий явно фиксирует требование timezone-aware для сравнений/дат (`entities.py:11-18`, `208-211`).
- Идентификаторы: везде `Uuid` PK с Python `uuid4()` default (`_uuid`, `entities.py:204-206`), кроме `AuditEntry.id` — `Integer` autoincrement по причине порядка аудита при секундной точности времени в SQLite (`entities.py:862-891`, причина в `884-889`).
- Enum-поля в ORM хранятся как `String`, не native DB Enum (`entities.py:20-23`, примеры `Case.status`, `CaseDocument.document_type`, `Draft.status` и т.д.). Реальные enum-классы — `StrEnum` (`CaseStatus`, `DocumentType`, `DraftStatus`, `VerificationStatus`, `IssueType`, `Severity`, `DraftAuthor`, `DocumentManifestStatus`, `IngestionJobStatus`, `FeedbackVerdict`, `FeedbackAuthorRole`; `entities.py:64-201`).
- JSON хранится как SQLAlchemy `JSON` (не `JSONB`) (`entities.py:5-9, 58`, массово в моделях: `metadata_json`, `payload`, `summary`, `details`, `citations`, `issues` и др.). Для полей, где имя колонки отличается от атрибута, используется `"metadata"` (`CaseDocument.metadata_json`, `LegalProvision.metadata_json`, `LegalEdition.metadata_json`, `LegalSourceSnapshot.metadata_json`; `entities.py:341-343, 1319-1321, 1348-1350, 1370-1372`).
- Денормализованный case-scope: почти все case-сущности несут `case_id` FK на `cases.id` (`CaseDocument`, `Participant`, `DocumentChunk`, `EvidenceItem`, `FactRegistry`, `DocumentManifest`, `DocumentIngestionJob`, `DocumentPage`, `DocumentSpan`, `CaseEvidenceSpan`, `CaseFact`, `CaseAmountItem`, `CaseEvent*`, `CasePartyPosition*`, `CaseDispute*`, `CaseContradiction*`, link-таблицы и др.; см. `entities.py` по классам). Это облегчает case-isolation фильтры и индексы.

### FK / каскады / NULL-семантика
- Основной паттерн владения case-данных: `ForeignKey("cases.id", ondelete="CASCADE")` (`CaseDocument`, `Participant`, `CaseAnalysis`, `Draft`, `EvidenceItem`, `DocumentChunk` (через document? см. ниже), `FactRegistry`, ingestion/evidence/fact/event/dispute таблицы; примеры `entities.py:248-250, 314-316, 449-451, 1069-1071, 1112-1114, 1180-1182`).
- `AuditEntry.case_id` — `SET NULL` (аудит переживает удаление дела) (`entities.py:871-873`); аналогично `DocumentManifest.case_document_id`, `DocumentPage.case_document_id`, `DocumentSpan.case_document_id`, `CaseEvidenceSpan` ссылки на документ/manifest/page/span/chunk, event mention/event links на document/evidence/event, contradiction refs и legal-ish ссылки используют `SET NULL` там, где запись должна пережить удаление связанного объекта (`entities.py:1141-1143, 1177-1179, 1202-1204, 1232-1246, 1419-1428, 1680-1704`).
- Link-таблицы фактов/сумм/позиций/споров/противоречий используют `CASCADE` на оба конца связи (`case_fact_evidence_links`, `case_amount_evidence_links`, `case_party_position_*_links`, `case_dispute_*_links`, `case_dispute_contradiction_links`; `entities.py:1271-1360, 1496-1598, 1664-1760`).
- ORM-relationship каскады объявлены точечно (`Case.documents/participants/drafts/analysis` = `all, delete-orphan`, `lazy="selectin"`; `CaseDocument.chunks`; `Draft.versions/verifications`; `entities.py:280-293, 348-350, 560-567`). Многие новые таблицы (facts/events/disputes/ingestion) не имеют ORM-relationship-коллекций в `Case` — доступ через репозитории/запросы (CONFIRMED по отсутствию обратных relationship).

### Индексы / уникальности / ограничения
- Уникальности предметной идентичности: `cases` не имеет unique на `case_number` (есть обычный индекс + составной `ix_cases_number_court`; `entities.py:258, 298`), уникальность enforced в сервисе `create_case()` проверкой `get_by_number` (`backend/app/services/case_service.py:76-89`).
- Уникальные бизнес-ключи: `draft_versions (draft_id, version)` (`entities.py:616-618`), `drafts (case_id, document_kind)` (`entities.py:559-561`), `case_passports.case_id` unique (`entities.py:1065-1067`), `event_type_profiles (event_type, version)` (`entities.py:1512-1514`), `case_disputes (case_id, dispute_key)` (`entities.py:1625-1631`), `case_contradictions (case_id, contradiction_key)` (`entities.py:1718-1724`), legal `act_id/provision_id/edition_id/snapshot_id` unique (`entities.py:1303, 1312, 1331, 1361`), `users.username` unique (`entities.py:1383`), `user_sessions.token_hash` unique (`entities.py:1401`).
- Link-таблицы защищены `UniqueConstraint` от дублей по роли связи (`fact_span_role`, `amount_span_role`, `pos_span_role`, `pos_fact_role`, `dispute_position_side`, `dispute_fact_role`, `dispute_span_role`, `dispute_contradiction`; `entities.py:1291-1296, 1336-1342, 1518-1529, 1557-1568, 1647-1658, 1684-1695, 1722-1733, 1760-1770`).
- Индексация case-scope и lookup: почти все case-таблицы имеют индекс по `case_id`; дополнительно составные индексы для типовых выборок (`ix_documents_case_type`, `ix_chunks_doc_index/case_id`, `ix_evidence_case_category`, `ix_case_events_case_*`, `ix_case_event_mentions_case_*`, `ix_case_disputes_case_status/type`, и т.д.; см. модели/миграции). Для ingestion job claim есть индекс только по `case_id` (`20261205_1704...:594-596`) — отдельного индекса по `(status, lease_until, created_at)` нет (HYPOTHESIS: при росте очереди claim_next будет сканировать больше строк).

### Наблюдаемые несоответствия/дрейф (CONFIRMED)
- `CasePassportRecord` в модели задаёт `index=True, unique=True` на `case_id` и `index=True` на `status` (`entities.py:1065-1074`), но baseline-миграция `20261205_1704...` сначала создала `ix_case_passports_case` (non-unique) + unique constraint `uq_case_passports_case`, затем в том же upgrade попыталась `drop_index/create_index`/`drop_constraint` (`20261205_1704...:704-719`, drop `730-735`). Это признак автогенерационного дрейфа/шума миграции и хрупкости upgrade на уже существующих БД.
- `CaseDeviation` в модели не объявляет index на `case_id`, но миграция создаёт/переименовывает индекс (`20261205_1704...:704-707`, `730-733`; модель `entities.py:1082-1094`). Аналогичный schema-code drift риск.
- Есть дублирующиеся/перекрывающиеся индексы (наследие автогенерации): `document_chunks` имеет и `ix_chunks_case_id`, и `ix_document_chunks_case_id`; аналогично в migration для event-таблиц есть и составные, и одиночные индексы по тем же полям (`20261007_1810...` для chunks; `20261205_1846...` для events/mentions/decisions).

## 2) Session / transaction / репозиторный паттерн (CONFIRMED)

- Движок/сессия создаются в `app/db/session.py`: `create_async_engine` + `async_sessionmaker(AsyncSession, expire_on_commit=False, autoflush=False)` (`backend/app/db/session.py:140-147`).
- `session_scope()` — единая обёртка: commit на успех, rollback на исключение, close всегда (`backend/app/services/case_service.py:32-47`). Репозитории принимают `AsyncSession` и делают `add/flush/execute`, не коммитят (`backend/app/db/repositories.py:78-155`, `case_evidence.py:62-115` и далее) — это совместимо с unit-of-work на уровне сервиса/роута.
- В API есть смешанный стиль: часть роутов полагается на `session_scope` dependency (`get_session()` в `api/routes/cases.py:70-82`, аналогично drafts/facts/passport/feedback/masking), но местами есть явный `await session.commit()` / `await session.rollback()` (`cases.py:356,523,533,543,575,676`; `drafts.py:579,600,1224`; `facts.py:100`; `passport.py:93,308`; `auth.py:74,90,109,160`). Это повышает риск двойных commit/границ при рефакторинге, но текущий паттерн в целом согласован с `session_scope` как внешней границей (HYPOTHESIS: риск средней степени при добавлении новых CKB endpoints).
- Bootstrap схемы: `ensure_schema()` использует `create_all` только если таблиц нет и Alembic не управлял схемой (`app/db/bootstrap.py:45-86`); `check_schema_drift()` сравнивает ORM-колонки с фактическими через inspector (`bootstrap.py:89-124`). `create_all` помечен как dev/one-off, миграции — через Alembic (`session.py:188-197`).

## 3) Портируемость SQLite ↔ PostgreSQL (CONFIRMED + ловушки)

### Что уже заложено правильно
- SQLite fallback в dev при не настроенном Postgres (`build_database_url`, `_looks_unconfigured`, `sqlite+aiosqlite:///{storage}/courtdraft.db`; `backend/app/db/session.py:44-103`).
- SQLite pragma/hooks: `PRAGMA foreign_keys=ON`, `journal_mode=WAL`, `synchronous=NORMAL`, `busy_timeout=60000`, `isolation_level=None`, `BEGIN IMMEDIATE` на `begin` (`session.py:157-185`). Это соответствует AGENTS-ловушкам.
- Alembic настроен на общий metadata/URL из app config и `render_as_batch=is_sqlite(url)` + `compare_type=True` (`backend/alembic/env.py:38-65`).
- Типы выбраны переносимо: `Uuid` вместо нативного PG UUID типа/строки вручную, `JSON` вместо `JSONB`, `String` вместо native Enum, timezone-aware `DateTime` (`entities.py:5-23, 213-224`).

### Подтверждённые ловушки / ограничения
- **Время/порядок**: SQLite хранит datetime с меньшей точностью; код это уже учитывает для аудита (integer PK для порядка; `entities.py:884-891`). Для CKB append-only истории нельзя опираться только на `created_at` для строгого порядка при одинаковой секунде.
- **Конкурентность SQLite**: нет row-level locks/SKIP LOCKED. `claim_next()` для ingestion jobs реализован как select кандидатов + условный `UPDATE ... WHERE id/status/lease_owner` и проверка `rowcount` (`backend/app/db/case_evidence.py:214-287`). Это рабочий оптимистичный паттерн для SQLite, но при PostgreSQL это не эквивалентно `FOR UPDATE SKIP LOCKED` по семантике ожиданий/масштабирования (HYPOTHESIS: для CKB build queue на PG лучше явный claim SQL/locking strategy).
- **SQLite DDL**: batch mode включён в Alembic (`alembic/env.py:45-47, 61-63`) — обязательное требование для ALTER TABLE.
- **FK enforcement**: зависит от pragma на connect (`session.py:157-185`); без него каскады/ссылочная целостность ведут себя иначе.
- **JSON portability**: хранение JSON переносимо, но запросы по JSON-содержимому не используются (поиск по репозиториям — только ORM select/update/delete). Для CKB нельзя закладываться на JSONB-операторы/GIN.
- **Timezone**: есть смешение в Python-side defaults: `TimestampMixin` использует `server_default=func.now()` (БД), но есть helper `_now()` с `datetime.now(tz=None)` (`entities.py:208-211`, не используется как column default) и много `datetime.now(UTC)` в репозиториях (`repositories.py:815-873, 856-868`; `case_evidence.py:216-287, 312-357`). При SQLite это может давать строки/значения разной формы/точности; на Postgres — `timestamptz` нормализует, но сравнение строкового payload (`next_retry_at` хранится ISO строкой в JSON, `case_evidence.py:249-257, 349-353`) остаётся application-level.

## 4) Concurrency / idempotency / history / supersession (CONFIRMED)

### Транзакции и конкурентные записи
- Общая модель — optimistic/session-scope, без явных `SELECT FOR UPDATE` в репозиториях (подтверждено поиском по репозиториям/сервисам; lock-режимов нет).
- Ingestion jobs: `claim_next()` — optimistic claim с lease (`lease_owner`, `lease_until`, `attempts`, статусный фильтр, условный update по ожидаемому status/owner) (`case_evidence.py:214-287`). Есть `renew_lease`, `release_lease`, `schedule_retry`, `requeue_expired` (`case_evidence.py:289-391`). Это хороший шаблон для CKB build job.
- Draft jobs (`jobs` table): восстановление после рестарта через `mark_interrupted()` / `claim_interrupted(max_attempts, kind)` с переводом в `FAILED` или повторную постановку в `PENDING` и инкрементом `attempts` (`repositories.py:780-887`). Есть `find_active(case_id, kind)` для предотвращения параллельного запуска того же kind (`repositories.py:700-718`).
- `CaseService.create_case()` проверяет уникальность номера отдельным select перед insert (`case_service.py:76-89`) — есть race window между check и insert (HYPOTHESIS: при конкурентном создании возможна гонка; в SQLite ограничится serialisation/ошибкой приложения, в PG также нет DB unique guarantee на `case_number`).

### Idempotency / replace-паттерны
- `AnalysisRepository.upsert()` — один анализ на case (`case_analyses.case_id` unique, `entities.py:449-453`, `repositories.py:354-377`).
- `CasePassportRepository.upsert()` — один паспорт на case (`entities.py:1065-1067`, `repositories.py:895-914`).
- `DocumentRepository.replace_chunks()` удаляет старые chunks и вставляет новые (`repositories.py:299-319`).
- Многие evidence/fact/event/dispute репозитории используют `replace_for_case()` = `delete ... where case_id` + вставка новых строк (`case_evidence.py:559-566, 656-662, 838-846`; аналогичные паттерны в репозиториях case_evidence для links/registries). Это идемпотентно на уровне «последнее состояние заменяет предыдущее», но **не append-only** и теряет историю версий/решений.
- `DocumentManifestRepository.find_by_hash(case_id, source_hash)` поддерживает дедупликацию на уровне manifest (`case_evidence.py:27-43`, модель имеет `source_hash`, `is_duplicate`, `document_version`; `entities.py:1115-1138`).
- Есть `DocumentVersion`/versioning-сервис на уровне ingestion (`app/services/document_versions.py` упоминается в CKB_BASELINE; модельно manifest хранит `document_version`/`case_document_id`/processing metadata).

### Append-only / supersession (фактическое состояние)
- Append-only фактически есть только для: `audit_entries` (integer sequence), `document_processing_steps` (журнал шагов), `case_event_identity_decisions`, `case_event_merge_log`, `draft_versions`, `verifications`, `feedback` (по смыслу записей; schema не запрещает update, но репозитории в основном add/list). CONFIRMED по моделям/репозиториям.
- Supersession как first-class механизм есть ограниченно: `case_events.merged_into_event_id` + `merge_group_id` + `case_event_merge_log` фиксируют merge/split историю (`entities.py:1447-1461`, `1544-1563`); это ближайший существующий паттерн к CKB supersession.
- Для facts/amounts/positions/disputes/contradictions явных полей `superseded_by`, `version`, `valid_from/to`, `is_current` нет (CONFIRMED по моделям `CaseFact`, `CaseAmountItem`, `CasePartyPosition`, `CaseDispute`, `CaseContradiction`). Текущая семантика — mutable row / replace-for-case.

## 5) Case isolation (схема / запросы)

- Схема: почти все данные дела имеют `case_id` с FK на `cases.id` (см. раздел 1). Это хороший базовый tenant boundary.
- Репозитории case-scoped: выборки почти всегда фильтруют по `case_id` (`DocumentRepository.list_for_case/count_for_case/find_by_sha256` с optional case_id; `case_evidence` репозитории принимают `case_id`; `repositories.py:271-297, 248-269`, `case_evidence.py:45-57, 77-114`).
- Потенциальные риски изоляции:
  - `DocumentRepository.find_by_sha256()` допускает поиск без `case_id` (`repositories.py:248-269`) — удобно для глобального дедупа, но опасно для CKB, если использовать без явного scope.
  - `CaseRepository.get_by_number()` не scoped по court/owner/student (`repositories.py:103-108`), а уникальности в БД нет; сервис использует его для глобальной проверки (`case_service.py:86-89`).
  - Некоторые таблицы содержат `case_id`, но часть связей дублирует scope не через composite FK (например link tables имеют `case_id` и FK на объекты, но БД не гарантирует, что связанный fact/span принадлежит тому же case). Это application-level invariant (HYPOTHESIS: риск cross-case link при ошибке кода).
  - Для CKB build/query необходимо требовать `case_id` во всех входных контрактах и репозиторных методах; не допускать глобальных lookup без явного режима.

## 6) Что уже можно переиспользовать под CKB (CONFIRMED)

### Расширять / использовать как есть
- `cases`, `case_documents`, `document_chunks`, `document_manifests/pages/spans`, `case_evidence_spans` — уже образуют provenance-цепочку ingestion → span (`entities.py:303-520, 1112-1270`).
- `case_facts` + `case_fact_evidence_links` — ближайший storage для факт-утверждений с evidence links (`entities.py:1210-1228, 1271-1302`).
- `case_events`, `case_event_mentions`, `event_type_profiles`, `case_event_identity_decisions`, `case_event_merge_log` — уже покрывают event/entity-like identity + merge/supersession audit (`entities.py:1427-1563`).
- `case_party_positions` (+ links) — уже содержит `assertion_text`, quote, evidence/doc refs (`entities.py:1466-1495`) и может быть источником/адаптером для CKB assertions.
- `case_disputes` / `case_contradictions` (+ links) — уже есть conflict/dispute storage primitives (`entities.py:1601-1760`).
- `jobs` / `document_ingestion_jobs` — шаблоны job-state, lease, retry, restart recovery (`entities.py:971-1043, 1145-1170`; `repositories.py:700-887`; `case_evidence.py:214-391`).
- `audit_entries` — общий audit log (append-only по смыслу, integer ordering) (`entities.py:862-891`).

### Новые таблицы, вероятно нужные для CKB (HYPOTHESIS, для GATE 2)
- `ckb_build_runs` / `ckb_manifests` (или один manifest + build run): версия сборки CKB на case, входные hash'и/источники, статус, lease/attempt, error, published_at, supersedes_build_id. Нужна для idempotent/concurrent build и rollback.
- `ckb_assertions` (или view/adapter над fact/position): нормализованное утверждение с case_id, assertion_type, subject/object refs, polarity/modal/status, confidence, source span refs, canonical_text_hash, superseded_by/build_id. `CasePartyPosition.assertion_text`/`CaseFact` покрывают только часть.
- `ckb_entities` + `ckb_entity_mentions` (или адаптер к participants/event actors): явные сущности/aliases/role normalization; сейчас participant/person data размазаны (`participants`, event actor_text/counterparty_text, party positions).
- `ckb_conflicts` / `ckb_conflict_links`: существующие `case_contradictions`/`case_disputes` близки, но CKB нужен явный контракт конфликта assertion-vs-assertion с provenance и lifecycle (open/resolved/superseded) — возможно расширение существующих таблиц + таблица связей к assertions.
- `ckb_questions` / `ckb_gaps`: в существующей схеме есть `CaseAnalysis.unresolved_questions` (JSON) и draft gap answers (`draft_gap_answers`), но нет case-level CKB question registry с provenance/status/supersession.
- `ckb_wiki_pages` + `ckb_wiki_page_versions` / `ckb_publications`: материализованный Markdown/Wiki snapshot, атомарная публикация, rollback pointer (published manifest/version). Текущих таблиц для wiki manifest/version нет.

## 7) Миграционная стратегия и rollback (CONFIRMED + рекомендации)

### Текущее состояние
- Alembic есть, 13 миграций, линейная цепочка ревизий (`backend/alembic/versions/*`, head `4a42372ae6fa` по CKB_BASELINE).
- Миграции в основном автогенерированы, используют `batch_alter_table` и `sa.JSON/sa.Uuid/DateTime(timezone=True)` (совместимо с SQLite/PG паттерном проекта).
- `upgrade/downgrade` присутствуют во всех просмотренных миграциях (initial, baseline, fact/amount links, events, disputes/contradictions).

### Риски миграций для CKB
- Добавление новых таблиц безопаснее, чем reshape существующих (`case_facts/events/disputes`) на SQLite (batch rewrite).
- Миграция `20261205_1704...` показывает риск дрейфа/повторного create-index/drop-index в одном upgrade; для CKB нужен ручной review автогенерации.
- Любые новые уникальные ограничения на существующих данных потребуют pre-backfill/cleanup.
- Для SQLite нужен аккуратный порядок FK при batch-операциях; для Postgres — обычные `ALTER TABLE ... ADD COLUMN` предпочтительнее.

### Рекомендованный подход (HYPOTHESIS)
1. Сначала additive-миграции: новые `ckb_*` таблицы + индексы + FK, без разрушительных изменений существующих таблиц.
2. Затем backfill/adapters из существующих facts/events/positions/disputes в CKB read model.
3. Включение build/write-path только под feature flag (`CASE_KNOWLEDGE_WIKI_ENABLED=false` по умолчанию, уже отражено в workplan).
4. Rollback: откат кода + downgrade последней additive-миграции; для данных — оставить таблицы, но не публиковать manifest (soft rollback) либо drop CKB tables в downgrade, если нет прод-данных.
5. Для publish-операций хранить `published_manifest_id`/pointer атомарно в одной транзакции.

## 8) Рекомендации для GATE 2 (DB-contract focus)

1. **Зафиксировать canonical storage contract**: что является source-of-truth (existing fact/event tables vs new ckb_assertion tables) и какие поля обязательны для provenance (`case_id`, `document_id`/`manifest_id`, `page`, char offsets/bbox/quote hash, source_ref).
2. **Сделать build idempotent/concurrent-safe**: отдельная build-run таблица с уникальным active-build ключом на `(case_id, build_kind)` или optimistic lease; запретить два активных build на один case тем же механизмом, что `jobs.find_active`/`claim_next`.
3. **Не использовать replace-for-case для CKB truth**: для assertion/conflict/question/wiki history нужен append-only + `superseded_by`/`is_current`/`build_id`/`published_at`.
4. **Усилить case isolation на уровне БД где возможно**: для link tables рассмотреть composite FK или CHECK/trigger-эквивалент через сервисный invariant + тесты; минимум — обязательный `case_id` в API/репозиториях и запрет глобальных lookup по hash/id без case scope в CKB path.
5. **Порядок и время**: для CKB history добавить монотонный sequence (`bigint`/integer autoincrement) или явный `version_no` внутри case/build; не полагаться на `created_at` в SQLite.
6. **Индексы под read model**: заранее спроектировать индексы `(case_id, status/is_current)`, `(case_id, entity_id)`, `(case_id, build_id)`, уникальность `(case_id, canonical_key, build_id|version)` для дедупа.
7. **JSON discipline**: хранить только payload/metadata в JSON; поля для фильтрации/уникальности/статусов — обычными колонками (status/type/date/ids/confidence). Не вводить JSONB-only запросы.
8. **Migration hygiene**: ручная проверка автогенерации Alembic, особенно индексы/constraints на SQLite batch; отдельная миграция на добавление недостающих ограничений только после data audit.

## 9) Риски (severity)

- **HIGH — Нет DB-гарантии единственного active CKB build на case.** Сейчас есть только app-level паттерны (`find_active`, optimistic claim) в jobs/ingestion (`repositories.py:700-718`, `case_evidence.py:214-287`). Для CKB build race возможен без уникального ограничения/lease-контракта.
- **HIGH — Replace-for-case разрушает историю.** Текущий паттерн `delete+insert` для facts/events/links (`case_evidence.py:559-566, 656-662, 838-846`) несовместим с требованиями CKB auditability/supersession.
- **MEDIUM — Case isolation частично application-level.** Link tables содержат `case_id`, но нет DB-гарантии, что связанный объект того же case; есть глобальный `find_by_sha256()`/`get_by_number()` без строгого scope (`repositories.py:103-108, 248-269`).
- **MEDIUM — Временная точность/ordering в SQLite.** `created_at` не подходит как строгий порядок; нужен sequence/version (`entities.py:884-891` как существующий прецедент).
- **MEDIUM — Migration drift/autogen noise.** `20261205_1704` содержит подозрительные drop/create для passport/deviation индексов/constraints (`20261205_1704...:704-735`).
- **LOW — Индексный шум/дубли.** Лишние индексы увеличивают стоимость записи на SQLite (events/chunks).
- **LOW — Смешение явных commit() в routes при наличии session_scope.** Не баг само по себе, но усложняет будущие CKB транзакции (`api/routes/*`).

## 10) UNKNOWN / needs verification

- UNKNOWN: есть ли фактические DB unique constraints/indexes в текущей локальной БД, отличающиеся от ORM/миграций (проверка потребовала бы выполнения инспекции БД/тестов; не выполнялось).
- UNKNOWN: какой путь будет выбран для CKB source-of-truth (расширение `case_facts/case_events/...` vs новые `ckb_*` таблицы). Решение влияет на миграционную стратегию и rollback.
- UNKNOWN: требования к объёму CKB (число assertions/pages на case) и допустимой латентности build; от этого зависит нужен ли композитный индекс/партиционирование (для PG) или достаточно текущего подхода.
- UNKNOWN: нужен ли глобальный cross-case дедуп/поиск (сейчас `find_by_sha256` допускает global mode) — для CKB по умолчанию лучше запретить.
- UNKNOWN: будет ли CKB publication требовать атомарного переключения «активного wiki manifest» на уровне одной строки-указателя (таблица отсутствует).

## Evidence / проверенные файлы

- `backend/app/models/entities.py` (ORM модели, enums, mixin, индексы/constraints/FK).
- `backend/app/db/session.py` (URL selection, SQLite/Postgres engine, PRAGMA, WAL, busy_timeout, BEGIN IMMEDIATE, create_all).
- `backend/app/db/bootstrap.py` (create_all guard, schema drift check).
- `backend/app/db/repositories.py` (transaction usage pattern через flush, upsert/replace, job recovery/claim logic).
- `backend/app/db/case_evidence.py` (ingestion job claim/retry/lease, replace-for-case patterns).
- `backend/app/services/case_service.py` (session_scope commit/rollback, create_case uniqueness check).
- `backend/app/api/routes/cases.py` (session dependency + manual commits/rollbacks).
- `backend/alembic/env.py` (render_as_batch, compare_type, URL wiring).
- `backend/alembic/versions/20261007_1810_0c875f68a577_initial_schema.py` (initial schema/index/FK pattern).
- `backend/alembic/versions/20261205_1704_8c79e5eefc4b_baseline_missing_orm_tables.py` (bulk additive migration, drift signals).
- `backend/alembic/versions/20261205_1800_b2d4e6f8a1c3_case_fact_amount_evidence_links.py` (link tables/unique constraints).
- `backend/alembic/versions/20261205_1846_684b915dc527_case_events_registry.py` (events/identity/merge log schema).
- `backend/alembic/versions/20261206_0604_4a42372ae6fa_phase4_dispute_contradiction_registry.py` (disputes/contradictions/positions/links).
- `docs/architecture.md`, `docs/architecture/current-architecture.md` (архитектурный контекст; ограничения/статус).
- `docs/audit/CKB_BASELINE.md`, `docs/audit/CKB_WORKPLAN.md` (gate/пересечения).

Команды/результаты: использовались только read-only команды PowerShell (`Get-ChildItem`, `Get-Content`, `rg`, `Select-Object`) для просмотра файлов; выводы приведены в процессе анализа. Мутаций кода/БД/миграций/конфига не выполнялось. Создан только этот отчёт.