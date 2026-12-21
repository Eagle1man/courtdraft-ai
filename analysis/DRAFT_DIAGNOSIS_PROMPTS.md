# Диагностика: промпты/контекст/формат для draft (0% успеха)

Дата: 2026-12-05 (локальный анализ, только чтение).
Область: `backend/app/agents/draft_agent.py`, `backend/app/agents/evidence_pack.py`, `backend/app/services/draft_service.py`, `backend/app/services/drafting_assist.py`, `backend/app/harnesses/prompts/*`, `data/templates/civil_judgment.json`, `scripts/build_lora_dataset.py`, `scripts/probe_section.py`, `scripts/prompt_sizes.py`, артефакты `artifacts/v7/eval_lora/results.json` (и v6 та же картина). Стратегия: `writing-block (17).md`, разделы 2/10/11.

## 1) Где в коде живёт draft

- Основной генератор: `backend/app/agents/draft_agent.py` (`generate_draft`, `build_section_prompt`, `SYSTEM_PROMPT`, `SECTION_ANCHORS`, `RULES_BUILT_SECTIONS`).
- Сбор контекста: `backend/app/agents/evidence_pack.py` (`build_evidence_pack`, `EvidencePack.text_for`, `extract_money/dates`, классификация предложений по категориям).
- Оркестрация: `backend/app/services/draft_service.py` (`build_pack` -> `apply_law_context` -> `generate_draft` / `run_pipeline` -> `verify_draft` -> persist).
- Альтернативный "assist" scaffold (не основной pipeline): `backend/app/services/drafting_assist.py` + `backend/app/harnesses/prompts/draft_assist.json` (`prompt_id=draft_assist`, версия 1).
- Шаблон разделов решения: `data/templates/civil_judgment.json` (секции introductory/descriptive/objections/established/motivating/operative + `evidence_categories` + `prompt_hint`).
- Тренировочная сборка LoRA-датасета (узкая задача): `scripts/build_lora_dataset.py` (резолютивная часть).

## 2) Фактический system/user prompt для draft (production)

### System (`draft_agent.SYSTEM_PROMPT`)
```text
Ты - помощник суда. Пишешь черновик текста одного раздела решения суда.

Правила:
1. Начинай фразу с текста раздела. Никакого введения, рассуждений, нумерации.
2. Никаких не нужных служебных слов вначале
   ("Вводная / Описательная / Мотивировочная часть", "Выводы", "Судья", "Проверено").
   Не пустые для тебя, а не текст для суда.
3. Не выдумывай факты, суммы, даты и нормы. Все только из материалов.
4. Если сведений не хватает - напиши "{review}".
5. Если подходящей нормы права в материалах нет - напиши "{no_law}".
6. Без markdown, в официально-деловом стиле, короткими предложениями.
```
Плейсхолдеры: `review="Нужны данные специалиста"`, `no_law="Норма права не найдена. Требуется проверка специалистом."`.

### User (`build_section_prompt`)
Собирается программно и содержит:
- Заголовок задачи: `Напиши раздел <{name}> решения суда.` + `Назначение раздела` + `prompt_hint` из шаблона.
- Блок "Известно о деле": номер дела, суд, категория, юрисдикция (`_jurisdiction_note`), участники (`_format_participants`), суммы (`_format_amounts`, либо маркер NEEDS_REVIEW), даты.
- "Материалы дела - не ответ, а источник..." с ограничителем `<<<МАТЕРИАЛЫ ... МАТЕРИАЛЫ>>>`.
- Блоки доказательств по `section.evidence_categories`: `pack.text_for(category, limit=6)` (формат `- {text} (источник: {citation})`).
- Полные тексты ключевых документов (`_full_document_blocks`, бюджет `pack.context_budget`, по умолчанию 4000 симв.; для traceable секций operative/motivating/established/descriptive режется до 1200/2500). Отбор документов эвристикой по имени (`_SECTION_DOCS`, `_KEY_DOC_RE`).
- Пробелы: `[Пробелы в материалах]` (`pack.gaps`).
- Traceable-блок `[TRACEABLE_EVIDENCE_AND_LEDGER]` (retrieval spans/facts/amount_items, конфликты сумм, ссылки на span_id/page/doc) + правила provenance.
- Блок `[Нормы права по делу (из базы)]` только для `established`/`motivating` (вырезается `TRACE_LEDGER_SUMMARY`).
- Хвост-инструкция: "Пиши только текст раздела <name>. Не пиши название раздела. Сначала возьми нужные сведения из этих текстов документов. Пометку <NEEDS_REVIEW> ставь только если данных там действительно нет. Пиши факты, а не названия документов. Если в материалах указан список задач..." (про "не копировать задачи/не рассуждать"), "Если норма права в материалах нет - напиши: {NO_LAW_FOUND}".
- На 2-й попытке добавляется якорь: `Начни текст ровно с фразы <{anchor}>` + запрет рассуждений (`SECTION_ANCHORS`: descriptive/established/motivating).

### Параметры вызова LLM (`generate_draft`)
- `role=GENERATION`, `temperature=0.1`, `max_tokens=cfg.draft_max_tokens` (420) / retry 760.
- Ответ проходит `_postprocess` (срез заголовков/markdown/эха/повторов, маркеры NEEDS_REVIEW/NO_LAW_FOUND) + `unusable_reason` (пусто/не-русский/рассуждения/слишком коротко/повторы). При непригодности — retry с якорем, затем rule-fallback/gaps.
- Доп. гейты: `mark_unsourced_amounts`, `mark_unsourced_dates`, `motivating_shortcoming` (мин. 400 симв. + ссылка на норму права), проверка сумм по назначению.

## 3) Фактический "промпт" для извлечения фактов (сравнение)

В production извлечение фактов — **детерминистическое, не LLM-черновик**:
- `build_evidence_pack()` режет текст на предложения, чистит служебные строки (`_servile`), классифицирует `_classify(sentence, doc_type)` по ключевым словам/типу документа в категории `claims/objections/evidence/protocol_findings/established_facts/legal_position` (ограничение `PER_DOCUMENT_LIMIT=6`, порядок категорий фиксирован).
- Извлекает деньги/даты/участников/суд/номер дела regex-ами (`MONEY_RE`, `DATE_RE`, `DATE_DOT_RE`, `extract_participants` по ролям в шапке).
- Формирует `gaps` при отсутствии правовой позиции/установленных фактов/сумм.
- LLM здесь не пишет JSON фактов; он получает уже собранный EvidencePack.

Harness-промпты (есть, но это не основной fact-pipeline):
- `harnesses/prompts/fact_extraction.json` (v1): `"Извлекает факты из судебного документа..."` / шаблон `Извлеки только JSON по схеме: amounts..., dates..., parties..., summary... Не добавляй пояснений.` Переменных нет, schema_ref=`FACT_SCHEMA`, но шаблон не параметризован документом (нет `{text}`/`{context}`) — использовать как реальный экстрактор без обвязки нельзя.
- `harnesses/prompts/claim_support.json` (v1): NLI-классификация entailment/neutral/contradiction по `{premise}/{hypothesis}` (JSON).
- `harnesses/prompts/draft_assist.json` (v1): очень тонкий scaffold `"Собери черновик раздела..."` с `{context}`; не соответствует боевому `build_section_prompt`.

## 4) Какой контекст реально передаётся в draft

- Вход — `EvidencePack`: предложения-доказательства (обрезка `text[:500]`), citations, amounts/dates/participants/gaps, `documents` (полные тексты), `law_context`, `trace_context`.
- В секционный prompt попадает: summary + evidence blocks (до 6 айтемов на категорию) + полные тексты выбранных документов (по эвристике имён, с бюджетом) + gaps + trace spans/facts/ledger + нормы права (только для 2 секций).
- Ограничения/потери контекста (фактические):
  - `context_budget` по умолчанию 4000 симв. (`DRAFT_CONTEXT_CHARS`), `FULL_TEXT_BUDGET=4000`, `FULL_TEXT_PER_DOC=2500`; при traceable ещё жёстче (1200/2500) — комментарий прямо фиксирует: "если промпт раздела больше окна контекста, Ollama обрезает..." (`prompt_sizes.py`).
  - `text_for(..., limit=6)`, `PER_DOCUMENT_LIMIT=6`, обрезка предложения до 500 симв.
  - Отбор документов по имени/regex (`_KEY_DOC_RE`, `_SECTION_DOCS`) — нерелевантно названные файлы могут не попасть.
  - Категоризация фактов эвристическая (ключевые слова) — ошибки классификации уводят факт в другую категорию/теряются для секции.
  - Только секции `established,motivating` идут в LLM по умолчанию (`MODEL_SECTIONS`); `introductory/descriptive/objections/operative` rule-built (`RULES_BUILT_SECTIONS`). То есть "драфт решения" в production — гибрид, не одна LLM-генерация.

## 5) Eval (DR-Tulu LoRA, v7/v6): что ожидалось vs что вернулось для draft

Источник: `artifacts/v7/eval_lora/results.json` (`arms.drtulu_lora`: n=34, fact_recall=0.5192, draft_coverage=0.0, link_accuracy=0.6667, citation_precision=0.8824, tool_call_valid=1.0). В v6 картина та же (draft_coverage=0.0).

Draft-задачи (2 шт., обе одинаково):
- `lora-case-044-draft-06` (task=draft): `tool_call_valid=true (2/2)`, `steps=3`, `citations=[]`, `needs_review=true`, `draft_coverage=0.0`, `answer_text` = отказ: "В предоставленных ... нет достаточной ... для заключения ... нужно больше данных..." (текст идентичен для 044 и 045).
- `lora-case-045-draft-06` — идентичный отказ/метрики.

Для сравнения fact-задача в том же eval успешнее и в другом формате:
- `gold-case-2-101-2025-fact-02` (task=fact): `fact_recall=1.0`, `citation_precision=1.0`, `needs_review=false`, `answer_text` содержит конкретный факт + `citations` с `doc_id/filename/quote/start/end`.
- Link/прочие задачи тоже возвращают grounded answer/citations; draft — единственный тип с 0.0 coverage и шаблонным отказом.

Вывод по формату: eval-агент (DR-Tulu, tool-using) ожидает/поощряет **grounded answer с цитатами/доказательствами** (как fact/link). Draft-задача требует генерации проекта решения (длинный свободный юридический текст), но модель отвечает отказом-обоснованием без цитат и без текста проекта. Это расхождение формата/жанра ответа.

## 6) Что в промпте/контексте провоцирует отказ (гипотеза подтверждается)

1. **Жанр/авторитетность задачи vs роль**: system называет роль "помощник суда" и просит "пишешь ... решение суда" (юридически значимый акт). При этом в промпте нет явного каркаса "это ПРОЕКТ, человек проверяет/решает" (он есть в AGENTS, но не в SYSTEM_PROMPT/user). Для safety-настроенной модели это повышает вероятность отказа.
2. **Жёсткие запреты без безопасного пути**: "не выдумывай факты/суммы/даты/нормы" + "если нет — напиши NEEDS_REVIEW/NO_LAW_FOUND" заданы, но модель в eval выбрала глобальный отказ ("недостаточно данных") вместо частичного черновика с маркерами. Значит инструкция допускает отказ как "безопасный" исход; нет требования "всегда выдай структуру раздела и пометь пробелы маркером".
3. **Перегруз/дефицит релевантного контекста одновременно**: prompt смешивает большой сырой корпус (полные тексты документов, trace ledger, spans, law blocks, gaps) при малом окне/бюджете (4000 симв. budget, 420 токенов на ответ, num_ctx ограничения отмечены в коде). Для мотивировочной части критичные факты могут не попасть (эвристический отбор документов/категорий, limit=6), а модель видит "пробелы" и отказывается.
4. **Несоответствие формату eval/обучения**: обучение LoRA (build_lora_dataset) учило узкой задаче "черновик резолютивной части по обстоятельствам" (user=факты, assistant=оперативная часть, без tool-агентной citation-QA). Eval DR-Tulu — agentic tool-calling с оценкой draft_coverage/citations; факт-задачи награждают точечный grounded ответ. Модель переносит паттерн "ответь только если есть основание/цитата" и отказывается от генерации цельного драфта.
5. **Качество/форма контекста**: evidence items — обрывочные предложения (до 500 симв.), классификация по ключевым словам (`_classify`/`_servile`) шумная; "Нормы права..." добавляются только established/motivating; суммы/даты передаются агрегированно и отдельно от места в документе. Это плохо соответствует задаче "собери юридически связный проект решения".
6. **Технические ограничители ответа**: `max_tokens=420` (retry 760) для судебного раздела мало; `unusable_reason` отбрасывает рассуждения/не-русский/короткое/повторы — но также отбрасывает и частично полезные ответы, усиливая цикл "пусто -> fallback/провал".

## 7) Минимальные правки (без реализации)

1. **В SYSTEM_PROMPT явно зафиксировать режим проекта**: "Ты готовишь ПРОЕКТ судебного акта. Финальное решение принимает человек. Нельзя выдумывать; если данных нет — ставь маркер NEEDS_REVIEW/NO_LAW_FOUND, но раздел всё равно сформируй по имеющимся материалам." Убрать/ослабить формулировки, поощряющие глобальный отказ.
2. **Запретить отказ вместо структуры**: в user-промпте добавить "Не отказывайся от генерации. При нехватке данных верни частичный черновик + маркеры пробелов по пунктам".
3. **Согласовать формат с задачей**: для LLM-секций оставить plain-text секции с якорем; для agentic-eval/dataset — отдельно определить формат draft (например, секционированный текст/JSON со секциями и citations на пункты доказательств) и обучать/оценивать на нём же. Не смешивать "ответ-цитата на вопрос" и "проект решения".
4. **Сузить и упорядочить контекст**: подавать по секции только релевантные категории + top-N опорных фактов (с цитатами doc/page) + нормы; убрать шумные полные простыни документов или делать extractive summary до лимита. Гарантировать попадание ключевых документов (иск/договор/расчёт/отзыв) не по имени-файла, а по document_type/роли.
5. **Поднять бюджет ответа/окна под задачу**: увеличить `draft_max_tokens`/`num_ctx` для мотивировочной/установочной секции или генерировать под-пункты; иначе модель обрывает текст (код уже помечает обрыв).
6. **Унифицировать fact-extraction вход**: привести `fact_extraction.json` к реальному виду (добавить переменную текста/контекста, строгую JSON-схему) или явно использовать детерминистический extractor как единственный источник фактов для draft; не держать "мертвый" промпт.
7. **Добавить явную привязку к доказательствам в выводе**: требовать в каждой смысловой фразе/абзаце ссылку на источник из EvidencePack (doc/page/chunk) — это совместит требование groundedness (как в fact-задачах) с жанром draft.

## 8) Ключевые доказательства (файлы/строки)

- `backend/app/agents/draft_agent.py`: SYSTEM_PROMPT (L105-L120), anchors/rules (L96-L103, L61), build_section_prompt (L621-L760+), generate_draft вызов LLM (L1514-L1565), postprocess/unusable handling (L520-L620, L1598-L1668).
- `backend/app/agents/evidence_pack.py`: budgets/limits (L286-L333, L870-L919), classification/pack build (L520-L919), gaps (L933-L947).
- `backend/app/services/draft_service.py`: build_pack/apply_law_context/generate pipeline (L79-L190, L241-L520).
- `backend/app/config.py`: `draft_max_tokens=420`, `draft_max_tokens_retry=760`, `draft_context_chars=4000`, `model_sections=established,motivating`.
- `backend/app/harnesses/prompts/fact_extraction.json`, `draft_assist.json`, `claim_support.json` — контраст форматов.
- `scripts/build_lora_dataset.py`: обучающая задача = резолютивная часть по обстоятельствам (SYSTEM_PROMPT L56-L60), не agentic draft с цитатами.
- `artifacts/v7/eval_lora/results.json`: draft cases `lora-case-044/045-draft-06` — refusal, `draft_coverage=0.0`, citations пусто, tool calls ok; fact case `gold-case-2-101-2025-fact-02` — grounded answer+citations.
