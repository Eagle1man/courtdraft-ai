# V15 OOM Risk Analysis (read-only)

Дата: 2026-12-08  
Режим: read-only анализ (без изменения кода/данных, без запусков, без правок конфигурации)

## Вопрос и ограничения

- Вопрос: почему прогон v15 упал по памяти (OOM) в `schema_example` и `constrained` и как это пережить в следующем прогоне.
- Это разбор по сохранённым артефактам и исходникам, а не воспроизведение: настройки GPU/VRAM не менялись и запуском не перепроверялись.
- Оценки токенов приблизительные: для смешанного русского/английского текста ориентир ~2–3 символа на токен; это оценка, а не измерение.
- Факты об OOM берутся из записей `results_details.jsonl`, а не из сводки.

## Сбой OOM в v5 (факты из артефактов)

Записи: `artifacts/kaggle/v15_output_v5/v15/v15_schema_example/results_details.jsonl` и `artifacts/kaggle/v15_output_v5/v15/v15_constrained/results_details.jsonl` (обе с `case_id=gold-case-2-101-2025`, `id=gold-case-2-101-2025-draft-01`, `task=draft`).

| Вариант | parse_status / finish_reason | generated_tokens | Текст ошибки (ключевые числа) |
|---|---|---|---|
| `schema_example` | `generator_error` / `fallback` (`needs_review=true`, `draft_coverage=0.0`) | `null` | `CUDA out of memory. Tried to allocate 4.87 GiB. GPU 0 has a total capacity of 14.56 GiB of which 4.38 GiB is free. Including non-PyTorch memory, this process has 10.18 GiB memory in use. Of the allocated memory 8.76 GiB is allocated by PyTorch, and 1.29 GiB is reserved by PyTorch but unallocated.` |
| `constrained` | `generator_error` / `fallback` (`needs_review=true`, `draft_coverage=0.0`) | `null` | `CUDA out of memory. Tried to allocate 1.03 GiB. GPU 0 has a total capacity of 14.56 GiB of which 280.81 MiB is free. Including non-PyTorch memory, this process has 14.29 GiB memory in use. Of the allocated memory 12.12 GiB is allocated by PyTorch, and 2.04 GiB is reserved by PyTorch but unallocated.` |

У обеих записей `gaps=["generator_error"]`, `answer_text`/`raw` содержат `generator_error:...`, `truncated=false`, `generated_tokens=null`. В метриках обеих: `steps=3`, `tool_calls_total=2`, `tool_calls_valid=2` — сбой случился не на первом prefill, а после двух tool-вызовов, на уже выросшем промпте.

## 1. Что реально запускается (по коду)

### 1.1 Загрузка модели и квантизация (HF + bitsandbytes, не vLLM)

- Стек: `transformers` + `bitsandbytes` + `peft`, загрузка через `AutoModelForCausalLM.from_pretrained` (с fallback на `AutoModelForImageTextToText` / `Qwen3_5ForConditionalGeneration`). vLLM (`vllm`, `LLM(`) не используется. `artifacts/kaggle/v15_bundle/eval/real_generator.py:280-294`, `:322-335`.
- Модель по умолчанию: `DEFAULT_MODEL_ID = "allenai/DR-Tulu2-4B"`. `real_generator.py:40`.
- 4-bit квантизация включена по умолчанию: `load_in_4bit: bool = True`, `BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_use_double_quant=True, bnb_4bit_compute_dtype=bfloat16)`. `real_generator.py:193`, `:203`, `:298-306`.
- dtype: `torch_dtype` по умолчанию `"auto"` (`dtype_arg = "auto"`, `torch_dtype=dtype_arg`), compute dtype для 4bit — `bfloat16`. `real_generator.py:194`, `:204`, `:300`, `:308-318`.
- Размещение: `device_map="auto"` по умолчанию; передаётся в `from_pretrained`. `real_generator.py:190`, `:200`, `:314-318`, `:328`.
- Offload/`max_memory`/`low_cpu_mem_usage`/явное управление `device_map` под VRAM: **не заданы** (в `model_kwargs` только `device_map`, `trust_remote_code`, опционально `quantization_config`, `torch_dtype`). `real_generator.py:314-318`.
- LoRA адаптер подгружается поверх модели через `PeftModel.from_pretrained` (без слияния/merge весов). `real_generator.py:349-356`.

### 1.2 Генерация (длина, шаги, кэш)

- Лимит новой длины: `DEFAULT_MAX_NEW_TOKENS = 768`; прокидывается в `max_new_tokens` у `generate()`. `real_generator.py:41`, `:191`, `:201`, `:391`, `:410-416`.
- Лимит шагов агента: `DEFAULT_MAX_STEPS = 8` (до 8 итераций на один пример, не на токены). `real_generator.py:42`, `:192`, `:202`, `:521-578`.
- Вызов генерации: `model.generate(**inputs, max_new_tokens=max_new_tokens, do_sample=False, pad_token_id=..., eos_token_id=...)`. `real_generator.py:409-416`.
- Нет `max_length`/`max_model_len`/`max_seq_len`/обрезки промпта нигде: `tokenizer(prompt_text, return_tensors="pt")` без `truncation`, без `max_length`. `real_generator.py:395-401`.
- `use_cache` явно не задаётся (по умолчанию True, KV-кэш используется), `attn_implementation`/flash-attn не задаются, `num_beams` не задаются, sampling выключен (`do_sample=False`). `real_generator.py:409-416`.
- Batch = 1 (один prompt за вызов, один `generate`). История/повторные вызовы не батчируются. `real_generator.py:401`, `:410-418`; цикл по примерам последовательный. `eval_drtulu.py:676-681`.
- Очистки памяти: `gc.collect()` / `torch.cuda.empty_cache()` / `torch.cuda.ipc_collect()` **отсутствуют**. `PYTORCH_CUDA_ALLOC_CONF` в коде не выставляется. (Проверено поиском по `eval/real_generator.py`, `eval/eval_drtulu.py`, `eval/kaggle_eval.py`.)
- `device_map` всегда по умолчанию `"auto"` (нет варианта `max_memory={0:...,"cpu":...}` или offload). `real_generator.py:190`, `:314`.

### 1.3 Kaggle entrypoint / порядок вариантов

- Kaggle eval загружает генераторы с `load_in_4bit=True`, параметры `max_new_tokens` и `max_steps` берутся из CLI/env (`DRTULU_MAX_NEW_TOKENS`, default 768; `DRTULU_MAX_STEPS`, default 8). `kaggle_eval.py:119-120`, `:147-154`, `:169-170`.
- Варианты выполняются последовательно на одном загруженном наборе генераторов, **модель между ними не выгружается и память не сбрасывается** (цикл с `set_variant()` на каждый вариант). `kaggle_eval.py:161-218` (цикл `for variant in variants`, внутри `set_variant`, затем `run_eval`).
- `run_eval` прогоняет всё последовательно: цикл по примерам без try/except на уровне примера и без очистки памяти между примерами. `eval_drtulu.py:655-682`.

### 1.4 Добавка варианта к промпту (главный источник роста)

- Варианты: `baseline/schema/schema_example/constrained/evidence_pack`. `v15_variants.py:136-144`.
- `augment_messages()` дописывает инструкцию к последнему `user`-message (если user нет — к последнему system; если нет ни одного — создаёт user). `v15_variants.py:371-413` (поиск последнего `role=="user"`: `:392-397`, добавление текста: `:407-412`).
- Длины добавок (символы; измерено на текущем коде `build_output_instruction`; оценка токенов при ~2–3 символах/токен):
  - `baseline`: 0 символов.
  - `schema`: 2248 символов (~750–1124 токена).
  - `schema_example`: 2953 символа (~984–1477 токенов).
  - `constrained`: 3071 символ (~1024–1536 токенов) = schema + example + просьба constrained decoding.
  - `evidence_pack`: 3335 символов (~1112–1668 токенов) = schema + evidence-pack example + контракт цитирования.
  Источник сборки текста: `v15_variants.py:294-358` (блоки схемы/примера), `:302-309` (few-shot), `:329-356` (инструкции). Важно: `constrained_decoding_enforced=False` в метаданных (`v15_variants.py:454-461`) — грамматика на уровне HF `generate()` не форсируется.

## 2. Как пример превращается в промпт (важно)

### 2.1 Полный prompt на входе генератора

- `evaluate_example()` передаёт `messages` примера в генератор. `eval_drtulu.py:435-438`.
- `run_agent()` берёт `initial_messages(messages)` = system + user до последнего user (предзапечённые tool-сообщения из eval отбрасываются), затем применяет variant-добавку. `real_generator.py:171-179`, `:518`.
- Для `gold-case-2-101-2025-draft-01` (один draft из eval): `messages` в `eval.jsonl` = 4 (system/user/tool/tool), суммарно 13217 символов; `user` = 6732 символа, `system` = 1046 символов, tool-сообщения = 3326 и 2113 символов (в `initial_messages` они не попадают). Источник: `artifacts/kaggle/v15_bundle/pilot_drtulu/eval.jsonl`, запись `id=gold-case-2-101-2025-draft-01`.

Оценка полного промпта (символы / 3..2 = токены, приблизительно):
- system + user (без addendum): 1046 + 6732 = 7778 символов ≈ 2593–3889 токенов.
- + `schema_example` addendum (2953): ≈ 10731 символов ≈ 3577–5366 токенов.
- + `constrained` addendum (3071): ≈ 10849 символов ≈ 3616–5425 токенов.
- + `evidence_pack` addendum (3335): ≈ 11113 символов ≈ 3704–5557 токенов.
- + `schema` addendum (2248): ≈ 10026 символов ≈ 3342–5013 токенов.

### 2.2 Что происходит внутри агентного цикла

- До 8 шагов: на каждом шаге модель генерирует, при tool-call ответ инструмента дописывается в `prompt`, затем следующая генерация идёт по всему выросшему промпту. `real_generator.py:521-578` (append assistant: `:539`, `:543`; append tool result: `:577`; вызов `self.generate(prompt, tools=tools)` на каждой итерации).
- Максимум 8 шагов (`DEFAULT_MAX_STEPS`). `real_generator.py:42`, `:521`.
- Tool-ответы бывают длинными: `search` возвращает JSON с top_k=5 snippets (snippet до ~240 символов). `real_generator.py:72-121`, `:435-437`. `webterminal` возвращает вывод команды (может быть длинным; ограничения в этом слое нет — зависит от команды). `real_generator.py:438-466`.
- Каждый шаг добавляет к N-му вхождению полный prompt + новый ответ assistant/tool. Повторный prefill становится дороже.

### 2.3 Оценка пикового контекста (гипотеза, не измерение)

- Главный пик памяти у `generate()`: входной промпт (prefill) + KV-cache (prefill + сгенерированные токены) + промежуточные активации/буферы. Точных замеров нет.
- Для 2-101 draft с addendum schema_example/constrained промпт на входе уже ~3.6k–5.4k токенов (оценка). С tool-циклом и ростом истории на несколько шагов он может достигать 6–8k токенов (оценка, не факт), плюс `max_new_tokens=768` на генерацию. `real_generator.py:391`, `:412`, `:521`.
- К v6: runbook фиксирует, что в v6 промпт длиннее (addendum + evidence в конце user), и у `gold-case-2-101-2025-draft-01` evidence-часть = 5872 символа; evidence-часть ограничена `MAX_EVIDENCE_CHARS = 12000` (это лимит не всего user-content: сам user у кейса 6732 символа). `docs/evaluation/V15_RUNBOOK_V6.md:66`, `:70`, `:80`, `:87`.

## 3. Почему OOM случился в `schema_example` / `constrained`, а не в других

Наблюдения:

- В v5 OOM был только у `gold-case-2-101-2025-draft-01` и только в `schema_example` и `constrained` (см. сводку v5 и postrun-отчёт). `docs/evaluation/V15_DRAFT_RESULT_V5.md:45-47`, `:49-52`, `:84-87`; `docs/evaluation/V15_RUNBOOK_V6.md:100-101`, `:110`.
- При этом остальные задачи по кейсу 2-101 (parties/fact/norm/link/negative) отработали: в `schema_example` 10 не-draft записей, из них одна `norm-05` — `invalid_json` (487 токенов), остальные `valid_json`; в `constrained` все 10 `valid_json`; `generator_error` только у draft. `artifacts/kaggle/v15_output_v5/v15/v15_schema_example/results_details.jsonl`; то же в `v15_constrained/results_details.jsonl`.
- Значит, OOM не воспроизводится на всех задачах кейса подряд; отказ именно на draft с его длинным user-сообщением 6732 символа.
- Draft 2-101 в том же прогоне в других вариантах:
  - `baseline`: `parse_status=no_answer`, `finish_reason=fallback`, `generated_tokens=null`, `answer_len=51` (это не OOM: исчерпаны 8 шагов, `gaps=["max_steps_exceeded"]`). `v15_baseline/results_details.jsonl` (запись draft 2-101).
  - `schema`: `parse_status=valid_json`, `generated_tokens=692`. `v15_schema/results_details.jsonl`.
  - `evidence_pack`: `parse_status=valid_json`, `generated_tokens=165`. `v15_evidence_pack/results_details.jsonl`.

Вероятные причины, по убыванию уверенности:

1. **Самый длинный вход именно у schema_example/constrained.** Они дописывают addendum к длинному user-сообщению 6732 символа: +2953 / +3071 символов к user-content. `real_generator.py:252-263`, `:518`; `v15_variants.py:334-344`, `:371-413`. `schema` короче (+2248), `baseline` 0. `v15_variants.py:322-332`.
2. **evidence_pack длиннее constrained по addendum (+3335), но там всё прошло.** Значит, длина сама по себе не единственный фактор: важна комбинация длинного промпта, tool-цикла и свободной/зарезервированной памяти в момент вызова. `v15_variants.py:346-356`; подтверждение: у evidence_pack draft 2-101 `generated_tokens=165`.
3. **Пик памяти приходится на границу свободной VRAM.** В schema_example при OOM свободно ~4.38 GiB, а просили 4.87 GiB; в constrained свободно ~0.28 GiB, просили 1.03 GiB, при этом процесс уже занимал 14.29 GiB. Это похоже на фрагментацию/резерв под KV-cache и активации, а не только на «промпт слишком длинный». `eval_drtulu.py:676-681`; очистки `empty_cache/gc.collect` нет ни в `real_generator.py`, ни в `eval_drtulu.py`, ни в `kaggle_eval.py`.
4. **Нет очистки между вариантами/примерами/шагами.** `generate()` освобождает память только сборщиком мусора; prompt в tool-цикле растёт, а `_augment_prompt_messages` применяется один раз в начале. `real_generator.py:252-263`, `:380-431`, `:518`. `constrained` по факту не отличается грамматикой от schema_example (только текстом инструкции; `constrained_decoding_enforced=False`). `v15_variants.py:454-461`.
5. **Draft, а не все задачи 2-101:** draft имеет самый длинный user (6732 символа) и самый большой footprint сообщений в eval (13217 символов); кроме того, draft-генерация самая длинная по токенам (у schema draft 692 токена). `pilot_drtulu/eval.jsonl` (запись draft 2-101); `v15_schema` draft 2-101 `generated_tokens=692`.

Итог раздела: OOM вероятностный, зависит от свободной/фрагментированной VRAM в момент вызова, а не только от длины промпта; но длинный промпт + KV-cache + tool-история увеличивают вероятность (и стоимость каждого следующего prefill).

## 4. Retry при OOM / обработка ошибок

- **Retry при OOM отсутствует.** `generate()` не ловит OOM и не повторяет вызов. `real_generator.py:380-431`.
- `run_agent()` не обрабатывает OOM и не уменьшает `max_new_tokens`. `real_generator.py:473-594`.
- Ошибка ловится общим `try/except Exception` в `__call__()`: любое исключение (включая CUDA OOM) превращается в fallback-ответ `generator_error:{exc}` с `parse_status="generator_error"`, `answer_finish_reason="fallback"`, `answer_generated_tokens=None`, `answer_truncated=False`; текст исключения попадает в answer. `real_generator.py:595-609`.
- `evaluate_example()` имеет только общий `except Exception`, который подставляет `generator_error` (строка выше), но в этом прогоне туда попадал уже обработанный `__call__`. `eval_drtulu.py:437-441`.
- `run_eval()` не ловит ошибки на уровне примера и не делает cleanup между примерами. `eval_drtulu.py:676-682`.
- Следствие: OOM не отличается от прочих ошибок и не повторяется; при следующем запуске память могла быть распределена иначе (в constrained видно 14.29 GiB in use и 2.04 GiB reserved but unallocated), поэтому повтор без принудительного освобождения кэша не гарантирован.

## 5. Рычаги снижения риска (по коду)

OOM происходит при пиковой VRAM. Ниже рычаги, которые реально есть в коде/окружении; порядок строк не является приоритетом.

| Настройка | Текущее (файл:строка) | Риск | Минимальное безопасное изменение |
|---|---|---|---|
| `max_new_tokens` | 768 по умолчанию: `real_generator.py:41`, `:191`, `:201`, `:391`, `:412`; CLI/env: `kaggle_eval.py:119`, `:152`, `:169`; `build_real_generators`: `real_generator.py:627`, `:640`, `:652` | Каждый сгенерированный токен держит KV-cache и продлевает decode; при длинном промпте это прямая добавка к пику | Понижать осторожно (768 → 512, для draft можно 384) и проверять полноту ответа: `finish_reason=length` уже классифицируется (`real_generator.py:124-137`, `:422-430`) |
| Длина входного промпта (tokenizer truncation / max prompt tokens) | Не ограничена: `real_generator.py:395-401` | Промпт целиком уходит в prefill; для 2-101 с addendum и tool-историей это главный вклад в KV-cache | Ввести tokenizer truncation/`max_length` с бюджетом и обязательным сохранением system + вопроса + evidence; иначе риск потерять доказательства |
| evidence/user addendum для длинного draft | Addendum дописывается в user (`v15_variants.py:371-413`); evidence-часть ограничена 12000 символами (`V15_RUNBOOK_V6.md:66`, `:70`, `:80`); пост-обрезки перед `generate()` нет (`real_generator.py:252-263`) | Прямо увеличивает промпт самого длинного кейса (2-101) | Уменьшать addendum/evidence для draft или ввести бюджет с приоритетом цитат; проверять provenance и полноту через метрики, а не на глаз |
| Освобождение CUDA-кэша и GC между примерами/вариантами | Не вызывается: `eval_drtulu.py:676-682`; в генераторе нет: `real_generator.py:595-609` | Занятая и зарезервированная память (в constrained: 2.04 GiB reserved) накапливается | `gc.collect()` + `torch.cuda.empty_cache()` между примерами и вариантами — дешёвое и безопасное изменение; само по себе может не хватить |
| Последовательные варианты на одной загруженной модели | `kaggle_eval.py:194-218` | Память не сбрасывается между вариантами; каждый следующий стартует с уже занятой VRAM | Оставить как есть для корректности или перезапускать процесс/генератор между вариантами, если памяти мало |
| Batch size | 1: `real_generator.py:410-418`, `eval_drtulu.py:676-681` | Уже минимальный пик по батчу | Менять не нужно |
| `max_steps` | 8 по умолчанию: `real_generator.py:42`, `:192`, `:521`; CLI: `kaggle_eval.py:120`, `:153` | Каждый шаг добавляет tool-ответ к промпту и повторяет prefill | Уменьшить до 4–6 для draft или ограничить рост истории |
| Размер tool-output (search snippets / webterminal output) | Snippet до 240 символов, top_k=5: `real_generator.py:72-121`, `:435-437`; tool loop: `:521-578` | Tool-выводы копятся в промпте и могут быть длинными (webterminal) | Ограничить длину tool-ответов (например, обрезать webterminal output) |
| Offload/нижний VRAM (`max_memory`, CPU/disk offload) через `device_map` | `"auto"`, без `max_memory`: `real_generator.py:314-318`, `:328` | Без явного offload часть весов/активаций может не поместиться | Задать `max_memory` для GPU и разрешить CPU offload (медленно, но безопасно по памяти) |
| Фрагментация: `PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True` | В коде не выставляется; может задаваться окружением Kaggle/kernel (вне eval-кода) | При фрагментации OOM возможен даже при заметном свободном объёме | Явно выставить `expandable_segments:True` в окружении; проверить на версии PyTorch/CUDA |
| Модель/квантизация/класс загрузки | `real_generator.py:40`, `:298-318`, `:324-335` | Определяет базовый расход VRAM (4-bit NF4 уже включён) | Не менять в рамках OOM-фикса; это отдельное решение с замером качества |

## 6. Настройки против риска: сводка для длинного кейса

| Параметр | Текущее значение | Роль в gold-case-2-101 (draft, длинный кейс) | Возможное безопасное изменение |
|---|---|---|---|
| `max_new_tokens` | 768 (`real_generator.py:41`, `:391-412`; `kaggle_eval.py:119`, `:152`) | Большой: длинный draft + длинный промпт => decode/KV добавляют VRAM | Снизить до 512 (для draft можно 384), перезамерить |
| `max_steps` | 8 (`real_generator.py:42`, `:521`; `kaggle_eval.py:120`) | Большой: каждый tool-ответ удлиняет промпт | Снизить до 4–6 для draft/длинных кейсов |
| Ограничение длины промпта | Нет (`real_generator.py:395-401`) | Большой: промпт не ограничен, draft 2-101 уже длинный (user 6732 символа + addendum) | Ввести tokenizer truncation/`max_length`, сохраняя system + вопрос + evidence |
| Addendum варианта | schema_example +2953, constrained +3071, evidence_pack +3335 символов (`v15_variants.py:294-358`) | Большой: добавляет ~1–1.7k токенов к длинному user | Для draft оставить schema/example только с измеренным бюджетом |
| Evidence/user pack (v6) | evidence-часть 5872 символа у 2-101, лимит 12000 (`V15_RUNBOOK_V6.md:70`, `:80`, `:87`) | Большой: длинный user увеличивает prefill/KV | Ограничить evidence (по числу фрагментов/символов) и проверять полноту |
| Квантизация модели | 4-bit NF4 + double quant, compute bf16 (`real_generator.py:298-306`) | Средний: уже экономит, но KV/активации не сжаты | Не менять; 8-bit хуже, 4-bit уже минимум |
| `device_map` / offload | `"auto"`, без `max_memory` (`real_generator.py:190`, `:314-328`) | Большой: нет принудительного offload на CPU | Задать `max_memory` для GPU и CPU offload (медленнее) |
| Очистка CUDA cache / GC | Нет (`eval_drtulu.py:676-682`, `real_generator.py:595-609`) | Большой: после OOM/в constrained свободно 0.28 GiB | `gc.collect()` + `torch.cuda.empty_cache()` между примерами и перед retry |
| Последовательность вариантов | Одна модель, без сброса (`kaggle_eval.py:194-218`) | Средний: память не возвращается между вариантами | Перезапуск процесса/сброс между вариантами |
| Batch size | 1 (`real_generator.py:410-418`) | Низкий (уже минимум) | Не менять |
| `do_sample` / beams | `do_sample=False`, beams не заданы (`real_generator.py:413`) | Низкий | Не менять |
| `PYTORCH_CUDA_ALLOC_CONF` | Не задан в коде | Средний: возможна фрагментация (сообщение PyTorch прямо предлагает expandable_segments) | Выставить `expandable_segments:True` и перезамерить |
| Retry при OOM | Нет (`real_generator.py:595-609`, `:380-431`; `eval_drtulu.py:437-441`) | Большой: любой OOM сразу превращается в `generator_error` | 1 retry с уменьшенным `max_new_tokens`/очисткой + поле `oom_retried` |

## 7. Вердикт и вероятность в v6

**Вероятность повторения OOM на `gold-case-2-101-2025-draft-01` в v6: высокая (но не гарантированная).**

Обоснование:

- В v5 OOM затронул ровно этот draft в 2 из 5 вариантов (`schema_example`, `constrained`) на GPU с 14.56 GiB доступной памяти. `V15_DRAFT_RESULT_V5.md:45-47`, `:84-87`; OOM-записи в `v15_schema_example/results_details.jsonl` и `v15_constrained/results_details.jsonl`.
- В v6 контекст промпта для draft не уменьшился: runbook фиксирует новую сборку (addendum + evidence в user), у 2-101 evidence-часть 5872 символа, лимит evidence 12000. Причины OOM при этом не устранены. `V15_RUNBOOK_V6.md:5`, `:70`, `:80`, `:84-88`, `:110`, `:224`, `:255`.
- Ни один из рычагов памяти не изменён: нет ограничения промпта, нет cleanup CUDA cache/GC, нет retry с уменьшением длины, `max_new_tokens` по-прежнему 768, `max_steps` 8, batch=1, но без offload. `real_generator.py:41-42`, `:391-431`, `:521`, `:595-609`; `eval_drtulu.py:676-682`; `kaggle_eval.py:119-120`, `:194-218`.
- В constrained OOM произошёл при почти полностью занятой VRAM (0.28 GiB free, 14.29 GiB in use), что говорит о накопленной памяти за прогон, а не только о длине одного промпта.

Честная оговорка: OOM вероятностный, зависит от свободной VRAM в момент вызова, фрагментации и версии окружения. В v6 окружение может отличаться, и один прогон не докажет ни риск, ни его отсутствие. Точный прогноз без замера пиковой VRAM невозможен.

## Что важно понять прежде чем что-то менять

- OOM попадает в `generator_error`/fallback (`parse_status=generator_error`, `finish_reason=fallback`, `generated_tokens=null`, `draft_coverage=0.0`, `gaps=["generator_error"]`), а не в содержимое ответа модели. `real_generator.py:595-609`; OOM-записи в v5 JSONL.
- В сводках такой ответ занижает coverage и качество, если его считать как ответ. Runbook v5/v6 требует трактовать это как `run_error`/guard-fail (`draft_run_errors == 0` для приёмки). `V15_DRAFT_RESULT_V5.md:43-52`, `:84-87`; `V15_RUNBOOK_V6.md:86-88`, `:110-116`, `:224`.
- Практический вывод: сначала повторить прогон на draft-кейсах с уменьшенным `max_new_tokens`/`max_steps` и cleanup CUDA-кэша, затем менять VRAM/offload-настройки, и только потом трогать модель/квантизацию.

## Приоритетные шаги для следующей правки (после анализа)

1. `real_generator.py:380-431` — добавить обработку OOM в `generate()` и retry с уменьшенным `max_new_tokens`.
2. `real_generator.py:595-609` — не терять тип ошибки: различать OOM от прочих исключений.
3. `eval_drtulu.py:676-682` — `gc.collect()` + `torch.cuda.empty_cache()` между примерами.
4. `kaggle_eval.py:194-218` — освобождать память между вариантами (или перезапускать генератор).
5. `kaggle_eval.py:119-120` / `real_generator.py:41-42` — снизить `max_new_tokens`/`max_steps` для draft.
6. `v15_variants.py:294-358` — сократить addendum для draft или сделать бюджет-aware.
