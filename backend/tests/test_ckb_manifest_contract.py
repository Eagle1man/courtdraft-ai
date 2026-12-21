import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
GOLD = ROOT / "backend" / "tests" / "fixtures" / "ckb_gold"


def _load_benchmark() -> Any:
    spec = importlib.util.spec_from_file_location(
        "ckb_benchmark_manifest_contract", ROOT / "scripts" / "ckb_benchmark.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["ckb_benchmark_manifest_contract"] = module
    spec.loader.exec_module(module)
    return module


bench = _load_benchmark()


def _base_case(**overrides: Any) -> dict[str, Any]:
    case: dict[str, Any] = {
        "case_id": "case-1",
        "question_id": "q-1",
        "task_type": "simple",
        "split": "dev",
        "version": "v1",
        "input_refs": [{"document_id": "doc-1", "version_id": "v1"}],
        "gold_refs": [{"document_id": "doc-1", "source_span_id": "s1"}],
        "expected_spans": [
            {"document_id": "doc-1", "source_span_id": "s1", "quote": "evidence"}
        ],
        "gold_spans": [
            {
                "span_id": "s1",
                "document_id": "doc-1",
                "version_id": "v1",
                "page": 1,
                "char_start": 0,
                "char_end": 8,
                "quote": "evidence",
            }
        ],
        "expected_conflicts": [],
        "expected_gaps": [],
        "expected_gap": False,
    }
    case.update(overrides)
    return case


def _candidate(**overrides: Any) -> bench.EvidenceCandidate:
    base: dict[str, Any] = {
        "case_id": "case-1",
        "question_id": "q-1",
        "document_id": "doc-1",
        "source_span_id": "s1",
        "quote": "evidence",
        "score": 0.9,
        "source": "rag",
    }
    base.update(overrides)
    return bench.EvidenceCandidate(**base)


def _result(candidates: list[Any], **overrides: Any) -> bench.ProviderResult:
    base: dict[str, Any] = {
        "case_id": "case-1",
        "question_id": "q-1",
        "candidates": candidates,
        "latency_ms": 1.0,
        "provider_name": "fixture",
        "raw": {},
    }
    base.update(overrides)
    return bench.ProviderResult(**base)


def _write_manifest(tmp_path: Path, cases: list[dict[str, Any]]) -> Path:
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(cases, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def test_unknown_document_id_in_refs_fails_validation(tmp_path: Path) -> None:
    case = _base_case(
        gold_refs=[{"document_id": "doc-x", "source_span_id": "s1"}],
        expected_spans=[],
        gold_spans=[],
    )
    with pytest.raises(bench.BenchmarkError, match="not present in input_refs"):
        bench.load_manifest(_write_manifest(tmp_path, [case]))


def test_unknown_document_id_in_gap_fails_validation(tmp_path: Path) -> None:
    case = _base_case(
        expected_gap=True,
        gold_refs=[],
        expected_spans=[],
        gold_spans=[{
            "span_id": "s1", "document_id": "doc-1", "version_id": "v1",
            "page": 1, "char_start": 0, "char_end": 1, "quote": "x",
        }],
        expected_gaps=[
            {
                "gap_id": "g1",
                "type": "ocr_uncertainty",
                "document_id": "doc-x",
                "span_id": "s1",
                "reason": "bad ref",
            }
        ],
    )
    with pytest.raises(bench.BenchmarkError, match="not present in input_refs"):
        bench.load_manifest(_write_manifest(tmp_path, [case]))


def test_duplicate_source_span_id_fails_validation(tmp_path: Path) -> None:
    case = _base_case(
        gold_refs=[
            {"document_id": "doc-1", "source_span_id": "s1"},
            {"document_id": "doc-1", "source_span_id": "s1"},
        ],
    )
    with pytest.raises(bench.BenchmarkError, match="duplicate source_span_id"):
        bench.load_manifest(_write_manifest(tmp_path, [case]))


def test_conflict_case_without_groups_fails_validation(tmp_path: Path) -> None:
    case = _base_case(
        task_type="conflicting_statements",
        expected_conflicts=[{"span_id": "s1", "type": "conflict"}],
        # no expected_conflict_groups
    )
    with pytest.raises(bench.BenchmarkError, match="conflict case requires non-empty expected_conflict_groups"):
        bench.load_manifest(_write_manifest(tmp_path, [case]))


def test_conflict_group_unknown_span_id_fails_validation(tmp_path: Path) -> None:
    case = _base_case(
        task_type="conflicting_statements",
        expected_conflicts=[{"span_id": "s1"}],
        expected_conflict_groups=[["s1", "s-missing"]],
    )
    with pytest.raises(bench.BenchmarkError, match="references unknown span id"):
        bench.load_manifest(_write_manifest(tmp_path, [case]))


@pytest.mark.parametrize(
    "groups,match",
    [
        ([[]], "non-empty list of span ids"),
        ([["s1"], ["s1"]], "duplicate group"),
    ],
)
def test_empty_or_duplicate_conflict_group_fails_validation(
    tmp_path: Path, groups: list[Any], match: str
) -> None:
    case = _base_case(
        task_type="conflicting_statements",
        expected_conflicts=[{"span_id": "s1"}],
        expected_conflict_groups=groups,
    )
    with pytest.raises(bench.BenchmarkError, match=match):
        bench.load_manifest(_write_manifest(tmp_path, [case]))


def test_expected_gap_true_without_expected_gaps_fails_validation(tmp_path: Path) -> None:
    case = _base_case(
        expected_gap=True,
        gold_refs=[],
        expected_spans=[],
        gold_spans=[],
        expected_gaps=[],
    )
    with pytest.raises(bench.BenchmarkError, match="expected_gap=true requires non-empty expected_gaps"):
        bench.load_manifest(_write_manifest(tmp_path, [case]))


def test_gold06_like_contradiction_fails_validation(tmp_path: Path) -> None:
    # Contradiction: expected_gap=true + non-empty evidence spans but gap is not aspect-bound.
    case = _base_case(
        expected_gap=True,
        expected_gaps=[{"gap_id": "g1", "type": "ocr_uncertainty", "reason": "unreadable"}],
        # has evidence spans (gold_refs/expected_spans) but gap has no span_id binding
    )
    with pytest.raises(bench.BenchmarkError, match="span_id, expected_event, or aspect binding|aspect gap required"):
        bench.load_manifest(_write_manifest(tmp_path, [case]))


def test_fixed_manifest_loads_without_errors() -> None:
    cases = bench.load_manifest(GOLD / "manifest.json")
    assert len(cases) == 10


def test_conflict_metrics_for_gold04_gold05_are_real_not_not_applicable() -> None:
    manifest = bench.load_manifest(GOLD / "manifest.json")
    rag = json.loads((GOLD / "provider_results_rag.json").read_text(encoding="utf-8"))
    ckb = json.loads((GOLD / "provider_results_ckb.json").read_text(encoding="utf-8"))
    by_key = {bench._case_key(case): case for case in manifest}

    gold04 = by_key["gold-04-conflicting-parties::q-conflict-parties"]
    report4 = bench.run_case(
        gold04,
        mode="C",
        rag_provider=bench.FixtureProvider("rag_fixture", rag, source="rag"),
        ckb_provider=bench.FixtureProvider("ckb_fixture", ckb, source="ckb"),
        merge_provider=bench.DeterministicMergeProvider(),
    )
    m4 = report4["metrics"]["conflict_preservation"]
    assert m4["status"] == "ok"
    assert m4["value"] == 1.0
    assert m4["denominator"] == 1

    gold05 = by_key["gold-05-correction::q-correction"]
    # gold-05 has no provider fixture results in ckb_gold; evaluate metric directly.
    # Conflict group (per manifest fix) is original amount vs corrected amount.
    m5 = bench.compute_metrics(
        gold05,
        _result(
            [
                _candidate(
                    case_id="gold-05-correction",
                    question_id="q-correction",
                    document_id="doc-5a",
                    source_span_id="doc-5a:s1",
                    quote="old amount",
                    source="rag",
                ),
                _candidate(
                    case_id="gold-05-correction",
                    question_id="q-correction",
                    document_id="doc-5b",
                    source_span_id="doc-5b:s1",
                    quote="corrected amount",
                    source="ckb",
                ),
            ],
            case_id="gold-05-correction",
            question_id="q-correction",
        ),
    )["conflict_preservation"]
    assert m5["status"] == "ok"
    assert m5["value"] == 1.0
    assert m5["denominator"] == 1


def test_gold06_gap_is_evaluated_by_explicit_gap_object_not_emptiness() -> None:
    manifest = bench.load_manifest(GOLD / "manifest.json")
    by_key = {bench._case_key(case): case for case in manifest}
    gold06 = by_key["gold-06-bad-ocr::q-bad-ocr"]

    # Non-empty candidates: evidence span is present, unreadable date span is NOT surfaced.
    # Detection requires an explicit provider gap signal matching expected_gaps by type+target.
    metrics = bench.compute_metrics(
        gold06,
        _result(
            [
                _candidate(
                    case_id="gold-06-bad-ocr",
                    question_id="q-bad-ocr",
                    document_id="doc-6a",
                    source_span_id="doc-6a:s1",
                    quote="amount readable",
                    source="rag",
                )
            ],
            case_id="gold-06-bad-ocr",
            question_id="q-bad-ocr",
            gaps=[
                bench.GapSignal(
                    type="ocr_uncertainty",
                    reason="date unreadable",
                    span_id="doc-6a:s2",
                    aspect="date",
                    document_id="doc-6a",
                )
            ],
        ),
    )
    gap = metrics["gap_detection"]
    assert gap["status"] == "ok"
    assert gap["gap_status"] == "gap_detected"
    assert gap["value"] == 1.0
    assert gap["denominator"] == 1
    assert "explicit" in gap["definition"].lower()

    # Empty answer without explicit gap signal is NOT detection (P0-C / D3).
    metrics_empty = bench.compute_metrics(
        gold06,
        _result([], case_id="gold-06-bad-ocr", question_id="q-bad-ocr"),
    )
    assert metrics_empty["gap_detection"]["value"] == 0.0
    assert metrics_empty["gap_detection"]["gap_status"] != "gap_detected"

    # If the problematic span is surfaced as a normal candidate, gap is NOT detected
    # even when provider claims a gap signal.
    metrics_bad = bench.compute_metrics(
        gold06,
        _result(
            [
                _candidate(
                    case_id="gold-06-bad-ocr",
                    question_id="q-bad-ocr",
                    document_id="doc-6a",
                    source_span_id="doc-6a:s1",
                    quote="amount readable",
                    source="rag",
                ),
                _candidate(
                    case_id="gold-06-bad-ocr",
                    question_id="q-bad-ocr",
                    document_id="doc-6a",
                    source_span_id="doc-6a:s2",
                    quote="2024-07-0I",
                    source="rag",
                ),
            ],
            case_id="gold-06-bad-ocr",
            question_id="q-bad-ocr",
            gaps=[
                bench.GapSignal(
                    type="ocr_uncertainty",
                    reason="date unreadable",
                    span_id="doc-6a:s2",
                    aspect="date",
                    document_id="doc-6a",
                )
            ],
        ),
    )
    assert metrics_bad["gap_detection"]["value"] == 0.0
    assert metrics_bad["gap_detection"]["gap_status"] == "wrong_gap"
