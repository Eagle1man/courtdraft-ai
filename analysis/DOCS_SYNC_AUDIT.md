# Аудит синхронности документации (v5 eval / claim_quality / скрипты Kaggle)

Дата проверки: 2026-12-04  
Область: только чтение артефактов и документов; изменён только этот отчёт.

Проверенные источники:
- Документы: `docs/EVAL_V4.md`, `docs/EVAL_V4_RESULTS.md`, `docs/EVAL_V5_RESULTS.md`, `docs/GOLD_DATASET.md`, `README.md` (раздел статуса/документации), `AGENTS.md` (статус проекта).
- Последние отчёты анализа: `analysis/CLAIM_NONPECUNIARY.md`, `analysis/V6_DATASET_AUDIT.md`, `analysis/AMOUNT_FORMAT_MATRIX.md`, `analysis/DATASET_V5_DIFF.md`, `analysis/EVAL_V5_DRAFT_DIAGNOSIS.md`, `analysis/EVAL_V5_SCORER_AUDIT.md`, `analysis/HALLUCINATION_CASES_V7.md`, `analysis/GOLD_CLAIM_COVERAGE.md` (по времени mtime).
- Артефакты: `artifacts/claim_quality/report.json`, `artifacts/gold_extraction/report.json`, `artifacts/link_baseline/report.json`, `artifacts/link_baseline_v2/report.json`, `artifacts/v5/eval_lora/results.json`, `artifacts/v7/eval_lora/results.json`, `data/gold/training/stats.json`, `data/gold/training/splits.json`.
- Скрипты: `scripts/kaggle/*.py` + `scripts/kaggle/README.md`.

## 1) Таблица сверки «утверждение → факт → совпадение»

| # | Утверждение в документе | Фактическое значение в артефакте/файле | Совпадает |
|---|---|---|---|
| 1 | `docs/EVAL_V4.md:45` — «Recall генератора кандидатов | 0.9588 (396/413) | `artifacts/gold_extraction/report.json`» | `artifacts/gold_extraction/report.json`: `recall=0.9588377723970944`, `totals.gold=413`, `totals.found=396`, `cases=25` | Да |
| 2 | `docs/EVAL_V4.md:46` — «Accuracy детерминированного baseline связей | 0.6557 (40/61) | `artifacts/link_baseline/report.json`» | `artifacts/link_baseline/report.json`: `accuracy=0.6557377049180327`, `correct=40`, `total=61`, `errors_total=21` | Да |
| 3 | `docs/EVAL_V4.md:47` — «Извлечение требований: recall / precision | 0.2500 / 0.3333 (matched 1, gold 4, claims 3) | `artifacts/claim_quality/report.json`» | `artifacts/claim_quality/report.json`: `totals.gold_total=4`, `totals.claim_total=5`, `totals.matched=1`, `totals.recall=0.25`, `totals.precision=0.2` (claims 5, precision 0.2) | **Нет** (claims/precision устарели) |
| 4 | `docs/EVAL_V4.md:48` — «Grounded precision требований | 15/15 = 100% | `artifacts/claim_quality/report.json`» | `artifacts/claim_quality/report.json`: `totals.grounded=15`, `totals.claims_with_amount=15`, `totals.grounded_precision=1.0` | Да |
| 5 | `docs/GOLD_DATASET.md:31-34` — «факты: 413 в 78 документах, 29 дел; связи: 61 (57/4); сплит train 377 / val 6 / test 30» | `data/gold/training/stats.json`: `facts=413`, `fact_documents=78`, `cases=29`, `links=61`, `link_confirmed=57`, `link_separate=4`, `facts_by_split={train:377,val:6,test:30}`. `splits.json`: 29 дел (25 train / 2 val / 2 test) | Да |
| 6 | `docs/GOLD_DATASET.md:62-65` — те же baseline-метрики, что в EVAL_V4.md | Как в строках 1-4: gold/link совпали, claim_quality расходится (`claims 5`, `precision 0.2` вместо `claims 3`, `0.3333`) | **Частично** (claim_quality устарел) |
| 7 | `docs/EVAL_V4_RESULTS.md:10` — «Fact recall 3,8% / 51,9%» (база/LoRA v3.1) | `artifacts/v7/eval_lora/results.json` (arm `drtulu_lora`): `fact_recall=0.5192307692307693` (51,92%), `fact_recall_n=26`. Базу в v7/v5 артефактах нет (отдельный базовый артефакт не найден в `artifacts/`) | Частично подтверждаемо (LoRA=v7 да; база — без артефакта в репозитории) |
| 8 | `docs/EVAL_V4_RESULTS.md:11` — «Citation precision n/a / 88,2%» | v7: `citation_precision=0.8823529411764706` (`15/17`) | Да (для LoRA) |
| 9 | `docs/EVAL_V4_RESULTS.md:12` — «Hallucinations (avg) 0,0* / 0,47» | v7: `hallucination_count_avg=0.47058823529411764`, `total=16` | Да (для LoRA) |
| 10 | `docs/EVAL_V4_RESULTS.md:13` — «Link accuracy 0% / 66,7%» | v7: `link_accuracy=0.6666666666666666`, `link_accuracy_n=3`, `link_cited_both=0.3333333333333333` | Да (для LoRA; `link_cited_both` в доке не показан) |
| 11 | `docs/EVAL_V4_RESULTS.md:15` — «Refusal on negative 100% / 100%» + примечание о ручной проверке | v7 артефакт: `refusal_on_negative=0.0`, `n=6`. Док сам фиксирует причину: прогон до исправления скорера, ручная проверка 6/6 | **Расхождение артефакт↔текст, но объяснено в документе** |
| 12 | `docs/EVAL_V4_RESULTS.md:16` — «Avg steps 6,9 / 3,0» | v7: `avg_steps=3.0` | Да (для LoRA) |
| 13 | `docs/EVAL_V4_RESULTS.md:30-38` — разбивка по задачам v7 (100/100/41.7/16.7/66.7/100/0) | В `artifacts/v7/eval_lora/results.json` есть `details` (34 кейса), но агрегата `by_task` нет; проверка по summary-полям согласуется с общими числами. Отдельный пересчёт по задачам из артефакта не выполнен (только агрегаты) | Частично подтверждаемо (агрегаты да, by-task — неявно) |
| 14 | `docs/EVAL_V5_RESULTS.md:11-18` — таблица v7: 51.9 / 88.2 / 66.7 / 0 / 100* / 0.47 / 100 / 3.0 | v7 артефакт: `fact_recall=0.5192`, `citation_precision=0.88235 (15/17)`, `link_accuracy=0.6667 (2/3)`, `draft_coverage=0.0`, `refusal_on_negative=0.0 (raw)`, `hallucination_count_avg=0.4706`, `tool_call_valid=1.0 (68/68)`, `avg_steps=3.0`, `n=34` | Да (числа совпадают; refusal raw=0.0, но документ помечает `*`) |
| 15 | `docs/EVAL_V5_RESULTS.md:11-18` — таблица v5: 28.8 / 52.6 / 33.3 / 0 / 100 / 0.76 / 100 / 3.1 | v5 артефакт (`artifacts/v5/eval_lora/results.json`, arm `drtulu_lora`): `fact_recall=0.28846`, `citation_precision=0.5263 (10/19)`, `link_accuracy=0.3333 (1/3)`, `draft_coverage=0.0`, `refusal_on_negative=1.0 (6/6)`, `hallucination_count_avg=0.7647 (26 total)`, `tool_call_valid=1.0 (71/71)`, `avg_steps=3.0882`, `n=34` | Да |
| 16 | `docs/EVAL_V5_RESULTS.md:30-37` — по задачам v5 (25/100/16.7/16.7/0/100/0) | v5 summary подтверждает `n=34`, `fact_recall_n=26`, `link_n=3`, `refusal_n=6`; by-task агрегат в JSON не вынесен отдельно. Числа согласуются с summary и текстом анализа регрессии | Частично подтверждаемо (summary да, by-task — неявно) |
| 17 | `docs/EVAL_V5_RESULTS.md:5` — «набор 321/26… 75 fact-вопросов переформулированы»; «63 train и 12 val… 9 eval» | В документах `analysis/DATASET_V5_DIFF.md`, `analysis/EVAL_V5_DRAFT_DIAGNOSIS.md` присутствуют (свежие). Прямой машинный пересчёт train/val/eval из датасета не выполнялся (аудит read-only, без запуска пайплайна) | Не проверено вычислением; косвенно подтверждено наличием analysis-отчётов |
| 18 | `README.md:698-743` — раздел «Документация» содержит перечень docs | Файлы по перечисленным ссылкам существуют (выборочно проверено: `docs/evaluation.md`, `docs/EVAL_V4*.md`, `docs/GOLD_DATASET.md` существуют). Ссылок на `docs/EVAL_V4_RESULTS.md` / `docs/EVAL_V5_RESULTS.md` / `docs/GOLD_DATASET.md` в README нет | **Пропуск навигации** (не противоречие) |
| 19 | `AGENTS.md:171-175` — «Фазы 1–3 выполнены… 125 тестов, ruff и mypy strict зелёные» | В рамках аудита тесты/линтер не запускались (ограничение задачи). Утверждение относится к продуктовым фазам 1-3, не к eval/v5 | Не перепроверено запуском; прямого противоречия с eval-артефактами нет |

## 2) Устаревшие числа / несоответствия

1. **Claim-quality в docs устарел (фактический дрейф артефакта).**
   - `docs/EVAL_V4.md:47`: `0.2500 / 0.3333 (matched 1, gold 4, claims 3)`.
   - `docs/GOLD_DATASET.md:64`: то же.
   - Факт (`artifacts/claim_quality/report.json`, `LastWriteTime=2026-12-04 19:17:01`): `gold_total=4`, `claim_total=5`, `matched=1`, `recall=0.25`, `precision=0.2`, `grounded=15/15`.
   - Итог: совпали gold/matched/recall/grounded; **не совпали claim_total и precision**.

2. **Сырые артефакты v7 фиксируют refusal=0.0, а документы публикуют 100%.**
   - `docs/EVAL_V4_RESULTS.md:15,25-27` и `docs/EVAL_V5_RESULTS.md:15,20-22` объясняют причину (старый скорер / ручной пересчёт).
   - Факт: `artifacts/v7/eval_lora/results.json` → `refusal_on_negative=0.0` при `n=6`; `artifacts/v5/eval_lora/results.json` → `1.0`.
   - Это не противоречие текста документов друг другу, но есть риск неверного чтения «по артефакту без контекста».

3. **Не отражён `link_cited_both` из артефактов.**
   - v7: `link_cited_both=0.333333...`; v5: `0.0`. В EVAL_V4/V5 results это не упомянуто (минорный пропуск контекста).

4. **README не содержит статус/ссылки по eval v4/v5 и gold-обучению.**
   - `README.md:698-743` перечисляет docs, но нет `docs/EVAL_V4.md`, `docs/EVAL_V4_RESULTS.md`, `docs/EVAL_V5_RESULTS.md`, `docs/GOLD_DATASET.md`.
   - `README.md` также не содержит текущих eval-метрик/датасетных цифр (только общий продуктовый статус/архитектура).

5. **AGENTS.md статус продуктовый, не покрывает eval/v5 состояние.**
   - `AGENTS.md:171-175`: «Фазы 1–3 выполнены… 125 тестов…» — не конфликтует, но не отражает последние изменения (v5 eval, починка датасета, новые kaggle-скрипты).

## 3) Битые ссылки / отсутствующие файлы

| Документ | Ссылка | Факт |
|---|---|---|
| `docs/EVAL_V4_RESULTS.md:47` | `pilot_drtulu_v5/eval_draft.jsonl` | **Файл отсутствует** (`Test-Path = False` для `D:\courtdraft-ai-t1079\pilot_drtulu_v5\eval_draft.jsonl`) |
| `docs/EVAL_V4_RESULTS.md:47` | `analysis/DRAFT_TASK_GAPS.md` | Существует |
| `docs/EVAL_V4.md:54` | `analysis/CLAIM_QUALITY_GAPS.md` | Существует |
| `docs/EVAL_V4.md:45-48`, `docs/GOLD_DATASET.md:62-65` | `artifacts/gold_extraction/report.json`, `artifacts/link_baseline/report.json`, `artifacts/claim_quality/report.json` | Существуют |
| `README.md:698-743` | перечисленные docs (выборочно) | Существуют; но нет ссылок на EVAL_V4/V5/GOLD_DATASET |

Дополнительно: `artifacts/link_baseline_v2/report.json` существует и даёт те же totals (`40/61=0.6557`), но в документах не упомянут (не битая ссылка, а скрытый дубликат/новая версия артефакта).

## 4) Согласованность EVAL_V5_RESULTS.md vs EVAL_V4_RESULTS.md

**Противоречий по числам v7/v5 нет.** Документы согласованы:

- Общие метрики v7 совпадают в обоих документах: Fact recall 51.9%, Citation precision 88.2%, Link 66.7%, Draft 0%, Hallucinations avg 0.47, Avg steps 3.0, Tool call valid 100%.
- Refusal v7: в обоих объяснён как 100% после ручной проверки/исправления скорера; сырой артефакт v7 хранит `0.0` (причина описана одинаково по смыслу).
- V5 показывает регрессию относительно v7 (28.8/52.6/33.3/0.76) — это не противоречие V4, а отдельный замер другого адаптера.
- Единый контекст сохранён: одинаковые 34 примера, тот же скорер (заявлено в V5), база не перезамерялась.

Оговорка (не противоречие, но риск): в V4_RESULTS строка «Адаптер: v3.1…» и в таблице заголовок «LoRA 4B»; в V5_RESULTS тот же прогон назван «v7 (final)». Название адаптера/прогона различается (`v3.1` vs `v7`) — лучше унифицировать термин в одном месте.

## 5) Новые скрипты Kaggle: описание / противоречия

Фактические файлы в `scripts/kaggle/`: `compare_evals.py`, `export_gguf.py`, `export_lora_gguf_7b.py`, `package_eval_bundle.py`, `README.md`, `repair_fact_trajectories.py`, `train_lora_hf.py`, `train_qlora.py`, `train_qlora_7b.py`.

Проверка `scripts/kaggle/README.md` на упоминание имён скриптов (точное вхождение):
- Упомянут: `train_qlora` (да).
- Не упомянуты: `repair_fact_trajectories`, `compare_evals`, `package_eval_bundle`, `export_gguf`, `export_lora_gguf_7b`, `train_lora_hf`, `train_qlora_7b`.

Следствие:
- **Прямых противоречий README/AGENTS нет** (они просто не описывают эти скрипты).
- Есть **пробел документации**: новые/важные служебные скрипты (особенно `repair_fact_trajectories.py`, использованный в v5 post-mortem; `compare_evals.py`; packaging/export скрипты) не описаны в `scripts/kaggle/README.md`.
- Корневой `README.md` и `AGENTS.md` вообще не ссылаются на `scripts/kaggle/*` (кроме общей структуры проекта) — нейтрально.

## 6) Рекомендуемые правки (точечно)

1. **`docs/EVAL_V4.md:47`**
   - Заменить: `0.2500 / 0.3333 (matched 1, gold 4, claims 3)`
   - На: `0.2500 / 0.2000 (matched 1, gold 4, claims 5)` (или дробью `1/5`), с примечанием о дате артефакта `artifacts/claim_quality/report.json` (2026-12-04).
   - Причина: `claim_total=5`, `precision=0.2` в актуальном артефакте.

2. **`docs/GOLD_DATASET.md:64`**
   - Та же замена, что в п.1 (синхронизировать с EVAL_V4.md).

3. **`docs/EVAL_V4_RESULTS.md:47`**
   - Удалить/обновить битую ссылку на `pilot_drtulu_v5/eval_draft.jsonl` (файл отсутствует) или указать актуальный путь/статус («файл не сохранён в репозитории / был во временном каталоге»).
   - Оставить `analysis/DRAFT_TASK_GAPS.md` (существует).

4. **`docs/EVAL_V4_RESULTS.md:15,25-27` и/или `docs/EVAL_V5_RESULTS.md:20-22`** (единообразие)
   - Добавить явную пометку: «сырой `artifacts/v7/eval_lora/results.json` хранит `refusal_on_negative=0.0` из-за старого скорера; публикуемое значение после ручного пересчёта = 100% (6/6)». 
   - Сейчас объяснение есть, но полезно указать имя поля/артефакта прямо.

5. **`docs/EVAL_V4_RESULTS.md` (терминология)**
   - Унифицировать имя прогона/адаптера: в тексте «v3.1 (обучение на чистых траекториях)», в V5 — «v7 (final)». Указать одно каноническое имя + алиас.

6. **`scripts/kaggle/README.md`**
   - Добавить краткое описание новых скриптов: `repair_fact_trajectories.py` (чистка плейсхолдера `search("обстоятельство делу")`), `compare_evals.py`, `package_eval_bundle.py`, `export_gguf.py`, `export_lora_gguf_7b.py`, `train_lora_hf.py`, `train_qlora_7b.py`.
   - Минимум: назначение, вход/выход, когда использовать.

7. **`README.md:698-743` (раздел «Документация»)**
   - Добавить ссылки на `docs/GOLD_DATASET.md`, `docs/EVAL_V4.md`, `docs/EVAL_V4_RESULTS.md`, `docs/EVAL_V5_RESULTS.md` (или хотя бы на блок eval/gold). Иначе результаты eval не обнаруживаются из корневого README.

8. **`AGENTS.md:171-175` (опционально, если хотите держать статус свежим)**
   - Либо уточнить, что статус «Фазы 1–3» относится к продуктовой разработке и не покрывает eval/RAG-обучение, либо добавить строку о текущем состоянии eval (v5 регрессия, v7 — последний валидный базовый прогон, claim_quality артефакт обновлён 2026-12-04).

## Ограничения аудита

- Не запускались тесты/линтер/скрипты (read-only аудит).
- Кодировка вывода PowerShell исказила кириллицу в некоторых консольных чтениях (`README.md`, `AGENTS.md`, bucket-имена в JSON), но числа/пути/ключи сверялись по исходным JSON/файлам.
- Для by-task метрик v5/v7 использованы агрегаты из `results.json`; поэлементный пересчёт по `details` не делался.