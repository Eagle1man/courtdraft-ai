"""Импорт векторов из Kaggle в Qdrant."""

from __future__ import annotations

import importlib.util
import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from qdrant_client import QdrantClient

from app.rag.store import CollectionName, VectorStore

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "import_vectors.py"


def _module() -> object:
    spec = importlib.util.spec_from_file_location("import_vectors", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


RECORDS = [
    {
        "chunk_id": "УК РФ:art105:000",
        "document_id": "УК РФ",
        "filename": "Статья 105. Убийство",
        "document_type": "LAW",
        "paragraph": 0,
        "text": "Убийство, то есть умышленное причинение смерти.",
        "effective_from": "2026-08-15",
        "effective_to": None,
    },
    {
        "chunk_id": "practice:p1:000",
        "document_id": "2-1/2026",
        "filename": "Практика, criminal",
        "document_type": "PRACTICE",
        "paragraph": 0,
        "text": "Обезличенное решение.",
        "court": "Верховный Суд РФ",
        "category": "criminal",
        "effective_from": None,
        "effective_to": None,
    },
]


class TestImportVectors:
    def test_metadata_maps_to_embedding(self) -> None:
        module = _module()
        emb = module.to_embedding(RECORDS[0], [0.1] * 1024)  # type: ignore[attr-defined]
        assert emb.chunk_id == "УК РФ:art105:000"
        assert emb.effective_from == date(2026, 8, 15)
        assert emb.document_type == "LAW"

    async def test_import_writes_both_collections(
        self, tmp_path: Path, monkeypatch: object
    ) -> None:
        module = _module()
        vectors = np.zeros((2, 1024), dtype="float32")
        vectors[0, 0] = 1.0
        vectors[1, 1] = 1.0
        vector_path = tmp_path / "vectors.npy"
        np.save(vector_path, vectors)
        records_path = tmp_path / "records.jsonl"
        records_path.write_text(
            "\n".join(json.dumps(item, ensure_ascii=False) for item in RECORDS) + "\n",
            encoding="utf-8",
        )

        store = VectorStore(QdrantClient(":memory:"), dimension=1024)
        monkeypatch.setattr(module, "get_store", lambda cfg: store)  # type: ignore[attr-defined]
        args = SimpleNamespace(vectors=vector_path, records=records_path)

        await module.run(args)  # type: ignore[attr-defined]

        assert store.stats(CollectionName.LAWS.value).points == 1
        assert store.stats(CollectionName.CASES.value).points == 1
        hits = store.search(CollectionName.LAWS.value, vectors[0], limit=1)
        assert hits[0].embedding.effective_from == date(2026, 8, 15)

    async def test_mismatched_files_refused(self, tmp_path: Path) -> None:
        module = _module()
        vector_path = tmp_path / "vectors.npy"
        np.save(vector_path, np.zeros((1, 1024), dtype="float32"))
        records_path = tmp_path / "records.jsonl"
        records_path.write_text(
            json.dumps(RECORDS[0], ensure_ascii=False) + "\n"
            + json.dumps(RECORDS[1], ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        args = SimpleNamespace(vectors=vector_path, records=records_path)
        try:
            await module.run(args)  # type: ignore[attr-defined]
        except SystemExit as exc:
            assert "не пара" in str(exc)
        else:
            raise AssertionError("неверное соответствие файлов должно отклоняться")
