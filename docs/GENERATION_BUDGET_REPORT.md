# Отчёт: context/output budget генерации (Этап 5, аудит)

Дата аудита: 2026-12-05. Код не менялся. Только чтение кода/конфига и локальная оценка размера промпта (без запуска модели, без сети).

## 1) Область аудита (фактические точки)

- `backend/app/llm/ollama_provider.py` — вызов Ollama `/api/chat`, `num_ctx`, `num_predict`, `finish_reason`.
- `backend/app/llm/base.py` — контракт `LLMRequest/LLMResponse` (`max_tokens`, `finish_reason`, usage).
- `backend/app/llm/openai_provider.py` — облачный провайдер (для полноты): свой `max_tokens`, retry при пустом `length`.
- `backend/app/config.py`, `.env.example` — лимиты/дефолты.
- `backend/app/agents/draft_agent.py` — сборка промпта, усечение контекста, бюджеты попыток, обработка ответа.
- `backend/app/agents/evidence_pack.py` — лимиты фактов/сумм/дат/документов в пакете.
- `backend/app/services/draft_service.py` — что передаётся в генерацию (настройки, trace/law context, pack).
- `backend/app/model_routing/cache.py` — ключ кэша (включает `max_tokens`), хранение ответа.
- `backend/app/llm/preflight.py` — пробный запрос (использует `num_ctx`/`max_tokens=32`).
- Реестр «причин завершения» GENERATED/OUTPUT_TRUNCATED/EMPTY_OUTPUT/GENERATION_ERROR в коде не найден (поиск по `backend/app`).

## 2) Таблица «лимит → фактическое значение → где задан → что при превышении»

| Лимит | Фактическое значение (код/дефолт) | Где задан (файл:строка) | Что происходит при превышении / примечание |
|---|---:|---|---|
| `num_ctx` (Ollama context window) | 8192 токенов | `config.py:163` (`ollama_num_ctx`), передаётся в `llm/__init__.py:44`, используется в `ollama_provider.py:54,63,80` (`options.num_ctx`) | Ollama получает жёстный `num_ctx`; при переполнении усечение/поведение определяется Ollama (не контролируется кодом). Код не считает токены промпта перед вызовом. |
| `num_predict` / output budget раздела (попытка 1) | 420 токенов | `config.py:372` (`draft_max_tokens`), применяется `draft_agent.py:1558` → `LLMRequest.max_tokens`; Ollama маппит в `options.num_predict` (`ollama_provider.py:95-96`) | Ответ может оборваться по лимиту токенов. `finish_reason/done_reason` не проверяется; обрыв детектируется эвристикой «конец не на пунктуации» (`draft_agent.py:597-600`) → добавляется `[текст оборван по лимиту ответа]` и `needs_review`, но причина не сохраняется как статус. |
| `num_predict` / output budget раздела (попытка 2, с якорем) | 760 токенов | `config.py:375` (`draft_max_tokens_retry`), `draft_agent.py:1558` | То же: только эвристика обрыва по пунктуации; `done_reason` игнорируется. |
| `draft_context_chars` (бюджет сплошного текста документов на раздел) | 4000 символов | `config.py:376-379` (`draft_context_chars`), копируется в `EvidencePack.context_budget` (`evidence_pack.py:168-170,678`), используется как cap в `draft_agent.py:353-358` | Сплошные тексты документов обрезаются до бюджета/на документ; остаток молча не попадает в промпт. |
| `FULL_TEXT_BUDGET` (константа агента) | 4000 символов | `draft_agent.py:210-216` | Фактический дефолт совпадает с config; реальный cap берётся как `min(full_budget, pack.context_budget)` (`draft_agent.py:356-358`). |
| `FULL_TEXT_PER_DOC` | 2500 символов | `draft_agent.py:217`, применяется `draft_agent.py:300-305` | Текст документа обрезается до `room/per_doc`, добавляется ` …` (`draft_agent.py:305`), без записи в лог/метаданные. |
| Усечение полного текста при traceable-контексте | 1200 символов (ключевые секции: operative/motivating/established/descriptive), иначе 2500 | `draft_agent.py:345-352` | При наличии traceable-context бюджет полного текста **снижается** (1200/2500) и затем ещё ограничивается `pack.context_budget` (`min(...)`). Снижение молчаливое. |
| Лимит фактов в prompt на категорию | 6 элементов | `draft_agent.py:329-336` (`pack.text_for(..., limit=6)`, `by_category(... )[:6]`) | Остальные факты категории не включаются; логирования исключений нет. |
| Лимит сумм/дат в сводке промпта | суммы 10, даты 8 | `draft_agent.py:174-181` (`pack.amounts[:10]`, `pack.dates[:8]`) | Остальные суммы/даты не показываются модели (но остаются в пакете). |
| Лимит traceable amount_items в prompt | 12 | `draft_agent.py:420` | Остальные ledger items не попадают в промпт. |
| Лимит traceable facts в prompt | 8 | `draft_agent.py:431` | Остальные facts не попадают. |
| Лимит traceable spans в prompt | 12 (и 8 в сводке draft_service) | `draft_agent.py:441`; `draft_service.py:384-391` | Остальные spans не попадают. |
| Лимит law blocks в prompt | 8 блоков | `draft_agent.py:459` | Остальные нормо-блоки не попадают. |
| Лимит RAG-контекста норм (символы) | 1500 символов | `config.py:335-336` (`rag_laws_context_chars`), используется `draft_service.py:127,131` | `law_context_for_case`/materials context ограничиваются этим бюджетом (обрезание внутри RAG-слоя/контекста). |
| Лимит query для RAG норм | 1500 символов | `draft_service.py:115-123` (`query ... [:1500]`) | Хвост запроса к поиску норм отбрасывается молча. |
| Лимит EvidencePack: суммы/даты | 20/20 | `evidence_pack.py:822-823` | Лишние суммы/даты отбрасываются после извлечения. |
| Лимит EvidencePack: фактов на документ на категорию | 6 (`PER_DOCUMENT_LIMIT`) | `evidence_pack.py:534-538,800-820` | Доп. предложения документа в ту же категорию пропускаются. |
| Лимит EvidencePack: предложений-кандидатов | отбрасываются короткие <=25 символов, кроме «критичных» | `evidence_pack.py:315-365` | Короткие фразы без суммы/даты/требования теряются (осознанно, но молча). |
| Лимит EvidencePack: длина текста факта | 500 символов | `evidence_pack.py:809-820` (`sentence[:500]`) | Факт обрезается до 500 символов без пометки. |
| Лимит участников/адресов/шапки при извлечении | head 600 символов для ролей | `evidence_pack.py:707-728` | Роли вне первых 600 символов текста не извлекаются. |
| Контекст окна для legal audit (не генерация) | 120 символов | `verification/legal_audit.py:201-214` | Служебный контекст проверки, не LLM budget. |
| OpenAI `max_tokens` (облачный провайдер) | дефолт 700, но фактически `max(request.max_tokens, config.openai_max_tokens)` | `config.py:197`, `llm/__init__.py:74`, `openai_provider.py:63-85,120-127,322-327` | Даже если запросить меньше, провайдер поднимет до `openai_max_tokens` (нижняя граница). При пустом ответе и `finish_reason=length` делает retry с удвоением до 2000 (`openai_provider.py:343-373`). |
| OpenAI retry budgets | transport retries = `openai_retries` (дефолт 2), empty retry budget = 1 | `config.py:199-205`, `openai_provider.py:86-95,214-248,343-352` | Пустой ответ после бюджета retry превращается в `LLMError` (`openai_provider.py:368-373`). |
| Ollama timeout / keep-alive | timeout 120s, `keep_alive="30m"` | `config.py:158`, `ollama_provider.py:52-94,128-139` | Таймаут → `LLMError`; keep_alive влияет на выгрузку модели, не на токены. |
| Cache key учитывает max_tokens/параметры | да (но не `metadata`) | `model_routing/cache.py:96-121` | Разные `max_tokens` не схлопываются; `metadata` не влияет на ключ (по контракту). |
| `json_schema` / `format` | передаётся в Ollama payload | `ollama_provider.py:119-125`, `base.py:50-57` | Ограничивает форму ответа; не ограничивает размер контекста. |
| Preflight пробный запрос | `max_tokens=32`, `num_ctx` из настроек | `llm/preflight.py:178-194` | Только диагностика; не влияет на боевой draft. |

## 3) Перечень мест молчаливого усечения (и последствия)

| Место | Что усекается | Как проявляется | Последствие |
|---|---|---|---|
| `draft_agent.py:300-305` (`_full_document_blocks`) | Текст ключевого документа до `room/per_doc` (2500) и общего бюджета | В конец добавляется ` …`, цикл прерывается по бюджету (`break`) | Модель не видит хвост документа; факты/суммы/даты из конца документа могут не попасть в генерацию. Нет записи, какой документ/какой диапазон исключён. |
| `draft_agent.py:345-358` (`build_section_prompt`) | Полный текстовый бюджет принудительно снижается до 1200/2500 при traceable-context | Ветка `has_traceable` выбирает меньший `full_budget` | Даже при `draft_context_chars=4000` ключевые секции получают только 1200 символов full text. Снижение не логируется. |
| `draft_agent.py:329-336` | Факты по категории: только первые 6 (`limit=6`) | Срез списка | Остальные факты категории невидимы модели; влияние на полноту не фиксируется. |
| `draft_agent.py:420,431,441,459` | Traceable amount_items/facts/spans/law blocks: 12/8/12/8 | Срезы списков | Потеря подтверждающих spans/фактов/норм в prompt без отметки «что исключено». |
| `draft_agent.py:174-181` | Сводка сумм/дат в prompt: 10/8 | Срезы `pack.amounts[:10]`, `pack.dates[:8]` | Модель может не увидеть редкие, но важные суммы/даты в сводке (хотя они могут быть в тексте документа, если тот попал). |
| `draft_service.py:115-123` | Query для law RAG обрезается до 1500 символов | `[:1500]` | Поиск норм строится по усечённому запросу; релевантные нормы могут не найтись. |
| `draft_service.py:384-391` | Trace evidence refs в summary: 8 spans, quote 120 символов | `[:8]`, `[:120]` | Summary для контекста теряет часть ссылок/цитат. |
| `evidence_pack.py:800-820` | Не более `PER_DOCUMENT_LIMIT=6` фактов на документ на категорию | `Counter` + `continue` | Факты документа сверх лимита не попадают в EvidencePack вообще (не только в prompt). |
| `evidence_pack.py:809-820` | Текст факта обрезается до 500 символов | `sentence[:500]` | Длинное предложение/требование теряет хвост. |
| `evidence_pack.py:315-365` | Короткие предложения <=25 символов отбрасываются, кроме критичных | Фильтр в `_sentences()` | Некритичные короткие факты теряются. |
| `evidence_pack.py:707-728` | Роли участника ищутся только в первых 600 символах | `head = text[:600]` | Участник, упомянутый позже, не попадёт в participants. |
| `evidence_pack.py:822-823` | Списки amounts/dates ограничены 20 | `[:20]` | Избыточные суммы/даты отбрасываются. |
| `draft_agent.py:597-600` (`_postprocess`) | Обрыв ответа по лимиту output токенов не распознаётся по `finish_reason` | Эвристика: если строка не заканчивается `. ! ? ; : » ) ] } " '` → добавляется `[текст оборван по лимиту ответа]` + `NEEDS_REVIEW` | Ложно-положительные/ложно-отрицательные возможны (напр. текст закончился корректно, но нет пунктуации; или обрыв на границе предложения). Нет машинного статуса truncation. |
| `draft_agent.py:1649-1657` | Пустой/непригодный ответ модели | Секция получает `error/gap "раздел не сформирован..."`, текст пустой | Различие EMPTY_OUTPUT vs OUTPUT_TRUNCATED vs GENERATION_ERROR не сохраняется; `finish_reason` теряется. |
| `ollama_provider.py:153` | `finish_reason` берётся из `done_reason`, но дальше не используется в draft pipeline | Сохраняется только в `LLMResponse` | Невозможно надёжно отличить `length`/`stop`/ошибку после генерации раздела. |
| `openai_provider.py:322-327,343-373` | `max_tokens` принудительно >= `openai_max_tokens` (700); при пустом `length` — silent retry с увеличением бюджета | Повтор внутри провайдера | Фактический output budget может быть больше запрошенного; причина пустого первого ответа не возвращается в результат (только исключение при исчерпании). |
| `model_routing/cache.py:209-220` | Кэш возвращает копию ответа; ключ не включает `metadata` | Прозрачно для вызывающего | Не усечение, но может скрыть различия запусков с разными metadata; бюджетные параметры (`max_tokens`) учтены. |

## 3.1) Что исправлено после составления отчёта

Обновление от 2026-12-05 (этап 5 ТЗ):

- `_full_document_blocks` больше не обрывает цикл молча: отбор идёт через `app.llm.context_budget.select_fragments`, документы, не поместившиеся в бюджет, пишутся в лог с причиной и числом токенов. Внутри документа лимит `per_doc` сохранён, усечение помечено `…`.
- Введены раздельные output budgets (`app.llm.output_budget`): `DRAFT_SECTION` ограничен 900 токенами, конфиг не может превысить бюджет задачи.
- Введён `app.llm.generation_status`: `EMPTY_OUTPUT`, `OUTPUT_TRUNCATED`, `GENERATION_ERROR` различаются и сохраняются в результате раздела; обрыв по `finish_reason=length` больше не определяется только пунктуацией.
- Остаются (не исправлено этим этапом): срезы списков фактов/spans/law, query 1500, `PER_DOCUMENT_LIMIT`, `[:20]` для сумм/дат, снижение full-text бюджета при traceable без отдельной записи в результате.

## 4) Расчёт available_input_tokens (§6.2) — с явными допущениями

Формула из ТЗ:
`available_input_tokens = context_window - reserved_output_tokens - safety_margin`

### Входные факты (код)

- `context_window` = `ollama_num_ctx` = **8192** (`config.py:163`, `ollama_provider.py:80`).
- `reserved_output_tokens` в коде не выделен как отдельный бюджетный параметр. Фактически резервируется только `num_predict`:
  - попытка 1: **420** (`config.py:372`, `draft_agent.py:1558`);
  - попытка 2: **760** (`config.py:375`, `draft_agent.py:1558`).
- `safety_margin` в коде **не задан**.
- Токенизатор в боевом draft-пути **не используется** (поиск по `backend/app` вне harness: `count_tokens`/`tiktoken` нет; tokenizer есть только в `harnesses/*` и `ingestion/injection_guard.py` для классификатора Prompt Guard).

### Допущения для расчёта (явно)

1. Контекстное окно считаем равным `num_ctx=8192` (конфиг), а не реальному окну модели в Ollama/GGUF.
2. `reserved_output_tokens` принимаем равным `num_predict` (420/760), хотя фактически нужен запас и на служебные токены chat-template.
3. `safety_margin` принимаем консервативно **256 токенов** (допущение аудита; в коде отсутствует) на chat template/спецтокены/расхождение токенизаторов.
4. Оценка токенов промпта: подтверждённого токенизатора для боевого пути нет; использована локальная проверка символьно + plain-encode локальным HF tokenizer (Vikhr tokenizer, `local_files_only`) на синтетическом промпте того же размера.

### Расчёт

- Попытка 1: `available_input_tokens = 8192 - 420 - 256 = 7516` токенов (допущение).
- Попытка 2: `available_input_tokens = 8192 - 760 - 256 = 7176` токенов (допущение).

### Подтверждённая оценка размера репрезентативного промпта (без вывода содержимого)

Фикстура: `artifacts/eval_bundle/pilot/cases/gold-case-2-456-2025.json` (8 docs, total_doc_chars=14618). 
Симуляция промпта секции (системный промпт + user-промпт с evidence filler размера, равного бюджету `selected_chars=4000`): 
- `system_chars=654`, `user_prompt_chars_approx=5350`, `total_prompt_chars_approx=6004`.
- Грубая оценка: ~1501 токен (chars/4) … ~2401 токен (chars/2.5).
- Локальный tokenizer (Vikhr, plain encode, без chat template — template отсутствует): **916 tokens** на synthetic prompt того же размера (`mode=plain_encode_fallback`).

Интерпретация: при текущем `draft_context_chars=4000` типовой prompt секции укладывается в `8192` с большим запасом; основной риск переполнения — не текущий дефолт, а увеличение `draft_context_chars`/добавление больших law/trace блоков без token budget manager. Отдельный риск — пустой/обрезанный ответ из-за малого `num_predict` (output), а не из-за input context.

## 5) Предложения отдельных output budgets по задачам (§6.4)

Основание: текущие фактические бюджеты/наблюдения в коде (не замер качества на модели). Числа — предложения для внедрения в конфиг, а не уже действующие значения.

| Задача | Текущий факт | Предложение (output tokens) | Обоснование |
|---|---|---:|---|
| Извлечение фактов (JSON) | `facts_extractor.py:359` max 1500; repair 900 (`:495`) | 1200 основной / 800 repair | JSON-контракт + ограниченный набор фактов; 1500 уже используется как верхняя граница, repair меньше. Нужен отдельный конфиг, а не хардкод. |
| QA / классификация / guard | `llm_guard.py:75,91` `num_predict=8`; rerank `num_predict=1` (`rerank/provider.py:100`) | 8-32 (по задаче) | Бинарные/короткие ответы; большой бюджет только повышает риск болтовни. |
| Резолютивная часть | Собирается rules (`draft_agent.py` RULES_BUILT_SECTIONS, operative builder), LLM не вызывается | 0 (LLM не использовать) | Уже реализовано; сохранять rule-only. |
| Секционный проект (обычная секция) | 420 / retry 760 (`config.py:372,375`) | 600 основной / 1000 retry | 420 даёт обрывы (код уже содержит эвристику обрыва и retry). 600/1000 дают запас для русского судебного абзаца без ухода в длинную простыню; должно подтверждаться A/B на эталонных секциях. |
| Мотивировочная / установочная (сложные секции) | Те же 420/760; при некачестве fallback rules | 700 основной / 1200 retry | Эти секции чаще длиннее и чаще отклоняются (`unusable_reason`, motivating_shortcoming). Нужен per-section budget. |
| Полный проект (весь акт одной генерацией) | Не используется (генерация посекционная) | Не вводить; если вводить — >= 2500-4000 с секционной декомпозицией по-прежнему основной | Текущая архитектура специально посекционная из-за деградации качества на длинном ответе (`draft_agent.py:1408-1423`). |
| Предложения/правки (suggest_edits) | 420 (`drafting/suggest_edits.py:153`) | 400-600 | Короткие правки; достаточно текущего диапазона. |
| Criminal agent / claim draft | 900 (`criminal/agent.py:763`), 420 (`drafting/claim_draft.py:433,511`) | 600-900 / 400-700 по задаче | Разные задачи; нужны явные именованные бюджеты в config. |

## 6) Что надо логировать (минимум для §6.3/6.5 ТЗ)

Сейчас не логируется/не сохраняется (факт по коду): состав включённого/исключённого контекста, finish_reason, token usage в результате draft, причина усечения, полнота контекста.

Нужно логировать на каждый LLM-вызов секции (и persist в метаданные версии/verification/audit):

- Идентификаторы: `case_id`, `draft_id/version`, `section_key`, `attempt`, `provider`, `model`, `task_kind`.
- Бюджеты: `num_ctx`, `max_tokens` (requested/effective), `reserved_output_tokens`, `safety_margin`, `available_input_tokens_estimate`, метод оценки токенов.
- Вход: `prompt_chars`, `prompt_tokens_estimate` (или exact), `system_chars`, `evidence_blocks_count`, `full_text_budget`, `full_text_per_doc`, `traceable_mode`.
- Включённые документы: имя/ид, источник (full text / evidence item / trace span), сколько символов/фрагментов включено.
- Исключённые документы/фрагменты: имя/ид/категория, причина (`over_budget`, `per_doc_cap`, `category_limit`, `traceable_compact`, `short_sentence_filtered`, `fact_len_500`, `query_1500`, `law_blocks_cap`, и т.п.), сколько символов/элементов отброшено.
- Результат: `finish_reason/done_reason`, `prompt_tokens`, `completion_tokens`, `latency_ms`, `text_chars`, `empty_output`, `postprocess_truncated_heuristic`, итоговый статус `GENERATED|OUTPUT_TRUNCATED|EMPTY_OUTPUT|GENERATION_ERROR`.
- Полнота: `context_complete` (bool), `completeness_ratio` (включено/доступно по символам или items), список секций/требований, на которые могло повлиять исключение.
- Для cache: `cache_hit`, ключевые параметры кэша (без утечки ПДн в логи).

## 7) Что нельзя измерить без запуска (честно)

- Реальный `num_ctx`, фактически применённый загруженной моделью Ollama/GGUF (может отличаться от запрошенного 8192).
- Реальное потребление prompt tokens моделью на конкретном промпте (Ollama возвращает `prompt_eval_count/eval_count`, но нужен живой вызов; в коде это не сохраняется в draft-результат).
- Реальный `done_reason` на продовых промптах (`stop` vs `length`) и частота обрывов по output budget.
- Точный размер промпта в токенах для конкретной модели/чат-шаблона (в боевом пути токенизатора нет; локальная проверка сделана plain-encode fallback, без chat template).
- Влияние Ollama server-side truncation/context shifting при переполнении контекста.
- Реальная латентность/время под нагрузкой и поведение при `keep_alive`/cold start.
- Для OpenAI: фактический provider-side `max_tokens`/reasoning-поведение на реальных запросах без сетевого запуска.

## 8) Короткие выводы (для приоритизации)

- Output budget раздела жёстко задан (`420/760`) и передаётся в Ollama как `num_predict`, но причина остановки (`done_reason/finish_reason`) не используется и не сохраняется.
- Input budget формально не управляется: есть только символьные лимиты (`4000/2500/1200/[:N]`), без токенизации и без расчёта `available_input_tokens`.
- Есть несколько мест молчаливого усечения (документы, факты, trace/law блоки, query 1500), причём при traceable-context полный текст секции режется до 1200 символов.
- Статусов завершения `GENERATED/OUTPUT_TRUNCATED/EMPTY_OUTPUT/GENERATION_ERROR` в коде нет; обрыв определяется эвристикой пунктуации.
- При текущем дефолтном бюджете 4000 символов типовой prompt секции небольшой (~0.9k–2.4k токенов по грубой оценке), поэтому главный наблюдаемый риск сейчас — output truncation/пустой ответ, а не переполнение context window.
