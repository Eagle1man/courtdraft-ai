# План оркестрации Iceman contributor free: выполнение ТЗ на 100%

Документ описывает, как оркестратор (текущая сессия) распределяет работу между
субагентами `opencode-go/iceman-contributor-free` так, чтобы закрыть все пункты
ТЗ и критерии приёмки §28. План — исполняемый: каждая фаза имеет deliverables,
границы файлов, проверки и gate.

> 100% = каждый пункт §28 подтверждён артефактом и проверкой, а не наличием файлов.
> **Дисклеймер:** «100%» в этом документе — критерий приёмки плана/покрытия пунктов ТЗ,
> а не заявление о качестве или готовности продукта. `claims_allowed=false`;
> качество/готовность к эксплуатации этим планом не заявляются.
> P2/P3-исследования (CRAM, Decision Model, GRAM/PTRM, Plato's Key) закрываются
> изолированными экспериментами с baseline и отчётом; в production они не включаются.

---

## 0. Формула приёмки

Фаза закрыта только при одновременном выполнении:

1. Код/схема/документ созданы и подключены согласно фазе.
2. Есть unit/integration/E2E-тесты на новое поведение.
3. Регрессия зелёная: `pytest`, `ruff check app tests`, `mypy app`.
4. Feature flag существует и по умолчанию выключен (кроме shadow-инфраструктуры,
   которая не меняет результат).
5. Есть `PHASE_X_REPORT.md` по шаблону ТЗ §27 с честными статусами
   (реализовано/частично/протестировано/не протестировано/не реализовано/заблокировано).
6. Описан rollback: флаг, реверт коммита фазы, отсутствие миграционных ловушек.
7. Обновлена документация (`docs/architecture.md`, `CURRENT_ARCHITECTURE.md`,
   профильный design/audit-документ).

---

## 1. Что уже есть в репозитории (использовать, не дублировать)

По фактическому коду:

| Область | Существующее |
|---|---|
| Документы/страницы/spans | `models/entities.py`: `DocumentManifest`, `DocumentPage`, `DocumentSpan`, `CaseEvidenceSpan`; `db/case_evidence.py` (репозитории) |
| Факты/суммы | `CaseFact`, `CaseAmountItem`; `services/fact_service.py`, `extraction/fact_extractor.py` |
| Ingestion/OCR/trace | `services/case_evidence_ingestion.py`, `case_evidence_worker.py`, `case_evidence_trace.py` |
| Право/корпус | `LegalAct`, `LegalProvision`, `LegalEdition`, `LegalSourceSnapshot`; `services/legal_corpus.py`, `legal_snapshot.py`, `legal_sources.py` |
| Судебная практика | `CourtDecision`; `services/court_practice.py` |
| Проверка | `verification/engine.py`, `source_integrity.py`, `proof.py`, `claims.py`, `draft_orchestrator/document_audit.py` |
| Draft-контур | `draft_service.py`, `draft_agent.py`, `draft_orchestrator/{router,repair,cross_section,section_plan}.py` |
| Настройки | `config.py`, флаги вида `*_enabled` по умолчанию `False` |

Вывод: Evidence/Fact-схемы уже частично существуют. Phase 0 обязан определить,
что расширять, а что создавать; запрещено вслепую плодить дубли таблиц/сервисов.

---

## 2. Правила оркестрации

- **Максимум 8 субагентов одновременно.** Больше — очередь, не параллель.
- **Один файл/модуль — один владелец в волне.** Общие контракты (`models/entities.py`,
  `config.py`, `schemas`) меняет только оркестратор после read-only волны.
- **Субагенту запрещено:** `git`, сеть, облачные API, чужие файлы вне scope,
  удаление существующего кода, `TODO/pass/NotImplementedError/fake`.
- **Субагент обязан вернуть:** список изменённых файлов, что проверено, что не
  проверено, риски, команды тестов и результат.
- **Read-only волна → реализация → проверка.** Не смешивать аудит и правки.
- **После каждой волны оркестратор** запускает проверки, читает diff, правит
  интеграционные швы и только затем запускает следующую волну.
- **Основной draft pipeline не меняется** до Phase 11; новые компоненты — за флагами
  или в shadow-контуре.

---

## 3. Волновая схема

```
Phase 0  Audit (6 read-only)
Phase 1  Design (5) -> review оркестратора
Phase 2  Evidence Registry (6 + 2 hardening)
Phase 3  Fact/Event (6 + 2)
Phase 4  Dispute Analyzer (5 + 2)
Phase 5  Contradiction Detector (6 + 2)
Phase 6  Map-Reduce (5 + 2)
Phase 7  Unified Case Representation (5 + 2)
Phase 8  Shadow Mode (4 + 2)
Phase 9  Canonical Judgment Schema + corpus (5 + 2)
Phase 10 Experiments (4, изолированно)
Phase 11 Controlled Integration (1-2 компонента за волну)
```

Кросс-функциональные треки идут параллельно фазам, но не более 1–2 субагентов
на волну:

- **Track B — Benchmark:** gold dataset, метрики, baseline, ablation (§20–21).
- **Track C — Security/Flags/Docs:** local-only, PII, feature flags, rollback, отчёты.

---

## 4. Фазы: work packages субагентов

### Phase 0 — Repository Audit (только чтение)

**Deliverables:** `docs/audit/{CURRENT_RUNTIME_MAP,MODULE_INVENTORY,DATA_FLOW_MAP,SOURCE_INTEGRITY_AUDIT,LOCAL_ONLY_AUDIT,TEST_COVERAGE_AUDIT,INTEGRATION_RISKS}.md`

| ID | Scope (файлы) | Задача | Выход |
|---|---|---|---|
| A1 | `main.py`, `api/routes/*`, `services/draft_service.py`, `agents/draft_agent.py` | фактический runtime path, точки входа, фоновые job | `CURRENT_RUNTIME_MAP.md` |
| A2 | `db/case_evidence.py`, `services/case_evidence_ingestion.py`, `fact_service.py`, `extraction/*`, `models/entities.py` | что уже покрывает Evidence/Fact, чего нет | `MODULE_INVENTORY.md` (часть) |
| A3 | `rag/*`, `embeddings/*`, `corpus/*`, `services/legal_corpus.py`, `court_practice.py` | retrieval, corpus, embeddings, ограничения | `DATA_FLOW_MAP.md` (часть) |
| A4 | `verification/*`, `draft_orchestrator/*` | provenance, цитаты, claim support, audit | `SOURCE_INTEGRITY_AUDIT.md` |
| A5 | `config.py`, `db/*`, `alembic/*`, `masking/*`, `fav/*`, `.env.example` | local-only, сеть/облака, PII, миграции | `LOCAL_ONLY_AUDIT.md` |
| A6 | `backend/tests/*`, `pyproject.toml`, `scripts/*`, `artifacts/*` | покрытие, benchmark/CI, пробелы | `TEST_COVERAGE_AUDIT.md`, `INTEGRATION_RISKS.md` |

**Gate:** 7 файлов существуют; есть фактический call path; перечислены конкретные
несовпадения с ТЗ (Event/Dispute/Contradiction/Map-Reduce/UCR/Shadow/Canonical).
**Стоп:** если нет ясности по provenance/DB — Phase 1 не начинать.

---

### Phase 1 — Data Model Design

**Deliverables:** `docs/design/{CASE_INTELLIGENCE_DATA_MODEL,EVIDENCE_REGISTRY_SCHEMA,EVENT_IDENTITY_RULES,DISPUTE_MODEL,CASE_ANALYSIS_PACKAGE,DATABASE_MIGRATION_PLAN}.md`

| ID | Задача |
|---|---|
| D1 | Спека Evidence: маппинг ТЗ `Document/EvidenceFragment` → существующие `DocumentSpan`/`CaseEvidenceSpan`; недостающие поля/версии/статусы; offsets/bbox/OCR |
| D2 | Спека Fact/Event: `CaseFact` + новые `Event/EventMention/EventTypeProfile`; правила identity, over/under-merge |
| D3 | Спека Dispute/Contradiction: `PartyPosition/Dispute/Contradiction`; статусы, привязка к evidence/facts |
| D4 | Спека UCR: `CaseAnalysisPackage`, версии, JSON-валидация, audit, сравнение с `EvidencePack` |
| D5 | Спека Canonical Judgment Schema + план миграции (переносимые типы, индексы, SQLite batch) |

**Gate:** дизайн не дублирует существующие таблицы без обоснования; нет PostgreSQL-only
типов; каждая новая сущность имеет источник/provenance; план миграции обратим.

---

### Phase 2 — Evidence Registry

| ID | Задача | Файлы (ориентир) |
|---|---|---|
| E1 | Сервис реестра: создание/обновление `CaseEvidenceSpan`, статусы, дедуп | `services/evidence_registry.py` (новый), `db/case_evidence.py` |
| E2 | `SourceSpanResolver`: `[start,end)`, нормализация, page anchor | `services/source_span_resolver.py` |
| E3 | `EvidenceIntegrityValidator`: `source_text[start:end] == quote` | `verification/evidence_integrity.py` |
| E4 | `DocumentVersionRegistry`: hash/version/повторная загрузка | `services/document_versions.py` |
| E5 | `PageAnchorResolver` + OCR confidence/review | `services/page_anchor.py` |
| E6 | Интеграция ingestion → registry (за флагом) | `services/case_evidence_ingestion.py` |
| E7 | Tests: resolver/validator/versioning/status | `backend/tests/test_evidence_registry*.py` |
| E8 | Migration + integration test OCR→registry | `alembic/versions/*`, tests |

**Gate:** тест доказывает `source_text[start:end] == quote`; повторная загрузка не
ломает provenance; регрессия зелёная; флаг `EVIDENCE_REGISTRY_ENABLED=false`.

---

### Phase 3 — Fact & Event Registry

| ID | Задача |
|---|---|
| F1 | Адаптер Fact Extraction → `CaseFact` с обязательными `evidence_span_ids` |
| F2 | Валидация: факт без evidence не считается подтверждённым |
| F3 | Модели `Event`, `EventMention`, `EventTypeProfile` + репозитории |
| F4 | Детерминированные правила Event Identity (дата/участники/тип/сумма/источник) |
| F5 | Linking pipeline + защита от over-merge, лог under-merge |
| F6 | Tests: факты/события/упоминания/identity/merge-кейсы |
| F7 | Migration + integration Fact Extraction→Registry |
| F8 | PHASE_3_REPORT |

**Gate:** событие отделено от упоминания; identity объяснима и тестируема;
флаги `FACT_REGISTRY_ENABLED`, `EVENT_REGISTRY_ENABLED` default off.

---

### Phase 4 — Dispute Analyzer

| ID | Задача |
|---|---|
| P1 | Позиции сторон из материалов (claim/objection/explanation) |
| P2 | Модель `Dispute` + классификация типов |
| P3 | Привязка dispute → facts/evidence/positions |
| P4 | Статусы `confirmed/disputed/unproven/unknown/partially_confirmed` |
| P5 | Human-review формат (JSON/отчёт) |
| P6 | Tests + мини-gold набор |
| P7 | Benchmark споров |

**Gate:** каждый спор имеет ссылки; нет выводов без опоры; флаг
`DISPUTE_ANALYZER_ENABLED=false`.

---

### Phase 5 — Contradiction Detector

| ID | Задача |
|---|---|
| C1 | Правила: даты |
| C2 | Правила: суммы |
| C3 | Правила: события/участники/статусы |
| C4 | Ссылочная идентификация (объект/документ/норма) |
| C5 | Модель `Contradiction` + типы + provenance |
| C6 | Опциональный LLM-классификатор только по кандидатам, за флагом |
| C7 | Tests true/false positives |
| C8 | Benchmark |

**Gate:** противоречие требует двух источников; rules работают без LLM; LLM не
создаёт факты; флаг `CONTRADICTION_DETECTOR_ENABLED=false`.

---

### Phase 6 — Map-Reduce Case Analysis

| ID | Задача |
|---|---|
| M1 | Chunker по документам/страницам/лимитам |
| M2 | Map-worker: структурированный output + provenance |
| M3 | Reduce/merge: дедуп, сводка, сохранение ссылок |
| M4 | Checkpoint/recovery/resource limits |
| M5 | Tests: большой комплект, обрыв, resume |
| M6 | Benchmark времени/памяти |

**Gate:** нет «всё в один промпт»; provenance не теряется; лимиты настраиваются;
флаг `MAP_REDUCE_ANALYSIS_ENABLED=false`.

---

### Phase 7 — Unified Case Representation

| ID | Задача |
|---|---|
| U1 | `CaseAnalysisPackage` schema |
| U2 | Сборщик из evidence/facts/events/disputes/contradictions/legal |
| U3 | Versioning + diff |
| U4 | JSON validation + audit |
| U5 | Comparison с текущим `EvidencePack` |
| U6 | Tests/IDs/versions |
| U7 | Report |

**Gate:** пакет валидируется; каждый ID разрешается; сравнение с EvidencePack
воспроизводимо.

---

### Phase 8 — Shadow Mode Integration

| ID | Задача |
|---|---|
| S1 | Feature flags `CASE_INTELLIGENCE_*`, `*_SHADOW_MODE` в `config.py` |
| S2 | Shadow runner параллельно draft pipeline |
| S3 | Comparison report (совпало/разошлось/потеря provenance/время) |
| S4 | E2E: результат основного draft не меняется |
| S5 | Failure isolation: ошибка shadow не ломает основной путь |
| S6 | Report + rollback |

**Gate:** A/B идентичность основного результата; shadow-ошибки не влияют на
пользователя; флаги default off, shadow не включён в production по умолчанию.

---

### Phase 9 — Canonical Judgment Schema + corpus

| ID | Задача |
|---|---|
| J1 | Схема канонического акта |
| J2 | Нормализатор из текущих разборов/`CourtDecision` |
| J3 | Локальный корпус (JSONL/DB) + source spans |
| J4 | Retrieval adapter (candidate pool) |
| J5 | Tests/benchmark на тестовых актах |
| J6 | Report |

**Gate:** старый RAG не удалён; новый retrieval за флагом; provenance до span.

---

### Phase 10 — Experimental Intelligence (изолированно)

Только `experiments/`, без production-импортов:

| ID | Каталог | Минимум |
|---|---|---|
| X1 | `experiments/cram_consistency/` | формальные ограничения, отчёт нарушений |
| X2 | `experiments/decision_model/` | scoring альтернатив, без final decision |
| X3 | `experiments/multi_hypothesis/` | гипотезы + сравнение, без автоприменения |
| X4 | `experiments/plato_key/` | протокол переноса представлений для совместимых моделей |

**Gate:** baseline/метрика/ресурс-отчёт; флаги `CRAM_ENABLED`, `DECISION_MODEL_ENABLED`,
`MULTI_HYPOTHESIS_ENABLED`, `PLATO_KEY_EXPERIMENT_ENABLED` default off.

---

### Phase 11 — Controlled Integration

По одному компоненту за волну (1–2 субагента):

1. Evidence/Fact/Event → read-only контекст анализа.
2. Dispute/Contradiction → shadow report.
3. UCR → дополнительный контекст draft (за флагом).
4. Claim-level provenance checks.
5. Export/human review/audit.
6. Метрики, сравнение, решение принять/откатить.

**Gate каждого шага:** benchmark не хуже baseline по критичным метрикам; regression
зелёная; rollback одним флагом/ревертом.

---

## 5. Кросс-функциональные треки

### Track B — Benchmark & Evaluation (§20–21)

- Gold dataset: минимум N кейсов (документы + эталонные факты/споры/противоречия/акты).
- Метрики: precision/recall/F1 по фактам, событиям, спорам, противоречиям;
  provenance coverage; citation validity; latency/RAM/VRAM.
- Baselines: текущий pipeline, новые компоненты, ablation.
- Артефакты: `docs/benchmarks/*.md`, `artifacts/bench/*.json`.
- Нельзя заявлять улучшение без чисел и фиксированного набора.

### Track C — Security/Flags/Docs

- Local-only аудит: нет сетевых вызовов LLM/embedding, нет отправки документов.
- PII: обезличивание demo, логи без текстов дел.
- Feature flags: default off, валидация при старте, выключение возвращает исходное поведение.
- Rollback и PHASE_REPORT для каждой фазы.

---

## 6. Feature flags (согласовать с текущим `config.py`)

```env
CASE_INTELLIGENCE_ENABLED=false
EVIDENCE_REGISTRY_ENABLED=false
FACT_REGISTRY_ENABLED=false
EVENT_REGISTRY_ENABLED=false
DISPUTE_ANALYZER_ENABLED=false
CONTRADICTION_DETECTOR_ENABLED=false
MAP_REDUCE_ANALYSIS_ENABLED=false
CANONICAL_JUDGMENT_ENABLED=false
CRAM_ENABLED=false
DECISION_MODEL_ENABLED=false
MULTI_HYPOTHESIS_ENABLED=false
PLATO_KEY_EXPERIMENT_ENABLED=false
CASE_INTELLIGENCE_SHADOW_MODE=true
```

Правила: включение одного не включает остальные; shadow не меняет результат;
выключение возвращает исходное поведение; конфиг валидируется при старте.

---

## 7. Риски и контроль

| Риск | Контроль |
|---|---|
| Дублирование существующих Evidence/Fact-схем | Phase 0/1 маппинг на существующие таблицы, запрет новых без обоснования |
| Регрессия draft pipeline | shadow mode, основной путь не трогать до Phase 11 |
| Галлюцинации/подмена фактов | mandatory provenance, unknown/review_required без источника |
| Перегруз CPU/RAM/VRAM | батчи, лимиты, отдельные bench-прогоны, оценка ресурсов |
| «Готово на бумаге» | gate: тесты + отчёт + проверенные команды, иначе статус «частично» |
| P2/P3 утащат в production | `experiments/` изоляция, флаги default off, запрет импортов в runtime |

---

## 8. Tracking board

Вести `docs/audit/TZ_COVERAGE.md`:

```text
| ТЗ § | Компонент | Статус | Артефакт | Тест | Флаг | Отчёт |
```

Статусы: `planned / in_progress / implemented / tested / integrated / blocked`.
«100%» фиксируется только когда все §28-пункты имеют `tested` или
`tested+integrated` и ссылку на артефакт.

---

## 9. Готовые промпты Phase 0 (запускать 6 параллельно)

Шаблон для каждого:

```text
Ты — субагент аудита CourtDraft AI. Только чтение, ничего не меняй.

Прочитай: <список файлов>.
Задача: <A1..A6>.
Верни:
1) факты о фактическом поведении (с путями и именами функций);
2) что уже есть по ТЗ и чего нет;
3) риски/противоречия;
4) конкретные файлы, которые придётся менять в следующих фазах.
Не выдумывай. Если чего-то нет — пиши «не найдено».
```

Далее оркестратор сводит результаты в `docs/audit/PHASE_0_REPORT.md` и фиксирует
точный список изменений Phase 1.

---

## 10. Следующий шаг

1. Утвердить план.
2. Запустить Phase 0 (6 read-only субагентов).
3. Собрать `PHASE_0_REPORT.md`, проверить полноту §28.
4. Только после этого — Phase 1 design и реализация.

План не заменяет выполнение: 100% покрытия пунктов ТЗ (критерий плана, не качество продукта) достигается итерациями с проверками. Но он
задаёт полный маршрут, чтобы ни один пункт ТЗ не остался без владельца,
артефакта и теста.
