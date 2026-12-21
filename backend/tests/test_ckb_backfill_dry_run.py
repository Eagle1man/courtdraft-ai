"""Tests for scripts/ckb_backfill_dry_run.py (synthetic fixture only)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = ROOT / "scripts" / "ckb_backfill_dry_run.py"
FIXTURE_PATH = ROOT / "tests" / "fixtures" / "ckb_pipeline" / "minimal_case.json"


def _load_script_module() -> Any:
    spec = importlib.util.spec_from_file_location("ckb_backfill_dry_run", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.mark.asyncio
async def test_dry_run_minimal_fixture_is_idempotent_and_isolated(tmp_path: Path) -> None:
    mod = _load_script_module()
    result = await mod.run_dry_run(fixture_path=FIXTURE_PATH)

    assert result["no_production_writes"] is True
    assert result["temp_db_discarded"] is True
    assert result["dry_run_mode"] == "temp_sqlite_only_no_publish"

    first = result["first_run"]
    second = result["second_run"]
    report = first["report"]

    # Build actually ran and produced CKB rows in temp DB.
    assert first["reused_existing_build"] is False
    assert report["counts"]["documents"] == 1
    assert report["counts"]["versions"] == 1
    assert report["counts"]["canonical_texts"] == 1
    assert report["counts"]["build_runs"] == 1
    assert len(report["version_hashes"]) == 1

    vh = report["version_hashes"][0]
    assert vh["source_text_hash"]
    assert vh["canonical_text_hash"]
    assert vh["canonical_text_version"].startswith("ckb_canonical_v1:")
    assert vh["status"] in {"verified", "draft"}

    # No spans/facts/events in minimal fixture, but pipeline still must be safe.
    assert report["counts"]["spans_total"] == 0
    assert report["counts"]["assertions"] == 0
    assert report["counts"]["events"] == 0
    assert report["counts"]["questions"] >= 0

    # Idempotency: same build reused, counts unchanged.
    assert second["reused_existing_build"] is True
    assert result["idempotency"]["same_build_run_id"] is True
    assert result["idempotency"]["same_input_snapshot_hash"] is True
    assert result["idempotency"]["same_counts"] is True
    assert result["idempotency"]["second_reused_existing_build"] is True
    assert second["report"]["counts"] == report["counts"]

    # Case isolation: control case has no CKB rows.
    assert result["case_isolation"]["control_case_has_no_ckb_rows"] is True
    iso = result["case_isolation"]["control_case_counts"]
    assert iso["versions"] == 0
    assert iso["legacy_mappings"] == 0
    assert iso["build_runs"] == 0


@pytest.mark.asyncio
async def test_dry_run_fail_closed_on_bad_span(tmp_path: Path) -> None:
    mod = _load_script_module()
    fixture = {
        "case": {"case_number": "FAIL-1", "category": "fixture"},
        "documents": [
            {
                "filename": "bad.txt",
                "pages": ["Page one has known text."],
                "spans": [
                    {
                        "page_number": 1,
                        "char_start": 0,
                        "char_end": 8,
                        "quote": "WRONG QUOTE",
                        "status": "active",
                    },
                    {
                        "page_number": 1,
                        "char_start": 999,
                        "char_end": 1005,
                        "quote": "out of bounds",
                        "status": "active",
                    },
                ],
            }
        ],
    }
    fixture_path = tmp_path / "fail_closed_fixture.json"
    fixture_path.write_text(json.dumps(fixture, ensure_ascii=False), encoding="utf-8")

    result = await mod.run_dry_run(fixture_path=fixture_path)
    report = result["first_run"]["report"]
    counts = report["counts"]

    assert result["no_production_writes"] is True
    assert counts["documents"] == 1
    assert counts["versions"] == 1
    assert counts["spans_total"] == 2
    # Bad spans must not become verified.
    assert counts["spans_verified"] == 0
    assert counts["spans_invalid"] + counts["spans_unverified"] + counts["spans_ambiguous"] == 2
    assert report["span_status_counts"]["verified"] == 0

    # Idempotency still holds on fail-closed case.
    assert result["idempotency"]["same_counts"] is True
    assert result["idempotency"]["second_reused_existing_build"] is True
    assert result["case_isolation"]["control_case_has_no_ckb_rows"] is True


@pytest.mark.asyncio
async def test_dry_run_rejects_invalid_fixture(tmp_path: Path) -> None:
    mod = _load_script_module()
    bad = tmp_path / "bad.json"
    bad.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError):
        await mod.run_dry_run(fixture_path=bad)
