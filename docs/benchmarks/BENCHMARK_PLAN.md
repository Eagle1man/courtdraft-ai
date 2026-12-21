# Benchmark / Evaluation Plan (CourtDraft AI)

Дата: 2026-12-05 (контекст сессии). Статус: план (read-only анализ). Код/конфиги/тесты/артефакты не менялись.

## 0. Основание и факт-база (только подтверждённое)

| Факт | Источник (путь) |
|---|---|
| Требования benchmark/gold/метрик/baselines/ablation | ТЗ: `C:\Users\diorl\AppData\Local\Temp\opencode\uploads\ffa675e6-fb72-4320-b307-da766b15b746\writing-block (19).md`, §20 (стр. ~2000–2191), §21 (2192–2226), §25 (2648–2721) |
| Целевые case-intelligence компоненты Phase 2–11 в коде/тестах по именам не найдены (EvidenceRegistry/SourceSpanResolver/FactRegistry/Event/Dispute/Contradiction/Map-Reduce/UnifiedCaseRepresentation/Canonical Judgment Schema/Shadow pipeline) | `docs/audit/TEST_COVERAGE_AUDIT.md` (§2.3, §5); `docs/audit/INTEGRATION_RISKS.md` (§2.1) |
| Существующий draft-run metrics код считает только preflight/generation/trust subset и возвращает `None` при нулевом знаменателе | `backend/app/llm/generation_metrics.py` (`DraftRun`, `GenerationMetrics`: `preflight_ready_rate`, `generation_start_rate`, `section_completion_rate`, `draft_completion_rate`, `truncation_rate`, `empty_output_rate`, `citation_coverage`, `source_integrity_rate`, `claim_support_rate`) |
| Запись run-metrics JSON (без текстов документов), атомарно, в `storage_dir/run_metrics` | `backend/app/llm/run_metrics.py` (`build_draft_run`, `write_run_metrics`, `_sanitize_run_id`) |
| Source Integrity / Claim Support существуют как детерминированные проверки по переданным источникам (не §20.1 gold benchmark) | `backend/app/verification/source_integrity.py` (`SourceRef(document,quote,page)`, `check_source_integrity`, `check_claim_support`, `evaluate_claims`) |
| Единый аудит документа агрегирует cross-section + source integrity + claim support | `backend/app/draft_orchestrator/document_audit.py` (`audit_document`, `DocumentAuditReport`: `source_integrity_valid/checked`, `claims_supported/checked`, `review_required`, `blocking_reasons`) |
| Verification engine содержит детерминированные проверки (числа/лимиты/юрисдикция/цитаты и др.), не benchmark runner | `backend/app/verification/engine.py` (`VerificationStatus`, `IssueType`, rule/check pipeline) |
| Формального gold dataset по схеме §20.1 не найдено; есть только `requirements_benchmark.json` и case fixture (не эквивалент §20.1) | `docs/audit/TEST_COVERAGE_AUDIT.md` (§3.2); `backend/tests/fixtures/requirements_benchmark.json`; `backend/tests/fixtures/case_2-101-2025/` (`README.md`, `expected_extraction.json`, `expected_deviations.json`, материалы) |
| Draft-generation baselines A–E по §11/§20 не выполнены/не подтверждены; v5/v6/v7 — offline eval (другой контур) | `docs/ACCEPTANCE_CHECKLIST_17.md` (п.38, §3, §4); `docs/DRAFT_P0_P1_FINAL_REPORT.md` (§4.1–4.2) |
| Eval/benchmark скрипты и артефакты есть разрозненно; ablation runner A–H не найден | `scripts/eval_harness.py`, `scripts/eval_draft.py`, `scripts/verification_benchmark.py`, `scripts/stage6_benchmark.py`, `scripts/stage7_routing_benchmark.py`, `scripts/kaggle/eval_metrics_report.py`, `scripts/kaggle/compare_evals.py`, `scripts/kaggle/package_eval_bundle.py`; `artifacts/eval/deepseek_quality.json`; `artifacts/v5`, `artifacts/v6`, `artifacts/v7`; `artifacts/run/` пуст |
| CI только GitHub Pages; pytest-маркеры `integration/e2e/mock` объявлены, но не используются | `.github/workflows/pages.yml`; `backend/pyproject.toml`; `docs/audit/TEST_COVERAGE_AUDIT.md` (§2.2, §4.2) |
| Ограничения проекта: local-only, PII не логировать, переносимость PostgreSQL/SQLite, CPU 8 GB dev / RTX 3050 runtime | `AGENTS.md`; ТЗ §22, §20.3 (Performance) |

**Не выдумываем:** метрики §20.3 (retrieval/fact/evidence/event/dispute/contradiction/drafting/performance) в коде как benchmark runner не реализованы; формулы/знаменатели ниже — план контракта, а не отчёт о выполненных измерениях.

---

## 1. Gold dataset (§20.1) — схема, состав, разметка, PII

### 1.1. Структура кейса (план)

Предлагаемая структура (новые данные/разметка размещать вне runtime-кода; фактическая папка для benchmark-датасета в репозитории пока не создана — это план):

```text
benchmarks/gold/v1/
  manifest.json                 # версия датасета, дата, правила, состав кейсов
  schema/
    gold_case.schema.json       # JSON Schema для case/annotation
    metrics.schema.json         # схема результата прогона
  cases/
    <case_id>/
      case.json                 # метаданные кейса + ссылки на документы
      documents/                # исходные/обезличенные материалы (локально, не в git)
      annotations/
        facts.jsonl
        events.jsonl
        disputes.jsonl
        contradictions.jsonl
        citations.jsonl
      adjudication/
        decisions.jsonl         # спорные места: исходная разметка/решение/автор/дата/версия правил
      expected/
        draft_quality_rubric.json # опционально для human scoring (не gold для LLM-разметки)
  splits/
    dev.json                    # для отладки пайплайна/правил
    holdout.json                # фиксированный holdout, не используется для настройки
```

Связь с существующим fixture: `backend/tests/fixtures/case_2-101-2025/` можно использовать как **пример домена** (есть материалы и `expected_extraction.json`/`expected_deviations.json`), но не как gold §20.1 без пересборки под схему spans/событий/споров/противоречий/adjudication.

### 1.2. Схема кейса/аннотаций (минимум по ТЗ §20.1)

Обязательные поля записи (факт/упоминание/доказательственный фрагмент) — по ТЗ §20.1:

| Поле | Тип | Обяз. | Назначение |
|---|---|---:|---|
| `case_id` | string | да | Идентификатор дела в benchmark |
| `document_id` | string | да | Стабильный ID документа внутри кейса |
| `fact_id` | string | да | ID факта/утверждения |
| `fact_text` | string | да | Нормализованный текст факта (без домысливания) |
| `char_start` | int | да | Начало span в нормализованном тексте источника |
| `char_end` | int | да | Конец span (exclusive) |
| `page` | int/null | да | Страница (null если не применимо, но поле присутствует) |
| `quote` | string | да | Точная цитата-опора из источника |
| `fact_category` | enum | да | Категория факта (см. словарь ниже) |
| `event_id` | string/null | да | Связанный event (null если не событие) |
| `evidence_id` | string/null | да | Связанный evidence fragment |
| `party_position` | enum/null | да | Позиция стороны (plaintiff/defendant/court/third_party/other/null) |
| `dispute_status` | enum | да | disputed/undisputed/unknown/partial |
| `contradiction_id` | string/null | да | ID противоречия, если применимо |

Дополнительные поля (для воспроизводимости/аудита, не заменяют обязательные): `record_type` (`fact|fact_mention|event|event_mention|evidence_fragment|party_position`), `source_sha256`, `source_path_rel`, `paragraph_index`, `line_start`, `line_end`, `normalization_version`, `annotator_id`, `reviewer_id`, `annotation_version`, `notes` (только служебные, без PII).

### 1.3. Обязательные разделения (ТЗ §20.1)

Аннотация должна хранить раздельно:
- **факт** — нормализованное утверждение о деле;
- **упоминание факта** — конкретный span/цитата в документе;
- **событие** — уникальная сущность события (`event_id`);
- **упоминание события** — ссылка на событие в тексте (`event_mention` → `event_id`);
- **доказательственный фрагмент** — source span/quote, используемый как доказательство;
- **позиция стороны** — утверждение/требование/возражение стороны, не равное установленному факту.

Правило: несколько упоминаний одного события **не** создают новые события автоматически (только link к `event_id` при соблюдении правил identity).

### 1.4. Словари (контролируемые)

- `fact_category` (стартовый, версионируемый в `manifest.json`): `procedural`, `party_identity`, `payment`, `contract`, `delivery`, `deadline`, `damage`, `claim_amount`, `court_action`, `other`.
- `dispute_status`: `undisputed`, `disputed`, `partially_disputed`, `unknown`.
- `party_position`: `plaintiff`, `defendant`, `court`, `third_party`, `applicant`, `other`.
- `contradiction_type` (в `contradictions.jsonl`): `date`, `amount`, `identity`, `status`, `semantic_incompatibility`, `procedural`.

### 1.5. Разметка и adjudication (ТЗ §20.2)

- Двойная разметка для критичных сущностей (факты, события, споры, противоречия) + adjudication спорных случаев.
- Для каждого спорного случая фиксировать: `original_annotations`, `disagreements`, `final_decision`, `reviewer`, `reviewed_at`, `rules_version`.
- Неподтверждённая LLM-разметка **не** считается gold. LLM допускается только как черновик с полем `origin=draft_llm`, который не попадает в `final` до ручного подтверждения.
- Каждая запись имеет `annotation_status`: `draft|adjudicated|accepted|rejected`.

### 1.6. PII и local-only

- Материалы дел и тексты цитат — потенциальные ПДн (см. `AGENTS.md`). Gold с реальными данными хранить только локально, вне git.
- В git (если когда-либо будет разрешено отдельным решением) — только обезличенная схема/пустые примеры/статистика без текстов документов. По текущему ограничению задачи ничего не коммитим.
- Обезличивание для демо/benchmark-копий — по ТЗ/AGENTS (PII-обезличивание обязательно для демо; regex — не production-защита).
- В benchmark-артефактах не сохранять raw document text; только IDs, spans, хэши, метрики, пути относительные к локальному dataset root.

---

## 2. Метрики (формулы, единица анализа, знаменатель, версии)

### 2.1. Общие правила расчёта (ТЗ §20.4)

Для каждой метрики фиксировать: `formula`, `unit_of_analysis`, `numerator`, `denominator`, `exclusion_rules`, `dataset_version`, `code_version`, `config_hash`.
- Нельзя смешивать macro/micro/document-level/case-level/fact-level/event-level.
- Нельзя перемножать показатели с разными знаменателями/единицами.
- При `denominator == 0` значение = `null`/`n/a`, причина — обязательна (как уже сделано в `backend/app/llm/generation_metrics.py`).

### 2.2. Каталог метрик (план)

#### Retrieval

| Метрика | Единица | Формула (план) | Примечание |
|---|---|---|---|
| Candidate Pool Recall | query/relevant-item | retrieved_relevant / all_relevant_in_gold | по gold evidence/fact links |
| Candidate Pool Precision | query/retrieved-item | retrieved_relevant / retrieved_total | |
| Final Selection Recall | query/relevant-item | selected_relevant / all_relevant_in_gold | после rerank/selection |
| Final Selection Precision | query/retrieved-item | selected_relevant / selected_total | |
| MRR | query | mean(1/rank_first_relevant) | исключать запросы без relevant |
| nDCG | query | nDCG@k по graded relevance | k фиксируется в manifest |

#### Fact Extraction

| Метрика | Единица | Формула | Примечание |
|---|---|---|---|
| Fact Precision | fact | TP / (TP+FP) | TP = match по тексту+span/linking rule (версионировать matcher) |
| Fact Recall | fact | TP / (TP+FN) | |
| Fact F1 | fact | 2PR/(P+R) | null если P+R==0 |
| Fact Provenance Accuracy | fact с provenance | facts_with_valid_source_span / facts_with_source_claim | валидность span/quote/page проверяется детерминированно |

#### Evidence

| Метрика | Единица | Формула | Примечание |
|---|---|---|---|
| Evidence Recall | evidence fragment | TP / (TP+FN) | |
| Evidence Precision | evidence fragment | TP / (TP+FP) | |
| Quote Exactness | fragment | exact_or_normalized_match_count / checked_fragments | нормализация версионируется |
| Source Span Accuracy | fragment | valid_span_count / fragments_with_span | проверка char_start/end/page против источника |
| Page Accuracy | fragment with page | correct_page / fragments_with_gold_page | |

#### Event Linking

| Метрика | Единица | Формула | Примечание |
|---|---|---|---|
| Event Precision | event cluster | TP / (TP+FP) | matching по gold event_id/mentions |
| Event Recall | event cluster | TP / (TP+FN) | |
| Event F1 | event cluster | 2PR/(P+R) | |
| Over-Merge Rate | predicted merge | incorrect_merges / total_predicted_merges | отдельный знаменатель |
| Under-Merge Rate | gold merge | missed_merges / total_gold_merge_pairs | отдельный знаменатель |

#### Dispute Analysis

| Метрика | Единица | Формула | Примечание |
|---|---|---|---|
| Dispute Precision | dispute item | TP / (TP+FP) | |
| Dispute Recall | dispute item | TP / (TP+FN) | |
| Dispute F1 | dispute item | 2PR/(P+R) | |
| False Non-Disputed Rate | gold disputed item | predicted_non_disputed_but_gold_disputed / gold_disputed | критично по ТЗ |

#### Contradiction Detection

| Метрика | Единица | Формула | Примечание |
|---|---|---|---|
| Contradiction Precision | contradiction | TP / (TP+FP) | |
| Contradiction Recall | contradiction | TP / (TP+FN) | |
| False Positive Rate | non-contradiction candidate pair/group | FP / (FP+TN) | denominator фиксировать явно |

#### Drafting

| Метрика | Единица | Формула | Примечание |
|---|---|---|---|
| Claim Grounding Rate | claim | grounded_claims / total_claims | grounded = есть валидный source |
| Unsupported Claim Rate | claim | unsupported_claims / total_claims | |
| Citation Integrity | citation | valid_citations / total_citations | можно маппить на `source_integrity_rate` из `generation_metrics.py` только при одинаковом знаменателе/определении |
| Document Completeness | document/section | completed_required_sections / required_sections | отдельно от draft completion |
| Human Correction Rate | reviewed claim/field | corrected_items / reviewed_items | только по human review протоколу |

#### Performance

| Метрика | Единица | Формула/источник | Примечание |
|---|---|---|---|
| Processing Time | case/run | wall-clock ms | фиксировать этапы |
| Peak RAM | run | MB/GB process peak | ОС-замер |
| Peak VRAM | run | MB | только RTX 3050 профили |
| Disk Usage | run/case | bytes artifacts/tmp | без raw PII логов |
| LLM Calls | run | count | по провайдеру/адаптеру |
| Tokens Processed | run | prompt+completion tokens | если доступно; иначе `n/a` |
| Failure Rate | run | failed_runs / total_runs | failure определён заранее |
| Recovery Time | recovery scenario | seconds to resume | для Phase 6 checkpoint/recovery |

### 2.3. Существующие метрики (не путать с §20.3)

Уже есть (draft-run, не case-intelligence benchmark): `backend/app/llm/generation_metrics.py` — 9 метрик (`preflight_ready_rate`, `generation_start_rate`, `section_completion_rate`, `draft_completion_rate`, `truncation_rate`, `empty_output_rate`, `citation_coverage`, `source_integrity_rate`, `claim_support_rate`) + markdown formatter. Их можно использовать как **subset draft/per-run observability**, но они не покрывают retrieval/fact/event/dispute/contradiction/performance из ТЗ §20.3.

---

## 3. Baselines A–E и ablation A–H

### 3.1. Baselines (ТЗ §20.5)

| Baseline | Состав | Что сравниваем | Статус в репозитории |
|---|---|---|---|
| A | Existing CourtDraft AI | Текущий pipeline (preflight → generation → verification/audit/export контур как есть) | Код есть; benchmark A–E не подтверждён (`docs/ACCEPTANCE_CHECKLIST_17.md`, `docs/DRAFT_P0_P1_FINAL_REPORT.md`) |
| B | Existing + Evidence Registry | Влияние структурированного evidence слоя | Компонент не найден (`docs/audit/TEST_COVERAGE_AUDIT.md`) — только после Phase 2 |
| C | Existing + Evidence Registry + Dispute Analyzer | Вклад dispute map | Не реализовано |
| D | Existing + Map-Reduce Case Analysis | Вклад масштабируемой агрегации | Не реализовано |
| E | Full Case Intelligence Shadow Pipeline | Полный shadow-контур | Не реализовано |

Правило сравнения (ТЗ): экспериментальные модели тестировать отдельно. Нельзя приписывать прирост одной модели, если одновременно изменились retrieval/prompts/структура данных.

### 3.2. Ablation (ТЗ §21, матрица A–H)

| Вариант | Компоненты (план) | Зависимости |
|---|---|---|
| A | Текущая архитектура | baseline A |
| B | + Evidence Registry | Phase 2 |
| C | + Evidence Registry + Dispute Analyzer | Phase 2,4 |
| D | + Map-Reduce | Phase 2,6 |
| E | + Contradiction Detector | Phase 2,3,5 |
| F | + CRAM | Phase 10, экспериментальный контур |
| G | + Decision Model | Phase 10 |
| H | + Multi-Hypothesis | Phase 10 |

Фиксировать на каждый прогон (ТЗ §21): `model`, `prompt`, `generation params`, `retrieval settings`, `dataset version`, `random seed`, `hardware`, `runtime`, `time`, `results`, `code revision` (git SHA при наличии; read-only аудит не фиксирует). Не менять несколько переменных без отдельного экспериментального дизайна.

### 3.3. Протокол сравнения (минимум)

1. Заморозить `dataset_version` и `split`.
2. Заморозить конфиг (env snapshot без секретов/PII).
3. Запустить baseline A N раз (минимум N=3 для нестабильных LLM-прогонов; для детерминированных unit-проверок N=1).
4. Для каждого варианта менять только один фактор (feature flag / компонент / модель).
5. Сохранять raw outputs + агрегированный report + diff против baseline.
6. Считать доверие: mean/std/95% bootstrap CI для ключевых метрик (когда N>=3).

---

## 4. Run-metrics контур (что писать, где хранить, как сравнивать)

### 4.1. Что уже есть

- `backend/app/llm/run_metrics.py` пишет JSON артефакт по одному draft-run в `out_dir` (по умолчанию используется `storage_dir/run_metrics` из сервиса; см. `docs/DRAFT_P0_P1_FINAL_REPORT.md` п.3). Поля: `case_id`, `preflight_decision`, `document_completed`, `sections_total/sections[]` (key/status/chars/has_citations), source/claim counters, `metrics` (9 значений), `metrics_markdown`. Текстов документов нет.

### 4.2. Расширение схемы (план, совместимый с текущим стилем)

Добавить обёртку `benchmark_run.json` (отдельный артефакт benchmark runner, не ломая текущий run_metrics):

| Поле | Тип | Обяз. | Источник/правило |
|---|---|---:|---|
| `run_id` | string | да | уникальный, безопасный для имени файла (как `_sanitize_run_id`) |
| `started_at` / `finished_at` | ISO datetime | да | локальное время запуска |
| `duration_ms` | int | да | wall-clock |
| `benchmark_version` | string | да | версия схемы/runner |
| `dataset_version` | string | да | из `manifest.json` |
| `case_ids` | string[] | да | фактический набор |
| `baseline_or_variant` | string | да | `A..E` / `A..H` / `custom` |
| `component_flags` | object | да | feature flags (все новые выключены по умолчанию по ТЗ §24) |
| `model` | object | да | provider/model/adapter/quantization/num_ctx/num_predict/temperature/seed |
| `retrieval` | object | да | top_k, filters, rerank, embedding model/provider |
| `prompts` | object | да | IDs/хэши шаблонов промптов, не raw секреты |
| `hardware` | object | да | CPU/GPU/RAM/OS, режим (dev CPU 8GB / RTX 3050) |
| `code` | object | да | git SHA/dirty flag если доступно; иначе `unknown` |
| `metrics` | object | да | значения по каталогу §2 + `null` для неприменимых |
| `counts` | object | да | числители/знаменатели/исключения |
| `artifacts` | object | да | относительные пути к raw outputs |
| `errors` | array | да | структурированные ошибки без PII/текстов документов |

### 4.3. Хранение и сравнение

- Локальное хранение: `artifacts/benchmarks/<benchmark_version>/<dataset_version>/<run_id>/`.
- Содержимое run-папки: `benchmark_run.json`, `metrics.json`, `metrics.md`, `cases/<case_id>/prediction.json`, `cases/<case_id>/score.json`, `diff_vs_<baseline>.json`.
- Не хранить: исходные тексты дел, сырые prompts с PII, полные OCR-документы, секреты.
- Сравнение: детерминированный diff по одинаковой `dataset_version + split + metric_schema_version`; агрегаты отдельно по case-level/fact-level/event-level.
- Для существующих draft-run JSON (`storage_dir/run_metrics/*.json`) — отдельный конвертер/адаптер в планируемом runner (без изменения формата текущего файла).

---

## 5. Минимальный MVP benchmark (Phase 2–7) и полный (§20)

### 5.1. MVP (минимум для Phase 2–7)

Цель: ловить регрессии provenance/integrity до полного §20.

| Фаза | Минимальный benchmark (MVP) | Метрики/проверки | Артефакт |
|---|---|---|---|
| Phase 2 Evidence Registry | 3–5 кейсов (вкл. `case_2-101-2025` как кандидат после разметки), 20+ evidence fragments | Source Span Accuracy, Page Accuracy, Quote Exactness, duplicate rate после повторной индексации = 0 | `artifacts/benchmarks/.../evidence_registry.json` |
| Phase 3 Fact/Event Registry | тот же набор + gold facts/events/mentions | Fact P/R/F1, Fact Provenance Accuracy, Event P/R/F1, Over/Under-Merge Rate | `fact_event.json` |
| Phase 4 Dispute Analyzer | кейсы с явным спором/признанием/частичным признанием | Dispute P/R/F1, False Non-Disputed Rate | `disputes.json` |
| Phase 5 Contradiction Detector | кейсы с date/amount/id/semantic противоречиями | Contradiction P/R, False Positive Rate | `contradictions.json` |
| Phase 6 Map-Reduce | 1 малый + 1 «большой» синтетически собранный пакет (локально) | Processing Time, Peak RAM, Failure Rate, Recovery Time, duplicate entities after rerun = 0 | `map_reduce_perf.json` |
| Phase 7 Unified Case Representation | сборка пакета из Registry на тех же кейсах | schema validity, link integrity, version reproducibility, export completeness | `case_package_validation.json` |

MVP-gate для выхода из фазы: unit+integration тесты фазы зелёные + MVP benchmark без регрессии относительно зафиксированного baseline (для Phase 2 baseline = ручная/фикстурная проверка; для Phase 3+ baseline = предыдущая фаза).

### 5.2. Полный benchmark (§20)

- Gold dataset: минимум 20–30 кейсов для устойчивых выводов, стратификация по типам (договор/поставка/услуги/процессуальные споры/противоречивые даты-суммы/неполные материалы).
- Обязательные split’ы: `dev` (до 30%, только для отладки инструментов) и `holdout` (>=70%, неизменный).
- Полный набор метрик §20.3 по всем слоям + performance на CPU 8 GB и RTX 3050 профилях.
- Baselines A–E и ablation A–H выполнены по протоколу §3.3.
- Human review для drafting-качества: отдельная рубрика (полнота, обоснованность, отсутствие выдумок, корректность ссылок) с двойной оценкой спорных кейсов.

---

## 6. Команды/скрипты (план, не реализация) и формат результатов

### 6.1. Планируемые команды (не выполнять до реализации runner)

```powershell
# 1) Проверка схемы gold dataset (планируемый скрипт)
cd backend
.\.venv\Scripts\python.exe -m scripts.benchmarks.validate_gold --dataset ..\benchmarks\gold\v1

# 2) Smoke benchmark на MVP (mock/cpu, без Ollama/GPU)
.\.venv\Scripts\python.exe -m scripts.benchmarks.run_benchmark --dataset ..\benchmarks\gold\v1 --split dev --variant A --mode mock --out ..\artifacts\benchmarks

# 3) Baseline A (текущий pipeline) на holdout
.\.venv\Scripts\python.exe -m scripts.benchmarks.run_benchmark --dataset ..\benchmarks\gold\v1 --split holdout --variant A --mode runtime --out ..\artifacts\benchmarks

# 4) Ablation (один фактор за раз)
.\.venv\Scripts\python.exe -m scripts.benchmarks.run_benchmark --dataset ..\benchmarks\gold\v1 --split holdout --variant B --mode runtime --out ..\artifacts\benchmarks

# 5) Сравнение прогонов
.\.venv\Scripts\python.exe -m scripts.benchmarks.compare_runs --base ..\artifacts\benchmarks\<A_run> --candidate ..\artifacts\benchmarks\<B_run>

# 6) Агрегация существующих draft run metrics (адаптер к текущему формату)
.\.venv\Scripts\python.exe -m scripts.benchmarks.collect_run_metrics --in ..\storage\run_metrics --out ..\artifacts\benchmarks\draft_runs_summary.json
```

Примечания: имена `scripts.benchmarks.*` — планируемые; фактических модулей в репозитории сейчас нет (не создавать в этой задаче). Существующие скрипты (`scripts/eval_harness.py`, `scripts/eval_draft.py`, `scripts/verification_benchmark.py`, `scripts/kaggle/compare_evals.py`) использовать как референс по форматам/CLI-паттернам, не подменяя ими §20 benchmark.

### 6.2. Формат результатов

`metrics.json` (машиночитаемый):

```json
{
  "run_id": "...",
  "benchmark_version": "gold-v1",
  "dataset_version": "v1",
  "variant": "A",
  "split": "holdout",
  "metrics": {
    "fact_precision": {"value": null, "numerator": 0, "denominator": 0, "unit": "fact", "note": "not measured"}
  },
  "counts": {},
  "config": {"model": {}, "retrieval": {}, "flags": {}},
  "environment": {"hardware": {}, "os": ""}
}
```

`metrics.md` — человекочитаемая таблица (аналогично `format_metrics()` в `backend/app/llm/generation_metrics.py`, но с полями `unit/denominator/dataset_version`).

`cases/<case_id>/score.json` — per-case breakdown по всем метрикам с ID ошибочных/пропущенных сущностей (без сырых текстов документов).

---

## 7. Критерии pass/fail и защита от подгонки

### 7.1. Pass/fail

| Уровень | Критерий pass | Fail |
|---|---|---|
| Schema/contract | Gold dataset проходит валидацию схемы; все обязательные поля §20.1 присутствуют | Отсутствует поле, span вне документа, дубликат ID |
| Provenance | Для FACT/EVIDENCE/EVENT/DISPUTE/CONTRADICTION нет записей без source reference; `Source Span Accuracy` и `Quote Exactness` измерены | Любое существенное утверждение без источника в final annotations или prediction |
| Regression (MVP) | Ключевые метрики не хуже baseline более чем на согласованный допуск (по умолчанию: 0% для safety/provenance, <=2% abs для quality-метрик при том же dataset) | Падение ниже допуска или рост false non-disputed / unsupported claims |
| Baseline promotion | Улучшение подтверждено на holdout, N>=3 (для LLM), одинаковый dataset/config except factor | Улучшение только на dev или при одновременной смене нескольких факторов |
| Performance (RTX 3050) | В пределах бюджета профиля (см. §8); нет OOM/неконтролируемого падения | OOM, failure rate выше порога, отсутствие recovery evidence для Phase 6 |

### 7.2. Защита от подгонки

- Фиксированный `holdout` split: не использовать для настройки промптов/правил/порогов.
- `dev` split допускается только для отладки runner/схемы и локальной диагностики; улучшения, найденные на dev, подтверждать на holdout.
- Версионировать dataset (`manifest.json`: version, hash, case list, rules_version).
- Версионировать правила matching/normalization (`matcher_version`, `normalization_version`).
- Запрет LLM-as-gold: LLM может генерировать candidate annotations, но финальный статус только после human adjudication.
- Любой benchmark-отчёт содержит конфиг, код-ревизию, dataset version, hardware, seed; отчёт без этих полей считается неполным.
- Не сравнивать прогоны с разными denominators/units; в отчёте печатать n/d.
- Изменение prompts/модели/retrieval/данных — отдельные прогоны с отдельными run_id.
- Для статистических выводов при малом N фиксировать raw per-case результаты и не делать вывод «лучше» без CI/допуска.

---

## 8. Риски и ограничения (CPU 8 GB / RTX 3050 / local-only)

| Риск | Влияние | Митигация (план) |
|---|---|---|
| CPU 8 GB (dev) | OOM/долгие прогоны, невозможно гонять реальные LLM E2E | Dev-прогоны только mock/deterministic/unit; полный LLM benchmark — на RTX 3050 профиле; лимит размера кейса для smoke |
| RTX 3050 (ограниченный VRAM) | Truncation/таймауты/нестабильность | Фиксировать `num_ctx/num_predict`, Peak VRAM, truncation/empty rates (уже есть поля в `generation_metrics.py`); small-batch, sequential runs |
| Local-only (ТЗ §22, AGENTS) | Нет облачных моделей/судей | Все eval локально; human adjudication локально; запрет внешнего egress в benchmark-скриптах |
| PII в материалах/цитатах | Утечка через артефакты/логи | Не писать raw тексты документов в run artifacts; хранить IDs/spans/хэши; проверка логов/артефактов на PII перед расширением |
| Нет gold dataset §20.1 | Нельзя честно считать P/R/F1 для case-intelligence | Сначала schema + pilot 3–5 кейсов (MVP), потом расширение до 20–30 |
| Нет компонентов Phase 2–11 | Нечего мерить для B–E/A–H | Benchmark runner вводить по фазам; baseline A фиксировать до включения новых компонентов |
| Два оркестратора (`draft_orchestrator/*` и `orchestrator/*`) | Разные runtime-пути дают несравнимые результаты | В каждом run фиксировать entrypoint (`draft_service`/`orchestrator`/API) и не сравнивать разные пути как один baseline (`docs/audit/INTEGRATION_RISKS.md`) |
| Нестабильность LLM | Шум в метриках | N>=3, фиксированный seed/params, bootstrap CI, отчёт stddev |
| Смешение units/denominators | Ложные выводы | Обязательные `unit/numerator/denominator` в каждом metric record (ТЗ §20.4) |
| Перегрузка субагентов/провайдера при сборе данных | Rate limit, неполные артефакты | Не запускать параллельные массовые прогоны; соблюдать лимит проекта (<=8 субагентов, пауза после rate limit) |

---

## Краткое резюме

- В репозитории есть **частичный** контур draft-run метрик (`backend/app/llm/generation_metrics.py`, `backend/app/llm/run_metrics.py`) и разрозненные eval-скрипты/артефакты (`scripts/eval_*`, `scripts/verification_benchmark.py`, `artifacts/v5-v7`, `artifacts/eval/deepseek_quality.json`), но **нет** формального gold dataset по ТЗ §20.1, **нет** benchmark runner по §20.3–20.4, **нет** подтверждённых baselines A–E и ablation A–H.
- Целевые case-intelligence компоненты Phase 2–11 (Evidence/Fact/Event/Dispute/Contradiction/Map-Reduce/Unified Case Representation/Shadow) по аудитам не найдены, поэтому полный §20 benchmark можно выполнять только по мере появления этих фаз.
- Практический следующий шаг: зафиксировать schema gold v1 + validator + pilot-набор (3–5 кейсов) с provenance spans/adjudication/PII-правилами, затем внедрить benchmark runner, который расширяет текущий `run_metrics`-подход (JSON/MD, `n/a` при нулевом знаменателе, без текстов документов) и считает baseline A на фиксированном holdout.