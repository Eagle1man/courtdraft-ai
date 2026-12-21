# V15 / Phase 0 — Audit: structured draft output contract after Kaggle v14

Дата аудита: 2026-06-12 (локальный аудит по артефактам репозитория).
Режим: read-only, без git/сети. Код не менялся.

## Объём аудита (фактически прочитано)

- ТЗ: `C:\Users\diorl\AppData\Local\Temp\opencode\uploads\8d5c3e07-aba9-433a-a971-2505b1f1238b\writing-block (20).md` (разделы 1-4, 7-12, строки 1-306).
- Eval bundle: `artifacts/eval_bundle/eval/eval_drtulu.py`, `drtulu_parser.py`, `real_generator.py`, `kaggle_eval.py`.
- Результаты: `artifacts/v7/eval_lora/results.json`, `artifacts/v6/eval_promptfix_v14/results.json`.
- Логи Kaggle: `artifacts/v7/eval_lora/courtdraft-drtulu-eval-lora.log`, `artifacts/v6/eval_promptfix_v14/courtdraft-drtulu-eval-lora.log`.
- Eval dataset: `artifacts/eval_bundle/pilot_drtulu/eval.jsonl` (draft-примеры `lora-case-044-draft-06`, `lora-case-045-draft-06`).
- Kaggle scripts: `scripts/kaggle/patch_draft_prompts.py`, `scripts/kaggle/eval_lora/entry.py`, `scripts/kaggle/README.md` (наличие), `docs/KAGGLE_GPU_EVAL.md`.

Ограничение evidence: в сохранённых `results.json` нет поля `answer_json` и нет raw `output`; логи содержат только stdout/stderr Kaggle (установка, загрузка модели, итоговый summary), без per-example raw ответов модели. Поэтому ниже разделены «факт из сохранённого отчёта/кода» и «что нельзя подтвердить без raw output».

## 1. Как evaluator парсит `<answer>`, `answer_json`, citations и считает метрики

### 1.1 Парсинг (`artifacts/eval_bundle/eval/drtulu_parser.py`)

- `ToolCall`/`ParsedResponse` dataclasses: строки 30-42.
- `parse_tool_calls(text)` (44-60): regex `_TOOL_CALL_RE` (`<tool_call><function=NAME>...<parameter=KEY>VALUE</parameter>...</function></tool_call>`, 18-25) собирает имя и параметры (stripping одного ведущего/хвостового `\n` у value, 54-57).
- `extract_answer(text)` (63-82):
  - берёт **последний** `<answer>...</answer>` (`matches[-1]`, 65-68);
  - пустое тело -> `("", None, "empty_answer")` (69-70);
  - `json.loads(raw)`; при ошибке пытается fenced ```json {...}``` (74-79);
  - при JSONDecodeError -> `(raw, None, "json_decode_error: ...")` (78-79);
  - если распарсилось не в dict -> `(raw, None, "answer_not_object")` (80-81);
  - успех -> `(raw, parsed_dict, None)` (82);
  - **если `<answer>` тега нет вообще** -> `(None, None, None)` (66-67).
- `parse_response(text)` (85-93): возвращает `ParsedResponse(tool_calls=parse_tool_calls(text), answer_text=..., answer_json=..., answer_parse_error=...)`.
- `validate_tool_call` (96-108): ошибки `empty_name`, `unknown_tool` (если передан allowed_tools), `empty_param_key`, `null_param:*`.

### 1.2 Извлечение ответа/citations (`eval_drtulu.py`)

- `get_answer_text(answer_json, parsed)` (134-142): если `answer_json` dict — берёт первый непустой строковый ключ из `answer/text/output/final` (136-140), иначе `json.dumps(answer_json)` (141); если `answer_json` не dict — `parsed.answer_text or ""` (142).
- `get_citations(answer_json)` (145-151): только если `answer_json` dict и `answer_json["citations"]` — list; возвращает только dict-элементы.
- `citation_quote(citation)` (154-161): первый непустой `quote|snippet|text`.
- `citation_quote_present(citation, doc_text)` (164-170): точное вхождение quote в doc_text, иначе нормализованное вхождение.

### 1.3 Подсчёт метрик (`eval_drtulu.py`)

`evaluate_example` (423-488):
- вызывает генератор `generator(messages, example=example.raw)` (427); исключение генератора превращается в fallback `<answer>` с `generator_error` (428-429).
- парсит raw output через `parse_response` (431-434).
- `cit_ok, cit_total = score_citation_precision(answer_json, case_docs)` (436).
- `halluc_count = score_hallucination_count(answer_json, case_docs, answer_text)` (437).
- trace: берёт `generator.last_trace` если есть (438-448); иначе считает trace по tool_calls из финального ответа (440-448). Для `RealGenerator` используется `last_trace` (см. п.4), поэтому tool-valid оценивает tool calls агентного цикла, а не tool calls финального `<answer>`.
- `tool_valid = (tool_valid_n == tool_total) if tool_total else None` (451).
- `refusal = score_refusal_on_negative` (452), `fact_recall` (453), `draft_coverage = score_draft_atomic(...)` (454, имя метрики = draft_coverage, функция = score_draft_atomic), `link_accuracy` (455), `link_cited` (456).
- `steps = tool_total + (1 if parsed.answer_text is not None else 0)` (459).

Функции метрик:
- `score_fact_recall` (173-205): возвращает `None` для `expected.should_abstain`, `meta.negative`, `task=="draft"`, `expected.ambiguous` (174-181). Считает долю попаданий `key_facts/answer_contains` в `answer_text` или в quote citations (183-198); если key_facts нет — по `gold_quote` (199-204); иначе `None`.
- `score_citation_precision` (208-227): итерирует citations; считает только citation с непустым quote (`total += 1` только при quote, 213-217). doc_id сопоставляется по exact/suffix/endswith (219-224). `ok` если quote найден в doc_text (raw или normalized). Возвращает `(ok,total)`.
- `score_hallucination_count` (230-264): считает missing/неверифицируемые citations (245-246) + неподдержанные числа из ответа. Если citations есть — неподдержанные числа считаются относительно cited quotes+docs (250-258). Если citations нет — числа считаются неподдержанными только когда `answer_json` dict и `needs_review` не truthy (259-263); при `needs_review==true` и отсутствии citations числовой штраф не добавляется.
- `score_tool_call_valid` (265-275): при отсутствии tool calls в parsed ответе возвращает `(True,0,0)`.
- `score_draft_coverage` (278-297): **определена, но не вызывается**.
- `score_draft_atomic` (300-337): первая версия (EN docstring) — проверяет answer_text, citations quotes, facts/items quote|fact.
- `score_draft_atomic` (344-369): **вторая версия перезаписывает первую** (RU docstring). Активная логика: только для `task=="draft"`, берёт `key_facts`, строит candidates = `[answer_text] + facts/items/draft_facts.quote|fact|text + citation quotes` (354-364), доля key_facts, найденных по `contains_norm` в любом candidate (366-369). `None` если не draft или нет key_facts.
- `score_link_accuracy` (372-390): только link; predicted из JSON `same_event` bool или по маркерам в тексте; `None` если нет expected/link_status или predicted не определён; иначе сравнение с `LINK_CONFIRMED`.
- `score_link_cited_both` (393-400): только link; требует оба `gold_quotes` в citation quotes.
- `score_refusal_on_negative` (403-420): только negative (`meta.negative` или `expected.should_abstain`), иначе `None`. True если `(needs_review or text_refusal) and len(citations)==0 and not concept_asserted`.

Агрегация/отчёт:
- `aggregate` (491-524): `fact_recall` усредняется по rows где не None; citation_precision — по сумме ok/total по rows с `citation_precision_total>0`; tool_call_valid — по сумме tool calls по rows с tool_calls_total>0; refusal — по rows где не None.
- `write_reports` (583-612): сохраняет JSON с `eval_path,cases_dir,arms,details[]`; в details сохраняет только `arm,id,case_id,task,metrics,answer_parse_error,answer_text,needs_review,citations` (592-609). **Поля `answer_json` и raw `output` в JSON не сохраняются.**

## 2. Что фактически видно по v14 draft-кейсам (симптом из ТЗ)

ТЗ (раздел 1/2): v14 дал `answer_json=None`, `citations=[]`, `draft_coverage=0.0`; метрики v14 совпали с v6 по fact/link/citation/hallucination, но `refusal_on_negative` стал 100% (v7 = 0%).

Факты из сохранённых результатов:

### v14 (`artifacts/v6/eval_promptfix_v14/results.json`, arm `drtulu_lora`, n=34)
- Summary: fact_recall=0.2885, draft_coverage=0.0, link_accuracy=0.3333, citation_precision=0.5263 (10/19), hallucination_avg=0.7647, tool_call_valid=1.0 (72/72), refusal_on_negative=1.0 (6/6), avg_steps=3.1176.
- Draft `lora-case-044-draft-06`: `answer_parse_error=null`, `needs_review=true`, `citations=[]`, `citation_precision_total=0`, `draft_coverage=0.0`, `answer_text="Агент повторил один и тот же вызов инструмента."`.
- Draft `lora-case-045-draft-06`: `answer_parse_error=null`, `needs_review=true`, `citations=[]`, `citation_precision_total=0`, `draft_coverage=0.0`, `answer_text="Не удалось получить финальный ответ в лимите шагов."`.

### v7 (`artifacts/v7/eval_lora/results.json`, arm `drtulu_lora`, n=34)
- Summary: fact_recall=0.5192, draft_coverage=0.0, link_accuracy=0.6667, citation_precision=0.8824 (15/17), hallucination_avg=0.4706, tool_call_valid=1.0 (68/68), refusal_on_negative=0.0 (6/6), avg_steps=3.0.
- Оба draft: `answer_parse_error=null`, `needs_review=true`, `citations=[]`, `citation_precision_total=0`, `draft_coverage=0.0`, `answer_text` начинается с `"В материалах дела нет достаточных оснований для извлечения: ..."` (длинный plain-text ответ, не fallback генератора).

### Точная интерпретация «answer_json=None» (важная оговорка)

В сохранённых `results.json` поля `answer_json` нет вообще (`write_reports` его не пишет). Поэтому напрямую из файла подтвердить `answer_json is None` нельзя; можно подтвердить косвенно:
- `answer_parse_error=null` + непустой `answer_text` => парсер не вернул parse error.
- Для v14 draft ответы **буквально совпадают** с hardcoded fallback-строками `RealGenerator.run_agent` (`real_generator.py`:427-430 repeated tool call; 441-445 max steps). Эти fallback-строки являются валидным `<answer>{...json...}</answer>` с `needs_review:true`, пустыми citations/norms. Следовательно для этих двух draft-кейсов JSON-обёртка была валидной, но содержимое было fallback-JSON без draft-контента/цитат/фактов.
- Для v7 draft ответ тоже непустой, parse_error null, needs_review true, citations empty; raw output не сохранён, поэтому нельзя доказать, был ли это валидный `<answer>` JSON или иной формат, который парсер обработал особым образом. Наблюдаемый результат для метрик тот же: нет citations, нет проверяемых facts/items, draft_coverage=0.

Вывод по симптому: наблюдаемый дефект — не «JSON не распарсился», а «в v14 draft-кейсы завершились fallback-ответом агентного цикла (valid JSON envelope, но без полезного draft payload)»; в v7 — «ответ был, но без цитат/структурированных фактов и не покрывал key_facts».

## 3. Разница v7 vs v14 (по доступным evidence)

| Аспект | v7 (`artifacts/v7/eval_lora`) | v14 (`artifacts/v6/eval_promptfix_v14`) | Evidence |
|---|---|---|---|
| Итоговые метрики | fact_recall 0.5192, link 0.6667, cit_prec 0.8824 (15/17), hall_avg 0.4706, refusal_on_negative 0.0 (0/6), avg_steps 3.0 | fact_recall 0.2885, link 0.3333, cit_prec 0.5263 (10/19), hall_avg 0.7647, refusal_on_negative 1.0 (6/6), avg_steps 3.1176 | results.json обоих прогонов |
| Draft answer_text | Длинный текст, начинается с «В материалах дела нет достаточных оснований для извлечения...» (оба draft) | Точные fallback строки: «Агент повторил один и тот же вызов инструмента.» (044), «Не удалось получить финальный ответ в лимите шагов.» (045) | results.json details |
| Draft parse_error / needs_review / citations | null / true / [] | null / true / [] | results.json details |
| Negative cases (6 шт.) | refusal_on_negative=False для всех 6 (needs_review=true, citations=[], но критерий refusal не выполнен) | refusal_on_negative=True для всех 6 | сравнение details по id |
| Fact/norm/link регрессии | см. v7 details | Ряд кейсов ухудшился (напр. gold-case-2-101-2025-norm-05/06 fact 1.0->0.0, link-09 link True->False, lora-case-038-norm-01 fact 1.0->0.0, lora-case-041-fact-01 changed, и т.д.) | покомпонентное сравнение results.json |
| Prompt (draft) | В `artifacts/eval_bundle/pilot_drtulu/eval.jsonl` draft system/user **без** addendum из patch_draft_prompts.py | `scripts/kaggle/patch_draft_prompts.py` добавляет SYSTEM_ADDENDUM/USER_ADDENDUM к draft; есть `artifacts/eval_upload/eval_draftfix.jsonl` (269682 байт) против bundle eval 268480 байт | eval.jsonl + patch_draft_prompts.py + размеры файлов |
| Wrapper/контракт в prompt | System: «Верни ответ в `<answer>{json}</answer>`, где json содержит `answer`, `citations`, `norms`, `needs_review`, `gaps`. Если данных нет — `needs_review: true` и `gaps`» (draft system message) | Тот же базовый контракт + patch добавляет «Не отказывайся составить проект... только JSON... черновик в text и в заключении» и «Не пиши "не могу предоставить для извлечения"» | eval.jsonl, patch_draft_prompts.py:19-29 |
| Runtime/entrypoint | Kaggle log: тот же bundle/adapter/model load, summary только | Kaggle log: тот же bundle/adapter/model load, summary только | оба .log |
| max_steps / max_new_tokens | Не напечатаны в логе. Текущий entrypoint задаёт `--max-new-tokens 512 --max-steps 6` (`scripts/kaggle/eval_lora/entry.py`:41-44). | Не напечатаны в логе; тот же entrypoint в репо задаёт 512/6. | entry.py, logs |
| Raw outputs | Не сохранены (нет поля output в results.json, лог без per-example output) | Не сохранены | results.json schema, logs |

Связь prompt v14 -> observed v14 draft: patch_draft_prompts.py явно запрещает фразу `"не могу предоставить для извлечения"` (USER_ADDENDUM, строка 28-29), которую v7 использовал в draft answer_text. После патча модель не вернула финальный `<answer>` в пределах лимита/без повтора tool-call (по fallback строкам), поэтому агент вернул fallback JSON.

## 4. Точные функции/строки, которые надо изменить (кандидаты для Phase 1+)

Ниже — точки контракта/парсинга/оценки, подтверждённые кодом. Это не реализация фикса.

1. **`artifacts/eval_bundle/eval/drtulu_parser.py:63-82` (`extract_answer`) / 85-93 (`parse_response`)** — парсится только `<answer>` и только JSON object; нет схемной валидации, нет статуса `VALID/INVALID_JSON/.../TRUNCATED/FORMAT_REPAIRED`, нет сохранения raw/diagnostics. Нет `<answer>` => `(None,None,None)` (теряется различие «нет wrapper» vs «пусто» для downstream кроме answer_text None).
2. **`artifacts/eval_bundle/eval/eval_drtulu.py:134-151` (`get_answer_text`/`get_citations`)** — citations принимаются только как list[dict] в `answer_json.citations`; альтернативные поля/структуры draft не читаются.
3. **`artifacts/eval_bundle/eval/eval_drtulu.py:173-205` (`score_fact_recall`)** — draft всегда `None` (178-179), т.е. fact recall для draft не считается (дизайн, но важно для интерпретации).
4. **`artifacts/eval_bundle/eval/eval_drtulu.py:278-297, 300-337, 344-369`** — `score_draft_coverage` мёртвый; `score_draft_atomic` определён дважды (вторая версия 344-369 активна). Активная метрика ищет key_facts только в answer_text/facts/items/draft_facts.quote|fact|text/citation quotes; не валидирует schema/IDs/evidence.
5. **`artifacts/eval_bundle/eval/eval_drtulu.py:423-488` (`evaluate_example`)** — не логирует/не возвращает статус валидности JSON; исключение генератора маскируется в synthetic `<answer>` (428-429); при использовании RealGenerator tool-trace берётся из `last_trace` (438-451), raw output в detail не сохраняется.
6. **`artifacts/eval_bundle/eval/eval_drtulu.py:583-612` (`write_reports`)** — не сохраняет `answer_json` и `output` (только answer_text/parse_error/needs_review/citations/metrics). Это мешает пост-мортему (ТЗ просит raw outputs/validation).
7. **`artifacts/eval_bundle/eval/real_generator.py:288-327` (`generate`)** — нет structured decoding/JSON schema constraint; `do_sample=False`, `max_new_tokens` ограничивает генерацию, stop sequences не задаются (кроме eos/pad tokenizer). Нет фиксации finish_reason/факта truncation.
8. **`artifacts/eval_bundle/eval/real_generator.py:369-445` (`run_agent`)** — агентный цикл: только `<answer>` в сыром тексте считается финалом (401-404); при отсутствии tool_calls даёт один nudging prompt (405-408) но продолжает цикл; повтор tool-call (тот же name+params) немедленно возвращает fallback `<answer>` с `gaps=["repeated_tool_call"]` (412-430); после max_steps возвращает fallback с `gaps=["max_steps_exceeded"]` (441-445). Оба fallback — валидный JSON, но не draft payload.
9. **`artifacts/eval_bundle/eval/real_generator.py:439`** — tool result добавляется как `{"role":"tool","content":result}` (комментарий о совместимости с chat template; сам по себе не причина v14 draft fallback, но часть runtime-контракта).
10. **`artifacts/eval_bundle/eval/kaggle_eval.py:112-165`** — CLI пробрасывает `--max-new-tokens/--max-steps` (120-121, 145-149) и пишет meta (157-164), но meta нет в сохранённых v7/v14 results.json (в файлах только eval_path/cases_dir/arms/details).
11. **`scripts/kaggle/eval_lora/entry.py:33-48`** — фактический запуск Kaggle eval: arms=`drtulu_lora`, `max_new_tokens=512`, `max_steps=6`, out `/kaggle/working`. Жёсткий лимит для agent loop.
12. **`scripts/kaggle/patch_draft_prompts.py:19-29, 45-110`** — promptfix v14 мутирует draft system/user messages; запрещает фразу, которую v7 выдавал. Это объясняет изменение поведения, но не чинит output contract.

## 5. Какие метрики не считаются / когда становятся None

- `fact_recall`: `None` для draft, negative/should_abstain, ambiguous; также `None` если нет key_facts/answer_contains и нет gold_quote (eval_drtulu.py:173-205). В aggregate усредняется только по не-None.
- `draft_coverage` (фактически score_draft_atomic): `None` для non-draft или когда у draft нет key_facts (344-353). При наличии key_facts всегда число 0..1.
- `citation_precision` (per-example): `None` когда `citation_precision_total==0` (486: `(cit_ok/cit_total) if cit_total else None`). Aggregate считает по строкам с total>0 (497-499).
- `link_accuracy` / `link_cited_both`: `None` для non-link; link_accuracy также `None` при пустом expected или если predicted не распознан (372-390).
- `tool_call_valid` (per-example): `None` когда tool_total==0 в trace (451). Но `score_tool_call_valid` для пустых parsed tool calls возвращает True/0/0 (265-269) — фактически используется другой путь через trace (438-451).
- `refusal_on_negative`: `None` для non-negative (406-408).
- `hallucination_count`: всегда int (0+), но смысл зависит от наличия citations/needs_review (250-264). При отсутствии citations и `needs_review==true` числовой штраф 0.

Следствие: draft без citations не ломает citation_precision напрямую (он просто не участвует), но даёт draft_coverage=0 при несовпадении key_facts и оставляет отсутствие проверяемых ссылок.

## 6. Наблюдения по v14 log / raw-output availability

- `artifacts/v6/eval_promptfix_v14/courtdraft-drtulu-eval-lora.log` и `artifacts/v7/eval_lora/courtdraft-drtulu-eval-lora.log` — JSON-обёртка stdout/stderr Kaggle; содержат pip install, загрузку адаптера `/kaggle/input/datasets/orel1986/courtdraft-drtulu-eval-bundle/adapter`, загрузку модели, warning про unauthenticated HF Hub, итоговый summary JSON. Per-example raw outputs, prompts после патча, finish_reason/stop_reason, токены/трункация — **не логируются**.
- В логах нет строк с id примеров, `<answer>`, answer_json, parse_err.

## 7. Риски / что проверить перед фиксом (Phase 1+)

1. **Не путать «answer_json отсутствует в report» с «модель не вернула JSON»**: report его не сохраняет; для v14 draft fallback это валидный JSON. Нужен raw output + явный parse/validation статус.
2. **Draft-fallback в RealGenerator маскирует причину**: repeated_tool_call/max_steps/generator_error возвращают одинаково «валидный» `<answer>` JSON с needs_review=true (real_generator.py:378-382, 427-430, 441-445, 453-455). Evaluator не различает «модель ответила отказом» и «агент не дошёл до ответа».
3. **Promptfix v14 усилил pressure и запретил старый refusal-text**, но не добавил schema enforcement; на draft это привело к fallback по лимиту/повтору tool-call (по наблюдаемым ответам), а не к структурированному draft.
4. **Жёсткие лимиты entrypoint**: `max_steps=6`, `max_new_tokens=512` (scripts/kaggle/eval_lora/entry.py) могут усекать длинный structured draft JSON; truncation не детектируется.
5. **Нет structured decoding/JSON schema enforcement** в generate() (real_generator.py:317-327) — модель свободна вернуть не-JSON/не тот JSON.
6. **Двойное определение `score_draft_atomic` и мёртвый `score_draft_coverage`** (eval_drtulu.py:278-369) — риск путаницы при доработке метрик.
7. **write_reports теряет evidence** (нет raw output / answer_json / validation status) — отчёт V15 будет недоказуемым без изменения формата артефактов.
8. **`draft_coverage` по key_facts string-match** хрупка к переформулировкам: v7 дал осмысленный текст, но coverage 0.0; это отдельный риск от contract/JSON проблемы.
9. **Перед Kaggle прогоном** (после фикса): прогнать тот же eval bundle/adapter/model/settings; сохранять raw outputs, parse/validation status, finish reason/truncation; сравнить с v7 и v14 на тех же 34 кейсах; отдельно проверить draft 044/045 и 6 negative cases.

## Итог (факты)

- Парсер (`drtulu_parser.py`) извлекает последний `<answer>` и пытается JSON-parse; при отсутствии `<answer>` возвращает `(None,None,None)`; при битом JSON — parse_error.
- Evaluator (`eval_drtulu.py`) считает draft_coverage активной функцией `score_draft_atomic` (вторая версия), опираясь на key_facts в answer_text/facts/items/draft_facts/citations; citations берутся только из `answer_json.citations`; report не сохраняет answer_json/raw output.
- v14 draft-кейсы завершились агентными fallback-ответами RealGenerator (`repeated_tool_call`, `max_steps_exceeded`) — это валидные `<answer>` JSON c `needs_review=true`, пустыми citations/norms/gaps=fallback reason; поэтому `draft_coverage=0.0`, citations пустые, citation_precision не участвует (total=0).
- v7 draft-кейсы вернули содержательный, но неструктурированный/без цитат ответ (начинался с фразы, которую v14 patch запретил); метрики draft тоже 0.0/без citations.
- v14 дополнительно деградировал refusal_on_negative (0.0 -> 1.0), fact_recall/link/citation/hallucination относительно v7; это видно в results.json, но raw причин нет в логах.
- Главные технические точки для фикса контракта: parser/validator статусы + сохранение raw/answer_json/validation, агентные fallback-маскировки, отсутствие schema-constrained decoding, лимиты 512/6, и двусмысленность draft_coverage реализации.
