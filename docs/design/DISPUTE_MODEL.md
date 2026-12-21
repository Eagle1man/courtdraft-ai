# DISPUTE_MODEL — модель споров, позиций сторон и противоречий (Phase 1, D3)

Дата: 2026-12-05  
Статус: проект (без кода, без миграций)  
Область: CourtDraft AI, фазы 1/3/4/5/6 (Evidence/Fact/Event/Dispute/Contradiction/UCR)

## 0. Контекст и границы

Этот документ проектирует канонический слой для **позиций сторон, споров и противоречий**.

Опирается на фактическое состояние кода (Phase 0):
- Канонический trace-слой уже есть: `CaseEvidenceSpan` (`case_evidence_spans`), `CaseFact` (`case_facts`), `CaseAmountItem` (`case_amount_items`) — `backend/app/models/entities.py`.
- In-memory `EvidencePack` / `EvidenceItem` (`backend/app/agents/evidence_pack.py`) — адаптер для draft/verification, не хранилище истины.
- `FactRegistry` (`fact_registries.payload/summary`) — snapshot извлечения; extraction-`Contradiction` в `backend/app/extraction/schemas.py` и `detect_contradictions` в `backend/app/validation/evidence.py` покрывают только узкий кейс (суммы/даты) без ID-связей ТЗ §6.
- `CaseAnalysis` хранит `disputed_facts`/`claims`/`objections` как JSON без provenance-ID.
- Source-integrity/verification (`backend/app/verification/*`) проверяют цитаты/документы и частично claim support, но не имеют Claim Registry/Dispute Registry.

Согласованное решение (фиксируется здесь): **канонический слой — trace** (`CaseEvidenceSpan`, `CaseFact`, `CaseAmountItem` + новые сущности этого документа). **Legacy `EvidencePack` — адаптер/проекция** для существующего draft/verification pipeline; новые сущности не дублируют истину в `EvidencePack`, а материализуются в него при необходимости обратной совместимости.

Ограничения ТЗ (нарушение = баг):
- только проект судебного акта; спор/противоречие — аналитическая разметка, не судебный вывод;
- нет источника/связи → `REQUIRES_HUMAN_REVIEW` / `unknown` / `unproven`, но не «установлено»;
- каждое существенное утверждение и каждое противоречие имеют provenance;
- нельзя создавать процессуальное событие/факт спора, которого нет в материалах;
- вероятность/confidence не превращается в установленный факт.

## 1. PartyPosition — позиция стороны

### 1.1 Назначение

`PartyPosition` фиксирует **утверждение стороны** (истца, ответчика, третьего лица, процессуального участника), как оно следует из материалов дела. Это не факт дела и не вывод суда.

Примеры: «истец просит взыскать 120 000 руб.», «ответчик утверждает, что товар не передан», «третье лицо подтверждает поставку».

### 1.2 Модель (каноническая)

Таблица: `case_party_positions`.

| Поле | Тип (portable) | Обяз. | Описание |
|---|---|---:|---|
| `id` | `Uuid` PK | да | ID позиции |
| `case_id` | `Uuid` FK -> `cases.id` (CASCADE) | да | Дело |
| `participant_id` | `Uuid` FK -> `participants.id` (SET NULL), nullable | нет | Связь с участником дела, если сопоставлен |
| `party_role` | `String(40)` | да | Роль в позиции: `plaintiff` / `defendant` / `third_party` / `court` / `other` (нормализуется как в `extraction.normalize_party`) |
| `position_kind` | `String(40)` | да | Тип позиции: `claim` / `objection` / `admission` / `procedural_request` / `explanation` / `other` |
| `text` | `Text` | да | Нормализованная формулировка позиции (без домыслов) |
| `source_quote` | `Text` | нет | Короткая опорная цитата (если есть точный фрагмент) |
| `status` | `String(30)` | да | `extracted` / `source_verified` / `human_verified` / `rejected` / `review_required` |
| `confidence` | `Float`, nullable | нет | Уверенность извлечения (0..1), не юридическая достоверность |
| `source` | `String(40)` | да | `llm_extraction` / `rule_extraction` / `manual` / `adapter_evidence_pack` |
| `extraction_run_id` | `Uuid`, nullable | нет | Ссылка на запуск извлечения/джоб (логическая, без жёсткого FK на первом этапе) |
| `document_id` | `Uuid` FK -> `case_documents.id` (SET NULL), nullable | нет | Документ-источник |
| `primary_evidence_span_id` | `Uuid` FK -> `case_evidence_spans.id` (SET NULL), nullable | нет | Главный span-источник |
| `metadata_json` | `JSON` | да | `page`, `paragraph`, `source_ref`, `legacy_source`, `model`, `prompt_version`, `review_note` |

### 1.3 Связи позиции с evidence/facts

Отдельные link-таблицы (избегаем неатомарных массивов как единственного источника правды; `evidence_span_ids` в `CaseFact` остаются legacy-совместимым полем, но новые связи — таблицы):

`case_party_position_evidence_links`:
| Поле | Тип | Обяз. | Описание |
|---|---|---:|---|
| `id` | `Uuid` PK | да | |
| `case_id` | `Uuid` FK -> `cases.id` | да | денормализация для фильтра/индекса |
| `position_id` | `Uuid` FK -> `case_party_positions.id` (CASCADE) | да | |
| `evidence_span_id` | `Uuid` FK -> `case_evidence_spans.id` (CASCADE) | да | |
| `role` | `String(20)` | да | `supports` / `mentions` / `source` |
| `created_at` / `updated_at` | `DateTime(timezone=True)` | да | |

`case_party_position_fact_links`:
| Поле | Тип | Обяз. | Описание |
|---|---|---:|---|
| `id` | `Uuid` PK | да | |
| `case_id` | `Uuid` FK -> `cases.id` | да | |
| `position_id` | `Uuid` FK -> `case_party_positions.id` (CASCADE) | да | |
| `fact_id` | `Uuid` FK -> `case_facts.id` (CASCADE) | да | |
| `role` | `String(20)` | да | `asserts` / `relies_on` / `contradicted_by` |
| `created_at` / `updated_at` | `DateTime(timezone=True)` | да | |

Ограничение целостности (уровень сервиса + DB unique index): одна и та же пара (`position_id`, `evidence_span_id`, `role`) / (`position_id`, `fact_id`, `role`) не дублируется.

### 1.4 Правила

- Позиция должна иметь **хотя бы один источник**: `primary_evidence_span_id` ИЛИ строка в `case_party_position_evidence_links` ИЛИ (`document_id` + `source_quote` + валидируемый source ref в `metadata_json`).
- Позиция не может иметь `status=human_verified` без human-review события (audit trail, вне этого документа).
- `confidence` не повышает статус: `confidence=0.99` при отсутствии проверенного span остаётся `review_required`/`extracted`.
- LLM может формулировать `text`, но не может создавать позицию без привязки к найденному фрагменту.

## 2. Dispute — спор

### 2.1 Назначение

`Dispute` — структурированное представление пункта спора между позициями сторон. Dispute агрегирует позиции/факты/доказательства, но не разрешает спор по существу.

### 2.2 Типы спора (`dispute_type`, String)

| Значение | Когда использовать |
|---|---|
| `factual` | спор о том, имело ли место событие/факт (поставка, оплата, уведомление) |
| `legal` | спор о правовой квалификации/применимой норме/последствиях |
| `evidentiary` | спор о допустимости, относимости, достоверности, достаточности доказательства |
| `procedural` | спор о процессуальных действиях/сроках/юрисдикции/надлежащем извещении |
| `mixed` | комбинация; при использовании обязателен `metadata_json.type_reason` |

### 2.3 Статусы спора (`status`, String)

Статусы ТЗ §5.3 + нормализация для канонического слоя:

| Значение | Семантика | Можно считать «установлено»? |
|---|---|---|
| `not_disputed_by_parties` | в материалах не видно возражений по этому пункту | нет (это не подтверждение факта, только отсутствие зафиксированного спора) |
| `disputed` | стороны занимают несовместимые позиции | нет |
| `partially_disputed` | спор касается части состава/суммы/периода | нет |
| `insufficient_information` | данных недостаточно для квалификации | нет |
| `conflicting_evidence` | материалы содержат конфликтующие доказательства | нет |
| `requires_human_review` | автоматическая квалификация небезопасна | нет |
| `resolved_by_court` | только после human-verified ввода результата суда/пользователя; агент не ставит автоматически | только как отражённый человеком результат, с `resolution_source=manual` |

`confidence` (0..1) — техническая уверенность классификатора/детектора; **не** статус доказанности.

### 2.4 Модель

Таблица: `case_disputes`.

| Поле | Тип (portable) | Обяз. | Описание |
|---|---|---:|---|
| `id` | `Uuid` PK | да | |
| `case_id` | `Uuid` FK -> `cases.id` (CASCADE) | да | |
| `dispute_key` | `String(120)` | да | Стабильный ключ в пределах дела (`D-001`/hash предмета) для идемпотентного upsert |
| `subject_matter` | `Text` | да | Предмет спора (короткая нейтральная формулировка) |
| `dispute_type` | `String(30)` | да | factual/legal/evidentiary/procedural/mixed |
| `status` | `String(40)` | да | статус из §2.3 |
| `confidence` | `Float`, nullable | нет | 0..1, только техническая уверенность |
| `summary` | `Text` | нет | Нейтральное резюме для UI (без «суд установил») |
| `unresolved_questions` | `JSON` (list[str]) | да | Что должен проверить человек |
| `review_required` | `Boolean` | да | default true для автоматических записей |
| `detection_method` | `String(40)` | да | `rule` / `llm_assisted` / `manual` / `hybrid` |
| `detected_by_run_id` | `Uuid`, nullable | нет | запуск анализатора |
| `source_basis` | `String(40)` | да | `party_positions` / `contradictions` / `facts` / `mixed` |
| `metadata_json` | `JSON` | да | provenance, prompt/model/version, explanation, limitations |

### 2.5 Связи спора

`case_dispute_position_links`:
| Поле | Тип | Обяз. | Описание |
|---|---|---:|---|
| `id` | `Uuid` PK | да | |
| `case_id` | `Uuid` FK -> `cases.id` | да | |
| `dispute_id` | `Uuid` FK -> `case_disputes.id` (CASCADE) | да | |
| `position_id` | `Uuid` FK -> `case_party_positions.id` (CASCADE) | да | |
| `side` | `String(20)` | да | `plaintiff` / `defendant` / `third_party` / `other` |
| `relation` | `String(30)` | да | `asserts` / `denies` / `qualifies` / `supports` |

`case_dispute_fact_links`:
| Поле | Тип | Обяз. | Описание |
|---|---|---:|---|
| `id` | `Uuid` PK | да | |
| `case_id` | `Uuid` FK -> `cases.id` | да | |
| `dispute_id` | `Uuid` FK -> `case_disputes.id` (CASCADE) | да | |
| `fact_id` | `Uuid` FK -> `case_facts.id` (CASCADE) | да | |
| `relation` | `String(30)` | да | `subject` / `supports` / `contradicts` / `context` |

`case_dispute_evidence_links`:
| Поле | Тип | Обяз. | Описание |
|---|---|---:|---|
| `id` | `Uuid` PK | да | |
| `case_id` | `Uuid` FK -> `cases.id` | да | |
| `dispute_id` | `Uuid` FK -> `case_disputes.id` (CASCADE) | да | |
| `evidence_span_id` | `Uuid` FK -> `case_evidence_spans.id` (CASCADE) | да | |
| `relation` | `String(30)` | да | `supporting` / `contradicting` / `context` / `procedural_source` |

`case_dispute_contradiction_links`:
| Поле | Тип | Обяз. | Описание |
|---|---|---:|---|
| `id` | `Uuid` PK | да | |
| `case_id` | `Uuid` FK -> `cases.id` | да | |
| `dispute_id` | `Uuid` FK -> `case_disputes.id` (CASCADE) | да | |
| `contradiction_id` | `Uuid` FK -> `case_contradictions.id` (CASCADE) | да | |
| `relation` | `String(20)` | да | `caused_by` / `related` |

## 3. Contradiction — противоречие

### 3.1 Назначение

`Contradiction` фиксирует отношение между двумя сущностями (факт/факт, факт/доказательство, доказательство/доказательство, позиция/доказательство), которое требует внимания человека или детерминированного правила. Это не автоматическое «ложь/истина».

### 3.2 Модель (по ТЗ §6.3–6.4)

Таблица: `case_contradictions`.

| Поле | Тип (portable) | Обяз. | Описание |
|---|---|---:|---|
| `id` | `Uuid` PK | да | `contradiction_id` |
| `case_id` | `Uuid` FK -> `cases.id` (CASCADE) | да | |
| `fact_id_a` | `Uuid` FK -> `case_facts.id` (SET NULL), nullable | условно | минимум один из fact/evidence A |
| `fact_id_b` | `Uuid` FK -> `case_facts.id` (SET NULL), nullable | условно | минимум один из fact/evidence B |
| `evidence_id_a` | `Uuid` FK -> `case_evidence_spans.id` (SET NULL), nullable | условно | ссылка на фрагмент доказательства A |
| `evidence_id_b` | `Uuid` FK -> `case_evidence_spans.id` (SET NULL), nullable | условно | ссылка на фрагмент доказательства B |
| `position_id_a` | `Uuid` FK -> `case_party_positions.id` (SET NULL), nullable | нет | расширение для позиционных конфликтов |
| `position_id_b` | `Uuid` FK -> `case_party_positions.id` (SET NULL), nullable | нет | расширение для позиционных конфликтов |
| `relation_type` | `String(30)` | да | см. §3.3 |
| `detection_method` | `String(30)` | да | `rule_amount` / `rule_date` / `rule_status` / `rule_reference` / `llm_semantic` / `manual` / `hybrid` |
| `confidence` | `Float`, nullable | нет | 0..1; для rule обычно 1.0 или null |
| `explanation` | `Text` | да | нейтральное объяснение, почему зафиксировано отношение |
| `review_required` | `Boolean` | да | default true для LLM/hybrid; для жёстких rule — тоже true, пока человек не подтвердит последствия |
| `severity` | `String(20)` | да | `low` / `medium` / `high` / `critical` (влияет на UI/блокировку, не на «истину») |
| `status` | `String(30)` | да | `open` / `confirmed` / `rejected` / `resolved` / `needs_context` |
| `detected_by_run_id` | `Uuid`, nullable | нет | |
| `source_a_ref` | `JSON` | да | денормализованный provenance (doc/span/page/quote hash) для аудита |
| `source_b_ref` | `JSON` | да | денормализованный provenance |
| `metadata_json` | `JSON` | да | версия детектора, правило, prompt/model, raw values, diff |

### 3.3 Типы отношений (`relation_type`)

По ТЗ §6.3:
- `SUPPORTS`
- `CONTRADICTS`
- `PARTIALLY_SUPPORTS`
- `MENTIONS_ONLY`
- `UNRELATED`
- `INSUFFICIENT_CONTEXT`

Практическое правило: в регистр «противоречий» по умолчанию попадают `CONTRADICTS` и `PARTIALLY_SUPPORTS` (как риск). `SUPPORTS/MENTIONS_ONLY/UNRELATED/INSUFFICIENT_CONTEXT` могут храниться как relation-записи только при явном включении режима аудита доказательств; иначе они не раздувают contradiction queue.

### 3.4 Provenance

`source_a_ref` / `source_b_ref` (JSON, обязательны) минимально содержат:

```json
{
  "case_id": "uuid",
  "document_id": "uuid|null",
  "manifest_id": "uuid|null",
  "page_id": "uuid|null",
  "span_id": "uuid|null",
  "page_number": 3,
  "char_start": 120,
  "char_end": 168,
  "quote_hash": "sha256:...",
  "extractor_version": "..."
}
```

Это денормализация для аудита/экспорта; source of truth — FK на `case_facts` / `case_evidence_spans`.

## 4. Связи и инварианты

### 4.1 Карта связей

```text
CaseDocument/Manifest/Page/Span
        -> CaseEvidenceSpan (canonical trace)
                -> CaseFact / CaseAmountItem
                -> PartyPosition (primary_evidence_span_id + links)
                -> Contradiction (evidence_id_a/b)
                -> Dispute (evidence links)

Participant -> PartyPosition

PartyPosition <-> Fact (case_party_position_fact_links)
PartyPosition <-> EvidenceSpan (case_party_position_evidence_links)

Dispute <-> PartyPosition (case_dispute_position_links, обе стороны/стороны участия)
Dispute <-> Fact (case_dispute_fact_links)
Dispute <-> EvidenceSpan (case_dispute_evidence_links)
Dispute <-> Contradiction (case_dispute_contradiction_links)

Contradiction <-> Fact (fact_id_a/b)
Contradiction <-> EvidenceSpan (evidence_id_a/b)
Contradiction <-> PartyPosition (position_id_a/b, optional)
```

### 4.2 Инварианты (жёсткие)

1. **Нет спора без ссылок.** `CaseDispute` валиден только если есть:
   - минимум 2 `case_dispute_position_links` с разными `side`/позициями, ИЛИ
   - 1 позиция + минимум 1 conflicting/contradicting evidence/fact link, ИЛИ
   - минимум 1 `case_dispute_contradiction_links` + минимум 1 evidence/fact link.
   Пустой dispute (только subject_matter) запрещён.
2. **Нет противоречия без двух источников.** Для `CaseContradiction` обязательно заполнены две стороны сравнения:
   - (`fact_id_a` или `evidence_id_a` или `position_id_a`) AND (`fact_id_b` или `evidence_id_b` или `position_id_b`);
   - обе стороны не могут указывать на один и тот же объект;
   - `source_a_ref` и `source_b_ref` обязательны.
3. **Provenance обязателен.** Любая автоматическая `PartyPosition`/`Dispute`/`Contradiction` запись имеет `detection_method`, `source`/`source_basis`, ссылки на span/fact/position или валидируемый source ref.
4. **Одна сторона не даёт «спор».** Две позиции одного `participant_id`/одного `side` без контрпозиции не образуют `disputed`; максимум `insufficient_information`/`requires_human_review`.
5. **Контрпозиция не равна опровержению.** Отсутствие возражения → `not_disputed_by_parties` только как процессный маркер, не как доказанность факта.
6. **LLM не финализирует юридический статус.** Автоматически созданные записи: `review_required=true`; `status` не может быть `resolved_by_court`/`human_verified` без human action.
7. **Версионность.** Пересчёт не затирает историю молча: старые записи помечаются `superseded` в `metadata_json`/status policy или получают новый `detected_by_run_id`; активная проекция для UI выбирается детерминированно (последний подтверждённый/последний run).
8. **Case scope.** Все link-таблицы несут `case_id`; сервис проверяет, что связанные объекты принадлежат одному `case_id`.

### 4.3 Совместимость с текущим кодом

- `EvidencePack.by_category('claims'|'objections'|...)` остаётся адаптером чтения: при включённом trace можно строить позиции/споры из канонических таблиц, а `EvidencePack` получать проекцией.
- `FactRegistry.payload.contradictions` (текущий extraction формат) маппится в `CaseContradiction` adapter-слоем: `kind=amount_conflict` → `relation_type=CONTRADICTS`, `detection_method=rule_amount`, evidence/fact refs заполняются при наличии.
- `case_evidence_trace.reconcile_case_amounts()` уже порождает reconciliation facts (`amount_conflict`/`amount_duplicate`) — это источник для rule-based Contradiction/Dispute кандидатов, но не финальный UI-статус.

## 5. Алгоритм Dispute Analyzer

### 5.1 Входы

Обязательные:
- `case_id`;
- `CaseAnalysisPackage`/эквивалентный snapshot: participants, party positions (или сырьё для их построения), facts, amount items, evidence spans;
- Evidence Registry (`CaseEvidenceSpan` + документы/страницы);
- факт-реестр (`CaseFact`) и amount ledger (`CaseAmountItem`);
- существующие contradictions.

Опциональные:
- Event Registry (когда появится, ТЗ §4);
- procedural graph / протокол (когда появится);
- ответы пользователя/судьи (`gap_answers`, manual review decisions);
- law context (только для маркировки legal dispute, не для вывода по существу).

### 5.2 Шаги

1. **Загрузка и нормализация контекста (детерминированно).**
   - Собрать активные spans/facts/amounts/positions по `case_id`.
   - Отбросить `rejected` spans/facts из авто-квалификации; `review_required` учитывать как неопределённость.
   - Построить индекс по `participant_id`, `party_role`, `fact_type`, `amount_type`, `event_date`, `document_id`.

2. **Построение/обновление PartyPosition (hybrid).**
   - Rule: из EvidencePack categories `claims/objections` и extraction claims/objections формируются кандидатные позиции с привязкой к source document/chunk/span.
   - LLM (опционально): нормализует формулировку и относит к `position_kind`/предмету; не создаёт новые факты/даты/суммы.
   - Детектор дедупликации: одинаковый `participant + kind + normalized_text + source span` → upsert.

3. **Кандидаты спора по позициям (детерминированно + LLM-assist).**
   - Группировка по `subject_matter_key` (нормализованный предмет: сумма/обязательство/событие/документ).
   - Если есть plaintiff/assertion и defendant/denial или несовместимая qualification по одному предмету → кандидат `DISPUTED`/`PARTIALLY_DISPUTED`.
   - Если есть только позиция одной стороны → `NOT_DISPUTED_BY_PARTIES` кандидат (только при наличии source links).
   - Если позиции есть, но предмет не сопоставлен автоматически → `REQUIRES_HUMAN_REVIEW`.

4. **Кандидаты спора по фактам/суммам/датам (детерминированно).**
   - Использовать `CaseFact`/`CaseAmountItem` reconciliation (`amount_conflict`, `amount_duplicate`, component-total mismatch) и rule contradictions.
   - Сумма/дата/статус с несовместимыми значениями от разных источников → `CONFLICTING_EVIDENCE` или `DISPUTED` (в зависимости от наличия явных позиций сторон).
   - Недостающий обязательный атрибут (нет суммы/даты/документа оплаты при споре о платеже) → `INSUFFICIENT_INFORMATION`.

5. **Обогащение противоречиями (детерминированно).**
   - Подтянуть открытые `CaseContradiction` по связанным fact/span/position.
   - Для каждого dispute создать `case_dispute_contradiction_links`.

6. **Классификация типа и статуса (hybrid, с жёсткими ограничениями).**
   - Тип: rule-first (наличие нормы/квалификации → legal; допустимость/достоверность доказательства → evidentiary; сроки/извещение/юрисдикция → procedural; событие/передача/оплата → factual; иначе mixed/needs review).
   - Статус: rule-first; LLM может предложить `summary` и `unresolved_questions`, но не может повысить статус до `resolved_by_court` или снять `review_required`.
   - Любая LLM-классификация при невалидном JSON/низкой уверенности/отсутствии ссылок → `REQUIRES_HUMAN_REVIEW`.

7. **Формирование unresolved questions (rule + шаблоны).**
   - Для каждого dispute минимум один вопрос, если статус не `not_disputed_by_parties`.
   - Вопросы должны ссылаться на предмет и недостающий элемент (документ, дата, полномочие, оригинал, версия нормы).

8. **Материализация и upsert (детерминированно).**
   - Upsert `CaseDispute` по (`case_id`, `dispute_key`).
   - Пересобрать links в транзакции (replace-for-dispute или diff) с проверкой `case_id`.
   - Записать audit metadata (`detected_by_run_id`, `detection_method`, timestamps).

9. **Проекция для legacy/UI (адаптер).**
   - При необходимости сформировать `CaseAnalysis.disputed_facts`/summary view из канонических disputes.
   - `EvidencePack` получает только read-projection (например, gaps/unresolved questions), не становится источником истины.

### 5.3 Выход

`DisputeMap` (ответ сервиса/API):

```text
DisputeMap
  case_id
  generated_at
  package_version/run_id
  disputes[]
    - dispute (canonical fields)
    - plaintiff_positions[]
    - defendant_positions[]
    - supporting_evidence[]
    - contradicting_evidence[]
    - related_facts[]
    - contradictions[]
    - unresolved_questions[]
    - review_required
    - confidence
  coverage
    positions_total/linked
    facts_total/linked
    contradictions_open
  limitations[]
```

Каждый элемент карты должен быть трассируем до `case_party_positions`, `case_facts`, `case_evidence_spans`, `case_contradictions`.

### 5.4 Где допустим LLM, а где только детерминированные правила

| Шаг | LLM | Детерминированные правила |
|---|---|---|
| Нормализация текста позиции/резюме | да (формулировка) | да (обязательная привязка к span/fact) |
| Извлечение кандидатов позиций | да, если есть локальная модель и валидный JSON | да (regex/категории EvidencePack/шаблоны) |
| Сопоставление позиций в предмет спора | ограниченно (предложение subject_matter_key) | да (ключи по сумме/дате/документу/норме/участнику) |
| Статус `NOT_DISPUTED_BY_PARTIES` | нет как единственное основание | да, только по факту отсутствия встречной позиции в материалах |
| Конфликт сумм/дат/статусов | нет | только правила/сравнение значений |
| Семантическое противоречие текстов | да, только как кандидат `review_required` | нет автоподтверждения |
| Финальный legal/procedural вывод | нет | нет (только флаги/вопросы человеку) |
| Установка `resolved_by_court` / verified | нет | нет (только human action) |

## 6. Human review

### 6.1 Что показывать пользователю

Для каждого спора/противоречия UI/экспорт ревью должны показывать:
- предмет спора и тип (`factual/legal/evidentiary/procedural/mixed`);
- статус и явную метку «черновая аналитическая разметка, не вывод суда»;
- позиции сторон рядом: plaintiff/defendant/third party, с цитатой и ссылкой на документ/страницу/span;
- подтверждающие/конфликтующие доказательства (evidence spans) с цитатами;
- связанные факты/суммы/даты и их источник;
- противоречия (`relation_type`, explanation, detection_method, confidence);
- `unresolved_questions`;
- provenance: `detection_method`, run/version, источник (`rule`/`llm_assisted`/`manual`).

### 6.2 Статусы для ревью

Dispute review status:
- `needs_review` (default)
- `accepted` (разметка принята)
- `rejected` (разметка неверна)
- `reclassified` (изменён тип/статус)
- `resolved_by_human` (человек зафиксировал итог по материалам/решению)

Contradiction review status:
- `open`
- `confirmed`
- `rejected`
- `needs_context`
- `resolved`

### 6.3 Как не превращать вероятность в установленный факт

- В UI `confidence` показывать как «уверенность детектора», отдельным полем; не рядом с формулировками «установлено/доказано».
- Формулировки по умолчанию: «сторона утверждает», «в материалах указано», «обнаружено возможное противоречие», «требует проверки».
- Запрещённые автотексты для non-human-verified записей: «суд установил», «доказано», «бесспорно», «факт подтверждён» (кроме прямой цитаты источника с пометкой цитаты).
- `NOT_DISPUTED_BY_PARTIES` отображать только с пояснением: «возражения в загруженных материалах не обнаружены; не является выводом о доказанности».
- `CONFLICTING_EVIDENCE`/`CONTRADICTS` не выбирают «правильную» сторону автоматически; обе стороны показываются равноправно.
- Любая LLM-гипотеза отображается с бейджем `LLM-assisted` и `review_required=true`.
- Экспорт в draft/отчёт: без human review вставляются только нейтральные формулировки и ссылки на источники; спорные выводы блокируются/помечаются `ТРЕБУЕТ ПРОВЕРКИ СПЕЦИАЛИСТОМ`.

## 7. Схема таблиц/полей и индексы

### 7.1 Общие правила схемы

- Все таблицы: `Uuid` PK, `created_at`/`updated_at` `DateTime(timezone=True)` (через `TimestampMixin`-паттерн проекта).
- Статусы/типы/role/relation — `String` + валидация в Pydantic/service; не native Enum.
- JSON только для гибких payload (`metadata_json`, `source_*_ref`, `unresolved_questions`), не JSONB.
- Денежные значения не храним float-ом; если спор о сумме ссылается на amount — FK/ID на `CaseAmountItem`/`CaseFact`, а не копия в `Float`.
- FK на `cases.id` везде с `CASCADE`; на ссылочные сущности — `SET NULL` где запись должна пережить удаление источника для аудита, иначе `CASCADE` для link-таблиц.

### 7.2 Таблицы

1. `case_party_positions` — §1.2
2. `case_party_position_evidence_links` — §1.3
3. `case_party_position_fact_links` — §1.3
4. `case_disputes` — §2.4
5. `case_dispute_position_links` — §2.5
6. `case_dispute_fact_links` — §2.5
7. `case_dispute_evidence_links` — §2.5
8. `case_contradictions` — §3.2
9. `case_dispute_contradiction_links` — §2.5

Опционально (Phase 6/UCR): `case_dispute_events_links` по аналогии с fact links, когда появится `case_events`.

### 7.3 Индексы и уникальности

`case_party_positions`:
- `ix_case_party_positions_case_id` (`case_id`)
- `ix_case_party_positions_case_participant` (`case_id`, `participant_id`)
- `ix_case_party_positions_case_role_kind` (`case_id`, `party_role`, `position_kind`)
- `ix_case_party_positions_case_status` (`case_id`, `status`)
- unique `uq_case_party_positions_case_key` (`case_id`, `dispute_subject_hash_or_key`, `participant_id`, `position_kind`) — хранить ключ в `metadata_json.position_key` или отдельной колонке `position_key String(120)` (предпочтительно колонка).

`case_party_position_evidence_links`:
- unique (`position_id`, `evidence_span_id`, `role`)
- index (`case_id`, `position_id`), index (`case_id`, `evidence_span_id`)

`case_party_position_fact_links`:
- unique (`position_id`, `fact_id`, `role`)
- index (`case_id`, `position_id`), index (`case_id`, `fact_id`)

`case_disputes`:
- unique `uq_case_disputes_case_key` (`case_id`, `dispute_key`)
- index (`case_id`, `status`)
- index (`case_id`, `dispute_type`)
- index (`case_id`, `review_required`)

`case_dispute_position_links`:
- unique (`dispute_id`, `position_id`, `relation`)
- index (`case_id`, `dispute_id`), index (`case_id`, `position_id`)

`case_dispute_fact_links`:
- unique (`dispute_id`, `fact_id`, `relation`)
- index (`case_id`, `dispute_id`), index (`case_id`, `fact_id`)

`case_dispute_evidence_links`:
- unique (`dispute_id`, `evidence_span_id`, `relation`)
- index (`case_id`, `dispute_id`), index (`case_id`, `evidence_span_id`)

`case_contradictions`:
- unique `uq_case_contradictions_case_key` (`case_id`, `contradiction_key`) где `contradiction_key` = детерминированный hash сторон+типа+нормализованных значений
- index (`case_id`, `status`)
- index (`case_id`, `relation_type`)
- index (`case_id`, `review_required`)
- index (`case_id`, `fact_id_a`), index (`case_id`, `fact_id_b`)

`case_dispute_contradiction_links`:
- unique (`dispute_id`, `contradiction_id`, `relation`)
- index (`case_id`, `dispute_id`)

### 7.4 Миграция/совместимость

- Alembic migration с `render_as_batch`-совместимыми операциями (SQLite/Postgres).
- Старые JSON-поля (`CaseAnalysis.disputed_facts`, `FactRegistry.payload.contradictions`) не удаляются на первом шаге; добавляется adapter, который читает канонические таблицы при наличии и fallback-ит на legacy.
- `EvidencePack` не получает новые обязательные поля в storage; только runtime-проекция.

## 8. Тесты (unit/integration) и mini-gold

### 8.1 Unit

- **Модель/валидация схем**: допустимые статусы/типы/relations; reject неизвестных значений; `confidence` в диапазоне 0..1.
- **Инварианты**: нельзя создать dispute без ссылок; нельзя создать contradiction без двух сторон; нельзя связать объекты разных `case_id`.
- **Детерминированный детектор сумм/дат**: конфликт суммы → `CONTRADICTS`, `detection_method=rule_amount`, две evidence/fact ссылки, `review_required=true`.
- **Дедупликация**: одинаковый конфликт даёт один `contradiction_key`/upsert, а не лавину дублей.
- **Проекция legacy**: canonical dispute → legacy `disputed_facts` view; legacy extraction contradiction → canonical contradiction candidate.
- **Формулировки UI/экспорта**: no `суд установил/доказано` для non-human-verified записей.
- **LLM boundary**: невалидный/пустой LLM JSON не создаёт «подтверждённый» спор; создаёт `requires_human_review` или пропускает кандидат с reason.

### 8.2 Integration

- **Case with two-party amount conflict**: загрузка документов → fact extraction/trace → dispute analyzer → в БД есть `CaseFact/CaseAmountItem/CaseEvidenceSpan`, `CaseContradiction`, `CaseDispute`, links; dispute имеет supporting+contradicting evidence.
- **No-source case**: нет spans/facts → analyzer не создаёт подтверждённый dispute; возвращает пустую карту/только limitations.
- **One-sided claim**: только позиция истца → `not_disputed_by_parties` или `insufficient_information` (по правилу), но не `disputed`.
- **Manual review flow**: human подтверждает/отклоняет contradiction/dispute; автоматический пересчёт не перетирает human decision без явной политики supersede.
- **API contract**: endpoint карты споров возвращает IDs, quotes/page refs, unresolved questions, review flags.
- **Cross-DB**: SQLite/Postgres smoke (типы portable, batch migration, FK/unique).

### 8.3 Mini-gold (ручная эталонная разметка)

Небольшой набор из 8–12 дел/фрагментов (анонимизированных, синтетических):

| ID | Сценарий | Ожидание |
|---|---|---|
| G1 | истец требует оплату, ответчик отрицает поставку | `disputed`, `factual`, 2 позиции, evidence с обеих сторон |
| G2 | одинаковый факт оплаты, возражений нет | `not_disputed_by_parties`, no fake contradiction |
| G3 | две суммы долга в разных документах | `CONTRADICTS`/`conflicting_evidence`, rule_amount, 2 sources |
| G4 | спор о применении нормы (неустойка) | `legal` dispute, claim/legal refs unresolved if no norm version |
| G5 | оспаривание подлинности расписки | `evidentiary`, review_required |
| G6 | пропуск срока/неизвещение | `procedural` (когда есть procedural data) |
| G7 | позиция есть, но доказательства не загружены | `insufficient_information`, no auto «доказано» |
| G8 | дублирующий акт/двойное взыскание | duplicate/contradiction candidate, связка с amount reconciliation |

Метрики mini-gold:
- Precision/Recall/F1 по обнаружению disputes.
- Precision/Recall/F1 по contradiction detection.
- False positive rate для `disputed` vs `not_disputed_by_parties`.
- Provenance completeness: % записей с двумя валидными source refs.
- Human-review burden: среднее число disputes/contradictions на кейс.

## 9. Открытые вопросы / риски

1. **Где жить Event Registry.** ТЗ §4 требует Event/EventMention, но в коде их нет; `CaseDispute.related_event_ids` пока нельзя реализовать как FK. Решение: до Phase 3 хранить `related_event_refs` в JSON metadata и добавить link-таблицу после появления событий.
2. **Источник истины для fact-evidence links.** `CaseFact.evidence_span_ids` сейчас часто пустой при dual-write из extraction. Без этого dispute/contradiction будут деградировать до document-level ссылок. Нужен Phase 2 фикс.
3. **Гранулярность PartyPosition.** Риск слишком мелких позиций (по предложению) или слишком крупных (по документу). Нужен стабильный `position_key` и правила дедупликации.
4. **LLM hallucination при нормализации.** Даже при запрете новых фактов LLM может смягчить/усилить формулировку. Митигация: хранить raw quote + normalized text отдельно, diff/validator.
5. **Конфликт производительности и полноты.** Полный pairwise semantic contradiction check дорогой. Митигация: rule-first, candidate blocking по subject_matter/party/date/amount, LLM только по top-N кандидатов.
6. **Статус `NOT_DISPUTED_BY_PARTIES`.** Его легко ошибочно трактовать как подтверждение. Нужен жёсткий UI-текст и тесты на формулировки.
7. **Human override vs rerun.** Пересчёт может пересоздать dispute после ручной правки. Нужна политика `manual_lock`/`superseded_by_run`.
8. **Совместимость со старым EvidencePack.** Адаптер может потерять provenance при проекции в плоский текст. Поэтому EvidencePack используется только как read-model, не write-model.
9. **Мультиюрисдикция/процессуальные различия.** Типы споров и procedural markers зависят от civil/arbitration контекста; правила должны быть конфигурируемыми.
10. **Отсутствие Claim Registry (ТЗ §16).** Dispute/Contradiction покрывают аналитический слой, но не дают полной цепочки DraftClaim -> support. Это отдельный P0-gap для Phase 7/11.

## Итоговое резюме

- Каноника: `CaseEvidenceSpan` + `CaseFact` + `CaseAmountItem` + новые `PartyPosition`/`Dispute`/`Contradiction` таблицы; `EvidencePack` — только адаптер проекции.
- `PartyPosition` хранит утверждение стороны с ролью, типом, статусом, confidence и обязательной привязкой к evidence/fact/document.
- `Dispute` агрегирует минимум две стороны/конфликтующие источники, имеет тип (factual/legal/evidentiary/procedural/mixed) и безопасные статусы; автоматический `resolved_by_court` запрещён.
- `Contradiction` фиксирует отношение по ТЗ §6 (`fact_id_a/b`, `evidence_id_a/b`, `relation_type`, `detection_method`, `confidence`, `review_required`, provenance) и не «решает» истину.
- Dispute Analyzer работает rule-first: детерминированно для сумм/дат/ссылок/наличия контрпозиции; LLM допустим только для нормализации формулировок и семантических кандидатов с `review_required=true`.
- Human review показывает обе стороны, источники, цитаты, вопросы и provenance; вероятность/LLM confidence не отображается как доказанность, а отсутствие спора не трактуется как установленный факт.
