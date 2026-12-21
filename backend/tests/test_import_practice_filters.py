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
        "only_source_host": None,
        "only_case_ref": None,
    }
    defaults.update(overrides)
    return argparse.Namespace(**defaults)


def valid_act(**overrides: object) -> dict[str, object]:
    record: dict[str, object] = {
        "case_ref": "2-1/2024",
        "court": "Rayonny sud",
        "article": "st. 333 GK RF",
        "instance": "Pervaya instantsiya",
        "region": "Moskva",
        "official": True,
        "kind": "FOR_US",
        "decision_date": "2024-03-12",
        "summary": "Sud snizil neustoyku.",
        "text": "Sud poschital neustoyku chrezmernoy i snizil eyo.",
        "source_url": "https://sudact.ru/regular/doc/abc/",
    }
    record.update(overrides)
    return record


def write_json(path: Path, payload: object) -> Path:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


async def test_only_source_host_keeps_matching_domain(tmp_path: Path) -> None:
    acts = [
        valid_act(case_ref="A-1", source_url="https://sudact.ru/regular/doc/1/"),
        valid_act(case_ref="A-2", source_url="https://www.zakonrf.info/suddoc/2/"),
    ]
    report = await run_import(
        make_args(
            tmp_path,
            input=write_json(tmp_path / "acts.json", acts),
            allow_host=["sudact.ru", "zakonrf.info"],
            only_source_host=["zakonrf.info"],
        ),
        store=make_store(),
        embedder=MockEmbeddingProvider(DIM),
    )

    assert report.parsed == 2
    assert report.imported == 1
    assert report.filtered == 1
    assert report.rejected == 0
    assert [i.as_dict() for i in report.issues] == [
        {"case_ref": "A-1", "code": "filtered:only_source_host", "index": 0}
    ]


async def test_only_source_host_matches_subdomain_and_normalizes(tmp_path: Path) -> None:
    acts = [
        valid_act(case_ref="A-1", source_url="https://www.zakonrf.info/suddoc/1/"),
        valid_act(case_ref="A-2", source_url="https://m.zakonrf.info/suddoc/2/"),
        valid_act(case_ref="A-3", source_url="https://sudact.ru/regular/doc/3/"),
    ]
    store = make_store()
    report = await run_import(
        make_args(
            tmp_path,
            input=write_json(tmp_path / "acts.json", acts),
            allow_host=["sudact.ru", "zakonrf.info"],
            only_source_host=["  ZAKONRF.INFO.  "],
        ),
        store=store,
        embedder=MockEmbeddingProvider(DIM),
    )

    assert report.imported == 2
    assert report.filtered == 1
    assert store.stats(COLLECTION).points == 2


async def test_only_case_ref_keeps_only_selected(tmp_path: Path) -> None:
    acts = [
        valid_act(case_ref="2-1/2024"),
        valid_act(case_ref="2-2/2024"),
        valid_act(case_ref="2-3/2024"),
    ]
    store = make_store()
    report = await run_import(
        make_args(
            tmp_path,
            input=write_json(tmp_path / "acts.json", acts),
            only_case_ref=["2-2/2024", "2-3/2024"],
        ),
        store=store,
        embedder=MockEmbeddingProvider(DIM),
    )

    assert report.parsed == 3
    assert report.imported == 2
    assert report.filtered == 1
    assert report.issues[0].code == "filtered:only_case_ref"
    assert report.issues[0].case_ref == "2-1/2024"
    assert store.stats(COLLECTION).points == 2


async def test_only_case_ref_normalizes_trim_and_casefold(tmp_path: Path) -> None:
    acts = [valid_act(case_ref="A40-55/2025")]
    report = await run_import(
        make_args(
            tmp_path,
            input=write_json(tmp_path / "acts.json", acts),
            only_case_ref=["  a40-55/2025  "],
        ),
        store=make_store(),
        embedder=MockEmbeddingProvider(DIM),
    )

    assert report.imported == 1
    assert report.filtered == 0


async def test_filters_are_combined_as_and(tmp_path: Path) -> None:
    acts = [
        valid_act(case_ref="A-1", source_url="https://www.zakonrf.info/suddoc/1/"),
        valid_act(case_ref="A-2", source_url="https://www.zakonrf.info/suddoc/2/"),
        valid_act(case_ref="A-3", source_url="https://sudact.ru/regular/doc/3/"),
    ]
    report = await run_import(
        make_args(
            tmp_path,
            input=write_json(tmp_path / "acts.json", acts),
            allow_host=["sudact.ru", "zakonrf.info"],
            only_source_host=["zakonrf.info"],
            only_case_ref=["A-2"],
        ),
        store=make_store(),
        embedder=MockEmbeddingProvider(DIM),
    )

    assert report.imported == 1
    assert report.filtered == 2
    codes = [(i.case_ref, i.code) for i in report.issues]
    assert ("A-1", "filtered:only_case_ref") in codes
    assert ("A-3", "filtered:only_source_host") in codes


async def test_only_filters_apply_before_embeddings_and_visible_in_dry_run(
    tmp_path: Path,
) -> None:
    acts = [
        valid_act(case_ref="A-1", source_url="https://www.zakonrf.info/suddoc/1/"),
        valid_act(case_ref="A-2", source_url="https://sudact.ru/regular/doc/2/"),
    ]
    store = make_store()
    report = await run_import(
        make_args(
            tmp_path,
            input=write_json(tmp_path / "acts.json", acts),
            allow_host=["sudact.ru", "zakonrf.info"],
            only_source_host=["zakonrf.info"],
            dry_run=True,
        ),
        store=store,
        embedder=MockEmbeddingProvider(DIM),
    )

    assert report.dry_run is True
    assert report.parsed == 2
    assert report.imported == 1
    assert report.filtered == 1
    assert store.stats(COLLECTION).points == 0


async def test_filter_does_not_weaken_allowlist(tmp_path: Path) -> None:
    # Official record from disallowed host must be rejected by allowlist check,
    # even when only-source-host filter is present.
    acts = [
        valid_act(case_ref="A-1", source_url="https://evil.example.com/doc/1/"),
        valid_act(case_ref="A-2", source_url="https://www.zakonrf.info/suddoc/2/"),
    ]
    report = await run_import(
        make_args(
            tmp_path,
            input=write_json(tmp_path / "acts.json", acts),
            allow_host=["zakonrf.info"],
            only_source_host=["evil.example.com", "zakonrf.info"],
        ),
        store=make_store(),
        embedder=MockEmbeddingProvider(DIM),
    )

    assert report.imported == 1
    assert report.filtered == 0
    assert report.rejected == 1
    assert report.issues[0].code == "rejected:source_host_not_allowed"
    assert report.issues[0].case_ref == "A-1"


async def test_targeted_import_two_zakonrf_records_from_mixed_jsonl(tmp_path: Path) -> None:
    # Realistic scenario: existing JSONL has 18 records, 16 sudact + 2 zakonrf.
    # We only want the 2 zakonrf ones; do not touch others.
    acts: list[dict[str, object]] = []
    for i in range(16):
        acts.append(
            valid_act(
                case_ref=f"SUD-{i}",
                source_url=f"https://sudact.ru/regular/doc/{i}/",
            )
        )
    acts.append(
        valid_act(
            case_ref="ZRF-1",
            source_url="https://www.zakonrf.info/suddoc/111/",
        )
    )
    acts.append(
        valid_act(
            case_ref="ZRF-2",
            source_url="https://www.zakonrf.info/suddoc/222/",
        )
    )
    input_path = tmp_path / "mixed.jsonl"
    input_path.write_text(
        "\n".join(json.dumps(item, ensure_ascii=False) for item in acts) + "\n",
        encoding="utf-8",
    )
    store = make_store()
    report = await run_import(
        make_args(
            tmp_path,
            input=input_path,
            allow_host=["sudact.ru", "zakonrf.info"],
            only_source_host=["zakonrf.info"],
        ),
        store=store,
        embedder=MockEmbeddingProvider(DIM),
    )

    assert report.parsed == 18
    assert report.imported == 2
    assert report.filtered == 16
    assert report.rejected == 0
    assert report.duplicates == 0
    assert store.stats(COLLECTION).points == 2
    payloads = store.scroll_payloads(COLLECTION)
    imported_refs = {p["case_ref"] for p in payloads}
    assert imported_refs == {"ZRF-1", "ZRF-2"}
