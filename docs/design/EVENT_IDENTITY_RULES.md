# EVENT_IDENTITY_RULES — Fact Registry / Event Registry / Event Identity (Phase 1, пакет D2)

Дата: 2026-12-05  
Статус: проект (без кода).  
Основание: ТЗ §3, §4, §5, §16 (`writing-block (19).md`), `docs/audit/PHASE_0_REPORT.md`, `MODULE_INVENTORY.md`, `SOURCE_INTEGRITY_AUDIT.md`.

## 0. Контекст и границы

### Каноническое решение (зафиксировано)
- **Канонический provenance-слой**: `DocumentSpan` / `CaseEvidenceSpan` (`backend/app/models/entities.py`).
- **Канонический trace/fact-слой**: `CaseFact`, `CaseAmountItem` + связи на `CaseEvidenceSpan` (ID).
- **Legacy**: `EvidencePack` (in-memory, `backend/app/agents/evidence_pack.py`), DB `EvidenceItem` (`entities.py`), `CaseAnalysis` JSON, `FactRegistry.payload` snapshot (`extraction/schemas.CaseRegistry`) — **адаптеры/совместимость**, не место для новой истины.

### Фактическое состояние (по коду)
- `CaseFact` (DB, `entities.py:1028-1047`) уже хранит: `fact_type`, `normalized_value(JSON)`, `party_role`, `event_date`, `status`, `confidence`, `source`, `evidence_span_ids(JSON list)`, `legacy_source(JSON)`, `metadata_json`.
- `CaseAmountItem` (`entities.py:1049-1071`) хранит сумму в minor units + период + `evidence_span_ids` + `legal_basis`.
- Dual-write (`services/case_evidence_trace.py`): факты из extraction registry пишутся с `evidence_span_ids=[]` и `legacy_source`; amount reconciliation пишет факты `amount_conflict/amount_duplicate/amount_reconciliation` со `source=amount_reconciliation`.
- Extraction fact (`extraction/schemas.py`) плоский: `fact_id/fact_type/value/party/source/status/confidence`; нет subject/predicate/object/event_id/party_position_ids/evidence_ids.
- `fact_service.py` сохраняет snapshot `FactRegistry.payload` и best-effort dual-write в trace.
- Event/EventMention/EventTypeProfile/PartyPosition/Dispute в коде отсутствуют (подтверждено аудитом).
- Verification/source integrity не имеет claim registry и не проверяет quote/offset/span в основном engine path (audit A4).

### Ограничения проекта (обязательные)
- Local-only, без облака.
- Переносимость PostgreSQL/SQLite: **только** `JSON` (не JSONB), `String` (не native Enum), `DateTime(timezone=True)`, UUID через SQLAlchemy `Uuid`, автоинкремент только там где оправдано (аудит уже использует Integer PK).
- Не придумывать факты/нормы/события; отсутствие источника = `needs_review`/`source_unavailable`/маркер проверки.
- Новые таблицы/поля — аддитивно, через миграции; основной draft pipeline не ломать.

### Терминологическое уточнение (важно для реализации)
В коде есть **два разных** `CaseFact`: DB-модель `app.models.entities.CaseFact` (trace) и Pydantic `app.extraction.schemas.CaseFact` (extraction snapshot). В этом документе:
- `TraceFact` = DB `case_facts` (канонический для Phase 2+);
- `ExtractionFact` = Pydantic extraction schema (адаптер/вход).
Аналогично для реестра: `FactRegistry` DB snapshot != `CaseRegistry` extraction payload.

---

## 1. Fact Registry: расширение существующего `CaseFact` до ТЗ Fact

### 1.1 Целевой контракт Fact (ТЗ §4.1, §4.4)

ТЗ требует: `fact_id, case_id, subject, predicate, object, normalized_statement, event_id, category, temporal_scope, amount, currency, party_position_ids, evidence_ids, extraction_confidence, verification_status, created_at, updated_at`.

### 1.2 Что уже есть в `CaseFact` (DB)

| Требование ТЗ | Текущее поле | Статус | Комментарий |
|---|---|---:|---|
| `fact_id` | `id` (UUID) | есть | Использовать `id` как канонический fact_id. Для legacy/extraction ID хранить в `legacy_source`/`metadata_json`. |
| `case_id` | `case_id` | есть | FK на cases. |
| `subject` | — | нет | Добавить. |
| `predicate` | — | нет | Добавить. |
| `object` | — | нет | Добавить. |
| `normalized_statement` | `normalized_value` (JSON) | частично | `normalized_value` уже хранит структурированное значение; добавить явное `normalized_statement` (Text) для поиска/аудита/объяснимости, `normalized_value` оставить как структурный payload. |
| `event_id` | — | нет | Добавить nullable FK/UUID-ссылку на `case_events.id`. |
| `category` | `fact_type` | частично | `fact_type` уже используется (`fact`, `date:*`, reconciliation types). Сохранить `fact_type`, добавить/нормализовать `category` (или трактовать `fact_type` как category+subtype по правилам миграции). |
| `temporal_scope` | `event_date` (Date) | частично | `event_date` покрывает только одну дату. Для диапазона/аспекта даты нужен `temporal_scope` JSON + отдельные поля при необходимости. |
| `amount` | `CaseAmountItem` / `normalized_value` | частично | Денежные факты не должны хранить сумму только строкой в факте; канон для денег — `CaseAmountItem` (minor units). В факте хранить ссылку/контекст. |
| `currency` | `CaseAmountItem.currency` | частично | Для не-денежных фактов null. |
| `party_position_ids` | — | нет | Добавить JSON list UUID. |
| `evidence_ids` | `evidence_span_ids` (JSON list) | частично | Переименовать семантически в `evidence_span_ids`/`evidence_ids`-контракт: хранить ID `case_evidence_spans.id` (канонический EvidenceFragment trace). Старое поле оставить, но ввести алиас/миграционное правило. |
| `extraction_confidence` | `confidence` | есть | Переименовать логически; физическое имя можно сохранить для совместимости. |
| `verification_status` | `status` | частично | Статус есть, но словарь шире/иначе ТЗ. Нужна нормализация статусов. |
| `created_at/updated_at` | TimestampMixin | есть | Есть. |

### 1.3 Предлагаемое расширение (аддитивно, без ломки)

#### Вариант A (рекомендуемый для Phase 2): расширить `case_facts` + ввести таблицу ссылок

Добавить в `case_facts` (nullable/default-safe):
- `subject_text` `String(300)` nullable (кто/что; человекочитаемо).
- `predicate` `String(120)` nullable (нормализованный предикат, snake_case).
- `object_text` `Text` nullable.
- `normalized_statement` `Text` nullable/default "" (каноническая формулировка для UI/логов/поиска).
- `event_id` `Uuid` FK `case_events.id` ON DELETE SET NULL, nullable, index.
- `category` `String(80)` nullable/index (или backfill из `fact_type`).
- `temporal_scope` `JSON` default dict (см. 1.4).
- `amount_minor_units` `Integer` nullable (только если факт сам по себе денежный и не выделен в amount item; иначе null).
- `currency` `String(3)` nullable.
- `party_position_ids` `JSON` default list.
- `verification_status` `String(40)` nullable/index (новый канонический статус); `status` оставить как legacy/совместимость.
- `extraction_confidence` `Float` nullable (дублирующее имя не обязательно; можно оставить `confidence`).
- `source_version` `String(80)` nullable.
- `extraction_method` `String(80)` nullable.
- `extraction_model` `String(160)` nullable.
- `is_deleted` `Boolean` default false (soft-delete для lineage; опционально).
- `superseded_by_fact_id` `Uuid` nullable self-FK/без FK в SQLite-safe варианте (предпочесть без FK или с осторожностью) — для version lineage.

Отдельная таблица связей (нормализация many-to-many, но переносимая): `case_fact_evidence_links` (см. раздел 7). Это устраняет текущий gap, когда `evidence_span_ids` пустые и нет целостной линковки.

#### Почему не только JSON
`evidence_span_ids` в JSON удобны для чтения, но не дают FK/целостности/быстрых reverse-запросов. Для Phase 2–7 нужен reverse lookup «какие факты опираются на этот span». Поэтому: **дублировать** связь в JSON (для быстрого чтения/совместимости) и в link-таблице (для целостности и запросов).

### 1.4 `temporal_scope` (JSON, переносимый)

Формат (не enum в БД, только строковые значения):
```json
{
  "kind": "point|interval|unknown",
  "date": "YYYY-MM-DD|null",
  "date_from": "YYYY-MM-DD|null",
  "date_to": "YYYY-MM-DD|null",
  "time_from": "HH:MM:SS|null",
  "time_to": "HH:MM:SS|null",
  "timezone": "string|null",
  "date_qualifier": "document_date|factual_action_date|received_date|effective_date|unknown",
  "source_text": "строка как в документе",
  "precision": "day|month|year|datetime|unknown"
}
```
Правило: разные аспекты даты **не схлопывать**. Если в одном упоминании есть дата документа и дата фактического действия — это два temporal scope/два mention-атрибута, связанные с одним событием через типизированные поля mention.

### 1.5 Маппинг текущих данных -> целевой Fact

| Текущий источник | Маппинг |
|---|---|
| `extraction.schemas.CaseFact.fact_id` | `legacy_source.extraction_fact_id` / `metadata_json.legacy_fact_id` |
| `extraction.schemas.CaseFact.value` | `normalized_statement` (очищенный текст) + `normalized_value.text` |
| `extraction.schemas.CaseFact.fact_type` | `fact_type`/`category` |
| `extraction.schemas.CaseFact.party` | `party_role` (уже есть), + link на PartyPosition при появлении |
| `extraction.schemas.CaseFact.source` (quote/page/paragraph) | **не копировать как истину**; использовать для resolve в `CaseEvidenceSpan`/`DocumentSpan`; сохранять оригинал в `legacy_source` |
| `extraction.schemas.CaseFact.status/confidence` | `verification_status`/`confidence` с нормализацией словаря |
| `CaseAmountItem` | денежная составляющая факта/события; факт `amount_claim`/`payment` может ссылаться на amount_item через `metadata_json.amount_item_id` или отдельную link-таблицу `case_fact_amount_links` (Phase 2) |

### 1.6 Что не делать
- Не удалять `case_facts`/`case_amount_items` и не ломать dual-write.
- Не переносить деньги в float/строку как канон (канон — `value_minor_units`).
- Не вычислять «истинность» факта; только статус подтверждённости/проверки.

---

## 2. Event Registry: модели и отличие от упоминания

### 2.1 Модели

#### `CaseEvent` (каноническое событие)
Смысл: нормализованная сущность «что произошло» в рамках дела, потенциально подтверждаемая несколькими упоминаниями.

Предлагаемые поля:
- `id` UUID PK
- `case_id` UUID FK cases CASCADE, index
- `event_type` String(80), index (controlled vocabulary)
- `title` String(300) (короткая каноническая метка)
- `normalized_summary` Text (нейтральное описание без вывода)
- `status` String(40) default `candidate` (`candidate|confirmed|conflicted|rejected|needs_review|merged`)
- `confidence` Float nullable (оценка идентификации/консолидации, не юридическая истинность)
- `primary_date` Date nullable (для индекса; не единственный источник даты)
- `primary_date_from` Date nullable
- `primary_date_to` Date nullable
- `primary_amount_minor_units` Integer nullable
- `primary_currency` String(3) nullable
- `location_text` String(300) nullable
- `participant_ids` JSON default list (IDs участников/ролей из case participants / party entities)
- `identity_key` String(255) nullable/index (детерминированный ключ, см. §3)
- `identity_version` String(40) default `v1`
- `merge_group_id` UUID nullable index (для аудита merge/cluster)
- `merged_into_event_id` UUID nullable (self-reference логическая; FK опционально)
- `attributes_json` JSON default dict (тип-специфичные атрибуты)
- `review_required` Boolean default false
- `review_reason` Text default ""
- `created_at/updated_at` timezone-aware

#### `CaseEventMention` (упоминание события в источнике)
Смысл: конкретное извлечённое упоминание в документе/фрагменте. Несколько mentions могут указывать на один Event.

Предлагаемые поля:
- `id` UUID PK
- `case_id` UUID FK cases CASCADE index
- `event_id` UUID FK case_events SET NULL nullable index (null = ещё не связано)
- `event_type` String(80) index
- `mention_text` Text (нормализованный текст упоминания)
- `quote_text` Text (дословная цитата, если есть)
- `document_id` UUID FK case_documents SET NULL nullable index
- `evidence_span_id` UUID FK case_evidence_spans SET NULL nullable index (**обязательная целевая привязка**)
- `source_ref` String(500) default ""
- `page_number` Integer nullable
- `char_start` Integer nullable
- `char_end` Integer nullable
- `document_date` Date nullable
- `factual_action_date` Date nullable
- `received_date` Date nullable
- `event_date_from` Date nullable
- `event_date_to` Date nullable
- `amount_minor_units` Integer nullable
- `currency` String(3) nullable
- `actor_text` String(300) nullable
- `counterparty_text` String(300) nullable
- `location_text` String(300) nullable
- `confidence` Float nullable
- `extraction_method` String(80) default "llm" / "rules"
- `extraction_model` String(160) nullable
- `status` String(40) default `extracted` (`extracted|linked|conflicted|rejected|needs_review`)
- `normalization_json` JSON default dict (нормализованные ключи для identity)
- `raw_payload` JSON default dict (исходный extraction payload)
- `created_at/updated_at`

#### `EventTypeProfile` (конфигурация правил identity)
Смысл: версионируемая конфигурация, не обязательно в БД на первом шаге; но модель/схема нужна для тестируемости.

Вариант хранения Phase 3: **код + версия в JSON-конфиге репозитория** (`backend/app/config/event_type_profiles.json` в будущем этапе) и snapshot версии в `case_events.identity_version`/`metadata_json`. DB-таблица `event_type_profiles` опциональна позже, если понадобится редактирование без релиза.

Поля профиля (логическая схема):
- `event_type` (string)
- `identity_version`
- `identity_keys` (ordered list of key fields)
- `required_attributes` (list)
- `optional_attributes` (list)
- `temporal_tolerance_days` (int)
- `amount_tolerance_minor_units` (int) / `amount_tolerance_percent` (decimal string in config)
- `entity_match_mode` (`exact_normalized|fuzzy_limited|manual_only`)
- `location_match_mode`
- `allow_merge_when_missing` (list of fields that may be missing without blocking)
- `forbidden_merge_conditions` (list of rule IDs)
- `review_threshold` / `auto_merge_threshold`
- `split_on_conflict_fields` (e.g. amount/date/party)

### 2.2 Отличие Event от EventMention

| Аспект | Event | EventMention |
|---|---|---|
| Природа | Каноническое событие в деле | Конкретное упоминание в источнике |
| Количество | 1 на реальное событие (после дедупа/merge) | N на событие |
| Provenance | Агрегирует ссылки на mentions/evidence | Обязан иметь ссылку на source span/документ |
| Даты | Нормализованные primary/interval + атрибуты | Может содержать document/factual/received даты одновременно |
| Изменение | Меняется при merge/split/review | Обычно immutable после extraction, кроме link/status |
| Использование | Для dispute/contradiction/timeline/UCR | Для доказательства, аудита, explainability |

### 2.3 Типы событий (стартовый словарь) и обязательные поля

Минимальный набор (расширяемый, строковый):

| `event_type` | Обязательные поля для auto-merge candidate | Критичность |
|---|---|---|
| `contract_signed` | дата (factual/document), стороны (>=2 роли/имени), идентификатор договора при наличии | высокая |
| `payment_made` | дата действия/платежа, сумма+валюта, плательщик или получатель (хотя бы 1), контекст договора/основания при наличии | высокая |
| `goods_transferred` | дата передачи, стороны, предмет/количество или ссылка на акт/накладную | высокая |
| `act_signed` | дата подписания, стороны, номер/название акта | высокая |
| `claim_sent` | дата направления, отправитель, получатель/адресат (если есть) | высокая |
| `claim_received` | дата получения, получатель, связь с претензией/отправлением | высокая |
| `hearing_held` | дата/время, суд/дело, тип заседания (если известен) | высокая |
| `obligation_due` | дата срока/период, основание обязательства | средняя |
| `document_issued` | дата документа, тип документа, эмитент | средняя |
| `other_case_event` | нормализованное описание + хотя бы 1 anchor (дата или участник) | низкая (только manual/review) |

Правило: `other_case_event` **не** участвует в автоматическом merge, кроме точного совпадения детерминированного identity_key по полному набору anchors.

---

## 3. Формальные правила Event Identity

### 3.1 Принципы
- Детерминированность first: одинаковый вход + одинаковая версия профиля = одинаковый результат.
- Нет скрытого «семантического» merge без audit-записи.
- LLM может предлагать `candidate_match`, но финальный auto-merge — только по правилам профиля.
- Любая неопределённость => `needs_review`, не merge.

### 3.2 Нормализация перед сравнением

Нормализационный слой (pure functions, будущий `services/event_identity.py`):
- `normalize_text`: lower/casefold, `ё->е`, схлоп пробелов, унификация кавычек (переиспользовать подход из `verification/source_integrity.py`).
- `normalize_party_name`: trim, убрать двойные пробелы, нормализовать ООО/ИП/кавычки (осторожно, без потери смысла).
- `normalize_amount`: только через `Decimal`/minor units (не float).
- `normalize_date`: через существующий `parse_date`/ISO date; невалидная дата -> `null` + issue, не «исправлять».
- `normalize_doc_number`: убрать пробелы/№/#, casefold.

### 3.3 Identity Key (детерминированный)

Для каждого `event_type` профиль задаёт ключ. Общая форма:
```text
identity_key = v1|{event_type}|{case_id}|{actor_key}|{counterparty_key}|{date_bucket}|{amount_bucket}|{subject_key}|{location_key}
```
Правила:
- Отсутствующий обязательный компонент ключа -> identity_key не считается достаточным для auto-merge (кандидат только в review/cluster).
- `date_bucket`:
  - point date: `YYYY-MM-DD` или bucket с tolerance (например для `claim_received` допускается окно, но bucket строится по правилу профиля, не по fuzzy).
  - interval: `from..to`.
- `amount_bucket`: minor units; tolerance по профилю (обычно 0 для платежей, иначе explicit).
- `subject_key`: нормализованный номер договора/акта/документа или хэш нормализованного предмета (ограниченно).

### 3.4 Оценка совпадения (детерминированная)

Для пары mention↔event (или mention↔mention) вычисляется `IdentityScore`:
- `hard_match`: true/false по обязательным полям.
- `score_total`: 0..100.
- `field_scores`: по полям.
- `blockers`: список причин запрета merge.
- `missing_fields`: список.
- `decision`: `AUTO_MERGE | REVIEW | NO_MERGE`.

Базовые веса (настраиваемые профилем, версия фиксируется):
- event_type exact: обязательный (иначе blocker)
- date/action date: 30
- participants/roles: 25
- amount/currency: 20
- subject/document number: 15
- location: 5
- source context consistency (same case/document chain): 5

Порог по умолчанию (v1, консервативный):
- `AUTO_MERGE`: `score_total >= 90` **и** нет blockers **и** все required_attributes присутствуют **и** ключевые поля (date+type+subject/amount) совпали.
- `REVIEW`: `60 <= score_total < 90` или есть missing required but no blocker, или конфликт в неключевом поле.
- `NO_MERGE`: `< 60` или любой blocker.

### 3.5 Обязательные blockers (запрет auto-merge)

- Разный `case_id`.
- Разный `event_type` (кроме явно разрешённой карты синонимов, versioned).
- Даты фактического действия вне tolerance профиля при наличии обеих дат.
- Суммы различаются больше tolerance при наличии обеих сумм.
- Разные идентификаторы договора/акта/платёжного поручения при наличии обоих.
- Участники несовместимы по ролям (плательщик/получатель перепутаны без объяснения).
- Один mention содержит `received_date`, другой `factual_action_date` — нельзя объединять как одну дату; можно объединять только в один Event при совпадении других ключей и с сохранением обоих аспектов.
- Источник/quote недоступен для критического события и нет подтверждённого anchor (только review).

### 3.6 Объяснимость

Каждое решение identity сохраняет `identity_explanation` (JSON):
```json
{
  "profile_version": "event-identity-v1",
  "decision": "REVIEW",
  "score_total": 78,
  "field_scores": {"event_type": 20, "date": 25, "actors": 20, "amount": 13, "subject": 0},
  "matched_fields": ["event_type", "factual_action_date", "currency"],
  "missing_fields": ["contract_number"],
  "blockers": [],
  "evidence": {
    "left_mention_id": "...",
    "right_event_id": "...",
    "left_evidence_span_id": "...",
    "right_evidence_span_ids": ["..."]
  }
}
```
Это объяснение пишется в audit/log таблицу и в `metadata_json` связи.

---

## 4. Защита от over-merge и under-merge

### 4.1 Over-merge (ложное слияние) — защита
- Консервативные пороги; auto-merge только при полном required-наборе.
- Blockers имеют приоритет над score.
- Критические типы (`contract_signed`, `payment_made`, `goods_transferred`, `act_signed`, `claim_sent/received`, `hearing_held`) — только deterministic merge.
- Нельзя merge по одному только «похожему тексту».
- Любой merge создаёт обратимую запись в `case_event_merge_log`.
- При появлении нового противоречащего mention событие получает `conflicted`/`needs_review`, но исходные mentions не удаляются.

### 4.2 Under-merge (лишнее дробление) — защита
- Создавать `candidate cluster` для mentions с `REVIEW` score 60–89.
- Хранить `identity_key_candidate` и `merge_group_id` для ручной/полуавтоматической сборки.
- Поддерживать deterministic near-match запросы (по типу+дате bucket+контрагенту+сумме).
- Не создавать новый Event без проверки существующих кандидатов по тому же identity key bucket.

### 4.3 Что логируется / уходит в review

Логировать (audit + специализированная таблица):
- все auto-merge решения (кто/что/когда/профиль/score/explanation).
- все reject с blocker.
- все ручные merge/split/relink.
- все случаи missing required anchors у критических событий.
- все конфликты дат/сумм/участников внутри одного event cluster.

Уходит в review queue (`review_required=true`):
- `REVIEW` decision.
- blocker `DATE_ASPECT_CONFLICT` (document vs factual vs received).
- одинаковый ключ, но конфликт суммы/участника.
- mention без `evidence_span_id`.
- event с mentions из разных документов, но без совпадения обязательных anchors.
- любой merge/unmerge, выполненный не системой, а оператором (для двойного контроля опционально, Phase 4+).

---

## 5. Связи Fact ↔ Event ↔ Evidence ↔ PartyPosition/Dispute

### 5.1 Канонический граф связей

```text
Document/Manifest/Page/DocumentSpan (provenance raw)
        -> CaseEvidenceSpan (канонический EvidenceFragment-trace)
                -> CaseEventMention (mention привязан к evidence span)
                        -> CaseEvent (каноническое событие)
                                -> CaseFact (утверждение/нормализованный факт)
                                        -> PartyPosition / Dispute / Contradiction / DraftClaim
```

Допустимы прямые связи там, где событие ещё не выделено:
- `CaseFact -> CaseEvidenceSpan` (обязательно, если факт извлечён из источника).
- `CaseAmountItem -> CaseEvidenceSpan`.
- `CaseEventMention -> CaseEvidenceSpan` (обязательно до статуса `linked/confirmed`).

### 5.2 Обязательный provenance

Инварианты (валидатор, Phase 2/3):
- Любой `CaseFact` со `source='fact_registry'|'llm'|'rules'` должен иметь >=1 evidence link или статус `needs_review/source_unavailable` с причиной.
- Любой `CaseEventMention` должен иметь `evidence_span_id` **или** (`document_id` + точный `quote_text`/offsets) и статус `needs_review`; целевое состояние — всегда `evidence_span_id`.
- `CaseEvent` может не иметь прямого quote, но обязан иметь >=1 mention с provenance.
- `PartyPosition` (будущая сущность) не может ссылаться только на текст; только на `fact_ids/event_ids/evidence_span_ids`.
- `Dispute` обязан ссылаться на `party_position_ids` и/или `fact_ids`/`event_ids` плюс evidence с обеих сторон, если есть.
- Любая ссылка на LegalNorm в факте/выводе — через versioned `legal_reference` (`act/provision/edition/snapshot`), не свободным текстом.

### 5.3 Связи с PartyPosition / Dispute (контракт для будущих пакетов)

`PartyPosition` (проектно, для D/Phase 4):
- содержит `side` (`plaintiff|defendant|third_party|court|other`), `assertion_text`, `position_type` (`claim|objection|admission|procedural|other`), `evidence_span_ids`, `fact_ids`, `event_ids`, `status`.

`Dispute` (Phase 4/5):
- агрегирует позиции сторон по одному предмету спора;
- `related_event_ids` и `related_fact_ids` обязательны для нетривиальных споров;
- `supporting/contradicting_evidence_ids` — ID `case_evidence_spans`.

`TraceFact.party_role` остаётся быстрым атрибутом, но каноническая позиция стороны — отдельная сущность; факт может поддерживать несколько позиций только через links/контекст, не через перегрузку `party_role`.

---

## 6. Статусы и переходы

### 6.1 Evidence/Source статус (базовый, совместим с ТЗ §3.5)

Для `CaseEvidenceSpan.status` (string):
- `extracted` — извлечено, не проверено.
- `source_verified` — provenance/quote/offset проверены детерминированно.
- `human_verified` — подтверждено человеком.
- `rejected` — неверный фрагмент/ссылка.
- `review_required` — есть риск (OCR, неполный offset, конфликт).
- `source_unavailable` — источник/текст недоступен.

Переходы:
`extracted -> source_verified|review_required|source_unavailable|rejected`  
`source_verified -> human_verified|review_required|rejected`  
`review_required -> source_verified|human_verified|rejected|source_unavailable`  
`human_verified` — терминальный, кроме административной переоценки с audit log.

### 6.2 Fact verification status (ТЗ §4.4 + текущая реальность)

Канонический словарь `case_facts.verification_status`:
- `extracted`
- `source_matched`
- `verified`
- `conflicted`
- `unsupported`
- `needs_review`
- `source_unavailable` (дополнение для provenance-ошибок)

Совместимость с текущим `status`: при миграции `status` -> `verification_status` (mapping 1:1 где совпадает).

Переходы:
`extracted -> source_matched|unsupported|needs_review|source_unavailable`  
`source_matched -> verified|conflicted|needs_review`  
`needs_review -> source_matched|verified|unsupported|conflicted|source_unavailable`  
`conflicted -> needs_review|verified|rejected_legacy` (предпочесть `rejected` как отдельный статус в будущем; до миграции фиксировать в metadata)  
`unsupported/source_unavailable -> needs_review|source_matched` (при появлении источника).

Запрет: не ставить `verified` без evidence link/provenance check.

### 6.3 EventMention status

`extracted -> linked|needs_review|rejected|conflicted`  
`linked -> conflicted|needs_review|rejected`  
`needs_review -> linked|rejected|conflicted`  
`conflicted -> needs_review|linked|rejected`.

### 6.4 Event status

`candidate -> confirmed|conflicted|needs_review|rejected|merged`  
`confirmed -> conflicted|needs_review|merged`  
`conflicted -> needs_review|confirmed|rejected|merged`  
`needs_review -> confirmed|conflicted|rejected|merged`  
`merged/rejected` — терминальные (для merged обязателен `merged_into_event_id`).

### 6.5 Merge/split правила статусов
- При merge: source event -> `merged`, target event получает audit record; mentions переносятся/линкуются.
- При split: создаётся новый Event (`candidate/needs_review`), mentions перераспределяются, у обоих событий review reason.
- Любой split/merge меняет `updated_at` и пишет immutable audit record.

---

## 7. Схема таблиц/полей в переносимых типах и индексы

### 7.1 Общие правила схемы
- PK: `Uuid` (как в существующих моделях).
- Время: `DateTime(timezone=True)` + `server_default=func.now()`.
- JSON: SQLAlchemy `JSON`.
- Enum: `String(N)` + валидация в Pydantic/service.
- Денежные суммы: `Integer` minor units + `String(3)` currency.
- Текст цитаты: `Text`; короткие статусы/типы: `String`.
- FK: `ondelete=CASCADE` для зависимых сущностей дела, `SET NULL` для ссылок на источник/optional lineage.

### 7.2 Новые таблицы (предложение)

#### `case_events`
| Поле | Тип | Null | Примечание |
|---|---|---:|---|
| id | Uuid PK | no | |
| case_id | Uuid FK cases | no | index |
| event_type | String(80) | no | index |
| title | String(300) | no | default "" |
| normalized_summary | Text | no | default "" |
| status | String(40) | no | index |
| confidence | Float | yes | |
| primary_date | Date | yes | index |
| primary_date_from | Date | yes | |
| primary_date_to | Date | yes | |
| primary_amount_minor_units | Integer | yes | |
| primary_currency | String(3) | yes | |
| location_text | String(300) | yes | |
| participant_ids | JSON | no | default [] |
| identity_key | String(255) | yes | index |
| identity_version | String(40) | no | default `v1` |
| merge_group_id | Uuid | yes | index |
| merged_into_event_id | Uuid | yes | index |
| attributes_json | JSON | no | default {} |
| review_required | Boolean | no | default false |
| review_reason | Text | no | default "" |
| created_at/updated_at | DateTime(tz) | no | |

Индексы: `(case_id, event_type)`, `(case_id, primary_date)`, `(case_id, identity_key)`, `(case_id, status)`.

#### `case_event_mentions`
| Поле | Тип | Null | Примечание |
|---|---|---:|---|
| id | Uuid PK | no | |
| case_id | Uuid FK cases | no | index |
| event_id | Uuid FK case_events SET NULL | yes | index |
| event_type | String(80) | no | index |
| mention_text | Text | no | |
| quote_text | Text | no | default "" |
| document_id | Uuid FK case_documents SET NULL | yes | index |
| evidence_span_id | Uuid FK case_evidence_spans SET NULL | yes | index |
| source_ref | String(500) | no | default "" |
| page_number | Integer | yes | |
| char_start/end | Integer | yes | |
| document_date | Date | yes | |
| factual_action_date | Date | yes | |
| received_date | Date | yes | |
| event_date_from/to | Date | yes | |
| amount_minor_units | Integer | yes | |
| currency | String(3) | yes | |
| actor_text/counterparty_text/location_text | String(300) | yes | |
| confidence | Float | yes | |
| extraction_method | String(80) | no | |
| extraction_model | String(160) | yes | |
| status | String(40) | no | index |
| normalization_json/raw_payload | JSON | no | default {} |
| created_at/updated_at | DateTime(tz) | no | |

Индексы: `(case_id, event_type, factual_action_date)`, `(case_id, document_id)`, `(case_id, evidence_span_id)`, `(case_id, status)`.

#### `case_event_identity_decisions` (audit/explainability)
| Поле | Тип | Null | Примечание |
|---|---|---:|---|
| id | Uuid PK | no | |
| case_id | Uuid FK cases | no | index |
| left_mention_id | Uuid FK case_event_mentions SET NULL | yes | index |
| right_mention_id | Uuid FK case_event_mentions SET NULL | yes | |
| candidate_event_id | Uuid FK case_events SET NULL | yes | index |
| decision | String(30) | no | AUTO_MERGE/REVIEW/NO_MERGE/SPLIT/MERGE_MANUAL |
| score_total | Integer | yes | 0-100 |
| profile_version | String(40) | no | |
| explanation_json | JSON | no | |
| blocker_codes | JSON | no | default [] |
| created_by | String(60) | no | system/user |
| created_at/updated_at | DateTime(tz) | no | |

#### `case_fact_evidence_links` (рекомендуется)
| Поле | Тип | Null | Примечание |
|---|---|---:|---|
| id | Uuid PK | no | |
| case_id | Uuid FK cases | no | index |
| fact_id | Uuid FK case_facts CASCADE | no | index |
| evidence_span_id | Uuid FK case_evidence_spans CASCADE | no | index |
| link_role | String(40) | no | `supports|source|contradicts|context` |
| quote_match_status | String(30) | no | `exact|normalized|unverified` |
| confidence | Float | yes | |
| metadata_json | JSON | no | default {} |
| created_at/updated_at | DateTime(tz) | no | |

Unique/index: `(fact_id, evidence_span_id, link_role)` (или unique по паре при одной роли).

#### `case_fact_event_links` (рекомендуется)
Поля: `id, case_id, fact_id, event_id, link_role, confidence, metadata_json, timestamps`.  
Нужна для фактов, которые относятся к событию, но не равны ему.

### 7.3 Изменения существующих таблиц (аддитивно)

`case_facts` (extend): добавить поля из п.1.3; сохранить старые `status/confidence/fact_type/evidence_span_ids/legacy_source/normalized_value`.
`case_evidence_spans`: в будущем нормализовать `status` словарём §6.1 (без native enum). Текущие значения `extracted` совместимы.

### 7.4 Индексы/ограничения
- Не использовать PostgreSQL partial/GIN-only features в базовой миграции.
- Уникальность identity на первом этапе не делать жёсткой `UNIQUE(case_id, identity_key)` глобально, т.к. ключ может быть неполным; использовать обычный index + application-level decision. Жёсткий unique допустим только для `identity_key` когда `identity_key_is_complete=true` (отдельное поле) и подтверждено на обеих БД.
- Все таблицы с `case_id` индексировать по `case_id`.

---

## 8. Тесты (проект) для Phase 2/3

### 8.1 Unit: Event identity
- `test_identity_same_event_same_date_actor_amount` -> `AUTO_MERGE`.
- `test_identity_different_dates_outside_tolerance` -> blocker/`NO_MERGE`.
- `test_identity_same_date_different_amount` -> blocker/`NO_MERGE` для payment.
- `test_identity_missing_required_fields` -> `REVIEW`, не auto-merge.
- `test_identity_document_date_vs_factual_date_not_collapsed` -> two aspects preserved, no false merge by wrong field.
- `test_identity_deterministic_repeatability` (same input twice) -> identical decision/explanation.
- `test_identity_profile_version_changes_result_only_by_version` (фиксация версии).

### 8.2 Unit: merge / unmerge
- `test_merge_creates_audit_log_and_moves_mentions`.
- `test_merge_is_reversible_by_split`.
- `test_split_marks_both_events_review_required`.
- `test_conflicting_mention_after_merge_sets_event_conflicted`.

### 8.3 Unit: Fact extraction/linking contract
- `test_fact_without_evidence_gets_needs_review`.
- `test_fact_with_resolved_span_gets_source_matched`.
- `test_dual_write_fact_registry_populates_evidence_link_candidates` (после реализации линковки; сейчас фиксирует gap).
- `test_amount_fact_links_to_amount_item_and_span`.

### 8.4 Unit: event vs mention
- `test_multiple_mentions_same_event_single_event_record`.
- `test_one_document_many_mentions_different_events`.
- `test_mention_requires_provenance_fields`.

### 8.5 Integration (SQLite, как в проекте)
- CRUD/replace для `case_events`, `case_event_mentions`, decision logs.
- Переносимость JSON/UUID/DateTime(tz) на SQLite.
- Cascade delete case -> events/mentions/links.
- Проверка индексов/запросов выборки по `case_id + event_type + date`.

### 8.6 Regression/контракты
- Не ломать существующие тесты `test_case_facts.py`, `test_fact_extraction.py`, `test_evidence_validation.py`.
- Добавить контрактный тест: legacy `EvidencePack` -> adapter не создаёт Event/Fact без provenance-маркера.

### 8.7 Property/fixture tests (golden)
- Набор размеченных mention-пар: expected `AUTO_MERGE/REVIEW/NO_MERGE`.
- Метрики: precision/recall merge, отдельная метрика over-merge rate (ложные слияния) и under-merge rate.

---

## 9. Открытые вопросы / риски

1. **Коллизия имён `CaseFact` (DB) vs `CaseFact` (extraction schema).** Риск путаницы в коде/ревью. Нужна явная конвенция в Phase 2 (например `TraceCaseFact` alias в коде или rename schema) — но это уже изменение кода.
2. **Текущий gap линковки.** `case_evidence_trace._fact_rows_from_registry()` пишет `evidence_span_ids=[]`. Без resolver'а quote->span/fact невозможно выполнить инвариант «fact имеет evidence IDs».
3. **Provenance offsets.** `CaseEvidenceSpan.char_start/end` часто null при dual-write из EvidencePack/ingestion. Для §3.4 ТЗ нужна верификация `source_text[start:end]==quote`; сначала нужен канонический source text resolver.
4. **Дата/время события.** В модели есть только `event_date` (Date). Для заседаний/получения документов может понадобиться time; хранить в `temporal_scope` JSON (переносимо) либо добавить `DateTime` поля позже.
5. **Стабильность identity key при нормализации имён.** Агрессивная нормализация может схлопнуть разных лиц; слабая — раздробить. Нужны golden fixtures на русских названиях/ИП/ООО.
6. **Множественные участники и роли.** В текущем `CaseFact.party_role` одна роль. Реальные события многосторонние; потребуется `participant_ids`/links, не строка.
7. **Source of truth для статусов.** Сейчас статусы строковые и свободные. Нужен централизованный словарь/валидатор, иначе в БД появятся несовместимые значения.
8. **Performance на SQLite.** JSON-list поля не индексируются переносимо. Для Phase 2+ reverse lookup критичен -> link-таблицы обязательны.
9. **Миграционная стратегия legacy.** `FactRegistry.payload` и DB `case_facts` будут сосуществовать. Нужен adapter/feature flag и backfill-план, но без изменения runtime path до shadow mode.
10. **LLM extraction не даёт subject/predicate/object.** Текущий prompt/schema извлекает плоский текст. Переход к SPO потребует нового extraction schema и оценки качества на локальной модели (CPU/RTX 3050 ограничения).
11. **Event identity без ручной разметки.** Пороги/профили нельзя калибровать без размеченных кейсов; до benchmark использовать консервативный `REVIEW` по умолчанию.
12. **Конфликт с существующим reconciliation.** `amount_reconciliation` уже пишет synthetic facts в `case_facts`; нужно не сломать этот путь и отдельно типизировать такие факты (`fact_type=amount_conflict`, `source=amount_reconciliation`).

## Краткое резюме

- Создан проектный документ `docs/design/EVENT_IDENTITY_RULES.md` (без изменений кода).
- За основу взят канонический trace-слой: `CaseEvidenceSpan/DocumentSpan + CaseFact/CaseAmountItem`; legacy EvidencePack/FactRegistry snapshot трактуются как адаптеры.
- Предложено аддитивное расширение `case_facts` под ТЗ §4.1 (subject/predicate/object/normalized_statement/event_id/temporal_scope/party_position_ids/verification_status/source metadata) с сохранением текущих полей для совместимости.
- Спроектированы `CaseEvent` + `CaseEventMention` + `EventTypeProfile` (версионируемые правила), жёсткое различие «событие vs упоминание», детерминированная identity-оценка с explainability и blockers.
- Зафиксированы правила защиты от over/under-merge, обязательный provenance, статусы/переходы, переносимая схема (UUID/JSON/String/DateTime tz, без PG-only) и тест-план (identity, merge/split, fact-evidence contract, event-vs-mention).