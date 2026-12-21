# V15 — исправление контракта структурированного вывода проекта

Дата: 2026-12-06  
Статус: код, локальные проверки и Kaggle-прогон A–E выполнены.  
Основание: ТЗ `writing-block (20).md` (Phase 0–8).  
Kaggle-ядро: `orel1986/courtdraft-drtulu-eval-v15`, версия 3, `COMPLETE`, ~2 ч 35 мин.  
Данные: `artifacts/kaggle/v15_output/v15/` (в `.gitignore`).

## 1. Исходная причина

По аудиту `docs/audit/V15_RAW_OUTPUT_AUDIT.md` и `docs/audit/V15_EVAL_AUDIT.md`:

- `answer_json = None` в v14 — не потому, что модель «не умеет JSON», а потому что
  draft-ответы v14 вообще не доходили до модели: `RealGenerator.run_agent()`
  возвращал жёсткие fallback-строки:
  - `"Агент повторил один и тот же вызов инструмента."` (`repeated_tool_call`);
  - `"Не удалось получить финальный ответ в лимите шагов."` (`max_steps_exceeded`).
- Эти строки заворачивались в fallback-JSON с `"citations": []`, поэтому
  `draft_coverage = 0.0`, а `refusal_on_negative` формально становился 100%.
- Второй дефект: prompt/evaluator/parser использовали разные представления
  citations (`id/source_id/locator` против `doc_id/document_id/page/quote`).
- Третий дефект: `write_reports()` не сохранял raw output, `answer_json` и
  причину parse error, поэтому сбой было невозможно разобрать постфактум.

Вывод: менять только prompt недостаточно. Нужен единый контракт, строгая
валидация, сохранение raw и отдельные метрики формата.

## 2. Реальные файлы и функции

### Контракт и парсинг

- `backend/app/drafting/draft_output_schema.py`
  - `DraftAnswer`, `DraftSection`, `DraftCitation`, `DraftClaim`, `DraftFactRef`,
    `DraftNormRef`;
  - `answer_json_schema()`, `validate_draft_answer()`.
- `backend/app/drafting/structured_output.py`
  - `parse_structured_answer()`;
  - статусы `VALID`, `INVALID_JSON`, `INVALID_SCHEMA`, `MISSING_WRAPPER`,
    `EMPTY_RESPONSE`, `TRUNCATED`, `FORMAT_REPAIRED`.
- `backend/app/drafting/draft_output_prompt.py`
  - `build_draft_output_instruction()`;
  - few-shot пример теперь **валидируется тем же** `validate_draft_answer()`.
- `backend/app/drafting/citation_contract.py`
  - проверка claim → fact/evidence/document/page/quote.
- `backend/app/drafting/evidence_context.py`
  - `EvidenceContextPack`, `context_allows_citation()`.
- `backend/app/drafting/claim_grounding.py`
  - `normalize_quote()`, `quote_matches_source()`, `extract_claims()`,
    `ground_claims()`.
- `backend/app/drafting/abstention.py`
  - `AbstentionScenario`, `classify_case()`, `apply_to_answer()`.

### Runtime

- `backend/app/agents/draft_agent.py`
  - `generate_draft()` — при `draft_structured_output_enabled=true`:
    - добавляет контракт в prompt;
    - передаёт `json_schema=answer_json_schema()` в `LLMRequest`;
    - парсит ответ через `parse_structured_answer()`;
    - делает максимум `draft_structured_max_repairs` repair-попыток **только формата**;
    - сохраняет `raw_response` в `SectionDraft`;
    - при невалидном ответе не подставляет выдуманный текст, а ставит
      `needs_review` и `structured_output:*` в `gaps`.
  - при `false` — legacy plain-text путь не меняется.
- `backend/app/services/draft_service.py`
  - `_apply_structured_validation()` — additive-проверка под флагом:
    - парсит `raw_response` каждой секции;
    - валидирует схему;
    - проверяет citations по реально переданным `pack.documents`;
    - пишет audit `draft.structured_validation` и sidecar
      `run_metrics/structured_validation_*.json`;
    - не меняет текст проекта и verification/export.
- `backend/app/llm/ollama_provider.py`
  - schema-first `format=json_schema`;
  - fallback на `format="json"` при невалидной схеме или HTTP-ошибке schema-format.
- `backend/app/llm/mock.py`
  - schema-aware JSON stub для контрактных тестов.

### Модель данных и миграции

- `backend/app/models/entities.py` — ORM `Dispute`, `Contradiction` и реестр.
- `backend/alembic/versions/20261206_0604_4a42372ae6fa_phase4_dispute_contradiction_registry.py`
  — миграция от `684b915dc527`.
- `backend/app/services/dispute_analyzer.py`,
  `backend/app/services/contradiction_detector.py`,
  `backend/app/services/case_analysis_package.py`,
  `backend/app/services/map_reduce.py` — детерминированные builder'ы без БД/LLM.

### Eval harness

- `artifacts/eval_bundle/eval/metrics_v15.py` — раздельные `FormatMetrics` и
  `ContentMetrics`, `separate_format_and_content()`.
- `artifacts/eval_bundle/eval/v15_variants.py` — варианты A–E.
- `artifacts/eval_bundle/eval/real_generator.py` — фиксация raw/parse status,
  выбор варианта через `V15_VARIANT` / `COURTDRAFT_V15_VARIANT`.

`artifacts/` находится в `.gitignore`, поэтому эти файлы не попадают в коммит,
но используются при сборке Kaggle-датасета.

## 3. Фактическая JSON Schema

Канонический ответ (`DraftAnswer`) содержит:

```text
answer: str
summary: str | null
sections: [{
  section_id: str,
  title: str,
  text: str,
  citations: [Citation],
  claims: [Claim]
}]                       # минимум 1
citations: [Citation]
facts: [{ fact_id: str, text?: str | null, source_ids: [str] }]
norms: [{ norm_id?: str | null, title: str, citation?: str | null }]
needs_review: [str]
gaps: [str]
citations_status: "complete" | "partial" | "missing" | "invalid" | null
```

`Citation`:

```text
document_id (alias doc_id): str
page: int | null >= 1
quote: str
start: int | null >= 0
end: int | null >= 0
evidence_id: str | null
```

`Claim`:

```text
claim_id: str
text: str
fact_ids: [str]
evidence_ids: [str]
citation_status: SUPPORTED | UNSUPPORTED | CONTRADICTED | UNVERIFIABLE
```

Few-shot в `draft_output_prompt.py` приведён к этой схеме и проверяется
`validate_draft_answer()` в тестах. Раньше пример использовал
`id/source_id/locator` и `citation_ids`, то есть гарантированно не проходил
собственную схему — это исправлено.

## 4. Raw output до и после

### До (v14, по аудиту)

```text
"Агент повторил один и тот же вызов инструмента."
"Не удалось получить финальный ответ в лимите шагов."
```

Оба ответа попадали в fallback-JSON с `citations=[]`, `answer_json` не
соответствовал ожидаемому draft-контракту, `draft_coverage` оставался 0.

### После (реальный прогон v15)

Фактические ответы модели сняты на Kaggle (34 примера × 5 вариантов, одна рука).
Наблюдения:

- `<answer>{...}</answer>` присутствует в 100% ответов во всех вариантах.
- B и D: 100% JSON parse и 100% schema valid.
- C и E: по 2 битых JSON из 34; A — 1 битый JSON. Все ошибки — незаэкранированные
  кавычки/лишние поля, `finish_reason="eos"`, `truncated=false`.
- `draft_coverage=0.0` во всех вариантах: модель отказывалась или цитировала не
  те документы. Это содержательный дефект, не дефект парсера.
- B дал один negative-ответ с ложным «Найдено подтверждение…».

Дополнительно проверены детерминированные сценарии контракта:

- валидный `<answer>{...}</answer>` → `VALID`, текст секции извлекается;
- отсутствующий wrapper → `FORMAT_REPAIRED` после одного format-only repair;
- битый JSON → `INVALID_JSON`, raw сохранён, текст не подменяется;
- невалидная схема → `INVALID_SCHEMA`, `needs_review=true`, `raw_response` сохранён;
- обрезанный JSON → `TRUNCATED`, `needs_review=true`;
- при выключенном флаге plain-text ответ обрабатывается legacy-путём.

Это проверка контракта и фактический замер, а не доказательство качества
содержания на всех типах дел.

## 5. Результаты parsing / validation / evaluation

### Локальные проверки

| Проверка | Результат |
|---|---|
| `pytest` (весь backend suite) | все тесты зелёные |
| `ruff check app tests alembic` | `All checks passed!` |
| `mypy app` | `Success: no issues found in 398 source files` |
| `scripts/migration_smoke.py` | `SMOKE OK` (upgrade/check/downgrade) |
| `scripts/phase2b_enable_check.py` | `PASS=7 FAIL=0 SKIP=1` (Postgres DSN не задан) |

Новые targeted-наборы:

- `test_structured_output.py` — парсер/статусы/repair;
- `test_draft_output_schema.py` — схема и валидатор;
- `test_draft_output_prompt.py` — prompt и few-shot, включая проверку
  каноническим валидатором;
- `test_structured_runtime.py` — флаг on/off, валидный ответ, repair,
  invalid JSON/schema/truncated, сохранение raw;
- `test_structured_service.py` — service-валидация, audit/sidecar, изоляция ошибок;
- `test_llm_json_schema.py` — Ollama/mock `json_schema`;
- `test_evidence_context.py`, `test_claim_grounding.py`, `test_abstention.py`;
- `test_metrics_v15.py`, `test_v15_variants.py`.

### Kaggle-прогон v15: формат

Один датасет, одна модель (`allenai/DR-Tulu2-4B` + LoRA), рука `drtulu_lora`,
`n=34` на каждый вариант. Модель загружена один раз; менялся только
output-контракт промпта.

| Вариант | Wrapper | JSON parse | Schema valid | Citation source valid | `format_ok` |
|---|---:|---:|---:|---:|---|
| A `baseline` | 100.0% | 97.1% | 94.1% | 100.0% | нет |
| B `schema` | 100.0% | 100.0% | 100.0% | 100.0% | **да** |
| C `schema_example` | 100.0% | 94.1% | 94.1% | 100.0% | нет |
| D `constrained` | 100.0% | 100.0% | 100.0% | 100.0% | **да** |
| E `evidence_pack` | 100.0% | 94.1% | 94.1% | 100.0% | нет |

Битый JSON не был обрезан: `truncated=0/34` во всех вариантах,
`finish_reason` в основном `eos`. Ошибки — незаэкранированные кавычки и
лишние поля внутри `<answer>`, а не `max_new_tokens`.

Fallback `repeated_tool_call` остался: A — 2, B — 1, C — 0, D — 1, E — 0.
Все fallback'и пришлись на `norm`/`fact`, не на `draft`; то есть цикл
инструментов — отдельный дефект, который форматный контракт не устраняет.

### Kaggle-прогон v15: содержание

| Вариант | Fact recall | Draft coverage | Link accuracy | Citation precision | Halluc. avg | Refusal on negative |
|---|---:|---:|---:|---:|---:|---:|
| A `baseline` | 32.7% | 0.0% | 33.3% | 52.6% (10/19) | 0.853 | 100.0% |
| B `schema` | 36.5% | 0.0% | 66.7% | 68.2% (15/22) | 0.706 | 83.3% |
| C `schema_example` | 40.4% | 0.0% | 66.7% | 72.7% (16/22) | 0.500 | 100.0% |
| D `constrained` | **44.2%** | 0.0% | 66.7% | **94.4% (17/18)** | **0.412** | 100.0% |
| E `evidence_pack` | 40.4% | 0.0% | 66.7% | 61.9% (13/21) | 0.735 | 100.0% |

Размеры знаменателей малы: `fact_recall_n=26`, `link_accuracy_n=3`,
`refusal_on_negative_n=6`, draft-примеров всего 2. Разница в 1–2 примера
даёт несколько процентных пунктов, поэтому это сравнение контрактов на
одном прогоне, а не статистически значимый вывод.

Что видно по существу:

- Формат: B и D единственные полностью валидные (100% JSON/schema).
  C и E ухудшили JSON-валидность относительно B (2 битых ответа из 34).
- Содержание: D лучший в этом прогоне по fact recall, citation precision и
  hallucination avg, но D — **prompt-level** запрос, а не реальное
  constrained decoding.
- `draft_coverage = 0.0` у всех вариантов. Формат не исправил содержательную
  проблему draft-задач: модель отказывалась или цитировала не те документы,
  а не падала на парсинге. Это подтверждает запрет считать рост формата
  успехом содержания.
- B дал один ложноположительный negative-ответ: «Найдено подтверждение:
  [заключение эксперта]» при `needs_review=true`, поэтому
  `refusal_on_negative=83.3%`, а не 100%.

### Сравнение с архивом v6/v7/v14

| Версия | Fact recall | Draft coverage | Link accuracy | Citation precision | Halluc. avg | Refusal on negative |
|---|---:|---:|---:|---:|---:|---:|
| v6 | 28.8% | 0.0% | 33.3% | 52.6% | 0.765 | 100% |
| v7 (архив) | 51.9% | 0.0% | 66.7% | 88.2% | 0.471 | 0% |
| v14 | 28.8% | 0.0% | 33.3% | 52.6% | 0.765 | 100% |
| **v15 A (этот прогон)** | **32.7%** | **0.0%** | **33.3%** | **52.6%** | **0.853** | **100%** |

Архивный v7 не воспроизводится текущим baseline: fact recall 32.7% против
51.9%, hallucination 0.853 против 0.471. Причины не разделены (изменения
bundle/prompt, недетерминизм 4-bit GPU, разный набор артефактов). Поэтому
сравнивать варианты корректно **внутри одного прогона**, а переносить
абсолютные цифры v7 на v15 нельзя без повторного замера того же baseline.

## 6. Новые регрессии и исправления

Найдены и исправлены в ходе сведения:

1. Субагент случайно перезаписал `draft_agent.py` (401 строка вместо 1984).
   Файл восстановлен из git, затем structured-интеграция внесена заново.
2. Локальный импорт `generate_draft` внутри `draft_service.generate()` сломал
   monkeypatch в `test_drafts.py` и `test_event_shadow_runtime.py`.
   Импорт возвращён на уровень модуля.
3. `mock.py`/`ollama_provider.py` содержали битую кириллицу (`????`).
   Тексты восстановлены.
4. Few-shot в `draft_output_prompt.py` не соответствовал канонической схеме
   (`id/source_id/locator`, `citation_ids`). Приведён к `document_id/page/quote`,
   `fact_ids/evidence_ids`, `citation_status` в верхнем регистре.
5. `claim_grounding.normalize_quote` и его тест были рассинхронизированы —
   приведены к согласованному поведению.
6. `ruff` по `draft_service.py`, `test_dispute_fixtures.py`, `v15_variants.py`
   содержал `F401/F841/F821/E501/SIM102/UP035` — исправлено.

После исправлений полный backend suite зелёный, `ruff` и `mypy` чистые.

## 7. Оставшиеся проблемы

1. **Kaggle v15 выполнен, но это один прогон.** `n=34`, одна рука
   `drtulu_lora`, без повторов и доверительных интервалов. `full E2E success
   rate` не измерялся. Различия в 1–2 примерах нельзя трактовать как
   устойчивое преимущество варианта.
2. **Eval-контракт и продуктовый `DraftAnswer` не идентичны.**
   `artifacts/eval_bundle/eval/v15_variants.py` по умолчанию использует
   reduced eval-контракт (`answer/citations/norms/needs_review: bool/gaps/
   facts`), а не `DraftAnswer` (`sections`, `needs_review: list[str]`).
   Backend-схема подставляется только при `V15_USE_BACKEND_SCHEMA=1`.
   Это зафиксировано в `v15_contract`, чтобы прогон был воспроизводим, но
   означает, что A–E измеряют eval-контракт, а не полный продуктовый.
3. **Draft-задачи не решены:** `draft_coverage = 0.0` во всех вариантах.
   Причина — отказ или цитирование не тех документов, а не формат JSON.
   Нужен отдельный разбор retrieval/tool-loop на `lora-case-044/045`, иначе
   включение structured output не улучшит содержательную часть проекта.
4. **Constrained decoding в eval runtime не форсируется.** Вариант D передаёт
   schema/example и маркер, но HF `generate()` не получает grammar/JSON-schema
   ограничение. Это prompt-level эксперимент; `constrained_decoding_enforced`
   в метаданных стоит `false`.
5. **Лимит `max_new_tokens=768` остаётся риском.** В этом прогоне
   `truncated=0/34` и почти все ответы завершились `eos`, но stop-sequence на
   `</answer>` не задан. Для более длинных ответов обрезка всё ещё возможна.
6. **`draft_service` проверяет citations по именам документов**, а не по полному
   fact/evidence registry: модель не получает стабильные fact/evidence ID в
   текущем plain-text prompt. `evidence_context`/`claim_grounding` реализованы и
   протестированы, но в runtime-путь structured draft пока не включены.
7. **Postgres smoke не выполнен**: DSN тестового стенда не задан. Проверен
   только SQLite migration smoke и статический аудит совместимости.
8. **Архивный v7 не воспроизведён текущим baseline.** Fact recall 32.7% против
   51.9%, hallucination 0.853 против 0.471. Причины не разделены; абсолютные
   цифры между версиями сравнивать нельзя без повторного замера.

## 8. Результат и решение о следующем шаге

1. Прогон A–E выполнен на одном датасете, одной модели и одном LoRA. Сырые
   ответы и телеметрия сохранены в `results_details.jsonl` каждого варианта.
2. Формат: B (`schema`) и D (`constrained`) дали 100% JSON/schema. C и E —
   94.1%, A — 94.1% schema / 97.1% JSON.
3. Содержание: D лучший в этом прогоне (fact recall 44.2%, citation precision
   94.4%, hallucination 0.412), но D — prompt-level, а не реальный constrained
   decoding. B дал ложноположительный negative-ответ.
4. `draft_coverage = 0.0` у всех. Форматный контракт сам по себе не решает
   draft-задачи; сначала нужен разбор retrieval/tool-loop.
5. `DRAFT_STRUCTURED_OUTPUT_ENABLED` **не включать** на основании одного
   прогона. Нужны:
   - повторные прогоны baseline/B/D для оценки разброса;
   - разбор двух draft-примеров и negative-регрессии B;
   - проверка более длинных ответов (stop-sequence/лимит токенов);
   - решение, нужен ли eval-контракт, совпадающий с `DraftAnswer`, или
     достаточно явного адаптера.
6. Production-публикацию выполняет человек; этот отчёт её не заменяет.

## 9. Дополнение 2026-12-07: почему 0 не убрался и что исправлено

Проверены реальные `results_details.jsonl` прогона v15 и `eval.jsonl` бандла.
Причины `draft_coverage=0.0` по вариантам разные:

| Вариант | Фактический ответ на draft-кейсах | Причина нуля |
|---|---|---|
| A `baseline` | отказ «В материалах дела не найдено подтверждения для вопроса: <текст задания>», `citations=[]` | QA-рамка: задача генерации понята как проверка утверждения |
| B `schema` | «Установительную часть ... подготовить на основе материалов дела», `citations=[]` | модель пересказала задание вместо проекта |
| C `schema_example` | дословно текст few-shot примера: «По материалам дела подтверждается только факт, найденный в документе.», `citations=[]` | 4B-модель копирует пример-заглушку |
| D `constrained` | тот же текст few-shot примера | то же; constrained decoding не форсируется |
| E `evidence_pack` | «истца требует: 1000000 рублей; ... протокол 2024-01-15», `citations` содержит выдуманную цитату | модель выдумала суммы/дату под citation-контрактом |

Ключевой дефект сборки: готовый патч draft-промптов
(`scripts/kaggle/patch_draft_prompts.py`) **не попадал в Kaggle-бандл**.
`eval.jsonl` в прогоне содержал исходные QA-промпты, поэтому A отвечал
отказом. Исправлено: `scripts/kaggle/v15_eval/package.py` теперь патчит
draft-записи при сборке и падает fail-closed, если маркеров патча нет.
Добавлен `draft_diagnostics.py`, который различает `refusal`,
`draft_without_citations` и `draft`, и считает атомарное покрытие
(числа/содержательные слова) отдельно от строгого дословного.

Что это меняет и чего не доказывает:

- Исправлена причина, которая гарантировала 0 в варианте A. Сам
  `draft_coverage` после этого ещё не измерен: нужен новый прогон Kaggle.
- C/D всё равно требуют решения по few-shot: пример-заглушка копируется
  дословно. Варианты C/D без изменения примера нельзя считать проверкой
  «схема + пример».
- E показал выдумывание сумм под цитатой. Это дефект безопасности, а не
  форматирования: нужен жёсткий запрет цитаты, которой нет в документе.
- Строгая `draft_coverage` требует дословного вхождения целого key_fact в
  answer или quote. Корректный пересказ она не узнаёт; поэтому в отчёте
  нужны оба числа — строгое и атомарное.

