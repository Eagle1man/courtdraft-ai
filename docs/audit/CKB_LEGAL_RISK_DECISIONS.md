# CKB Legal / Risk Decision Register (read-only)

Дата: 2026-06-12  
Статус: decision register (не фактологический аудит, не юридическая консультация)  
Область: семантика фактов/событий/позиций/противоречий, пороги идентичности, confidence/review/abstention.

## Границы и метод

- Изменений кода/схемы/зависимостей нет. Этот документ — только решения, требующие владельца.
- Фактологический baseline не дублируется: см. `docs/audit/CKB_FACT_EVENT_CONFLICT_AUDIT.md`, `docs/audit/CKB_PROVENANCE_AUDIT.md`, `docs/audit/SOURCE_INTEGRITY_AUDIT.md`.
- Факты помечены как `CONFIRMED` (код/модель/документ в репозитории) / `HYPOTHESIS` (разумный риск, но нет подтверждённого инцидента) / `UNKNOWN` (нельзя подтвердить без владельца/данных/запуска).
- Ссылки вида `path:line` указывают на текущие якоря в коде.
- PII не включается.

## Изученные файлы (основные)

- `backend/app/services/event_identity.py:17-520` — нормализация/ключ/скоринг/решение identity.
- `backend/app/services/event_builder.py:1-280` — детерминированный builder mention из фактов/спанов.
- `backend/app/services/event_registry.py:10-780` — регистрация mention, anchors, AUTO_MERGE/REVIEW/NO_MERGE, merge/split.
- `backend/app/services/dispute_analyzer.py:1-560` — rule-first dispute candidates, статусы/confidence.
- `backend/app/services/contradiction_detector.py:1-1060` — детерминированные кандидаты противоречий.
- `backend/app/drafting/abstention.py:1-320` — SUFFICIENT/PARTIAL/UNSUPPORTED/CONTRADICTORY/MISSING/CANNOT_ANSWER.
- `backend/app/drafting/claim_grounding.py:1-360` — grounding claim к evidence/fact/context.
- `backend/app/drafting/citation_contract.py:1-520` — contract цитирования claim.
- `backend/app/verification/contracts.py:1-360` — claim/document verification statuses, scope report.
- `backend/app/verification/engine.py:1-220` — orchestration verification (обзор).
- `backend/app/models/entities.py:1264-1565` — CaseFact/CaseAmountItem/links/CaseEvent/CaseEventMention/IdentityDecision/MergeLog/PartyPosition/Dispute/Contradiction.
- `docs/audit/CKB_FACT_EVENT_CONFLICT_AUDIT.md` — существующий факт-аудит (не дублируется).
- `docs/audit/TZ_COVERAGE.md` — покрытие ТЗ (Phase 0/1 design markers).
- `docs/PLAN_ICEMAN_TZ_100.md` — план (фрагментарно, без детальных §2.4/6.4-7.5 текстов).

Ограничение: файл `docs/TZ_COURTDRAFT_AI_v2.md`, упомянутый в задаче, в репозитории не найден (`Get-ChildItem docs` показал `PLAN_ICEMAN_TZ_100.md`, `Итог-В3-ТЗ-спецификация-CourtDraft-AI.docx`, `audit/TZ_COVERAGE.md`). `.docx` не читался (бинарный формат, риск PII/шум; read-only задача). Поэтому ссылки на ТЗ §2.4/6.4–6.7/7.5 ниже — `UNKNOWN` по точной формулировке; решения привязаны к коду и AGENTS/TZ_COVERAGE.

## Decision Register

| ID | Тема | Статус | Владелец решения | Условие закрытия |
|---|---|---|---|---|
| D1 | Семантические уровни: assertion / fact mention / party position / court finding / model inference | NEEDS_OWNER | Product + Legal risk owner + Tech lead | Утверждённый глоссарий + mapping на модели/статусы + тесты на запрет смешения |
| D2 | Event identity keys и пороги auto-linking/merge | NEEDS_OWNER | Legal risk owner + Tech lead | Зафиксированы обязательные anchors/пороги/запреты; обновлены `event_identity`/`event_registry` + golden cases |
| D3 | Confidence vs truth status; запрет truth score | DECIDED (в коде) / NEEDS_OWNER (политика UI/экспорт) | Product + Legal risk owner | Единый словарь статусов; UI/экспорт не показывают confidence как истину; тесты |
| D4 | Измерения конфликта и context alignment | NEEDS_OWNER | Legal risk owner + Domain analyst | Таксономия conflict dimensions + правила совместимости контекста + negative tests |
| D5 | Supersession vs false; valid_time/recorded_at/document_date/ingested_at | NEEDS_OWNER | Product + Legal risk owner + Data model owner | Утверждённая temporal model + миграция/контракт; правила supersession |
| D6 | Формулировки missing evidence / volume of search | NEEDS_OWNER | Legal/compliance owner + UX writer | Утверждённые шаблоны текста для UI/экспорта/абстенции; тесты на отсутствие категоричных формулировок |
| D7 | Human review status и аудит | NEEDS_OWNER | Product + Compliance + Tech lead | Матрица статусов review/блокировок + обязательные audit events + критерии закрытия review |
| D8 | Решения, которые нельзя принимать автоматически без владельца юридического риска | NEEDS_OWNER | Legal risk owner | Явный список запрещённых автодействий в policy/gates/tests |

---

### D1 — Assertion vs fact mention vs party position vs court finding vs model inference

**Наблюдение (CONFIRMED).**
- `CaseFact` хранит `fact_type/normalized_value/status/confidence/source/evidence_span_ids` (`backend/app/models/entities.py:1264-1283`), но не различает «упоминание в документе», «позицию стороны», «установленный судом факт», «вывод модели».
- `CasePartyPosition` хранит `position_kind/assertion_text/source_quote/status/confidence` (`backend/app/models/entities.py:1451-1480`) — это ближе к assertion/позиции стороны, но связь с фактами/событиями только через link-таблицы (`1482-1550`).
- `CaseEventMention` — извлечённое упоминание события (`backend/app/models/entities.py:1350-1401`), `CaseEvent` — кандидат канонического события (`1318-1348`).
- Contradiction detector сравнивает `FactLike/EventLike` по значениям/датам/суммам/ролям (`backend/app/services/contradiction_detector.py:52-120`, `300-520`) и не различает источник утверждения (сторона/суд/модель).
- Dispute analyzer оперирует `PartyPositionInput.position_kind` (`backend/app/services/dispute_analyzer.py:69-110`) и строит споры из позиций сторон, не из court findings.

**Риск (CONFIRMED/HYPOTHESIS).** Смешение уровней может привести к тому, что позиция стороны или вывод модели будет обработан как подтверждённый факт/основание для вывода (`HYPOTHESIS` по продукт-эффекту, но механизм смешения подтверждён структурой).

**Варианты.**
1. **Минимальный (совместимый):** ввести обязательное поле/enum `assertion_origin` (`party_claim`, `party_admission`, `court_finding`, `document_record`, `model_inference`, `third_party`) на уровне claim/fact/position metadata + запрет на promotion в «confirmed fact» без provenance и правила.
2. **Строгий CKB:** отдельная сущность Assertion/Statement + ссылки assertion→fact/event/dispute; Fact остаётся только для нормализованного подтверждаемого факта.
3. **Статус-кво с метками:** не менять схему, но запретить использование `confidence`/`status=extracted` как truth в UI/verification (быстро, но риск путаницы остаётся).

**Влияние.**
- Вариант 1: средняя стоимость, быстро закрывает риск смешения в пайплайне.
- Вариант 2: наиболее корректно юридически, но требует миграции/перепривязки.
- Вариант 3: дешёво, но не устраняет семантическую неоднозначность данных.

**Статус:** NEEDS_OWNER.  
**Условие закрытия:** владелец утверждает глоссарий и допустимые переходы (mention/assertion → candidate fact → reviewed fact/court finding) + запрещённые переходы; зафиксировано в schema/contract/tests.

---

### D2 — Event identity keys, over/under-merge, допустимость авто-linking

**Наблюдение (CONFIRMED).**
- Identity key v1: `case + event_type + primary_date + amount + actors + location + completeness digest` (`backend/app/services/event_identity.py:17-235`). `primary_date` выбирается по приоритету `factual_action_date > document_date > received_date` (`149-156`).
- Auto-merge разрешён только при: same case/type, нет date/amount конфликтов, есть provenance, есть anchors, score >= 90; иначе REVIEW/NO_MERGE (`325-451`, `453-487`).
- Пороги: `AUTO_MERGE=90`, `REVIEW=60`, date tolerance 0 дней, amount tolerance 0 (`18-21`).
- Registry требует source anchor/provenance; при недостаточных anchors создаёт mention как `needs_review` без event (`backend/app/services/event_registry.py:90-140`, `594-640`).
- Merge/split логируются (`CaseEventMergeLog`, `backend/app/models/entities.py:1429-1449`; `event_registry.py` merge/split функции).
- Есть fallback builtin scorer при несовместимости common identity (`event_registry.py:249-347`, `350-410`) — риск расхождения логики.

**Over-merge риски (HYPOTHESIS, основано на правилах).**
- Одинаковый тип+дата+сумма+совпавший actor может склеить разные события при неполном контексте (особенно когда actor — только роль/неуникальный текст).
- При отсутствии case_id в одной стороне сравнения ключ допускает `case:none` (`event_identity.py:198-214`), но registry работает в case scope; риск проявится при прямом использовании identity вне registry.

**Under-merge риски (HYPOTHESIS).**
- Разные date kinds (factual vs received) дают `incomparable` и не auto-merge (`285-323`).
- Отсутствие provenance/anchors переводит в REVIEW (`373-417`, `594-640`).

**Варианты.**
1. **Консервативный (рекомендуемый для legal):** auto-link только при provenance + точном совпадении event_type + factual_action_date + amount+currency + нормализованный actor pair; всё остальное REVIEW. Никакого auto-merge между разными case_id и при неполном anchor set.
2. **Умеренный:** разрешить auto-merge при document_date fallback только для document-centric событий (регистрация/подача/получение) с явным типом.
3. **Агрессивный:** ослабить пороги/добавить fuzzy actor/location. **Не рекомендован** для legal risk (повышает over-merge).

**Влияние.**
- Вариант 1: больше REVIEW, меньше ложных объединений.
- Вариант 2: меньше дублей для процессуальных событий, но нужна типовая политика.
- Вариант 3: риск ложного объединения юридически значимых событий.

**Статус:** NEEDS_OWNER.  
**Условие закрытия:** владелец юридического риска утверждает матрицу «какие anchors обязательны для auto-merge по каждому event_type»; builtin fallback либо удалён/синхронизирован, либо покрыт parity-тестами; golden cases на over/under-merge.

---

### D3 — Confidence vs truth status; запрет truth score

**Наблюдение (CONFIRMED).**
- В dispute analyzer confidence явно «heuristic, not proof» (`backend/app/services/dispute_analyzer.py:12`, `318-337`, metadata `confidence_is_heuristic`: `456-457`).
- Contradiction detector ставит фиксированный `DEFAULT_CONFIDENCE = 0.7` для rule candidates (`backend/app/services/contradiction_detector.py:28`, `379`, `473`, `596`, `698`, `783`, `920`, `989`) и `review_required=True` (`95-116`).
- Event mention confidence — поле извлечения (`event_builder.py` переносит из факта; `event_registry.py:EventMentionInput.confidence`), identity decision score — отдельный score (`event_identity.py:85-99`).
- Verification contracts различают `ClaimStatus`/`DocumentStatus` и не используют «truth score» (`backend/app/verification/contracts.py:53-176`).

**Риск (HYPOTHESIS).** UI/экспорт/агент могут интерпретировать `confidence` как вероятность истинности факта. Это запрещено по смыслу продукта (проект, не истина).

**Варианты.**
1. **Запрет truth score (рекомендуемый):** confidence отображать только как «уверенность извлечения/матчинга», никогда как «истинность». Для фактов/выводов использовать только статусы provenance/review (`supported/contradicted/unverified/needs_review`).
2. **Двухосевой статус:** `extraction_confidence` + `verification_status` (без числового truth score).
3. **Оставить как есть:** допустимо только если UI/экспорт жёстко переименуют и не агрегируют в «достоверность».

**Влияние.**
- Вариант 1/2: снижает риск ложной юридической уверенности.
- Вариант 3: быстрый, но зависит от дисциплины всех потребителей.

**Статус:** DECIDED в коде частично (dispute confidence помечен heuristic) / NEEDS_OWNER для продуктовой политики отображения и запрета.  
**Условие закрытия:** утверждённый словарь полей/лейблов; запрет на `truth_score` в API/UI/экспорте; линтер/тест на отсутствие формулировок «достоверно/истинно на X%».

---

### D4 — Conflict dimensions и context alignment

**Наблюдение (CONFIRMED).**
- Contradiction types: `DIRECT, TEMPORAL, QUANTITATIVE, ROLE, ATTRIBUTIVE, LEGAL_REFERENCE, NORMATIVE` (`backend/app/services/contradiction_detector.py:17-26`), но детекторы фактически покрывают часть измерений (temporal/amount/role/attribute/applicability-like) — по коду видны temporal/quantitative/role/direct-like ветки (`300+`).
- Проверка контекста перед конфликтом частичная: same case (`338-345`), same normalized subject/type (`346-360`), same date для event actor conflict (`event_builder/contradiction logic around event checks`), currency mismatch не считается amount contradiction (`~470-476`), partial actor overlap не считается конфликтом (`~560-575`).
- Dispute analyzer группирует по `subject_key` и требует refs + two sides + conflict signal (`backend/app/services/dispute_analyzer.py:246-440`).

**Риск (CONFIRMED).** Без явной матрицы контекстного соответствия возможны ложные противоречия (разные даты/периоды/валюты/роли) или пропуски.

**Варианты.**
1. **Матрица совместимости (рекомендуемый):** для каждого dimension определить required context keys (case, subject, party/role, time window, currency/unit, norm edition, source scope). Несовпадение контекста => `insufficient_context`, не `contradiction`.
2. **Текущая эвристика + расширение тестов:** быстро, но правила останутся неявными.
3. **LLM adjudication:** запрещено/опасно для authoritative решения; можно только как подсказка с review.

**Влияние.**
- Вариант 1: выше объяснимость и ниже false positives.
- Вариант 2: низкая стоимость, но остаточный юридический риск.
- Вариант 3: недопустимо без human review и provenance.

**Статус:** NEEDS_OWNER.  
**Условие закрытия:** утверждена таблица dimension→required context→decision (`conflict`/`needs_review`/`insufficient_context`); реализованы deterministic checks + negative/positive fixtures.

---

### D5 — Supersession vs false; valid_time/recorded_at/document_date/ingested_at

**Наблюдение (CONFIRMED).**
- Event mention хранит `document_date`, `factual_action_date`, `received_date`, `event_date_from/to` (`backend/app/models/entities.py:1378-1384`).
- Event identity выбирает primary date по приоритету factual > document > received (`backend/app/services/event_identity.py:149-156`), но это identity heuristic, не семантика «истинного времени».
- `CaseFact` имеет `event_date` и timestamps (`TimestampMixin`) (`entities.py:1264-1283`), но нет явных `valid_from/valid_to/recorded_at/source_asserted_at`.
- Contradiction model имеет `status/confidence/review_required` (`entities.py:1615-1655`), но нет `superseded_by`, `supersession_reason`, `false_positive_reviewed_by`.
- Нет явного правила отличия «новая версия заменила старую» от «утверждение ложное» (UNKNOWN в коде).

**Риск (CONFIRMED).** Корректировка/уточнение может быть ошибочно помечена как противоречие или ложность; либо наоборот.

**Варианты.**
1. **Явная temporal/provenance модель:** добавить/зафиксировать `asserted_at` (document/protocol date), `valid_from/to` (фактический период), `recorded_at` (system ingest), `supersedes_id`, `resolution` (`superseded|corrected|retracted|false|unresolved`).
2. **Минимум без миграции:** хранить эти поля в metadata_json с жёстким контрактом и не выставлять auto-false.
3. **Только review:** любое расхождение дат/версий помечать `needs_review`, без supersession.

**Влияние.**
- Вариант 1: лучший аудит и объяснимость, требует schema work.
- Вариант 2: быстрый мост, но слабая типобезопасность.
- Вариант 3: безопасно, но увеличит ручную нагрузку.

**Статус:** NEEDS_OWNER.  
**Условие закрытия:** утверждена семантика временных полей и матрица решений «correction/supersession/conflict/false»; запрещено авто-помечать как false без human review.

---

### D6 — Missing evidence wording и volume of search

**Наблюдение (CONFIRMED).**
- Abstention формирует reason/gaps/needs_review, например «Недостаточно обязательных данных…», «Отсутствуют материалы дела/доказательства…», «Часть утверждений не подтверждена источниками» (`backend/app/drafting/abstention.py:150-257`).
- Citation contract отклоняет SUPPORTED без источников и требует `needs_review` для UNSUPPORTED/UNVERIFIABLE (`backend/app/drafting/citation_contract.py:476-489`).
- Claim grounding помечает claims как UNVERIFIABLE/UNSUPPORTED при отсутствии источников/контекста (`backend/app/drafting/claim_grounding.py:1-120`, далее по модулю).
- Dispute analyzer использует `insufficient_information` и unresolved questions (`backend/app/services/dispute_analyzer.py:405-439`).

**Риск (HYPOTHESIS).** Формулировки могут быть истолкованы как «доказательств не существует» вместо «в предоставленных материалах не найдено/не подтверждено». Это юридический риск формулировки.

**Варианты.**
1. **Строгая лингвистика (рекомендуемый):** стандартные формулировки «в загруженных материалах дела не обнаружено подтверждения…», «объём поиска: проверены N документов/фрагментов/страниц; внешние источники не запрашивались».
2. **Двухуровневое сообщение:** короткий статус + детали объёма поиска (что проверено, что не проверено).
3. **Текущие формулировки:** оставить, но добавить дисклеймер. Недостаточно для строгого legal UX.

**Влияние.**
- Вариант 1/2: снижает риск неверного правового вывода пользователем.
- Вариант 3: остаточный риск вводящей в заблуждение формулировки.

**Статус:** NEEDS_OWNER (юридическая/комплаенс редакция обязательна).  
**Условие закрытия:** утверждён глоссарий запрещённых/разрешённых формулировок; шаблоны применены в abstention/citation/verification/UI/export; тесты на точные формулировки.

---

### D7 — Human review status и аудит

**Наблюдение (CONFIRMED).**
- Есть статусы/флаги review: `CaseEvent.review_required/review_reason` (`entities.py:1345-1347`), `CaseEventMention.status` (`entities.py:1388`), `CaseEventIdentityDecision` (`1403-1427`), `CaseEventMergeLog` (`1429-1449`), `CaseDispute.review_required/confidence` (`1570-1587`), `CaseContradiction.review_required/status` (`1643-1647`).
- Registry пишет identity decisions/merge log и ставит `needs_review/conflicted` (`event_registry.py:556-760`).
- Verification contracts имеют `HUMAN_REVIEW_REQUIRED/REVIEW_REQUIRED` (`backend/app/verification/contracts.py:63-85`).
- Abstention выставляет `needs_review/gaps` (`backend/app/drafting/abstention.py:50-75`, `170-257`).

**Риск (HYPOTHESIS).** Статусы review распределены по слоям, но единая машина состояний и обязательные audit events для человеческого решения могут быть неполными (UNKNOWN без полного аудита API/audit log).

**Варианты.**
1. **Единая review state machine:** `candidate -> needs_review -> reviewed_accepted/reviewed_rejected/superseded` + actor/timestamp/reason/evidence.
2. **Слойные статусы + mapping:** сохранить текущие поля, но ввести общий mapping и обязательный audit envelope.
3. **Только UI-бейджи:** недостаточно, не даёт юридического аудита.

**Влияние.**
- Вариант 1: лучший комплаенс и трассируемость.
- Вариант 2: быстрее внедрить, но нужен строгий mapping.
- Вариант 3: неприемлемо для риск-контуров.

**Статус:** NEEDS_OWNER.  
**Условие закрытия:** утверждена матрица review-статусов, ролей и обязательных audit events; подтверждено, что закрытие review нельзя сделать автоматически.

---

### D8 — Что нельзя решать без владельца юридического риска

**Статус: BLOCKED без владельца (policy decision).**

Нельзя принимать автоматически (без человека/владельца риска):
- Признать факт «установленным/истинным» на основании `confidence`, эвристики или одного непроверенного источника (`D3`, `event_identity.py` score, `dispute_analyzer.py` heuristic).
- Auto-merge событий при неполных anchors/конфликте дат/сумм/разных case (`D2`, `event_identity.py:373-487`, `event_registry.py:594-760`).
- Пометить утверждение как `false/ложное` вместо `superseded/needs_review` без подтверждённого правила (`D5`).
- Снимать contradiction/dispute/review_required автоматически без audit trail и роли ревьюера (`D4`, `D7`).
- Генерировать итоговый судебный акт/финальное решение (жёстко запрещено AGENTS.md).
- Формулировать отсутствие подтверждения как отсутствие факта в реальности; обязательно указывать объём поиска (`D6`).
- Использовать LLM inference как источник факта/нормы/практики без верифицируемого источника (AGENTS.md + citation/abstention contracts).

**Условие закрытия:** письменное решение владельца юридического риска + policy-as-code (gates) + тесты на каждое запрещённое автодействие.

## Рекомендуемые минимальные policy-правки (design-only, не реализация)

1. Зафиксировать глоссарий `assertion/mention/position/fact/finding/inference` (D1).
2. Зафиксировать auto-merge matrix по event types и запрет fallback-расхождений (D2).
3. Запретить `truth score`; везде `extraction/match confidence` + review status (D3).
4. Ввести context-alignment matrix для contradictions (D4).
5. Утвердить temporal/supersession контракт (D5).
6. Утвердить безопасные формулировки missing evidence + volume of search (D6).
7. Утвердить review state machine и audit obligations (D7).

## Команды / результаты (read-only)

| Команда | Результат |
|---|---|
| `Get-ChildItem -Path "D:\courtdraft-ai-t1079\docs\audit" ...` | OK: существующие audit-файлы перечислены; целевой файл отсутствовал до записи. |
| `Get-ChildItem -Path "D:\courtdraft-ai-t1079\backend\app\services" -Name` | OK: найдены `event_identity.py`, `event_builder.py`, `event_registry.py`, `dispute_analyzer.py`, `contradiction_detector.py`. |
| `Get-ChildItem -Path "D:\courtdraft-ai-t1079\backend\app\drafting" -Name` | OK: найдены `abstention.py`, `claim_grounding.py`, `citation_contract.py`. |
| `Get-ChildItem -Path "D:\courtdraft-ai-t1079\backend\app\verification" -Name` | OK: найдены `contracts.py`, `engine.py`, rules/checks. |
| `Get-Content ...` (чтение целевых модулей/моделей/аудитов) | OK: получены якоря path:line и контекст. |
| `rg -n ...` по ключевым символам | OK: номера строк для evidence. |
| Поиск `docs/TZ_COURTDRAFT_AI_v2.md` | NOT FOUND (exit 1 от Get-Content при прямом пути; фактически файл отсутствует). |
| Полный `pytest` / линтеры / типы | НЕ запускались (по ограничению задачи). |

## Риски

- **R1 (HIGH, CONFIRMED):** смешение assertion/position/fact/inference без явного контракта.
- **R2 (HIGH, CONFIRMED/HYPOTHESIS):** over-merge/under-merge событий при неполных anchors или fallback-расхождении.
- **R3 (HIGH, HYPOTHESIS):** неверная интерпретация confidence как truth.
- **R4 (MEDIUM/HIGH, CONFIRMED):** конфликт фиксируется без полной context-alignment матрицы.
- **R5 (MEDIUM/HIGH, CONFIRMED):** нет явной модели supersession/temporal truth.
- **R6 (MEDIUM, HYPOTHESIS):** формулировки missing evidence могут читаться как «факта не существует».
- **R7 (MEDIUM, HYPOTHESIS):** review/audit статусы распределены по сущностям, но единая policy-state machine не подтверждена.

## UNKNOWN / limits

- Точный текст ТЗ §2.4, 6.4–6.7, 7.5 не подтверждён из-за отсутствия `TZ_COURTDRAFT_AI_v2.md` в `docs/`; `.docx` не анализировался.
- Реальное поведение UI/экспорта по отображению confidence/review формулировок не проверялось запуском.
- Полнота audit trail на API-уровне для человеческих review-решений не проверялась (только модели/сервисы).
- Наличие/отсутствие production-инцидентов over-merge/false contradiction — UNKNOWN (нет данных запуска).

## Changed files

- `docs/audit/CKB_LEGAL_RISK_DECISIONS.md` (создан).