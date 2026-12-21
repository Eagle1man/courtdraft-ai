"""Tests for the shadow-merge bridge in the CKB A/B/C benchmark harness.

Scope: verify that mode C can use the backend ``shadow_merge`` module through
the benchmark provider boundary. No production wiring and no real metric claim.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _load_script(name: str, filename: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / filename)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {filename}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


bench = _load_script("ckb_benchmark_shadow", "ckb_benchmark.py")


def _case() -> dict[str, Any]:
    return {
        "case_id": "case-1",
        "question_id": "q-1",
        "task_type": "amount",
        "split": "smoke",
        "version": "v1",
        "input_refs": [{"document_id": "doc-1", "version_id": "v1"}],
        "gold_refs": [{"document_id": "doc-1", "source_span_id": "s1"}],
    }


def _result(source: str, candidates: list[dict[str, Any]]) -> Any:
    return bench.ProviderResult(
        case_id="case-1",
        question_id="q-1",
        candidates=[bench.EvidenceCandidate(**c) for c in candidates],
        provider_name=f"{source}_provider",
    )


def _candidate(source: str, span: str, quote: str = "100 рублей", score: float = 0.5) -> dict[str, Any]:
    return {
        "case_id": "case-1",
        "question_id": "q-1",
        "document_id": "doc-1",
        "source_span_id": span,
        "quote": quote,
        "score": score,
        "source": source,
    }


def test_shadow_provider_deduplicates_same_span_and_keeps_both_sources() -> None:
    provider = bench.ShadowMergeProvider()
    merged = provider.merge(
        _case(),
        _result("rag", [_candidate("rag", "s1", score=0.4)]),
        _result("ckb", [_candidate("ckb", "s1", score=0.9)]),
    )
    assert len(merged.candidates) == 1
    hit = merged.candidates[0]
    assert hit.source == "merged"
    assert hit.score == 0.9
    assert hit.metadata["merged_sources"] == ["ckb", "rag"]
    assert hit.metadata["production_eligible"] is False
    assert merged.raw["duplicates_removed"] == 1
    assert merged.raw["production_eligible"] is False


def test_shadow_provider_keeps_distinct_spans_with_same_quote() -> None:
    provider = bench.ShadowMergeProvider()
    merged = provider.merge(
        _case(),
        _result("rag", [_candidate("rag", "s1", quote="same")]),
        _result("ckb", [_candidate("ckb", "s2", quote="same")]),
    )
    assert {c.source_span_id for c in merged.candidates} == {"s1", "s2"}


def test_shadow_provider_rejects_cross_case_result() -> None:
    provider = bench.ShadowMergeProvider()
    bad = bench.ProviderResult(
        case_id="other-case",
        question_id="q-1",
        candidates=[bench.EvidenceCandidate(**_candidate("rag", "s1"))],
    )
    with pytest.raises(bench.BenchmarkError, match="cross-case"):
        provider.merge(_case(), bad, _result("ckb", []))


def test_mode_c_with_shadow_provider_runs_and_reports_hypothesis_metrics() -> None:
    report = bench.run_benchmark(
        [_case()],
        mode="C",
        rag_provider=bench.FixtureProvider(
            "rag_fixture",
            {"case-1::q-1": {"candidates": [_candidate("rag", "s1")]}},
            source="rag",
        ),
        ckb_provider=bench.FixtureProvider(
            "ckb_fixture",
            {"case-1::q-1": {"candidates": [_candidate("ckb", "s1")]}},
            source="ckb",
        ),
        merge_provider=bench.ShadowMergeProvider(),
    )
    assert report["status"] == "ok"
    assert report["summary"]["real_metrics_claimed"] is False
    assert report["cases"][0]["provider_name"] == "shadow_merge_v1"
    assert report["cases"][0]["metrics"]["source_span_recall"]["claim"] == "HYPOTHESIS"
