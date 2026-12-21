"""Собрать SFT-выборку из корпуса без выдумывания ответов.

Каждая пара «инструкция → ответ» строится так, чтобы ответ был
**дословной выдержкой из источника**. Модель не учится придумывать нормы
или факты: она учится находить и воспроизводить текст, который есть.

Вход — каталог корпуса (`rag/laws.jsonl`, `rag/practice.jsonl`).
Выход — JSONL с полями instruction/input/output/provenance.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _law_pairs(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    pairs: list[dict[str, Any]] = []
    for row in rows:
        code = str(row.get("code", ""))
        article = str(row.get("article", ""))
        text = str(row.get("text", "")).strip()
        if not code or not article or not text:
            continue
        source = row.get("source") or row.get("source_url") or ""
        pairs.append(
            {
                "instruction": "Приведи дословный текст указанной статьи кодекса.",
                "input": f"{code} РФ, статья {article}",
                "output": text,
                "provenance": {
                    "source": source,
                    "code": code,
                    "article": article,
                    "effective_from": row.get("effective_from"),
                    "edition": row.get("edition", ""),
                },
            }
        )
    return pairs


def _practice_pairs(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    pairs: list[dict[str, Any]] = []
    for row in rows:
        text = str(row.get("text", "")).strip()
        if not text:
            continue
        pairs.append(
            {
                "instruction": (
                    "Приведи дословно обезличенный текст судебного акта "
                    "из предоставленного корпуса."
                ),
                "input": f"Дело, {row.get('case_kind', 'не указано')}",
                "output": text,
                "provenance": {
                    "source": (row.get("source") or {}).get("file", ""),
                    "case_ref": row.get("case_ref", ""),
                    "pii_tokens": row.get("pii_tokens", []),
                },
            }
        )
    return pairs


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--limit", type=int, default=0, help="только первые N пар")
    args = parser.parse_args()

    laws = _law_pairs(_read_jsonl(args.corpus / "rag" / "laws.jsonl"))
    practice = _practice_pairs(_read_jsonl(args.corpus / "rag" / "practice.jsonl"))
    pairs = laws + practice
    if args.limit:
        pairs = pairs[: args.limit]
    if not pairs:
        raise SystemExit("в корпусе нет пар для обучения")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8") as handle:
        for pair in pairs:
            handle.write(json.dumps(pair, ensure_ascii=False) + "\n")
    print(f"пар: {len(pairs)} (нормы {len(laws)}, практика {len(practice)})")
    print(f"файл: {args.out.resolve()}")
    print("Ответы — дословные выдержки; придуманных норм и фактов нет.")


if __name__ == "__main__":
    main()
