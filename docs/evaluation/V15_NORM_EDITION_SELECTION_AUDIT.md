# V15 — Аудит выбора редакции нормы по дате события (п.16 ТЗ)

> Статус: **аудит кода (read-only), не юридическое заключение и не подтверждение корректности правоприменения.**
> Дата аудита: 2026-06-10. Основание: `AGENTS.md:29-31` (п.16 ТЗ — проверять `effective_from`/`effective_to`), задача аудита.

## Вопрос аудита

Реализован ли в проекте выбор редакции нормы, действовавшей на дату события дела (и отказ/маркер `ТРЕБУЕТ ПРОВЕРКИ` при неопределённости), или проверка ограничивается целостностью цепочки редакций?

## Контекст (факт)

`norm_chain_verifier.assess_chain` проверяет только целостность цепочки подтверждений (наличие/формат дат, монотонность, sha256, `verified_allowed`) и **не принимает дату события / не выбирает редакцию по дате события**.

- Сигнатура: `assess_chain(article, evidence, *, sequence=None)` — `backend/app/services/norm_chain_verifier.py:57-62`.
- Проверяемые поля: `edition`/`effective_from`/`effective_to`/`in_force`/`basis_*`/`boundaries`/`verified_allowed`/монотонность `sequence` — `backend/app/services/norm_chain_verifier.py:68-127`.
- Статусы результата: `verified | edition_unverified | date_unresolved | source_conflict` — `backend/app/services/norm_chain_verifier.py:30`, `113-119`.
- Тест фиксирует отсутствие выбора по дате события: `backend/tests/test_norm_chain_verifier.py:134-161` (`test_no_edition_jump_without_evidence`).

## Таблица: использование `effective_from` / `effective_to` / `in_force` / `event_date` / `decision_date` / `as_of` / `revision` / `edition`

| Файл:строка | Что делает | Участвует ли дата события дела |
|---|---|---|
| `backend/app/services/norm_chain_verifier.py:57-127` | `assess_chain`: fail-closed проверка целостности цепочки (edition, даты, sha256, boundaries, verified_allowed, монотонность sequence). | **Нет.** Нет параметра даты события; не выбирает редакцию. |
| `backend/app/services/legal_sources.py:139-144` | `_edition_covers(ed_from, ed_to, as_of)` — проверка попадания `as_of` в интервал действия. | Косвенно: работает с `as_of` (абстрактная дата), но источник `as_of` не привязан к событию дела. |
| `backend/app/services/legal_sources.py:533-562` | `_select_edition(editions, as_of)` — выбирает редакцию: покрывающую `as_of`, иначе ближайшую до/после; без `as_of` — последняя/open-ended. | Косвенно: выбор по `as_of`, но `as_of` передаётся вызывающим кодом; автоматической привязки к событию дела нет. |
| `backend/app/services/legal_sources.py:564-208` | `_row_to_hit(...)` вычисляет `in_force_on_date` для `as_of`, формирует limitations (`edition_not_found_in_snapshot`, `as_of_unresolved_due_to_missing_history`, `as_of_selection_indicative_portal_label_date`). | Косвенно: только если `as_of` передан. |
| `backend/app/services/legal_sources.py:1010-1184` | `EditionResolver.resolve_sync/resolve` принимает `as_of`; без `as_of` возвращает `edition_unverified` (`1084-1092`); при `as_of` проверяет `in_force_on_date`, историю, официальный/verified consolidation и даёт `resolved/date_unresolved/edition_unverified/source_conflict/missing`. | **Частично (инфраструктура).** Есть механизм разрешения по `as_of`, но нет вызова с датой события дела из draft/verify/RAG pipeline. |
| `backend/app/verification/legal_audit.py:201-235` | `parse_citations` сохраняет `as_of` в `ParsedCitation`. | Косвенно (поле есть). |
| `backend/app/verification/legal_audit.py:286-357` | `evaluate_citation` вызывает `resolver.resolve_sync(code, article, as_of=citation.as_of, ...)` и маппит результат в verdict. | Косвенно (использует `citation.as_of`). |
| `backend/app/verification/legal_audit.py:438-455` | При `as_of` и не-verified статусе резолвера добавляет reason `edition not verified for as_of (...)`, понижает applicability/coverage до `insufficient_context`. | Косвенно: реакция на `as_of` есть, но `as_of` должен быть передан сверху. |
| `backend/app/verification/legal_audit.py:605-710` | `build_legal_audit_report` принимает `as_of`, парсит цитаты с `as_of`, резолвит через `EditionResolver`, возвращает `as_of` в отчёте. | Косвенно (параметр есть). |
| `backend/app/verification/legal_audit.py:712-799` | `build_legal_audit_report_sync` — то же для sync-пути. | Косвенно (параметр есть). |
| `backend/app/verification/norm_linter.py:466-524` | `build_norm_linter_report` принимает `as_of`, передаёт в `build_legal_audit_report_sync` и в `resolver.resolve_sync`. | Косвенно (параметр есть). |
| `backend/app/services/drafting_assist.py:31-45` | `build_norm_lint_report` вызывает `build_norm_linter_report(case_text, settings=cfg, include_court_practice=False)` **без `as_of`**. | **Нет.** Дата события не передаётся. |
| `backend/app/harnesses/pipeline.py:480-482` | `_run_norm_lint` вызывает `build_norm_linter_report(case_text, settings=cfg, include_court_practice=False)` **без `as_of`**. | **Нет.** |
| `backend/app/verification/proof.py:575-613` | `_resolve_norm_claim` лексически связывает норму со span; явно пишет `legal_norm_requires_edition_resolution_and_support_proof` и не подтверждает applicability/support. | **Нет выбора редакции.** Есть честная деградация/маркер необходимости edition resolution, но не выбор по дате события. |
| `backend/app/verification/deadlines.py:12,23-71,270` | Модуль дедлайнов: `edition_status` жёстко `edition_unverified`; расчёт по фиксированным правилам, без резолва редакции нормы по дате. | **Нет.** Дата события/решения может использоваться для срока, но не для выбора редакции нормы. |
| `backend/app/verification/laws.py:71-113,234-254` | `LawRegistry.in_force/on` и `state_fee(price, on=None)` — выбор тарифной редакции госпошлины по дате (`on/moment`) через локальные диапазоны. | **Узко, только госпошлина.** Это не выбор редакции правовой нормы для правоприменения в draft/verification; использует дату платежа/иска в своём контексте. |
| `backend/app/verification/resol_checks.py:553-640` | `_wrong_fee_edition` проверяет упоминание «редакции/с 09.09.2024» против даты подачи иска (`as_of_date`/`filed_date`/`claim_date`/`event_date` из meta). | **Частично, только госпошлина/текст резолютивки.** Проверяет соответствие редакции тарифа дате из метаданных, не выбирает редакцию нормы из корпуса. |
| `backend/app/rag/laws.py:201-239,274-295,369-418,480-538` | RAG закона: `_resolve_law_provenance` принимает `as_of` (default None); `retrieve_law_context` **не принимает `as_of`**; при snapshot fallback вызывает `_resolve_law_provenance(..., as_of=None)` (`514`); vector blocks обогащаются provenance без `as_of`. | **Нет.** Инфраструктура `as_of` есть, но в retrieval не прокинут и не берётся из дела. |
| `backend/app/services/draft_service.py:1237-1256,1395-1414` | Draft/reverify сохраняют `report.legal_audit` в payload issues, но не вычисляют дату события и не передают `as_of` в аудит/линтер/верификацию. | **Нет.** |
| `backend/app/verification/recheck.py:74-119` | `recheck_version` строит trace_context и вызывает `verify_draft`/claim verify; нет `as_of`/даты события. | **Нет.** |
| `backend/app/harnesses/contracts.py:220` | `CapabilityInput.as_of: date | None` — контракт harness поддерживает дату. | Косвенно (контракт). |
| `backend/app/harnesses/capabilities/c08_local_law_snapshot.py:21-31,71,98-139,148-206` | C08 парсит `as_of` из payload/payload.as_of, передаёт в `resolver.resolve_sync` и `search_provisions_sync`, возвращает `as_of`/статусы. | **Частично (harness capability).** Умеет принимать `as_of`, но его должен передать вызывающий; не извлекает дату события дела сам. |
| `backend/app/harnesses/capabilities/c11_final_audit.py:175-236` | C11 берёт `as_of = p.get("as_of") or payload.as_of`, вызывает `build_legal_audit_report_sync(..., as_of=as_of, ...)`. | **Частично (harness capability).** Поддержка `as_of` есть; источник даты — payload, не событие дела. |
| `backend/app/harnesses/runtime.py:245,359` | Runtime логирует/прокидывает `as_of` из payload. | Косвенно. |
| `backend/app/models/entities.py:595-597` | `LawDocument.effective_from/effective_to` — поля хранения нормы. | Данные есть; логика выбора по событию не реализована. |
| `backend/app/models/entities.py:1204-1205` | `LegalEdition.effective_from/effective_to`. | Данные есть. |
| `backend/app/db/case_evidence.py:596-615` | `LegalEditionRepository.list_for_provision` сортирует по `effective_from`. | Данные/доступ есть; не привязано к событию дела. |
| `backend/app/models/entities.py:1047` | `CaseFact.event_date` (nullable). | Потенциальный источник даты события факта, но не используется для выбора редакции нормы. |
| `backend/app/models/entities.py:1358-1359` | `EventMention.event_date_from/to`. | Потенциальный источник периода события, не используется для выбора редакции нормы. |
| `backend/app/models/entities.py:613` | `CourtDecision.decision_date` (NOT NULL в модели). | Потенциальный источник даты, не используется для выбора редакции нормы. |
| `backend/app/ingestion/passport.py:57` | `CasePassport.decision_date: str = ""`. | Потенциальный источник, не используется. |
| `backend/app/services/case_evidence_trace.py:179,242,741` | Trace хранит `event_date` из фактов/дат; не используется для norm resolution. | Нет. |
| `backend/app/services/event_registry.py:56-105,517-585,925-926` | Нормализация/merge событий с `event_date_from/to`; дата используется для матчинга событий, не для норм. | Нет. |
| `backend/app/services/contradiction_detector.py:304-314,530-736` | Извлекает event date факта для противоречий/таймлайна. | Нет (не про редакцию нормы). |
| `backend/app/corpus/models.py:56-58,99` | Модели корпуса: `effective_from/effective_to/edition`, `decision_date`. | Данные корпуса; не draft-time выбор по событию. |
| `backend/app/corpus/official.py:257-294` | Импорт официального корпуса заполняет `effective_from`/edition caption. | Данные есть. |
| `backend/app/verification/state_fee.py:22,51,69` | Константа `EDITION` (текст редакции НК РФ для госпошлины) и справочник по видам. | Нет выбора по событию; статическая метка. |

## Где в коде уже есть «кирпичи», но нет сквозной проверки

1. **Есть выбор редакции по `as_of`**: `EditionResolver` + `LocalLegalAdapter/DB snapshot` умеют выбирать редакцию по `as_of` и возвращать честный статус (`backend/app/services/legal_sources.py:533-562`, `1019-1184`).
2. **Есть хранилище интервалов действия**: `LawDocument.effective_from/effective_to`, `LegalEdition.effective_from/effective_to` (`backend/app/models/entities.py:595-597`, `1204-1205`; чтение `backend/app/db/case_evidence.py:606-615`, `backend/app/services/legal_sources.py:210-226,710-726`).
3. **Есть поля дат события/решения в деле**: `CaseFact.event_date`, `EventMention.event_date_from/to`, `CourtDecision.decision_date`, `CasePassport.decision_date` (`backend/app/models/entities.py:613,1047,1358-1359`; `backend/app/ingestion/passport.py:57`).
4. **Есть проверка цепочки подтверждений**: `norm_chain_verifier.assess_chain` (`backend/app/services/norm_chain_verifier.py:57-127`).

## Где отсутствует сквозная связь (пробел)

Не найден код, который одновременно:
- (a) **берёт дату события дела** (`CaseFact.event_date` / `EventMention.event_date_from|to` / `CourtDecision.decision_date` / `CasePassport.decision_date` / иную дату из материалов) как «as-of» для правоприменения;
- (b) **выбирает редакцию нормы** через `EditionResolver`/DB по этой дате для draft/verifier/legal-audit/RAG контекста;
- (c) **жёстко блокирует/маркирует** результат как `ТРЕБУЕТ ПРОВЕРКИ`/`edition_unverified`/`date_unresolved` именно из-за отсутствия подтверждённой редакции на дату события в пользовательском сценарии генерации/проверки.

Фактические разрывы:
- `draft_service.generate`/`reverify` не вычисляют `as_of` и не передают дату события в legal audit/norm lint/proof (`backend/app/services/draft_service.py:1237-1256,1395-1414`; `backend/app/verification/recheck.py:74-119`).
- `build_norm_linter_report` поддерживает `as_of`, но реальные вызовы его не передают (`backend/app/verification/norm_linter.py:466-497`; вызовы `backend/app/services/drafting_assist.py:39`, `backend/app/harnesses/pipeline.py:482`).
- `retrieve_law_context` не принимает/не прокидывает `as_of`; snapshot provenance резолвится с `as_of=None` (`backend/app/rag/laws.py:369-538`, особенно `514`).
- `C08/C11` умеют принимать `as_of`, но это harness capabilities с внешним payload; в draft pipeline дата события не маппится в `payload.as_of` (`backend/app/harnesses/capabilities/c08_local_law_snapshot.py:71,98-115`; `backend/app/harnesses/capabilities/c11_final_audit.py:175-236`).
- `norm_chain_verifier` не про выбор по дате события (только integrity) — `backend/app/services/norm_chain_verifier.py:57-127`.

## Вердикт

**Частично (инфраструктура есть) / сквозная бизнес-проверка «редакция на дату события» — не реализована.**

- Реализовано как инфраструктура: хранение `effective_from/effective_to`, выбор по `as_of` в `EditionResolver`/adapters, статусы `edition_unverified/date_unresolved/source_conflict`, поддержка `as_of` в legal_audit/norm_linter/C08/C11/RAG provenance helper.
- Не реализовано как продуктовая гарантия п.16 ТЗ: нет извлечения даты события дела и нет обязательного прогона выбора редакции по этой дате в draft/reverify/RAG/legal verification flow; при отсутствии `as_of` система не получает доказанную «редакцию на дату события», а лишь может оставаться в не-verified состоянии в отдельных компонентах.

## Критичный юридический пробел (что именно отсутствует)

1. **Единый источник «даты события для нормы»**: не определено и не кодировано, какая дата является as-of (дата нарушения/дата решения/дата иска/дата заседания) и для какой нормы/претензии она применяется. В коде есть несколько кандидатов (`CaseFact.event_date`, `EventMention.event_date_from/to`, `CourtDecision.decision_date`, `CasePassport.decision_date`), но ни один не используется как as-of для norm resolution.
2. **Обязательная передача as-of в verification/RAG**: `legal_audit/norm_linter/RAG provenance/EditionResolver` не получают дату события из дела в стандартном draft/reverify пути.
3. **Fail-closed gate на уровне генерации/проверки**: нет правила «если дата события известна/требуется, но редакция на дату не подтверждена (`missing/date_unresolved/edition_unverified/source_conflict`) — ставить `ТРЕБУЕТ ПРОВЕРКИ СПЕЦИАЛИСТОМ` и блокировать уверенное утверждение о применимости нормы». Сейчас это есть только как локальные статусы/ограничения в resolver/audit, но не как сквозной продуктовый контракт.
4. **Нормативный gap-marker для norm edition в выводе**: `proof.py` фиксирует reason `legal_norm_requires_edition_resolution_and_support_proof` (`backend/app/verification/proof.py:605`), но нет связки с конкретной датой события и нет end-to-end enforcement.

## Минимальный план закрытия (без изменения кода в этом аудите)

1. **Определить контракт as-of** (документ/схема): какое поле даты события используется по умолчанию для правоприменения (и отдельное поле для госпошлины/процессуальных сроков, если отличается). Зафиксировать приоритет и fail-closed поведение при отсутствии даты.
2. **Точка вычисления**: в `DraftService.generate`/`reverify` (или общем helper) извлекать as-of из дела/trace/passport/facts; при неоднозначности — не выбирать молча, а возвращать маркер неопределённости.
3. **Прокинуть as-of** в `build_norm_linter_report` / `build_legal_audit_report(_sync)` / `retrieve_law_context` / harness C08/C11 payload.
4. **Gate в verifier/draft**: если для цитируемой нормы нет подтверждённой редакции на as-of, добавлять issue/gap с маркером `ТРЕБУЕТ ПРОВЕРКИ СПЕЦИАЛИСТОМ` и не повышать уверенность.
5. **Тесты**: unit + integration на выбор редакции по дате события и fail-closed отсутствие даты/истории.

## Тест-кейсы, которые должны закрыть пробел

1. **Resolver + дата события (unit, существующий слой `legal_sources`)**: при двух редакциях (`effective_from` старая/новая) `EditionResolver.resolve_sync(..., as_of=дата_события)` возвращает редакцию, действовавшую на дату события; для даты до первой редакции — `date_unresolved`/не-verified (не молчаливый fallback).
2. **Legal audit/lint получает as_of (unit/integration)**: `build_norm_linter_report`/`build_legal_audit_report_sync` с `as_of=дата_события` помечает цитату как `date_unresolved/edition_unverified` при отсутствии истории, и не выдаёт `resolved/verified` без подтверждённой цепочки.
3. **Draft/reverify end-to-end**: дело с `CaseFact.event_date` (или согласованным полем даты события) + две редакции нормы в snapshot -> в отчёте/issue видно, какая редакция выбрана по дате события; при отсутствии подходящей редакции issue содержит `ТРЕБУЕТ ПРОВЕРКИ СПЕЦИАЛИСТОМ` и блокирует уверенное утверждение.
4. **RAG context end-to-end**: `retrieve_law_context` (или новый API) при переданном as-of не подмешивает provenance с `as_of=None` и не выдаёт «текущую» редакцию как применимую к прошлому событию без подтверждения.
5. **Неопределённость даты события (fail-closed)**: нет даты события / конфликт дат -> генерация/верификация не выбирает «последнюю» редакцию молча, а фиксирует `edition_unverified`/`date_unresolved` и маркер проверки специалистом.

## Проверки, выполненные в рамках аудита

- Только чтение/поиск (`rg`, чтение файлов). Pytest не запускался (ограничение задачи: нехватка RAM/параллельные прогоны).
- Код/тесты/иные документы не изменялись; git-команды изменения состояния не выполнялись.

## Ограничение

Этот документ фиксирует факты по коду и тестам на дату аудита. Он не является юридическим заключением о применимости какой-либо нормы к какому-либо событию.
