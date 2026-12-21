"""Сравнить векторный RAG и локальный PageIndex на одном корпусе.

Обе системы получают одинаковые вопросы и одинаковые тексты. Метрика
простая и честная: есть ли в топе точная ссылка на ожидаемую статью.
Никаких «98% accuracy» из чужих бенчмарков.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from qdrant_client import QdrantClient  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.embeddings.base import Embedding  # noqa: E402
from app.embeddings.local import HashEmbeddingProvider  # noqa: E402
from app.pageindex.models import Document  # noqa: E402
from app.pageindex.search import search_sync  # noqa: E402
from app.rag.laws import cite, search_laws  # noqa: E402
from app.rag.store import CollectionName, VectorStore  # noqa: E402


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _questions(rows: list[dict[str, Any]], limit: int) -> list[dict[str, str]]:
    picked = rows[:limit]
    return [
        {
            "query": f"{row['code']} статья {row['article']} {row.get('title', '')}",
            "code": str(row["code"]),
            "article": str(row["article"]),
        }
        for row in picked
    ]


async def _vector_hits(
    rows: list[dict[str, Any]],
    questions: list[dict[str, str]],
    provider: HashEmbeddingProvider,
    top_k: int,
) -> dict[str, int]:
    store = VectorStore(QdrantClient(":memory:"), dimension=provider.dimension)
    store.ensure_collection(CollectionName.LAWS.value)
    vectors = await provider.embed([str(row.get("text", "")) for row in rows])
    points = [
        Embedding(
            vector=vector,
            chunk_id=f"{row['code']}:art{row['article']}:0",
            document_id=str(row["code"]),
            filename=f"Статья {row['article']}. {row.get('title', '')}",
            document_type="LAW",
            text=str(row.get("text", "")),
        )
        for row, vector in zip(rows, vectors, strict=True)
    ]
    store.upsert(CollectionName.LAWS.value, points)

    found = 0
    for question in questions:
        results = await search_laws(store, provider, question["query"], top_k=top_k)
        if any(
            question["article"] in cite(item)
            for item in results
        ):
            found += 1
    return {"checked": len(questions), "found": found}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--top-k", type=int, default=5)
    args = parser.parse_args()

    settings = get_settings()
    laws = _read_jsonl(args.corpus / "rag" / "laws.jsonl")
    practice = _read_jsonl(args.corpus / "rag" / "practice.jsonl")
    if not laws:
        raise SystemExit("в корпусе нет норм")

    questions = _questions(laws, args.limit)
    documents = [
        Document(
            document_id=f"{row['code']}:{row['article']}",
            name=f"{row['code']} статья {row['article']}. {row.get('title', '')}",
            text=str(row.get("text", "")),
        )
        for row in laws
    ]
    documents.extend(
        Document(
            document_id=str(row.get("id", f"practice-{index}")),
            name=f"Практика {row.get('case_kind', '')}",
            text=str(row.get("text", "")),
        )
        for index, row in enumerate(practice)
    )

    vector = asyncio.run(
        _vector_hits(laws, questions, HashEmbeddingProvider(settings.embedding_dim), args.top_k)
    )
    pageindex_found = 0
    for question in questions:
        hits, _steps = search_sync(question["query"], documents, top_k=args.top_k)
        if any(question["article"] in hit.title for hit in hits):
            pageindex_found += 1

    report = {
        "format": "courtdraft-retrieval-comparison/v1",
        "built_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "corpus": str(args.corpus.resolve()),
        "questions": len(questions),
        "top_k": args.top_k,
        "vector_hash": vector,
        "pageindex": {"checked": len(questions), "found": pageindex_found},
        "note": (
            "Хеш-эмбеддинги лексические, не семантические; "
            "PageIndex здесь работает без LLM (детерминированная навигация)."
        ),
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"вопросов: {len(questions)}")
    print(f"векторный hash: {vector['found']}/{vector['checked']}")
    print(f"PageIndex:      {pageindex_found}/{len(questions)}")
    print(f"отчёт: {args.out.resolve()}")


if __name__ == "__main__":
    main()
