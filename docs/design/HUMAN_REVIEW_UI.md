# HUMAN_REVIEW_UI — дизайн human review / UI (Phase 1, design-only)

Дата: 2026-12-05  
Статус: проектирование (без изменения кода/конфигов/тестов)  
Основание: ТЗ `writing-block (19).md` §5, §6, §8, §11, §19, §28 (п.20); `docs/design/DISPUTE_MODEL.md`; `docs/design/CASE_ANALYSIS_PACKAGE.md`; `docs/design/EVENT_IDENTITY_RULES.md`; `docs/audit/CURRENT_RUNTIME_MAP.md`; текущие API (`backend/app/api/routes/{drafts,cases,facts,claims}.py`), `backend/app/services/export_gate.py`; текущий UI (`frontend/index.html`, `frontend/app.js`); `docs/ACCEPTANCE_CHECKLIST_17.md`.

## 0. Цель и границы

Этот документ задаёт UI и API-контракты для **человеческой проверки** материалов дела и проекта судебного акта. UI не принимает юридическое решение и не повышает статус данных без действия человека.

Ограничения (не нарушать):
- Система формирует только **ПРОЕКТ** судебного акта/документа. В UI нет действий «утвердить как акт суда», «подписать», «вступило в силу».
- Нет фактов/доказательств/норм/событий без источника. Нет источника → `ТРЕБУЕТ ПРОВЕРКИ СПЕЦИАЛИСТОМ` / `SOURCE_UNAVAILABLE` / `UNVERIFIABLE`.
- Каждое существенное утверждение показывается с provenance (документ, страница/абзац, цитата, offset, версия источника) и ссылкой на источник.
- Нельзя создавать процессуальное событие, которого нет в протоколе/материалах.
- Не отвечать за редакцию нормы на дату события: показывать `effective_from/effective_to/as_of_date`; при неизвестности — предупреждение.
- Нет автоматического утверждения решений. Финальное действие — за человеком.
- В интерфейсе всегда отображается юридическое предупреждение (п.70 ТЗ).
- Локально. PII/тексты документов не уходят наружу и не пишутся в логи/телеметрию UI.

Связь с текущим runtime (as-is): сегодня UI — одна страница (`index.html`/`app.js`) с выбором дела, загрузкой документов, конструктором иска, генерацией/просмотром проекта, редактированием текста, вопросами (gaps), экспортом DOCX. Реестры Evidence/Fact/Event/PartyPosition/Dispute/Contradiction/CAP в runtime как единый review-объект ещё не собраны; дизайн ниже задаёт целевое состояние и аддитивную миграцию.

## 1. Экраны и панели

Общий каркас (единый case-workspace): левая колонка — дело/документы/фильтры; центр — рабочая панель; правая панель — детали выбранного объекта (provenance, цитата, действия review, audit trail). Верхняя полоса всегда видна:

> «Система формирует ПРОЕКТ документа. Окончательное решение и юридическая ответственность — у специалиста. Данные без подтверждённого источника требуют проверки.»

### 1.1 Обзор дела (Case Overview)
- **Назначение:** статус готовности к анализу/генерации, состав материалов, риски.
- **Данные:** карточка дела (`GET /api/cases/{id}`), документы (`GET /api/cases/{id}/documents`), сводка качества (`quality_metrics` CAP), блокеры preflight/export.
- **Панели:** «Документы и версии», «Готовность» (ingestion/OCR/trace/facts/legal), «Блокеры» (P0), «Что требует проверки».
- **Действие:** перейти к источнику/проблемному объекту; запустить извлечение фактов (существующий `POST /api/cases/{id}/facts`) только как запуск процесса, без авто-подтверждения результата.

### 1.2 Evidence (доказательства / фрагменты источника)
- **Назначение:** реестр извлечённых фрагментов с доказуемой привязкой к источнику.
- **Список:** таблица/лента фрагментов: документ, тип, страница, короткая цитата, статус проверки, количество связанных фактов/позиций/споров, признаки риска (OCR, injection warning, source unavailable).
- **Детали (правый drawer):** полный текст цитаты, источник (filename, page, char_start/end, span/chunk id, text hash/version), preview страницы/фрагмента, связанные объекты.
- **Фильтры:** документ, статус, «только без источника/offset», «только с предупреждением», категория.
- **Текущая совместимость:** существующий `GET /api/cases/{id}/evidence` (EvidenceItem category/content/source) отображается как legacy-view «Фрагменты (legacy)» до появления CAP/EvidenceFragmentRef.

### 1.3 Facts (факты)
- **Назначение:** проверка нормализованных фактов до их использования в споре/проекте.
- **Список:** факт, тип, субъект/объект/дата/сумма, статус, confidence (как служебный индикатор), источник(и), связанные события/споры.
- **Детали:** normalized statement + structured value, evidence links, дата-qualifier (`document_date/factual_action_date/received_date/unknown`), история review.
- **Действия:** подтвердить/отклонить/исправить/пометить «не подтверждено источником»; создать связь с evidence вручную только с выбором существующего span.
- **Текущая совместимость:** `GET /api/cases/{id}/facts` (FactRegistry snapshot) отображается read-only; review-операции включаются только после появления reviewable fact records (Phase 2+).

### 1.4 Events (события)
- **Назначение:** проверка таймлайна и процессуальных событий.
- **Вид:** таймлайн + таблица. Каждое событие — карточка с датой/интервалом, типом, участниками, основанием.
- **Детали:** mentions (упоминания в документах), identity-decision explanation (почему объединено/не объединено), ссылки на факты/evidence.
- **Ограничение:** кнопки «Добавить событие» нет по умолчанию. Допустимо только «создать запись кандидата из существующего evidence» с обязательным источником и статусом `candidate/review_required`; событие без evidence не сохраняется. Процессуальные события из протокола помечаются типом источника `procedural_source`.
- **Действия:** подтвердить/разделить/объединить/отклонить кандидата; ручная правка только полей, не противоречащих источнику (например, нормализованная дата при наличии quote).

### 1.5 Party positions (позиции сторон)
- **Назначение:** сопоставить, что утверждает каждая сторона, и на чём основано.
- **Вид:** раздельные колонки/фильтры по роли (`истец/ответчик/третье лицо/суд/иное`) + общий список.
- **Карточка позиции:** краткая формулировка, тип (`claim/objection/admission/procedural_request/explanation/other`), сторона, источник-цитата, связанные факты/доказательства, статус.
- **Действия:** подтвердить/отклонить/переформулировать (с сохранением исходной цитаты), привязать evidence/fact, отметить «позиция не подтверждена источником».
- **Запрет:** не превращать позицию стороны в установленный факт; UI показывает метку «утверждение стороны».

### 1.6 Disputes (споры)
- **Назначение:** карта предметов спора для проверки человеком.
- **Вид:** список споров + матрица «предмет спора × позиции сторон × доказательства».
- **Карточка:** `subject_matter`, `dispute_type` (factual/legal/evidentiary/procedural/mixed), статус, confidence как «уверенность классификации» (не доказанность), unresolved questions, review_required.
- **Статусы (из DISPUTE_MODEL):** `not_disputed_by_parties`, `disputed`, `partially_disputed`, `insufficient_information`, `conflicting_evidence`, `requires_human_review`, `resolved_by_court` (только manual/human-verified источник решения).
- **Действия:** подтвердить спор, изменить тип/статус, пометить «недостаточно информации», привязать/отвязать позиции/facts/evidence/contradictions, добавить вопрос на проверку.
- **Запрет:** `not_disputed_by_parties` нельзя ставить автоматически при отсутствии данных; отсутствие возражений отображается как «в материалах возражений не найдено», а не как признание.

### 1.7 Contradictions (противоречия)
- **Назначение:** показать возможные/подтверждённые расхождения, не делая автоматический вывод.
- **Вид:** очередь review (triage) + таблица.
- **Карточка:** объект A/B, тип `SUPPORTS/CONTRADICTS/PARTIALLY_SUPPORTS/MENTIONS_ONLY/UNRELATED/INSUFFICIENT_CONTEXT`, метод обнаружения (`rule/llm/hybrid/manual`), explanation, evidence/facts по обе стороны.
- **Действия:** подтвердить/отклонить/переклассифицировать/пометить «нужен контекст»; при подтверждении — предложить связать со спором (не создавать спор автоматически без подтверждения).
- **UI-правило:** LLM-detected противоречие всегда с бейджем `LLM-assisted` и `Требует проверки человеком`.

### 1.8 Claims (требования/утверждения проекта)
- **Назначение:** проверка поддержанности текста проекта доказательствами.
- **Текущая совместимость:** экран «Проект/Проверка» использует `DraftOut.sections`, `DraftOut.verification`, `GET /api/drafts/{id}/gaps`, `GET /api/drafts/{id}/claims` (claim registry-lite), `POST /api/drafts/{id}/reverify`.
- **Целевой вид:** список claim-предложений/абзацев с привязкой к section/paragraph/sentence, materiality, support status (`SUPPORTED/UNSUPPORTED/CONTRADICTED/UNVERIFIABLE`), verification status.
- **Детали:** исходный текст claim, нормализованный текст, ссылки на facts/evidence/legal sources, причина review/block.

### 1.9 Warnings / Review Queue
- **Назначение:** единое место для блокеров и рисков.
- **Источники:** preflight (`DraftGenerationBlocked`), verification issues, source-integrity, legal applicability, contradictions/disputes review_required, ingestion warnings (OCR/injection), export gate блоки.
- **Группировка:** `Блокирует экспорт` (P0/CRITICAL), `Требует проверки` (P1), `Информация` (P2).
- **Поведение:** предупреждение ведёт к конкретному объекту (deep-link по `case_id` + object type/id + anchor).

## 2. Действия человека и audit trail

### 2.1 Базовые действия (для evidence/fact/event/position/dispute/contradiction/claim)
| Действие | Когда доступно | Эффект | Ограничение |
|---|---|---|---|
| Подтвердить | Есть provenance и объект понятен | Статус `human_verified/confirmed/accepted` (по типу) | Не создаёт юридический вывод; только подтверждает проверку человеком |
| Отклонить | Объект ошибочен/не относится к делу | `rejected` | Исходные данные не удаляются; сохраняется причина |
| Отредактировать | Нужно уточнить формулировку/нормализацию | Новая версия поля + старое значение в audit | Нельзя менять quote/source offsets вручную без пометки «ручная коррекция»; нельзя добавлять факт без источника |
| Запросить проверку | Недостаточно данных/конфликт | `review_required/needs_review` + вопрос | Обязательна причина/вопрос |
| Прокомментировать | Любой объект | Комментарий в audit trail | Комментарий не меняет юридический статус сам по себе |

Дополнительно по типам:
- **Facts:** «отвязать evidence» только если есть причина; «привязать evidence» только к существующему span.
- **Events:** merge/split/mark_conflicted; merge требует reason и показа обеих карточек.
- **Disputes:** change_status/change_type/link/unlink; `resolved_by_court` только при ручном указании источника решения (цитата/документ/страница).
- **Contradictions:** reclassify relation type; подтверждение не меняет факт автоматически.
- **Claims/Draft text:** текущие действия сохраняются (`/drafts/{id}/edit`, `/drafts/{id}/apply-edit`, `/drafts/{id}/gaps/answer`), но каждая правка фиксируется как human action.

### 2.2 Audit trail (обязательный)

Каждое действие человека пишет audit event (через существующий `AuditRepository.log`/audit API-паттерн). Минимальные поля:

```yaml
ReviewAuditEvent:
  event_id: uuid
  case_id: uuid
  object_type: evidence|fact|event|party_position|dispute|contradiction|claim|draft|draft_version|export
  object_id: uuid|string
  action: confirm|reject|edit|request_review|comment|merge|split|link|unlink|status_change|export_attempt|export_blocked
  actor: string            # user id/login; не PII в свободном тексте
  actor_role: string
  reason_code: string|null
  reason_text: string|null # коротко; без копирования полного текста документа
  before: {status?, value?, links?}   # только IDs/статусы/короткие нормализованные поля
  after: {status?, value?, links?}
  source_refs: [{document_id?, page?, span_id?, evidence_id?, quote_hash?}]
  created_at: datetime(tz)
  request_id: string|null
```

Правила audit:
- Не логировать полный текст документа, полный текст цитаты, ФИО/адреса/контакты в сыром виде; хранить IDs, хэши, номера страниц, короткие коды причин.
- Audit trail видим в UI на панели объекта (кто, когда, что изменил, почему).
- Для export фиксировать `export_attempt` / `export_blocked` / `export_allowed` с причиной (p0_count, stale, mode).
- Audit неизменяемый (append-only).

## 3. Provenance: как показывать и переходить к источнику

### 3.1 Обязательные поля provenance в UI
Для каждого evidence/fact/event/position/dispute/contradiction/claim показывать (если поле есть):
- Документ: `filename`, `document_id`, `document_type`, версия (`file_hash/sha256`, `source_version`, `text_version`).
- Локация: `page_number`/`page_label`, `paragraph`/section anchor (если есть), `char_start`, `char_end`.
- Цитата: `quote` (точный фрагмент) + пометка качества привязки `locator_quality` (`exact|normalized|unresolved`).
- Извлечение: `extraction_method` (`deterministic/llm/manual/import/rule`), `extractor_version/model` (если применимо).
- Статус источника: `source_available`, `verification_status`.

Если provenance неполный, UI не скрывает объект, а показывает его в состоянии `review_required/unverifiable` с явным текстом: «Источник не подтверждён/локализация неполная».

### 3.2 UX перехода к источнику
- Клик по цитате/бейджу источника открывает **Source Viewer** (drawer/модальное окно, не уводя из контекста проверки).
- Source Viewer показывает: метаданные документа, номер страницы, выделенную цитату, соседний контекст (ограниченный), кнопку «Открыть документ дела».
- Переходы:
  - из Evidence → документ/страница/offset;
  - из Fact/Position/Claim → список evidence spans → конкретный span;
  - из Dispute/Contradiction → связанные стороны A/B с двумя source viewer панелями (сравнение).
- Для legacy evidence (`source` dict без offsets) показывать только доступные поля и бейдж `Локализация неполная`.
- Никакого «умного» восстановления отсутствующего offset. Если offset/quote не совпали с текущей версией текста — статус `SOURCE_MISMATCH`, требовать ручную проверку.

### 3.3 Правило отображения цитат
- Цитата отображается как evidence, не как вывод системы.
- Длинные цитаты сворачиваются; полный текст доступен по раскрытию.
- Если цитата содержит PII, в списках показывать маскированный preview (по тем же правилам masking), полный фрагмент — только в защищённом detail-view с аудитом открытия при включённом строгом режиме.

## 4. Как не создавать ложную достоверность

### 4.1 Язык интерфейса (обязательные формулировки)
| Не показывать | Показывать |
|---|---|
| «Доказано», «Установлено системой», «Факт подтверждён ИИ» | «Подтверждено специалистом» / «Извлечено из источника» / «Требует проверки специалистом» |
| «Суд решил», «Решение принято» | «Проект вывода» / «Кандидат формулировки» / «Черновик для проверки» |
| «Спора нет» (без доказательства) | «В представленных материалах возражений не найдено» |
| «Противоречие доказано» (без review) | «Обнаружено возможное противоречие» |
| «Норма применима» (без даты/редакции) | «Норма найдена; применимость к дате события требует проверки» |

### 4.2 Confidence ≠ доказанность
- `confidence` показывать только как вторичный технический индикатор (иконка/процент в detail-view), с tooltip: «Показатель модели/правила, не является юридической достоверностью».
- В списках по умолчанию сортировать по `review_required`, материализации, статусу источника, а не по confidence.
- Запрещены зелёные «галочки успеха» только на основании confidence.
- Для LLM-assisted сущностей обязательный бейдж `LLM-assisted`.

### 4.3 Статусы и визуальная семантика
Нейтральная палитра статусов (без «юридически верно/неверно»):
- `extracted/candidate` — «Извлечено автоматически»
- `source_verified` — «Источник сопоставлен»
- `human_verified/confirmed` — «Проверено специалистом»
- `review_required/needs_review` — «Требует проверки»
- `unverifiable/source_unavailable` — «Нельзя подтвердить источником»
- `rejected` — «Отклонено специалистом»
- `conflicting_evidence` — «Есть конфликтующие источники»

### 4.4 Постоянные предупреждения
- Глобальный баннер п.70 ТЗ — всегда.
- Баннер контекста: «Проект подготовлен по загруженным материалам; полнота зависит от состава дела».
- Перед экспортом/копированием: предупреждение, если есть `review_required`, `UNVERIFIABLE`, stale verification, P0.
- Для legal references: предупреждение о редакции нормы на дату события (`effective_from/effective_to/as_of_date`).

## 5. API-контракты (эскиз, аддитивно)

Принцип совместимости: существующие endpoints не менять по смыслу и не ломать поля. Новые endpoints добавлять версионированием пути (`/api/review/...`) или новыми ресурсами; расширять ответы только необязательными полями.

### 5.1 Существующие контракты (используем как есть)

| Экран/действие | Существующий endpoint | Примечание |
|---|---|---|
| Дело/документы | `GET/POST/PATCH /api/cases*`, `POST /api/cases/{id}/documents*` | Без изменений |
| Факты (snapshot) | `POST /api/cases/{id}/facts`, `GET /api/cases/{id}/facts` | Текущий async job + snapshot |
| Проект | `POST /api/cases/{id}/draft?wait=bool`, `GET /api/cases/{id}/drafts`, `GET /api/drafts/{id}` | Сохраняем `DraftOut` |
| Gaps/ответы | `GET /api/drafts/{id}/gaps`, `POST /api/drafts/{id}/gaps/answer` | Сохраняем |
| Reverify/export/edit | `POST /api/drafts/{id}/reverify`, `POST /api/drafts/{id}/export-docx`, `POST /api/drafts/{id}/edit`, `POST /api/drafts/{id}/apply-edit`, `PATCH /api/drafts/{id}/status` | Сохраняем |
| Claim constructor/suggest | `POST /api/cases/{id}/claim`, `POST /api/cases/{id}/claim/suggest` | Сохраняем |
| Claim registry-lite | `GET /api/drafts/{id}/claims` | Сохраняем, расширять только optional-полями |

### 5.2 Новые read endpoints (целевые)

```http
GET /api/cases/{case_id}/review/overview
```
Ответ: сводка по counts/status/blockers/quality_metrics/source_snapshot_hash.

```http
GET /api/cases/{case_id}/review/evidence?status=&document_id=&q=&limit=&offset=
GET /api/cases/{case_id}/review/facts?status=&type=&q=&limit=&offset=
GET /api/cases/{case_id}/review/events?status=&from=&to=&q=&limit=&offset=
GET /api/cases/{case_id}/review/party-positions?party_role=&status=&q=&limit=&offset=
GET /api/cases/{case_id}/review/disputes?status=&type=&review_required=&limit=&offset=
GET /api/cases/{case_id}/review/contradictions?status=&relation_type=&review_required=&limit=&offset=
GET /api/drafts/{draft_id}/review/claims?status=&support_status=&section_id=&limit=&offset=
```

Общий формат списка:
```yaml
ReviewListResponse[T]:
  items: [T]
  total: int
  limit: int
  offset: int
  filters: dict
```

### 5.3 Объекты (эскиз полей)

```yaml
EvidenceReviewItem:
  evidence_id: uuid
  case_id: uuid
  document_id: uuid|null
  filename: string|null
  page_number: int|null
  char_start: int|null
  char_end: int|null
  quote: string
  locator_quality: exact|normalized|unresolved
  source_version: string|null
  extraction_method: string
  verification_status: extracted|source_verified|human_verified|rejected|review_required|source_unavailable
  review_required: bool
  warnings: [string]
  links: {facts:int, positions:int, disputes:int, contradictions:int}

FactReviewItem:
  fact_id: uuid
  fact_type/category: string
  normalized_statement: string
  normalized_value: dict
  party_role: string|null
  event_date: date|null
  temporal_scope: dict|null
  confidence: number|null        # UI: secondary indicator only
  status: extracted|source_matched|verified|needs_review|conflicted|unsupported|source_unavailable
  evidence: [EvidenceRef]
  review: ReviewState

PartyPositionReviewItem:
  position_id: uuid
  participant_id: uuid|null
  party_role: plaintiff|defendant|third_party|court|other
  position_kind: claim|objection|admission|procedural_request|explanation|other
  text: string
  source_quote: string|null
  status: extracted|source_verified|human_verified|rejected|review_required
  confidence: number|null
  evidence: [EvidenceRef]
  facts: [FactRef]

DisputeReviewItem:
  dispute_id: uuid
  dispute_key: string
  subject_matter: string
  dispute_type: factual|legal|evidentiary|procedural|mixed
  status: not_disputed_by_parties|disputed|partially_disputed|insufficient_information|conflicting_evidence|requires_human_review|resolved_by_court
  confidence: number|null
  summary: string|null
  unresolved_questions: [string]
  review_required: bool
  positions: [PositionRef]
  facts: [FactRef]
  evidence: [EvidenceRef]
  contradictions: [ContradictionRef]

ContradictionReviewItem:
  contradiction_id: uuid
  relation_type: SUPPORTS|CONTRADICTS|PARTIALLY_SUPPORTS|MENTIONS_ONLY|UNRELATED|INSUFFICIENT_CONTEXT
  status: open|confirmed|rejected|needs_context|resolved
  detection_method: rule|llm|hybrid|manual
  confidence: number|null
  explanation: string
  review_required: bool
  left: {fact_id?, evidence_id?, quote?, document?}
  right: {fact_id?, evidence_id?, quote?, document?}

ClaimReviewItem:
  claim_id: uuid
  draft_id: uuid
  draft_version: int
  section_id: string
  paragraph_index: int|null
  sentence_index: int|null
  claim_type: FACT|AMOUNT|DATE|LEGAL_REFERENCE|PROCEDURAL|PARTY_ROLE|OTHER
  materiality: LOW|MEDIUM|HIGH|CRITICAL
  text: string
  support_status: SUPPORTED|UNSUPPORTED|CONTRADICTED|UNVERIFIABLE
  verification_status: PENDING|VERIFIED|REVIEW_REQUIRED|REJECTED
  review_required: bool
  reason: string|null
  source_spans: [EvidenceRef]
  fact_ids: [uuid]
  legal_source_ids: [uuid]
```

`ReviewState` (общий): `{status, reviewed_by?, reviewed_at?, reason_code?, reason_text?, version}`.

### 5.4 Review commands (write endpoints)

```http
POST /api/review/{object_type}/{object_id}/decision
```
Тело:
```yaml
ReviewDecisionIn:
  action: confirm|reject|request_review|comment
  reason_code: string|null
  reason_text: string|null
  expected_version: int|null   # optimistic concurrency
  payload: dict|null           # type-specific
```

Type-specific payload:
- fact: `{normalized_statement?, normalized_value?, party_role?, event_date?, link_evidence_ids?, unlink_evidence_ids?}`
- party_position: `{text?, participant_id?, position_kind?, link_fact_ids?, link_evidence_ids?}`
- dispute: `{status?, dispute_type?, summary?, unresolved_questions?, link_position_ids?, link_fact_ids?, link_evidence_ids?, resolution_source_evidence_id?}`
- contradiction: `{status?, relation_type?, explanation_note?, linked_dispute_id?}`
- event: `{status?, primary_date?, merge_into_event_id?, split_mention_ids?}`
- claim: `{verification_status?, reviewer_note?}` (не меняет текст draft автоматически)

Ответ:
```yaml
ReviewDecisionOut:
  object_type: string
  object_id: uuid|string
  status: string
  review_state: ReviewState
  audit_event_id: uuid
```

Ошибки: `404` не найдено; `409` конфликт версий (`expected_version` устарел); `422` недопустимый переход/нет обязательного reason/provenance.

### 5.5 Совместимость и миграция

- Не переименовывать поля `DraftOut` (`sections`, `verification`, `sources`, `status`).
- Новые поля добавлять optional: например, `DraftOut.review_summary`, `VerificationOut.claim_registry_ref`.
- `GET /api/drafts/{id}/claims` оставить как есть; при появлении полной Claim Registry вернуть те же `summary/claims`, добавить optional `registry_version`, `items_total`, `source`.
- Export gate остаётся серверным: `assert_export_allowed(...)` в `export_draft_docx` не ослаблять; UI только отражает причину 409.
- Любой новый review endpoint должен работать при отсутствии CAP/registry: возвращать пустой список и `feature_status=not_available`, а не 500.

## 6. Human-in-the-loop gates

### 6.1 Обязательные гейты

| Этап | Гейт | Поведение |
|---|---|---|
| Ingestion/OCR | Предупреждение о качестве источника | Низкое качество/OCR/возможная injection → объект доступен, но `review_required` |
| Извлечение фактов/событий/позиций | Auto-extract ≠ verify | Статус `extracted/candidate`; нельзя использовать как «подтверждено» |
| Обнаружение споров/противоречий | LLM/rule suggestion only | Статус `requires_human_review/open`; человек подтверждает тип/статус/связи |
| Draft preflight | Блок генерации/секции | `DraftGenerationBlocked` (422) и/или section blockers показываются пользователю; тихого обхода нет |
| Verification | Stale/P0/P1 | Stale verification (`is_stale=true`) блокирует экспорт; P0 блокирует экспорт |
| Export DOCX | Серверный gate | `assert_export_allowed(p0_count, is_stale, mode)`; режим `draft` допустим только как явный черновой экспорт с watermark/баннером |
| Статус документа | Ручной переход | `PATCH /api/drafts/{id}/status` — явное действие человека; UI требует подтверждения |

### 6.2 Запрет авто-принятия
- Никаких фоновых задач, которые ставят `human_verified/confirmed/resolved_by_court/accepted`.
- Никаких автоматических merge событий/споров при confidence выше порога без review.
- Никакого автоприменения правок в draft из LLM/repair без показа diff и подтверждения пользователем (кроме уже существующего server-side repair в generation path, который помечается как сгенерированный/требующий проверки в verification).
- «Принять все» допустимо только как UI-пакет отдельных review-решений с явным списком затрагиваемых объектов и audit event на каждый объект.

### 6.3 Экспорт после review

Экспорт разрешён только при:
- `mode=draft` — явный черновой экспорт (разрешён текущим gate), с водяным знаком/заголовком «ПРОЕКТ, НЕ УТВЕРЖДЕНО»;
- `mode=final` (или обычный экспорт) — `p0_count == 0` и `is_stale == false`; дополнительно UI требует подтверждения чекбокса «Я проверил критические предупреждения» (клиентский UX-гейт, серверный gate остаётся источником истины).

Если экспорт заблокирован (409): показать причину, список блокеров, кнопки «Открыть проверку», «Перепроверить проект».

## 7. UX для больших дел и ошибок/деградации

### 7.1 Большие дела
- Серверная пагинация/фильтрация/поиск (`limit/offset`, фильтры по статусу/документу/типу/периоду).
- Виртуализация длинных списков (evidence/facts/claims) на фронте; lazy-load detail.
- Стабильные сортировки: сначала `review_required`, затем `materiality`, затем дата/документ.
- Пакетный review только в пределах отфильтрованного набора с preview количества и обязательным подтверждением.
- Сохранение рабочего контекста: выбранные фильтры, позиция скролла, последний объект.
- Source Viewer и review-panel открываются без перезагрузки списка.
- Для таймлайна событий — агрегация по датам/типам, раскрытие mentions по требованию.

### 7.2 Ошибки и деградация
| Ситуация | Поведение UI |
|---|---|
| LLM/embedding/Ollama недоступны | Показать баннер деградации (`/api/health`), разрешить ручной review, загрузку, просмотр источников, ручные правки; генерация — по фактическому ответу API |
| DB недоступна | Текущий 503 режим: понятная ошибка, без повторных мутирующих действий автоматически |
| Draft generation blocked (422) | Показать `blocked_sections`, `hard_blockers`, `missing_requirements`; кнопка перехода к нужной панели |
| Job pending/running долго | Прогресс/стадия/ETA, кнопка обновить статус, без автодобавления фактов/событий |
| Stale verification | Красно-жёлтый блокер «Проверка устарела», CTA «Перепроверить» |
| OCR низкого качества | Бейдж на документе/фрагменте, ограничить auto-use в «подтверждено», требовать review |
| Injection warning в документе | Явное предупреждение; цитаты показывать как недоверенный контент, без исполнения/рендера HTML |
| Source mismatch (hash/offset/quote) | Статус `SOURCE_MISMATCH`, блокировать подтверждение факта без ручной коррекции ссылки |
| Legal norm edition unknown | `review_required`, нельзя помечать как `SUPPORTED` legal claim |
| CAP/registry endpoint отсутствует | Скрыть раздел за feature-flag или показать «Раздел недоступен в текущей сборке» |

Технические принципы:
- Ошибки показывать по кодам/типам (`blocked`, `stale`, `source_unavailable`, `conflict`), не по сырым stack traces.
- Мутирующие действия с `expected_version`; при 409 — предложить обновить карточку.
- Сетевые повторы только для idempotent GET; POST review — без автоповтора.

## 8. Тесты (API/UI/E2E), доступность, PII

### 8.1 API-тесты
- Контрактные: существующие endpoints drafts/cases/facts/claims не меняют обязательные поля.
- Review endpoints: фильтры, пагинация, сортировка, пустые состояния, feature-flag off.
- Decision validation: недопустимые переходы статусов, обязательный reason, обязательный provenance для confirm/source_verified.
- Concurrency: `expected_version` → 409.
- Audit: каждое review/export решение создаёт audit event с actor/action/object/before/after.
- Export gate: 409 при P0/stale (mode!=draft), разрешение при draft mode; попытка export логируется.
- Security: нет PII/полных текстов документов в audit payload/логах.

### 8.2 UI-тесты (компонентные/интеграционные)
- Рендер глобального юридического предупреждения на всех основных экранах.
- Статусы и бейджи: confidence не отображается как «доказано»; LLM-assisted видим.
- Source viewer: открытие по клику, отображение page/offset/quote/version, состояние «локализация неполная».
- Review actions: confirm/reject/request review/edit показывают подтверждение, обновляют статус, пишут audit.
- Блокеры: stale/P0 блокируют кнопку обычного экспорта, показывают причину.
- Большие списки: пагинация/фильтры/виртуализация не теряют выбранный объект.

### 8.3 E2E (минимальный набор)
1. Загрузка документа → extraction → факт/позиция в очереди review → подтверждение человеком → audit event виден.
2. Два конфликтующих факта → contradiction/dispute отображены как `review_required` → человек подтверждает/отклоняет.
3. Draft с P0/stale → экспорт заблокирован (409 UI) → reverify/исправление → экспорт разрешён.
4. Legal reference без редакции на дату → отображается предупреждение, claim не становится SUPPORTED.
5. Деградация LLM (mock/unavailable) → UI не падает, ручной review доступен.

### 8.4 Доступность (a11y)
- Клавиатурная навигация: списки, фильтры, drawer, модалки, кнопки review.
- Видимый focus, корректный порядок табуляции, Escape закрывает drawer/modal.
- ARIA-роли для таблиц, диалогов, статус-бейджей, toast/alert.
- Контраст текста/бейджей не ниже WCAG AA; статус не кодируется только цветом (есть текст/иконка).
- Семантические заголовки панелей; формы с label/описанием ошибок.
- Для screen reader: «Требует проверки специалистом», «Источник не подтверждён», «Проект, не утверждён».

### 8.5 PII и безопасность данных
- Маскирование PII в списках/preview по политике masking; полный доступ только по роли и с основанием.
- Не сохранять в localStorage тексты документов/цитаты/PII; хранить только UI-настройки (фильтры, ширина панелей).
- Логи фронта без payload документов; ошибки — код + request_id.
- Любая выгрузка/копирование предупреждает о персональных данных.
- Скриншот/clipboard функции (если появятся) помечают «содержит ПДн, локальное использование».

## 9. Риски и открытые вопросы

### Риски
- **Ложная достоверность UI:** зелёные статусы/confidence могут быть восприняты как юридический вывод. Митигация: нейтральные статусы, запрет формулировок, п.70 баннер.
- **Неполный provenance в текущем runtime:** legacy EvidenceItem/source не всегда содержит offsets/page anchors. Митигация: честный статус `locator_quality=unresolved`, запрет auto-confirm.
- **Путаница FactRegistry snapshot и reviewable Fact records:** текущий `/facts` — snapshot, не объект review. Митигация: отдельные контракты/лейблы `snapshot` vs `review record`.
- **Процессуальные события без источника:** риск ручного добавления «события из головы». Митигация: создание только от evidence/протокола.
- **Конфликт версий при повторном анализе:** review-решения могут устареть после rebuild CAP. Митигация: `source_snapshot_hash`, optimistic concurrency, статус `superseded`.
- **PII в UI/audit:** цитаты и документы содержат персональные данные. Митигация: маскирование, запрет полных текстов в audit/logs, RBAC.
- **Производительность на больших делах:** длинные списки evidence/claims. Митигация: пагинация, виртуализация, узкие payload.
- **Дрейф статусов между слоями:** `status` у draft/fact/claim/dispute имеют разные словари. Митигация: единая карта отображения в UI и явные namespace.

### Открытые вопросы (для следующих фаз)
1. Какая роль/право даёт право подтверждать (`admin/lawyer/reviewer`) и нужен ли двойной review для P0?
2. Нужен ли режим «только чтение» для демонстрации/аудита без права менять статусы?
3. Где хранить review-решения: в CAP snapshot, отдельных таблицах, или overlay поверх trace-реестров?
4. Как переносить human review при новом `package_version`/re-extraction (переносить по стабильному ключу или помечать устаревшим)?
5. Какой минимальный объём citation context допустим показывать в UI без избыточного раскрытия PII?
6. Нужен ли отдельный viewer для PDF/DOCX с подсветкой offset, или достаточно текстового source viewer в MVP?
7. Как формализовать reason codes (справочник) для audit, чтобы не плодить свободный текст?
8. Включать ли ручной экспорт «черновик» в обычный режим или только под отдельным флагом/ролью?
9. Как отображать legal applicability при неизвестной дате события: блокер секции или warning?
10. Нужна ли отдельная панель «Качество источников» (OCR confidence, injection, hash mismatch) в MVP?

## Краткое резюме

Дизайн вводит case-workspace для проверки evidence/facts/events/positions/disputes/contradictions/claims/warnings с обязательным provenance и audit trail. Любой автоматический вывод остаётся кандидатом (`review_required`) до действия человека; confidence не трактуется как доказанность. Экспорт и финализация остаются под серверным gate и человеческим подтверждением. Предложенные API-контракты аддитивны и совместимы с текущими endpoints/моделями (`drafts/cases/facts/claims`, export gate, текущий frontend). 
