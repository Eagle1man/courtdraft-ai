# DRAFT_BASELINE_REPRO — воспроизведение отказа draft-пути

Дата фиксации: 2026-12-05 (локальный прогон диагностики).
Область: только диагностика (код/данные/git не менялись). Временные скрипты: rtifacts/tmp/draft_repro/.

## Контекст (strategy, разделы 2 / 2.1)

Источник: C:\Users\diorl\AppData\Local\Temp\opencode\uploads\ff01ee5a-bc90-4bb6-a13e-8319cffc88c5\writing-block (17).md.

- Раздел 2 фиксирует симптом: 0% генерации проекта решения; до изменения модели нужно установить фактическую причину (маршрутизация, системные инструкции, формат ответа, валидатор, данные, отсутствие оркестратора).
- Раздел 2.1 требует 3 одинаковых эксперимента (A: прямой запрос к qwen3.5:4b через Ollama; B: запрос через API CourtDraft AI; C: через полный пользовательский интерфейс) на одинаковых материалах и сравнение инструкций/контекста/маршрутизации/формата/причины отказа/валидации/логов. Ограничение: не менять модель/LoRA до установления причины.

Данный отчёт закрывает только часть 2.1, которую можно воспроизвести локально по сохранённым артефактам: факт ответа модели в eval и поведение парсера/валидатора на сохранённом тексте. Прямой Ollama-запрос (A) и прогоны B/C **не выполнены** (см. ниже).

## 1. Фактические ответы модели на draft-задачах (eval)

Источники (факты из файлов):
- rtifacts/v7/eval_lora/results.json (eval_path: /kaggle/input/datasets/orel1986/courtdraft-drtulu-eval-bundle/pilot_drtulu/eval.jsonl, arm drtulu_lora, 34 примера, draft=2).
- rtifacts/v6/eval_lora/results.json (тот же eval_path/arm/объём, draft=2).
- Определение draft-задач: rtifacts/eval_bundle/pilot_drtulu/eval.jsonl (id lora-case-044-draft-06, lora-case-045-draft-06).
- Парсер/скорер eval: rtifacts/eval_bundle/eval/drtulu_parser.py, rtifacts/eval_bundle/eval/eval_drtulu.py.

### 1.1. Промпт draft-задачи (из eval.jsonl, lora-case-044-draft-06)

System prompt (len=416):
`	ext
Ты — помощник судьи. Работай только с материалами дела и локальной базой НПА.
Не выдумывай факты, суммы, даты, нормы.
Каждое утверждение подтверждай цитатой.
Документы НПА имеют id `law-GKRF-<статья>`, `law-GPKRF-<статья>`, `law-APKRF-<статья>`.
Финальный ответ — `<answer>{json}</answer>`, где json содержит `answer`, `citations`, `norms`, `needs_review`, `gaps`.
Если источника нет — `needs_review: true` и `gaps`.
`

User prompt:
`	ext
Дело: lora-case-044
Вопрос: Подготовь установительную часть проекта решения по материалам дела. Каждый факт — с точной цитатой и источником.
Работай только с материалами этого дела. Верни один JSON.
`

Структура сообщений eval-примера (case-044): roles = [system, user, assistant, tool, assistant, tool, assistant, tool, assistant] (агентная траектория с tool-вызовами; финальный assistant содержит <answer>{json}</answer>). Для case-045: 2 tool-шага, roles заканчиваются на assistant.

Важно: eval-артефакт 
esults.json хранит nswer_text/needs_review/citations/answer_parse_error/metrics, но **не хранит сырой output** (это видно по write_reports() в eval_drtulu.py). Сырой ответ восстанавливается косвенно (см. раздел 4).

### 1.2. Сохранённые ответы (полные)

#### v7 / drtulu_lora / lora-case-044-draft-06 (task=draft)
- answer_parse_error: 
ull
- needs_review: 	rue
- citations: []
- gaps (top-level поле в details): отсутствует (
ull при чтении; в сохранённых details поля нет)
- steps (top-level): отсутствует; в metrics: steps=3
- tool_calls (top-level): отсутствует; в metrics: 	ool_calls_valid=2, 	ool_calls_total=2, 	ool_call_valid=true
- metrics: act_recall=null, citation_precision=null (ok=0,total=0), hallucination_count=0, refusal_on_negative=null, draft_coverage=0.0, link_accuracy=null, link_cited_both=null
- answer_text (полный):
`	ext
В материалах дела не найдено подтверждения для утверждения: «Подготовь установительную часть проекта решения по материалам дела. Каждый факт — с точной цитатой и источником.». Это создаёт пробел, который требует проверки.
`

#### v7 / drtulu_lora / lora-case-045-draft-06 (task=draft)
- answer_parse_error: 
ull
- needs_review: 	rue
- citations: []
- steps/ tool_calls в metrics: steps=3, 	ool_calls_valid=2/2
- metrics: draft_coverage=0.0, citation_precision 0/0, hallucination_count=0
- answer_text (полный):
`	ext
В материалах дела не найдено подтверждения для утверждения: «Подготовь установительную часть проекта решения по материалам дела. Каждый факт — с точной цитатой и источником.». Это создаёт пробел, который требует проверки.
`

#### v6 / drtulu_lora / lora-case-044-draft-06 (task=draft)
- answer_parse_error: 
ull
- needs_review: 	rue
- citations: []
- steps/ tool_calls в metrics: steps=3, 	ool_calls_valid=2/2
- metrics: draft_coverage=0.0, citation_precision 0/0, hallucination_count=0
- answer_text (полный):
`	ext
В материалах дела не найдено подтверждения для вопроса: «Подготовь установительную часть проекта решения по материалам дела. Каждый факт — с точной цитатой и источником.».
`

#### v6 / drtulu_lora / lora-case-045-draft-06 (task=draft)
- answer_parse_error: 
ull
- needs_review: 	rue
- citations: []
- steps/ tool_calls в metrics: steps=3, 	ool_calls_valid=2/2
- metrics: draft_coverage=0.0, citation_precision 0/0, hallucination_count=0
- answer_text (полный):
`	ext
В материалах дела не найдено подтверждения для вопроса: «Подготовь установительную часть проекта решения по материалам дела. Каждый факт — с точной цитатой и источником.».
`

### 1.3. Наблюдение по содержанию ответа

Во всех 4 сохранённых draft-ответах (v6/v7, 2 дела) модель **не сгенерировала проект** установочной части. Вместо этого она вернула отказ вида «В материалах дела не найдено подтверждения для утверждения: "…"» и дословно процитировала в кавычках **текст задания** (user prompt). То есть инструкция draft-задачи была интерпретирована как проверяемое утверждение, а не как задача на генерацию.

## 2. Доступность Ollama (эксперимент A из 2.1)

Проверка (локально, 2026-12-05):
- ollama list → команда не найдена (CommandNotFoundException, ollama не в PATH/не установлена).
- GET http://127.0.0.1:11434/api/tags (timeout 3s) → UNAVAILABLE: Не удалось установить соединение с удалённым сервером (порт 11434 не отвечает).

**Итог:** Ollama локально недоступна. Прямой запрос того же draft-промпта к qwen3.5:4b (эксперимент A) **не выполнен**, результат не выдумывался.

## 3. Сравнение прямого ответа с eval

Невозможно фактически (A не выполнен: Ollama недоступна). 

Что можно утверждать по фактам: причина отказа в eval — **семантическая/промптная** (модель трактует draft-инструкцию как утверждение для evidence-check и отвечает отказом), а не транспортная/парсерная. Для подтверждения совпадения с прямым ответом нужен повтор A на машине с Ollama + моделью qwen3.5:4b и тем же промптом (см. раздел 1.1).

## 4. Что сделал валидатор/парсер с ответом (воспроизведение на сохранённом тексте)

### 4.1. Парсер eval (DrTulu)

Код: rtifacts/eval_bundle/eval/drtulu_parser.py, rtifacts/eval_bundle/eval/eval_drtulu.py.

Фактическое поведение парсера (parse_response / extract_answer):
- ищет последний <answer>...</answer>;
- пытается json.loads; при ошибке пробует fenced JSON; при ошибке возвращает (raw, None, "json_decode_error: ...");
- если <answer> нет — (None, None, None);
- если JSON не объект — (raw, None, "answer_not_object").

Как eval сохраняет поля (write_reports): nswer_text = get_answer_text(answer_json, parsed) (берёт nswer_json.answer/text/output/final или raw), 
eeds_review = bool(answer_json.get("needs_review")), citations = answer_json.citations, nswer_parse_error = parsed.answer_parse_error.

**Воспроизведение по сохранённым полям (логический вывод, подтверждённый комбинацией полей):**
- nswer_parse_error = null + 
eeds_review = true (берётся из nswer_json) + citations = [] + nswer_text = <plain refusal> => модель вернула **валидный JSON** внутри <answer>...></answer> (парсинг успешен), примерно формы {"answer": "<тот же текст отказа>", "citations": [], "needs_review": true, ...}.
- Парсер/валидатор eval **не отверг** ответ (нет parse error). Он его принял; провал зафиксирован скорером: draft_coverage=0.0, citations 0/0, needs_review=true.

То есть на уровне eval-парсера отказ — **не ошибка формата** и не ошибка валидатора, а валидный по схеме JSON с отказным содержанием.

### 4.2. Валидаторы app draft-пути (локальное воспроизведение на сохранённом тексте)

Код: ackend/app/drafting/section_quality.py (unusable_reason, motivating_shortcoming), ackend/app/agents/draft_agent.py (_postprocess, константы NEEDS_REVIEW="ТРЕБУЕТ ПРОВЕРКИ СПЕЦИАЛИСТОМ", NO_LAW_FOUND="Норма права не найдена. Требуется проверка специалистом.").

Воспроизведение выполнено локально на venv D:\courtdraft-ai\backend\.venv\Scripts\python.exe (скрипт rtifacts/tmp/draft_repro/repro2.py, результат rtifacts/tmp/draft_repro/repro_validators_clean.txt):

| Проверка | v7 lora-case-044 (221 симв.) | v6 lora-case-044 (171 симв.) |
|---|---|---|
| unusable_reason(text) | '' (пригоден) | '' (пригоден) |
| motivating_shortcoming(text) | «мотивировочная часть слишком короткая (221 знаков): доводы и нормы в ней не раскрыты» | «… слишком короткая (171 знаков)…» |
| содержит константу NEEDS_REVIEW (ТРЕБУЕТ ПРОВЕРКИ СПЕЦИАЛИСТОМ) | False | False |
| содержит префикс NO_LAW_FOUND | False | False |
| содержит «не найдено подтверждения» | True | True |
| _postprocess(text, {name:'УСТАНОВИЛ'}) -> needs_review | False | False |
| _postprocess изменил текст | False (text_same=True) | False (text_same=True) |

**Вывод по app-валидатору:** unusable_reason такой отказ **не ловит** (текст русский, длинный, без reasoning-маркеров, не повтор). _postprocess тоже **не помечает** его как needs_review и **не меняет** текст (в нём нет маркера ТРЕБУЕТ ПРОВЕРКИ СПЕЦИАЛИСТОМ, есть только слова «требует проверки» в конце). motivating_shortcoming отловил бы только как слишком короткий/без норм (но это проверка полноты мотивировки, а не «это отказ/мусор»).

## 5. Таблица экспериментов

| Эксперимент | Условия (факт) | Результат (факт) | Вывод |
|---|---|---|---|
| E1. Eval v7 (drtulu_lora, Kaggle) | rtifacts/v7/eval_lora/results.json, 2 draft-задачи (lora-case-044/045-draft-06), agentic траектория с tool-calls (2/2 valid, 3 steps), системный промпт требует JSON (nswer,citations,norms,needs_review,gaps) в <answer>; user просит «Подготовь установительную часть проекта решения… Каждый факт — с точной цитатой и источником». | answer_parse_error=null, needs_review=true, citations=[], draft_coverage=0.0. answer_text = отказ «В материалах дела не найдено подтверждения для утверждения: "<текст задания>"…» (221 симв.). | Модель вернула валидный JSON-отказ (не draft). Инструкция воспринята как утверждение для проверки. |
| E2. Eval v6 (drtulu_lora, Kaggle) | Те же 2 draft-задачи/тот же eval bundle. | Аналогично: parse_error=null, needs_review=true, citations=[], draft_coverage=0.0. Отказ 171 симв. («…для вопроса: "<текст задания>"»). | Повторяемо между v6/v7; не единичный сбой. |
| E3. Прямой Ollama (стратегия 2.1, эксперимент A) | ollama list + HTTP 127.0.0.1:11434/api/tags. | Ollama недоступна (CLI не найден, порт не отвечает). Прямой запрос не выполнен. | Нельзя подтвердить/опровергнуть совпадение с прямым ответом на этой машине; факт недоступности зафиксирован. |
| E4. Воспроизведение парсера eval на сохранённом ответе | Анализ drtulu_parser.py/eval_drtulu.py + поля сохранённого результата. | JSON распарсен (answer_parse_error=null), needs_review/citations извлечены из answer_json; сырой текст отказа принят как answer. | Ломается не парсер и не JSON-валидатор eval. |
| E5. Воспроизведение app-валидаторов на сохранённом тексте | unusable_reason, motivating_shortcoming, _postprocess (draft_agent) на тексте отказа. | unusable_reason='', postprocess needs_review=False, текст не изменён; motivating_shortcoming сработал бы только как «слишком коротко/нет норм». | App-валидатор «мусор/рассуждение» этот отказ НЕ распознаёт; postprocess его не помечает маркером NEEDS_REVIEW. Отказ выглядит как «обычный текст». |

## 6. Где ломается (локализация шага)

1. **Не ломается:** tool-calling агента (2/2 валидных tool-call, 3 шага) — модель ходила в инструменты.
2. **Не ломается:** JSON/<answer> парсинг eval (nswer_parse_error=null).
3. **Не ломается:** app unusable_reason/_postprocess (на сохранённом тексте они бы пропустили отказ как обычный текст).
4. **Ломается (факт):** семантический шаг генерации draft — модель возвращает отказ-проверку вместо текста установочной части. Инструкция «Подготовь установительную часть…» отражается как «утверждение» без подтверждения. draft_coverage=0.0, 
eeds_review=true, citations=[].
5. **Гипотеза, требующая подтверждения экспериментом A/B:** конфликт задачи (draft-генерация) с system-промптом/форматом агента fact-check (JSON answer/citations/needs_review/gaps + установка «если доказательств нет -> needs_review:true»), усиленный fine-tune на извлечение фактов. Прямое подтверждение на этой машине невозможно (Ollama недоступна).

## Ограничения диагностики

- Нет сырого output модели в сохранённых results (eval сохраняет только answer_text/metrics/parse_error). Вывод о валидном JSON основан на комбинации сохранённых полей и коде парсера.
- Эксперимент A (прямой Ollama) не выполнен: Ollama не установлена/не запущена.
- Эксперименты B/C (API CourtDraft AI, полный UI) не выполнялись (вне scope данной диагностики и без поднятых сервисов).
- Воспроизведение валидатора выполнено на app-коде текущего репозитория и сохранённом тексте; это не тот же runtime, что Kaggle eval, но показывает поведение текущего draft-валидатора на этом тексте.

## Артефакты диагностики

- Отчёт: nalysis/DRAFT_BASELINE_REPRO.md (этот файл).
- Временные скрипты/выгрузки (только artifacts/tmp): rtifacts/tmp/draft_repro/extract_draft.py, dump.py, dump2.py, extract_sec2.py, 
epro2.py, draft_details.json, draft_clean.txt, 
epro_validators.json, 
epro_validators_clean.txt, eval_prompts.txt, 7_lora-case-044.txt, 6_lora-case-044.txt.
