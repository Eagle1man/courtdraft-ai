# Интеграция PageIndex + SGR в CourtDraft AI

Дата: 03.12.2026. Проектный документ. Код не менялся; документ описывает дизайн интеграции и PoC.

## Контекст и границы

CourtDraft готовит **проект** судебного акта по материалам дела. ИИ не принимает решение, человек проверяет и утверждает результат. Интеграция PageIndex + SGR должна усиливать поиск по материалам, трассируемость и контролируемость рассуждения, но не подменять детерминированную проверку и не создавать облачную зависимость.

Текущее состояние, от которого отталкивается дизайн:

| Область | Сейчас в коде | Ограничение |
|---|---|---|
| RAG | `backend/app/rag/retrieval.py`, `store.py`, `shared.py`: dense + BM25 + RRF по Qdrant, 3 коллекции (`legal_laws`, `legal_cases`, `case_documents`), фильтры по метаданным, опциональный rerank | Чанк фиксированного размера теряет структуру документа: оглавление, разделы, таблицы, сквозные номера страниц в большом PDF плохо представлены как самостоятельные узлы |
| Evidence Pack | `backend/app/agents/evidence_pack.py`: факты с источником, суммы/даты/реквизиты регулярками, `law_context`, `trace_context` | Разметка по предложениям и категориям не является деревом документа; длинные дела на 300+ страниц дают большой контекст и риск пропуска нужного фрагмента |
| Section retrieval | `backend/app/services/section_retrieval.py`: BM25/гибрид по `evidence_spans/facts/amount_ledger`, секционный отбор | Работает по уже подготовленным trace-объектам; не строит дерево исходного документа и не навигирует по разделам/таблицам как по структуре |
| PageIndex (зачаток) | `backend/app/pageindex/index.py`, `search.py`, `models.py`, `backend/app/civil/pageindex.py`: дерево по заголовкам/блокам, лексический поиск, опциональный LLM rerank только среди найденных узлов, `PageIndexHit` с `document_id/node_id/locator/quote` | Дерево простое (regex-заголовки или блоки по 1200 символов), нет OCR/таблиц/TOC/PDF-layout, нет персистентного индекса, нет интеграции в drafting/verification как основной retrieval |
| SGR (зачаток) | `backend/app/civil/sgr.py`, `backend/app/agents/pipeline.py`: фиксированный порядок шагов `research -> verify_materials -> synthesize -> generate -> review (+harness)`, allowlist инструментов, проверка последовательности | Это контракт порядка стадий в коде, а не schema-guided tool-use модели с машинно-проверяемым JSON-шагом, `gaps/needs_review` и цитатным `<answer>` |
| Draft | `backend/app/agents/draft_agent.py`: разделы по одному, якоря, RULES_BUILT_SECTIONS, traceable-контекст в промпте, `NEEDS_REVIEW`/`gaps` | Модель пишет текст раздела; формальные гарантии даёт постобработка и verification, не сам ответ модели |
| Verification | `backend/app/verification/engine.py` и модули `verification/*`: детерминированные проверки чисел, норм, персон, ролей, резолютивной части, лимитов, пробелов, guardrails; статус `PASS/REVIEW_REQUIRED/BLOCKED` | Verification не доверяет модели. Любой новый retrieval/SGR не может ослаблять или заменять эти проверки |
| FAV/trace | `backend/app/fav/schema.py`: `FactMention` с `TextSpan/quote/source_id/text_version_id`, `EventLink` со статусом и `affects_output` только для `LINK_CONFIRMED` | Система уже мыслит проверяемыми упоминаниями; PageIndex должен выдавать совместимые доказательные якоря, а не свободный пересказ |

## 1. Где PageIndex заменяет/дополняет поиск

### 1.1. Решение: дополнять, а в целевых сценариях постепенно замещать чанк-RAG

PageIndex **не** заменяет весь RAG одной операцией. Он замещает/дополняет поиск там, где важна структура документа и точный адрес фрагмента.

| Сценарий | Текущий механизм | Роль PageIndex | Итог |
|---|---|---|---|
| Поиск по НПА/редакциям | Qdrant dense+BM25+RRF, `SearchFilters.effective_on`, `law_context` | Дополнение: дерево статьи/части/пункта даёт точный узел нормы и соседний контекст | **Гибрид**. Нормы остаются в `legal_laws`, но узел PageIndex становится единицей цитирования |
| Поиск по материалам дела до 30–50 страниц | chunk RAG + evidence pack | Дополнение/замена первичного retrieval | **PageIndex-first** для section retrieval, chunk RAG как fallback |
| Дела 300+ страниц, много приложений | chunk RAG теряет оглавление/границы разделов; секционный BM25 работает по spans | Основной навигатор: дерево «документ → раздел → подраздел → таблица/абзац» | **Замена первичного retrieval** на PageIndex, chunk RAG остаётся для семантического fallback и обратной совместимости |
| Таблицы, расчёты, спецификации, графики платежей | текстовые чанки/regex по предложениям; таблицы часто рвутся | Отдельные узлы `table`, `row-group`, `calculation` с provenance и нормализованным представлением | **Новый capability**. Без PageIndex таблицы ненадёжны |
| Точечная цитата для проверки/карточки источника | `EvidenceItem.citation`, chunk payload `page/character_start/end` | Узел дерева с `locator`, `page`, `bbox?`, `quote`, `node_path` | **Замена формата цитирования** на узловой anchor, с обратной совместимостью |
| Фактическая полнота по делу (fact recall) | EvidencePack categories, trace facts/spans | Навигация по обязательным разделам дела: иск, договор, платёжки, акт, претензия, возражения | **Дополнение**: PageIndex даёт покрытие разделов, FAV/trace — проверяемые факты |

### 1.2. Модель дерева

Расширить `app/pageindex/models.py` с сохранением простого API для текущих тестов:

```text
CasePageIndex
  DocumentNode (source_id/document_id, filename, doc_type, sha256, text_version_id)
    SectionNode (title, level, locator, page_start/end)
      ParagraphNode (locator, char_range, quote)
      TableNode (locator, page, caption, nrows/ncols)
        RowNode / CellGroupNode (normalized text, numeric cells)
      FigureNode (locator, caption, ocr_text?)  # только если реально извлечено
```

Обязательные поля узла:

- `node_id` — стабильный хэш (`document_id + locator + title + text_version`);
- `document_id/source_id`, `text_version_id`;
- `node_path` — путь от корня, например `Иск > Требования > Таблица 1`;
- `locator` — человекочитаемый адрес (`page:12`, `line:84`, `table:2/row:5`);
- `page_start/page_end`, `char_start/char_end` при наличии;
- `quote` — дословная выдержка, не генерируемая моделью;
- `kind` — `section|paragraph|table|row_group|law_article`;
- `metadata` — `doc_type`, `category`, `effective_from/to` для норм, `confidence` OCR.

### 1.3. Где именно встраивать

1. **Ingestion / indexing**: после извлечения текста документа строить `PageIndex` и сохранять артефакт рядом с trace/manifest (`data/pageindex/<case_id>/<document_id>.json` или таблица `page_index_nodes`). На 8 GB не держать все деревья всех дел в памяти процесса без необходимости.
2. **`backend/app/civil/pageindex.py`**: оставить как совместимую обёртку, но переключить с «строим дерево на лету из `pack.documents`» на «читаем готовый case index; при отсутствии — строим fallback».
3. **`backend/app/services/section_retrieval.py`**: добавить PageIndex-кандидатов как источник секционного контекста. Для разделов `descriptive/established/motivating` сначала искать узлы по `node_path/title/kind`, затем подтверждать BM25/dense по дочерним узлам.
4. **`backend/app/agents/pipeline.py`**: стадия `research` уже вызывает `pageindex.search`; расширить результат до `pageindex_hits + nav_steps + coverage`.
5. **`backend/app/rag/retrieval.py`**: не удалять. Использовать как fallback, когда PageIndex не дал достаточного покрытия или для глобального поиска по корпусу норм/дел.
6. **Verification/UI**: citation карточка должна показывать `node_path + locator + quote`, а не только имя файла.

### 1.4. Поведение на 300+ страницах и таблицах

- **Дерево вместо плоского списка чанков.** Модель/правило сначала выбирает разделы, потом читает узлы внутри них. Это ограничивает контекст.
- **Таблицы — first-class nodes.** Docling/TableFormer извлекает таблицу; мы сохраняем исходную структуру и нормализованный текст (`колонка: значение`). Числа из таблицы попадают в evidence/trace с `locator` на таблицу/строку.
- **Соседний контекст.** Для найденного узла возвращать `parent_path`, предыдущий/следующий sibling, но не весь документ.
- **Ограничение бюджета.** На раздел не более N узлов и M символов; при переполнении предпочтение узлам с суммами/датами/нормами и узлам, совпавшим по разделу шаблона.

## 2. Как SGR-схема ложится на `<answer>` и `needs_review/gaps`

### 2.1. Два уровня SGR

Нужны два уровня, иначе «SGR» останется только названием шага в pipeline.

| Уровень | Где | Что контролирует | Статус в интеграции |
|---|---|---|---|
| Pipeline-SGR | `backend/app/civil/sgr.py`, `agents/pipeline.py` | Порядок стадий, allowlist инструментов, наличие источника, лимит шагов | Уже есть; расширить контрактами выходов и метриками |
| Answer-SGR | новый исследовательский/экстракционный агент, не draft-сборщик целого акта | Машинно-проверяемый JSON внутри `<answer>`: вывод, цитаты, пробелы, статус проверки | Вводить как PoC для research/extraction; в draft — только как внутренний structured-output для отдельных подзадач |

### 2.2. Карта на `<answer>`

Для research/extraction подзадач (поиск факта, проверка нормы, сбор evidence pack, вопрос по делу) модель отвечает в `<answer>` JSON-схемой:

```json
{
  "answer": "краткий проверяемый вывод",
  "citations": [
    {
      "document_id": "isk.pdf",
      "node_id": "a1b2c3",
      "locator": "page:3/paragraph:2",
      "quote": "дословная цитата",
      "text_version_id": "tv-1"
    }
  ],
  "facts": [
    {
      "fact_type": "payment",
      "value": "150000 руб.",
      "citation_indexes": [0]
    }
  ],
  "norms": [
    {
      "code": "ГК РФ",
      "article": "309",
      "citation_indexes": [0]
    }
  ],
  "needs_review": true,
  "gaps": [
    {
      "kind": "missing_source",
      "text": "Нет подтверждения даты оплаты",
      "blocking": true
    }
  ],
  "status": "REVIEW_REQUIRED"
}
```

Правила маппинга:

| Поле `<answer>` | Куда попадает в CourtDraft | Правило |
|---|---|---|
| `answer` | промежуточный вывод research/синтеза, не финальный текст акта | Не вставлять в проект акта без прохода через drafting/verification |
| `citations[]` | `EvidenceItem`/trace span anchors, UI «источник» | `quote` обязана быть дословной; `document_id/node_id/locator` должны существовать |
| `facts[]` | кандидаты в `FactMention`/trace facts | Только кандидаты. Подтверждение — через FAV/EIR/review/verification |
| `norms[]` | проверка норм, `law_context`, `LAW_NOT_FOUND` сигнал | Норма подтверждается registry/материалами, не доверием к модели |
| `needs_review` | `SectionDraft.needs_review` или отчёт шага | `true`, если нет источника, конфликт, неполный охват, низкая уверенность OCR |
| `gaps[]` | `VerificationReport`/gap questionnaire | `kind`, `text`, `blocking`, `source_hint`; blocking gaps могут давать `BLOCKED` через существующий gap flow |
| `status` | диагностический статус шага | Не заменяет `VerificationReport.status`; финальный статус считает verification engine |

### 2.3. Карта на существующие шаги pipeline

Расширить `backend/app/civil/sgr.py`:

| Шаг | Разрешённые инструменты | Выход | Проверка SGR |
|---|---|---|---|
| `research` | `pageindex.search`, `graphrag.from_pack`, `rag.retrieve` (fallback) | `hits`, `nav_steps`, `coverage`, `citations` | Есть хотя бы один источник или явный gap |
| `verify_materials` | `verification.precheck_materials` (новый лёгкий precheck) | `material_gaps`, `conflicts`, `unsupported_candidates` | Нельзя подтверждать факт без span/node |
| `synthesize` | `draft.build_prompt_context` | структурированный контекст по разделу | Числа/даты/нормы имеют provenance refs |
| `generate` | `agents.generate_draft` | `DraftResult` | Ответ модели не считается проверенным |
| `review` | `verification.verify_draft` | `VerificationReport` | Финальный статус только отсюда |
| `harness_capabilities` | `harness.run_capabilities` | доп. отчёты | Не может ослабить BLOCKED/CRITICAL |

### 2.4. Как SGR использует инструменты

SGR в CourtDraft — это **не** свободный ReAct агента. Модель может выбирать только из allowlist инструментов текущего шага, а оркестратор валидирует:

1. JSON-схему шага до выполнения инструмента;
2. что инструмент разрешён контрактом;
3. что `citation.node_id/quote` существуют в индексе/trace;
4. что шаг уложился в лимит (`MAX_STEPS`, budget tokens/time);
5. что финальный `<answer>` валиден по схеме.

Нарушение схемы — не «попробуй ещё раз бесконечно», а `needs_review` + диагностическая запись + fallback на детерминированный путь.

### 2.5. Где `<answer>` уместен, а где нет

- **Уместен**: research, извлечение фактов, поиск нормы, проверка наличия доказательства, объяснение gap.
- **Не уместен как финальный формат**: полный текст судебного акта. Draft agent уже пишет секции по шаблону; насильная упаковка всего акта в один `<answer>` ухудшит качество на 4B/7B и сломает существующий UX.
- **Компромисс**: внутренние подзадачи draft могут возвращать structured JSON, но пользовательский результат остаётся проектом акта + verification report.

## 3. Локальный контур: Docling/RapidOCR/TableFormer, Qwen/DR Tulu, без облака; 8 GB/3050

### 3.1. Принцип развёртывания

Никаких облачных API. Все модели и OCR запускаются локально. Тяжёлые компоненты включаются флагами `.env`, по умолчанию безопасно деградируют.

| Компонент | Роль | 8 GB, CPU-only, dev | RTX 3050, runtime | Деградация |
|---|---|---|---|---|
| Docling | Парсинг PDF/DOCX, layout, таблицы, экспорт структуры | Только на малых файлах/PoC, batch=1, без тяжёлых опций | Основной ingestion parser | fallback на текущий extractor + пометка `needs_review` |
| RapidOCR | OCR для сканов/встроенных изображений | CPU, страница за страницей, лимит DPI/страниц | CPU или GPU, если пакет поддерживает локально; по умолчанию CPU | документ помечается как `ocr_degraded`, цитаты из скана не считаются подтверждёнными без проверки |
| TableFormer | Структура таблиц | Выключен по умолчанию; включать точечно в PoC | Включён для таблиц, batch=1 | таблица сохраняется как plain text + warning |
| Qwen3.5 4B / текущий локальный LLM | draft/research подзадачи, rerank кандидатов PageIndex | mock или маленькая модель, короткий контекст | основной локальный runtime через Ollama/локальный provider | детерминированный lexical PageIndex + rules |
| DR Tulu 2 | исследовательский агент: поиск, цитаты, `<answer>` | только offline eval/conversion, не runtime по умолчанию | опциональный research-sidecar, не заменяет draft/verification | остаётся текущий pipeline |
| Embeddings | dense retrieval/fallback | mock/hash или малый локальный embedding | локальный embedding provider | BM25-only |

### 3.2. Предлагаемые флаги конфигурации

Только через config/env, без `if mock` в агентах:

```env
PAGEINDEX_ENABLED=false
PAGEINDEX_PERSIST_DIR=data/pageindex
PAGEINDEX_TABLES_ENABLED=false
PAGEINDEX_OCR_PROVIDER=none        # none|rapidocr
PAGEINDEX_LAYOUT_PROVIDER=none     # none|docling
PAGEINDEX_MAX_PAGES_CPU=40
PAGEINDEX_MAX_PAGES_GPU=400

SGR_ENABLED=false
SGR_MODE=contract                  # contract|answer_json
SGR_MAX_STEPS=6
SGR_STRICT_JSON=true

RESEARCH_PROVIDER=default          # default|drtulu
RESEARCH_RUNTIME=disabled          # disabled|local_vllm|local_ollama_gguf
```

### 3.3. Ограничения 8 GB / RTX 3050

- **8 GB CPU-only**: Docling+OCR+TableFormer нельзя запускать как «по умолчанию на всё дело». Нужен ingestion queue, лимит страниц, batch=1, очистка кэша, отдельный процесс/скрипт. Разработка и тесты — mock/fixture PageIndex JSON.
- **RTX 3050 8 GB**: одна тяжёлая модель одновременно. Нельзя держать LLM + embedding + OCR GPU + reranker в одном процессе без очереди. Политика: OCR/таблицы — предобработка, затем LLM; не параллелить generation и тяжёлый OCR.
- **DR Tulu 2**: не ставить в основной runtime до отдельного eval. На 3050 возможен только квантованный GGUF/узкий vLLM сценарий; по умолчанию выключен. Роль — research-sidecar, не writer.
- **Контекст**: даже при большом context window модели передавать только узлы PageIndex/section trace, не весь документ 300+ страниц.

### 3.4. Поток данных

```text
Документ
  -> Docling/RapidOCR/TableFormer (локально, по флагам)
  -> нормализованный текст + layout + table nodes
  -> PageIndex tree (персистентный)
  -> trace/FAV anchors (span/node/quote)
  -> section retrieval / research SGR
  -> draft agent (существующий)
  -> verification engine (существующий, обязательный)
  -> gaps/needs_review/status
  -> UI карточка источника
```

## 4. Поэтапный PoC на 2–3 делах, метрики (citation precision, fact recall, steps)

### 4.1. Корпус PoC

2–3 обезличенных дела, не в train/gold для tuning промптов:

| Дело | Почему выбрано | Что проверяет |
|---|---|---|
| A. Простое гражданское, 10–30 страниц | Базовая регрессия | Не хуже текущего RAG по citation precision и времени |
| B. 300+ страниц, много приложений | Структурная навигация | PageIndex tree, покрытие разделов, ограничение контекста |
| C. Дело с таблицей расчёта/графиком платежей/спецификацией | Таблицы и числа | Извлечение таблицы, trace чисел, отсутствие выдуманных сумм |

Если реальных обезличенных дел нет, использовать синтетические/демо с явной пометкой `is_synthetic`, но метрики по ним считать только пилотными.

### 4.2. Этапы

| Этап | Цель | Изменения | Критерий выхода |
|---|---|---|---|
| P0. Baseline | Зафиксировать текущее поведение | Не менять код; прогнать текущий pipeline на 2–3 делах | Есть baseline: citation precision, fact recall, unsupported_claim_rate, steps, latency |
| P1. PageIndex offline | Построить дерево документов | Docling/RapidOCR/TableFormer на ingestion; сохранить PageIndex JSON; lexical search | Дерево покрывает >95% страниц с текстом; таблицы имеют node/locator |
| P2. PageIndex retrieval | Подключить в research/section retrieval | `civil/pageindex` читает персистентный индекс; section retrieval получает node hits | Citation precision не падает; fact recall растёт на деле B/C |
| P3. SGR contract+answer JSON | Валидировать шаги и `<answer>` | Расширить `civil/sgr.py`, добавить schema validation, gaps mapping | 0 невалидных финальных ответов; все citations резолвятся в node/span |
| P4. Verification/UI | Показать provenance и gaps | Карточка источника с `node_path/locator/quote`; gap questionnaire | Судья видит, откуда взят факт; blocking gaps не теряются |
| P5. DR Tulu research spike | Проверить research-sidecar | Только eval harness, без production switch | Решение: не использовать / использовать как research-only / нужен адаптер |

### 4.3. Метрики

| Метрика | Определение | Как считать | Цель PoC |
|---|---|---:|---|
| Citation precision | Доля цитат, которые реально найдены в указанном узле/документе и поддерживают утверждение | ручная проверка + автоматическая проверка `quote in node.text` | >= 0.95 |
| Citation recall | Доля ключевых проверяемых утверждений, имеющих валидную цитату | gold-вопросы/факты по делу | >= 0.85 на A/B, >= 0.75 на C |
| Fact recall | Доля ключевых фактов дела, найденных системой | сравнение с gold fact list/FAV mentions | +10 п.п. к baseline на деле B |
| Unsupported claim rate | Доля утверждений без подтверждённого источника | verification + ручной аудит | не хуже baseline; цель < 0.05 для research `<answer>` |
| Table number accuracy | Доля чисел из таблиц, извлечённых с верным locator и значением | ручная сверка таблиц дела C | >= 0.95 |
| Steps | Число SGR-шагов/вызовов инструментов до ответа | лог SGR | <= 6 на задачу; среднее ниже baseline при том же качестве |
| Coverage | Доля обязательных разделов дела, просмотренных/проиндексированных | PageIndex nav log | >= 0.90 для B |
| Latency | Время индексации и ответа | таймеры по этапам | индексация 300+ стр. приемлема как offline batch; ответ — без регрессии UX > 2x |
| Review burden | Сколько gaps/needs_review осталось человеку | отчёт verification/gaps | gaps конкретные, не шумные |

### 4.4. Процедура оценки

1. Зафиксировать 15–30 контрольных вопросов/фактов на дело: сумма, дата, сторона, норма, пункт договора, строка таблицы.
2. Прогнать baseline и PoC на одинаковых делах и одинаковых вопросах.
3. Считать автоматические метрики (`quote exists`, `node exists`, `norm exists`, `amount traceable`).
4. Провести ручную проверку citation precision/fact recall на выборке 100% критических сумм/дат/норм и 20% остальных фактов.
5. Сохранить артефакты: `pageindex.json`, `sgr_steps.jsonl`, `verification_report.json`, `eval.csv`.

## 5. Риски: лицензии, OCR, стоимость индексации, галлюцинации, ПДн

| Риск | Проявление | Митигация | Статус |
|---|---|---|---|
| Лицензии зависимостей | Docling/RapidOCR/TableFormer/модели могут иметь разные лицензии и ограничения | Перед добавлением в `pyproject.toml` проверить лицензии, NOTICE, ограничения моделей; зафиксировать в docs/legal; не копировать чужие веса в репозиторий | Блокер перед внедрением |
| OCR ошибки | Неверно распознанные суммы/даты/ФИО становятся «фактом» | OCR confidence, `needs_review`, запрет автоподтверждения критических чисел без trace; ручная проверка для сканов; хранить исходный bbox/page image ref локально | Высокий |
| Стоимость индексации | 300+ страниц, таблицы и OCR могут занять минуты и память | Offline batch, очередь, лимиты страниц, кэш по sha256, инкрементальная переиндексация только изменённых документов | Высокий на 8 GB |
| Галлюцинации модели | Модель invents факт/норму/цитату | SGR strict JSON, цитата только из существующего node/span, deterministic verification остаётся финальным гейтом, `<answer>` не пишет в акт напрямую | Средний при строгом гейте |
| ПДн и секретность | Документы дел содержат персональные данные; логи/индексы могут утечь | LOCAL ONLY, без облака; индексы и логи без полного текста там, где достаточно id; шифрование/права доступа на каталог данных; PII masking в демо; не писать документы в git | Критический |
| Дрейф структуры | PageIndex узлы не совпадают после переOCR/новой версии парсера | `text_version_id`, `node_id` от нормализованного locator+контента, миграция индекса, хранение версии парсера | Средний |
| Ложная уверенность | Красивое дерево/JSON выглядит «умнее», чем есть | UI показывает confidence, OCR warning, gaps, verification status; никогда не скрывать `REVIEW_REQUIRED/BLOCKED` | Средний |
| Производительность 3050 | Конкуренция LLM/OCR/embeddings за VRAM/RAM | последовательные очереди, один тяжёлый этап за раз, precompute индексов | Высокий |

## 6. Что не делать: cloud API, замена verification, обещание production

- **Не использовать cloud API** для OCR, LLM, embeddings, rerank, хранения документов или поиска. Проект LOCAL ONLY.
- **Не заменять verification engine** моделью, SGR-агентом или «умным» PageIndex. `backend/app/verification/*` остаётся обязательным финальным гейтом.
- **Не обещать production** после PoC. Нужны замеры на реальных обезличенных делах, лицензионная проверка, нагрузочные тесты, security review и UX-проверка судьёй.
- **Не автоподтверждать FAV links/facts** из PageIndex/SGR. `FactMention` можно предлагать как кандидата; `EventLink` получает `affects_output=true` только через подтверждённый статус.
- **Не отдавать модели весь документ** на 300+ страниц. Только узлы PageIndex/trace spans.
- **Не писать числа/даты/нормы в акт без provenance**. Любая неподтверждённая величина идёт в `needs_review/gaps`.
- **Не встраивать DR Tulu в основной draft path** до успешного eval на русских судебных делах. Даже успешный eval не отменяет deterministic verification.

## Вердикт

**Условно GO для PoC, NO-GO для немедленного production-внедрения.**

PageIndex + SGR имеют смысл для CourtDraft как локальное усиление retrieval и управляемости: PageIndex решает проблему структуры длинных дел и таблиц, SGR делает шаги и пробелы машинно-проверяемыми. Но внедрение должно быть поэтапным: сначала персистентный PageIndex и citation anchors, затем SGR schema validation/gaps, затем ограниченный research-spike по DR Tulu. Deterministic verification, LOCAL ONLY и принцип «ИИ готовит проект, человек решает» остаются неизменными.
