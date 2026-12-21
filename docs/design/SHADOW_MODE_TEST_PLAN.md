# Shadow Mode Test Plan — CAP / Claim Registry (Phase 8)

Статус: **design-only** (код/конфиги/тесты не менялись).  
Дата: 2026-12-05.  
Основание: ТЗ §8, §23 (Phase 8), §24, §25, §28; `docs/design/CASE_ANALYSIS_PACKAGE.md`; `docs/design/PHASE_1_RECONCILIATION.md`; `docs/audit/CURRENT_RUNTIME_MAP.md`; `docs/audit/INTEGRATION_RISKS.md`; фактический runtime `backend/app/services/draft_service.py`, `backend/app/agents/draft_agent.py`, `backend/app/verification/engine.py`, `backend/app/draft_orchestrator/document_audit.py`, `backend/app/config.py`; существующие тесты `backend/tests/test_draft_e2e_mock.py`, `backend/tests/test_drafts.py`.

## 0. Цель

Зафиксировать план проверок для Phase 8 (Shadow Mode), чтобы новый CAP/claim-registry слой можно было прогнать параллельно текущему pipeline и сравнить с baseline **без изменения результата генерации**. План покрывает unit/integration/E2E/benchmark-подготовку; реальный запуск моделей/БД/сети в этом документе не выполняется.

## 1. Инварианты Shadow Mode

Инварианты обязательны для каждого теста Phase 8 (явно проверяются assertion-ами или snapshot/diff):

| ID | Инвариант | Как проверять |
|---|---|---|
| SM-INV-01 | Основной `DraftResult.text/sections/stats` не меняется при включённом shadow. | Snapshot результата `generate()`/draft-agent с flag off/on; сравнение текста, секций, `needs_review`, `generation_status`, `citations`, `gaps`, `sources()`. |
| SM-INV-02 | Основной `VerificationReport.status/issues/claims_checked/unsupported_claims` не меняется. | Сравнение сериализованного отчёта до/после; для persist-пути — сравнение `Verification.status/issues` основной ветки. |
| SM-INV-03 | Export gate ведёт себя идентично. | `assert_export_allowed()` вызывается с теми же `p0_count/is_stale/mode`; `/export-docx` контракт не меняется; shadow-данные не участвуют в gate. |
| SM-INV-04 | Persisted `Draft/DraftVersion/Verification` не меняются из-за shadow. | Сравнение записей БД/аргументов `_persist()`; отсутствие shadow meta (`__cap__`, `__shadow_*`) в `Verification.issues` по умолчанию. |
| SM-INV-05 | Ошибка/timeout/частичный результат shadow не ломает `generate()`. | Инъекция исключения/таймаута/частичного CAP; `generate()` возвращает штатный результат, HTTP/job не становятся FAILED из-за shadow. |
| SM-INV-06 | Shadow не меняет `EvidencePack`, template, preflight decision, route, blocked sections. | Deepcopy/snapshot входов до shadow; проверка object identity/значений после. |
| SM-INV-07 | Feature flags по умолчанию OFF. | `Settings()` default: shadow flags = `False`; runtime path не вызывает CAP builder без явного включения. |
| SM-INV-08 | Shadow не пишет PII/тексты документов в логи/аудит/метрики. | Проверка audit payload/run-metrics/comparison report: только IDs, hash, counts, reason codes, timings, статусы. |
| SM-INV-09 | Shadow не делает внешних сетевых/облачных вызовов. | Monkeypatch сетевых клиентов/LLM provider; отсутствие вызовов. CAP builder Phase 8 — детерминированный, из registry/pack snapshot. |
| SM-INV-10 | Shadow изолирован по транзакции/побочным эффектам. | Отдельная сессия/транзакция или rollback-only; основной commit-порядок не меняется; failure shadow не откатывает основной persist. |

## 2. Матрица тестов

Обозначения: **U** = unit (без БД/сети), **I** = integration (SQLite/in-memory app fixtures), **E2E** = end-to-end (mock или локальная модель), **M** = manual/bench на RTX.

| ID | Слой | Сценарий | Вход/условие | Ожидаемый результат |
|---|---|---|---|---|
| T-SM-001 | U | Shadow OFF | `cap_shadow_enabled=False` | CAP builder/comparator не вызываются; нет audit/metrics shadow-полей; результат генерации идентичен baseline. |
| T-SM-002 | U/I | Shadow ON, happy path | `cap_shadow_enabled=True`, валидный pack+trace_context | Builder вызывается после trace enrichment и до generation; возвращает CAP/отчёт; основной draft/verification/persist/export неизменны. |
| T-SM-003 | U | CAP builder failure | Builder бросает `ValueError/RuntimeError` | Исключение поймано, warning + `cap.shadow_failed` (reason code), generation продолжается, итоговый status не FAILED. |
| T-SM-004 | U | CAP builder timeout | Builder превышает `cap_shadow_timeout_ms` | Timeout изолирован (cancel/timeout wrapper), основной pipeline не отменён; метрика `cap_shadow_timeout=1`. |
| T-SM-005 | U | Partial package | Builder вернул `PARTIALLY_PROCESSED/REVIEW_REQUIRED` с gaps/unresolved_questions | Partial допустим как shadow-артефакт; основной результат не меняется; comparison report фиксирует missing sections/counts. |
| T-SM-006 | U | Comparison report mismatch | CAP counts/provenance расходятся с legacy pack | Отчёт содержит mismatch IDs/paths/counts only; `blocking_for_rollout=true` при критичных расхождениях; generation/export не блокируются. |
| T-SM-007 | U | Flags isolation | Комбинации: shadow on/off, persist on/off, claim-registry shadow on/off, main flags (`multi_agent_enabled`, `answer_contract_enabled`, `model_harness_enabled`) | Неизвестные/отключённые shadow-флаги не меняют default path; включение shadow не меняет значения существующих флагов/маршрутизацию. |
| T-SM-008 | U/I | Repeated run / idempotency | Тот же `case_id` + тот же `source_snapshot_hash`/snapshot | Второй запуск даёт `no-op`/тот же `package_version`/эквивалентный payload (кроме `created_at`); нет дублей audit/DB rows при `persist=false`; при persist — уникальность по `(case_id, package_version)` или deterministic upsert. |
| T-SM-009 | U | Snapshot hash stability | Перестановка входов с тем же содержимым | Hash одинаковый; сортировка стабильна. |
| T-SM-010 | U | Snapshot hash change | Изменён document/span/fact/legal/version | Hash и `package_version` меняются; предыдущий пакет помечается `SUPERSEDED` только в shadow-store логике. |
| T-SM-011 | I | Shadow on + claim branch | `document_kind="claim"` | CAP shadow не ломает claim generation/verification/deviations; claim-specific verify path остаётся прежним. |
| T-SM-012 | I | Shadow on + multi-agent branch | `multi_agent_enabled=True` | Shadow не вмешивается в pipeline result/harness; comparison строится от фактического `draft_result/report/pack`. |
| T-SM-013 | I | Shadow on + harness branch | `model_harness_enabled=True` | Harness meta в verification не теряется и не дополняется shadow-данными. |
| T-SM-014 | I | Shadow persist failure | `cap_shadow_persist=True`, запись shadow-таблицы падает | Основной persist draft/version/verification успешен; ошибка shadow отдельно логируется. |
| T-SM-015 | E2E mock | Полный generate() | Mock LLM provider, реальный template, fake/fixture DB session monkeypatched | Draft/verification идентичны baseline; shadow report артефакт создан в памяти/файле tmp. |
| T-SM-016 | E2E mock | Reverify path | `reverify()` после manual edit | Shadow claim-registry comparison не меняет reverify result; stale/export semantics не меняются. |
| T-SM-017 | M/E2E local | Реальная локальная модель | Ollama + реальный кейс на RTX 3050 | Pipeline завершается; shadow отчёт сохранён; latency/RAM overhead в бюджете (§9). |
| T-SM-018 | U | PII-safe report | Пакет/pack содержит персональные данные в текстах | Comparison report/audit/metrics не содержат raw text/ФИО/адресов/номеров документов сверх разрешённых технических идентификаторов; только counts/IDs/hashes/codes. |
| T-SM-019 | U | Claim registry mapping | Draft result + verification report | Каждый material claim получает статус `SUPPORTED/UNSUPPORTED/CONTRADICTED/UNVERIFIABLE`; нет `SUPPORTED` без source refs. |
| T-SM-020 | I | Export after shadow run | Сгенерировать draft при shadow on, затем export-docx | Export gate решение и DOCX результат идентичны baseline (кроме допустимого timestamp/имени файла, если он не детерминирован по дизайну). |

## 3. Как сравнивать old vs new

### 3.1 Источники сравнения

| Слой | Old (baseline) | New (shadow) | Примечание |
|---|---|---|---|
| Input pack | `EvidencePack` после `build_pack/apply_law_context/trace enrichment` | `CaseAnalysisPackage` snapshot/derived view | Сравнивать после одинакового source snapshot. |
| Generation | `DraftResult` + `VerificationReport` | `DraftClaim[]`/claim support view (если включён claim shadow) | New не подменяет old. |
| Provenance | `EvidenceItem.source`, citations, trace_context summary | `EvidenceFragmentRef`/`SourceSpanRef`/`source_snapshot_hash` | Сравнение по coverage, не по «красоте текста». |
| Audit | document audit + source integrity counters | CAP build/compare counters | Только additive metrics. |

### 3.2 Метрики сравнения

Минимальный набор полей comparison report:

```yaml
CAPComparisonReport:
  schema_version: cap-compare/1.0
  case_id: uuid
  draft_id: uuid?
  draft_version: int?
  baseline_kind: legacy_pack|legacy_draft_verification
  package_id: uuid?
  package_version: int?
  source_snapshot_hash: str
  compared_at: datetime(tz)        # инъекция clock в тестах
  duration_ms: {build:int, compare:int, total:int}
  counts:
    old: {documents:int, evidence:int, facts:int, amounts:int, dates:int, claims:int, positions:int, disputes:int, contradictions:int, legal_sources:int}
    new: {documents:int, evidence:int, facts:int, amounts:int, dates:int, claims:int, positions:int, disputes:int, contradictions:int, legal_sources:int}
    delta: {<same keys>:int}
  provenance_coverage:
    legacy_items_mapped_to_evidence_pct: float
    amounts_mapped_to_amount_items_pct: float
    facts_with_evidence_pct: float
    claims_with_source_pct: float
    legal_refs_with_edition_pct: float
    source_verified_spans_pct: float
  conflicts:
    old_contradiction_signals: int
    new_contradictions: int
    unresolved_questions: int
    missing_information: int
  mismatches:
    missing_in_cap: [str]          # ID/path/code only
    missing_in_legacy: [str]
    value_conflicts: [{path:str, old_id?:str, new_id?:str, reason_code:str}]
  quality:
    cap_status: str
    claim_status_counts: {SUPPORTED:int, UNSUPPORTED:int, CONTRADICTED:int, UNVERIFIABLE:int}
    review_required: bool
  performance:
    builder_timeout: bool
    builder_error_code: str?
    peak_rss_mb: float?
    llm_calls: int                 # Phase 8 shadow ожидаемо 0
    tokens_in: int                 # 0
    tokens_out: int                # 0
  blocking_for_rollout: bool
  blocking_reasons: [str]          # reason codes only
```

Правила сравнения:
- **Counts**: расхождение допустимо только если объяснено (нормализация дублей, отсутствующий legacy ID, partial build). Необъяснённый diff по amounts/facts/documents = `blocking_for_rollout`.
- **Provenance coverage**: считаем по ID/refs, не по полноте текста. Цель Phase 8 shadow — измерить покрытие, а не объявить `SUPPORTED`.
- **Conflicts**: old pipeline даёт косвенные сигналы (gaps/issues/contradiction checks), new — явные `Contradiction` записи; сравнение семантическое по классу/ID, не по строке текста.
- **Latency/RAM**: фиксировать wall time и peak RSS процесса/теста; для mock — относительный overhead, для RTX — абсолютные пороги (§9).
- **PII**: в report запрещены `quote`, raw `text`, `normalized_statement` с пользовательскими данными, имена файлов с PII вне уже существующих технических ID. Разрешены хэши, длины, счётчики, enum/reason codes.

## 4. E2E-сценарий (mock и реальная локальная модель)

### 4.1 E2E mock (автоматизируемый, без сети/GPU)

Предусловия: `LLM_PROVIDER=mock`, `EMBEDDING_PROVIDER=mock`, `OLLAMA_ENABLED=false`, shadow flags включены только в тесте.

1. Подготовить PII-safe дело/fixture (см. §7) с 2–3 документами: иск/договор/платёжка или эквивалент.
2. Построить baseline: вызвать `DraftService.generate()`/draft-agent path с shadow OFF, сохранить snapshot (`draft_result`, `report`, persisted rows/args, export precheck).
3. Включить shadow ON (`cap_shadow_enabled=true`, `cap_shadow_persist=false`, `cap_claim_registry_shadow=true`).
4. Повторить тот же сценарий на том же входе.
5. Проверить инварианты SM-INV-01..06: draft/verification/persist/export идентичны.
6. Проверить наличие comparison report/метрик shadow: counts, provenance coverage, conflicts, duration, `llm_calls == 0`.
7. Инъецировать builder failure/timeout/partial result и повторить шаг 4: основной результат всё ещё успешен.
8. Повторить шаг 4 дважды: idempotency (`same source_snapshot_hash` => no-op/эквивалентный report).
9. Для claim/multi-agent веток выполнить отдельные smoke-прогоны с тем же fixture.

Ожидаемый итог: все mock E2E зелёные, baseline артефакты не отличаются, shadow артефакты присутствуют и валидны.

### 4.2 E2E на реальной локальной модели (без запуска здесь)

Предусловия (выполнять отдельно, не в этом аудите): `LLM_PROVIDER=ollama`, `EMBEDDING_PROVIDER=local`, `OLLAMA_ENABLED=true`, модель доступна локально; `ALLOW_CLOUD_LLM=false`; только локальные данные/PII-safe demo case.

1. Зафиксировать baseline на том же деле с shadow OFF (тот же template/model/settings snapshot).
2. Включить shadow ON, `cap_shadow_persist=false` на первом прогоне.
3. Запустить `POST /api/cases/{id}/draft?wait=true` или штатный job-flow.
4. Собрать: draft text hash, verification status/issues count, export gate result, CAP comparison report, run metrics, peak RSS/VRAM observation.
5. Повторить прогон для idempotency/reproducibility (минимум 2 прогона).
6. Сравнить baseline vs shadow-on: functional diff пустой; допустимы только тайминги.
7. Прогнать export DOCX и убедиться, что gate/результат не изменились.
8. Проверить логи/артефакты на отсутствие PII/сырых текстов.

Ожидаемый итог: функционально идентично baseline; overhead в пределах §9; отчёт пригоден для go/no-go rollout decision.

## 5. Точки интеграции в `DraftService.generate()` и как их тестировать без БД/сети

### 5.1 Фактические точки в текущем коде

Текущий порядок (`DraftService.generate`, строки около build/apply/save/preflight/trace/generate/persist):
1. `build_pack()` (DB read, in-memory pack).
2. judge answers / review hints.
3. `commit()` перед тяжёлой частью.
4. `apply_law_context()` (может использовать RAG; вне транзакции).
5. `save_pack()` + trace dual-write best-effort + audit `evidence.saved`.
6. `commit()`.
7. template selection + draft preflight (optional, может бросить `DraftGenerationBlocked`).
8. `load_case_trace_context()` best-effort + trace summary enrichment в `pack.law_context`.
9. `commit()`.
10. ветка claim / multi-agent / default generation+verification.
11. `_record_run_audit_and_metrics()` best-effort.
12. `_persist()` + audit `draft.generated`.

### 5.2 Рекомендуемые shadow-точки (design)

| Точка | Место | Назначение | Ограничение |
|---|---|---|---|
| S1 (основная) | после шага 9, до шага 10 | собрать CAP comparison по уже готовому pack+trace snapshot, не влияя на generation | только `try/except`, timeout, без mutation inputs. |
| S2 (опциональная) | после шага 12 (`_persist`) | сравнить claim registry с фактическим draft/version/verification | read-only по отношению к persisted result; отдельная транзакция/ошибка не меняет ответ. |
| S3 (offline/service) | отдельный метод/сервис `build_cap_shadow(case_id, snapshot)` | unit/integration тесты без полного generate | не вызывается из runtime при flag OFF. |

S1 — обязательная для Phase 8 smoke; S2 — только если нужен draft-aware claim comparison.

### 5.3 Как тестировать без БД/сети

1. **Чистый unit для builder/comparator**: передавать dataclass/fixture snapshot (`EvidencePack`, trace_context dict, minimal case meta). Никакой `AsyncSession`, никакого HTTP.
2. **Тест `DraftService.generate()` с monkeypatch**: подменить `build_pack`, `apply_law_context`, `save_pack`, `load_case_trace_context`, `generate_draft`/`verify_draft`/pipeline/claim functions, `_record_run_audit_and_metrics`, `_persist` на async/sync заглушки. Реальная БД не нужна.
3. **Fake session**: объект с `commit()/flush()/execute()` no-op; репозитории заменить заглушками через атрибуты сервиса.
4. **Проверка изоляции**: builder stub бросает исключение/возвращает partial; assert что generate вернул baseline stub result и вызвал persist.
5. **Проверка no-mutation**: `copy.deepcopy(pack)` до вызова; после shadow сравнить с оригиналом.
6. **Проверка таймаута**: builder stub `await asyncio.sleep(...)` + wrapper с малым timeout; убедиться, что generate завершился.
7. **Проверка audit/metrics**: перехват logger/audit writer/metrics writer через monkeypatch/caplog; assert отсутствие PII и наличие reason codes.
8. **Контрактные тесты API без БД**: не использовать; для API использовать существующий паттерн `api_client` из `test_drafts.py` только в интеграционных тестах, но shadow-специфику проверять monkeypatch-ом.

## 6. Feature flags и rollback-тесты

### 6.1 Проектируемые флаги (добавлять в код только в фазе реализации)

| Flag | Default | Назначение | Rollback |
|---|---:|---|---|
| `cap_shadow_enabled` | `false` | Включает сбор CAP/comparison в shadow path | Установить `false`, перезапустить сервис. |
| `cap_shadow_persist` | `false` | Разрешает отдельную запись shadow snapshot/report | `false`; runtime comparison можно оставить in-memory/log-only. |
| `cap_claim_registry_shadow` | `false` | Включает draft-aware claim registry comparison | `false`. |
| `cap_shadow_timeout_ms` | `1500` (dev) / `3000` (RTX) | Бюджет на shadow | Уменьшить до `0`/выключить флаг. |
| `cap_shadow_sample_rate` | `0.0..1.0` (default `1.0` при ручном включении) | Доля дел для shadow | `0.0` или flag OFF. |
| `cap_shadow_mode` | `compare_only` | `off|compare_only|persist_compare` | `off`. |

Существующие флаги не переиспользовать для семантики CAP: `model_harness_enabled`, `answer_contract_enabled`, `multi_agent_enabled`, `case_ingest_enabled` остаются независимыми.

### 6.2 Rollback-тесты

| ID | Проверка | Ожидание |
|---|---|---|
| RB-001 | Выключить `cap_shadow_enabled` после прогона с ON | Следующий запуск не читает/не требует shadow storage; generate работает. |
| RB-002 | Выключить `cap_shadow_persist`, оставить `cap_shadow_enabled=true` | Comparison считается, но новых persisted shadow rows нет. |
| RB-003 | Выключить `cap_claim_registry_shadow` | CAP compare может остаться, claim-registry compare не выполняется. |
| RB-004 | Некорректное значение timeout/flag | Fail-safe: трактовать как disabled/default, warning; не ломать startup/generate. |
| RB-005 | Удаление/недоступность shadow storage | Только shadow warning/error metric; основной draft path работает. |
| RB-006 | Переключение ON->OFF между двумя запросами | Первый запрос с shadow artifact/log, второй без вызова builder. |
| RB-007 | Rollback при частично внедрённом CAP builder | Feature flag guard на входе; отсутствие builder module/импорта не должно влиять при OFF (lazy import внутри guarded block). |

## 7. Тестовые fixtures (PII-safe) и ожидаемые результаты

Все fixtures — синтетические. Имена/адреса/номера документов/IBAN/телефоны — вымышленные, нейтральные. Не использовать реальные дела.

| Fixture | Состав | Назначение | Ожидаемый результат |
|---|---|---|---|
| `cap_fx_minimal_contract` | 2 документа: `claim.txt` (требование 100 000 руб., дата 01.02.2026), `contract.txt` (номер Д-001/2026, стороны «Истец АО Альфа», «Ответчик ООО Бета») | Happy path, минимальная полнота | CAP status `READY_FOR_ANALYSIS` или `REVIEW_REQUIRED` (если нет trace spans), counts > 0, no dangling IDs, comparison report built. |
| `cap_fx_missing_amount` | Иск без суммы, есть факт нарушения | Partial/mismatch | `missing_information` содержит amount gap; legacy pack.gaps и CAP unresolved questions совпадают по смыслу/коду; draft baseline unchanged. |
| `cap_fx_conflicting_amounts` | Два документа с суммами 100 000 и 120 000 | Contradiction/conflict | `conflicts.new_contradictions >= 1` или amount conflict signal; claim/amount не `SUPPORTED` без review. |
| `cap_fx_no_provenance` | Текстовые chunks без offsets/page/span | Source unverifiable | Evidence/provenance coverage низкий; source statuses `EXTRACTED/REVIEW_REQUIRED/SOURCE_UNAVAILABLE`; no invented coordinates. |
| `cap_fx_claim_branch` | `document_kind=claim`, claim_data/passport stub | Ветка claim | Shadow не меняет claim verification/deviations; report сравнивает только допустимые поля. |
| `cap_fx_multi_agent` | Обычный judgment, `multi_agent_enabled=True` (mock pipeline) | Ветка pipeline | Harness/pipeline fields сохранены; shadow report не в issues. |
| `cap_fx_large_docs` | 10–20 синтетических документов, длинные тексты, повторяющиеся суммы | Производительность/детерминизм | Builder укладывается в timeout budget; стабильный hash при повторе; нет OOM. |
| `cap_fx_trace_ledger_conflict` | trace_context с `amount_conflicts.has_conflicts=true` | Trace-aware comparison | Comparison фиксирует conflict flags/counts; не меняет generation. |
| `cap_fx_empty_case` | Нет документов | Negative control | Builder не запускается до валидного pack или возвращает controlled failure; основной путь сохраняет текущее поведение (`CaseNotReadyError` до shadow). |

Формат хранения fixtures (при реализации): JSON/YAML + маленькие `.txt` документы в `backend/tests/fixtures/cap_shadow/`; без бинарных сканов, без реальных персональных данных.

## 8. Критерии pass/fail для Phase 8

### Pass

Phase 8 считается пройденной, если одновременно:
- Все тесты T-SM-001..T-SM-016 зелёные в mock/CI-среде.
- T-SM-017 выполнен минимум на 1 реальном локальном кейсе (RTX 3050) с сохранённым отчётом.
- SM-INV-01..SM-INV-10 подтверждены.
- При shadow ON нет отличий в draft text hash, verification status/issues (кроме отсутствия shadow meta по умолчанию), export gate decision.
- Builder/comparator failures не дают 500/FAILED в основной генерации.
- Comparison report schema валиден и PII-safe.
- `llm_calls/tokens` для shadow = 0 (детерминированная сборка).
- Повторный прогон на том же snapshot детерминирован (кроме timestamp).
- Rollback одним флагом (`cap_shadow_enabled=false`) подтверждён.

### Fail

Phase 8 не пройдена при любом из условий:
- Любое изменение текста/статуса verification/export gate/persisted draft при включённом shadow.
- Ошибка shadow ломает generation/reverify/export.
- Shadow пишет PII/сырой текст документов в logs/audit/metrics/report.
- Нестабильный `source_snapshot_hash` или недетерминированный CAP на одинаковом snapshot.
- Dangling IDs/provenance mismatch без reason code в отчёте.
- Для material claims возможен статус `SUPPORTED` без source evidence/fact/legal ref.
- Shadow делает сетевые/LLM вызовы.
- Overhead превышает бюджет §9 и не укладывается в timeout isolation.

## 9. Риски/ограничения CPU 8 GB / RTX 3050

| Риск | Проявление | Митигация в тестах/дизайне |
|---|---|---|
| CPU-only 8 GB RAM | Повторное чтение документов/trace может вызвать рост RSS и swap | Тестировать на `cap_fx_large_docs`; лимитировать размер snapshot; builder читает порциями; shadow timeout/budget. |
| RTX 3050 4 GB VRAM | Любой случайный LLM-вызов в shadow вытеснит основную модель | Явный assert `llm_calls==0`; monkeypatch provider; shadow builder deterministic only. |
| Долгая генерация на CPU | Shadow до генерации может увеличить perceived latency | Запускать S1 после commit и с timeout; метрика overhead; при превышении бюджета — flag OFF. |
| SQLite lock / единая запись | Shadow persist может удерживать write lock | Shadow persist в отдельной транзакции/после основного persist; по умолчанию `cap_shadow_persist=false`. |
| Большие JSON snapshots | Память/диск на dev-машине | Сравнение по counts/IDs/hash; хранить полный payload только opt-in; cap по размеру отчёта. |
| Недетерминизм времени/порядка | Ложные diffs | Clock injection; сортировка IDs; сравнение без `created_at/duration_ms` где нужно. |
| Смешение старых/новых артефактов | Ложный rollout signal | Версионировать `schema_version`, `builder_version`, `source_snapshot_hash`; очищать tmp artifacts в тестах. |
| PII в отладочных артефактах | Утечка данных дела | PII-safe fixtures; запрет raw text в report; отдельный тест-скан полей отчёта. |

Практические бюджеты для go/no-go (ориентир, уточнить после первого замера):
- Mock/unit: shadow overhead < 100 ms на fixture.
- CPU 8 GB, без модели: overhead < 500 ms или < 10% baseline шага pre-generation.
- RTX 3050, реальная генерация: shadow overhead < 1 s и < 5% wall-time генерации; peak RSS рост < 150 MB; 0 доп. VRAM allocations.

## 10. Минимальный набор автоматизации (когда фаза реализации будет разрешена)

Не выполнять сейчас; зафиксировано для Phase 8 реализации:
- `tests/test_cap_shadow_flags.py` — defaults/изоляция/rollback.
- `tests/test_cap_builder_unit.py` — schema/hash/determinism/dangling IDs.
- `tests/test_cap_comparison_report.py` — counts/provenance/conflicts/PII-safe.
- `tests/test_draft_shadow_no_change.py` — monkeypatch `DraftService.generate()`/draft branches.
- `tests/test_cap_shadow_e2e_mock.py` — полный mock E2E.
- Опционально `scripts/cap_shadow_bench.py` (manual, local-only, без CI).

Команды проверки (стандарт проекта): `cd backend; .venv\Scripts\python.exe -m pytest; .venv\Scripts\ruff.exe check app tests; .venv\Scripts\mypy.exe app`.
