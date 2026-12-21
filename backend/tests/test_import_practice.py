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


def valid_act(**overrides: object) -> dict[str, object]:
    record: dict[str, object] = {
        "case_ref": "2-1/2024",
        "court": "Районный суд города N",
        "article": "ст. 333 ГК РФ",
        "instance": "первая инстанция",
        "region": "Республика Татарстан",
        "official": True,
        "kind": "FOR_US",
        "decision_date": "2024-03-12",
        "summary": "Суд снизил неустойку по заявлению ответчика.",
        "text": "Суд установил явную несоразмерность неустойки и снизил её.",
        "source_url": "https://sudact.ru/regular/doc/abc/",
    }
    record.update(overrides)
    return record


def write_json(path: Path, payload: object) -> Path:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def write_jsonl(path: Path, items: list[dict[str, object]]) -> Path:
    path.write_text(
        "\n".join(json.dumps(item, ensure_ascii=False) for item in items) + "\n",
        encoding="utf-8",
    )
    return path


async def test_valid_import_json_array(tmp_path: Path) -> None:
    input_path = write_json(tmp_path / "acts.json", [valid_act()])
    store = make_store()
    report = await run_import(
        make_args(tmp_path, input=input_path),
        store=store,
        embedder=MockEmbeddingProvider(DIM),
    )

    assert report.parsed == 1
    assert report.imported == 1
    assert report.rejected == 0
    assert report.duplicates == 0
    assert store.stats(COLLECTION).points == 1


async def test_valid_import_jsonl(tmp_path: Path) -> None:
    input_path = write_jsonl(tmp_path / "acts.jsonl", [valid_act(case_ref="2-2/2024")])
    store = make_store()
    report = await run_import(
        make_args(tmp_path, input=input_path),
        store=store,
        embedder=MockEmbeddingProvider(DIM),
    )

    assert report.imported == 1
    assert store.stats(COLLECTION).points == 1


async def test_bundle_import(tmp_path: Path) -> None:
    bundle = {
        "package_id": "pkg_week_2026-W50",
        "generated_at": "2026-12-10T10:00:00+00:00",
        "norms": [],
        "practice": [
            {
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
        ],
        "templates": [],
    }
    bundle_path = write_json(tmp_path / "pkg.knowledge.json", bundle)
    store = make_store()
    report = await run_import(
        make_args(tmp_path, bundle=bundle_path, allow_host=["sudact.ru"]),
        store=store,
        embedder=MockEmbeddingProvider(DIM),
    )

    assert report.imported == 1
    assert report.rejected == 0
    assert store.stats(COLLECTION).points == 1


async def test_missing_case_ref_rejected(tmp_path: Path) -> None:
    act = valid_act()
    act.pop("case_ref")
    report = await run_import(
        make_args(tmp_path, input=write_json(tmp_path / "a.json", [act])),
        store=make_store(),
        embedder=MockEmbeddingProvider(DIM),
    )
    assert report.rejected == 1
    assert report.issues[0].code == "missing:case_ref"


async def test_missing_court_rejected(tmp_path: Path) -> None:
    act = valid_act()
    act.pop("court")
    report = await run_import(
        make_args(tmp_path, input=write_json(tmp_path / "a.json", [act])),
        store=make_store(),
        embedder=MockEmbeddingProvider(DIM),
    )
    assert report.issues[0].code == "missing:court"


async def test_missing_article_rejected(tmp_path: Path) -> None:
    act = valid_act()
    act.pop("article")
    report = await run_import(
        make_args(tmp_path, input=write_json(tmp_path / "a.json", [act])),
        store=make_store(),
        embedder=MockEmbeddingProvider(DIM),
    )
    assert report.issues[0].code == "missing:article"


async def test_missing_instance_rejected(tmp_path: Path) -> None:
    act = valid_act()
    act.pop("instance")
    report = await run_import(
        make_args(tmp_path, input=write_json(tmp_path / "a.json", [act])),
        store=make_store(),
        embedder=MockEmbeddingProvider(DIM),
    )
    assert report.issues[0].code == "missing:instance"


async def test_missing_region_rejected(tmp_path: Path) -> None:
    act = valid_act()
    act.pop("region")
    report = await run_import(
        make_args(tmp_path, input=write_json(tmp_path / "a.json", [act])),
        store=make_store(),
        embedder=MockEmbeddingProvider(DIM),
    )
    assert report.issues[0].code == "missing:region"


async def test_missing_official_rejected(tmp_path: Path) -> None:
    act = valid_act()
    act.pop("official")
    report = await run_import(
        make_args(tmp_path, input=write_json(tmp_path / "a.json", [act])),
        store=make_store(),
        embedder=MockEmbeddingProvider(DIM),
    )
    assert report.issues[0].code == "missing:official"


async def test_missing_kind_rejected(tmp_path: Path) -> None:
    act = valid_act()
    act.pop("kind")
    report = await run_import(
        make_args(tmp_path, input=write_json(tmp_path / "a.json", [act])),
        store=make_store(),
        embedder=MockEmbeddingProvider(DIM),
    )
    assert report.issues[0].code == "missing:kind"


async def test_missing_decision_date_rejected(tmp_path: Path) -> None:
    act = valid_act()
    act.pop("decision_date")
    report = await run_import(
        make_args(tmp_path, input=write_json(tmp_path / "a.json", [act])),
        store=make_store(),
        embedder=MockEmbeddingProvider(DIM),
    )
    assert report.issues[0].code == "missing:decision_date"


async def test_missing_summary_and_text_rejected(tmp_path: Path) -> None:
    act = valid_act()
    act.pop("summary")
    act.pop("text")
    report = await run_import(
        make_args(tmp_path, input=write_json(tmp_path / "a.json", [act])),
        store=make_store(),
        embedder=MockEmbeddingProvider(DIM),
    )
    assert report.issues[0].code == "missing:summary_or_text"


async def test_official_without_source_url_rejected(tmp_path: Path) -> None:
    act = valid_act()
    act.pop("source_url")
    report = await run_import(
        make_args(tmp_path, input=write_json(tmp_path / "a.json", [act])),
        store=make_store(),
        embedder=MockEmbeddingProvider(DIM),
    )
    assert report.issues[0].code == "rejected:unofficial_without_source"


async def test_official_foreign_host_rejected(tmp_path: Path) -> None:
    act = valid_act(source_url="https://evil.example.com/doc/1")
    report = await run_import(
        make_args(tmp_path, input=write_json(tmp_path / "a.json", [act]), allow_host=["sudact.ru"]),
        store=make_store(),
        embedder=MockEmbeddingProvider(DIM),
    )
    assert report.issues[0].code == "rejected:source_host_not_allowed"


async def test_future_date_rejected(tmp_path: Path) -> None:
    act = valid_act(decision_date="2999-01-01")
    report = await run_import(
        make_args(tmp_path, input=write_json(tmp_path / "a.json", [act])),
        store=make_store(),
        embedder=MockEmbeddingProvider(DIM),
    )
    assert report.issues[0].code == "future:decision_date"


async def test_duplicate_in_input(tmp_path: Path) -> None:
    act = valid_act()
    report = await run_import(
        make_args(tmp_path, input=write_json(tmp_path / "a.json", [act, dict(act)])),
        store=make_store(),
        embedder=MockEmbeddingProvider(DIM),
    )
    assert report.imported == 1
    assert report.duplicates == 1
    assert report.issues[0].code == "duplicate"


async def test_dry_run_writes_nothing(tmp_path: Path) -> None:
    input_path = write_json(tmp_path / "acts.json", [valid_act()])
    store = make_store()
    report = await run_import(
        make_args(tmp_path, input=input_path, dry_run=True),
        store=store,
        embedder=MockEmbeddingProvider(DIM),
    )

    assert report.dry_run is True
    assert report.imported == 1
    assert store.stats(COLLECTION).points == 0


async def test_empty_input_is_valid(tmp_path: Path) -> None:
    input_path = write_json(tmp_path / "acts.json", [])
    report = await run_import(
        make_args(tmp_path, input=input_path),
        store=make_store(),
        embedder=MockEmbeddingProvider(DIM),
    )
    assert report.parsed == 0
    assert report.imported == 0
    assert report.rejected == 0
    assert report.errors == 0


async def test_broken_json_raises(tmp_path: Path) -> None:
    path = tmp_path / "bad.json"
    path.write_text("{not json", encoding="utf-8")
    try:
        await run_import(
            make_args(tmp_path, input=path),
            store=make_store(),
            embedder=MockEmbeddingProvider(DIM),
        )
    except Exception as exc:  # noqa: BLE001
        assert "invalid_json" in str(exc)
    else:
        raise AssertionError("expected error")


async def test_article_normalization(tmp_path: Path) -> None:
    act = valid_act(article="  ст.   333   гк   рф  ")
    store = make_store()
    report = await run_import(
        make_args(tmp_path, input=write_json(tmp_path / "a.json", [act])),
        store=store,
        embedder=MockEmbeddingProvider(DIM),
    )
    assert report.imported == 1
    payloads = store.scroll_payloads(COLLECTION)
    assert payloads
    assert payloads[0]["article"] == "ст. 333 ГК РФ"


async def test_report_shape(tmp_path: Path) -> None:
    input_path = write_json(tmp_path / "acts.json", [valid_act(), valid_act(case_ref="")])
    report = await run_import(
        make_args(tmp_path, input=input_path),
        store=make_store(),
        embedder=MockEmbeddingProvider(DIM),
    )
    data = report.as_dict()
    assert data["tool"] == "import_practice/1"
    assert data["dry_run"] is False
    assert data["collection"] == COLLECTION
    assert data["counts"] == {
        "parsed": 2,
        "imported": 1,
        "duplicates": 0,
        "rejected": 1,
        "filtered": 0,
        "errors": 0,
    }
    assert data["issues"][0]["code"] == "missing:case_ref"
    assert "text" not in json.dumps(data, ensure_ascii=False)


async def test_repeated_import_is_idempotent(tmp_path: Path) -> None:
    input_path = write_json(tmp_path / "acts.json", [valid_act()])
    store = make_store()
    embedder = MockEmbeddingProvider(DIM)
    first = await run_import(make_args(tmp_path, input=input_path), store=store, embedder=embedder)
    second = await run_import(make_args(tmp_path, input=input_path), store=store, embedder=embedder)

    assert first.imported == 1
    assert second.imported == 0
    assert second.duplicates == 1
    assert store.stats(COLLECTION).points == 1
