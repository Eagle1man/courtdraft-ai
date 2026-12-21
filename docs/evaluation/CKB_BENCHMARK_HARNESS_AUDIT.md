# CKB Benchmark Harness Execution Audit (read-only)

Дата: 2026-12-06  
Область: только существующие benchmark/eval harness, артефакты, воспроизводимость и способ добавить A/B/C для CKB.  
Ограничения аудита: код/данные/evaluator не менялись; полный `pytest` не запускался; сеть/git не использовались; PII не фиксировалась.

Статусы: **CONFIRMED** — подтверждено кодом/файлом; **HYPOTHESIS** — правдоподобный вывод, но не доказан запуском; **UNKNOWN** — в репозитории не подтверждено.

Связанный документ: `docs/evaluation/CKB_EVALUATION_AUDIT.md` (gold/labels/метрики/план CKB). Этот отчёт не повторяет gold-set audit, а фокусируется на исполняемости harness.

## 1. Какие benchmark/eval harness реально запускаются локально и offline

| Harness | Команда/точка входа | Offline/локально | Что реально делает | Статус |
|---|---|---|---|---|
| Draft quality eval (pipeline) | `backend\.venv\Scripts\python.exe scripts/eval_draft.py --provider mock --limit N` | CONFIRMED offline/local (mock). `--provider ollama` локально, но требует локальный Ollama. | Берёт кейсы из `data/lora/eval_cases/case-*` (кроме `court_reference.txt` и `*court_findings*`), строит `EvidencePack`, генерирует draft, считает section/usability/unsupported/severe/amount overlap, пишет `data/lora/eval_report.json`. | `scripts/eval_draft.py:18-25,203-307,309-361` |
| Human worksheet harness | `backend\.venv\Scripts\python.exe scripts/eval_harness.py --out data/eval/eval_worksheet.md` | CONFIRMED локально (зависит от локальных кейсов/обработки). Не сетевой по смыслу; фактические внешние вызовы зависят от `build_real_site.process`/настроек. | Читает `data/demo/real/cases/index.json`, прогоняет `build_real_site.process`, сравнивает исход/суд (outcome/amounts/laws) и формирует Markdown-worksheet для ручной оценки. | `scripts/eval_harness.py:1-57,373-449` |
| Verification micro-benchmark | `backend\.venv\Scripts\python.exe scripts\verification_benchmark.py` | CONFIRMED offline/local. | Считает recall/FP по resolution fixtures + микро-проверки amount/jurisdiction; пишет `docs/verification-benchmark-baseline.json`. | `scripts/verification_benchmark.py:1-129` |
| Stage 6 baseline (real-case amount sanity) | `backend\.venv\Scripts\python.exe scripts\stage6_benchmark.py` | HYPOTHESIS local-only, но **не переносимо**: жёсткий путь `C:\Users\diorl\OneDrive\...\20 дел ...`. | Парсит локальные `.md` материалы/решения, строит пары, меряет FP/обнаружение мутации сумм; пишет `artifacts/stage6_dataset.json` и `docs/stage6-baseline.json`. | `scripts/stage6_benchmark.py:21-38,64-155` |
| Stage 7 routing/cache stub | `backend\.venv\Scripts\python.exe scripts\stage7_routing_benchmark.py` | CONFIRMED offline/local. | Не вызывает LLM; использует `SlowStubProvider` + `ResponseCache`, проверяет cache hit/miss и отсутствие лишних provider calls; пишет `docs/stage7-baseline.json`. | `scripts/stage7_routing_benchmark.py:34-170` |
| CD eval (e2e/blocks) | `backend\.venv\Scripts\python.exe scripts\cd_eval.py --mode e2e --provider mock ...` | CONFIRMED для `mock`/локального `ollama` (при доступном Ollama). `openai` **не offline** (нужны ключ/сеть/цены). | `e2e`: `evaluate_case` на `artifacts/cd/synth/cases`, отчёт `report.json/md`. `blocks`: прогон task JSON через LLM по секциям/блокам, token/sequence/citation/amount F1. | `scripts/cd_eval.py:44-175,176-359` |
| DeepSeek quality eval | `backend\.venv\Scripts\python.exe scripts\eval_deepseek_quality.py --limit 1 --budget-rub ...` | **Не offline**. | Реальные вызовы OpenAI-compatible DeepSeek, учёт usage/cost/budget, per-case JSON + `report.json/md` + `budget_ledger.jsonl`. | `scripts/eval_deepseek_quality.py:1-40,74-188,220-307,516-707` |
| Reverify saved A/B artifacts | `backend\.venv\Scripts\python.exe scripts\reverify_artifacts.py --run pipeline=artifacts/ab50-pipeline` | CONFIRMED offline/local (читает сохранённые draft artifacts + локальные кейсы). | Пересобирает `EvidencePack` из локального кейса, пересчитывает `verify_draft/p0/p1` и comparison, **перезаписывает** case JSON на месте. | `scripts/reverify_artifacts.py:1-21,98-159,161-199` |
| Verify one draft artifact | `backend\.venv\Scripts\python.exe scripts\verify_draft_artifact.py <artifact.json> [--json] [--out report.md]` | CONFIRMED offline/local. | Валидирует артефакт, запускает cross-section/source integrity/claim support/metrics, возвращает exit code 0/1/2. | `scripts/verify_draft_artifact.py:1-27,352-520` |
| A/B artifact analyzer | `backend\.venv\Scripts\python.exe scripts\analyze_ab50_artifacts.py --run graphrag=artifacts/...` | CONFIRMED offline/local по сохранённым артефактам. | Пересчитывает P0 (фильтр date-only UNSUPPORTED_CLAIM), citation/amount метрики, агрегаты; пишет markdown/json анализ. | `scripts/analyze_ab50_artifacts.py:1-16,176-357` |
| Gold extraction recall | `cd backend && .venv\Scripts\python.exe scripts/eval_gold_extraction.py --gold ..\data\gold --threshold 0.8` | CONFIRMED local; offline если `data/gold` уже есть. | Считает recall exact normalized quote match по `gold.jsonl` + source texts. | `backend/scripts/eval_gold_extraction.py:12-24,90-174` |
| Retrieval micro/sanity | `cd backend && .venv\Scripts\python.exe scripts/eval_retrieval.py` / `scripts/eval_sanity.py` | CONFIRMED offline/local (in-memory toy corpus). | Smoke-check retrieval, не benchmark качества CKB. | `backend/scripts/eval_retrieval.py:1-66`, `backend/scripts/eval_sanity.py:1-40` |
| Relevance benchmark (LLM) | `cd backend && .venv\Scripts\python.exe scripts/relevance/run_eval.py --cases ... --benchmark ...` | HYPOTHESIS local при Ollama/local provider; сетевой при облачном провайдере. | Генерирует/оценивает выбор релевантных фрагментов (recall/norm_recall/precision/F1/latency). | `backend/scripts/relevance/run_eval.py:1-200` |
| Kaggle/v15 DR-Tulu eval | `python -m eval.eval_drtulu ...` (из `artifacts/eval_bundle`) | **Не CPU-friendly** для реальной модели; оффлайн только при локально доступной модели/данных. Обычно GPU/Kaggle. | Генерация через `RealGenerator`/v15 variants, parse/metrics/report. | `artifacts/eval_bundle/eval/eval_drtulu.py:1-180`, `artifacts/eval_bundle/eval/real_generator.py:58-170`, `artifacts/eval_bundle/eval/v15_variants.py:150-260` |

Команды/результаты аудита (подтверждение наличия): `Get-ChildItem` для `docs/evaluation`, `scripts`, `artifacts/eval_bundle/eval`, `backend/tests` — выполнено (см. сессию). Полный `pytest` не запускался.

## 2. Форматы артефактов, фиксация seed/config/model/prompt, метрики v15

### 2.1 Артефакты (фактические форматы)

- `scripts/eval_draft.py` → `data/lora/eval_report.json`: `{ "провайдер", "модель", "дел", "сводка", "по_делам": [CaseResult...] }`; `CaseResult` включает sections/usable/unsupported/severe/needs_review/operative/court number coverage/errors/notes. CONFIRMED: `scripts/eval_draft.py:300-361`.
- `scripts/eval_deepseek_quality.py` → `out_dir/report.json` + `out_dir/report.md` + `out_dir/cases/<case>.json` + `artifacts/budget_ledger.jsonl` (по умолчанию). `report.json` фиксирует date/cases_dir/model_filter/model_auto/max_tokens/temperature/retries/budget/spent/tokens/cases/calls/prices. CONFIRMED: `scripts/eval_deepseek_quality.py:220-307,516-671`.
- `scripts/cd_eval.py` e2e → `report.json`/`report.md` с `mode/provider/spent_rub/cases/errors/p0/items`; blocks → `tasks/spent_rub/mean_score/results` + таблица по target. CONFIRMED: `scripts/cd_eval.py:176-304`.
- `scripts/reverify_artifacts.py` **мутирует** входные `cases/*.json`, дописывая `verification/comparison/p0/p1/outcome_*`. CONFIRMED: `scripts/reverify_artifacts.py:139-159`.
- `scripts/verify_draft_artifact.py` печатает Markdown или JSON summary (`verdict/review_required/cross_section/source_integrity/claim_support/metrics`), exit code `0=OK`, `1=review required`, `2=input/runtime error`. CONFIRMED: `scripts/verify_draft_artifact.py:352-520`.
- `scripts/verification_benchmark.py` → `docs/verification-benchmark-baseline.json` (`resolution/amounts/jurisdiction`). CONFIRMED: `scripts/verification_benchmark.py:116-129`.
- `scripts/stage6_benchmark.py` → `artifacts/stage6_dataset.json`, `docs/stage6-baseline.json`. CONFIRMED: `scripts/stage6_benchmark.py:90-156`.
- `scripts/stage7_routing_benchmark.py` → `docs/stage7-baseline.json` + stdout JSON. CONFIRMED: `scripts/stage7_routing_benchmark.py:131-170`.
- `scripts/eval_harness.py` → Markdown worksheet (`--out`, default `data/eval/eval_worksheet.md`). CONFIRMED: `scripts/eval_harness.py:41-45,416-449`.
- Gold extraction: JSON report в stdout/`--out` (`cases/total_facts/hit/missed/recall/threshold/passed`). CONFIRMED: `backend/scripts/eval_gold_extraction.py:100-174`.
- Kaggle/v15 bundle: `eval_drtulu.py` сохраняет raw/parse/metrics/results (см. кодовую структуру парсинга/метрик); `metrics_v15.py` возвращает machine-readable dict. CONFIRMED по коду: `artifacts/eval_bundle/eval/eval_drtulu.py:1-120,328-520`, `artifacts/eval_bundle/eval/metrics_v15.py:55-151`.

### 2.2 Фиксация seed/config/model/prompt

| Аспект | Что есть | Пробел |
|---|---|---|
| Seed | `cd_eval` фиксирует seed для sampling (`--seed`, default 42) и передаёт в `random.Random`; distillation `compare.py` имеет `seed` (default 42). | Большинство harness не пишут seed в артефакт; LLM-недетерминизм не закрывается seed'ом. CONFIRMED: `scripts/cd_eval.py:222-227,347-349`; `backend/app/distillation/evaluation/compare.py:84-125`. |
| Config | DeepSeek eval пишет часть runtime config (`model_filter/model_auto/max_tokens/temperature/retries/budget`). v15 фиксирует variant через env `V15_VARIANT/COURTDRAFT_V15_VARIANT`. | Нет общего config-hash/manifest (git SHA, env snapshot, prompt hash, index version). UNKNOWN/пробел. CONFIRMED: `scripts/eval_deepseek_quality.py:539-557`; `artifacts/eval_bundle/eval/v15_variants.py:154-211`. |
| Model | Артефакты часто содержат provider/model (`eval_draft`, `eval_deepseek_quality`, per-section model). | Не везде фиксируется версия весов/квантизация/endpoint digest. CONFIRMED: `scripts/eval_draft.py:346-358`, `scripts/eval_deepseek_quality.py:590-627`. |
| Prompt | v15 имеет явные prompt-format варианты (`baseline/schema/schema_example/constrained/evidence_pack`) и JSON-schema контракт. | Текстовые шаблоны промптов в обычных harness не версионируются в артефакте (нет prompt hash/id). CONFIRMED: `artifacts/eval_bundle/eval/v15_variants.py:63-260`. |
| Dataset/cases | Пути кейсов обычно параметризуются (`--cases`, `--gold`, `--benchmark`). | Нет обязательного manifest с hash списка кейсов/вопросов/split. Пробел. |

### 2.3 Метрики v15 (как в коде)

CONFIRMED (`artifacts/eval_bundle/eval/metrics_v15.py:34-151,326-420`):

- **Format metrics** (`compute_format_metrics`): `wrapper_compliance_rate` (`<answer>...</answer>`), `json_parse_rate`, `schema_valid_rate`, `answer_json_rate`, `citation_presence_rate`, `citation_source_valid_rate` (doc_id/source id присутствует), `non_empty_draft_rate`.
- **Content metrics** (`compute_content_metrics`): `fact_recall` (key_facts/gold_quote в answer/citations), `draft_coverage` (для draft: key_facts покрыты answer/citations/facts/items), `link_accuracy` (link tasks), `citation_precision` (quote/snippet реально найден в doc_text), `hallucination_avg` (missing citations + неподдержанные числа), `refusal_on_negative`.
- **Разделение format/content** (`separate_format_and_content`): возвращает `format`, `content`, `format_ok`, `draft_coverage_positive_is_not_enough` (coverage>0 но format не OK), `interpretation`. Это защита от ложного вывода "coverage вырос = качество выросло" при битом формате.

Дополнительно v15/DR-Tulu eval считает tool/parse/run-level поля (`parse_status`, `finish_reason`, `avg_steps`, citation/hallucination/recall/refusal/link/draft) на уровне eval_drtulu. CONFIRMED: `artifacts/eval_bundle/eval/eval_drtulu.py:56-120,220-520`.

## 3. Как добавить CKB A/B/C (RAG / CKB / RAG+CKB) без изменения production evaluator и формул

CONFIRMED ограничения/точки:

- Production/существующий evaluator для draft quality: `verify_draft(...)` + `p0_reasons/p1_reasons` в `scripts/eval_deepseek_quality.py`/`reverify_artifacts.py`/`analyze_ab50_artifacts.py`; формулы сравнения — `compare_with_reference`/`eval_harness.laws_in/rub_amounts/amount_metrics`. Не менять.
- v15 content/format формулы — `artifacts/eval_bundle/eval/metrics_v15.py` и паритетные функции в `eval_drtulu.py`. Не менять.

HYPOTHESIS (безопасная интеграция, минимальный риск):

1. **Новый harness-раннер** (например `scripts/eval_ckb_ab.py`) вместо правок evaluator. Вход: `--cases-manifest`, `--mode {rag,ckb,rag_ckb}`, `--provider`, `--model`, `--out`, `--seed`, `--limit`.
2. **Единый builder входа** в harness:
   - `rag`: текущий `build_evidence_pack(...)` / текущий retrieval контекст.
   - `ckb`: собирать context из CKB-снапшота (facts/events/disputes/contradictions) в тот же prompt/pack-контракт.
   - `rag_ckb`: конкатенация/merge RAG+CKB с детерминированным порядком и лимитом токенов.
3. **Одинаковый downstream**: один и тот же `generate_draft`/pipeline вызов, затем те же `verify_draft`, те же `p0_reasons`, те же amount/law/outcome сравнения.
4. **Артефакт**: raw generation + normalized answer + evaluator output + mode/config/case_id/question_id/run_id. Не перезаписывать чужие артефакты (в отличие от `reverify_artifacts.py`).
5. **Сравнение**: отдельный aggregator (как `compare_ab.py`/`analyze_ab50_artifacts.py`) читает артефакты и считает дельты; формулы не трогает.

Что нельзя делать: править `app.verification.engine.verify_draft`, `eval_harness.amount_metrics/laws_in`, `metrics_v15.py` формулы, чтобы "подогнать" CKB.

## 4. Как обеспечить одинаковые cases/questions, дедупликацию, micro/macro

### Текущее состояние (CONFIRMED)

- `cd_eval` умеет `--limit`, `--sample`, `--seed`, `--require-amounts`, фильтр веток/targets; но sample/random делает выборку до запуска и пишет только итоговый report. `scripts/cd_eval.py:184-227,347-359`.
- `eval_draft` берёт все `case-*` и сортирует; `--limit` отрезает хвост. `scripts/eval_draft.py:269-275`.
- `eval_deepseek_quality` идёт по `sorted(case-* dirs)` с `--limit` и стопом по бюджету. `scripts/eval_deepseek_quality.py:516-535`.
- `analyze_ab50_artifacts.py` агрегирует micro по суммам счётчиков (`aggregate_citation/amounts`) и macro-подобные per-case поля (`f1` на кейс), но явно не фиксирует dedupe ключ. `scripts/analyze_ab50_artifacts.py:276-357`.
- `metrics_v15.compute_*` усредняет по records/валидным примерам; dedupe по `id` не делает. `artifacts/eval_bundle/eval/metrics_v15.py:80-151,326-420`.

### Требования для CKB A/B/C (HYPOTHESIS, практический контракт)

- **Одинаковые cases/questions**: один frozen manifest (`case_id`, `question_id`, `input_path`, `reference_path`, optional `split`) в JSONL/JSON; все режимы читают один manifest.
- **Дедупликация**: ключ `(<mode>, <case_id>, <question_id>)` для raw; ключ `(<case_id>, <question_id>)` для сравнения режимов. Перед агрегацией удалять дубли по ключу, логировать removed duplicates.
- **Micro**: считать по всем инстансам после dedupe (сумма TP/FP/FN/unsupported/claims/чисел/цитат).
- **Macro**: среднее по кейсу (или по вопросу) после micro внутри кейса; отдельно показывать `n_cases`, `n_questions`, `n_scored`.
- **Одинаковый denominator**: numerator/denominator фиксировать в отчёте (как требует benchmark plan) — особенно для citation/amount/outcome.

## 5. Команды, воспроизводимые на CPU-only ноутбуке и на GPU

### CPU-only (8 GB, local/offline-safe)

```powershell
# 1) Микро-проверки verification (чисто локально)
cd D:\courtdraft-ai-t1079
backend\.venv\Scripts\python.exe scripts\verification_benchmark.py

# 2) Draft smoke в MOCK (без модели/GPU/сети)
backend\.venv\Scripts\python.exe scripts\eval_draft.py --provider mock --limit 1

# 3) Stage 7 cache/routing stub (без модели)
backend\.venv\Scripts\python.exe scripts\stage7_routing_benchmark.py

# 4) CD eval e2e в MOCK на малой выборке
backend\.venv\Scripts\python.exe scripts\cd_eval.py --mode e2e --provider mock --cases artifacts\cd\synth\cases --limit 1 --out artifacts\cd\eval\smoke-mock

# 5) Проверка сохранённого артефакта (локально)
backend\.venv\Scripts\python.exe scripts\verify_draft_artifact.py <artifact.json> --json
```

Ограничения CPU-only: не запускать реальные LLM модели >малого размера; не запускать Kaggle/DR-Tulu `real_generator`; `eval_deepseek_quality` только при осознанном сетевом запуске и бюджете (не offline). CONFIRMED по устройствам/зависимостям: `scripts/real_generator.py` грузит transformers/torch/bitsandbytes (`58-117`), `eval_deepseek_quality.py` делает HTTP (`74-188`).

### GPU/RTX 3050 (локальная модель)

```powershell
# Ollama/local provider (если модель поднята)
backend\.venv\Scripts\python.exe scripts\eval_draft.py --provider ollama --limit 1

# CD eval через локальный Ollama
backend\.venv\Scripts\python.exe scripts\cd_eval.py --mode e2e --provider ollama --model qwen3.5:4b --cases artifacts\cd\synth\cases --limit 1 --out artifacts\cd\eval\ollama-smoke
```

### Kaggle/GPU (v15 bundle)

```powershell
# Запускать из окружения eval_bundle с torch/transformers/model weights
python -m eval.eval_drtulu --data-root ... --model ... --adapter ... --variant baseline
```

HYPOTHESIS: точные CLI-флаги `eval_drtulu.py` нужно сверить перед запуском (`argparse` в хвосте файла не читался полностью); путь/аргументы зависят от bundle.

## 6. Raw artifacts, логирование ошибок, ограничения выборки

### Raw/normalized артефакты

- CONFIRMED: DeepSeek eval сохраняет raw-like per-case JSON с `draft_text`, `operative_text`, `reference_text`, `verification.issues`, `p0/p1`, секциями и токенами; плюс агрегированный report и budget ledger. `scripts/eval_deepseek_quality.py:446-515,516-577,579-707`.
- CONFIRMED: v15 parser/metrics рассчитаны на `raw`, `answer_json`, `parse_status`, citations; `separate_format_and_content` строит machine-readable итог. `artifacts/eval_bundle/eval/metrics_v15.py:55-151`.
- CONFIRMED: `verify_draft_artifact` даёт нормализованный summary JSON/markdown без перезаписи исходника. `scripts/verify_draft_artifact.py:352-520`.
- Риск: `reverify_artifacts.py` перезаписывает исходные case JSON. Для A/B/C это опасно (потеря исходного raw). CONFIRMED: `scripts/reverify_artifacts.py:139-159`.

### Логирование ошибок

- CONFIRMED: ошибки ловятся и пишутся в артефакт (`CaseResult.error`, `CaseQuality.error`, `BUDGET:...`), но stack trace обычно не сохраняется. `scripts/eval_draft.py:291-295`, `scripts/eval_deepseek_quality.py:498-505`.
- CONFIRMED: budget/call ledger пишет JSONL события ok/error с моделью, latency, оценкой стоимости, усечённой ошибкой. `scripts/eval_deepseek_quality.py:124-137,162-188`.
- CONFIRMED: verify CLI не печатает traceback, только тип ошибки. `scripts/verify_draft_artifact.py:495-505`.
- Пробел: нет единого error taxonomy поля (`timeout/parse/schema/provider/oom`) для всех harness.

### Ограничения выборки

- CONFIRMED: `--limit`/`--sample`/`--budget-rub` ограничивают выборку/стоимость (`cd_eval`, `eval_draft`, `eval_deepseek_quality`).
- CONFIRMED: stage6 жёстко привязан к локальному пути OneDrive и к формату 20 дел. `scripts/stage6_benchmark.py:26`.
- CONFIRMED: retrieval eval/sanity — toy corpora (8/6 запросов), не репрезентативный benchmark. `backend/scripts/eval_retrieval.py:19-56`, `backend/scripts/eval_sanity.py`.
- UNKNOWN: репрезентативные holdout/split для CKB отсутствуют (см. CKB audit).

## 7. Что нельзя сравнивать с v15 напрямую

CONFIRMED/HYPOTHESIS (по коду и отчётам):

1. **Другой объект оценки**: v15 — ответ модели по JSONL-вопросам (answer/citations/facts/needs_review) (`eval_drtulu.py`, `metrics_v15.py`); CKB/RAG draft harness — полный судебный draft/секции + verification (`eval_draft.py`, `eval_deepseek_quality.py`).
2. **Другой датасет**: v15 — 41 запись (32 non-draft + 9 draft; на 2026-12-06 было 34 вопроса) / 1 прогон / 5 вариантов (см. V15 report, упомянутый в репозитории); текущие draft harness — case fixtures (`data/lora/eval_cases`, `artifacts/cd/synth/cases`, real demo cases). Разные denominator.
3. **Другие метрики**: v15 `fact_recall/draft_coverage/citation_precision/link_accuracy/hallucination_avg/refusal_on_negative` по answer JSON/quotes (`metrics_v15.py`) не равны `p0/severe/unsupported_claims/amount_f1/citation_f1/outcome/law diff` из draft harness.
4. **Другой генератор/рантайм**: v15 использует `RealGenerator` (transformers/torch/optional 4bit/LoRA adapter) и tool loop; draft harness использует `generate_draft`/pipeline + local/ollama/openai providers. CONFIRMED: `real_generator.py:58-170`, `eval_draft.py:233-306`.
5. **Format-first эффект v15**: v15 отделяет format/content (`separate_format_and_content`); старые draft отчёты такой оси не имеют. Сравнение "coverage стало больше" без format gate недопустимо.
6. **Разные условия стоимости/латентности**: DeepSeek eval считает рубли/токены через API pricing; v15 Kaggle — GPU inference, другие ограничения.
7. **Нет общего manifest/seed/git SHA** в большинстве артефактов — прямое сравнение чисел между v15 и будущим CKB A/B/C будет методологически некорректным без нормализации.

## 8. Риски и UNKNOWN

- **RISK (HIGH)**: `reverify_artifacts.py` перезаписывает артефакты in-place — можно потерять исходный raw baseline. `scripts/reverify_artifacts.py:139-159`.
- **RISK (MED)**: `stage6_benchmark.py` содержит жёсткий локальный путь OneDrive — не воспроизводимо на другой машине. `scripts/stage6_benchmark.py:26`.
- **RISK (MED)**: многие harness не фиксируют git SHA/config hash/prompt hash/dataset manifest — сравнения могут быть нерепрезентативны.
- **RISK (MED)**: `eval_harness.py`/`analyze_ab50_artifacts.py` зависят от эвристик нормализации (regex законов/сумм/исходов) и имеют оговорки в комментариях; это нормально для smoke, но опасно как "gold truth". `scripts/eval_harness.py:75-170,235-345`.
- **RISK (LOW/MED)**: PII может попасть в raw draft artifacts/worksheet при работе на реальных делах; логи/артефакты нужно хранить локально и не коммитить.
- **UNKNOWN**: есть ли стабильный CKB benchmark dataset/manifest в репозитории (вне этого аудита не найдено исполняемого CKB harness).
- **UNKNOWN**: точный CLI `eval_drtulu.py` для полного прогона (хвост файла не дочитан), но входные/метрические контракты подтверждены.
- **UNKNOWN**: фактическая воспроизводимость Kaggle v15 вне исходного Kaggle окружения (зависит от весов/torch/CUDA/adapter paths).

## Итог (кратко)

- Локально/offline реально запускаются: `verification_benchmark.py`, `stage7_routing_benchmark.py`, `eval_draft.py --provider mock`, `cd_eval.py --provider mock`, `verify_draft_artifact.py`, `reverify_artifacts.py`/`analyze_ab50_artifacts.py` по готовым артефактам, `eval_retrieval.py`/`eval_sanity.py`; частично локально: `eval_draft/cd_eval` с Ollama.
- Не offline/не CPU-friendly по умолчанию: `eval_deepseek_quality.py` (сеть/API), v15/DR-Tulu real generation (GPU/model weights).
- Для CKB A/B/C нужен отдельный harness-слой с frozen manifest и raw-артефактами, без изменения `verify_draft` и формул `metrics_v15`.
- Прямое сравнение с v15 недопустимо без нормализации датасета, метрик, формата ответа и runtime.
