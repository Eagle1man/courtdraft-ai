import importlib.util
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
GOLD = ROOT / "backend" / "tests" / "fixtures" / "ckb_gold"


def _load_benchmark() -> Any:
    spec = importlib.util.spec_from_file_location(
        "ckb_benchmark_gap_contract", ROOT / "scripts" / "ckb_benchmark.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["ckb_benchmark_gap_contract"] = module
    spec.loader.exec_module(module)
    return module


bench = _load_benchmark()


def _candidate(**overrides: Any) -> bench.EvidenceCandidate:
    base: dict[str, Any] = {
        "case_id": "gold-06-bad-ocr",
        "question_id": "q-bad-ocr",
        "document_id": "doc-6a",
        "source_span_id": "doc-6a:s1",
        "quote": "amount readable",
        "score": 0.9,
        "source": "rag",
    }
    base.update(overrides)
    return bench.EvidenceCandidate(**base)


def _result(
    candidates: list[Any],
    *,
    gaps: list[Any] | None = None,
    gaps_invalid: str | None = None,
    case_id: str = "gold-06-bad-ocr",
    question_id: str = "q-bad-ocr",
) -> bench.ProviderResult:
    return bench.ProviderResult(
        case_id=case_id,
        question_id=question_id,
        candidates=candidates,
        latency_ms=1.0,
        provider_name="fixture",
        gaps=gaps or [],
        gaps_invalid=gaps_invalid,
        raw={},
    )


def _gap(**overrides: Any) -> bench.GapSignal:
    base: dict[str, Any] = {
        "type": "ocr_uncertainty",
        "reason": "date unreadable",
        "span_id": "doc-6a:s2",
        "expected_event": "",
        "aspect": "date",
        "document_id": "doc-6a",
        "metadata": {},
    }
    base.update(overrides)
    return bench.GapSignal(**base)


def _gold06_case() -> dict[str, Any]:
    manifest = bench.load_manifest(GOLD / "manifest.json")
    by_key = {bench._case_key(case): case for case in manifest}
    return by_key["gold-06-bad-ocr::q-bad-ocr"]


def _non_gap_case() -> dict[str, Any]:
    manifest = bench.load_manifest(GOLD / "manifest.json")
    by_key = {bench._case_key(case): case for case in manifest}
    return by_key["gold-01-multi-doc-same-fact::q-same-fact"]


def test_gap_status_gap_detected_when_explicit_signal_matches() -> None:
    case = _gold06_case()
    metrics = bench.compute_metrics(
        case,
        _result([_candidate()], gaps=[_gap()]),
    )
    gap = metrics["gap_detection"]
    assert gap["status"] == "ok"
    assert gap["gap_status"] == "gap_detected"
    assert gap["value"] == 1.0


def test_gap_status_no_candidates_when_empty_and_gap_not_declared() -> None:
    case = _non_gap_case()
    metrics = bench.compute_metrics(
        case,
        _result(
            [],
            case_id="gold-01-multi-doc-same-fact",
            question_id="q-same-fact",
        ),
    )
    gap = metrics["gap_detection"]
    assert gap["gap_status"] == "no_candidates"
    assert gap["value"] is None
    assert gap["value"] != 1.0


def test_gap_status_candidates_without_gap_when_candidates_present_but_gap_not_declared() -> None:
    case = _non_gap_case()
    metrics = bench.compute_metrics(
        case,
        _result(
            [
                _candidate(
                    case_id="gold-01-multi-doc-same-fact",
                    question_id="q-same-fact",
                    document_id="doc-1a",
                    source_span_id="doc-1a:s1",
                    quote="Сумма перевода 100 000 рублей.",
                )
            ],
            case_id="gold-01-multi-doc-same-fact",
            question_id="q-same-fact",
        ),
    )
    gap = metrics["gap_detection"]
    assert gap["gap_status"] == "candidates_without_gap"
    assert gap["value"] is None


def test_gap_status_wrong_gap_when_gap_signal_type_does_not_match() -> None:
    case = _gold06_case()
    metrics = bench.compute_metrics(
        case,
        _result(
            [_candidate()],
            gaps=[_gap(type="missing_event")],
        ),
    )
    gap = metrics["gap_detection"]
    assert gap["gap_status"] == "wrong_gap"
    assert gap["value"] == 0.0
    assert gap["value"] != 1.0


def test_gap_status_invalid_gap_payload_when_signal_is_broken() -> None:
    case = _gold06_case()
    metrics = bench.compute_metrics(
        case,
        _result([_candidate()], gaps_invalid="gaps[0].type must be non-empty string (x::y)"),
    )
    gap = metrics["gap_detection"]
    assert gap["status"] == "invalid_gap_payload"
    assert gap["gap_status"] == "invalid_gap_payload"
    assert gap["value"] is None


def test_empty_answer_without_gap_object_does_not_score_one() -> None:
    case = _gold06_case()
    metrics = bench.compute_metrics(case, _result([], gaps=[]))
    gap = metrics["gap_detection"]
    assert gap["value"] != 1.0
    assert gap["value"] == 0.0
    assert gap["gap_status"] in {"no_candidates", "candidates_without_gap", "wrong_gap"}


def test_wrong_gap_type_does_not_score_one() -> None:
    case = _gold06_case()
    metrics = bench.compute_metrics(
        case,
        _result([], gaps=[_gap(type="wrong_type")]),
    )
    gap = metrics["gap_detection"]
    assert gap["value"] != 1.0
    assert gap["value"] == 0.0
    assert gap["gap_status"] == "wrong_gap"


def test_valid_matched_gap_scores_one() -> None:
    case = _gold06_case()
    metrics = bench.compute_metrics(
        case,
        _result([_candidate()], gaps=[_gap(type="ocr_uncertainty", span_id="doc-6a:s2", aspect="date")]),
    )
    gap = metrics["gap_detection"]
    assert gap["value"] == 1.0
    assert gap["gap_status"] == "gap_detected"


def test_expected_gap_true_without_expected_gaps_fails_validation() -> None:
    bad = {
        "case_id": "case-x",
        "question_id": "q-x",
        "task_type": "gap",
        "split": "dev",
        "version": "v1",
        "input_refs": [{"document_id": "doc-1", "version_id": "v1"}],
        "gold_refs": [],
        "expected_spans": [],
        "gold_spans": [],
        "expected_conflicts": [],
        "expected_gaps": [],
        "expected_gap": True,
    }
    with pytest.raises(bench.BenchmarkError, match="expected_gap=true requires non-empty expected_gaps"):
        bench.validate_manifest_case(bad, index=0)


def test_gold06_aspect_gap_detected_but_empty_answer_is_not() -> None:
    case = _gold06_case()

    detected = bench.compute_metrics(
        case,
        _result(
            [_candidate()],  # evidence span present, bad span not surfaced
            gaps=[
                _gap(
                    type="ocr_uncertainty",
                    document_id="doc-6a",
                    span_id="doc-6a:s2",
                    aspect="date",
                    reason="date unreadable",
                )
            ],
        ),
    )["gap_detection"]
    assert detected["gap_status"] == "gap_detected"
    assert detected["value"] == 1.0

    empty = bench.compute_metrics(case, _result([], gaps=[]))["gap_detection"]
    assert empty["gap_status"] != "gap_detected"
    assert empty["value"] != 1.0
    assert empty["value"] == 0.0


def test_provider_result_parses_gaps_and_rejects_broken_payload_shape() -> None:
    case = _gold06_case()
    raw = {
        "case_id": case["case_id"],
        "question_id": case["question_id"],
        "provider_name": "fixture",
        "latency_ms": 1.0,
        "candidates": [],
        "gaps": [
            {
                "type": "ocr_uncertainty",
                "reason": "bad date",
                "span_id": "doc-6a:s2",
                "aspect": "date",
            }
        ],
    }
    parsed = bench._provider_result_from_raw(raw, case=case, default_provider_name="x", default_source="rag")
    assert len(parsed.gaps) == 1
    assert parsed.gaps[0].span_id == "doc-6a:s2"
    assert parsed.gaps_invalid is None

    broken = dict(raw)
    broken["gaps"] = [{"type": "ocr_uncertainty", "reason": "x"}]  # missing binding
    parsed_broken = bench._provider_result_from_raw(
        broken, case=case, default_provider_name="x", default_source="rag"
    )
    assert parsed_broken.gaps == []
    assert parsed_broken.gaps_invalid is not None
