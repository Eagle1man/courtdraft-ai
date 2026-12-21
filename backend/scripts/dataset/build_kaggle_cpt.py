"""Подготовить train/val для Kaggle QLoRA из локального CPT-корпуса.

Разбиение детерминированное по sha256(CODE|article), чтобы один и тот же
 текст не попал и в train, и в val.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--val-ratio", type=float, default=0.05)
    args = ap.parse_args()

    rows = []
    with args.src.open("r", encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                rows.append(json.loads(line))

    train, val = [], []
    for row in rows:
        key = f"{row.get('code','')}|{row.get('article','')}".encode()
        bucket = int.from_bytes(hashlib.sha256(key).digest()[:4], "big") % 100
        target = val if bucket < int(args.val_ratio * 100) else train
        target.append({"text": row["text"]})

    args.out.mkdir(parents=True, exist_ok=True)
    for name, data in (("train.jsonl", train), ("val.jsonl", val)):
        with (args.out / name).open("w", encoding="utf-8") as fh:
            for row in data:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")

    manifest = {
        "kind": "cpt_codes_for_qlora",
        "train": len(train),
        "val": len(val),
        "val_rule": "sha256(code|article) % 100 < 5",
        "source": str(args.src),
    }
    (args.out / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"WROTE train={len(train)} val={len(val)}", flush=True)


if __name__ == "__main__":
    main()
