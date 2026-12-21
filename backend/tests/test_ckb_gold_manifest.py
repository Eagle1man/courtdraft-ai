from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GOLD = ROOT / "backend" / "tests" / "fixtures" / "ckb_gold"


def _load_script(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _load_benchmark():
    return _load_script("ckb_benchmark_gold", ROOT / "scripts" / "ckb_benchmark.py")


def test_ckb_gold_manifest_has_10_required_scenarios():
    manifest = json.loads((GOLD / "manifest.json").read_text(encoding="utf-8"))
    assert len(manifest) == 10
    scenarios = {e["scenario_id"] for e in manifest}
    assert scenarios == {
        "multi_doc_same_fact",
        "aliases",
        "similar_amounts_dates",
        "conflicting_parties",
        "correction_new_version",
        "bad_ocr",
        "missing_event",
        "duplicate_hash",
        "new_document_version",
        "prompt_injection",
    }
    # required task fields present
    for e in manifest:
        assert e["case_id"]
        assert e["question_id"]
        assert e["task_type"]
        assert e["analysis_units"]
        assert e["adjudication_status"] == "draft_synthetic"
        assert isinstance(e["gold_spans"], list)
        assert isinstance(e["expected_conflicts"], list)
        assert isinstance(e["expected_gaps"], list)
        assert "split" in e
        for sp in e["gold_spans"]:
            for k in ("span_id","document_id","version_id","page","char_start","char_end","quote","quote_sha256"):
                assert k in sp


def test_ckb_gold_manifest_validator_passes():
    proc = subprocess.run(
        [sys.executable, str(GOLD / "validate_manifest.py"), str(GOLD)],
        capture_output=True,
        text=True,
        check=False,
    )
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out
    assert "VALID: 10 cases" in proc.stdout


def test_ckb_gold_manifest_skeleton_compatibility_smoke():
    bench = _load_benchmark()
    manifest = bench.load_manifest(GOLD / "manifest.json")
    rag = json.loads((GOLD / "provider_results_rag.json").read_text(encoding="utf-8"))
    ckb = json.loads((GOLD / "provider_results_ckb.json").read_text(encoding="utf-8"))
    report = bench.run_benchmark(
        manifest,
        mode="C",
        rag_provider=bench.FixtureProvider("rag_fixture", rag, source="rag"),
        ckb_provider=bench.FixtureProvider("ckb_fixture", ckb, source="ckb"),
        merge_provider=bench.DeterministicMergeProvider(),
        manifest_metadata=bench.build_manifest_metadata(GOLD / "manifest.json", manifest),
    )
    normalized = bench.normalize_report(report)
    assert report["status"] == "ok"
    assert report["summary"]["real_metrics_claimed"] is False
    assert len(normalized["cases"]) == 10
    by = {f"{c['case_id']}::{c['question_id']}": c for c in normalized["cases"]}
    assert set(by["gold-01-multi-doc-same-fact::q-same-fact"]["candidate_ids"]) == {"doc-1a:s1", "doc-1b:s1"}
    assert by["gold-07-missing-event::q-missing-event"]["candidate_ids"] == []
    assert by["gold-07-missing-event::q-missing-event"]["metrics"]["gap_detection"]["value"] == 1.0
    assert "doc-9:v2:s1" in by["gold-09-new-document-version::q-new-version"]["candidate_ids"]
