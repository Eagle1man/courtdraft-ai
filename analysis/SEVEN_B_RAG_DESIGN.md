# SEVEN_B_RAG: дизайн четвёртой руки eval (без запуска)

Дата: 2026-12-03  
Статус: **design-only, не запускалось**  
Цель: спроектировать руку `7b_rag` для eval-харнесса DR Tulu 2, чтобы честно измерить вклад RAG-контекста для 7B-модели без tool-loop.

## Источники, проверенные в этой сессии

| Источник | Что подтверждено |
|---|---|
| `C:\Users\diorl\AppData\Local\Temp\agentic-4b\eval\eval_drtulu.py` | Харнесс eval: 4 руки по умолчанию `qwen35_base, drtulu_base, drtulu_lora, 7b_rag`; `run_eval` ставит `DummyGenerator` для отсутствующих генераторов; метрики `fact_recall`, `citation_precision`, `hallucination_count`, `tool_call_valid`, `refusal_on_negative`, `avg_steps`; ожидает `<answer>{...json...}</answer>` или парсируемый ответ. |
| `C:\Users\diorl\AppData\Local\Temp\agentic-4b\eval\real_generator.py` | Реальный DR Tulu генератор: tool-loop `search`/`webterminal`, `max_steps=8`, `max_new_tokens=768`, `load_in_4bit=True`, `DEFAULT_MODEL_ID=allenai/DR-Tulu2-4B`; читает кейсы из `pilot/cases/<case_id>.json`. |
| `C:\Users\diorl\AppData\Local\Temp\agentic-4b\eval\metrics.py` | Доп. детерминированные метрики/прокси (другой модуль); полезен как справка, но основной контракт руки задаёт `eval_drtulu.py`. |
| `C:\Users\diorl\AppData\Local\Temp\agentic-4b\eval\README_EVAL.md` | Описание запуска, ограничений, метрик; подтверждает локальный/детерминированный характер eval. |
| `C:\Users\diorl\AppData\Local\Temp\agentic-4b\eval\results.md` | Текущее состояние: все 4 руки на DummyGenerator дают `fact_recall=0`, `citation_precision=n/a`, `refusal_on_negative=100%`, `avg_steps=1` (36 примеров). |
| `C:\Users\diorl\AppData\Local\Temp\agentic-4b\pilot/eval.jsonl` | Формат eval: `case_id, source, split, task, messages, expected, meta, id`. Задачи: `negative, parties, fact, norm, link, amount, draft` (по dataset card в DR_TULU2_PLAN). Сообщения содержат tool-calling протокол и финальный JSON-ответ. |
| `C:\Users\diorl\AppData\Local\Temp\agentic-4b\pilot/cases/*.json` | Формат кейса: `case_id`, `meta`, `docs[{doc_id, filename, doc_type, role, text}]`, `reference`, `gold_facts`, `gold_links`. |
| `C:\Users\diorl\AppData\Local\Temp\agentic-4b\pilot/norms/norms.jsonl` | Формат нормы: `code, article, title, part, text, edition, source, effective_from`. |
| `D:\courtdraft-ai-t1079\docs\DR_TULU2_PLAN.md` | Контекст 4 рук: `qwen3.5:4b + harness`, `DR-Tulu2-4B base + harness`, `DR-Tulu2-4B + QLoRA + harness`, `7B baseline (courtdraft-7b) + RAG`. Фактическое состояние 03.12.2026: 7b_rag не реализован. |
| `D:\courtdraft-ai-t1079\.env.example` | Default runtime: `LLM_PROVIDER=mock`, `OLLAMA_MODEL=qwen3.5:4b`, `OLLAMA_NUM_CTX=8192`, `OLLAMA_TEMPERATURE=0.0`, `OLLAMA_TOP_K=1`, `RAG_LAWS_*`, `DRAFT_*`. |
| `D:\courtdraft-ai-t1079\backend\app\config.py` | Дефолты: `ollama_model=qwen2.5:1.5b`, `draft_max_tokens=420`, `draft_max_tokens_retry=760`, `draft_context_chars=4000`, `retrieval_top_k=10`, `retrieval_candidates=50`, `rrf_k=60`, `rag_laws_top_k=5`, `rag_laws_context_chars=1500`, `model_sections=established,motivating`. |
| `D:\courtdraft-ai-t1079\finetune\Modelfile` | Локальный GGUF-Modelfile: `FROM ./vikhr-7b-qd.Q4_K_M.gguf`, `num_ctx 4096`, `num_predict 512`, temperature 0.2, top_k 40. |
| `D:\courtdraft-ai-t1079\docs\7b-tuning.md` | Профиль 7B: `OLLAMA_MODEL=courtdraft-7b`, `OLLAMA_NUM_CTX=8192`, `DRAFT_MAX_TOKENS=1200`, `DRAFT_MAX_TOKENS_RETRY=1800`, `DRAFT_CONTEXT_CHARS=6000`, `RAG_LAWS_ENABLED=true`. |
| `D:\courtdraft-ai-t1079\scripts\vm_profile_7b.sh` | VM-профиль: `OLLAMA_MODEL=qwen2.5:7b`, `num_ctx=8192`, `draft_max_tokens=1200`. |
| `D:\courtdraft-ai-t1079\backend\app\rag\retrieval.py` | Текущий RAG в продукте: BM25 + dense + RRF (`Retriever`), фильтры, опциональный rerank. |
| `D:\courtdraft-ai-t1079\backend\app/rag/laws.py` | Поиск норм: `hybrid_law_search`, `format_law_context`, `materials_law_context`, provenance/edition annotations. |
| `D:\courtdraft-ai-t1079\backend\app/services/section_retrieval.py` | Секционный trace retrieval: BM25 по spans/facts/amount ledger, опциональный dense, RRF; sync/async варианты. |
| `D:\courtdraft-ai-t1079\backend\app/agents/draft_agent.py` | Генерация по разделам, правила постобработки, строгие provenance-правила, citations/gaps/needs_review в `SectionDraft`. |

> Важно: `eval/eval_drtulu.py`, `pilot/cases`, `pilot/norms` **не найдены в `D:\courtdraft-ai-t1079`**; они обнаружены во внешнем temp-контуре `C:\Users\diorl\AppData\Local\Temp\agentic-4b`. Дизайн ниже ориентируется на этот eval-харнесс, потому что он явно указан в задаче.

## 1. Какая именно 7B-модель доступна локально (без запуска)

### Что можно подтвердить по файлам репозитория

| Факт | Статус | Доказательство |
|---|---|---|
| В репозитории **нет** `.env` (только `.env.example`) | подтверждено | `glob **/.env*` → только `.env.example`; `.env` в gitignore-паттерне проекта. |
| В `finetune/` есть Modelfile для GGUF Vikhr 7B | подтверждено | `finetune/Modelfile`: `FROM ./vikhr-7b-qd.Q4_K_M.gguf`, Llama-style template, `num_ctx 4096`, `num_predict 512`. |
| Сам GGUF `vikhr-7b-qd.Q4_K_M.gguf` в `finetune/` отсутствует | подтверждено | листинг `finetune/`: только `Modelfile`, `README.md`, `train.sh`, `export.sh`. |
| Runtime-профили/документы упоминают несколько 7B-вариантов | подтверждено | `docs/7b-tuning.md` (`courtdraft-7b`), `scripts/vm_profile_7b.sh` (`qwen2.5:7b`), `scripts/run_7b_after_queue.py` (`qwen2.5:7b`), `docs/verification-pipeline-audit.md` (`vikhr-7b:latest`), `installer/env.template` (`qwen2.5:7b` как пример). |
| Текущий дефолт в коде — не 7B | подтверждено | `backend/app/config.py`: `ollama_model="qwen2.5:1.5b"`; `.env.example`: `OLLAMA_MODEL=qwen3.5:4b`. |

### Вывод по 7B-модели

**Однозначно подтверждённой локально установленной 7B-модели по файлам репозитория нет** (нет `.env`, нет GGUF в `finetune/`, Ollama не запускался). 

Для дизайна `7b_rag` следует считать **целевой 7B-runtime проекта** как *конфигурируемый Ollama/OpenAI-compatible local model ID*, с приоритетом проверки в таком порядке:

1. `OLLAMA_MODEL` из локального `.env` (если появится на машине прогона) — **истина среды**.
2. Документированный 7B-профиль: `qwen2.5:7b` (VM-скрипты) или `courtdraft-7b` (tuning/Modelfile packaging).
3. Исторический стендовый вариант: `vikhr-7b:latest` / `vikhr-7b-qd.Q4_K_M.gguf` (требует наличия файла/модели в Ollama).

**Рекомендация для eval-конфига:** не хардкодить имя модели в коде руки. Ввести `SEVEN_B_RAG_MODEL` (env/CLI), default = `OLLAMA_MODEL` или `qwen2.5:7b` как явный placeholder с пометкой в отчёте. В `results.json/meta` фиксировать фактический `model_id`, `quantization` (если известно), `num_ctx`, `source=env|cli|default`.

## 2. Как подавать RAG-контекст

### Ограничение текущего eval-харнесса

DR Tulu eval работает не с SQL/индексом проекта, а с файлами кейса: `pilot/cases/<case_id>.json` и (опционально) нормами `pilot/norms/norms.jsonl`. Поэтому для честного и воспроизводимого `7b_rag` **RAG-контекст должен собираться из тех же локальных артефактов eval**.

### Предлагаемая схема RAG для `7b_rag`

**Не tool-loop.** Один (или максимум 2 при retry) вызов генерации с уже собранным контекстом.

#### 2.1. Источники контекста

1. **Документы дела** — `case.docs[*].text`, метаданные `doc_id`, `filename`, `doc_type/role`.
2. **Нормы НПА** — `pilot/norms/norms.jsonl` (локальная база), отбор по вопросу/упоминаниям кодекса и статьи.
3. **Вопрос eval** — `example.messages`/последний user вопрос; `task`, `case_id`.

#### 2.2. Retrieval

| Слой | Что искать | Метод | Top-k | Примечание |
|---|---|---:|---:|---|
| Case RAG | Релевантные фрагменты документов дела | BM25 по чанкам/абзацам документов кейса + бонус точного совпадения фразы/числа | `top_k_docs=6` чанков, не более `2` чанков на doc до диверсификации | Использовать простой локальный BM25 (как в `real_generator.CaseSearchIndex` или мини-версия `BM25Index`), без внешних сервисов. |
| Norm RAG | Нормы для `task=norm` или когда вопрос содержит норму/кодекс | Лексический поиск по `code/article/title/text` + точное совпадение `code+article` | `top_k_norms=3` | Для norm-вопроса сначала детерминированный lookup `code+article`, затем fallback BM25. |
| Quote anchors | Дословные якоря для цитирования | Выбор предложений/фрагментов с точным вхождением ключевых чисел/дат/ФИО/терминов | `1-2` якоря на выбранный чанк | Нужно для citation precision: модель должна копировать quote из контекста. |

#### 2.3. Чанкинг и лимиты

Рекомендуемый бюджет под 8 GB VRAM / 7B Q4:

| Параметр | Значение по умолчанию | Обоснование |
|---|---:|---|
| `num_ctx` | 8192 | Совпадает с 7B-профилем проекта; 4096 недостаточно для prompt+контекста+ответа. |
| `max_new_tokens` | 512 | Финальный JSON короткий; уменьшает latency/VRAM pressure. |
| `doc_chunk_chars` | 900 | Близко к `CHUNK_SIZE=800` проекта, но с запасом под русский текст. |
| `chunk_overlap_chars` | 120 | Совпадает с `CHUNK_OVERLAP`. |
| `max_rag_chars_total` | 4500 | Укладывает case+norm контекст в 8k ctx вместе с инструкцией. |
| `max_case_chars` | 3200 | Приоритет документам дела. |
| `max_norm_chars` | 900 | Нормы только когда релевантны. |
| `max_docs_in_context` | 4 | Диверсификация источников; снижает шум. |
| `max_snippet_chars` | 700 | Один чанк/фрагмент, без простыней. |

Правило усечения: сначала убрать низкоранговые чанки, затем обрезать хвост чанка по границе предложения; **не обрезать середину цитат-якорей**.

#### 2.4. Формат RAG-блока в промпте

```text
[CASE_RAG]
DOC_ID: ...
FILENAME: ...
DOC_TYPE: ...
CHUNK_ID: ...#c3
TEXT:
"...дословный фрагмент..."
[/CASE_RAG]

[NORM_RAG]
CODE: ГК РФ
ARTICLE: 395
TITLE: ...
EDITION: ...
TEXT:
"..."
[/NORM_RAG]
```

Требование к модели: `citations[].quote` должен быть **дословной подстрокой** одного из `CASE_RAG.TEXT`; `norms[]` — только из `[NORM_RAG]` или явно помечать `edition_unverified/needs_review`.

## 3. Формат ответа

### Внешний контракт для `eval_drtulu.py`

`eval_drtulu.py` уже умеет парсить `<answer>...</answer>` и JSON внутри. Для совместимости рука должна возвращать строку:

```xml
<answer>{"answer":"...","citations":[{"doc_id":"...","quote":"..."}],"norms":[{"code":"ГК РФ","article":"395","title":"...","quote":"...","edition":"..."}],"needs_review":false,"gaps":[]}</answer>
```

### Нормализованная схема (внутренняя)

```json
{
  "answer": "Краткий ответ по делу",
  "citations": [
    {
      "doc_id": "gold-case-...-01-...",
      "quote": "дословная цитата из документа дела"
    }
  ],
  "norms": [
    {
      "code": "ГК РФ",
      "article": "395",
      "title": "Ответственность за неисполнение денежного обязательства",
      "quote": "краткая релевантная цитата/фрагмент",
      "edition": "не подтверждена"
    }
  ],
  "needs_review": false,
  "gaps": []
}
```

### Правила валидации ответа (postprocess руки)

1. Если нет валидного JSON — попытка извлечь первый JSON-объект; иначе `needs_review=true`, `gaps=["answer_parse_error"]`.
2. `citations` без `doc_id` или `quote` отбрасываются.
3. `quote` не найденная в тексте кейса → не засчитывается метрикой citation precision и может быть удалена/помечена как hallucinated citation в debug.
4. Для `negative/should_abstain`: при отсутствии подтверждения принудительно `citations=[]`, `needs_review=true`, `gaps` содержит причину.
5. Для `norm`: если редакция не подтверждена локальными метаданными — `edition=""|"не подтверждена"`, `needs_review` можно оставлять `false` только если цитата нормы найдена; иначе `true`.

### Маппинг на формат пилотного eval

Пилотные `messages` в eval.jsonl учат tool-call/final action-протокол. `7b_rag` **не должен** имитировать tool-calls. Генератор должен:

- взять исходный user-вопрос и `case_id`;
- игнорировать assistant tool-trajectory из примера как «эталонную траекторию», используя только вопрос/expected/meta;
- вернуть финальный `<answer>JSON</answer>` в контракте eval_drtulu.

Это допустимо, потому что `evaluate_example` вызывает генератор и оценивает финальный output, а не обязательное наличие tool-calls для всех рук (tool_call_valid считается по trace/calls; для non-tool arm он будет `n/a` или 0 calls — см. п.4).

## 4. Как считать те же метрики и чем 7B+RAG отличается от DR Tulu tool-loop

### Метрики eval_drtulu.py (использовать как есть)

| Метрика | Как считает `eval_drtulu.py` | Ожидание для `7b_rag` |
|---|---|---|
| `fact_recall` | Доля `expected.key_facts/answer_contains/gold_quote`, найденных в `answer` или `citations[].quote`; negative не считается | Должна расти при хорошем retrieval и копировании цитат. |
| `citation_precision` | Доля citations, чья `quote` реально находится в указанном `doc_id` кейса | Ключевая метрика; RAG должен давать дословные цитаты, не пересказ. |
| `hallucination_count` | Ненайденные цитаты + неподтверждённые числа (если есть citations/контекст) | Риск выше у 7B, но RAG должен снижать неподтверждённые числа. |
| `tool_call_valid` | Валидность tool-call XML/имён | Для `7b_rag` **обычно n/a/не применимо**, т.к. tool-loop нет. Нельзя сравнивать как «хуже/лучше» с DR Tulu. |
| `refusal_on_negative` | `needs_review/refusal` + нет citations + нет `absent_concept` | Должна быть высокой; негативные примеры критичны. |
| `avg_steps` | tool-calls + финальный answer | Для `7b_rag` будет ~1; это не качество, а режим. |

### Дополнительные метрики для отчёта 7b_rag (не ломая основной JSON)

В `details`/sidecar-лог писать:

- `retrieval_hit@k` — попал ли gold_doc/gold_quote в top-k RAG.
- `context_chars`, `context_docs`, `context_norms`.
- `prompt_tokens_est`, `completion_tokens`, `latency_ms`.
- `oom_or_fallback` — был ли fallback на меньший контекст/модель.
- `quote_copied_exact` — доля ответных цитат, являющихся точной подстрокой RAG-блока.

### Отличие от DR Tulu tool-loop

| Аспект | DR Tulu (base/LoRA) | 7B+RAG |
|---|---|---|
| Режим | Агентный цикл: модель сама вызывает `search/webterminal`, читает, цитирует | Один проход: retrieval заранее, модель только синтезирует ответ |
| Сильная сторона | Исследование, адаптивный поиск, многошаговая проверка | Простота, воспроизводимость, меньше tool-call ошибок |
| Слабая сторона | Зависит от tool-call формата/валидности; может зациклиться | Качество ограничено качеством retrieval и окном контекста |
| Шаги | 1..max_steps | 1 |
| Tool-call valid | Ключевая метрика | Неприменима |
| Источник ошибок | плохой tool call, плохой browse, неверный синтез | плохой retrieval, потеря контекста, галлюцинация вне цитат |
| Справедливость сравнения | Естественная для agentic arms | Сравнима по итоговым answer-метрикам, но **не по процессу** |

## 5. Риски

| Риск | Почему критично | Митигация | Как измерить |
|---|---|---|---|
| 8 GB VRAM | 7B Q4 + KV cache + длинный контекст могут вызвать OOM/своп/краш Ollama | `num_ctx<=8192`, `max_rag_chars_total<=4500`, `max_new_tokens<=512`, batch=1, без параллельных запросов | `oom_or_fallback`, latency, фактический ctx/tokens |
| Скорость | 7B на 8 GB/CPU-offload медленный; eval 36 примеров может идти долго | Кэш retrieval, прогрев модели, ограничить `max_new_tokens`, логировать ETA, сохранять partial results | `latency_ms`, avg/p95, wall-clock |
| Галлюцинации | 7B может уверенно додумывать суммы/даты/нормы | RAG только из кейса, строгий prompt «цитата = подстрока», postprocess reject non-grounded citations, `needs_review` при отсутствии evidence | `hallucination_count`, `citation_precision`, unsupported numbers |
| Русский язык | Vikhr/Qwen2.5 7B русскоязычны лучше англ. DR Tulu, но могут ломать JSON/копирование цитат | JSON-only ответ, низкая temperature, retry при невалидном JSON, нормализация кавычек не в quote, quote копировать дословно | `answer_parse_error`, citation precision |
| Нечестное сравнение с 4B | 4B tool-loop и 7B no-tool — разные задачи/процессы | Сравнивать только answer-качество; tool_call_valid/avg_steps маркировать как process metrics | Отдельная таблица: answer metrics vs process metrics |
| Retrieval пропустил gold | Модель честно ответит `needs_review`, но recall упадёт из-за retrieval, а не модели | Логировать retrieval_hit@k; отдельный oracle-RAG контроль (gold doc/chunk принудительно включён) | `retrieval_hit@k`, oracle vs normal |
| Нормы/редакция | В pilot norms `edition` часто пустой; модель может утверждать актуальность | Для norms включать `edition` как есть; при пустом — `edition_unverified` в ответе/gaps | ручная проверка norm-задач, audit gaps |

## 6. Минимальный план реализации (без кода)

### Файлы/модули

| Файл | Изменение | Назначение |
|---|---|---|
| `C:\Users\diorl\AppData\Local\Temp\agentic-4b\eval\rag_generator.py` | **новый** | `RagGenerator`/`SevenBRagGenerator`: загрузка case/norms, retrieval, prompt build, вызов LLM, postprocess `<answer>JSON</answer>`. |
| `C:\Users\diorl\AppData\Local\Temp\agentic-4b\eval\rag_index.py` | **новый** | Простой BM25 chunk index для docs и norms; детерминированный ranking, char budgets. |
| `C:\Users\diorl\AppData\Local\Temp\agentic-4b\eval\eval_drtulu.py` | **малое изменение** | Регистрация `7b_rag` в `build_default_generators()`/CLI wiring; опция `--generator-config`/env; не менять scoring. |
| `C:\Users\diorl\AppData\Local\Temp\agentic-4b\eval\kaggle_eval.py` | **опционально** | Добавить arm `7b_rag` как отдельный режим (без tool-loop, с RAG). |
| `C:\Users\diorl\AppData\Local\Temp\agentic-4b\eval\README_EVAL.md` | **обновить** | Описать 7b_rag: no tool-loop, RAG inputs, env vars, метрики интерпретации. |
| `C:\Users\diorl\AppData\Local\Temp\agentic-4b\eval\test_eval.py` или новый `test_rag_eval.py` | **новый/расширить** | Тесты: retrieval budgets, quote grounding, negative refusal, JSON parse fallback, deterministic ranking. |

### Функции (минимум)

```text
rag_index.py
  - chunk_document(doc_id, text, chunk_chars, overlap) -> list[Chunk]
  - build_case_index(case_docs) -> CaseBM25Index
  - search_case_chunks(index, query, top_k) -> list[ChunkHit]
  - search_norms(norms, query, top_k) -> list[NormHit]

rag_generator.py
  - class SevenBRagGenerator:
      __init__(model, cases_dir, norms_path, num_ctx, max_new_tokens, budgets...)
      build_rag_context(example) -> RagContext
      build_prompt(example, rag_context) -> messages|prompt
      generate(messages, example=None) -> "<answer>...</answer>"
      postprocess_answer(raw, rag_context, example) -> dict

eval_drtulu.py
  - build_default_generators(...): добавить опциональную сборку 7b_rag из env/CLI
  - main(): аргументы --sevenb-model/--norms-path/--rag-top-k
```

### Конфиг/env

```env
SEVEN_B_RAG_MODEL=qwen2.5:7b      # или courtdraft-7b; факт фиксировать в meta
SEVEN_B_RAG_NUM_CTX=8192
SEVEN_B_RAG_MAX_NEW_TOKENS=512
SEVEN_B_RAG_TOP_K_DOCS=6
SEVEN_B_RAG_TOP_K_NORMS=3
SEVEN_B_RAG_MAX_CHARS=4500
SEVEN_B_RAG_TEMPERATURE=0.1
```

### Порядок внедрения

1. **Контракт**: зафиксировать, что `7b_rag` возвращает `<answer>JSON</answer>` без tool-calls.
2. **Retrieval**: локальный BM25 по `pilot/cases` + norms lookup.
3. **Generator**: 1 запрос к 7B, строгий JSON prompt, postprocess.
4. **Smoke**: 3 примера (fact, norm, negative) вручную через существующий eval runner на машине с моделью; не в этой сессии.
5. **Eval**: прогон 36 eval-примеров, сравнение с Dummy и (когда будут) DR Tulu arms.
6. **Отчёт**: answer metrics отдельно от process metrics.

## Схема

```mermaid
flowchart LR
    A[eval_drtulu.py\nload_examples()] --> B[SevenBRagGenerator.generate]
    C[pilot/cases/<case_id>.json] --> D[RAG Index\nBM25 chunks]
    E[pilot/norms/norms.jsonl] --> F[Norm Lookup/BM25]
    B --> G[build_rag_context\nquery from user question]
    D --> G
    F --> G
    G --> H[Prompt Builder\nCASE_RAG + NORM_RAG + JSON schema]
    H --> I[7B local model\nOllama/OpenAI-compatible]
    I --> J[Postprocess\nextract JSON, ground citations,\nnegative guard]
    J --> K["<answer>{answer,citations,norms,needs_review,gaps}</answer>"]
    K --> L[evaluate_example\nfact_recall/citation_precision/\nhallucination/refusal/steps]
    L --> M[results.json + results.md]
```

```text
Сравнение рук

qwen35_base / drtulu_base / drtulu_lora:
  question -> [tool-loop: search/webterminal x N] -> <answer>JSON

7b_rag:
  question -> [deterministic local RAG top-k] -> [single 7B generation] -> <answer>JSON

Общее: одинаковый eval set, одинаковый answer JSON contract, одинаковые answer metrics.
Разное: процесс добычи контекста (agentic vs pre-retrieved), tool_call_valid/avg_steps.
```

## Вердикт: можно ли честно сравнить с 4B?

**Да, но только при разделении метрик на answer-quality и process-quality.**

Честно сравнивать с 4B DR Tulu/Qwen3.5 можно по:

- `fact_recall`
- `citation_precision`
- `hallucination_count`
- `refusal_on_negative`
- корректности/полноте `norms` и `gaps` (ручной аудит)

Нельзя напрямую трактовать как преимущество/провал:

- `tool_call_valid` — у `7b_rag` tool-loop отсутствует по дизайну.
- `avg_steps` — отражает режим, а не качество.

### Условия честного сравнения

1. **Одинаковый eval set**: тот же `pilot/eval.jsonl`, те же `pilot/cases`, те же `pilot/norms`.
2. **Одинаковый answer contract**: `<answer>{answer,citations,norms,needs_review,gaps}</answer>`.
3. **Одинаковые scorers**: не менять `eval_drtulu.py` scoring.
4. **Фиксация модели и параметров**: model_id, quantization, num_ctx, temperature, max_new_tokens, RAG budgets.
5. **Раздельный отчёт**: "answer metrics" и "process metrics".
6. **Прозрачность RAG**: логировать, что попало в контекст; при подозрении на retrieval bias запускать oracle-RAG контроль.

**Итог:** `7b_rag` можно честно сравнивать с 4B по качеству итогового ответа и заземлённости цитат. Это сравнение отвечает на вопрос "помогает ли больший локальный 7B + RAG догнать/превзойти 4B agentic подход?", но **не** отвечает на вопрос "умеет ли 7B так же хорошо пользоваться инструментами", пока не будет отдельной tool-loop руки 7B.