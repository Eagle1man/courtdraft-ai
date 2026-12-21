"""Сравнение одного каскада и двухступенчатого поиска на корпусе УК/УПК.

Запросы строятся детерминированно из того же corpus (`rag/laws.jsonl`),
поэтому бейзлайн и rerank измеряются на ОДИНАКОВЫХ вопросах. Никакие
эталоны A25 и фикстуры не меняются.

    QDRANT_PATH=data/qdrant/eval-civil RERANK_ENABLED=false \
      python scripts/eval_rerank.py --corpus ../data/corpus/merged --limit 100
    QDRANT_PATH=data/qdrant/eval-civil RERANK_ENABLED=true \
      RERANK_MODEL=qwen2.5:1.5b \
      python scripts/eval_rerank.py --corpus ../data/corpus/merged --limit 100
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import statistics
import sys
import time
from pathlib import Path
from typing import Any

_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.config import get_settings  # noqa: E402
from app.embeddings import build_embedding_provider  # noqa: E402
from app.rag.laws import search_laws  # noqa: E402
from app.rag.store import VectorStore  # noqa: E402

_ARTICLE = re.compile(r"Статья\s+(\d+(?:\.\d+)?)")


def _rows(path: Path, limit: int) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        item = json.loads(line)
        rows.append(
            {
                "query": f"{item['code']} статья {item['article']} {item.get('title', '')}",
                "code": str(item["code"]),
                "article": str(item["article"]),
            }
        )
        if len(rows) >= limit:
            break
    return rows


async def _measure(
    rows: list[dict[str, str]], *, top_k: int
) -> dict[str, Any]:
    cfg = get_settings()
    store = VectorStore.from_settings(cfg)
    embedder = build_embedding_provider(cfg)
    latencies: list[float] = []
    at1 = at3 = atk = 0
    reciprocal = 0.0
    try:
        for row in rows:
            started = time.monotonic()
            results = await search_laws(store, embedder, row["query"], top_k=top_k, rerank=True)
            latencies.append((time.monotonic() - started) * 1000)
            found: list[str] = []
            for item in results:
                match = _ARTICLE.search(item.embedding.filename or "")
                article = match.group(1) if match else ""
                if item.embedding.document_id != row["code"]:
                    article = ""
                found.append(article)
            expected = row["article"]
            if found and found[0] == expected:
                at1 += 1
            if expected in found[:3]:
                at3 += 1
            if expected in found:
                atk += 1
                reciprocal += 1.0 / (found.index(expected) + 1)
    finally:
        store.client.close()

    total = len(rows)
    ordered = sorted(latencies)
    p95_index = min(len(ordered) - 1, int(len(ordered) * 0.95))
    return {
        "queries": total,
        "recall@1": round(at1 / total, 3),
        "recall@3": round(at3 / total, 3),
        f"recall@{top_k}": round(atk / total, 3),
        "mrr": round(reciprocal / total, 3),
        "p50_ms": round(statistics.median(ordered), 1),
        "p95_ms": round(ordered[p95_index], 1),
        "rerank_enabled": cfg.rerank_enabled,
        "rerank_model": cfg.rerank_model if cfg.rerank_enabled else "",
    }


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, required=True)
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()

    rows = _rows(args.corpus / "rag" / "laws.jsonl", args.limit)
    print(f"запросов: {len(rows)}", flush=True)

    os.environ["RERANK_ENABLED"] = "false"
    get_settings.cache_clear()
    baseline = await _measure(rows, top_k=args.top_k)
    print("baseline:", json.dumps(baseline, ensure_ascii=False), flush=True)

    os.environ["RERANK_ENABLED"] = "true"
    get_settings.cache_clear()
    reranked = await _measure(rows, top_k=args.top_k)
    print("rerank:  ", json.dumps(reranked, ensure_ascii=False), flush=True)

    delta5 = reranked[f"recall@{args.top_k}"] - baseline[f"recall@{args.top_k}"]
    delta_mrr = reranked["mrr"] - baseline["mrr"]
    print(
        f"delta recall@{args.top_k}: {delta5:+.3f}, delta MRR: {delta_mrr:+.3f}",
        flush=True,
    )
    passed = (
        delta5 >= 0.03
        and delta_mrr >= 0.03
        and reranked["p95_ms"] <= 3000
    )
    print("критерий +3 п.п.:", "PASS" if passed else "FAIL", flush=True)

    if args.out:
        payload = {
            "baseline": baseline,
            "rerank": reranked,
            "delta_recall": delta5,
            "delta_mrr": delta_mrr,
            "passed": passed,
        }
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )


if __name__ == "__main__":
    asyncio.run(main())
