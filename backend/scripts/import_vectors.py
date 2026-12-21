"""Импорт готовых эмбеддингов корпуса в Qdrant.

Векторы считаются на GPU в Kaggle (`scripts/embed_corpus` в ноутбуке)
и приходят файлами `vectors.npy` + `records.jsonl`. chunk_id в записях
совпадает с локальным индексом, поэтому повторный импорт идемпотентен.

Пример:
    QDRANT_MODE=local QDRANT_PATH=data/qdrant/civil \
      python scripts/import_vectors.py \
      --vectors ../artifacts/vectors.npy \
      --records ../artifacts/records.jsonl
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Any

_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

import numpy as np  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.embeddings.base import Embedding  # noqa: E402
from app.rag.shared import get_store  # noqa: E402
from app.rag.store import CollectionName  # noqa: E402


def _date(value: Any) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def read_records(path: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def to_embedding(record: dict[str, Any], vector: Sequence[float]) -> Embedding:
    return Embedding(
        vector=[float(value) for value in vector],
        chunk_id=str(record["chunk_id"]),
        document_id=str(record.get("document_id") or ""),
        filename=str(record.get("filename") or ""),
        document_type=str(record.get("document_type") or ""),
        page=record.get("page"),
        paragraph=record.get("paragraph"),
        character_start=record.get("character_start"),
        character_end=record.get("character_end"),
        text=str(record.get("text") or ""),
        court=record.get("court"),
        category=record.get("category"),
        effective_from=_date(record.get("effective_from")),
        effective_to=_date(record.get("effective_to")),
    )


async def run(args: argparse.Namespace) -> None:
    settings = get_settings()
    records = read_records(args.records)
    vectors = np.load(args.vectors, allow_pickle=False)
    if len(records) != len(vectors):
        raise SystemExit(
            f"записей {len(records)}, векторов {len(vectors)} — файлы не пара"
        )
    if vectors.ndim != 2 or vectors.shape[1] != settings.embedding_dim:
        raise SystemExit(
            f"размерность векторов {vectors.shape}, ожидалось {settings.embedding_dim}"
        )

    laws: list[Embedding] = []
    practice: list[Embedding] = []
    for record, vector in zip(records, vectors, strict=True):
        embedding = to_embedding(record, vector)
        if embedding.document_type == "LAW":
            laws.append(embedding)
        elif embedding.document_type == "PRACTICE":
            practice.append(embedding)

    store = get_store(settings)
    written_laws = store.upsert(CollectionName.LAWS.value, laws)
    written_practice = store.upsert(CollectionName.CASES.value, practice)

    print(f"норм: {written_laws}/{len(laws)}")
    print(f"практика: {written_practice}/{len(practice)}")
    print(
        "в индексе:",
        store.stats(CollectionName.LAWS.value).points,
        "норм,",
        store.stats(CollectionName.CASES.value).points,
        "пассажей практики",
    )
    if written_laws != len(laws) or written_practice != len(practice):
        raise SystemExit("часть векторов не записана — индекс неполный")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vectors", type=Path, required=True)
    parser.add_argument("--records", type=Path, required=True)
    asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    main()
