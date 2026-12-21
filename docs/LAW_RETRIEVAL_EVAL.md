# Оценка качества поиска норм (Law Retrieval)

Дата: 2026-12-11.

Скрипт: `backend/scripts/eval_law_retrieval.py`.
Тесты: `backend/tests/test_eval_law_retrieval.py`.
Запросы: `backend/tests/data/law_queries.jsonl`.
Корпус: `artifacts/corpus/official-unverified/rag/laws.jsonl` (УК РФ и УПК РФ, 777 записей).

## Что измеряется

Детерминированная оценка retrieval-слоя (без сети, без LLM-судьи):

- `hit@1` — ожидаемая норма на первом месте;
- `hit@k` — ожидаемая норма есть в top-k;
- `MRR` — обратный ранг первого верного результата;
- `no_result_rate` — доля запросов, по которым поиск вернул пустой список.

Метрики считаются по всем запросам и отдельно по группам/ветвям (`group`, `branch` из JSONL).

## Что считается попаданием

Ожидание задаётся парой `expect_code` + `expect_article` (код и номер статьи из корпуса).

Попадание = в результате поиска совпали и код (`document_id`), и номер статьи
(извлекается из `chunk_id` формата `<код>:art<статья>:<n>`; запасной путь — из `filename`).

Для запросов с `expect_absent=true` (норма заведомо отсутствует в корпусе)
корректным считается отсутствие этой нормы в top-k. Это честный «промах/не найдено»,
а не успешное нахождение.

## Методика

1. Корпус читается из JSONL (`code`, `article`, `title`, `text`, `part`, даты редакции).
2. Строится in-memory индекс тем же механизмом, что и приложение:
   `chunk_article` → `index_law_chunks` → `VectorStore(QdrantClient(":memory:"))`.
3. Эмбеддинги — `MockEmbeddingProvider` (детерминированные, hash-based, без Ollama и сети).
4. Для каждого запроса вызывается `search_laws(..., top_k=K)`.
5. В отчёт пишутся только id, ожидаемая/фактическая ссылка и метрики.
   Тексты норм и тексты запросов в отчёт не попадают.

## Ограничения

- Mock-эмбеддинги не семантические: они проверяют механику индексации/поиска/метрик,
  но не реальное смысловое качество. Метрика с mock будет ниже и не сопоставима
  с `bge-m3`/реальной моделью.
- Малый набор запросов (20+) — smoke/регрессия retrieval-контура, а не полноценный benchmark.
- Корпус содержит только УК РФ и УПК РФ; гражданских кодексов в корпусе нет.
  Гражданские запросы в наборе — это `missing`-кейсы (реальные статьи, отсутствующие в корпусе),
  они проверяют честное отсутствие, а не качество гражданского поиска.
- Оценка не проверяет редакцию нормы по дате события (это отдельный контур `effective_on`).
- Числа/протокол этого документа (mock, 20+ запросов, УК/УПК 777 записей) — **не** те же, что corpus-scale замеры ниже; их нельзя смешивать.

## Фактические замеры на корпусе (не mock)

Эти замеры используют другой протокол (corpus-scale self-retrieval по title статей, sample 300, seed 42, корпус `artifacts/corpus/official-unverified/rag/laws.jsonl` 2820 статей / 5961 чанк, чанкинг 1200/150). Корпус — official-unverified, не подтверждённые редакции.

| Замер | Дата | Режим/модель | recall@1 | recall@5 | recall@10 | MRR | Артефакт |
|---|---|---|---:|---:|---:|---:|---|
| BM25 baseline | 2026-12-14 | `bm25_lexical` (CPU) | 0.393 | 0.627 | 0.707 | 0.489 | `artifacts/retrieval_eval.json` |
| Dense | 2026-12-17 | `BAAI/bge-m3` (`sentence_transformers`, GPU T4, Kaggle) | 0.670 | 0.897 | 0.930 | 0.765 | `artifacts/retrieval_eval_dense_gpu.json` |

Подробности dense-замера (условия GPU, воспроизведение, оговорки, разница с BM25): [`DENSE_EVAL_RESULTS.md`](./DENSE_EVAL_RESULTS.md). Краткий отчёт: `artifacts/retrieval_eval_dense_gpu_report.md`.

Более ранние числа BM25 в исторических заметках (например, recall@5 0.892 / MRR 0.762 на 102 запросах по другому набору) относятся к другому протоколу и не сравниваются с таблицей выше.

## Запуск локально (без Ollama)

```powershell
cd D:\courtdraft-ai-t1079\backend
D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\eval_law_retrieval.py `
  --queries tests\data\law_queries.jsonl `
  --report ..\artifacts\retrieval_eval.json `
  --top-k 5
```

Порог (пример, для CI/проверки): `--min-hit-at-k 0.8 --fail-exit-code 3`.

## Запуск на ВМ с реальной моделью

Текущий скрипт намеренно использует mock-эмбеддинги (требование задачи: без сети/Ollama).
Для оценки реального качества на RTX 3050:

1. Поднять Ollama с embedding-моделью (например `bge-m3`) и настроить `.env`
   (`EMBEDDING_PROVIDER=local`, `EMBEDDING_MODEL=bge-m3`, `OLLAMA_ENABLED=true`).
2. Построить/обновить индекс корпуса в Qdrant (`scripts/build_corpus_rag.py --provider local ...`
   или штатный пайплайн индексации).
3. Прогнать тот же `tests/data/law_queries.jsonl` через отдельный прогон на реальном
   эмбеддере (адаптация скрипта под `build_embedding_provider`/существующий Qdrant —
   отдельная задача) и сравнить hit@k/MRR с mock-базой.
4. Сравнивать только отчёты с одинаковым `corpus_rows`, `top_k` и набором запросов.

PII/тексты документов в отчёт не писать; хранить только id, ссылки и метрики.
