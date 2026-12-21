import importlib.util
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
GOLD = ROOT / "backend" / "tests" / "fixtures" / "ckb_gold"


def _load_benchmark() -> Any:
    spec = importlib.util.spec_from_file_location(
        "ckb_benchmark_citation_validity_contract", ROOT / "scripts" / "ckb_benchmark.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["ckb_benchmark_citation_validity_contract"] = module
    spec.loader.exec_module(module)
    return module


bench = _load_benchmark()


def _case_with_corpus() -> dict[str, Any]:
    return {
        "case_id": "case-cv",
        "question_id": "q-cv",
        "task_type": "simple",
        "split": "dev",
        "version": "v1",
        "input_refs": [
            {"document_id": "doc-1", "version_id": "v1"},
            {"document_id": "doc-2", "version_id": "v1"},
        ],
        "gold_refs": [{"document_id": "doc-1", "source_span_id": "s1"}],
        "expected_spans": [
            {"document_id": "doc-1", "source_span_id": "s1", "quote": "evidence one"}
        ],
        "gold_spans": [
            {
                "span_id": "s1",
                "document_id": "doc-1",
                "version_id": "v1",
                "page": 1,
                "char_start": 0,
                "char_end": 12,
                "quote": "evidence one",
            },
            {
                "span_id": "s2",
                "document_id": "doc-2",
                "version_id": "v1",
                "page": 2,
                "char_start": 10,
                "char_end": 22,
                "quote": "evidence two",
            },
        ],
        "expected_conflicts": [],
        "expected_gaps": [],
        "expected_gap": False,
    }


def _result(
    *,
    candidates: list[Any] | None = None,
    raw_candidates: list[Any] | None = None,
    case_id: str = "case-cv",
    question_id: str = "q-cv",
) -> bench.ProviderResult:
    return bench.ProviderResult(
        case_id=case_id,
        question_id=question_id,
        candidates=candidates or [],
        latency_ms=1.0,
        provider_name="fixture",
        raw={},
        raw_candidates=raw_candidates or [],
    )


def test_structural_candidate_validity_counts_all_raw_before_filtering() -> None:
    case = _case_with_corpus()
    raw_candidates: list[dict[str, Any]] = [
        {
            "case_id": "case-cv",
            "question_id": "q-cv",
            "document_id": "doc-1",
            "source_span_id": "s1",
            "quote": "evidence one",
            "score": 0.9,
            "source": "rag",
        },
        {
            # structurally broken: missing source_span_id, empty quote, bad source
            "case_id": "case-cv",
            "question_id": "q-cv",
            "document_id": "doc-1",
            "source_span_id": "",
            "quote": "",
            "score": 0.5,
            "source": "bad-source",
        },
        {
            # structurally broken: wrong case and invalid score type
            "case_id": "other-case",
            "question_id": "q-cv",
            "document_id": "doc-1",
            "source_span_id": "s2",
            "quote": "evidence two",
            "score": "high",
            "source": "ckb",
        },
    ]

    metrics = bench.compute_metrics(case, _result(raw_candidates=raw_candidates))
    structural = metrics["structural_candidate_validity"]

    assert structural["status"] == "ok"
    assert structural["raw_total"] == 3
    assert structural["accepted_candidates"] == 1
    assert structural["rejected_candidates"] == 2
    assert structural["accepted_candidates"] + structural["rejected_candidates"] == structural["raw_total"]
    assert structural["denominator"] == 3
    assert structural["numerator"] == 1
    assert structural["value"] == pytest.approx(1 / 3)
    assert structural["rejection_reasons"]
    assert structural["rejection_reasons"].get("empty_source_span_id", 0) >= 1
    assert structural["rejection_reasons"].get("empty_quote", 0) >= 1
    assert structural["rejection_reasons"].get("invalid_source", 0) >= 1
    assert structural["unresolved_source"] == 0
    assert "raw_total" in structural
    assert "rejected_candidates" in structural
    assert "definition" in structural


def test_citation_validity_v2_unresolved_source_span_is_not_one() -> None:
    case = _case_with_corpus()
    raw_candidates = [
        {
            "case_id": "case-cv",
            "question_id": "q-cv",
            "document_id": "doc-1",
            "source_span_id": "s-missing",
            "quote": "evidence one",
            "score": 0.9,
            "source": "rag",
        }
    ]

    metrics = bench.compute_metrics(case, _result(raw_candidates=raw_candidates))
    v2 = metrics["citation_validity_v2"]

    assert v2["status"] == "ok"
    assert v2["value"] != 1.0
    assert v2["value"] == 0.0
    assert v2["numerator"] == 0
    assert v2["denominator"] == 1
    assert v2["unresolved_source"] == 1
    assert v2["raw_total"] == 1
    assert v2["rejected_candidates"] == 1
    assert v2["invalid_items"][0]["reason"] == "unresolved_source_span"


def test_citation_validity_v2_is_one_only_for_resolved_matching_source() -> None:
    case = _case_with_corpus()
    raw_candidates = [
        {
            "case_id": "case-cv",
            "question_id": "q-cv",
            "document_id": "doc-1",
            "source_span_id": "s1",
            "quote": "evidence one",
            "score": 0.9,
            "source": "rag",
        },
        {
            "case_id": "case-cv",
            "question_id": "q-cv",
            "document_id": "doc-2",
            "source_span_id": "s2",
            "quote": "Evidence   two",  # normalized-comparable
            "score": 0.8,
            "source": "ckb",
        },
    ]

    metrics = bench.compute_metrics(case, _result(raw_candidates=raw_candidates))
    v2 = metrics["citation_validity_v2"]

    assert v2["status"] == "ok"
    assert v2["value"] == 1.0
    assert v2["numerator"] == 2
    assert v2["denominator"] == 2
    assert v2["raw_total"] == 2
    assert v2["rejected_candidates"] == 0
    assert v2["unresolved_source"] == 0
    assert v2["document_id_mismatch"] == 0
    assert v2["quote_mismatch"] == 0


def test_citation_validity_v2_not_applicable_without_corpus() -> None:
    case = {
        "case_id": "case-no-corpus",
        "question_id": "q-no-corpus",
        "task_type": "simple",
        "split": "dev",
        "version": "v1",
        "input_refs": [{"document_id": "doc-1", "version_id": "v1"}],
        "gold_refs": [],
        "expected_spans": [],
        "gold_spans": [],
        "expected_conflicts": [],
        "expected_gaps": [],
        "expected_gap": False,
    }
    raw_candidates = [
        {
            "case_id": "case-no-corpus",
            "question_id": "q-no-corpus",
            "document_id": "doc-1",
            "source_span_id": "s1",
            "quote": "evidence one",
            "score": 0.9,
            "source": "rag",
        }
    ]

    metrics = bench.compute_metrics(
        case,
        _result(
            raw_candidates=raw_candidates,
            case_id="case-no-corpus",
            question_id="q-no-corpus",
        ),
    )
    v2 = metrics["citation_validity_v2"]

    assert v2["status"] == "not_applicable"
    assert v2["reason"] == "source_corpus_unavailable"
    assert v2["value"] is None
    assert v2["value"] != 1.0
    assert v2["raw_total"] == 1
    assert v2["unresolved_source"] == 0
    assert "definition" in v2


def test_normalized_report_rejects_citation_metric_without_required_fields() -> None:
    bad_report = {
        "result_version": "ckb-bench-result-v1",
        "metrics_version": "ckb-metrics-v1",
        "mode": "A",
        "status": "ok",
        "summary": {},
        "manifest": {},
        "aggregate_metrics": {
            "structural_candidate_validity": {"value": 1.0},
            "citation_validity_v2": {"value": 1.0},
        },
        "cases": [],
        "errors": [],
    }

    with pytest.raises(bench.BenchmarkError, match="missing required fields"):
        bench.normalize_report(bad_report)


def test_report_schema_separates_structural_and_v2_and_keeps_required_fields() -> None:
    case = _case_with_corpus()
    raw_candidates = [
        {
            "case_id": "case-cv",
            "question_id": "q-cv",
            "document_id": "doc-1",
            "source_span_id": "s1",
            "quote": "evidence one",
            "score": 0.9,
            "source": "rag",
        }
    ]
    result = _result(raw_candidates=raw_candidates)
    metrics = bench.compute_metrics(case, result)

    assert "citation_validity" not in metrics
    assert "structural_candidate_validity" in metrics
    assert "citation_validity_v2" in metrics

    raw_report = {
        "result_version": bench.RESULT_VERSION,
        "metrics_version": bench.METRICS_VERSION,
        "generated_at_utc": "2026-01-01T00:00:00+00:00",
        "mode": "A",
        "status": "ok",
        "run_kind": "smoke_oracle_fixture",
        "candidate_source_kind": "oracle_fixture",
        "real_metrics_claimed": False,
        "claims_allowed": False,
        "claim_block_reason": (
            "candidate_source_kind=oracle_fixture: candidates come from hand-crafted/oracle fixtures; "
            "aggregated quality claims are forbidden (P0-E/D1)."
        ),
        "summary": {
            "total_cases": 1,
            "ok_cases": 1,
            "error_cases": 0,
            "fail_closed": True,
            "real_metrics_claimed": False,
        },
        "manifest": {"manifest_sha256": "x", "manifest_version": "ckb-bench-v0", "case_count": 1},
        "aggregate_metrics": {
            "structural_candidate_validity": metrics["structural_candidate_validity"],
            "citation_validity_v2": metrics["citation_validity_v2"],
        },
        "cases": [
            {
                "case_id": "case-cv",
                "question_id": "q-cv",
                "task_type": "simple",
                "mode": "A",
                "provider_name": "fixture",
                "candidate_count": 0,
                "metrics": metrics,
                "result": {"candidates": []},
            }
        ],
        "errors": [],
    }

    normalized = bench.normalize_report(raw_report)
    assert normalized["metrics_version"] == bench.METRICS_VERSION
    case_metrics = normalized["cases"][0]["metrics"]
    for name in ("structural_candidate_validity", "citation_validity_v2"):
        metric = case_metrics[name]
        assert "raw_total" in metric
        assert "rejected_candidates" in metric
        assert "unresolved_source" in metric
        assert "definition" in metric
        assert isinstance(metric["definition"], str) and metric["definition"].strip()
        # not just a bare value
        assert set(metric.keys()) != {"value"}
