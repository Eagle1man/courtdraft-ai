"""Build contrastive training pairs from a JSONL corpus.

Input: JSONL objects with at least `text`. Optional: `title`, `code`, `article`.
Output: JSONL with `query`, `positive`.

No PII handling here; caller must ensure corpus is legally clean.
"""

from __future__ import annotations

import argparse
import json
import random
from pathlib import Path
from typing import Any


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            obj = json.loads(line)
            if isinstance(obj, dict):
                rows.append(obj)
    return rows


def _make_query(row: dict[str, Any]) -> str:
    code = str(row.get("code") or "").strip()
    article = str(row.get("article") or "").strip()
    title = str(row.get("title") or "").strip()
    parts = [p for p in [code, f"ст. {article}" if article else "", title] if p]
    if parts:
        return " ".join(parts)
    text = str(row.get("text") or "").strip()
    return text[:120]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--eval-out", required=True)
    parser.add_argument("--eval-ratio", type=float, default=0.1)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--max-text-chars", type=int, default=2000)
    args = parser.parse_args()

    rows = _load_jsonl(Path(args.input))
    pairs: list[dict[str, str]] = []
    for row in rows:
        text = str(row.get("text") or "").strip()
        if len(text) < 30:
            continue
        query = _make_query(row)
        if not query:
            continue
        pairs.append({"query": query, "positive": text[: args.max_text_chars]})

    rng = random.Random(args.seed)
    rng.shuffle(pairs)
    cut = max(1, int(len(pairs) * (1 - args.eval_ratio)))
    train, eval_rows = pairs[:cut], pairs[cut:]

    for path_str, items in [(args.out, train), (args.eval_out, eval_rows)]:
        path = Path(path_str)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8", newline="\n") as f:
            for item in items:
                f.write(json.dumps(item, ensure_ascii=False) + "\n")

    print(f"pairs={len(pairs)} train={len(train)} eval={len(eval_rows)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
