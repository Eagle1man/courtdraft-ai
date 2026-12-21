"""GPU-runner dense-замера retrieval норм по протоколу BM25.

Использует sentence-transformers (BAAI/bge-m3 по умолчанию) на GPU для
вычисления эмбеддингов и тот же протокол оценки, что и
scripts/eval_law_retrieval_dense.py:
- корпус: artifacts/corpus/official-unverified/rag/laws.jsonl
- чанкинг: chunk_article(max_chars=1200, overlap=150)
- запросы: title статей из корпуса (self-retrieval)
- выборка: детерминированная, random.Random(seed).sample, sample_size=300, seed=42
- метрики: recall@1/5/10, MRR по косинусной близости

Честность:
- если torch/sentence-transformers недоступны или GPU недоступен (и не указан
  --allow-cpu), скрипт завершается с кодом 2 и сообщением
  "dense GPU-замер недоступен: <причина>" и НЕ пишет JSON/отчёт с метриками;
- mock/hash-эмбеддинги не используются.

Запуск на Kaggle/GPU-машине (зависимости не входят в requirements проекта):
    pip install sentence-transformers torch
    python scripts/eval_law_retrieval_dense_gpu.py \
        --corpus artifacts/corpus/official-unverified/rag/laws.jsonl \
        --sample-size 300 --seed 42 \
        --output artifacts/retrieval_eval_dense_gpu.json \
        --report artifacts/retrieval_eval_dense_gpu_report.md

На машине без GPU (только для отладки пайплайна, с оговоркой в отчёте):
    python scripts/eval_law_retrieval_dense_gpu.py --allow-cpu --device cpu
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
_BACKEND_DIR = _PROJECT_ROOT / "backend"
_SCRIPTS_DIR = _PROJECT_ROOT / "scripts"
for _path_entry in (str(_SCRIPTS_DIR), str(_BACKEND_DIR), str(_PROJECT_ROOT)):
    if _path_entry not in sys.path:
        sys.path.insert(0, _path_entry)

# Переиспользуем чистые функции из CPU-скрипта (импорт добавляет backend в sys.path;
# app.config/app.embeddings импортируются модулем, но не вызываются здесь).
try:
    from eval_law_retrieval_dense import (  # type: ignore[import-not-found]
        DEFAULT_CORPUS,
        DEFAULT_SAMPLE_SIZE,
        DEFAULT_SEED,
        TOP_K,
        _metrics,
        _rank_dense,
        _sample_pool,
        build_chunk_index,
        load_corpus,
    )
except ModuleNotFoundError:  # pragma: no cover - зависит от способа запуска
    from scripts.eval_law_retrieval_dense import (  # type: ignore[import-not-found]
        DEFAULT_CORPUS,
        DEFAULT_SAMPLE_SIZE,
        DEFAULT_SEED,
        TOP_K,
        _metrics,
        _rank_dense,
        _sample_pool,
        build_chunk_index,
        load_corpus,
    )

DEFAULT_OUTPUT = _PROJECT_ROOT / "artifacts" / "retrieval_eval_dense_gpu.json"
DEFAULT_REPORT = _PROJECT_ROOT / "artifacts" / "retrieval_eval_dense_gpu_report.md"
DEFAULT_MODEL = "BAAI/bge-m3"
DEFAULT_BATCH_SIZE = 64
UNAVAILABLE_PREFIX = "dense GPU-замер недоступен: "


class DenseGpuUnavailableError(RuntimeError):
    """GPU dense-замер нельзя выполнить честно."""


def _import_sentence_transformers() -> tuple[Any, Any]:
    """Ленивый импорт torch и SentenceTransformer."""
    try:
        import torch  # type: ignore[import-not-found]
    except Exception as exc:  # pragma: no cover - зависит от окружения
        raise DenseGpuUnavailableError(
            f"не установлен torch ({exc.__class__.__name__}: {exc})"
        ) from exc
    try:
        from sentence_transformers import (  # type: ignore[import-not-found]
            SentenceTransformer,
        )
    except Exception as exc:  # pragma: no cover - зависит от окружения
        raise DenseGpuUnavailableError(
            "не установлен sentence-transformers "
            f"({exc.__class__.__name__}: {exc})"
        ) from exc
    return torch, SentenceTransformer


def resolve_device(torch_mod: Any, requested: str, *, allow_cpu: bool) -> str:
    """Выбрать устройство и проверить честность запуска."""
    requested_norm = requested.strip().lower()
    cuda_available = bool(torch_mod.cuda.is_available())
    mps_backend = getattr(torch_mod.backends, "mps", None)
    mps_available = bool(mps_backend is not None and mps_backend.is_available())

    if requested_norm == "auto":
        if cuda_available:
            return "cuda"
        if mps_available:
            return "mps"
        if allow_cpu:
            return "cpu"
        raise DenseGpuUnavailableError(
            "GPU не обнаружен (cuda/mps недоступны). "
            "Запустите на машине с GPU или передайте --allow-cpu --device cpu "
            "для отладочного прогона."
        )

    if requested_norm in {"cuda", "mps"}:
        available = cuda_available if requested_norm == "cuda" else mps_available
        if not available:
            raise DenseGpuUnavailableError(
                f"запрошено устройство {requested_norm!r}, но оно недоступно"
            )
        return requested_norm

    if requested_norm == "cpu":
        if not allow_cpu:
            raise DenseGpuUnavailableError(
                "устройство cpu запрещено по умолчанию (риск 9-12 часового прогона "
                "и подмены GPU-замера). Укажите --allow-cpu явно для отладочного запуска."
            )
        return "cpu"

    raise DenseGpuUnavailableError(
        f"неизвестное устройство {requested!r}; допустимо: auto, cuda, mps, cpu"
    )


def _to_float_lists(vectors: Any) -> list[list[float]]:
    """Преобразовать numpy/torch матрицу в list[list[float]] для evaluate_dense."""
    data = vectors.tolist() if hasattr(vectors, "tolist") else [list(row) for row in vectors]
    return [[float(x) for x in row] for row in data]


def embed_texts_st(
    model: Any,
    texts: Sequence[str],
    *,
    batch_size: int,
    label: str,
) -> Any:
    """Кодировать тексты sentence-transformers моделью батчами."""
    if batch_size <= 0:
        raise ValueError("batch_size must be positive")
    total = len(texts)
    if total == 0:
        return []
    chunks: list[Any] = []
    step = max(1, batch_size)
    for start in range(0, total, step):
        batch = list(texts[start : start + step])
        vectors = model.encode(
            batch,
            batch_size=len(batch),
            normalize_embeddings=True,
            show_progress_bar=False,
            convert_to_numpy=True,
        )
        chunks.append(vectors)
        done = min(start + step, total)
        print(f"{label}: {done}/{total}", file=sys.stderr)

    # Объединяем без лишних зависимостей (numpy уже есть рядом с torch/ST).
    try:
        import numpy as np  # type: ignore[import-not-found]

        return np.vstack(chunks)
    except Exception:
        merged: list[list[float]] = []
        for part in chunks:
            merged.extend(_to_float_lists(part))
        return merged


def _rank_dense_numpy(
    query_vector: Any,
    chunk_ids: Sequence[str],
    chunk_matrix: Any,
    chunk_meta: dict[str, tuple[str, str]],
    expected_code: str,
    expected_article: str,
    *,
    top_k: int = TOP_K,
) -> int:
    """Numpy-ускоренный ранг с тем же tie-break, что и оригинал (-score, chunk_id)."""
    scores = chunk_matrix @ query_vector
    score_list = scores.tolist() if hasattr(scores, "tolist") else list(scores)
    scored = list(zip(score_list, chunk_ids, strict=True))
    scored.sort(key=lambda item: (-float(item[0]), item[1]))
    for rank, (_score, chunk_id) in enumerate(scored[:top_k], start=1):
        ref = chunk_meta.get(chunk_id)
        if ref == (expected_code, expected_article):
            return rank
    return 0


def evaluate_dense_fast(
    *,
    rows: Sequence[dict[str, Any]],
    chunk_ids: Sequence[str],
    chunk_vectors: Any,
    chunk_meta: dict[str, tuple[str, str]],
    indexed: set[tuple[str, str]],
    query_vectors: Any,
    sample: Sequence[dict[str, Any]],
    seed: int,
) -> dict[str, Any]:
    """Метрики dense-поиска; использует numpy-скоринг при наличии матриц."""
    ranks: list[int] = []
    use_numpy = hasattr(chunk_vectors, "shape") and hasattr(query_vectors, "shape")
    if use_numpy:
        for i, row in enumerate(sample):
            code = str(row["code"]).strip()
            article = str(row["article"]).strip()
            ranks.append(
                _rank_dense_numpy(
                    query_vectors[i],
                    chunk_ids,
                    chunk_vectors,
                    chunk_meta,
                    code,
                    article,
                )
            )
    else:
        chunk_lists = _to_float_lists(chunk_vectors)
        query_lists = _to_float_lists(query_vectors)
        for row, query_vector in zip(sample, query_lists, strict=True):
            code = str(row["code"]).strip()
            article = str(row["article"]).strip()
            ranks.append(
                _rank_dense(
                    query_vector,
                    chunk_ids,
                    chunk_lists,
                    chunk_meta,
                    code,
                    article,
                )
            )

    metrics = _metrics(ranks)
    # by_code считаем так же, как оригинал.
    grouped: dict[str, list[int]] = {}
    for row, rank in zip(sample, ranks, strict=True):
        grouped.setdefault(str(row.get("code", "")), []).append(rank)
    by_code = {code: _metrics(grouped[code]) for code in sorted(grouped)}
    return {
        **metrics,
        "seed": seed,
        "pool_size": len(_sample_pool(rows, indexed)),
        "by_code": by_code,
    }


def _build_report_md(payload: dict[str, Any]) -> str:
    corpus_line = (
        f"- Корпус: `{payload['corpus']}` "
        f"({payload['corpus_rows']} статей, {payload['indexed_chunks']} чанков)\n"
    )
    warning = str(payload.get("warning", "")).strip()
    warning_block = f"- Предупреждение: {warning}\n" if warning else ""
    return (
        "# Замер dense-поиска норм (retrieval eval, GPU)\n\n"
        f"- Дата: {payload['date']}\n"
        f"- Режим: `{payload['mode']}`\n"
        f"- Провайдер эмбеддингов: `{payload['provider']}`\n"
        f"- Модель эмбеддингов: `{payload['embedding_model']}`\n"
        f"- Устройство: `{payload.get('device', 'unknown')}`\n"
        f"{corpus_line}"
        f"- Выборка: {payload['sample_size']} (seed {payload['seed']})\n"
        f"- Длительность: {payload['duration_sec']} с\n"
        f"{warning_block}\n"
        "## Методика\n\n"
        "1. Корпус `laws.jsonl` разбит на чанки `chunk_article(max_chars=1200, overlap=150)` - "
        "как в `scripts/eval_law_retrieval.py` / `eval_law_retrieval_dense.py`.\n"
        "2. Эмбеддинги корпуса и запросов вычислены моделью sentence-transformers "
        "(`normalize_embeddings=True`), косинусная близость = скалярное произведение.\n"
        "3. Запросы - title статей из корпуса; выборка детерминирована "
        "(`random.Random(seed).sample`).\n"
        "4. Dense-поиск: ранг статьи определяется по лучшему чанку той же пары `(code, article)`.\n"
        "5. Метрики: `recall@k` - доля запросов с релевантной статьёй в top-k; "
        "`MRR` - средний обратный ранг первого релевантного.\n\n"
        "## Результат\n\n"
        "| Метрика | Значение |\n|---|---:|\n"
        f"| recall@1 | {payload['recall_at_1']:.3f} |\n"
        f"| recall@5 | {payload['recall_at_5']:.3f} |\n"
        f"| recall@10 | {payload['recall_at_10']:.3f} |\n"
        f"| MRR | {payload['mrr']:.3f} |\n\n"
        "## Ограничения\n\n"
        "- Это тот же протокол, что CPU dense-замер (`eval_law_retrieval_dense.py`), "
        "но эмбеддинги считаются локальной sentence-transformers моделью на GPU.\n"
        "- Запросы - заголовки статей из того же корпуса, это проверка self-retrieval, "
        "а не пользовательских формулировок.\n"
        "- Замер считается валидным только при реальной модели и реальном устройстве; "
        "mock/hash-эмбеддинги не используются.\n\n"
        "## Воспроизведение\n\n"
        "```bash\n"
        "pip install sentence-transformers torch\n"
        "python scripts/eval_law_retrieval_dense_gpu.py "
        f"--model {payload['embedding_model']} --sample-size {payload['sample_size']} "
        f"--seed {payload['seed']} --device {payload.get('device', 'auto')}\n"
        "```\n"
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    parser.add_argument("--sample-size", type=int, default=DEFAULT_SAMPLE_SIZE)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument(
        "--model",
        default=DEFAULT_MODEL,
        help="Имя модели sentence-transformers (по умолчанию BAAI/bge-m3)",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=DEFAULT_BATCH_SIZE,
        help="Размер батча для encode()",
    )
    parser.add_argument(
        "--device",
        default="auto",
        help="Устройство: auto|cuda|mps|cpu (cpu требует --allow-cpu)",
    )
    parser.add_argument(
        "--allow-cpu",
        action="store_true",
        help="Разрешить отладочный запуск на CPU (в отчёт добавляется предупреждение)",
    )
    return parser


def run(args: argparse.Namespace) -> dict[str, Any]:
    torch_mod, sentence_transformer_cls = _import_sentence_transformers()
    device = resolve_device(torch_mod, args.device, allow_cpu=args.allow_cpu)

    if args.batch_size <= 0:
        raise ValueError("batch_size must be positive")

    started = time.perf_counter()
    rows = load_corpus(args.corpus)
    chunk_ids, texts, chunk_meta, indexed = build_chunk_index(rows)

    pool = _sample_pool(rows, indexed)
    if args.sample_size > len(pool):
        raise ValueError(f"sample_size {args.sample_size} > доступно для оценки: {len(pool)}")
    sample = random.Random(args.seed).sample(pool, args.sample_size)  # noqa: S311
    queries = [str(row["title"]).strip() for row in sample]

    print(
        f"provider: sentence_transformers | model={args.model} | device={device} | "
        f"corpus_rows={len(rows)} | chunks={len(chunk_ids)} | "
        f"sample={len(sample)} | seed={args.seed}",
        file=sys.stderr,
    )

    model = sentence_transformer_cls(args.model, device=device)
    model_name = str(getattr(model, "model_card_data", None) and args.model or args.model)

    chunk_vectors = embed_texts_st(
        model, texts, batch_size=args.batch_size, label="embed corpus"
    )
    query_vectors = embed_texts_st(
        model, queries, batch_size=args.batch_size, label="embed queries"
    )

    primary = evaluate_dense_fast(
        rows=rows,
        chunk_ids=chunk_ids,
        chunk_vectors=chunk_vectors,
        chunk_meta=chunk_meta,
        indexed=indexed,
        query_vectors=query_vectors,
        sample=sample,
        seed=args.seed,
    )
    duration = round(time.perf_counter() - started, 2)

    warning = ""
    if device == "cpu":
        warning = (
            "Отладочный запуск на CPU (--allow-cpu). Результат не является "
            "операционным GPU-замером и может быть медленным."
        )

    payload: dict[str, Any] = {
        "date": datetime.now(UTC).isoformat(timespec="seconds"),
        "mode": "dense_embedding",
        "provider": "sentence_transformers",
        "embedding_model": model_name,
        "device": device,
        "batch_size": args.batch_size,
        "corpus": str(args.corpus).replace("\\", "/"),
        "corpus_rows": len(rows),
        "indexed_chunks": len(chunk_ids),
        "sample_size": primary["sample_size"],
        "seed": args.seed,
        "recall_at_1": primary["recall_at_1"],
        "recall_at_5": primary["recall_at_5"],
        "recall_at_10": primary["recall_at_10"],
        "mrr": primary["mrr"],
        "duration_sec": duration,
        "pool_size": primary["pool_size"],
        "by_code": primary["by_code"],
        "notes": (
            "Dense-замер по косинусной близости эмбеддингов sentence-transformers. "
            "Протокол выборки/чанкинга совпадает с scripts/eval_law_retrieval.py и "
            "scripts/eval_law_retrieval_dense.py (title-запросы, seed/sample). "
            "Mock/hash-эмбеддинги не используются."
        ),
    }
    if warning:
        payload["warning"] = warning

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    if args.report is not None:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(_build_report_md(payload), encoding="utf-8", newline="\n")

    print(f"provider:      sentence_transformers ({model_name})")
    print(f"device:        {device}")
    print(f"corpus_rows:   {len(rows)}")
    print(f"indexed_chunks:{len(chunk_ids)}")
    print(f"sample_size:   {payload['sample_size']} (seed {args.seed})")
    print(f"recall@1:      {payload['recall_at_1']:.3f}")
    print(f"recall@5:      {payload['recall_at_5']:.3f}")
    print(f"recall@10:     {payload['recall_at_10']:.3f}")
    print(f"MRR:           {payload['mrr']:.3f}")
    print(f"duration:      {duration:.2f}s")
    print(f"json:          {args.output}")
    if args.report is not None:
        print(f"report:        {args.report}")
    if warning:
        print(f"warning:       {warning}")
    return payload


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        run(args)
    except DenseGpuUnavailableError as exc:
        print(f"{UNAVAILABLE_PREFIX}{exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
