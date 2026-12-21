# Phase 1 Reconciliation — согласование design-документов

Статус: согласовано после D1–D5 (ERD + миграционный план получены).
Цель: зафиксировать единые имена, статусы и источники истины, чтобы Phase 2 не
породила три разных схемы Evidence/Fact/Dispute.

## 1. Канонические решения

| Вопрос | Решение | Обоснование |
|---|---|---|
| Канонический EvidenceFragment | `CaseEvidenceSpan` (`case_evidence_spans`) | Уже есть quote/offsets/status/confidence и ссылки на document/manifest/span |
| `DocumentSpan` | технический extraction-span, не доменный EvidenceFragment | D1: разделение low-level extraction и доменного доказательства |
| `CaseDocument` | projection/удобная ссылка; identity/version — `DocumentManifest` | Устраняет двойную модель Document |
| Факты | `CaseFact` (`case_facts`) + расширение аддитивными полями | Не ломать dual-write и текущий extraction |
| Суммы | `CaseAmountItem` (`case_amount_items`) | Уже minor units + evidence_span_ids |
| Fact↔Evidence | канонически `case_fact_evidence_links`; `CaseFact.evidence_span_ids` — compatibility/mirror | D2/D3 требуют reverse lookup и FK; D1 допускал JSON как MVP, но для Phase 5+ нужен link-table |
| Fact↔Amount | `case_fact_amount_links` (Phase 2, опционально) | Не перегружать JSON; суммы должны быть трассируемы |
| Fact↔Event | `case_fact_event_links` | Событие и факт — разные сущности |
| Event | `case_events`, `case_event_mentions`, `event_type_profiles`, `case_event_identity_decisions`, `case_event_merge_log` | D2 |
| PartyPosition | `case_party_positions` + link-таблицы к evidence/facts | D3 |
| Dispute | `case_disputes` + link-таблицы к positions/facts/evidence/contradictions | D3 |
| Contradiction | `case_contradictions` | D3 |
| Claim Registry | `case_claims` (доменная модель `DraftClaim`; FK на case/draft/version/package) | D4/D5; единая таблица для draft/analysis claims |
| UCR package | `case_analysis_packages` (JSON payload + version/hash/status) | D4 |
| Legacy | `EvidencePack`, `EvidenceItem`, `CaseAnalysis`, `FactRegistry` — адаптеры/проекции | Не удалять до Phase 11 |

## 2. Единые имена и владельцы

### Evidence
- `case_documents` — текущая таблица, projection.
- `document_manifests`, `document_pages`, `document_spans` — ingestion/trace.
- `case_evidence_spans` — канонический EvidenceFragment.
- `case_fact_evidence_links` — связь факта и evidence.
- `case_fact_amount_links` — связь факта и суммы.

### Event
- `case_events` — каноническое событие.
- `case_event_mentions` — упоминание в источнике.
- `event_type_profiles` — версионируемые правила identity.
- `case_event_identity_decisions` — audit/explainability.
- `case_event_merge_log` — обратимый merge/split.

### Dispute
- `case_party_positions`
- `case_party_position_evidence_links`
- `case_party_position_fact_links`
- `case_disputes`
- `case_dispute_position_links`
- `case_dispute_fact_links`
- `case_dispute_evidence_links`
- `case_dispute_contradiction_links`
- `case_contradictions`

### UCR/Claims
- `case_analysis_packages`
- `case_claims` (доменная модель `DraftClaim`)
- `case_claim_facts`, `case_claim_evidence`, `case_claim_legal_refs` (claim → fact/evidence/legal source)

## 3. Статусы: единый подход

- Новые доменные статусы — строки в `String(30/40)`, не native Enum.
- Для новых сущностей использовать UPPER_SNAKE (как в ТЗ): `EXTRACTED`,
  `SOURCE_VERIFIED`, `HUMAN_VERIFIED`, `REJECTED`, `REVIEW_REQUIRED`,
  `SOURCE_UNAVAILABLE`, `NOT_DISPUTED_BY_PARTIES`, `DISPUTED`, `CONFLICTING_EVIDENCE`,
  `SUPPORTED`, `UNSUPPORTED`, `CONTRADICTED`, `UNVERIFIABLE`.
- Существующие legacy-колонки (`CaseFact.status`, `CaseEvidenceSpan.status`) не
  переписывать в Phase 2; ввести `verification_status`/mapping и постепенно
  нормализовать. В API/JSON отдавать канонический статус.
- `resolved_by_court` и `human_verified` не выставляются автоматически.

## 4. ID и provenance

- Все ID — `Uuid`.
- Derived ID — UUIDv5 от (`case_id`, kind, canonical source ids), детерминированно.
- Каждая новая сущность имеет `case_id` и либо FK на источник, либо link-таблицу.
- `source_text[char_start:char_end] == quote` — обязательный инвариант для
  EvidenceFragment; без него статус не выше `REVIEW_REQUIRED`.
- `source_version`/`text_hash` обязательны для evidence, иначе `SOURCE_UNAVAILABLE`.
- Запрещено создавать факт/событие/спор/противоречие без источника; исключение —
  явный `REVIEW_REQUIRED`/`UNVERIFIABLE` с причиной.

## 5. Разрешённые противоречия D1–D4

1. **D1: link-table опциональна; D2/D3: link-table обязательна.**
   Решение: link-table `case_fact_evidence_links` — канон; JSON
   `evidence_span_ids` остаётся для совместимости и быстрого чтения, но не
   единственный источник истины.
2. **D4: `draft_claims` или `case_claims`; D5: `case_claims`.**
   Решение: `case_claims`; `DraftClaim` остаётся доменным именем модели. Таблица
   хранит и draft-claims (через `draft_id`/`draft_version`), и analysis-claims (через `package_id`).
3. **D2: `case_event_merge_log` vs `case_event_identity_decisions`.**
   Оба нужны: decisions — журнал сравнений/скоринга, merge_log — обратимая
   история merge/split.
4. **Статусы fact: `status` vs `verification_status`.**
   `status` — legacy; `verification_status` — канонический. Dual-write
   синхронизирует оба до Phase 11.
5. **D1: `CaseDocument` projection vs `DocumentManifest` identity.**
   Manifest — identity/version/hash; CaseDocument — ссылка для UI/legacy.
   `case_documents.id` не использовать как document identity в provenance.

## 6. Решения по D5 и оставшиеся вопросы

Закрыто D5:
- Порядок: Phase 1A — schema baseline/drift reconciliation; Phase 1B — новые
  additive-таблицы; Phase 2 — provenance hardening/backfill.
- P0: в Alembic нет ревизий для уже существующих trace/legal ORM-таблиц
  (`document_manifests/pages/spans`, `case_evidence_spans`, `case_facts`,
  `case_amount_items`, `legal_*`). Сначала нужен baseline, иначе `create_all` и
  Alembic разойдутся.
- `case_fact_evidence_links` и `case_amount_evidence_links` — M2.001, первый шаг
  Phase 2; без них Dispute/Contradiction не использовать.
- `case_claims` + `case_claim_facts/evidence/legal_refs`; payload CAP —
  `case_analysis_packages` (JSON + version/hash/status).
- Переносимые типы, batch для SQLite, идемпотентный backfill, feature flags off.

Осталось проверить при реализации:
- Фактический `alembic current`/`inspect()` на dev SQLite и runtime Postgres.
- Индексы/уникальности link-таблиц и `case_events.identity_key`.
- Backfill `evidence_span_ids` из legacy `FactRegistry`/`EvidenceItem`.
- Тесты upgrade/downgrade на SQLite и Postgres.

## 7. Порядок реализации Phase 2+

1. Evidence link contract: `case_fact_evidence_links` + resolver quote→span.
2. Fact extension: `verification_status`, event/position links.
3. Event models + identity rules.
4. Dispute/Contradiction models + rule-first analyzer.
5. UCR/CAP builder + `case_claims`.
6. Shadow mode.
7. Benchmark/ablation.
8. Controlled integration.

## 8. Gate Phase 1

- [x] D1–D5 согласованы по именам/статусам.
- [x] Нет трёх разных link-схем для fact-evidence.
- [x] Каждая новая сущность имеет `case_id` + provenance.
- [x] Миграционный план обратим и использует portable types.
- [x] Phase 2 не меняет основной draft pipeline.
