"""Пересортировка результатов после dense+BM25+RRF."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

from app.rag.store import SearchResult
from app.rerank.provider import RerankProvider


async def rerank_results(
    query: str,
    results: Sequence[SearchResult],
    provider: RerankProvider,
    *,
    candidates: int = 30,
    max_chars: int = 800,
) -> list[SearchResult]:
    """Оценить первые `candidates`, остальные оставить в конце без изменений."""
    if len(results) < 2:
        return list(results)
    pool = list(results[:candidates])
    rest = list(results[candidates:])
    texts = [(item.embedding.text or "")[:max_chars] for item in pool]
    try:
        scores = await provider.score(query, texts)
    except Exception:  # noqa: BLE001
        # Rerank — улучшение, а не гейт: при отказе модели сохраняем RRF-порядок.
        return list(results)
    if len(scores) != len(pool):
        return list(results)

    ranked = sorted(zip(pool, scores, strict=True), key=lambda pair: -pair[1])
    output = [
        replace(item, score=float(score), collection=f"{item.collection}+rerank")
        for item, score in ranked
    ]
    return [*output, *rest]
