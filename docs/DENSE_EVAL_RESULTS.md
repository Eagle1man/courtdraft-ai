# Результаты dense-замера поиска норм (bge-m3, GPU)

Дата замера: 2026-12-17 (артефакт: `2026-12-17T20:23:25+00:00`).

Цель: получить фактические метрики dense-поиска (семантические эмбеддинги) по тому же протоколу, что и BM25-baseline, и сравнить результаты. Это замер retrieval-слоя; он не подтверждает редакции норм и не заменяет проверку человеком.

## Протокол

Протокол совпадает с `scripts/eval_law_retrieval.py` (BM25) и `scripts/eval_law_retrieval_dense.py` (dense CPU-скрипт): те же корпус, чанкинг, выборка и метрики.

- Корпус: `artifacts/corpus/official-unverified/rag/laws.jsonl` — 2820 статей (ГК 1544, ГПК 499, УК 352, УПК 425). Корпус **не является официально подтверждёнными редакциями** (official-unverified).
- Чанкинг: `chunk_article(max_chars=1200, overlap=150)` — как в `scripts/rebuild_laws_index.py` / `eval_law_retrieval.py`.
- Запросы: `title` статьи из корпуса (self-retrieval), без номера статьи в тексте запроса.
- Выборка: 300 запросов, `seed=42`, `random.Random(seed).sample` (детерминированно), пул 2817.
- Ранжирование: dense — косинусная близость эмбеддингов (`normalize_embeddings=True`, скалярное произведение); ранг статьи = лучший чанк той же пары `(code, article)`. BM25 — лексический `BM25Index` из `app.rag.retrieval`.
- Метрики: `recall@k` — доля запросов, где эталонная статья в top-k; `MRR` — средний обратный ранг первого релевантного результата.
- Исключения: mock/hash-эмбеддинги не использовались (скрипт dense-замера завершается с кодом 2 при mock/fallback).

## Сравнение: BM25 vs Dense (bge-m3, GPU)

Источники: BM25 — `artifacts/retrieval_eval.json` (2026-12-14); Dense — `artifacts/retrieval_eval_dense_gpu.json` (2026-12-17). Оба прогона: один корпус, один протокол, sample 300, seed 42.

| Метрика | BM25 (лексический, CPU) | Dense bge-m3 (GPU) | Разница (dense − BM25) |
|---|---:|---:|---:|
| recall@1 | 0.393 | 0.670 | +0.277 |
| recall@5 | 0.627 | 0.897 | +0.270 |
| recall@10 | 0.707 | 0.930 | +0.223 |
| MRR | 0.489 | 0.765 | +0.276 |
| Длительность | 36.28 с | 379.06 с | +342.78 с |

Разбивка dense по кодам (sample 300): ГК 164 (recall@5 0.890, MRR 0.781), ГПК 52 (0.942, 0.730), УК 41 (0.927, 0.852), УПК 43 (0.837, 0.661).

## Условия прогона (dense)

- Площадка: Kaggle, GPU T4 (Tesla T4, 14.56 GB).
- Провайдер/модель: `sentence_transformers`, `BAAI/bge-m3`, `device=cuda`, `batch_size=64`.
- ПО: torch 2.11.0+cu130 (из лога ядра).
- Длительность внутри скрипта: 379.06 с (индексация/эмбеддинг + поиск). Всё ядро с установкой зависимостей и загрузкой модели — ~7 минут.
- Предупреждений (`warning`) нет; mock/hash-эмбеддинги не использовались.

## Как воспроизведено

1. Приватный Kaggle-датасет `orel1986/courtdraft-dense-eval` (корпус + минимальный код для замера).
2. Приватное Kaggle script-ядро `orel1986/courtdraft-dense-eval-gpu` (GPU T4, интернет включён), запуск скрипта из датасета.
3. Скрипт замера: `scripts/eval_law_retrieval_dense_gpu.py` (аргументы `--model BAAI/bge-m3 --sample-size 300 --seed 42 --device cuda`).
4. Код ядра в репозитории: `scripts/kaggle/dense_eval/run.py`, `scripts/kaggle/dense_eval/kernel-metadata.json`.
5. Исходный вывод Kaggle сохранён в `artifacts/kaggle/dense_eval_out/`; итог скопирован в `artifacts/retrieval_eval_dense_gpu.json` и `artifacts/retrieval_eval_dense_gpu_report.md`.

Локальная команда (при наличии GPU и зависимостей):

```bash
pip install sentence-transformers torch
python scripts/eval_law_retrieval_dense_gpu.py --model BAAI/bge-m3 --sample-size 300 --seed 42 --device cuda
```

## Артефакты

- `artifacts/retrieval_eval_dense_gpu.json` — машинно-читаемый результат dense-замера.
- `artifacts/retrieval_eval_dense_gpu_report.md` — краткий отчёт dense-замера.
- `artifacts/retrieval_eval.json` — BM25-baseline того же протокола (для сравнения).
- `artifacts/kaggle/dense_eval_out/` — исходный вывод Kaggle-ядра.
- `scripts/kaggle/dense_eval/run.py`, `scripts/kaggle/dense_eval/kernel-metadata.json` — код/метаданные Kaggle-ядра.

## Ограничения и оговорки

- Корпус `artifacts/corpus/official-unverified/rag/laws.jsonl` — **не официально подтверждённые редакции**. Замер не подтверждает редакции норм и не подменяет реестр `data/law_editions/registry.json`.
- Это self-retrieval по заголовкам статей из того же корпуса, а не оценка на пользовательских формулировках и не human-gold. Замер показывает относительное качество retrieval-контура на этом протоколе.
- Результат относится к конфигурации замера (BAAI/bge-m3, sentence-transformers, T4, sample 300, seed 42, чанкинг 1200/150). Числа могут немного отличаться на других GPU/CPU, других версиях библиотек или другом корпусе.
- Сравнение «dense vs BM25» здесь корректно только в рамках одного протокола (те же корпус/чанки/выборка/seed). Другие числа BM25 из более ранних заметок (например, recall@5 0.892 / MRR 0.762 на 102 запросах по другому набору) относятся к другому протоколу и **не сравниваются** с этой таблицей.
- Попытка полного dense-замера на CPU-стенде (bge-m3 через Ollama, без GPU) 2026-12-16/17 показала ~3–4 минуты на первый батч и оценку ~9–12 часов на корпус; прогон остановлен, метрики не записаны. Поэтому полный dense-прогон практически выполняется на GPU; CPU-стенд для него не годится.
- Не является заявлением production-ready.

## Что осталось после dense-замера

- Подтвердить официальные редакции ГК/ГПК/СК и заполнить реестр (`data/law_editions/registry.json`) только по проверяемым источникам; таблицы законодательства на стенде пусты.
- Собрать/подтвердить human-gold (`claims_allowed=false` до подтверждённого human-gold).
- Развести contamination manifest до clean-статуса (срез: `CONTAMINATED`).
- Подтвердить `DRAFT_STRUCTURED_OUTPUT_ENABLED` новой генерацией на стенде (на стенде не включался).
- Подготовить production-контур (authz/аудит/шифрование/закрытый ops-контур); AUTH_MODE=off — не production.
- Подтверждённый импорт реальных сетевых данных практики не зафиксирован.
