# CKB Legal / Norm Interface (design)

Дата: 2026-12-06  
Статус: design-only (без кода, без миграций, без включения runtime)  
Основание: `docs/architecture/CASE_KNOWLEDGE_WIKI_ARCHITECTURE.md` §5.2, `docs/architecture/CASE_KNOWLEDGE_DATA_CONTRACT.md` §6/§8/§13, `docs/audit/CKB_LEGAL_CORPUS_SEPARATION.md`, код `backend/app/services/legal_corpus.py`, `backend/app/services/legal_sources.py`, `backend/app/rag/laws.py`, `backend/app/verification/legal_refs.py`, `backend/app/verification/legal_audit.py`, `backend/app/services/court_practice.py`.

Маркировка: **CONFIRMED** — подтверждено кодом/доками; **HYPOTHESIS** — проектное решение, не реализовано; **UNKNOWN** — нельзя подтвердить без owner decision / доп. данных.

## 1. Цель и граница

**CONFIRMED (baseline):** legal corpus уже отделён от case-data на уровне моделей/сервисов: `legal_acts/legal_provisions/legal_editions/legal_source_snapshots` не имеют `case_id` и case-FK (`backend/app/models/entities.py`), а case-факты/события/trace живут в case-таблицах. RAG/verification работают через legal adapters + resolver; court practice — отдельный локальный secondary dataset (`secondary_dataset`, `not verified law`).

**HYPOTHESIS (цель CKB):** CKB хранит и показывает только *ссылки/проекции* на нормы и практику. Канонический текст нормы, её редакции, snapshot/provenance и verdict разрешения редакции остаются в legal corpus. Case Wiki не становится копией закона и не становится источником юридической истины.

Это интерфейсный контракт для будущих фаз BUILD_ONLY/SHADOW/MANUAL_PREVIEW. Он не даёт права включать ACTIVE, не меняет production draft path и не ослабляет §5.2.

## 2. Жёсткие инварианты (обязательные)

1. **Case scope / deny-by-default (§5.2, CONFIRMED требование):** любой CKB endpoint/CLI/service/query/materializer принимает `case_id` и проверяет доступ до чтения/записи. Все DB queries в CKB-path фильтруются по `case_id`; link tables проверяют same-case invariant.
2. **Read-only query path (§5.2):** query service читает только published snapshot + read-only DB transaction. Materializer/publisher пишет только в `data/ckb/<case_id>/.staging` и атомарно публикует snapshot; consumer не имеет write path.
3. **No external fetch (CONFIRMED ограничение проекта + legal corpus):** runtime не ходит во внешние правовые API/сети. `LocalLegalAdapter`/snapshot readers работают только с локальными DB/file artefacts; отсутствие локального источника = fail-closed limitation/missing, не web lookup.
4. **No copying norm text into Case Wiki (HYPOTHESIS, обязательный для CKB):** в Wiki/CKB DB не сохраняется полный текст нормы как каноническое поле case-знания. Допустим только ephemeral excerpt/view, полученный по reference из legal corpus в момент рендера/ответа, с provenance.
5. **No mixing layers (CONFIRMED принцип):** факт дела, позиция стороны, вывод суда, модельная гипотеза, ссылка на норму и ссылка на практику — разные типы объектов/ролей. Один объект не может одновременно быть «фактом» и «нормой» или «применённой нормой» без явного link.
6. **Fail-closed на provenance/edition (CONFIRMED в resolver):** `edition_unverified`, `date_unresolved`, `missing`, `source_conflict`, metadata-only/no-full-text, secondary dataset не повышаются до `resolved/verified`. CKB отображает статус как есть.
7. **No PII/secrets in logs (§5.2):** audit logs — только IDs/status/counts/hashes/timestamps/correlation IDs.
8. **No auto-truth / no auto-merge (D-002/D-003/D-006/D-007):** legal reference не делает факт доказанным, не подтверждает применимость нормы, не разрешает конфликт и не мержит сущности вероятностно.

## 3. Канонические слои и разделение

| Слой | Канонический источник | Что хранит | Что НЕ хранит |
|---|---|---|---|
| Case facts / evidence / events | Case DB (CKB case tables + existing case evidence/trace) | Факты, события, evidence spans, provenance документа дела | Тексты норм, editorial metadata норм, вывод о применимости |
| Party positions / claims | Case DB (CKB assertions/positions) | Утверждения стороны/участника, requested relief, ссылки на evidence и legal refs | «Истина дела», автоматическое подтверждение |
| Court findings / procedural outcomes | Case DB (CKB assertions/events) | То, что зафиксировано в акте/протоколе/решении суда, со source span | Подмену первички, внешние нормы как факт дела |
| Model inference | Case DB (CKB hypotheses/gap candidates) | Гипотезы, candidate links, gaps, confidence/status | Авто-применённая норма, авто-истина, auto-merge |
| Legal norm corpus | Legal DB/snapshot (`legal_acts/provisions/editions/snapshots`) | Текст нормы, редакция, effective dates, source status, hashes, limitations | `case_id`, case facts, позиции сторон |
| Court practice corpus | Local practice dataset (`court_practice.py`) | Практика/пассажи, secondary metadata, score/passage | Нормы как verified law, case facts |

**CONFIRMED gap:** текущий `EvidencePack.law_context` — `list[str]` (`backend/app/agents/evidence_pack.py`), а `rag/laws.format_law_context()` формирует плоские строки с provenance tag. Это недостаточно для CKB reference contract; CKB должен вводить typed reference DTO/таблицу ссылок, не перегружая case fact полями закона.

## 4. Typed reference interface (нормы)

### 4.1 LegalNormReference (HYPOTHESIS DTO)

Минимальный объект, который CKB может хранить в case-scope:

| Поле | Тип | Обяз. | Назначение |
|---|---:|:---:|---|
| `legal_reference_id` | UUID | yes | ID case-scoped ссылки (не ID нормы). |
| `case_id` | UUID | yes | Scope/isolation. |
| `reference_kind` | enum | yes | `legal_norm` (для практики — отдельный DTO, §4.3). |
| `citation_raw` | string | yes | Как ссылка встречена в источнике/вводе. |
| `citation_normalized` | string | no | Нормализованная форма для дедупа/поиска. |
| `act_id` | UUID/null | no | FK/reference на `legal_acts.id`, если resolved локально. |
| `act_external_id` | string/null | no | Стабильный внешний/корпусный ID акта (например `nk_rf`). |
| `provision_id` | UUID/null | no | FK/reference на `legal_provisions.id`. |
| `provision_external_id` | string/null | no | Стабильный ID пункта (`edition`/provision key). |
| `edition_id` | UUID/string/null | no | Выбранная редакция (DB id или corpus edition_id). |
| `snapshot_id` | string/null | no | Snapshot, из которого получена ссылка/эксцерпт. |
| `manifest_hash` | string/null | no | Provenance snapshot. |
| `record_hash` | string/null | no | Provenance конкретной записи редакции. |
| `source_artifact_sha256` | string/null | no | Provenance исходного артефакта. |
| `code` | string/null | no | Короткий код (`НК РФ`, `ГПК РФ` и т.п.). |
| `act_title` | string/null | no | Человеко-читаемое название акта. |
| `article` | string/null | no | Статья/пункт структуры. |
| `part` | string/null | no | Часть. |
| `point` | string/null | no | Пункт. |
| `paragraph` | string/null | no | Абзац/подпункт, если применимо. |
| `jurisdiction` | string/null | no | Юрисдикция источника права (сейчас фактически RU в моделях). |
| `territory` | string/null | no | Территория действия нормы/акта, если известна из источника. |
| `as_of_date` | date/null | no | Дата, на которую запрашивалось применение/редакция. |
| `effective_from` | date/null | no | Начало действия редакции (из legal corpus). |
| `effective_to` | date/null | no | Конец действия редакции (из legal corpus). |
| `source_status` | enum/string | yes | `official|official_consolidated|secondary_dataset|derived|unverified|...` (as-is из corpus). |
| `consolidation_status` | enum/string/null | no | Как в corpus/resolver. |
| `history_available` | bool/null | no | Есть ли подтверждённая история редакций. |
| `resolution_status` | enum | yes | `resolved|edition_unverified|date_unresolved|missing|source_conflict|metadata_only|not_requested`. |
| `source_name` | string/null | no | Имя источника/реестра. |
| `source_url` | string/null | no | Локально зарегистрированный URL/идентификатор источника метаданных; не для runtime fetch. |
| `retrieved_at` | datetime/null | no | Когда snapshot/запись получена во внешний локальный корпус. |
| `limitations` | JSON array | yes | Машиночитаемые ограничения (`metadata_only_no_full_text`, `history_unverified`, `as_of_selection_indicative_portal_label_date` и т.д.). |
| `excerpt_ref` | JSON/null | no | Только указатель на excerpt (см. 4.2), не канонический текст. |
| `created_from` | enum | yes | `party_citation|court_citation|ckb_candidate|user_attach|verification` (роль происхождения ссылки). |
| `review_status` | enum | yes | `candidate|accepted|rejected|superseded` (D-010: без авто-promotion). |

**Правило territory/jurisdiction:** `jurisdiction`/`territory` копируются как *атрибуты ссылки на источник*, только если они пришли из legal corpus/registry metadata. CKB не угадывает территорию по названию суда/дела. Если поле неизвестно — `null` + limitation/UNKNOWN, не default «вся РФ» для подзаконных/региональных актов.

### 4.2 NormExcerptView (ephemeral, не canonical storage)

**HYPOTHESIS:** при необходимости показать текст нормы CKB получает view через legal resolver/adapter:

```text
NormExcerptView = {
  legal_reference_id,
  act_external_id/provision_external_id/edition_id/snapshot_id,
  excerpt_text,              // только запрошенный фрагмент
  excerpt_kind,              // article|part|point|paragraph|window
  anchor,                    // article/part/point/paragraph offsets
  source_status,
  consolidation_status,
  effective_from/effective_to,
  as_of_date,
  resolution_status,
  limitations,
  provenance                  // record_hash/manifest_hash/source_artifact_sha256/source_name
}
```

Ограничения:
- excerpt не сохраняется в `ckb_assertions.text`, `ckb_wiki_pages`, `ckb_events` как источник истины;
- допустим временный кэш рендера по `snapshot_id+record_hash+anchor`, но не case-wiki content;
- если full text отсутствует (`metadata_only_no_full_text`) — возвращается только metadata + limitation, без генерации текста.

### 4.3 CourtPracticeReference (отдельный DTO)

**CONFIRMED baseline:** court practice — secondary dataset, не verified law, без act/provision/edition linkage.

**HYPOTHESIS DTO:**

| Поле | Тип | Обяз. | Примечание |
|---|---:|:---:|---|
| `practice_reference_id` | UUID | yes | Case-scoped ID. |
| `case_id` | UUID | yes | Scope. |
| `reference_kind` | enum | yes | `court_practice`. |
| `doc_id` | string | yes | ID документа практики. |
| `doc_type` | string/null | no | Тип документа. |
| `title` | string/null | no | Заголовок. |
| `source_name` | string | yes | Локальный источник/датасет. |
| `source_status` | string | yes | Всегда non-official secondary (`secondary_dataset`) до owner decision. |
| `score` | number/null | no | Retrieval score, не юридическая значимость. |
| `passage_anchor` | JSON/string | yes | Hash/offset/span внутри локального документа. |
| `passage_text` | string/null | no | Только excerpt/view; не копировать в Wiki как «норма/факт». |
| `limitations` | JSON array | yes | Должен включать `not_verified_law`, `context_only`. |
| `review_status` | enum | yes | `candidate|accepted|rejected|superseded`. |

Запрещено маппить practice reference в `LegalNormReference` без явного нормализованного источника нормы.

## 5. Как CKB assertions ссылаются на нормы/практику

### 5.1 Модель привязки (HYPOTHESIS)

Не встраивать норму в assertion. Использовать link-объекты:

```text
Assertion/Position/Event/Finding
  --(evidence_link)--> CaseEvidenceSpan / Fact / EventMention
  --(legal_link)-----> LegalNormReference
  --(practice_link)--> CourtPracticeReference
```

Предлагаемый link payload:

| Поле | Тип | Обяз. | Назначение |
|---|---:|:---:|---|
| `link_id` | UUID | yes | ID связи. |
| `case_id` | UUID | yes | Scope. |
| `from_type` | enum | yes | `assertion|event|finding|issue|gap|draft_candidate`. |
| `from_id` | UUID | yes | ID объекта CKB. |
| `to_type` | enum | yes | `legal_norm_ref|court_practice_ref`. |
| `to_id` | UUID | yes | ID reference. |
| `relation` | enum | yes | См. 5.2. |
| `support_status` | enum | yes | `candidate|supports|contradicts|context_only|not_applicable|undetermined`. |
| `confidence` | number/null | no | Только для model candidate; не истина. |
| ` asserted_by` | enum | yes | `party|court|system|human_reviewer|imported_source`. |
| `provenance_anchor_ids` | JSON array | no | Какие case evidence spans обосновывают саму связь. |
| `limitations` | JSON array | no | Напр. `edition_unverified`, `metadata_only_no_full_text`. |
| `created_at/recorded_at` | datetime | yes | Audit. |

### 5.2 Relation vocabulary (HYPOTHESIS, owner-confirmed later)

Без owner decision допускается только безопасный минимальный набор:
- `cites` — объект прямо цитирует норму/практику.
- `mentions` — упоминание без утверждения применимости.
- `context_only` — использовано как фон (особенно practice).
- `candidate_relevance` — модельная гипотеза релевантности.

Требуют owner decision перед использованием в UI/выводах: `applies`, `violates`, `complies_with`, `bars_claim`, `supports_element`, `rebuts_element` (см. раздел 9).

### 5.3 Правило «без копирования в Case Wiki»

- Wiki-страница нормы/ссылки хранит: citation, статус разрешения, effective dates, jurisdiction/territory (если известны), source/provenance IDs, limitations, связанные case assertions.
- Wiki-страница **не хранит** полный текст статьи как canonical markdown body.
- Если нужен текст для человека: UI/CLI запрашивает `NormExcerptView` у legal resolver по `reference_id`/IDs в query-time; в ответе отображается excerpt + предупреждение/limitations.
- Любой markdown export с excerpt помечается derived view и не используется как source of truth.

## 6. Разделение facts / positions / court findings / model inference

**HYPOTHESIS (маппинг на CKB контракт):**

| Тип | Где живёт | Может ссылаться на норму? | Может утверждать «норма применима»? |
|---|---|---|---|
| `fact` | `ckb_assertions.assertion_type=fact` / case fact tables | Да, как `cites/context_only` | Нет |
| `party_position` / `claim` / `defense` | `assertion_type`/role = party position | Да (`cites`, `candidate_relevance`) | Только как позиция стороны, не как verified conclusion |
| `court_finding` | `assertion_type`/event outcome со ссылкой на судебный акт | Да (`cites`) | Может фиксировать, что суд применил/указал норму, но только как court-recorded statement с provenance |
| `model_inference` | gap/hypothesis/candidate link | Да (`candidate_relevance`) | Нет до human review / owner policy |
| `procedural_event` | `ckb_events` | Обычно нет; при наличии — только citation link | Нет |

Обязательные поля различения для assertion-like объектов (расширение контракта, HYPOTHESIS):
- `actor_role`: `party_plaintiff|party_defendant|court|third_party|system|reviewer|unknown`;
- `epistemic_status`: `asserted|denied|admitted|found_by_court|model_hypothesis|unknown`;
- `truth_status`: existing contract (`CONFIRMED|CONTRADICTED|UNDETERMINED|PARTIALLY_CONFIRMED`), но для model_hypothesis default `UNDETERMINED` и не повышается автоматически.

## 7. Query-time law context (без внешнего fetch)

### 7.1 Поток

1. CKB query получает `case_id` + вопрос/фильтр.
2. Access check (D-011 / §5.2) до любой выборки.
3. CKB читает case snapshot/DB и выбирает релевантные assertions/events/gaps + их `legal_reference_ids`.
4. Для выбранных reference IDs вызывается local legal resolver/adapter:
   - `DbLocalSnapshotAdapter`/`LocalLegalAdapter` для metadata/full text из локального snapshot/DB;
   - `EditionResolver` для verdict по `as_of_date`;
   - никакого network/fetch.
5. Resolver возвращает `NormExcerptView`/metadata + limitations.
6. Ответ CKB собирает context блоками:
   - `case_context` (facts/positions/findings/events) — из Case Wiki/DB;
   - `legal_context` — только references + excerpts/views + provenance + resolution status;
   - `practice_context` — только secondary references/excerpts + `not_verified_law`.
7. Если reference missing/unverified/conflict/metadata-only — контекст всё равно возвращается с fail-closed статусом и limitations; silent drop запрещён.

### 7.2 Интерфейс разрешения (HYPOTHESIS)

Предпочтительный internal interface:

```text
resolve_legal_reference(
  *,
  case_id,
  reference: LegalNormReference | citation+as_of,
  need_excerpt: bool,
  excerpt_anchor: {...} | None,
) -> ResolvedLegalReference
```

`ResolvedLegalReference` содержит: исходную reference, resolver verdict, выбранную edition/provision metadata, excerpt view (optional), provenance, limitations, `query_mode=local_only`.

Реализационная заметка (CONFIRMED gap): текущий `LegalSourceAdapter` async, но DB adapter внутри sync/SQLite (`backend/app/services/legal_sources.py`); CKB integration должен использовать согласованный runtime boundary (async wrapper или async DB-session adapter) без прямого SQL в агенте.

## 8. No external fetch / no mixing — проверяемые правила

- [ ] Нет HTTP/SDK вызовов к правовым источникам в CKB path.
- [ ] `source_url` хранится как provenance metadata, не как fetch target.
- [ ] Любой unresolved/missing snapshot заканчивается `missing`/limitation, не поиском в сети.
- [ ] `court_practice` результаты не проходят через `legal_norm` schema.
- [ ] `legal_norm` объекты не содержат `case_id` в canonical corpus tables.
- [ ] Case assertion не содержит canonical `norm_text`/`edition_payload`; только `legal_reference_id`.
- [ ] `secondary_dataset`/`metadata_only_no_full_text`/`history_unverified` видны в API/UI/export.
- [ ] `practice_context` и `law_context` разделены по полям/типам, не одним `list[str]` без kind.
- [ ] Model candidate link не меняет `truth_status`/`support_status` на verified без human review.

## 9. Что нельзя делать без owner decision

| Тема | Почему нельзя сейчас | Owner decision |
|---|---|---|
| Territory taxonomy / нормализация территории | В моделях есть `jurisdiction=RU`, но нет поля/справочника `territory`; угадывание опасно для региональных актов. | D-NEW-TERRITORY: формат territory (ISO/ОКАТО/свободный ref) и источник истины. |
| Утверждения «норма применима / нарушена / исключает требование» | Это юридический вывод; текущие проверки fail-closed и не доказывают применимость. | D-006/D-007 + отдельная policy по relation semantics. |
| Авто-merge дублей норм/ссылок сверх exact-key | D-003/D-005 запрещают вероятностный merge. | D-005. |
| Повышение `candidate` до `accepted` автоматически | D-010. | D-010. |
| Показ пользователю «чего не хватает» как обязательного вывода | D-009. | D-009. |
| Любой внешний fetch/обогащение из интернета | Нарушает LOCAL ONLY и provenance boundary. | D-015/N/A — запрещено. |
| Использование court practice как verified law | Corpus помечен secondary/not verified law. | Отдельное owner decision по статусу источников практики. |
| Production wiring CKB в draft/orchestrator | §5.2/§6 architecture: ACTIVE запрещён, SHADOW/MANUAL_PREVIEW gated. | D-013/D-014/phase gates. |
| Shared/LAN exposure без auth/case isolation hardening | §5.2: BLOCKED. | D-011/D-014. |
| Единый parser/resolver вместо двух стеков (`legal_refs` и `legal_audit`) | Сейчас два поведения подтверждены; выбор канона влияет на verification. | Owner decision на migration strategy (не менять молча). |

## 10. Тесты (минимальный контракт)

### Unit
- DTO/schema: `LegalNormReference` отклоняет запись без `case_id`, `reference_kind`, `resolution_status`, `source_status`.
- No-copy guard: serializer Wiki/CKB page не принимает `norm_full_text` как canonical field; только reference/excerpt_ref.
- Territory/jurisdiction: неизвестная territory не подставляется по умолчанию; поле остаётся `null`.
- Resolution mapping: `EditionResolver` статусы маппятся 1:1 в reference (`resolved/edition_unverified/date_unresolved/missing/source_conflict`).
- Metadata-only: `metadata_only_no_full_text` => `excerpt_text` отсутствует, reference остаётся валидной.
- Practice separation: `court_practice` reference не проходит валидацию как `legal_norm` (нет act/provision/edition IDs, обязательны `not_verified_law/context_only`).

### Integration
- Query-time local resolution: при наличии локального snapshot возвращается excerpt/metadata без network calls (network mocked to fail if touched).
- Missing snapshot: reference резолвится как `missing` + limitation, CKB query отвечает fail-closed, без внешнего fetch.
- Case isolation: reference/link с чужим `case_id` не читается/не линкуется.
- Mixed context formatting: ответ содержит раздельные блоки `case_context`, `legal_context`, `practice_context`; строки не смешиваются в один untyped list.
- Legal audit/provenance: verdict `source_conflict/edition_unverified/date_unresolved` доходит до CKB reference и не превращается в `resolved`.

### Regression / negative
- Нельзя сохранить practice passage в `legal_provisions`/legal norm reference.
- Нельзя создать link `applies` без owner-enabled policy (если relation не разрешён).
- Нельзя повысить `model_inference` до `court_finding` или `fact`.
- Нельзя логировать текст документа/PII при разрешении reference (только IDs/hashes/status).

## 11. Риски

| Риск | Почему важен | Митигация |
|---|---|---|
| Скрытое копирование норм в Wiki | Wiki перестанет быть derived view и разъедется с corpus | Хранить только reference + excerpt_ref; рендер excerpt на query-time. |
| Ложная «применимость» | Юридически опасно (нарушение product/legal invariants) | Fail-closed verdicts, relation `candidate_relevance` по умолчанию, human review. |
| Смешение practice и norm | Практика будет выглядеть как verified law | Отдельный DTO/type, обязательные limitations `not_verified_law/context_only`. |
| Дрейф парсеров | `legal_refs` и `legal_audit` уже расходятся по покрытию | Зафиксировать один canonical parser/resolver за owner decision; до этого golden tests на расхождения. |
| Async/sync boundary | DB adapter sync/SQLite, часть API async | Явный adapter boundary в CKB service; не делать прямых SQL вызовов из route/agent. |
| Territory hallucination | Неправильная территориальная применимость | `territory=null` until known; no inference. |
| Metadata-only source mistaken as full law | Текст отсутствует, но ссылка выглядит «настоящей» | `metadata_only_no_full_text` limitation + запрет excerpt generation. |

## 12. UNKNOWN / блокеры подтверждения

- **UNKNOWN:** финальная owner-схема territory (поле, справочник, обязательность) и правило для федеральных/региональных актов.
- **UNKNOWN:** owner policy для relation semantics (`applies/violates/...`) и допустимых UI-формулировок.
- **UNKNOWN:** canonical parser/resolver (оставить `legal_audit`, унифицировать с `legal_refs`, или новый единый слой) — код сейчас расходится.
- **UNKNOWN:** как CKB будет получать `as_of_date` по умолчанию (дата события, дата документа, дата запроса) при отсутствии явного ввода.
- **UNKNOWN:** нужен ли persisted excerpt cache (и допустим ли он по storage policy) или только in-memory/query-time view.
- **UNKNOWN:** формат стабильных external IDs для актов/практики при переносе между SQLite/Postgres и разными локальными snapshot-ами.
- **UNKNOWN:** policy показа court practice в MANUAL_PREVIEW (только context или разрешённые сценарии цитирования).

## 13. Краткий итог (interface)

- **Interface:** `LegalNormReference` (typed, case-scoped, provenance-rich, no full text) + `CourtPracticeReference` (secondary, context-only) + case-scoped links от assertions/events/findings к references.
- **Reuse:** `LegalSourceAdapter` + `EditionResolver` + local snapshots как read-only source of truth; CKB не копирует corpus.
- **Boundary:** case facts/positions/court findings/model inference остаются в case layer; norms/practice остаются во внешних локальных слоях и подключаются только query-time reference resolution.
- **Gate:** без owner decisions нельзя вводить territory inference, applicability conclusions, auto-merge/promotion, external fetch, production wiring. 
