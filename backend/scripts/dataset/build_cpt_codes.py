"""Собрать CPT-корпус из локальных текстов кодексов (детерминированно).

Источники: backend/data/laws/sources/{gk,gpk,apk}_rf.jsonl + snapshot
provisions.jsonl. Ничего не выдумывается: каждая запись хранит source и
edition/ provenance. Корпус уходит вне git (указать --out).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SOURCES = ROOT / "data" / "laws" / "sources"
SNAPSHOTS = ROOT / "data" / "laws" / "snapshots"

CODE_FILES = {
    "gk_rf.jsonl": "ГК РФ",
    "gpk_rf.jsonl": "ГПК РФ",
    "apk_rf.jsonl": "АПК РФ",
}


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8-sig") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return rows


def _from_sources() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for filename, label in CODE_FILES.items():
        path = SOURCES / filename
        if not path.exists():
            continue
        for row in _load_jsonl(path):
            text = str(row.get("text") or "").strip()
            if len(text) < 40:
                continue
            article = str(row.get("article") or "").strip()
            part = str(row.get("part") or "").strip()
            header = f"{label} ст. {article}" + (f" ч. {part}" if part else "")
            out.append(
                {
                    "text": f"{header}\n{text}",
                    "source": f"backend/data/laws/sources/{filename}",
                    "code": label,
                    "article": article,
                    "edition": str(row.get("edition") or ""),
                }
            )
    return out


def _from_snapshots(limit: int = 4000) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for path in sorted(SNAPSHOTS.glob("*/provisions.jsonl"))[:8]:
        for row in _load_jsonl(path)[:600]:
            text = str(row.get("text") or "").strip()
            if len(text) < 60:
                continue
            out.append(
                {
                    "text": text[:8000],
                    "source": str(path.relative_to(ROOT)),
                    "code": str(row.get("code") or ""),
                    "edition": str(row.get("edition") or ""),
                }
            )
            if len(out) >= limit:
                return out
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True, help="каталог вне git")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    rows = _from_sources() + _from_snapshots()
    target = args.out / "cpt_codes.jsonl"
    with target.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")

    manifest = {
        "kind": "cpt_codes_v1",
        "records": len(rows),
        "sources": sorted({r["source"] for r in rows}),
        "note": (
            " Тексты НПА; перепроверять редакции и даты вступления "
            "перед использованием как verified"
        ),
    }
    (args.out / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"WROTE {target}: {len(rows)} records", flush=True)


if __name__ == "__main__":
    main()
