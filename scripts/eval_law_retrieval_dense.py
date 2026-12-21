"""Воспроизводимый замер DENSE-поиска норм тем же протоколом, что и BM25.

Использует EmbeddingProvider приложения (app.embeddings), а не прямой HTTP к Ollama.
Если провайдер в режиме mock или недоступен, скрипт завершается с кодом != 0
и явным сообщением "dense-поиск недоступен: <причина>" и не выдаёт mock-метрики.

Протокол (совпадает с scripts/eval_law_retrieval.py):
- корпус: artifacts/corpus/official-unverified/rag/laws.jsonl
- запросы: title статей из корпуса (без пустых), детерминированная выборка
- seed=42, sample_size=300
- метрики: recall@1/5/10, MRR

Запуск из корня проекта:
    D:\\courtdraft-ai\\backend\\.venv\\Scripts\\python.exe scripts\\eval_law_retrieval_dense.py
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import random
import sys
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
_BACKEND_DIR = _PROJECT_ROOT / "backend"
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.config import get_settings  # noqa: E402
from app.datasets.law_corpus import LawArticle, chunk_article  # noqa: E402
from app.embeddings import build_embedding_provider  # noqa: E402
from app.embeddings.base import EmbeddingProvider, EmbeddingStatus  # noqa: E402

DEFAULT_CORPUS = (
    _PROJECT_ROOT
    / "artifacts"
    / "corpus"
    / "official-unverified"
    / "rag"
    / "laws.jsonl"
)
DEFAULT_PRIMARY_OUTPUT = _PROJECT_ROOT / "artifacts" / "retrieval_eval_dense.json"
DEFAULT_REPORT_OUTPUT = _PROJECT_ROOT / "artifacts" / "retrieval_eval_dense_report.md"
DEFAULT_SAMPLE_SIZE = 300
DEFAULT_SEED = 42
TOP_K = 10
# Те же параметры чанкинга, что в scripts/eval_law_retrieval.py и rebuild_laws_index.py.
CHUNK_MAX_CHARS = 1200
CHUNK_OVERLAP = 150
UNAVAILABLE_PREFIX = "dense-поиск недоступен: "


class DenseUnavailableError(RuntimeError):
    """Dense-поиск нельзя честно выполнить (mock или провайдер недоступен)."""


def load_corpus(path: Path) -> list[dict[str, Any]]:
    """Прочитать JSONL корпуса; битая строка — явная ошибка."""
    if not path.exists():
        raise FileNotFoundError(f"corpus not found: {path}")
    rows: list[dict[str, Any]] = []
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"broken corpus line {line_no}: {exc.msg}") from exc
        if not isinstance(obj, dict):
            raise TypeError(f"broken corpus line {line_no}: expected object")
        for key in ("code", "article", "text"):
            if key not in obj:
                raise ValueError(f"broken corpus line {line_no}: missing {key!r}")
        rows.append(obj)
    return rows


def build_chunk_index(
    rows: Sequence[dict[str, Any]],
) -> tuple[list[str], list[str], dict[str, tuple[str, str]], set[tuple[str, str]]]:
    """Построить список чанков для dense-индекса.

    Возвращает (chunk_ids, texts, chunk_meta, indexed_articles).
    chunk_meta: chunk_id -> (code, article).
    """
    chunk_ids: list[str] = []
    texts: list[str] = []
    chunk_meta: dict[str, tuple[str, str]] = {}
    indexed_articles: set[tuple[str, str]] = set()

    for row in rows:
        code = str(row.get("code", "")).strip()
        article_number = str(row.get("article", "")).strip()
        article = LawArticle(
            number=article_number,
            title=str(row.get("title", "")).strip(),
            text=str(row.get("text", "")),
            part=str(row.get("part", "")).strip(),
        )
        for chunk in chunk_article(
            article,
            code=code,
            max_chars=CHUNK_MAX_CHARS,
            overlap=CHUNK_OVERLAP,
        ):
            chunk_ids.append(chunk.chunk_id)
            texts.append(chunk.text)
            chunk_meta[chunk.chunk_id] = (chunk.code, chunk.article)
            indexed_articles.add((chunk.code, chunk.article))
    return chunk_ids, texts, chunk_meta, indexed_articles


async def ensure_dense_provider(provider: EmbeddingProvider) -> None:
    """Проверить, что провайдер даёт реальный dense-режим, а не mock/fallback."""
    if provider.name == "mock" or provider.status == EmbeddingStatus.MOCK:
        raise DenseUnavailableError(
            f"провайдер эмбеддингов в режиме mock (provider={provider.name})"
        )
    if provider.name == "hash-fallback":
        raise DenseUnavailableError(
            f"используется fallback-провайдер ({provider.name}), а не dense-модель"
        )

    healthy = await provider.health()
    if not healthy:
        raise DenseUnavailableError(
            f"провайдер {provider.name} недоступен (health check не пройден; "
            f"проверьте Ollama/модель эмбеддингов и настройки embedding_provider)"
        )

    probe = await provider.embed(["проверка доступности dense-поиска"])
    if len(probe) != 1 or not probe[0]:
        raise DenseUnavailableError(
            f"провайдер {provider.name} вернул пустой эмбеддинг при пробном запросе"
        )
    if len(probe[0]) != provider.dimension:
        raise DenseUnavailableError(
            f"провайдер {provider.name} вернул эмбеддинг неверной размерности "
            f"({len(probe[0])} != {provider.dimension})"
        )


def _cosine_similarity(left: Sequence[float], right: Sequence[float]) -> float:
    if len(left) != len(right) or not left:
        return 0.0
    dot = 0.0
    left_norm = 0.0
    right_norm = 0.0
    for lval, rval in zip(left, right, strict=True):
        dot += lval * rval
        left_norm += lval * lval
        right_norm += rval * rval
    if left_norm <= 0.0 or right_norm <= 0.0:
        return 0.0
    return dot / (math.sqrt(left_norm) * math.sqrt(right_norm))


def _rank_dense(
    query_vector: Sequence[float],
    chunk_ids: Sequence[str],
    chunk_vectors: Sequence[Sequence[float]],
    chunk_meta: dict[str, tuple[str, str]],
    expected_code: str,
    expected_article: str,
    *,
    top_k: int = TOP_K,
) -> int:
    scored: list[tuple[float, str]] = []
    for chunk_id, vector in zip(chunk_ids, chunk_vectors, strict=True):
        score = _cosine_similarity(query_vector, vector)
        scored.append((score, chunk_id))
    scored.sort(key=lambda item: (-item[0], item[1]))
    for rank, (_score, chunk_id) in enumerate(scored[:top_k], start=1):
        ref = chunk_meta.get(chunk_id)
        if ref == (expected_code, expected_article):
            return rank
    return 0


def _metrics(ranks: Sequence[int]) -> dict[str, Any]:
    total = len(ranks)
    if total == 0:
        return {
            "sample_size": 0,
            "recall_at_1": 0.0,
            "recall_at_5": 0.0,
            "recall_at_10": 0.0,
            "mrr": 0.0,
            "found_count": 0,
        }
    hits = {k: sum(1 for rank in ranks if rank and rank <= k) for k in (1, 5, 10)}
    rr_sum = sum(1.0 / rank for rank in ranks if rank)
    return {
        "sample_size": total,
        "recall_at_1": round(hits[1] / total, 6),
        "recall_at_5": round(hits[5] / total, 6),
        "recall_at_10": round(hits[10] / total, 6),
        "mrr": round(rr_sum / total, 6),
        "found_count": sum(1 for rank in ranks if rank),
    }


def _by_code(
    samples: Sequence[dict[str, Any]],
    ranks: Sequence[int],
) -> dict[str, dict[str, Any]]:
    grouped: dict[str, list[int]] = {}
    for row, rank in zip(samples, ranks, strict=True):
        grouped.setdefault(str(row.get("code", "")), []).append(rank)
    return {code: _metrics(grouped[code]) for code in sorted(grouped)}


def _sample_pool(
    rows: Sequence[dict[str, Any]], indexed: set[tuple[str, str]]
) -> list[dict[str, Any]]:
    """Только статьи с непустым title и хотя бы одним чанком в индексе."""
    return [
        row
        for row in rows
        if str(row.get("title", "")).strip()
        and (str(row.get("code", "")).strip(), str(row.get("article", "")).strip()) in indexed
    ]


async def embed_texts(
    provider: EmbeddingProvider,
    texts: Sequence[str],
    *,
    batch_size: int,
    label: str,
) -> list[list[float]]:
    """Эмбеддить тексты батчами через EmbeddingProvider приложения."""
    vectors: list[list[float]] = []
    total = len(texts)
    step = max(1, batch_size)
    for start in range(0, total, step):
        batch = list(texts[start : start + step])
        batch_vectors = await provider.embed(batch)
        if len(batch_vectors) != len(batch):
            raise RuntimeError(
                f"провайдер {provider.name} вернул {len(batch_vectors)} векторов "
                f"для {len(batch)} текстов"
            )
        vectors.extend(batch_vectors)
        done = min(start + step, total)
        print(f"{label}: {done}/{total}", file=sys.stderr)
    return vectors


def evaluate_dense(
    *,
    rows: Sequence[dict[str, Any]],
    chunk_ids: Sequence[str],
    chunk_vectors: Sequence[Sequence[float]],
    chunk_meta: dict[str, tuple[str, str]],
    indexed: set[tuple[str, str]],
    query_vectors: Sequence[Sequence[float]],
    sample: Sequence[dict[str, Any]],
    seed: int,
) -> dict[str, Any]:
    """Посчитать метрики dense-поиска по заранее вычисленным векторам."""
    ranks: list[int] = []
    for row, query_vector in zip(sample, query_vectors, strict=True):
        code = str(row["code"]).strip()
        article = str(row["article"]).strip()
        ranks.append(
            _rank_dense(
                query_vector,
                chunk_ids,
                chunk_vectors,
                chunk_meta,
                code,
                article,
            )
        )
    metrics = _metrics(ranks)
    return {
        **metrics,
        "seed": seed,
        "pool_size": len(_sample_pool(rows, indexed)),
        "by_code": _by_code(sample, ranks),
    }


def _build_report_md(payload: dict[str, Any]) -> str:
    corpus_line = (
        f"- Корпус: `{payload['corpus']}` "
        f"({payload['corpus_rows']} статей, {payload['indexed_chunks']} чанков)\n"
    )
    return (
        "# Замер dense-поиска норм (retrieval eval)\n\n"
        f"- Дата: {payload['date']}\n"
        f"- Режим: `{payload['mode']}`\n"
        f"- Провайдер эмбеддингов: `{payload['provider']}`\n"
        f"- Модель эмбеддингов: `{payload['embedding_model']}`\n"
        f"{corpus_line}"
        f"- Выборка: {payload['sample_size']} (seed {payload['seed']})\n"
        f"- Длительность: {payload['duration_sec']} с\n\n"
        "## Методика\n\n"
        "1. Корпус `laws.jsonl` разбит на чанки `chunk_article(max_chars=1200, overlap=150)` — "
        "как в `scripts/eval_law_retrieval.py`.\n"
        "2. Эмбеддинги получены через `EmbeddingProvider` приложения (`app.embeddings`), "
        "без прямых HTTP-вызовов к Ollama из скрипта.\n"
        "3. Запросы — title статей из корпуса; выборка детерминированная "
        "(`random.Random(seed).sample`).\n"
        "4. Dense-поиск: косинусная близость query-вектора к векторам чанков; "
        "релевантен чанк той же пары `(code, article)`.\n"
        "5. Метрики: `recall@k` — доля запросов, где релевантная статья в top-k; "
        "`MRR` — средний обратный ранг первого релевантного.\n\n"
        "## Результаты\n\n"
        "| Метрика | Значение |\n|---|---:|\n"
        f"| recall@1 | {payload['recall_at_1']:.3f} |\n"
        f"| recall@5 | {payload['recall_at_5']:.3f} |\n"
        f"| recall@10 | {payload['recall_at_10']:.3f} |\n"
        f"| MRR | {payload['mrr']:.3f} |\n\n"
        "## Ограничения\n\n"
        "- Замер использует только dense-поиск (без BM25 и без RRF), "
        "чтобы отделить вклад эмбеддингов.\n"
        "- Запросы — заголовки статей из того же корпуса, это проверка self-retrieval, "
        "а не пользовательские формулировки.\n"
        "- Mock/fallback-провайдер не считается dense-замером: скрипт завершается ошибкой.\n\n"
        "## Воспроизведение\n\n"
        "```powershell\n"
        "$env:PYTHONUTF8=1\n"
        "D:\\\\courtdraft-ai\\\\backend\\\\.venv\\\\Scripts\\\\python.exe "
        "scripts\\\\eval_law_retrieval_dense.py "
        f"--sample-size {payload['sample_size']} --seed {payload['seed']}\n"
        "```\n"
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    parser.add_argument("--sample-size", type=int, default=DEFAULT_SAMPLE_SIZE)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--output", type=Path, default=DEFAULT_PRIMARY_OUTPUT)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT_OUTPUT)
    parser.add_argument("--batch-size", type=int, default=32, help="Размер батча для embed()")
    return parser


async def run(args: argparse.Namespace) -> dict[str, Any]:
    settings = get_settings()
    provider = build_embedding_provider(settings)
    await ensure_dense_provider(provider)

    started = time.perf_counter()
    rows = load_corpus(args.corpus)
    chunk_ids, texts, chunk_meta, indexed = build_chunk_index(rows)

    pool = _sample_pool(rows, indexed)
    if args.sample_size > len(pool):
        raise ValueError(f"sample_size {args.sample_size} > доступный пул {len(pool)}")
    sample = random.Random(args.seed).sample(pool, args.sample_size)  # noqa: S311
    queries = [str(row["title"]).strip() for row in sample]

    print(
        f"provider: {provider.name} | corpus_rows={len(rows)} | chunks={len(chunk_ids)} | "
        f"sample={len(sample)} | seed={args.seed}",
        file=sys.stderr,
    )
    chunk_vectors = await embed_texts(
        provider, texts, batch_size=args.batch_size, label="embed corpus"
    )
    query_vectors = await embed_texts(
        provider, queries, batch_size=args.batch_size, label="embed queries"
    )

    primary = evaluate_dense(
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
    payload: dict[str, Any] = {
        "date": datetime.now(UTC).isoformat(timespec="seconds"),
        "mode": "dense_embedding",
        "provider": provider.name,
        "embedding_model": settings.embedding_model,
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
            "Dense-поиск по косинусной близости эмбеддингов, полученных через EmbeddingProvider "
            "приложения. Протокол выборки совпадает с scripts/eval_law_retrieval.py "
            "(title-запросы, seed/sample). Mock/fallback режим не считается dense-замером."
        ),
    }

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    if args.report is not None:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(_build_report_md(payload), encoding="utf-8", newline="\n")

    print(f"provider:      {provider.name} ({settings.embedding_model})")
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
    return payload


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        asyncio.run(run(args))
    except DenseUnavailableError as exc:
        print(f"{UNAVAILABLE_PREFIX}{exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
