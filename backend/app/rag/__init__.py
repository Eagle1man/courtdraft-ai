"""Слой RAG: векторное хранилище и поиск (Фаза 4)."""

from app.rag.judge_stats import (
    DISCLAIMER,
    JudgePracticeStats,
    judge_practice_stats,
)
from app.rag.practice import (
    PRACTICE_COLLECTION,
    PracticeHit,
    PracticeKind,
    format_practice_context,
    practice_context_for_case,
    search_practice,
)
from app.rag.retrieval import (
    BM25Index,
    Document,
    RetrievalResult,
    Retriever,
    reciprocal_rank_fusion,
    tokenize,
)
from app.rag.store import (
    CollectionName,
    IndexStats,
    SearchFilters,
    SearchResult,
    VectorStore,
    build_filter,
)

__all__ = [
    "BM25Index",
    "CollectionName",
    "DISCLAIMER",
    "Document",
    "IndexStats",
    "JudgePracticeStats",
    "PRACTICE_COLLECTION",
    "PracticeHit",
    "PracticeKind",
    "RetrievalResult",
    "Retriever",
    "SearchFilters",
    "SearchResult",
    "VectorStore",
    "build_filter",
    "format_practice_context",
    "judge_practice_stats",
    "practice_context_for_case",
    "reciprocal_rank_fusion",
    "search_practice",
    "tokenize",
]
