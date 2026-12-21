from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

# Deterministic holdout: sort by record id, take every Nth as eval holdout.
# Default N=10 gives ~10% holdout (78 of 777). Selection is reproducible for
# the same source file because it is based on sorted stable ids.
DEFAULT_HOLDOUT_EVERY = 10


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for line_no, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), start=1):
        stripped = line.strip()
        if not stripped:
            continue
        obj = json.loads(stripped)
        if not isinstance(obj, dict):
            raise ValueError(f"{path}:{line_no}: expected JSON object")
        records.append(obj)
    return records


def _write_jsonl(path: Path, records: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def _record_id(record: dict[str, Any]) -> str:
    value = record.get("id")
    if isinstance(value, str) and value:
        return value
    meta = record.get("meta")
    if isinstance(meta, dict):
        meta_id = meta.get("id")
        if isinstance(meta_id, str) and meta_id:
            return meta_id
    raise ValueError(f"record has no id: keys={sorted(record.keys())}")


def _to_finetune_record(rag_record: dict[str, Any]) -> dict[str, Any]:
    # Finetune format used by existing cpt_laws.jsonl: {meta: <full rag record>, text: <text>}.
    # Keep the full record as meta so source locator/id are preserved for contamination checks.
    return {"meta": rag_record, "text": rag_record["text"]}


def split_records(
    records: list[dict[str, Any]], *, holdout_every: int
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if holdout_every < 2:
        raise ValueError("holdout_every must be >= 2")
    ordered = sorted(records, key=_record_id)
    holdout: list[dict[str, Any]] = []
    train: list[dict[str, Any]] = []
    for index, record in enumerate(ordered):
        if index % holdout_every == 0:
            holdout.append(record)
        else:
            train.append(record)
    return train, holdout


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Deterministically split law corpus into disjoint train and eval holdout sets. "
            "Holdout is selected by sorted record id (every Nth)."
        )
    )
    parser.add_argument(
        "--source",
        type=Path,
        default=Path("../artifacts/corpus/official-unverified/rag/laws.jsonl"),
        help="Canonical RAG laws JSONL (source of truth, full metadata).",
    )
    parser.add_argument(
        "--train-out",
        type=Path,
        default=Path("../artifacts/corpus/official-unverified/finetune/cpt_laws.jsonl"),
        help="Output train JSONL (finetune format, excludes holdout).",
    )
    parser.add_argument(
        "--eval-out",
        type=Path,
        default=Path("../artifacts/corpus/official-unverified/eval/laws_holdout.jsonl"),
        help="Output eval holdout JSONL (RAG format, held out from training).",
    )
    parser.add_argument(
        "--holdout-every",
        type=int,
        default=DEFAULT_HOLDOUT_EVERY,
        help="Take every Nth sorted record as holdout (default: 10).",
    )
    args = parser.parse_args()

    source = args.source
    if not source.is_file():
        raise SystemExit(f"source not found: {source}")

    records = _load_jsonl(source)
    train, holdout = split_records(records, holdout_every=args.holdout_every)

    train_finetune = [_to_finetune_record(r) for r in train]
    _write_jsonl(args.train_out, train_finetune)
    _write_jsonl(args.eval_out, holdout)

    # Self-check: no id overlap
    train_ids = {_record_id(r["meta"]) for r in train_finetune}
    holdout_ids = {_record_id(r) for r in holdout}
    overlap = train_ids & holdout_ids
    if overlap:
        raise SystemExit(f"internal error: id overlap after split: {len(overlap)}")

    print(f"source={source} total={len(records)}")
    print(f"train={args.train_out} records={len(train_finetune)}")
    print(f"eval_holdout={args.eval_out} records={len(holdout)}")
    print(f"holdout_every={args.holdout_every} overlap_ids={len(overlap)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
