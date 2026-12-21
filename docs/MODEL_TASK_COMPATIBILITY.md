# MODEL_TASK_COMPATIBILITY

Дата инвентаризации: 2026-12-05 (по рабочему дереву `D:\courtdraft-ai-t1079`).
Основание: ТЗ `writing-block (18).md`, раздел 5.1-5.3.

Ограничение: анализ только по артефактам репозитория. Содержимое дел/JSONL не цитируется; для датасетов проверена только структура, ключи, счётчики и роли сообщений.

## 1. Инвентаризация адаптеров / обучающих артефактов

| Артефакт | Базовая модель | Revision | Формат обучения | Целевая задача (как заявлено/следует из данных) | Формат target/ответа | Датасет / источник | Факт. область применения |
|---|---|---|---|---|---|---|---|
| `artifacts/v6/adapter/adapter/*` (единственный найденный весовой адаптер) | `allenai/DR-Tulu2-4B` (`adapter_config.json`) | `null` (`adapter_config.json`) | PEFT LoRA, `CAUSAL_LM`, r=16, alpha=32, dropout=0.05, target modules: `q_proj,k_proj,v_proj,o_proj,gate_proj,up_proj,down_proj,in_proj_qkvz,in_proj_ba,out_proj` | Не заявлена явно в README адаптера (README — шаблонный Model Card). По train/eval артефактам: tool-use агент для юридических вопросов по делу (поиск/чтение документов, извлечение фактов/сумм/сторон/норм, link, draft-задачи) | Многоходовой chat-трейс с tool calls (`search`, `webterminal`) и финальным `<answer>{...json...}</answer>`; assistant-сообщения содержат `tool_calls` и `reasoning_content` (структура train row) | Судя по конфигам/логам: lineage v5 `dataset_final` (тот же base/model config/size family), обучен пайплайном `train_qlora.py` + Kaggle `scripts/kaggle/train_expanded/entry.py`. Точный train-датасет именно этого веса в артефакте не записан | Подтверждён только offline-eval DR Tulu harness (`artifacts/v6/eval_v6`, `artifacts/eval_bundle/eval/*`). В продукт CourtDraft не подключён |
| `artifacts/v5/dataset_final/*` | `allenai/DR-Tulu2-4B` (`qlora_config.json`, `train_qlora.py` default) | не указан | SFT LoRA на chat messages + tools; `train_qlora.py` обучает только assistant-turns (tool-call и финальные assistant ответы) | Смешанные задачи: `fact`, `amount`, `parties`, `norm`, `negative`, `draft`, `link` (по `task` в JSONL) | Финальный ответ в `<answer>...json...</answer>` (следует из eval parser/generator contract); промежуточные шаги — tool calls `search`/`webterminal` | `train.jsonl` 321, `val.jsonl` 26, `eval.jsonl` 34. В train: fact=159, amount=71, parties=36, negative=26, norm=14, draft=11, link=4. ID prefixes: lora/gold/docx | Обучающий датасет/конфиг. Не модель и не продуктовый адаптер |
| `artifacts/v5/dataset_repaired/*` | `allenai/DR-Tulu2-4B` (наследует конфиг lineage v5) | не указан | Тот же формат, что v5 | Те же типы задач (структура аналогична v5) | Тот же | Ремонтированный датасет (см. `stats.json`: repairs placeholder_search_removed, echo_answers_replaced_with_quote; fact_rewritten/fact_unchanged/link_rewritten) | Промежуточный датасетный артефакт |
| `artifacts/v5/*` (без весов адаптера) | `allenai/DR-Tulu2-4B` | не указан | QLoRA pilot lineage | Tool-use extraction/link/draft-facts (по датасету) | `<answer>{json}</answer>` + tool trace | dataset/dataset_final/dataset_repaired | История обучения v5; веса адаптера в `artifacts/v5` не найдены |
| `artifacts/v6/*` | `allenai/DR-Tulu2-4B` | не указан | QLoRA/LoRA eval lineage (веса в `adapter/`) | То же семейство задач, что eval bundle | То же | eval_v6/eval_lora используют DR Tulu eval bundle | Единственный найденный адаптерный вес |
| `artifacts/v7/*` | не найдено в артефакте (веса/adapter_config отсутствуют) | не найдено | не найдено | Предположительно тот же DR Tulu eval lineage (по имени eval_lora) | не найдено | Есть `eval_lora/results.json|md|log`, `train/` пустой по файлам весов в листинге | Только eval-результат; состав модели/адаптера не подтверждён |

### Что подтверждено по адаптеру v6

- `artifacts/v6/adapter/adapter/adapter_config.json`: `base_model_name_or_path=allenai/DR-Tulu2-4B`, `peft_type=LORA`, `r=16`, `lora_alpha=32`, `lora_dropout=0.05`, `task_type=CAUSAL_LM`, `bias=none`, `revision=null`.
- `artifacts/v6/adapter/adapter/README.md`: шаблонный PEFT model card, без описания доменной задачи/датасета/метрик.
- `artifacts/v6/adapter/adapter/adapter_model.safetensors`: есть (95 198 680 bytes).
- `artifacts/eval_bundle/adapter/*` содержит тот же набор файлов адаптера (`adapter_config.json`, `adapter_model.safetensors`, `chat_template.jinja`, README) — выглядит как пакет для eval.

## 2. Формат обучения (факт по коду/датасету)

Источник: `scripts/kaggle/train_expanded/entry.py`, `artifacts/v5/dataset_final/train_qlora.py`, структура `artifacts/v5/dataset_final/*.jsonl`.

- `entry.py` (Kaggle): устанавливает `bitsandbytes>=0.46.1`, ищет `train_qlora.py` в `/kaggle/input`, запускает обучение с `--train train.jsonl --val val.jsonl --output /kaggle/working/adapter --seq-len 2048`; если есть `qlora_config.json`, передаёт его.
- `train_qlora.py`: загружает `allenai/DR-Tulu2-4B` (4-bit NF4, double quant, bf16 compute), замораживает vision/MTP параметры, учит LoRA на assistant-turns. Данные — JSONL с `messages` и `tools`.
- Формат примера (по первой строке train, только структура): top-level keys `id, case_id, task, tools, messages, meta, split, expected`; `tools_count=2`; tool names начинаются с `search` (в коде eval также поддержан `webterminal`).
- Роли/трейс: `system -> user -> assistant(tool_calls) -> tool -> assistant(tool_calls) -> tool -> assistant(final content)`. Assistant tool-call сообщения имеют `reasoning_content`, `tool_calls`, `content` (часто пустой на tool-call шагах); финальный assistant содержит текстовый `content`.
- `train_qlora.py` строит labels по assistant-turns; строки длиннее `max_length` пропускаются; примеры без trainable labels пропускаются.
- Датасет финальный (`stats.json`): train=321, val=26; task mix в train: other_unchanged=171, fact_unchanged=97, fact_rewritten=75, link_rewritten=4. Подтипы fact по reason: amount=43, date=13, inn=9, fio=3, contract=2, vehicle=1, other theme buckets small; `leak_count=0`, `all_checks_pass=true`.

## 3. Формат eval (факт по коду/результатам)

Источник: `artifacts/eval_bundle/eval/kaggle_eval.py`, `eval_drtulu.py`, `real_generator.py`, `metrics.py` (через compiled/исходники в bundle), `artifacts/v6/eval_v6/results.*`, `artifacts/v7/eval_lora/results.*`.

- Eval harness запускает DR Tulu генератор с инструментами `search` и `webterminal` по локальным документам кейса (`pilot/cases/<case_id>.json`).
- Ответ парсится как `<answer>{json}</answer>` (см. `real_generator.py`, `eval_drtulu.py`).
- Метрики (из `results.md`): `fact_recall`, `draft_coverage`, `link_accuracy`, `citation_precision`, `hallucination_count`, `tool_call_valid`, `refusal_on_negative`, `avg_steps`.
- Задачи в eval bundle (`pilot_drtulu/eval.jsonl`, 41 ряд: 32 non-draft + 9 draft): fact=12, negative=6, parties=4, norm=4, link=3, amount=3, draft=9.
- `draft_coverage` в eval — покрытие ключевых фактов в ответе/цитатах/facts items, а не генерация полного судебного акта.
- Оценивались arms `drtulu_base`/`drtulu_lora` (Kaggle eval script). В сохранённых результатах показан arm `drtulu_lora`.

### Наблюдаемые результаты (не интерпретировать как продуктовую готовность)

| Артефакт | N | Fact Recall | Draft Coverage | Link Accuracy | Citation Precision | Hallucination avg | Tool Call Valid | Refusal on Negative | Avg Steps |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `artifacts/v5/eval_lora/results.md` | 34 | 48.1% | 0.0% | 66.7% | 76.2% | 0.706 | 100.0% | 100.0% | 3.206 |
| `artifacts/v6/eval_v6/results.md` | 34 | 48.1% | 0.0% | 66.7% | 76.2% | 0.706 | 100.0% | 100.0% | 3.206 |
| `artifacts/v7/eval_lora/results.md` | 34 | 51.9% | 0.0% | 66.7% | 88.2% | 0.471 | 100.0% | 0.0% | 3.000 |

Примечание: v5 и v6 результаты идентичны по сводке; v7 отличается (в т.ч. refusal_on_negative упал до 0.0 при росте fact recall/citation precision). Причина различий по артефактам не подтверждена (в v7 нет adapter_config/весов).

## 4. Реальное использование в продукте (код)

Источник: `backend/app/config.py`, `backend/app/services/draft_service.py`, `backend/app/agents/draft_agent.py`, `.env.example`, `backend/app/llm/*`.

- Провайдеры LLM в коде: `mock`, `ollama`, `openai` (`config.py`, `.env.example`, `llm/factory.py`). Переключение только через `.env`/настройки.
- По умолчанию: `LLM_PROVIDER=mock`, `EMBEDDING_PROVIDER=mock`, `OLLAMA_ENABLED=false`, `OLLAMA_MODEL=qwen2.5:1.5b` (`config.py`, `.env.example`).
- `DraftService.generate()` строит EvidencePack, применяет law context, затем генерирует draft через `generate_draft()`/pipeline; модель выбирается через `build_llm_provider(cfg)` и routing (`resolve_route(TaskKind.SECTION_DRAFT, cfg)`), передаётся как имя модели Ollama/OpenAI.
- `draft_agent.generate_draft()` использует системный промпт судебного письмоводителя, генерирует секции судебного решения/документа (`intro/established/motivating/operative` и др.) по EvidencePack; есть rules-only секции и postprocessing/mark-unsourced checks. Это не tool-call агент `search/webterminal`.
- В `backend/app` нет ссылок на `DR-Tulu`, `drtulu`, `adapter_model.safetensors`, LoRA adapter path, PEFT загрузку адаптера. Единственная "adapter"-сущность в коде — `app.harnesses.adapters.ollama.OllamaModelAdapter` (HTTP-адаптер к Ollama `/api/chat`), не PEFT LoRA.
- Harness adapter (`app/harnesses/adapters/ollama.py`) работает с `model_tag` Ollama и проверяет наличие модели через Ollama API; про LoRA/файлы адаптера не знает.

## 5. Матрица «компонент × проверяемая задача» (по §5.2 ТЗ)

Статус значения:
- **подтверждено** — есть прямое подтверждение артефактом (конфиг/код/результат eval).
- **не подтверждено** — артефакта недостаточно.
- **предположение** — логический вывод, но не факт.

| Компонент | Проверяемая задача (§5.2) | Статус | Фактическое подтверждение / ограничение |
|---|---|---|---|
| Existing Fact LoRA (`artifacts/v6/adapter`, lineage v5/v7 eval) | Fact Extraction | Частично подтверждено (узко) | Eval содержит fact/amount/parties/norm/negative задачи и считает `fact_recall/citation_precision/hallucination/tool_call_valid/refusal`. Но это tool-use QA/extraction по case docs с `<answer>{json}</answer>`, не продуктовый extractor EvidencePack. |
| Existing Draft LoRA (тот же адаптер) | DRAFT_OPERATIVE | Не подтверждено | В train есть task `draft` (11/321) и в eval draft=9/41, но метрика — `draft_coverage` (покрытие ключевых фактов), не качество резолютивной части судебного решения. Продуктовый operative строится rules-based (`draft_agent._build_operative_section`). |
| Base Model (`allenai/DR-Tulu2-4B`) | DRAFT_SECTION | Не подтверждено | Base model заявлена как база адаптера; отдельного eval на продуктовых секциях (`established/motivating/...`) не найдено. В продукте base по умолчанию не DR-Tulu, а `qwen2.5:1.5b`/настройка Ollama. |
| Base Model (`allenai/DR-Tulu2-4B`) | DRAFT_FULL | Не подтверждено | Нет eval полного судебного акта. Продуктовый full draft — многошаговая секционная генерация в CourtDraft, отличная от eval harness. |
| Future Draft LoRA | Целевая задача/метрики | Предположение (требует определения) | В артефактах нет отдельного draft LoRA. Для будущего LoRA нужно сначала зафиксировать target (operative/section/full), формат, метрики и продуктовый контракт. |

## 6. Что подтверждено экспериментом, а что только предположение

### Подтверждено экспериментом/артефактами

- Существует PEFT LoRA адаптер для `allenai/DR-Tulu2-4B` (`artifacts/v6/adapter/adapter/adapter_config.json`, weights present).
- Обучающий lineage v5 использует DR Tulu chat+tools JSONL и обучает assistant-turns (`train_qlora.py`).
- Eval bundle/harness оценивает tool-use агента с `search`/`webterminal` и JSON `<answer>` на задачах fact/negative/parties/norm/link/amount/draft (`eval_drtulu.py`, `real_generator.py`, eval JSONL structure).
- Сохранённые eval сводки показывают ненулевой fact recall/link/citation/tool validity, но `draft_coverage=0.0%` для v5/v6/v7 сводок.
- Продукт CourtDraft по коду использует Ollama/OpenAI/mock providers и секционный draft pipeline; PEFT адаптер не подключён.

### Только предположение / не подтверждено

- Что v6 adapter обучен именно на `artifacts/v5/dataset_final` — вероятно по lineage, но прямой manifest/metadata в adapter отсутствует.
- Что v7 eval относится к тому же адаптеру/датасету — не подтверждено (нет adapter config/weights).
- Что текущий адаптер пригоден для резолютивной части (`DRAFT_OPERATIVE`) или секционного/полного черновика решения CourtDraft — не подтверждено.
- Что метрика `draft_coverage` эквивалентна качеству юридического черновика — неверно по определению метрики; она проверяет покрытие ключевых фактов.

## 7. Расхождения между обучением, eval и продуктом

| Область | Обучение (адаптер/датасет) | Eval | Продукт CourtDraft | Риск |
|---|---|---|---|---|
| Runtime модели | PEFT LoRA поверх HF модели `allenai/DR-Tulu2-4B` (4-bit load в скриптах) | Тот же HF+PEFT runtime (`real_generator.py`) | Ollama/OpenAI/mock через `build_llm_provider`; модель по имени (`OLLAMA_MODEL` и routes), без PEFT | Адаптер нельзя "просто включить" текущим продуктовым путём |
| Формат взаимодействия | Многоходовой tool-use trace (`search`, `webterminal`), assistant tool_calls + final answer | Агентный loop с теми же tools | Один запрос на секцию/задачу в промптном формате EvidencePack, без tool loop | Обученный навык tool-use не равен навыку секционной генерации |
| Целевая единица | Короткий/структурированный ответ на вопрос по делу (JSON answer) | Оценка answer JSON + citations/refusal/tool calls | Генерация проекта судебного акта по секциям с правилами, цитированием, verification | Несовпадение target output |
| "Draft" | В train есть task `draft` (11/321) — формат не раскрыт в README, но в том же tool-answer контуре | `draft_coverage` = покрытие key facts, 2 кейса draft в eval | Продуктовый draft = судебный акт/документ; operative rules-based | Термин "draft" перегружен; ложная интерпретация готовности |
| Доказательства/цитаты | Цитаты/quotes внутри answer JSON (по eval metrics) | Citation precision/hallucination по quote/doc_id | EvidencePack + span/trace/law context + verify rules; источник привязки иной | Метрики eval не покрывают продуктовую доказательную дисциплину |
| Модель по умолчанию | DR-Tulu2-4B + LoRA | DR-Tulu2-4B base/lora | `qwen2.5:1.5b` (default Ollama) или routes/openai | Сравнение "адаптер vs продукт" сейчас невалидно без явного контура |
| Negative/refusal | negative task присутствует | refusal_on_negative метрика (в v7 = 0.0) | В продукте есть needs_review/unsourced markers/verification, но другой механизм | Поведение отказа/проверки не переносится автоматически |

## 8. Чего не хватает для честного A/B/C/D теста (§5.3)

ТЗ §5.3 требует минимум четыре варианта: A) базовая модель без адаптера; B) базовая модель с существующим адаптером; C) базовая модель с адаптером по той же задаче; D) базовая модель с адаптером по новой задаче. Для честного теста не хватает:

1. **Зафиксированный базовый контур**: один и тот же runtime (HF/PEFT или Ollama/GGUF), одна base model, одинаковые sampling/timeout/context/prompt template.
2. **Явная задача теста**: разделить Fact Extraction, DRAFT_OPERATIVE, DRAFT_SECTION, DRAFT_FULL. Сейчас один адаптер и один eval bundle смешивают fact/link/negative/draft-coverage.
3. **Идентичный формат входа/выхода**: либо tool-use JSON harness, либо продуктовый EvidencePack->section draft; нельзя смешивать без маппинга.
4. **Контроль данных**: train/val/test split manifest с ID примеров, отсутствие leakage между train и eval, отдельный golden set по целевой задаче.
5. **Адаптер C (same-task)**: для DRAFT_OPERATIVE/SECTION/FULL нужен адаптер, обученный именно на этом target; текущий — не он (не подтверждено).
6. **Адаптер D (new-task)**: отсутствует.
7. **Метрики по задаче**:
   - Fact Extraction: precision/recall/F1 по фактам, citation grounding, hallucination/unsupported claims.
   - DRAFT_OPERATIVE: корректность резолютивки, соответствие требованиям/суммам/сторонам, отсутствие выдуманных норм/фактов.
   - DRAFT_SECTION/FULL: секционная полнота, юридическая связность, источники, отсутствие неподтверждённых утверждений, формат акта.
8. **Продуктовый harness**: прогон через CourtDraft pipeline (`DraftService`/`draft_agent`/verification) на одинаковых кейсах, не только через DR Tulu tool harness.
9. **Версионирование артефактов**: для каждого прогона фиксировать model id, revision, adapter commit/hash, dataset hash, prompt/template version, decoding params, eval commit.
10. **Human/legal review rubric**: автоматические метрики не покрывают юридическую корректность; нужен протокол ручной проверки.

## 9. Практический вывод (для следующего решения)

- Текущий найденный адаптер — **tool-use extraction/link LoRA для DR-Tulu2-4B**, подтверждённый offline-eval harness'ом. Он **не** подтверждён как Draft LoRA для продуктовой генерации судебного акта CourtDraft.
- Для задач §5.2 "Draft LoRA -> DRAFT_OPERATIVE" и "Base Model -> DRAFT_SECTION/DRAFT_FULL" требуется отдельный eval-контур на продуктовых данных/формате.
- Перед любым A/B/C/D нужно сначала зафиксировать задачу, target-формат и единый runtime; иначе сравнение будет некорректным.
