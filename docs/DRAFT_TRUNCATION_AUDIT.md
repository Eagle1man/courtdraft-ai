# Аудит молчаливого усечения контекста/ответа (draft pipeline)

Дата: 2026-12-05. Только аудит по коду (без изменений кода/тестов).  
Основание: ТЗ `writing-block (18).md`, раздел 6 (Context/Output budgets) и §17; исторический отчёт `docs/GENERATION_BUDGET_REPORT.md`.

## 1. Что уже исправлено (подтверждено по коду)

| Что | Доказательство (код) | Статус |
|---|---|---|
| Context Budget Manager подключён к выбору полного текста документов | `backend/app/agents/draft_agent.py:34` импортирует `ContextFragment, build_budget, select_fragments`; `backend/app/agents/draft_agent.py:288-351` `_full_document_blocks()` собирает кандидатов, считает `token_budget = max(1, budget // 3)` (319-322), вызывает `select_fragments(...)` с `build_budget(context_window=token_budget + 2, reserved_output=1, safety_margin=1)` (323-333), включает только `selection.included` (335-341). | Исправлено (используется реально) |
| Исключённые по бюджету документы логируются | `backend/app/agents/draft_agent.py:342-350` при `selection.excluded` пишет `logger.info("Раздел %s: в промпт не вошли документы: ... fragment_id (reason, tokens ток.)")`. Логируются только исключения отбора `select_fragments` (не все виды усечений). | Исправлено частично |
| Output budget вынесен в отдельный модуль и применяется для секции черновика | `backend/app/llm/output_budget.py:16-24,61-77,110-123` задаёт `OutputTask.DRAFT_SECTION` (900 токенов) и `resolve_max_tokens()` (cap к бюджету задачи). `backend/app/agents/draft_agent.py:36` импортирует `OutputTask, resolve_max_tokens`; `backend/app/agents/draft_agent.py:1619-1622` передаёт `max_tokens=resolve_max_tokens(OutputTask.DRAFT_SECTION, cfg.draft_max_tokens if attempt==0 else cfg.draft_max_tokens_retry)`. | Исправлено |
| Статус завершения генерации классифицируется и различает обрыв/пусто/ошибку | `backend/app/llm/generation_status.py:16-56` определяет `GENERATED/OUTPUT_TRUNCATED/EMPTY_OUTPUT/GENERATION_ERROR` и `classify_generation()` (ошибка -> ERROR, пусто -> EMPTY_OUTPUT, finish_reason length/max_tokens/max_output_tokens -> OUTPUT_TRUNCATED). `backend/app/agents/draft_agent.py:1652-1656` вызывает `classify_generation(response.text, finish_reason=getattr(response, "finish_reason", None))`; `1656` сохраняет `section_generation_status = generation_status.value`. | Исправлено |
| `generation_status` сохраняется в результате секции / preflight | `backend/app/agents/draft_agent.py:1574` ставит `generation_status="PREFLIGHT_BLOCKED"` при preflight-блоке; `backend/app/agents/draft_agent.py:1782` пишет `generation_status=section_generation_status` в payload секции. (Отдельного structured-log события именно для generation_status в этом месте не видно; сохранение в payload есть.) | Исправлено (сохранение), логирование ограниченное |
| Preflight enforcement перед генерацией | `backend/app/agents/draft_agent.py:1570-1578` формирует `PREFLIGHT_BLOCKED`/`can_generate=False` при `force_block`/`not can_generate` (preflight-блок до генерации). Исторически также зафиксировано в `docs/GENERATION_BUDGET_REPORT.md` (п.3.1). | Исправлено (по коду/отчёту) |
| Провайдеры возвращают `finish_reason`/usage | `backend/app/llm/ollama_provider.py:145-154` возвращает `usage` (`prompt_eval_count/eval_count`) и `finish_reason=str(data.get("done_reason", "stop"))`. `backend/app/llm/openai_provider.py:375-383` возвращает `finish_reason=finish or "stop"`, usage/latency. | Исправлено (данные доступны) |

## 2. Таблица мест усечения (фактические)

| Файл:строка | Что усекается | Лимит | Логируется причина | Влияние на доказательность | Статус |
|---|---|---:|---|---|---|
| `backend/app/agents/draft_agent.py:313-315` | Полный текст документа (chunk) обрезается до `per_doc` с добавлением `…` | `per_doc=FULL_TEXT_PER_DOC=2500` (`:291-293`) | Нет | Среднее/высокое: хвост документа (подписи, реквизиты, поздние пункты) теряется без записи в результат | Осталось |
| `backend/app/agents/draft_agent.py:319-333,342-350` | Документы-кандидаты, не влезшие в token budget, исключаются из prompt | `token_budget=max(1,budget//3)`; `build_budget(context_window=token_budget+2,reserved_output=1,safety_margin=1)` | Да, `logger.info` со списком исключённых (`fragment_id`, reason, tokens) | Контролируемо: исключение прозрачно в логах, но не сохраняется в generation result/audit | Исправлено (есть причина в логе) |
| `backend/app/agents/draft_agent.py:390-399` | Для traceable-секций full text принудительно сжимается до 1200/2500 символов | `1200` (`operative/motivating/established/descriptive`), иначе `2500`; затем `min(full_budget, pack.context_budget)` | Нет (это не исключение fragments, а выбор лимита) | Высокое: при наличии traceable-контекста модель видит меньше полного текста, даже если `draft_context_chars` выше; риск пропуска факта вне trace/span | Осталось |
| `backend/app/agents/draft_agent.py:372-377` | Факты по категории для блока evidence | `limit=6` и `[:6]` | Нет | Высокое: лишние факты категории молча не попадают в prompt | Осталось |
| `backend/app/agents/draft_agent.py:429-436` | Fallback traceable context при ошибке retrieval | `evidence_spans[:10]`, `facts[:8]`, `amount_items[:12]` | Нет (исключение retrieval только `except Exception: ...` с fallback) | Среднее: при падении retrieval берётся произвольный префикс, не релевантный подбор | Осталось |
| `backend/app/agents/draft_agent.py:453-463` | Ledger amount_items в prompt | `[:12]`, `amount_item_id[:8]` | Нет | Среднее/высокое: суммы сверх 12 не видны модели; усечение id только косметическое | Осталось |
| `backend/app/agents/draft_agent.py:465-475` | Traceable facts в prompt | `[:8]`, dict value `[:4]` ключа, `sval[:120]`, `fact_id[:8]` | Нет | Высокое: факт может потерять поля (кроме первых 4) и текст значения >120 символов | Осталось |
| `backend/app/agents/draft_agent.py:477-484` | Traceable spans в prompt | `[:12]`, `quote[:160]` | Нет | Высокое: цитаты/якоря сверх лимита и хвост цитаты >160 символов теряются | Осталось |
| `backend/app/agents/draft_agent.py:496-501` | Law blocks из materials/RAG в prompt | `law_blocks[:8]` | Нет | Среднее: нормы сверх 8 не доходят до модели | Осталось |
| `backend/app/agents/draft_agent.py:517` | Даты в сводке фактов | `'; '.join(pack.dates[:8])` | Нет | Среднее: даты сверх 8 скрыты от модели (но могут быть в тексте документа) | Осталось |
| `backend/app/agents/draft_agent.py:639-642` | Эвристика обрыва по пунктуации добавляет маркер и `needs_review` | конец не в `.!?;:»)]}\"'` | Нет отдельного лога причины; результат помечается текстом/`needs_review` (не `finish_reason`) | Среднее: ложные срабатывания/пропуски возможны; источник истины об обрыве — не она | Осталось (эвристика) |
| `backend/app/agents/draft_agent.py:1619-1622,1652-1656,1685-1689` | Output budget + классификация обрыва | DRAFT_SECTION budget 900 (`output_budget.py:61-67`), фактический `min(request,max_tokens_budget)`; статус по `finish_reason` | Причина в статусе (`generation_status`) и gaps при truncation; структурного лога нет | Положительно: обрыв по `finish_reason` больше не теряется молча | Исправлено (основной риск закрыт) |
| `backend/app/services/draft_service.py:116-127` | Query для RAG законов собирается из evidence items и обрезается | `[:1500]` символов | Нет | Среднее: хвост запроса теряется, релевантные нормы могут не найтись | Осталось |
| `backend/app/services/draft_service.py:128` | Law context из материалов ограничен по символам | `max_chars=cfg.rag_laws_context_chars` (1500, `config.py:336`) | В этом месте не логируется; внутри `materials_law_context()` нужна отдельная проверка | Среднее: часть правового контекста из материалов может не попасть | Риск/требует проверки реализации |
| `backend/app/services/draft_service.py:390-408` | Trace ledger summary для prompt/контекста | amount items `[:20]`, span refs `[:8]`, quote `[:120]`, id `[:8]` | Нет | Среднее: сводка для модели/аудита неполная при большом деле | Осталось |
| `backend/app/services/section_retrieval.py:81` | Сериализация dict-значения факта в поисковый текст | первые 8 ключей (`list(val.items())[:8]`) | Нет | Низкое/среднее: поиск может не увидеть часть полей факта | Осталось |
| `backend/app/services/section_retrieval.py:105,110` | Текст evidence item в query и итоговый query | item `[:220]`; итоговый query `[:4000]` | Нет | Среднее: релевантные сигналы из хвоста query теряются | Осталось |
| `backend/app/services/section_retrieval.py:274-295,330-344,388-435` | Отбор spans/facts/amounts по лимитам (BM25/dense/fuse) | `span_limit/fact_limit/amount_limit` (дефолты 12/8/12), промежуточно `*3`/`*2`; итоговые списки срезаются | Нет (есть counts в `retrieval` метаданных, но нет причины/списка исключённых) | Среднее/высокое: нерелевантный или усечённый набор evidence может попасть в prompt; потеря контролируема только косвенно | Осталось |
| `backend/app/services/section_retrieval.py:337,423` | Query в результате retrieval обрезается | `query[:500]` | Нет | Низкое для генерации (метаданные), среднее для аудита | Осталось |
| `backend/app/agents/evidence_pack.py:708` | Поиск ролей участников только в первых 600 символах документа | `head = text[:600]` | Нет | Среднее: участник, упомянутый позже, не попадёт в participants | Осталось |
| `backend/app/agents/evidence_pack.py:742-751` | Поиск "служебных" заголовков только в первых 6 строках | `text.split("\n")[:6]` | Нет | Низкое/среднее: служебные строки дальше могут попасть как факты | Осталось |
| `backend/app/agents/evidence_pack.py:806-820` | Не более `PER_DOCUMENT_LIMIT` фактов на документ на категорию; текст факта режется до 500 | `PER_DOCUMENT_LIMIT=6` (`:536`), `sentence[:500]` (`:812`) | Нет | Высокое: факты документа сверх лимита теряются до retrieval/LLM; длинные формулировки обрезаются | Осталось |
| `backend/app/agents/evidence_pack.py:822-823` | Глобальные списки сумм/дат | `all_amounts[:20]`, `all_dates[:20]` | Нет | Среднее/высокое: суммы/даты сверх 20 не видны в pack summary/промпте | Осталось |
| `backend/app/orchestrator/graph.py:101-107,232-236,277-279` | Оркестратор режет evidence/hits/query/hints для анализа/ретрива | items `[:6]`, hit text `[:220]`, hits `[:4]`, query `[:1500]`, hits loop `[:10]`, hint `[:160]`, hints `[:6]` | Нет | Среднее: supervisor/analyzer получает урезанный контекст; влияет на решения/фиксы | Осталось |
| `backend/app/graphrag.py:111-113` | Текст узла графа в контексте | `text[:500]`, всего `limit` строк | Нет | Низкое/среднее: графовый контекст неполный | Осталось |
| `backend/app/llm/openai_provider.py:322-325` | `max_tokens` принудительно поднимается до `self._max_tokens` (дефолт 700) | `max(request.max_tokens or self._max_tokens, self._max_tokens)` | Нет | Среднее: запрос не может быть ниже провайдерного минимума; бюджет запроса и фактический budget расходятся молча | Осталось (семантика бюджета) |
| `backend/app/llm/openai_provider.py:343-373` | При пустом ответе с `finish_reason=length` делает скрытый retry с большим лимитом; первый ответ отбрасывается | retry до `EMPTY_RETRY_CAP`, budget `*2`, `empty_retry_budget` | Нет (нет лога/метаданных о первом truncated ответе) | Среднее: теряется причина/факт первого обрыва; усложняет аудит "почему модель не ответила/обрезала" | Осталось |
| `backend/app/llm/openai_provider.py:237` | Текст HTTP-ошибки обрезается | `detail = exc.response.text[:300]` | Частично (в исключении) | Низкое: диагностика усечена, но сам факт ошибки не молчаливый | Осталось (низкий риск) |
| `backend/app/llm/ollama_provider.py:95-96,135,153` | `num_predict` задаётся из `request.max_tokens`; HTTP-ошибка режется до 300; `finish_reason` возвращается, но не логируется | `detail[:300]` | Нет лога finish_reason/усечения | Низкое для текста ответа (finish_reason пробрасывается), среднее для наблюдаемости | Частично |

## 3. Что осталось рискованным

1. **Срезы списков фактов/сумм/дат/спанов без записи причины.** Это основной остаточный риск доказательности: `draft_agent.py` и `evidence_pack.py` отбрасывают элементы по `[:N]`/`limit`/`PER_DOCUMENT_LIMIT`, но не пишут в результат, какие именно элементы исключены и почему.
2. **Жёсткие cap'ы полного текста.** `_full_document_blocks()` режет каждый документ до `per_doc=2500` символов без лога (`draft_agent.py:313-315`), а при traceable-контексте `build_section_prompt()` принудительно снижает full budget до `1200/2500` (`draft_agent.py:390-399`). Это молчаливое сужение контекста до отбора бюджетом.
3. **Ограничение запроса RAG/поиска.** `draft_service.py:116-127` режет law-query до 1500 символов без лога; `section_retrieval.py` режет части query (`[:220]`, итог `[:4000]`) и возвращает `query[:500]` в метаданных. Потеря сигнала влияет на подбор норм/спанов.
4. **Провайдерные скрытые retry/нормализация бюджета.** `openai_provider.py` поднимает `max_tokens` до провайдерного минимума (`:322-325`) и при `length+empty` делает повтор с увеличенным лимитом, не сохраняя факт первого обрыва (`:343-373`). Итог может выглядеть как "просто ответился", но причина первичной деградации потеряна.
5. **Граф/оркестратор тоже работают на усечённом контексте.** `graph.py` и `graphrag.py` используют фиксированные `[:N]` для query/hits/items/текстов без аудита исключений.

## 4. Приоритеты исправлений (P0/P1)

### P0 (доказательность/потеря фактов без следа)
1. `backend/app/agents/evidence_pack.py:806-823` — логировать/сохранять исключения по `PER_DOCUMENT_LIMIT` и обрезание `amounts/dates[:20]`, `sentence[:500]` (счётчики + причины + идентификаторы документа/категории).
2. `backend/app/agents/draft_agent.py:372-377,429-436,453-501,517` — заменить немые `[:N]` на выбор с явным отчётом (что не попало: facts/spans/amount_items/law_blocks/dates; причина `limit`).
3. `backend/app/agents/draft_agent.py:313-315,390-399` — логировать/сохранять обрезание полного текста по `per_doc` и принудительный traceable cap (1200/2500), включая исходный размер и сколько символов отброшено.
4. `backend/app/services/draft_service.py:116-128,390-408` — фиксировать усечение law-query/context и trace summary (сколько items/spans отброшено, исходный размер).

### P1 (наблюдаемость/качество подбора)
1. `backend/app/services/section_retrieval.py:81,105,110,274-345,388-435` — возвращать/логировать excluded counts по spans/facts/amounts и факт усечения query.
2. `backend/app/llm/openai_provider.py:322-373` — логировать исходный/эффективный `max_tokens`, факт silent retry, первый `finish_reason`/пустой ответ; не терять первичную причину truncation.
3. `backend/app/llm/ollama_provider.py:145-154` + место вызова в draft pipeline — структурно логировать `finish_reason`, usage, пустой ответ.
4. `backend/app/orchestrator/graph.py:101-107,232-236,277-279`, `backend/app/graphrag.py:111-113` — добавить метаданные об усечении или явные лимиты в trace.

## 5. Итог

- Проверено по фактическому коду: `select_fragments` используется в `_full_document_blocks()` (`draft_agent.py:323-333`), `resolve_max_tokens()` используется в `draft_agent.py:1619-1622`, `generation_status` классифицируется и сохраняется в payload секции (`draft_agent.py:1652-1656,1782`).
- Исключённые по context budget фрагменты логируются (`draft_agent.py:342-350`), но большинство других усечений остаётся без причины в результате/аудите.
- Главный остаточный риск — немые `[:N]`/лимиты на evidence (facts/spans/amounts/dates/law blocks) и на полный текст документов.
