from __future__ import annotations

import argparse
import json
from pathlib import Path

from qdrant_client import QdrantClient

from app.embeddings.mock import MockEmbeddingProvider
from app.rag.store import CollectionName, VectorStore
from scripts.import_practice import run_import

DIM = 16
COLLECTION = CollectionName.CASES.value


def make_store() -> VectorStore:
    return VectorStore(QdrantClient(":memory:"), dimension=DIM)


def make_args(tmp_path: Path, **overrides: object) -> argparse.Namespace:
    defaults: dict[str, object] = {
        "input": None,
        "bundle": None,
        "dry_run": False,
        "report": None,
        "collection": COLLECTION,
        "limit": None,
        "allow_host": ["sudact.ru"],
    }
    defaults.update(overrides)
    return argparse.Namespace(**defaults)


def write_json(path: Path, payload: object) -> Path:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def bundle_payload(items: list[dict[str, object]]) -> dict[str, object]:
    return {
        "package_id": "pkg_week_2026-W50",
        "generated_at": "2026-12-10T10:00:00+00:00",
        "norms": [],
        "practice": items,
        "templates": [],
    }


def practice_item(**overrides: object) -> dict[str, object]:
    record: dict[str, object] = {
        "doc_ref": "docs_00001",
        "content_hash": "a" * 64,
        "title": "Определение суда по делу № 2-1/2024",
        "text": "Суд отказал в удовлетворении требований.",
        "source_url": "https://sudact.ru/regular/doc/1/",
        "court": "Районный суд города N",
        "instance": "первая инстанция",
        "date": "2024-03-12",
        "level": "районный",
        "trust": "official",
        "articles": ["ст. 333 ГК РФ"],
        "region": "Республика Татарстан",
    }
    record.update(overrides)
    return record


async def test_bundle_case_no_used_as_case_ref(tmp_path: Path) -> None:
    bundle = bundle_payload([practice_item(case_no="2-1/2024")])
    store = make_store()
    report = await run_import(
        make_args(tmp_path, bundle=write_json(tmp_path / "pkg.knowledge.json", bundle)),
        store=store,
        embedder=MockEmbeddingProvider(DIM),
    )

    assert report.imported == 1
    assert report.rejected == 0
    payloads = store.scroll_payloads(COLLECTION)
    assert len(payloads) == 1
    assert payloads[0]["case_ref"] == "2-1/2024"
    assert payloads[0]["document_id"] == "2-1/2024"


async def test_bundle_without_case_no_falls_back_to_doc_ref(tmp_path: Path) -> None:
    bundle = bundle_payload([practice_item()])  # no case_no
    store = make_store()
    report = await run_import(
        make_args(tmp_path, bundle=write_json(tmp_path / "pkg.knowledge.json", bundle)),
        store=store,
        embedder=MockEmbeddingProvider(DIM),
    )

    assert report.imported == 1
    payloads = store.scroll_payloads(COLLECTION)
    assert payloads[0]["case_ref"] == "docs_00001"


async def test_bundle_empty_case_no_falls_back_to_doc_ref(tmp_path: Path) -> None:
    bundle = bundle_payload([practice_item(case_no="   ")])
    store = make_store()
    report = await run_import(
        make_args(tmp_path, bundle=write_json(tmp_path / "pkg.knowledge.json", bundle)),
        store=store,
        embedder=MockEmbeddingProvider(DIM),
    )

    assert report.imported == 1
    payloads = store.scroll_payloads(COLLECTION)
    assert payloads[0]["case_ref"] == "docs_00001"


async def test_bundle_case_no_priority_over_doc_ref(tmp_path: Path) -> None:
    bundle = bundle_payload([practice_item(doc_ref="docs_99999", case_no="А40-55/2025")])
    store = make_store()
    report = await run_import(
        make_args(tmp_path, bundle=write_json(tmp_path / "pkg.knowledge.json", bundle)),
        store=store,
        embedder=MockEmbeddingProvider(DIM),
    )

    assert report.imported == 1
    payloads = store.scroll_payloads(COLLECTION)
    assert payloads[0]["case_ref"] == "А40-55/2025"


async def test_bundle_dedup_by_real_case_number(tmp_path: Path) -> None:
    # Same real case number/date/instance, different doc_ref -> duplicate.
    item1 = practice_item(doc_ref="docs_00001", case_no="2-1/2024")
    item2 = practice_item(doc_ref="docs_00002", case_no="2-1/2024")
    bundle = bundle_payload([item1, item2])
    store = make_store()
    report = await run_import(
        make_args(tmp_path, bundle=write_json(tmp_path / "pkg.knowledge.json", bundle)),
        store=store,
        embedder=MockEmbeddingProvider(DIM),
    )

    assert report.imported == 1
    assert report.duplicates == 1
    assert report.issues[0].code == "duplicate"
    assert report.issues[0].case_ref == "2-1/2024"


async def test_bundle_case_no_dry_run(tmp_path: Path) -> None:
    bundle = bundle_payload([practice_item(case_no="2-77/2023")])
    store = make_store()
    report = await run_import(
        make_args(tmp_path, bundle=write_json(tmp_path / "pkg.knowledge.json", bundle), dry_run=True),
        store=store,
        embedder=MockEmbeddingProvider(DIM),
    )

    assert report.dry_run is True
    assert report.imported == 1
    assert report.rejected == 0
    assert store.stats(COLLECTION).points == 0


async def test_different_case_numbers_not_deduped(tmp_path: Path) -> None:
    item1 = practice_item(doc_ref="docs_00001", case_no="2-1/2024")
    item2 = practice_item(doc_ref="docs_00002", case_no="2-2/2024")
    bundle = bundle_payload([item1, item2])
    store = make_store()
    report = await run_import(
        make_args(tmp_path, bundle=write_json(tmp_path / "pkg.knowledge.json", bundle)),
        store=store,
        embedder=MockEmbeddingProvider(DIM),
    )

    assert report.imported == 2
    assert report.duplicates == 0
