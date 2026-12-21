# V15 eval harness: аудит как измерительного инструмента

Дата: 2026-12-07  
Область: `artifacts/eval_bundle/eval/real_generator.py`, `artifacts/eval_bundle/eval/eval_drtulu.py`, `artifacts/eval_bundle/eval/kaggle_eval.py`, `artifacts/eval_bundle/eval/metrics_v15.py`, `scripts/kaggle/v15_eval/package.py`, `scripts/kaggle/v15_eval/draft_evidence.py`, overlay `scripts/kaggle/v15_eval/bundle_overlay/eval/v15_variants.py`.

Код не менялся; тяжёлые процессы не запускались. Выводы основаны на чтении кода и структуры `artifacts/eval_bundle/pilot_drtulu/eval.jsonl`.

## 1. `initial_messages` выбрасывает агентную траекторию

**Факт (код).** `real_generator.initial_messages()` берёт индекс последнего `user` и возвращает `messages[:last_user+1]` (`artifacts/eval_bundle/eval/real_generator.py:171-179`). `run_agent()` строит prompt как `self._augment_prompt_messages(initial_messages(messages))` (`real_generator.py:518`), затем сам запускает новый agent loop (`search`/`webterminal`) до `max_steps` (`real_generator.py:521-578`).

**Факт (fixture).** Draft-запись `lora-case-044-draft-06` содержит 9 сообщений: `system, user, assistant(tool_calls, content=""), tool, assistant(tool_calls, content=""), tool, assistant(tool_calls, content=""), tool, assistant(final)`; последний `user` имеет индекс 1 (`artifacts/eval_bundle/pilot_drtulu/eval.jsonl`, выборка первой draft-записи). Tool-call аргументы присутствуют в `assistant.tool_calls` (например `search` с query), а `assistant.content` пустой.

**Следствие до изменения.** Eval измерял не «проект по найденным материалам», а способность 4B-модели заново найти нужные документы/цитаты в ограниченном agent loop (`max_steps=8` по умолчанию, `real_generator.py:42,202,521`). Готовая траектория (уже полученные tool results с дословным текстом) отбрасывалась до генерации.

**Что изменилось сейчас (`package.py` + `draft_evidence.py`).**
- `draft_evidence.inject_evidence()` для `task=="draft"` берёт все `role=="tool"` сообщения с непустым string content, дедуплицирует по тексту, склеивает их в блок `МАТЕРИАЛЫ ДЕЛА...` и дописывает в content последнего user-сообщения (`scripts/kaggle/v15_eval/draft_evidence.py:50-113`). Ограничение размера: `MAX_EVIDENCE_CHARS = 12000`, обрезка с маркером (`draft_evidence.py:43,102-103`). Идемпотентность по `EVIDENCE_MARKER` (`draft_evidence.py:33,94-95`).
- `package.patch_draft_prompts_in_bundle()` патчит draft system/user промпт (`scripts/kaggle/v15_eval/package.py:133-142`), затем `inject_draft_evidence()` инжектит материалы (`package.py:113-129`), затем `verify_draft_prompt_markers()` fail-closed проверяет наличие патча и, если в draft есть tool-сообщения, наличие `EVIDENCE_MARKER` (`package.py:145-205`, особенно 186-202).
- Порядок в `main()`: copy -> overlay -> patch prompts -> inject evidence -> verify -> metadata (`package.py:307-315`).

**Что теперь измеряется (для draft после упаковки бандла).** Генератор по-прежнему видит только system+последний user (`initial_messages` не менялся), но последний user теперь содержит и инструкцию на проект, и уже найденные материалы. Поэтому draft-замер смещается в сторону «соблюдение формата/контракта + извлечение/компоновка проекта из предоставленных материалов». Это ближе к продуктовому разделению (поиск делает backend/инструменты, модель пишет проект), но это уже не измерение end-to-end agentic retrieval.

**Что не стало измеряться.** Качество самостоятельного поиска/выбора инструментов/восстановления после ошибок поиска для draft в упакованном Kaggle-бандле. Также не измеряется устойчивость к отсутствию materials block (кроме случаев, где tool messages отсутствуют и инъекция не выполняется).

## 2. Пустые assistant-сообщения в fixture: траектория восстановима?

**Наблюдение.** В fixture assistant-сообщения с tool call имеют `content=""`, но содержат `tool_calls` (structured) и иногда `reasoning_content` (выборка `demo-real-09-negative-01`, `lora-case-044-draft-06`).

**Восстановимость.** Аргументы tool call в данных fixture сохранены (`tool_calls[].function.{name,arguments}`) — то есть траектория частично восстановима на уровне «какой инструмент и с какими аргументами вызван». Текстовый `<tool_call>` в `content` отсутствует.

**Но текущий harness их не использует.** `real_generator` не читает `tool_calls` из fixture; он отбрасывает сообщения после last user (`real_generator.py:171-179,518`) и генерирует новую траекторию. `draft_evidence._tool_blocks()` собирает только `role=="tool"` content (`draft_evidence.py:50-64`), игнорируя `assistant.tool_calls`. `eval_drtulu.load_examples()` просто прокидывает `messages` в пример (`eval_drtulu.py:94-108`), без восстановления.

**Итог.** Потеря для текущего исполнения: не полная (аргументы есть в JSON), но практическая — pipeline их не потребляет. Для анализа/replay можно восстановить вызовы из `tool_calls`; для текущего eval это не используется.

## 3. Метрики: приёмка/сигналы

- **`tool_call_valid` / `tool_calls_valid` не влияют на приёмку.** Они считаются в `evaluate_example()` (`eval_drtulu.py:450-462,507-510`) и агрегируются (`eval_drtulu.py:531-533,548-550`), печатаются в markdown/json (`eval_drtulu.py:557-579,690-726`). Но нет порога/статуса pass-fail/gate в `run_eval()`, `write_reports()`, `kaggle_eval.main()` — функции только считают и сохраняют отчёт (`eval_drtulu.py:655-726`, `kaggle_eval.py:175-229`). `kaggle_eval.py:229` возвращает `0` даже при плохих метриках.
- **`draft_coverage=None` при отсутствии key_facts неотличим от 0 (частично, зависит от слоя).** На уровне одного примера scorer возвращает `None` когда не draft/нет key_facts (`eval_drtulu.py:355-365`; также мёртвый вариант 311-321). В `aggregate()` пустой список даёт `None` (`eval_drtulu.py:522-528,539`) и markdown рендерит `n/a` (`eval_drtulu.py:560-566`). Но в `metrics_v15._safe_mean([])` пустой список даёт `0.0` (`artifacts/eval_bundle/eval/metrics_v15.py:652-655`), поэтому `compute_content_metrics()` вернёт `draft_coverage=0.0` при отсутствии draft-примеров/ключевых фактов (`metrics_v15.py:180-204`), а `separate_format_and_content()` проставит `draft_coverage_positive_is_not_enough = content.draft_coverage > 0.0 and not format_ok` (`metrics_v15.py:236-244`) — т.е. «нет данных» не превращается в positive coverage, но становится неотличимо от «0.0» в v15-блоке.
- **`refusal_on_negative` считается только для negative.** `score_refusal_on_negative()` возвращает `None` если пример не negative (`eval_drtulu.py:418-423`); агрегатор берёт только non-None (`eval_drtulu.py:530,551-552`). Аналогично в metrics_v15 (`metrics_v15.py:626-643,194-197,204`). Для non-negative примеров метрика не применяется — это ожидаемо, но означает, что «общая refusal quality» не измеряется.

## 4. Расхождение `eval_drtulu.score_draft_atomic` vs `metrics_v15._score_draft_atomic`

**Дублирование/мёртвый код в `eval_drtulu.py`.**
- `score_draft_atomic()` определена дважды: строки `311-349` и `355-381`. В Python вторая определение переопределяет первое; первое — мёртвый код.
- `score_draft_coverage()` определена на `289-309`, но нигде не вызывается (вызов в `evaluate_example()` идёт на `score_draft_atomic`, строка `465`).

**Сравнение активной реализации.** Активная `eval_drtulu.score_draft_atomic` (`355-381`) и `metrics_v15._score_draft_atomic` (`560-598`) по сути совпадают:
- обе возвращают `None` для non-draft / пустых key_facts;
- обе собирают candidates: `[answer_text] + facts/items/draft_facts[].{quote,fact,text} + citation quotes`;
- обе считают hit по `contains_norm(candidate, fact)`.

**Небольшие расхождения.**
- Первая (мёртвая) `eval_drtulu.score_draft_atomic` (`311-349`) отличается от активной/metrics_v15: не смотрит `draft_facts` и не смотрит поле `text`; проверяет `facts/items` отдельно от citations/answer с другой структурой ветвлений. Она не исполняется.
- `metrics_v15` использует локальные `_contains_norm/_citation_quote/_get_citations` (`metrics_v15.py:415-454`), а `eval_drtulu` — свои одноимённые функции (`eval_drtulu.py:128-182`). Логика нормализации эквивалентна (lower, `ё->е`, не-алфанум в пробел, схлопывание пробелов).
- `metrics_v15` не содержит `link_cited_both`, `tool_call_valid` агрегации, `avg_steps` — это не расхождение формулы, а разный объём отчёта.

**Риск.** Две одноимённых функции в одном файле (`eval_drtulu.py:311` и `355`) — источник ошибочного чтения/правок (можно «исправить» мёртвую и не изменить поведение).

## 5. Что реально варьируется между A-E

**Варьируется только output-контракт промпта.** `v15_variants.augment_messages()` добавляет инструкцию в последнее user-сообщение (или system/новое user) (`scripts/kaggle/v15_eval/bundle_overlay/eval/v15_variants.py:371-413`). `build_output_instruction()`:
- A/`baseline`: пустая строка (`v15_variants.py:322-323`).
- B/`schema`: общий wrapper + JSON Schema (`322-332`).
- C/`schema_example`: B + example block (`334-335`).
- D/`constrained`: C + текстовая пометка о constrained decoding (`337-344`), но **без реального grammar/schema enforcement в runtime**.
- E/`evidence_pack`: schema + evidence-pack example + citation/evidence contract текстом (`346-356`).

**Не варьируется.**
- Retrieval/индекс: `CaseSearchIndex` BM25 по `load_case_docs()` (`real_generator.py:50-101,498-516`).
- Модель/веса: один `model_id`, один LoRA adapter path (`kaggle_eval.py:147-158`; `build_real_generators` создаёт base/lora генераторы один раз, `real_generator.py:620-656`).
- Agent loop: те же инструменты `search/webterminal`, тот же `max_steps/max_new_tokens`, та же логика ошибок/повторов/фоллбеков (`real_generator.py:43,358-378,433-593`).
- Кейсы/документы/eval set: один `eval_path` и `cases_dir` (`kaggle_eval.py:134-136,206-211`).

**Ограничение прогона.** `kaggle_eval.py` при нескольких вариантах переиспользует одну загруженную модель и только вызывает `generator.set_variant()` (`kaggle_eval.py:191-218`). Это экономит GPU, но означает shared model state/кэш процесса между вариантами (порядок вариантов может иметь значение только через состояние процесса, не через данные).

## 6. Дефекты (критичные/средние/косметические) и предложения

### Критичные

1. **Eval смешивал retrieval и drafting для draft (до инъекции) / остаётся смешанным для неупакованного прогона.** `initial_messages()` отбрасывает tool trace (`real_generator.py:171-179,518`). Инъекция есть только в packaging path (`package.py:310-315`), не в `real_generator`/`eval_drtulu`. Предложение: сделать режим явно параметром генератора (`mode=agentic|evidence_given`) и писать его в results meta; в `evidence_given` брать tool results из fixture напрямую в runtime (без зависимости от packaging).

2. **Нет acceptance gate по метрикам.** `tool_call_valid`, parse/schema/coverage не влияют на код возврата (`eval_drtulu.py:655-726`, `kaggle_eval.py:175-229`). Предложение: добавить опциональный `--gate`/config с порогами и non-zero exit при нарушении; отдельно gate на format и на content.

### Средние

3. **Семантика «нет данных» ломается в v15 content metrics.** `metrics_v15._safe_mean([])=0.0` (`metrics_v15.py:652-655`) => отсутствие draft/key_facts отображается как 0.0, не `n/a`/`None`. Предложение: возвращать `None`/отдельный `*_n` и рендерить `n/a`; не использовать 0.0 как default для неприменимых метрик.

4. **Дублирование/мёртвый scorer draft.** `score_draft_atomic` определён дважды (`eval_drtulu.py:311-349`, `355-381`), `score_draft_coverage` не используется (`eval_drtulu.py:289-309`, вызов на 465). Предложение: удалить мёртвые функции, оставить один канонический scorer и импортировать/переиспользовать его в v15 metrics или наоборот (один источник истины).

5. **Вариант D «constrained decoding» — только текстовая инструкция.** `v15_variants.py:337-344` добавляет фразу про grammar/schema, но генератор не передаёт schema/grammar в `model.generate()` (`real_generator.py:409-416`) и не использует constrained decoding runtime. Предложение: либо реализовать реальный constrained decoding, либо переименовать вариант в `schema_example_strict_prompt` / помечать в отчёте как prompt-only.

6. **Инъекция evidence использует только tool content, не `assistant.tool_calls`, и режет по 12000 символов.** Потенциально теряются аргументы вызовов и хвост длинных документов (`draft_evidence.py:43,50-64,101-103`). Предложение: логировать в stats число tool blocks/обрезанных символов/потерянных блоков; при необходимости включать краткий список tool calls (name+args) как provenance; сделать лимит конфигурируемым и фиксировать в metadata.

7. **Tool errors/повторы не штрафуют метрики качества ответа.** Повтор tool call приводит к fallback-ответу (`real_generator.py:559-568`), но content metrics смотрят только на финальный answer (`eval_drtulu.py:434-518`). Это нормально как раздельные сигналы, но summary может выглядеть «валидно по формату» при деградировавшем поиске. Предложение: добавить явные метрики `fallback_rate`, `repeated_tool_call_rate`, `max_steps_exceeded_rate` в основной summary.

### Косметические

8. **`render_markdown()` содержит mojibake/битую кириллицу в notes** (`eval_drtulu.py:572-580`), хотя рядом есть нормальные строки. Предложение: переписать строки в UTF-8.

9. **`evaluate_example()` сохраняет `case_docs` в каждую detail row** (`eval_drtulu.py:500`), но `write_reports()` их не пишет (`eval_drtulu.py:690-721`); лишняя память/шум в объекте. Предложение: не хранить `case_docs` в row или вынести в отдельный кэш.

10. **`v15_variants.py` в bundle/overlay содержит mojibake в docstrings/comments** (видно при чтении UTF-8; файл исторически в cp1251-подобном тексте). Предложение: нормализовать кодировку исходника.

## 7. Допустимые и недопустимые выводы после изменений

### Допустимые (с оговорками)

- Для **упакованного** Kaggle-бандла после `package.py` (overlay+patch+evidence injection): сравнивать варианты A-E по **формату/схеме/цитируемости/компоновке draft-ответа при заданных материалах** на тех же draft-кейсах.
- Измерять, уменьшают ли schema/example/evidence-pack инструкции число format/schema ошибок и пустых/непарсируемых ответов (`metrics_v15` format metrics).
- Фиксировать регрессии/улучшения `draft_coverage` как «покрытие key_facts в ответе при наличии materials block», при одинаковом eval set и одинаковом generator setup.
- Анализировать failure modes генератора (fallbacks, truncation, parse_status, repeated_tool_call) как operational telemetry.

### Недопустимые

- Нельзя трактовать улучшение draft после инъекции как доказательство улучшения **поиска/agentic retrieval**: retrieval из траектории выброшен генератором и заменён подстановкой tool results.
- Нельзя обобщать на продуктовый end-to-end сценарий «модель сама нашла и сама написала» — это другая задача.
- Нельзя делать статистически сильные выводы о качестве (n мало: в выборке видно минимум 1 negative + 1 draft; полный n не подтверждён запуском здесь; с v5 draft-кейсов 9, из них 4 val с неподтверждённой контаминацией). Любой вывод только предварительный.
- Нельзя считать вариант D доказательством эффекта constrained decoding: в коде это prompt-only.
- Нельзя интерпретировать `draft_coverage=0.0` из v15 content metrics как «точно измеренный ноль» без проверки `n`/применимости (см. дефект 3).
- Нельзя использовать этот harness как gate production-безопасности: нет порогов приёмки, нет проверки юридической корректности beyond string containment/quote matching, нет проверки effective dates/norm validity.

## Топ-5 дефектов (с номерами строк)

1. **Контракт измерения draft смещён/неявен: траектория выбрасывается, evidence подставляется только packaging-скриптом.** `real_generator.py:171-179` (`initial_messages` режет до последнего user), `real_generator.py:518` (использует truncated messages), `draft_evidence.py:50-113` (инъекция tool results в user), `package.py:133-142,310-315` (инъекция только при сборке бандла).
2. **Дублированный/мёртвый draft scorer — риск ложных правок и расхождений.** `eval_drtulu.py:289-309` (`score_draft_coverage` не вызывается), `eval_drtulu.py:311-349` (первая `score_draft_atomic`, мёртвая), `eval_drtulu.py:355-381` (активная `score_draft_atomic`), вызов только `eval_drtulu.py:465`.
3. **v15 content metrics маскируют «нет данных» как 0.0.** `metrics_v15.py:180-204` (`draft_coverage=_safe_mean(draft_scores)`), `metrics_v15.py:652-655` (`_safe_mean([])=0.0`), при этом `eval_drtulu.py:522-528,539` возвращает `None` для пустых агрегатов.
4. **Нет gate/порога приёмки: tool/format/content метрики не блокируют результат.** `eval_drtulu.py:507-515,531-553,655-726` (только расчёт/запись), `kaggle_eval.py:175-189,206-229` (печать/exit 0).
5. **Вариант D заявлен как constrained decoding, но реализован как prompt-only.** `v15_variants.py:337-344` (текст инструкции), `real_generator.py:409-416` (`generate()` вызывает модель без schema/grammar constraint), `kaggle_eval.py:191-205` (только `set_variant`).

## Наблюдения по evidence injection (риск измерения)

- Берутся только `role=="tool"` string contents (`draft_evidence.py:50-64`); `assistant.tool_calls` не используются.
- Лимит 12000 символов (`draft_evidence.py:43,102-103`) без отчёта о потерянном хвосте в results.
- Проверка packaging fail-closed требует marker при наличии tool messages (`package.py:186-202`), но не проверяет полноту/обрезку/соответствие key_facts.
