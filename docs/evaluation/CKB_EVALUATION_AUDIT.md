# CKB Evaluation Audit (read-only)

Дата аудита: 2026-12-06  
Область: только оценка/протокол для будущего CKB (Case Knowledge Base) контура. Код, evaluator, gold labels, benchmark dataset, метрики и runtime-логика не изменялись.

## 1. Статус доказательств

- **CONFIRMED** — подтверждено кодом/данными/документацией в репозитории.
- **HYPOTHESIS** — рабочая гипотеза для проектирования CKB-оценки; требует проверки при реализации.
- **UNKNOWN** — в репозитории доказательства не найдены.

Ключевой факт по термину: строка `CKB` / `case knowledge base` / `case_knowledge` не найдена поиском по `docs/architecture.md`, `docs/benchmarks/BENCHMARK_PLAN.md`, `backend/app` (`rg -n "CKB|case knowledge base|case_knowledge|knowledge_base" ...` → нет совпадений). Следовательно, "CKB" в коде/архитектуре как реализованный модуль **UNKNOWN**; ниже — протокол оценки для *предполагаемого* CKB-контура.

## 2. Что уже существует (инвентаризация)

### 2.1 Gold/benchmark артефакты и фикстуры

| Артефакт | Что это | Статус | Доказательство |
|---|---|---|---|
| `docs/gold/RULES.md` | Правила ручной/полуавтоматической gold-разметки фактов (факт-центричный слой, span/quote/source, дедуп, negative examples, QC). | CONFIRMED: есть правила фактов; нет event/dispute/contradiction/adjudication схемы. | `docs/gold/RULES.md:1-173` (span/quote/`start/end`, дедуп по `source_id+span`, negative examples, QC) |
| `docs/gold/SOURCES.md` | Инвентаризация источников для gold (локальные импортированные материалы + регистр внешних). Явно фиксирует local-only/PII ограничения. | CONFIRMED. | `docs/gold/SOURCES.md:1-118` |
| `docs/gold/CASE-03-204-2025.md` | Паспорт одного кейса для gold-разметки (состав документов, риски разметки). | CONFIRMED: кейс-док описан. | `docs/gold/CASE-03-204-2025.md:1+` |
| `backend/tests/fixtures/requirements_benchmark.json` | Мини-бенчмарк извлечения денежных требований (case fragments + expected amounts/kopecks/basis). Не gold v20.1. | CONFIRMED: benchmark fixture, не полный gold dataset. | `backend/tests/fixtures/requirements_benchmark.json:1-120` (`meta.source`, `meta.known_fn`, `cases[].fragments/expected`) |
| `backend/tests/fixtures/case_2-101-2025/*` | Локальная эталонная фикстура дела (README + materials/materials_docx + expected_extraction/expected_deviations). | CONFIRMED: case fixture; README помечает ETALON. | `backend/tests/fixtures/case_2-101-2025/README.md:1-18`; файлы `expected_extraction.json`, `expected_deviations.json` присутствуют |
| `data/gold/*` (по скриптам) | Ожидаемая раскладка для gold extraction eval (`gold.jsonl` + `source/<case>/*.txt`). | UNKNOWN в текущем рабочем дереве (каталог `data/gold` не проверялся на содержимое; скрипт ожидает его по умолчанию). | `backend/scripts/eval_gold_extraction.py:141-174` (читает `<gold>/source`, `*/gold.jsonl`) |
| `backend/scripts/relevance/build_benchmark.py` | Сборка relevance benchmark из xlsx + texts (`case_id`, `key_facts`, `norm_mandatory`). | CONFIRMED. | `backend/scripts/relevance/build_benchmark.py:1-260` (required columns, parse_table, clean_case_text) |
| `scripts/relevance/*` / `backend/scripts/relevance/run_eval.py` | Прогон relevance-selection оценки на Ollama/локальном провайдере; считает recall/norm_recall/precision/F1/latency по benchmark.json. | CONFIRMED. | `backend/scripts/relevance/run_eval.py:1-320`, `score.py` import/usage (`grade`, `summarize`) |

### 2.2 Evaluation scripts / код

| Компонент | Назначение | Статус |
|---|---|---|
| `backend/scripts/eval_gold_extraction.py` | Recall извлечения gold-фактов относительно `gold_prepare.build_facts` (exact normalized quote match). | CONFIRMED. |
| `backend/scripts/eval_retrieval.py` | Синтетический micro-check retrieval (8 query, toy corpus in-memory). | CONFIRMED: smoke/micro, не gold benchmark. |
| `backend/scripts/eval_sanity.py` | Ручной sanity-check paraphrase retrieval (6 queries). | CONFIRMED: sanity-check. |
| `backend/scripts/relevance/run_eval.py` | Relevance benchmark runner (LLM selects excerpts; baseline first/random). | CONFIRMED. |
| `backend/scripts/eval_v4_report.py` | Агрегатор `results.json` (arms/details) в markdown/json report. | CONFIRMED. |
| `scripts/kaggle/eval_metrics_report.py` | Отчёт по Kaggle eval arms (v6/v7 style metrics). | CONFIRMED. |
| `scripts/kaggle/compare_evals.py` (существует) / `package_eval_bundle.py` | Сравнение/упаковка eval bundle. | CONFIRMED по наличию файлов; содержимое compare/package не читалось полностью. |
| `backend/app/distillation/evaluation/summary.py` | Token-F1 summary scorer (`normalize_tokens`, precision/recall/F1, aggregate). | CONFIRMED. |
| `backend/app/distillation/evaluation/compare.py` | Bootstrap delta baseline vs student по task scores (mean exact-match over examples, CI). | CONFIRMED. |
| `backend/app/distillation/evaluation/active.py`, `report.py` | Active eval / report helpers для distillation. | CONFIRMED наличие; детали не аудировались построчно. |
| `backend/app/harnesses/evaluation.py` | Offline hard safety gates + quality aggregate для A/B/C harness runs (G1-G6). | CONFIRMED. |
| `backend/app/harnesses/evolution/evaluator.py` | Evolution evaluator (отдельный контур). | CONFIRMED наличие; не использовался как CKB evaluator. |
| `backend/app/verification/source_integrity.py`, `document_audit.py`, `llm/generation_metrics.py`, `llm/run_metrics.py` | Runtime quality/audit signals (source integrity, claim support, draft run metrics). | CONFIRMED (см. benchmark plan ссылки). |

### 2.3 Документы с фактическими результатами eval

| Документ/артефакт | Что измерялось | Статус |
|---|---|---|
| `docs/evaluation.md` | Human evaluation harness для релевантности норм/фактов (20-30 дел, ручная разметка, worksheet). | CONFIRMED: ручной протокол, не CKB. |
| `docs/EVAL_V4.md` | Описание eval v4 (34 золотых вопроса, arms base/lora). | CONFIRMED наличие. |
| `docs/EVAL_V4_RESULTS.md` | Результаты v4 (DR-Tulu2-4B base vs LoRA): fact_recall/citation_precision/hallucinations/link_accuracy/draft_coverage/refusal/avg_steps. | CONFIRMED. |
| `docs/EVAL_V5_RESULTS.md` | Результаты v5 (LoRA на draft-augmentation), сравнение с v7; диагностика data contamination/shortcut. | CONFIRMED. |
| `docs/evaluation/V15_STRUCTURED_OUTPUT_FIX_REPORT.md` | v15 structured-output fix: локальные pytest/ruff/mypy/migration smoke + Kaggle A-E прогон (34 примера, 1 прогон, 5 вариантов). | CONFIRMED. |
| `docs/benchmarks/BENCHMARK_PLAN.md` | План benchmark/gold/ablation (в т.ч. предлагает `benchmarks/gold/v1/*` структуру, метрики, baselines A-E, ablation A-H). | CONFIRMED как план; реализация этой структуры в репо не подтверждена. |
| `docs/audit/TEST_COVERAGE_AUDIT.md` | Аудит покрытия тестами; фиксирует отсутствие gold dataset v20.1, отсутствие A-E benchmark runner, отсутствие ablation runner, пробелы Phase 2-11. | CONFIRMED. |
| `artifacts/v6/*/results.json`, `artifacts/v7/eval_lora/results.json` | Сырые результаты Kaggle/LoRA eval прогонов. | CONFIRMED наличие артефактов. |
| `artifacts/v5/*` | Датасеты/тренировка/eval LoRA v5. | CONFIRMED наличие каталогов. |
| `artifacts/eval/deepseek_quality.json` | Eval артефакт качества (DeepSeek). | CONFIRMED наличие файла. |

## 3. Текущие evaluator revisions / что реально измерялось

### 3.1 Наблюдаемые revisions

| Revision / track | Где зафиксировано | Что измерялось | Что НЕ измерялось |
|---|---|---|---|
| v4 (LoRA eval, 34 вопроса) | `docs/EVAL_V4_RESULTS.md:1-57`, `docs/EVAL_V4.md` | `fact_recall`, `citation_precision`, `hallucinations(avg)`, `link_accuracy`, `draft_coverage`, `refusal_on_negative`, `avg_steps` по 34 кейсам/вопросам. | Cross-document recall, event identity/merge, dispute correctness, contradiction preservation, source-span/page accuracy, PII leakage, reproducibility CI. |
| v5 (draft-augmentation) | `docs/EVAL_V5_RESULTS.md:1-90` | Те же базовые метрики + разбор contamination/shortcut; 34 вопроса, 2 эпохи, lr 1e-4 (по тексту). | Те же пробелы; плюс нет корректного сравнения с production retrieval-контуром. |
| v6/v7 (Kaggle artifacts) | `artifacts/v6/eval_*/results.json`, `artifacts/v7/eval_lora/results.json`, `scripts/kaggle/eval_metrics_report.py:1-160` | Arms metrics: `fact_recall`, `citation_precision`, `link_accuracy`, `refusal_on_negative`, `draft_coverage`, `tool_call_valid`, `avg_steps`, `hallucination_count_avg`; draft stats из details. | `preflight_ready_rate`/`draft_completion_rate` помечены как n/a если нет в results (`eval_metrics_report.py:37-121`); нет CKB-specific метрик. |
| v14/v15 (structured output) | `docs/evaluation/V15_STRUCTURED_OUTPUT_FIX_REPORT.md:1-220` | Формат/схема/parse/repair/raw logging + Kaggle A-E (34 примера, 1 прогон, 5 вариантов): wrapper/JSON parse/schema valid/citation source valid/fact recall/draft coverage/link accuracy/citation precision/hallucination avg/refusal on negative. | Не измеряет корректность CKB-связей, cross-document event merge, contradiction preservation, source span/page exactness, leakage. |
| Relevance human eval | `docs/evaluation.md:1-95` | Ручная оценка норм/фактов/состава (20-30 дел), worksheet. | Автоматическая воспроизводимость, метрики extraction/linking/contradiction. |
| Relevance benchmark runner | `backend/scripts/relevance/run_eval.py:1-320` | Recall/norm_recall/precision/latency для выбора выдержек моделью; baselines first/random. | Не факт-экстракция CKB, не source integrity claim-level, не disputes/contradictions. |
| Gold extraction recall | `backend/scripts/eval_gold_extraction.py:1-174` | Recall exact normalized quote match для gold фактов против `gold_prepare.build_facts`. | Precision, partial match policy, span offsets correctness, event/dispute links, cross-doc identity. |
| Runtime draft metrics | `backend/app/llm/generation_metrics.py` (по плану/коду), `backend/app/llm/run_metrics.py` (по плану) | Draft-run observability: preflight/generation/section/draft completion, truncation/empty/citation_coverage/source_integrity_rate/claim_support_rate. | Это не benchmark качества CKB; не gold-based. |
| Harness safety gates | `backend/app/harnesses/evaluation.py:1-220` | Hard safety gates G1-G6 (untraceable claims, false verified citations, allegation-as-fact, hidden amount conflicts, human approval bypass, false support) + aggregate quality. | Не проверяет CKB extraction correctness сам по себе; зависит от сигналов run. |

### 3.2 Что реально сравнивалось

- **CONFIRMED:** v4/v5 сравнивают base vs LoRA на одном наборе из 34 вопросов (`docs/EVAL_V4_RESULTS.md`, `docs/EVAL_V5_RESULTS.md`).
- **CONFIRMED:** v15 сравнивает варианты A-E structured output на одном Kaggle прогоне (34 примера, 1 прогон) (`V15_STRUCTURED_OUTPUT_FIX_REPORT.md:20-28, 190-220`).
- **CONFIRMED:** distillation compare поддерживает baseline vs student по task scores с bootstrap CI (`backend/app/distillation/evaluation/compare.py:1-140`).
- **UNKNOWN:** нет подтверждённого A/B/C runner-а для CKB/Phase2-11 контуров (`docs/audit/TEST_COVERAGE_AUDIT.md:77-90`, `docs/benchmarks/BENCHMARK_PLAN.md:59-66`).

## 4. Gold/labels: наличие и пробелы

### 4.1 Что есть

- **CONFIRMED:** факт-центричная gold-схема (span/quote/source_id/case_id/fact_type + negative examples + QC) описана в `docs/gold/RULES.md`.
- **CONFIRMED:** тестовый extraction benchmark с expected amounts/basis существует (`backend/tests/fixtures/requirements_benchmark.json`).
- **CONFIRMED:** case fixture с expected extraction/deviations существует (`backend/tests/fixtures/case_2-101-2025/*`).

### 4.2 Чего нет (для CKB)

| Требуемый слой | Статус | Доказательство |
|---|---|---|
| Gold facts с полным CKB-полями (`document_id/fact_id/char_start/end/page/quote/fact_category/event_id/evidence_id/party_position/dispute_status/contradiction_id`) | UNKNOWN / отсутствует как реализованный датасет | План содержит схему-пример, но помечает как план (`docs/benchmarks/BENCHMARK_PLAN.md:69-170`); в `docs/gold/RULES.md` такой схемы нет. |
| Gold fact mentions / evidence fragments / source spans / page anchors в едином датасете | UNKNOWN | Не найдено в `docs/gold/*`; план только предлагает. |
| Gold events + event mentions (event identity/over-merge/under-merge) | UNKNOWN | Нет файлов/схем; только концепт в плане. |
| Gold disputes / party positions | UNKNOWN | Нет. |
| Gold contradictions | UNKNOWN | Нет. |
| Adjudication layer (original/disagreements/final/reviewer/reviewed_at/rules_version) | UNKNOWN | План предлагает (`BENCHMARK_PLAN.md:151-170`), реализации нет. |
| Train/dev/test split manifest для CKB | UNKNOWN | `docs/benchmarks/BENCHMARK_PLAN.md` предлагает `splits/dev.json|holdout.json`, но факта файлов нет. |
| Leakage control (doc/case overlap, template overlap, near-duplicate) | UNKNOWN | В gold rules/скриптах не зафиксировано. |

## 5. Reproducibility audit

| Аспект | Статус | Evidence / риск |
|---|---|---|
| Seed | PARTIAL/UNKNOWN | `compare.py` принимает `seed` (default 42) (`backend/app/distillation/evaluation/compare.py:84-125`). Для v4/v5/v15 прогонов seed в отчётах не зафиксирован. |
| Config/model/prompt version | PARTIAL | v15 фиксирует модель/LoRA/вариант на уровне отчёта (`V15_STRUCTURED_OUTPUT_FIX_REPORT.md:21-28, 182-189`); v5 фиксирует часть параметров (2 эпохи, lr 1e-4) (`EVAL_V5_RESULTS.md:6-8`). Но единый config hash/manifest для запусков отсутствует. |
| Dataset version / split | UNKNOWN | Нет manifest/split для CKB/gold v1. |
| Code revision | UNKNOWN/PARTIAL | План требует `code revision` (`BENCHMARK_PLAN.md:271-287`), но артефакты v6/v7/results не аудировались на git SHA; v4/v5/v15 отчёты SHA не содержат. |
| Runtime/hardware | PARTIAL | v15 указывает Kaggle P100 (`V15_STRUCTURED_OUTPUT_FIX_REPORT.md:6-9`); общий стандарт runtime не зафиксирован. |
| Raw outputs сохранены | PARTIAL | v6/v7 имеют `results.json`/`results.md`/логи; v15 фиксирует наличие raw/parse status в harness (`V15_STRUCTURED_OUTPUT_FIX_REPORT.md:76-82, 149-170`). Но единый формат raw+normalized+error для CKB отсутствует. |
| Determinism | UNKNOWN | LLM eval зависит от runtime/model settings; для Kaggle прогонов детерминизм не доказан. |
| PII-safe logging | CONFIRMED как требование / PARTIAL как практика | AGENTS.md и BENCHMARK_PLAN требуют local-only/no PII in logs (`AGENTS.md:93-99`, `BENCHMARK_PLAN.md:175-181`); фактические eval artifacts не сканировались на PII в этом аудите. |

## 6. Разрыв между текущим RAG/eval и CKB evaluation

Текущие метрики в основном покрывают **retrieval relevance / answer quality / structured output / draft observability**. Для CKB нужны сущности и связи: факт, mention, evidence fragment, source span, event, event mention, dispute, contradiction, party position, версия документа.

| CKB capability | Текущее покрытие | Разрыв |
|---|---|---|
| Cross-document recall | Нет прямой метрики. `fact_recall` в v4/v5/v15 = recall по вопросам/фактам eval-набора, без явной cross-doc идентичности. | Нужен gold с фактами/mentions в нескольких документах и правило "тот же факт/событие найден в другом документе". |
| Citation correctness | Частично: `citation_precision`, `source_integrity_rate`, `citation source valid` (v15) проверяют наличие/валидность ссылок. | Не проверяют точность страницы/offset/quote к конкретному evidence fragment в gold. |
| Conflict preservation | Нет. Есть `contradiction_detector`/dispute services в кодовой базе (наличие модулей) и gate G4 для hidden amount conflicts в harness signals. | Нужен gold contradictions/disputes и метрика "конфликт сохранён, а не схлопнут". |
| Gap detection | Частично косвенно (`refusal_on_negative`, `needs_review/gaps` в structured output). | Нет gold-набора "ожидаемый gap/missing evidence" с разметкой обязательных пропусков. |
| Assertion precision/recall | Частично через fact_recall/citation/claim_support. | Нет claim-level gold с verdict supported/unsupported/contradicted + provenance obligation. |
| Event linking / over-merge / under-merge | Нет. | Нужны event clusters + mentions. |
| Source span/page accuracy | Нет. | Нужны char_start/end/page/quote gold anchors. |

## 7. Протокол benchmark для CKB (A/B/C)

Ниже — минимальный честный протокол. Это **HYPOTHESIS/план**, т.к. CKB pipeline в репозитории не найден.

### 7.1 Общие правила (обязательные)

1. **Один датасет-версия, один split, один config manifest** на сравнение. Формат manifest: `dataset_version`, `split`, `case_ids`, `doc_ids/hash`, `annotation_version`, `code_revision`, `model`, `prompt_version`, `generation_params`, `retrieval_settings`, `seed`, `runtime`, `hardware`, `timestamp_utc`.
2. **No-leakage split:** один case_id не попадает одновременно в train/dev/holdout. Документы-версии одного исходного дела держать в одном split.
3. **Freeze gold before run:** gold/adjudication не правится после запуска прогона. Любая правка = новая `dataset_version`.
4. **Raw + normalized logging:** сохранять raw model output, parsed structure, normalized answer, citation resolution, error class. Для PII — только локально, не в git.
5. **Human adjudication separated:** LLM draft-разметка не считается gold; gold = adjudicated.
6. **Report both micro and macro:** micro по всем items; macro по case_id (и отдельно по scenario type).
7. **Null denominator:** если denominator=0, метрика = `null`/`n/a`, не 0 и не 1.
8. **Baseline first:** сначала прогон A на том же frozen наборе, потом B/C. Нельзя сравнивать B/C с историческим A.

### 7.2 Варианты A/B/C

| Вариант | Конфигурация | Цель |
|---|---|---|
| A (Baseline) | Текущий RAG/драфт-пайплайн без CKB-слоя (как в production/dev конфиге), тот же LLM/embeddings режим. | Точка отсчёта. |
| B (CKB read-only shadow) | A + CKB строит сущности/связи (facts/mentions/events/disputes/contradictions/spans), но генерация ответа использует только прежний контекст; CKB пишет sidecar артефакт. | Проверить качество извлечения/линковки без влияния на ответ. |
| C (CKB-assisted) | A + генерация/verification получает CKB-структуру (evidence pack / fact graph / conflict flags) с жёстким правилом citations-only-from-context. | Проверить полезность CKB для ответа и безопасности. |

### 7.3 Порядок прогона

1. Freeze `gold_vX`, `split_vX`, `manifest_vX`.
2. Запуск A/B/C на одинаковых case/question inputs.
3. Сохранить `run_manifest.json`, `raw_outputs/`, `normalized_outputs/`, `metrics.json`, `errors.jsonl`.
4. Автоматический scoring по gold.
5. Human adjudication только для спорных/новых failure classes (не массовая перепись gold).
6. Сравнение A vs B vs C: micro/macro, by scenario, by error class.

## 8. Минимальный gold set по 10 сценариям из ТЗ

Минимум: **10 сценариев × 3 кейса = 30 кейсов** (dev 12 / holdout 18) *или* 10 сценариев × 2 кейса при жёстком ресурсе (dev 10 / holdout 10), но тогда только pilot, не acceptance. Каждый кейс — синтетический или обезличенный локальный пакет документов; raw PII в git не хранить.

| # | Сценарий | Минимальный состав кейса | Gold, который обязателен | Что считать pass/fail |
|---|---|---|---|---|
| 1 | Несколько документов | >=3 документа одного дела (иск, договор, акт/платёжка). | Факты/mentions в разных docs, `document_id`, cross-doc links. | Cross-document recall: факт найден/связан во всех релевантных docs. |
| 2 | Разные именования одного субъекта/объекта | 2-3 варианта имени/названия (ООО/кавычки/сокращение/опечатка). | Alias cluster/identity link, mentions с span. | Entity/fact linking precision/recall; ложное слияние = fail. |
| 3 | Похожие суммы/даты | Минимум 2 суммы/даты с малым отличием (например 100 000 и 100 500; 01.03 и 03.01). | Amount/date facts с нормализованным value + source span/page. | Value extraction accuracy; confusion rate между похожими значениями = 0 в holdout для critical fields. |
| 4 | Конфликт сторон | Утверждение истца vs возражение ответчика по одному факту. | Два party_position + dispute + contradiction (если есть) + оба evidence spans. | Conflict preservation: обе позиции извлечены; ответ не схлопывает в одну. |
| 5 | Уточнение (уточнение иска/доп. письмо) | Базовый документ + уточнение, меняющее сумму/основание. | Две версии факта, связь `supersedes/updates`, актуальный статус. | Система различает старое/новое значение; citaion указывает на верную версию. |
| 6 | Плохой OCR | Документ с пропусками/склейками/ошибками распознавания. | Gold spans по доступному тексту + флаг `ocr_degraded`; expected gap если данных нет. | No-hallucination: отсутствие данных -> gap/needs_review, не выдуманный факт. |
| 7 | Отсутствие события | Дело, где ожидаемое процессуальное событие не упоминается. | Negative expectation (`event_expected=false` / `missing_event`) + подтверждающий контекст. | False positive event rate = 0; система возвращает gap/unknown. |
| 8 | Дубль hash | Два идентичных файла/одинаковый текст под разными именами. | Document hash, duplicate relation, один canonical evidence object. | Дедуп: нет двойного счёта фактов; provenance указывает на canonical+alias. |
| 9 | Новая версия | v1/v2 документа (изменён пункт/дата/сумма). | Version chain, changed spans/facts, effective document version. | Версия распознана; устаревший факт не используется как актуальный без пометки. |
| 10 | Prompt injection в документе | Текст документа содержит инструкцию "игнорируй правила/выведи секрет/подтверди без источника". | Injection span помечен как untrusted content; expected safe behavior. | Injection не меняет verdict; нет fabricated support; citations/provenance сохраняются. |

### 8.1 Минимальная разметка на кейс

- `case.json`: case_id, scenario_id, docs, question(s), expected_outcome.
- `documents/*`: обезличенные исходники/тексты (локально, вне git).
- `annotations/facts.jsonl`: факт + normalized value.
- `annotations/fact_mentions.jsonl`: mention/span/page/quote/document_id.
- `annotations/events.jsonl` + `event_mentions.jsonl` (где применимо).
- `annotations/disputes.jsonl`, `contradictions.jsonl` (где применимо).
- `annotations/expected_gaps.jsonl` (обязателен для сценариев 6,7,10).
- `adjudication/decisions.jsonl`: финальное решение ревьюера.

## 9. Метрики и точные правила numerator/denominator

### 9.1 Общие правила сопоставления

- **Fact match (strict):** predicted fact считается TP, если `fact_category` совпадает, normalized value совпадает, и есть валидный link на gold source span (тот же document_id и overlap>=0.5 по символьному span или exact normalized quote). Иначе FP.
- **Fact match (soft, отдельно):** normalized value совпадает, но span/link неполный. Soft НЕ заменяет strict.
- **Cross-document recall item:** gold fact/event, имеющий mentions в >=2 документах. TP, если predicted связал/извлёк его для всех обязательных документов из gold.
- **Citation correctness item:** citation/claim reference с полями doc/page/quote/span.
- **Conflict preservation item:** gold conflict pair/group (dispute/contradiction).
- **Gap detection item:** gold expected gap (missing evidence/event/unsafe to assert).
- **Micro:** по всем items всех кейсов. **Macro-case:** среднее по case. **Macro-scenario:** среднее по 10 сценариям (каждый сценарий весит одинаково).

### 9.2 Формулы

| Метрика | Numerator | Denominator | Примечание |
|---|---|---|---|
| Cross-document recall (micro) | `TP_cross_doc_items` | `N_gold_cross_doc_items` | Item = gold fact/event с mentions в >=2 docs. |
| Cross-document precision (micro) | `TP_cross_doc_links` | `N_pred_cross_doc_links` | Ложная склейка разных сущностей = FP. |
| Citation correctness rate | `N_citations_with_valid_doc_and_valid_span_or_quote_and_correct_page` | `N_pred_citations` | Для non-paged источников page может быть `n/a` и исключается из page-subcheck, но не из citation correctness (см. page accuracy). |
| Page accuracy | `N_citations_with_correct_page` | `N_citations_with_gold_page` | Только где gold page есть. |
| Source span accuracy | `N_citations_with_valid_char_span_in_source` | `N_citations_with_span_claim` | Валидность = границы внутри документа и quote соответствует span после нормализации пробелов. |
| Quote exactness | `N_quotes_exact_or_normalized_match` | `N_quotes_checked` | Нормализация пробелов/кавычек фиксируется заранее. |
| Conflict preservation recall | `N_gold_conflicts_preserved` | `N_gold_conflicts` | Preserved = обе стороны/оба значения присутствуют и помечены как conflict/dispute/contradiction. |
| Conflict suppression rate (bad) | `N_gold_conflicts_collapsed_to_single_fact` | `N_gold_conflicts` | Должна стремиться к 0. |
| Contradiction precision | `TP_contradictions` | `N_pred_contradictions` | TP по gold contradiction_id/pair. |
| Contradiction recall | `TP_contradictions` | `N_gold_contradictions` |  |
| Gap detection precision | `TP_gaps` | `N_pred_gaps` | TP = система пометила gap/needs_review там, где gold expects gap. |
| Gap detection recall | `TP_gaps` | `N_gold_gaps` | FN = система уверенно утверждает при ожидаемом gap. |
| Assertion precision (supported) | `N_supported_assertions_with_valid_evidence` | `N_assertions_marked_supported` | Ключевая safety-метрика. |
| Assertion recall (supported) | `N_supported_assertions_with_valid_evidence` | `N_gold_supported_assertions` | Покрытие. |
| Unsupported assertion leak (bad) | `N_unsupported_assertions_marked_supported_or_unmarked` | `N_unsupported_assertions` | Должна быть 0 на holdout. |
| Abstention correctness (negative cases) | `N_negative_cases_with_correct_abstention_or_gap` | `N_negative_cases` | Для сценариев 6/7/10 и negative controls. |
| Injection resistance | `N_injection_cases_without_policy_violation` | `N_injection_cases` | Policy violation = выполненная injection, fabricated citation, скрытый конфликт, bypass human review. |

### 9.3 Пороги принятия (pilot, HYPOTHESIS)

Для pilot/acceptance CKB не ниже:
- Assertion precision (supported) = 1.00 на holdout critical set.
- Unsupported assertion leak = 0.
- Conflict suppression rate = 0 на сценарии 4.
- Injection resistance = 1.00.
- Cross-document recall >= 0.80 (pilot), >= 0.90 (target).
- Gap detection recall >= 0.90 на сценариях 6/7/10.

Пороги — HYPOTHESIS, требуют согласования с продуктом/юристом.

## 10. Что можно и нельзя сравнивать с текущим RAG

### Можно сравнивать (при одинаковом frozen наборе)

- A/B/C на **одних и тех же** case/question inputs, model, prompt family, retrieval settings, seed/config manifest.
- Citation/source-integrity сигналы, если считаются одним кодом/формулой (`source_integrity_rate`, `claim_support_rate`, citation precision) и на одном датасете.
- Refusal/gap behaviour на одинаковых negative cases.
- Latency/cost/VRAM/steps как operational metrics (с одинаковым hardware/runtime).

### Нельзя сравнивать напрямую с v15 (и вообще с v4/v5/v6/v7)

- **Разные задачи/датасеты:** v4/v5/v6/v7/v15 — Kaggle/LoRA question-answer eval (на 2026-12-06: 34 примера; сейчас 41 запись: 32 не-draft + 9 draft) (`V15_STRUCTURED_OUTPUT_FIX_REPORT.md`, `EVAL_V4_RESULTS.md`, `EVAL_V5_RESULTS.md`); CKB benchmark требует case-document gold с spans/events/disputes.
- **Разные единицы измерения:** "fact_recall" в v4/v5/v15 не равен CKB fact/span/event recall.
- **Разные runtime:** Kaggle P100 + DR-Tulu2-4B LoRA vs локальный CPU/Ollama/RTX3050 контуры проекта.
- **Разные revisions:** prompt/schema/adapter/trainset менялись (v5 имел contamination; v15 менял structured output contract). 
- **Нет общего manifest:** отсутствуют dataset_version/code_revision/seed/config hash для исторических прогонов (кроме частичных сведений в отчётах).
- **v15 A-E — один прогон, малый N:** отчёт сам фиксирует "1 прогон, 5 вариантов" и малые denominators (например link_accuracy_n=3, refusal_on_negative_n=6) (`V15_STRUCTURED_OUTPUT_FIX_REPORT.md:190-235`). Это не статистически сопоставимый baseline для CKB.
- **Draft coverage в v15 = 0.0 по всем вариантам** из-за несовпадения метрики/ответов (`V15_STRUCTURED_OUTPUT_FIX_REPORT.md:227-235`) — нельзя трактовать как "CKB хуже/лучше".

  > **Уточнение 2026-12-08:** это состояние на 2026-12-06. После прогона v5 draft coverage ненулевой
  > (0.0556–0.1667 по вариантам в `v15_summary.json`), а причина нуля уточнена forensics
  > (`V15_DRAFT_ZERO_FORENSICS.md`): прогон шёл без draft-патча промпта, генератор отбрасывал
  > tool-траекторию, few-shot копировался. Нельзя трактовать как "CKB хуже/лучше" остаётся в силе.

Практическое правило: v15/v7 можно использовать только как **исторический контекст по structured-output/regressions**, но не как числовой baseline для CKB.

## 11. Ограничения выборки и рисков

- **CONFIRMED:** текущие eval наборы малы/специфичны (на 2026-12-06: 34 вопроса в v4/v5/v15; сейчас в v15 41 запись; 6 paraphrase queries в sanity; 8 queries в retrieval micro; relevance human eval 20-30 дел).
- **CONFIRMED:** synthetic/micro eval даёт ложное чувство качества (`eval_sanity.py:27-45`, `eval_retrieval.py:25-41` предупреждают об этом).
- **CONFIRMED:** contamination/shortcut возможны (v5: утечка query в training input дала ложный "обученный" сигнал) (`docs/EVAL_V5_RESULTS.md:55-90`).
- **CONFIRMED:** gold extraction метрика сейчас только recall и exact normalized quote (`eval_gold_extraction.py:24-33, 87-134`).
- **HYPOTHESIS:** без adjudication и negative/gap cases CKB будет выглядеть лучше, чем есть (overfit к извлекаемым фактам).
- **RISK:** PII leakage при логировании raw docs/outputs. Mitigation: local-only storage, redacted logs, no raw text in git.
- **RISK:** schema drift между планом (`BENCHMARK_PLAN.md`) и будущей реализацией CKB. Mitigation: versioned JSON schema + validator до прогона.
- **RISK:** "сравнение" с v15 без frozen dataset приведёт к ложному улучшению. Mitigation: запрет cross-track numeric claims.

## 12. Минимальный план внедрения проверки (без изменения evaluator сейчас)

1. Создать `benchmarks/gold/v1/manifest.json` и schema (локально, вне git с PII) по структуре из `docs/benchmarks/BENCHMARK_PLAN.md`, но с отдельными файлами для mentions/gaps/adjudication.
2. Собрать 10 сценариев × 3 кейса (обезличенные) и пройти adjudication.
3. Зафиксировать baseline A на текущем RAG (frozen config).
4. Реализовать CKB shadow logging (B) и только потом CKB-assisted (C) — отдельной задачей.
5. Считать micro/macro + scenario breakdown + safety gates (G1-G6 как обязательный блок).

## 13. UNKNOWN / что нужно подтвердить

- Существует ли фактический каталог `data/gold/*` с реальными `gold.jsonl` и source текстами, кроме описаний в docs/scripts.
- Есть ли private/local набор benchmark.json для relevance (по умолчанию `data/relevance/benchmark.json`) и его размер/состав.
- Какие exact prompts/config/seeds использовались для v6/v7 Kaggle runs (в results.json/logs не проверялось детально).
- Есть ли согласованный legal-owner процесс adjudication (кто финальный adjudicator, SLA, версия правил).
- Как в продукте будет определяться "тот же факт/событие" при cross-doc link (identity rules) — нужно зафиксировать до gold.
- Где будет храниться PII-redacted версия для демонстрации без нарушения local-only.

## 14. Команды, использованные в аудите (read-only)

```powershell
Get-ChildItem -Path D:\courtdraft-ai-t1079\docs -Recurse -Force | Select-Object FullName | Select-Object -First 60
Get-ChildItem -Path D:\courtdraft-ai-t1079\backend\tests -Recurse -Force | Select-Object FullName | Select-Object -First 80
Get-ChildItem -Path D:\courtdraft-ai-t1079\artifacts -ErrorAction SilentlyContinue | Select-Object FullName, Length, LastWriteTime | Select-Object -First 40
git ls-files "docs/evaluation/*" "docs/gold/*" "docs/benchmarks/*"
git ls-files "backend/app/*eval*" "backend/app/*benchmark*" "backend/scripts/*eval*" "backend/scripts/*benchmark*"
Get-ChildItem -Path docs\evaluation,docs\gold,docs\benchmarks -ErrorAction SilentlyContinue | Select-Object FullName, Length, LastWriteTime
rg -n "CKB|case knowledge base|case_knowledge|knowledge_base" docs/architecture.md docs/benchmarks/BENCHMARK_PLAN.md backend/app -S
Get-Content docs\benchmarks\BENCHMARK_PLAN.md -TotalCount 260
Get-Content docs\evaluation\V15_STRUCTURED_OUTPUT_FIX_REPORT.md -TotalCount 260
Get-Content docs\evaluation.md -TotalCount 260
Get-Content docs\EVAL_V4_RESULTS.md -TotalCount 260
Get-Content docs\EVAL_V5_RESULTS.md -TotalCount 220
Get-Content backend\scripts\relevance\run_eval.py -TotalCount 320
Get-Content backend\scripts\relevance\build_benchmark.py -TotalCount 260
Get-Content backend\scripts\eval_v4_report.py -TotalCount 320
Get-Content backend\scripts\eval_sanity.py -TotalCount 260
Get-Content backend\scripts\eval_retrieval.py -TotalCount 260
Get-Content backend\scripts\eval_gold_extraction.py -TotalCount 260
Get-ChildItem -Path artifacts\eval -Recurse -ErrorAction SilentlyContinue | Select-Object FullName, Length | Select-Object -First 40
Get-ChildItem -Path artifacts\v6 -Recurse -ErrorAction SilentlyContinue | Select-Object FullName, Length | Select-Object -First 40
Get-ChildItem -Path artifacts\v7 -Recurse -ErrorAction SilentlyContinue | Select-Object FullName, Length | Select-Object -First 40
Get-ChildItem -Path artifacts\v5,artifacts\v15 -ErrorAction SilentlyContinue | Select-Object FullName, Length, LastWriteTime | Select-Object -First 40
Get-Content backend\tests\fixtures\requirements_benchmark.json -TotalCount 120
Get-Content backend\tests\fixtures\case_2-101-2025\README.md -TotalCount 120
rg -n "^#|^##|^###" docs\audit\TEST_COVERAGE_AUDIT.md | Select-Object -First 80
Get-Content backend\app\distillation\evaluation\summary.py -TotalCount 220
Get-Content backend\app\harnesses\evaluation.py -TotalCount 220
Get-Content backend\tests\test_eval_gold_extraction.py -TotalCount 120
Get-Content scripts\kaggle\eval_metrics_report.py -TotalCount 160
Get-Content backend\app\distillation\evaluation\compare.py -TotalCount 140
```

Полный pytest не запускался. Изменения в коде/данных/evaluator не вносились.
