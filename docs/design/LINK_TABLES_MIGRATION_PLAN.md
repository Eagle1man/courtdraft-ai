# План миграции link-таблиц фактов/сумм к evidence spans (Phase 2, M2.001)

Статус: проект (design-only). Код, ORM-модели, миграции и тесты не менялись.  
Дата: 2026-12-05.  
Задача: спроектировать additive-миграцию для `case_fact_evidence_links` и `case_amount_evidence_links` как первого шага Phase 2 (переход от JSON `evidence_span_ids` к явным связям; JSON не удалять).

## 0. Основание (фактическое состояние)

Прочитанные источники:
- `docs/design/DATABASE_MIGRATION_PLAN.md` (M2.001 — первый шаг Phase 2).
- `docs/design/PHASE_1A_REPORT.md` (baseline `8c79e5eefc4b` принят на SQLite; Postgres smoke не выполнен).
- `docs/design/EVENT_IDENTITY_RULES.md` (§7.3 рекомендует `case_fact_evidence_links`; §7.4 оставляет `case_facts.evidence_span_ids` для совместимости).
- `backend/alembic/versions/20261205_1704_8c79e5eefc4b_baseline_missing_orm_tables.py` (head/down_revision контекст).
- `backend/app/models/entities.py` (`CaseFact.evidence_span_ids`, `CaseAmountItem.evidence_span_ids`, `CaseEvidenceSpan`).

Текущее состояние данных/кода (важно для backfill):
- `CaseFact.evidence_span_ids` и `CaseAmountItem.evidence_span_ids` — JSON-списки (default `[]`), канонического линка в БД нет.
- `case_evidence_trace._fact_rows_from_registry()` пишет факты/amounts из fact registry с `evidence_span_ids=[]`, но сохраняет `legacy_source` (quote/page/anchor из extraction source).
- `case_evidence_trace._amount_items_from_pack()` пишет amount-кандидаты из EvidencePack с `evidence_span_ids=[]`.
- `case_evidence_trace.dual_write_evidence_pack()` создаёт `case_evidence_spans` из EvidencePack и пытается привязать их к ingestion `document_spans`; у span сохраняются `quote`, `text_hash`, `source_ref`, `page_number`, `document_id/manifest_id/span_id`, `metadata_json.source/chunk_anchor/order`.
- `case_trace_context.load_case_trace_context()` и verification/pipeline читают `evidence_span_ids` из JSON; поэтому JSON нельзя удалять/обнулять на Phase 2.

## 1. Точная схема таблиц

Общие правила (совместимость с проектом):
- Типы только переносимые: `Uuid`, `String`, `Text`, `Integer`, `Float`, `Boolean`, `DateTime(timezone=True)`, `JSON`.
- `server_default=sa.text('(CURRENT_TIMESTAMP)')` для `created_at/updated_at` (как в baseline).
- PK: `id` UUID.
- `case_id` обязателен для изоляции дела, каскадной очистки и быстрых выборок.
- ORM-модели (будущие) должны использовать те же имена таблиц/колонок/индексов/constraints; для индексов `index=True` в SQLAlchemy даст `ix_<table>_<column>`, поэтому ниже имена совпадают с этим паттерном. Уникальные/composite constraints задавать явно через `__table_args__` с теми же `name=...`.

### 1.1 `case_fact_evidence_links`

Назначение: явная связь нормализованного факта (`case_facts`) с доказательным фрагментом (`case_evidence_spans`) с ролью и статусом сопоставления цитаты.

| Колонка | Тип | Nullable | Default / server_default | FK / ondelete | Описание |
|---|---|---:|---|---|---|
| `id` | `Uuid` | no | Python UUID в ORM (`default=_uuid`) | PK | ID связи. |
| `case_id` | `Uuid` | no | — | FK `cases.id` ON DELETE CASCADE | Дело-владелец (денормализация для индекса/изоляции). |
| `fact_id` | `Uuid` | no | — | FK `case_facts.id` ON DELETE CASCADE | Факт. |
| `evidence_span_id` | `Uuid` | no | — | FK `case_evidence_spans.id` ON DELETE CASCADE | Evidence span. |
| `link_role` | `String(40)` | no | `'supports'` (server_default не обязателен; в ORM default) | — | Роль связи: `supports|source|contradicts|context` (валидируется в коде, не native Enum). |
| `quote_match_status` | `String(30)` | no | `'unverified'` | — | Статус сопоставления: `exact|normalized|id_match|unresolved|unverified|ambiguous`. |
| `confidence` | `Float` | yes | `NULL` | — | Уверенность линковки (0..1), если применимо. |
| `backfill_key` | `String(120)` | yes | `NULL` | — | Детерминированный ключ источника backfill (для идемпотентности). |
| `metadata_json` | `JSON` | no | `{}` | — | Детали: `source`, `legacy_fact_id`, `legacy_source`, `match_method`, `resolver_version`, `notes`. |
| `created_at` | `DateTime(timezone=True)` | no | `server_default=sa.text('(CURRENT_TIMESTAMP)')` | — | Время создания. |
| `updated_at` | `DateTime(timezone=True)` | no | `server_default=sa.text('(CURRENT_TIMESTAMP)')` | — | Время обновления. |

Ограничения/индексы (точные имена):
- PK: `pk_case_fact_evidence_links` (явно в migration; ORM может использовать naming convention/default, но имя фиксируем в ревизии).
- FK: `fk_case_fact_evidence_links_case_id_cases` (`case_id` -> `cases.id`, ON DELETE CASCADE).
- FK: `fk_case_fact_evidence_links_fact_id_case_facts` (`fact_id` -> `case_facts.id`, ON DELETE CASCADE).
- FK: `fk_case_fact_evidence_links_evidence_span_id_case_evidence_spans` (`evidence_span_id` -> `case_evidence_spans.id`, ON DELETE CASCADE).
- UNIQUE: `uq_case_fact_evidence_links_fact_span_role` (`fact_id`, `evidence_span_id`, `link_role`).
- INDEX: `ix_case_fact_evidence_links_case_id` (`case_id`).
- INDEX: `ix_case_fact_evidence_links_fact_id` (`fact_id`).
- INDEX: `ix_case_fact_evidence_links_evidence_span_id` (`evidence_span_id`).
- INDEX: `ix_case_fact_evidence_links_case_id_fact_id` (`case_id`, `fact_id`) — для выборки линков факта в пределах дела.
- INDEX: `ix_case_fact_evidence_links_backfill_key` (`backfill_key`) — для идемпотентного upsert/проверки backfill (не unique, т.к. один ключ может быть диагностическим; уникальность обеспечивается бизнес-ключом + unique constraint ниже при необходимости).

Опциональный (рекомендуемый, если backfill будет писать ключ на каждую строку): дополнительный UNIQUE `uq_case_fact_evidence_links_backfill_key` (`backfill_key`) **только** если принято решение, что backfill_key всегда не-NULL для backfill-строк и глобально уникален. Без этого safer-вариант: оставить только non-unique index и дедуп по (`fact_id`,`evidence_span_id`,`link_role`) + детерминированный key в metadata. Для Phase 2 безопаснее **не** вводить partial unique (непереносимо) и **не** требовать NOT NULL на backfill_key.

### 1.2 `case_amount_evidence_links`

Назначение: явная связь денежного элемента (`case_amount_items`) с evidence span.

| Колонка | Тип | Nullable | Default / server_default | FK / ondelete | Описание |
|---|---|---:|---|---|---|
| `id` | `Uuid` | no | Python UUID в ORM | PK | ID связи. |
| `case_id` | `Uuid` | no | — | FK `cases.id` ON DELETE CASCADE | Дело-владелец. |
| `amount_item_id` | `Uuid` | no | — | FK `case_amount_items.id` ON DELETE CASCADE | Денежный элемент. |
| `evidence_span_id` | `Uuid` | no | — | FK `case_evidence_spans.id` ON DELETE CASCADE | Evidence span. |
| `link_role` | `String(40)` | no | `'supports'` | — | Роль связи: `supports|source|context|contradicts`. |
| `quote_match_status` | `String(30)` | no | `'unverified'` | — | Статус сопоставления (`exact|normalized|id_match|unresolved|unverified|ambiguous`). |
| `confidence` | `Float` | yes | `NULL` | — | Уверенность линковки. |
| `backfill_key` | `String(120)` | yes | `NULL` | — | Детерминированный ключ backfill. |
| `metadata_json` | `JSON` | no | `{}` | — | Детали источника/резолва. |
| `created_at` | `DateTime(timezone=True)` | no | `server_default=sa.text('(CURRENT_TIMESTAMP)')` | — | Время создания. |
| `updated_at` | `DateTime(timezone=True)` | no | `server_default=sa.text('(CURRENT_TIMESTAMP)')` | — | Время обновления. |

Ограничения/индексы (точные имена):
- PK: `pk_case_amount_evidence_links`.
- FK: `fk_case_amount_evidence_links_case_id_cases` (`case_id` -> `cases.id`, ON DELETE CASCADE).
- FK: `fk_case_amount_evidence_links_amount_item_id_case_amount_items` (`amount_item_id` -> `case_amount_items.id`, ON DELETE CASCADE).
- FK: `fk_case_amount_evidence_links_evidence_span_id_case_evidence_spans` (`evidence_span_id` -> `case_evidence_spans.id`, ON DELETE CASCADE).
- UNIQUE: `uq_case_amount_evidence_links_amount_span_role` (`amount_item_id`, `evidence_span_id`, `link_role`).
- INDEX: `ix_case_amount_evidence_links_case_id` (`case_id`).
- INDEX: `ix_case_amount_evidence_links_amount_item_id` (`amount_item_id`).
- INDEX: `ix_case_amount_evidence_links_evidence_span_id` (`evidence_span_id`).
- INDEX: `ix_case_amount_evidence_links_case_id_amount_item_id` (`case_id`, `amount_item_id`).
- INDEX: `ix_case_amount_evidence_links_backfill_key` (`backfill_key`).

### 1.3 Соответствие ORM (чтобы не было drift)

При добавлении ORM-моделей в `backend/app/models/entities.py` нужно зафиксировать:
- `__tablename__ = "case_fact_evidence_links"` / `"case_amount_evidence_links"`.
- колонки и типы 1:1 как выше.
- `case_id/fact_id/amount_item_id/evidence_span_id` — `mapped_column(..., ForeignKey("...", ondelete="CASCADE"), nullable=False, index=True)` **но** не полагаться на auto-name уникальных/composite индексов; composite/unique задать в `__table_args__`.
- `__table_args__` должен включать:
  - `UniqueConstraint("fact_id", "evidence_span_id", "link_role", name="uq_case_fact_evidence_links_fact_span_role")`
  - `Index("ix_case_fact_evidence_links_case_id_fact_id", "case_id", "fact_id")`
  - `Index("ix_case_fact_evidence_links_backfill_key", "backfill_key")`
  (аналогично для amount links)
- Если в проекте появится `MetaData(naming_convention=...)`, имена PK/FK должны совпасть с указанными; до этого в миграции FK/PK именуются явно.

## 2. Новая Alembic-ревизия

### 2.1 Идентификаторы ревизии

- Файл: `backend/alembic/versions/20261205_<HHMM>_<rev>_case_fact_amount_evidence_links.py` (точный timestamp/rev задаётся при реализации; префикс даты/времени — по локальному времени создания).
- `revision`: `<new_rev>` (slug/hex, уникальный).
- `down_revision`: `'8c79e5eefc4b'` (текущий head baseline).
- `branch_labels = None`, `depends_on = None`.

### 2.2 Порядок upgrade (детерминированный)

1. `op.create_table('case_fact_evidence_links', ...)` со всеми колонками, PK и FK (FK объявлены внутри create_table для чистого create).
2. `with op.batch_alter_table('case_fact_evidence_links', schema=None) as batch_op:` создать индексы и unique constraint в фиксированном порядке:
   - `ix_case_fact_evidence_links_case_id`
   - `ix_case_fact_evidence_links_fact_id`
   - `ix_case_fact_evidence_links_evidence_span_id`
   - `ix_case_fact_evidence_links_case_id_fact_id`
   - `ix_case_fact_evidence_links_backfill_key`
   - `uq_case_fact_evidence_links_fact_span_role` (unique)
3. `op.create_table('case_amount_evidence_links', ...)`.
4. `with op.batch_alter_table('case_amount_evidence_links', schema=None) as batch_op:` создать индексы/unique:
   - `ix_case_amount_evidence_links_case_id`
   - `ix_case_amount_evidence_links_amount_item_id`
   - `ix_case_amount_evidence_links_evidence_span_id`
   - `ix_case_amount_evidence_links_case_id_amount_item_id`
   - `ix_case_amount_evidence_links_backfill_key`
   - `uq_case_amount_evidence_links_amount_span_role`

Примечание по batch для SQLite: `create_table` на SQLite выполняется напрямую; batch используется для индексов/constraints единообразно с baseline-стилем проекта и для безопасной переносимости паттерна. Если при реализации будет выбран `op.create_index(...)` напрямую (как часть create), имена должны остаться теми же. Предпочтительный стиль — как в baseline: таблица, затем batch_alter_table для индексов.

### 2.3 Порядок downgrade (строго обратный)

1. `with op.batch_alter_table('case_amount_evidence_links') as batch_op:` удалить индексы/unique в обратном порядке:
   - drop `uq_case_amount_evidence_links_amount_span_role`
   - drop `ix_case_amount_evidence_links_backfill_key`
   - drop `ix_case_amount_evidence_links_case_id_amount_item_id`
   - drop `ix_case_amount_evidence_links_evidence_span_id`
   - drop `ix_case_amount_evidence_links_amount_item_id`
   - drop `ix_case_amount_evidence_links_case_id`
2. `op.drop_table('case_amount_evidence_links')`
3. `with op.batch_alter_table('case_fact_evidence_links') as batch_op:` удалить unique/индексы в обратном порядке.
4. `op.drop_table('case_fact_evidence_links')`

### 2.4 Шаблон ревизии (ориентир для реализации)

```python
# revision identifiers
revision = "<new_rev>"
down_revision = "8c79e5eefc4b"

def upgrade() -> None:
    op.create_table(
        "case_fact_evidence_links",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("fact_id", sa.Uuid(), nullable=False),
        sa.Column("evidence_span_id", sa.Uuid(), nullable=False),
        sa.Column("link_role", sa.String(length=40), nullable=False),
        sa.Column("quote_match_status", sa.String(length=30), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("backfill_key", sa.String(length=120), nullable=True),
        sa.Column("metadata_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.ForeignKeyConstraint(["case_id"], ["cases.id"], ondelete="CASCADE", name="fk_case_fact_evidence_links_case_id_cases"),
        sa.ForeignKeyConstraint(["fact_id"], ["case_facts.id"], ondelete="CASCADE", name="fk_case_fact_evidence_links_fact_id_case_facts"),
        sa.ForeignKeyConstraint(["evidence_span_id"], ["case_evidence_spans.id"], ondelete="CASCADE", name="fk_case_fact_evidence_links_evidence_span_id_case_evidence_spans"),
        sa.PrimaryKeyConstraint("id", name="pk_case_fact_evidence_links"),
    )
    with op.batch_alter_table("case_fact_evidence_links", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_case_fact_evidence_links_case_id"), ["case_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_case_fact_evidence_links_fact_id"), ["fact_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_case_fact_evidence_links_evidence_span_id"), ["evidence_span_id"], unique=False)
        batch_op.create_index("ix_case_fact_evidence_links_case_id_fact_id", ["case_id", "fact_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_case_fact_evidence_links_backfill_key"), ["backfill_key"], unique=False)
        batch_op.create_unique_constraint("uq_case_fact_evidence_links_fact_span_role", ["fact_id", "evidence_span_id", "link_role"])

    # затем case_amount_evidence_links аналогично
```

Примечание: использовать `batch_op.f(...)` для одно-колоночных индексов допустимо (совпадает с baseline). Для composite/unique имя задавать строкой явно.

## 3. Обратимость downgrade

Требование: **drop links only, данные не трогать**.

Соблюдение:
- `upgrade()` создаёт только 2 новые таблицы и их индексы/constraints. Никаких изменений в `case_facts`, `case_amount_items`, `case_evidence_spans`, JSON-полях или существующих данных.
- `downgrade()` удаляет только индексы/constraints/таблицы `case_amount_evidence_links` и `case_fact_evidence_links`.
- `downgrade()` не удаляет/не переписывает `case_facts.evidence_span_ids`, `case_amount_items.evidence_span_ids`, `legacy_source`, `metadata_json`.
- Backfill (если будет выполняться отдельно от миграции схемы) не делает destructive update: он только добавляет строки в link-таблицы и, опционально, может дополнять `metadata_json.backfill` маркерами. Рекомендуемый режим backfill для Phase 2: **только insert в link-таблицы**, без изменения legacy JSON.

Ограничение отката данных: при downgrade link-таблицы будут потеряны (это ожидаемо). Восстановление — повторный `upgrade` + повторный идемпотентный backfill. Поэтому перед применением в non-dev среде нужен backup.

## 4. Backfill: связывание существующих фактов/сумм со spans

### 4.1 Источники данных

- `case_facts.evidence_span_ids` (JSON list) — основной явный источник, если уже заполнен.
- `case_facts.legacy_source` — fallback для fact_registry фактов (может содержать `quote`, `page`, `paragraph`, `anchor`, `document_id`/filename-подобные поля в зависимости от extraction source).
- `case_facts.metadata_json` — возможные технические маркеры.
- `case_amount_items.evidence_span_ids` / `metadata_json` / `legal_basis`.
- `case_evidence_spans` — целевой канонический слой (`id`, `case_id`, `document_id`, `manifest_id`, `span_id`, `quote`, `text_hash`, `page_number`, `char_start/end`, `source_ref`, `metadata_json`).
- `document_spans` / `document_pages` / `document_manifests` — только для уточняющего резолва, если нужно; основной резолв выполнять через `case_evidence_spans`.

### 4.2 Алгоритм backfill (идемпотентный)

Backfill выполняется отдельной job/скриптом (не в Alembic migration, не в startup). Feature flag: `EVIDENCE_REGISTRY_V2_ENABLED=false` по умолчанию; backfill-job включается отдельным флагом/командой.

Для каждого `CaseFact` (batch по `case_id`, детерминированный порядок `created_at,id`):

1. **Собрать кандидатов ID** из `evidence_span_ids`:
   - нормализовать элементы к строкам UUID;
   - отбросить пустые/невалидные UUID с логом-счётчиком (`invalid_span_id`), без падения всего прогона.
2. **Прямой резолв по ID (самый надёжный)**:
   - выбрать `case_evidence_spans` где `case_id=fact.case_id AND id IN (...)`;
   - для каждого найденного span сформировать link row:
     - `fact_id=fact.id`, `evidence_span_id=span.id`, `case_id=fact.case_id`,
     - `link_role='supports'`,
     - `quote_match_status='id_match'`,
     - `confidence=1.0`,
     - `backfill_key=sha256(f"fact|{fact.id}|{span.id}|supports|id_match|v1")` (hex, <=120 символов — усечь до 120 при необходимости, но лучше хранить полный hex в metadata и короткий префикс не использовать; sha256 hex = 64 символа, подходит),
     - `metadata_json={'source':'backfill','method':'evidence_span_id','version':'v1'}`.
3. **Fallback по legacy_source (только если нет ID-связей)**:
   - если после шага 2 связей нет и `legacy_source` содержит `quote`/`text` и/или `page`/`anchor`:
   - искать кандидатов в `case_evidence_spans` того же `case_id`:
     - сначала точное совпадение `text_hash` (если можно вычислить hash нормализованной quote тем же способом) или точное совпадение `quote` после нормализации пробелов;
     - затем совпадение по `page_number` + containment нормализованной quote;
     - затем (осторожно) по `source_ref`/`document_id` + anchor/chunk index, если такие поля есть в legacy_source/metadata.
   - если найден ровно 1 кандидат: создать link с `quote_match_status='exact'|'normalized'`, `confidence=0.7..0.95`, `metadata_json.method='legacy_source_quote'`.
   - если найдено >1 кандидатов: не линковать автоматически; записать счётчик/артефакт отчёта `ambiguous`; опционально создать link только при явном уникальном score (не рекомендуется в первой версии).
   - если не найдено: не создавать связь, не выдумывать span; пометить в отчёте `unresolved`.
4. **Запись идемпотентно**:
   - перед insert проверять существование по unique (`fact_id`, `evidence_span_id`, `link_role`) или использовать upsert-стратегию по диалекту;
   - для SQLite/Postgres переносимо: `SELECT existing ids` батчом + insert только отсутствующих; в одной транзакции батча.
   - повторный запуск не создаёт дублей и не меняет существующие подтверждённые связи.

Для `CaseAmountItem` — тот же алгоритм, с `amount_item_id` и таблицей `case_amount_evidence_links`.

### 4.3 Что считается «уже связанным»

Запись считается существующей, если совпадает уникальный ключ:
- fact link: (`fact_id`, `evidence_span_id`, `link_role`)
- amount link: (`amount_item_id`, `evidence_span_id`, `link_role`)

Если существует запись с тем же ключом, backfill её не дублирует. Обновление `quote_match_status/confidence` допускается только отдельным режимом `recompute_backfill=false` по умолчанию; по умолчанию — no-op.

### 4.4 Идемпотентность и безопасный rerun

- Детерминированный `backfill_key = sha256("v1|<entity>|<entity_id>|<span_id>|<role>|<method>")` (64 hex chars).
- Батчирование: например 500–1000 фактов/amounts за транзакцию.
- Журнал прогона (рекомендуется, но отдельная таблица не обязательна в этой миграции): писать JSON-отчёт в артефакт/лог с полями `case_id`, `scanned`, `linked`, `skipped_existing`, `invalid_ids`, `ambiguous`, `unresolved`, `errors`.
- Повторный запуск: `linked_new=0`, `skipped_existing>=0`, без дублей.
- Backfill не удаляет строки link-таблиц и не трогает `case_facts`/`case_amount_items` строки (кроме отсутствия изменений по дизайну).

### 4.5 Псевдокод (для реализации позже)

```text
for each fact in case_facts where case_id in scope:
  ids = normalize_uuid_list(fact.evidence_span_ids)
  for span_id in ids:
      if span exists in case_evidence_spans for same case:
          insert_if_missing(fact_id, span_id, role='supports', status='id_match')
  if no links inserted/found and fact.legacy_source.quote:
      candidate = resolve_unique_span(case_id, legacy_source)
      if candidate: insert_if_missing(..., status='exact|normalized')
      else: report unresolved/ambiguous
```

## 5. Проверки

### 5.1 SQLite (dev/CI, обязательно)

Перед применением: сделать копию `backend/courtdraft.db` (или рабочей SQLite БД).

Команды (из `backend/`):

```powershell
.venv\Scripts\python.exe -m alembic upgrade head
.venv\Scripts\python.exe -m alembic current
.venv\Scripts\python.exe -m alembic check
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\python.exe -m ruff check app tests alembic
.venv\Scripts\python.exe -m mypy app
.venv\Scripts\python.exe -m alembic downgrade -1
.venv\Scripts\python.exe -m alembic upgrade head
```

Ручные smoke-проверки (SQLite):
- проверить наличие таблиц `case_fact_evidence_links`, `case_amount_evidence_links`;
- проверить индексы/unique через `PRAGMA index_list('<table>')` и `PRAGMA index_info('<index>')`;
- проверить FK через `PRAGMA foreign_key_list('<table>')`;
- вставка валидной связи (существующие case/fact/span) проходит;
- дубликат (`fact_id,evidence_span_id,link_role`) отклоняется;
- удаление `case_facts`/`case_amount_items`/`case_evidence_spans`/`cases` каскадно удаляет только links (проверить на тестовой БД).

### 5.2 Postgres (обязательно перед runtime)

На изолированной Postgres БД (копия/стенд), не на проде без backup:

```powershell
.venv\Scripts\python.exe -m alembic upgrade head
.venv\Scripts\python.exe -m alembic current
.venv\Scripts\python.exe -m alembic check
.venv\Scripts\python.exe -m alembic downgrade -1
.venv\Scripts\python.exe -m alembic upgrade head
```

Проверки Postgres:
- `information_schema.tables` содержит обе таблицы.
- `pg_indexes` содержит все имена индексов из раздела 1.
- unique constraints присутствуют (`pg_constraint` / `information_schema.table_constraints`).
- FK имеют `ON DELETE CASCADE`.
- Типы: UUID/JSON/float/timestamptz соответствуют ожиданию (без JSONB).
- Поведение FK/unique идентично ожиданию SQLite-тестов.

### 5.3 Проверка данных после backfill (когда backfill будет реализован)

- До/после: количество `case_facts`/`case_amount_items` не меняется.
- Количество JSON `evidence_span_ids` элементов сверяется с количеством созданных `id_match` линков (допускаются расхождения по невалидным/неразрешённым ID; они должны быть в отчёте).
- Повторный запуск backfill: 0 новых строк.
- Случаи `ambiguous`/`unresolved` не создают линков и не меняют исходные факты.

## 6. Риски, ограничения, feature flag

### 6.1 Риски

| Риск | Уровень | Митигация |
|---|---|---|
| Имена индексов/constraints расходятся с ORM autogenerate | средний | Зафиксировать точные имена в ревизии и в будущих ORM `__table_args__`; после добавления моделей прогнать `alembic check`. |
| Backfill линкует неверный span по quote | высокий | Приоритет только `id_match` из существующих `evidence_span_ids`; quote-fallback только при уникальном кандидате; иначе `ambiguous/unresolved` без записи. |
| Дубли при повторном backfill | средний | UNIQUE (`*_id`, `evidence_span_id`, `link_role`) + детерминированный `backfill_key` + insert-if-missing. |
| Долгий backfill на больших делах | низк/средн | Батчи по case_id, лимиты, отдельная команда/job, resume по case_id. |
| SQLite lock при массовой вставке | средний | Короткие транзакции, батчи, без запуска в startup. |
| Postgres/SQLite различия unique/FK поведения | средний | Прогон миграции и smoke на обоих диалектах; `PRAGMA foreign_keys=ON` уже включён в runtime. |
| Legacy код продолжает читать JSON | низкий (ожидаемо) | JSON не удалять; dual-read/dual-write планируется следующим шагом под feature flag. |

### 6.2 Ограничения

- Миграция схемы не решает проблему «факты пишутся с пустыми `evidence_span_ids`»; это решается последующей правкой dual-write/resolver (вне этого плана).
- `legacy_source` у fact_registry фактов может не содержать стабильного document/span ID; quote/page fallback может быть неразрешимым — это нормальный результат (`unresolved`, review required).
- Нет partial unique index (переносимость SQLite/Postgres) — поэтому `backfill_key` не делаем уникальным nullable-constraint с условием.
- Без ORM-моделей `alembic check` после применения этой ревизии может показать «лишние таблицы в БД» только если metadata не содержит модели; поэтому модели и миграция должны вводиться согласованно (в той же фазе реализации).

### 6.3 Feature flags (default off)

Существующие/планируемые флаги (см. `DATABASE_MIGRATION_PLAN.md`): новые пути только под флагами, default off.

Для этого шага:
- `EVIDENCE_REGISTRY_V2_ENABLED=false` — читать/писать link-таблицы только когда флаг включён.
- `FACT_REGISTRY_V2_ENABLED=false` — использовать link-таблицы в fact/evidence trace только после включения.
- Backfill запускать только явной командой/job при `EVIDENCE_REGISTRY_V2_ENABLED=false` или отдельным `EVIDENCE_LINK_BACKFILL_ENABLED=false` (default off) — решение фиксировать при реализации; по умолчанию ничего не запускается автоматически.

Правила:
- default off в `config.py` и `.env.example`.
- чтение флагов только через `Settings`.
- основной draft pipeline и существующие чтения `evidence_span_ids` JSON не меняются до включения флага.
- shadow/backfill режим не должен помечать дело ошибочным при unresolved связях; только метрики/лог.

## 7. Критерий готовности реализации (DoD для будущей задачи)

- Миграция создаёт ровно 2 таблицы с именами/индексами/constraints из раздела 1.
- `down_revision == '8c79e5eefc4b'`.
- `alembic upgrade head` / `alembic downgrade -1` / `alembic upgrade head` проходят на SQLite.
- `alembic check` чистый после синхронизации ORM.
- Postgres smoke пройден на изолированной БД.
- Backfill идемпотентен и не меняет `case_facts`/`case_amount_items` JSON.
- Существующие тесты зелёные; добавлены тесты на миграцию/link repo/backfill idempotency.

## 8. Краткое резюме

- Спроектированы две additive link-таблицы: `case_fact_evidence_links` и `case_amount_evidence_links` (UUID/JSON/String/DateTime(tz), FK на `cases`, `case_facts`/`case_amount_items`, `case_evidence_spans`, CASCADE).
- Зафиксированы точные имена индексов/unique/FK для совместимости с будущими ORM-моделями (`ix_*`, `uq_*`, `fk_*`, `pk_*`).
- Новая ревизия Alembic планируется поверх head `8c79e5eefc4b`, с batch-совместимым порядком создания индексов и обратимым downgrade, который удаляет только link-таблицы.
- Backfill планируется как отдельный идемпотентный процесс: сначала ID-match по существующим `evidence_span_ids`, затем осторожный fallback по `legacy_source.quote/page` с режимами `ambiguous/unresolved` без выдумывания связей.
- JSON-поля `evidence_span_ids` остаются нетронутыми; feature flags для нового пути — default off. Postgres smoke остаётся обязательным перед runtime.