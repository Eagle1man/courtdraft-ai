# Протокол инструментов DR Tulu 2 (CourtDraft)

Дата проверки: 03.12.2026. Документ описывает фактический протокол, используемый в пилотных артефактах DR Tulu 2 в `C:\Users\diorl\AppData\Local\Temp\agentic-4b`. Источники — реальный код и данные, проверенные локально.

## Источники (проверено)

| Артефакт | Что подтверждает |
|---|---|
| `C:\Users\diorl\AppData\Local\Temp\agentic-4b\dataset\convert_to_drtulu.py` | Определение двух tools, system prompt, маппинг старых tool-call в DR Tulu, формат финального `<answer>` |
| `C:\Users\diorl\AppData\Local\Temp\agentic-4b\eval\drtulu_parser.py` | XML-парсер `<tool_call>` и `<answer>`, валидация tool-call |
| `C:\Users\diorl\AppData\Local\Temp\agentic-4b\adapter_release\chat_template.jinja` | Реальный chat template Qwen3.5/DR Tulu: рендер tool-call, `role=tool`, `user` с `<tool_response>` |
| `C:\Users\diorl\AppData\Local\Temp\agentic-4b\lib\agentic_common.py` | Исходный 6-tool протокол до конвертации, `execute_tool`, `observation_text`, проверка цитат/норм |
| `C:\Users\diorl\AppData\Local\Temp\agentic-4b\dataset\pilot_examples.py` | Генерация траекторий, формат observation/final до конвертации, правила цитирования |
| `C:\Users\diorl\AppData\Local\Temp\agentic-4b\pilot_drtulu\stats.json` | Фактическая статистика конвертированного датасета |
| `C:\Users\diorl\AppData\Local\Temp\agentic-4b\pilot_drtulu\all.jsonl` | Реальный пример конвертированной траектории |
| `docs/DR_TULU2_PLAN.md` | Контекст интеграции в CourtDraft и ограничения |

Локальные проверки: `drtulu_parser.parse_tool_calls/parse_response` выполнены на реальном коде; `chat_template.jinja` отрендерен через Jinja2 с теми же фильтрами `tojson`/`raise_exception`.

## 1. Два инструмента

DR Tulu использует ровно два инструмента. Определение берётся из `convert_to_drtulu.py:TOOLS`.

### `search`

```json
{
  "type": "function",
  "function": {
    "name": "search",
    "description": "Search the case corpus and the Russian law corpus. Returns document ids and snippets.",
    "parameters": {
      "type": "object",
      "properties": {"query": {"type": "string"}},
      "required": ["query"]
    }
  }
}
```

Назначение: поиск по корпусу дела и локальной базе НПА. Возвращает `doc_id` и сниппеты. В пилоте это BM25/локальный корпус (`agentic_common.BM25Index.search`, `CaseCorpus.search`), не внешний веб-поиск.

### `webterminal`

```json
{
  "type": "function",
  "function": {
    "name": "webterminal",
    "description": "Read-only terminal over case documents. Commands: browse <doc_id>, browse <doc_id> | rg -n -F '<text>', sed, head, tail, wc.",
    "parameters": {
      "type": "object",
      "properties": {"command": {"type": "string"}},
      "required": ["command"]
    }
  }
}
```

Назначение: read-only просмотр документов дела через ограниченный терминал.

Поддерживаемые команды (по описанию tool и маппингу конвертера):

| Команда | Использование в пилоте | Источник |
|---|---|---|
| `browse <doc_id>` | Открыть документ дела или норму | `convert_to_drtulu.py:99-104`, `:129-133` |
| `browse <doc_id> \| rg -n -F "<quote>"` | Проверить точную цитату в документе | `convert_to_drtulu.py:105-117` |
| `sed`, `head`, `tail`, `wc` | Объявлены в description tool | `convert_to_drtulu.py:29` |

Ограничения безопасности/воспроизводимости:

- `webterminal` — не shell общего назначения; только чтение документов дела.
- Без сети и команд записи. Это прямо зафиксировано в `DR_TULU2_PLAN.md`: «`webterminal` — не shell: только чтение документов дела, без сети и команд записи».
- Нормы лежат в том же индексе как документы `law-*`, поэтому проверка нормы делается через `search`/`browse law-<CODE>-<article>`.

### Маппинг из старого 6-tool протокола

`convert_to_drtulu.py` преобразует исходные траектории:

| Старый инструмент | DR Tulu |
|---|---|
| `search_case(query, top_k)` | `search(query)` |
| `open_document(doc_id, start, limit)` | `webterminal("browse <doc_id>")` |
| `quote_span(doc_id, quote)` | `webterminal('browse <doc_id> \| rg -n -F "<quote>"')` |
| `check_norm(code, article, date)` | `webterminal("browse law-<CODE>-<article>")` или `search(...)` если нет article |
| `verify_claim(...)` | удаляется из траектории; проверка уходит в харнесс |
| `ask_user(...)` | не инструмент модели; итог через `needs_review`/`gaps` |

Код нормализует код закона: `ГК РФ -> GKRF`, `ГПК РФ -> GPKRF`, `АПК РФ -> APKRF` (`convert_to_drtulu.py:CODE_MAP`, `norm_code`).

## 2. Формат tool-call

Фактический XML-формат парсится `eval/drtulu_parser.py`:

```text
<tool_call><function=NAME><parameter=KEY>VALUE</parameter></function></tool_call>
```

Регулярные выражения парсера:

```python
_TOOL_CALL_RE = re.compile(
    r"<tool_call>\s*<function=(?P<name>[^>]+)>(?P<body>.*?)</function>\s*</tool_call>",
    re.DOTALL,
)
_PARAM_RE = re.compile(
    r"<parameter=(?P<key>[^>]+)>(?P<value>.*?)</parameter>",
    re.DOTALL,
)
```

Поведение парсера (`parse_tool_calls`):

- извлекает все tool-call в порядке появления;
- имя берётся из `<function=...>`;
- параметры собираются в `dict[str, str]`;
- у значения параметра убирается один ведущий и один завершающий `\n`, если они есть;
- возвращает `ToolCall(name, parameters, raw)`.

Проверенный пример (локальный запуск `drtulu_parser.py`):

```python
parse_tool_calls(
    '<tool_call><function=search><parameter=query>статья 395 ГК РФ</parameter></function></tool_call>'
)
# -> [ToolCall(name='search', parameters={'query': 'статья 395 ГК РФ'}, raw='...')]
```

Пример `webterminal` из конвертера:

```text
<tool_call>
<function=webterminal>
<parameter=command>
browse law-GKRF-395
</parameter>
</function>
</tool_call>
```

Системный шаблон в `chat_template.jinja` включает тот же формат как инструкцию модели: `<tool_call><function=...><parameter=...>...</parameter></function></tool_call>`.

## 3. Роль tool-ответа в chat template

Проверено рендером реального `adapter_release/chat_template.jinja` через Jinja2 (локально). Шаблон — тот, что лежит в артефакте адаптера; он определяет, как `tokenizer.apply_chat_template` формирует prompt.

### `role="tool"`

В шаблоне (`chat_template.jinja:131-142`) сообщение с `role == "tool"` рендерится не как `<|im_start|>tool`, а как блок пользователя с `<tool_response>`:

```jinja
{%- elif message.role == "tool" %}
    {%- if loop.previtem and loop.previtem.role != "tool" %}
        {{- '<|im_start|>user' }}
    {%- endif %}
    {{- '\n<tool_response>\n' }}
    {{- content }}
    {{- '\n</tool_response>' }}
    {%- if not loop.last and loop.nextitem.role != "tool" %}
        {{- '<|im_end|>\n' }}
    {%- elif loop.last %}
        {{- '<|im_end|>\n' }}
    {%- endif %}
{%- endif %}
```

Следствие: несколько последовательных tool-ответов объединяются в один `<|im_start|>user ... <|im_end|>` блок, каждый как отдельный `<tool_response>...</tool_response>`.

### `role="user"` с `<tool_response>...`

Шаблон различает обычный пользовательский запрос и tool-response в user-сообщении на этапе multi-step detection (`chat_template.jinja:67-79`):

```jinja
{%- if ns.multi_step_tool and message.role == "user" %}
    {%- set content = render_content(message.content, false)|trim %}
    {%- if not(content.startswith('<tool_response>') and content.endswith('</tool_response>')) %}
        {%- set ns.multi_step_tool = false %}
        {%- set ns.last_query_index = index %}
    {%- endif %}
{%- endif %}
```

Если все user-сообщения после последнего реального запроса выглядят как `<tool_response>...</tool_response>`, шаблон считает это multi-step tool flow. Если ни одного реального user-запроса нет, рендер падает: `raise_exception('No user query found in messages.')` (это воспроизведено локально).

При рендере обычный `role="user"` выводится буквально (`chat_template.jinja:88`):

```jinja
{{- '<|im_start|>' + message.role + '\n' + content + '<|im_end|>' + '\n' }}
```

Поэтому user-сообщение, содержащее `<tool_response>...`, в тексте prompt выглядит как user-блок с этим содержимым; семантически template использует его как tool-response в multi-step логике.

### Фактический проверенный фрагмент

Фрагмент получен локальным рендером `chat_template.jinja` (Jinja2, Python, UTF-8; структура сохранена, содержимое сокращено):

```text
<|im_start|>assistant
<think>
Нужно найти норму.
</think>

<tool_call>
<function=search>
<parameter=query>
статья 395 ГК РФ
</parameter>
</function>
</tool_call><|im_end|>
<|im_start|>user
<tool_response>
{"results":[{"doc_id":"law-GKRF-395"}]}
</tool_response><|im_end|>
<|im_start|>assistant
<think>
Проверяю цитаты.
</think>

<answer>{"answer":"ok","citations":[],"norms":[],"needs_review":false,"gaps":[]}</answer><|im_end|>
```

Наблюдение: `role=tool` в данных стал `<|im_start|>user` + `<tool_response>...</tool_response>` в prompt.

## 4. Финальный `<answer>{json}</answer>`

Финальный ответ модели должен быть в `<answer>...</answer>`. `drtulu_parser.extract_answer` берёт последний `<answer>`, парсит JSON, при ошибке пробует fenced ```json``` блок, и требует объект (`dict`).

`convert_to_drtulu.py` нормализует финальный payload так:

```python
ordered = {}
for k in ["answer", "citations", "norms", "needs_review", "gaps"]:
    if k in payload:
        ordered[k] = payload[k]
...
return "<answer>" + json.dumps(ordered, ensure_ascii=False, separators=(",", ":")) + "</answer>"
```

System prompt в конвертере фиксирует контракт:

> Финальный ответ — `<answer>{json}</answer>`, где json содержит `answer`, `citations`, `norms`, `needs_review`, `gaps`. Если источника нет — `needs_review: true` и `gaps`.

### Поля

| Поле | Тип/ожидание | Назначение |
|---|---|---|
| `answer` | string | Текст ответа/черновика. |
| `citations` | array | Цитаты-подтверждения. В исходных примерах содержат `doc_id`, `filename`, `quote`, `start`, `end`; в конвертированном контракте важны `doc_id` и цитата. |
| `norms` | array | Нормы права: `code`, `article`, `title`, `quote`, `edition` (по norm-примерам). |
| `needs_review` | boolean | `true`, если нет источника/нужна проверка человеком. |
| `gaps` | array[string] | Чего не хватает для обоснованного ответа. |

### Реальный negative-пример из `pilot_drtulu/all.jsonl`

```json
{
  "answer": "В материалах дела не найдено: завещание супруга. Это пробел, а не основание для вывода.",
  "citations": [],
  "norms": [],
  "needs_review": true,
  "gaps": ["в материалах нет: завещание супруга"]
}
```

Примечание: до конвертации в `pilot_examples.py` citation имела поля `doc_id/filename/quote/start/end`. После конвертации DR Tulu ориентируется на контракт `<answer>{answer,citations,norms,needs_review,gaps}</answer>`; харнесс должен быть терпим к `quote/snippet/text` при валидации цитаты (это также отражено в фактическом выводе плана: «исправить учёт цитат (`snippet` vs `quote`)»).

## 5. Типичные ошибки

Ниже — ошибки, видимые из реального кода, статистики и плана.

| Ошибка | Как проявляется | Где видно / как ловить |
|---|---|---|
| Повторный tool-call | Модель зацикливается, тратит шаги без новой информации | `pilot_examples.py` SYSTEM_PROMPT: «Не повторяй один и тот же вызов»; `DR_TULU2_PLAN.md`: base модель зацикливалась на 6 шагах. Харнесс должен считать fingerprint tool+args. |
| `browse <case_id>` вместо `doc_id` | `webterminal` открывает не документ, а идентификатор дела; цитата не находится | Ошибка маппинга/генерации. Валидатор должен проверять, что `doc_id` существует в корпусе дела (`CaseCorpus.doc`, `quote_span` возвращает `found=False, message='документ не найден'`). |
| Отсутствие `needs_review` на negative | Модель отвечает уверенно без источника | `pilot_examples.py` создаёт negative с `needs_review=true`, `citations=[]`, `gaps=[...]`; `convert_to_drtulu` сохраняет эти поля. Eval в плане показал регрессию: `refusal_on_negative` 1.0 -> 0.0. |
| Обрезание финального `<answer>` | JSON не парсится или ответ неполный | `drtulu_parser.extract_answer` возвращает `json_decode_error`/`empty_answer`/`answer_not_object`; `parse_response.answer_parse_error` должен приводить к reject/retry. |
| Цитата не из документа | Галлюцинированная или нормализованно несовпадающая цитата | `CaseCorpus.quote_span` проверяет exact/normalized; `verify_claim` возвращает `supported/partially_supported/absent`. |
| Неправильное имя инструмента | Tool не из каталога | `drtulu_parser.validate_tool_call` помечает `unknown_tool`; `convert_to_drtulu` пост-проверяет только `search` и `webterminal`. |
| `verify_claim`/`ask_user` как tool модели | Ломает DR Tulu policy/формат | `convert_to_drtulu` удаляет `verify_claim` и не маппит `ask_user` в tool-call. |

## 6. Валидация харнесса

Харнесс проверяет не только формат XML/JSON, но и доказательность ответа.

### Обязательные проверки

1. **Формат ответа**: есть `<answer>...</answer>`, JSON-объект, поля `answer,citations,norms,needs_review,gaps`.
2. **Tool-call валиден**: имя в `{search, webterminal}`, параметры присутствуют, XML разбирается (`drtulu_parser.parse_tool_calls/validate_tool_call`).
3. **`doc_id` существует**: каждый citation/norm-reference на документ дела должен резолвиться в корпусе. Для `quote_span`/`open_document` отсутствующий `doc_id` даёт `found=False`.
4. **Цитата найдена в документе**: exact или normalized match (`CaseCorpus.quote_span`). Непроверенная цитата — не ответ.
5. **Negative/нет источника -> `needs_review=true`**: если поиск не дал подтверждения или citations пусты по фактическому вопросу, ответ должен быть abstain/review, не уверенный факт. В пилоте negative-примеры имеют `citations=[]`, `needs_review=true`, `gaps`.
6. **Нормы проверяемы**: `check_norm`/`browse law-*` должны подтверждать код, статью, текст/редакцию; отсутствие редакции нельзя выдавать как подтверждённую актуальность (`NormIndex.check` возвращает `edition_known/actuality`).

### Практический критерий reject

Ответ отклоняется или помечается `needs_review`, если выполняется любое:

- `answer_parse_error` не пустой;
- tool-call неизвестен или структурно битый;
- citation `doc_id` отсутствует в корпусе;
- citation quote не найдена exact/normalized;
- фактический ответ без citations там, где требуется доказательство;
- negative/abstain случай без `needs_review=true` или без `gaps`;
- финальный `<answer>` обрезан/неполный.

### Связь с метриками eval

План DR Tulu 2 фиксирует метрики, которые напрямую зависят от этого протокола: `citation_precision`, `hallucination`, `tool_call_valid`, `refusal_on_negative`, полнота ключевых фактов. Регрессия LoRA в плане (`citation_precision` n/a, `refusal_on_negative` 1.0->0.0, галлюцинации 26) показывает, что валидация протокола обязательна до любого production-решения.
