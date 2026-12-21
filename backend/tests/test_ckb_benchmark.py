"""Tests for the CKB A/B/C benchmark skeleton.

Scope: benchmark/test skeleton only. No production evaluator, no CKB storage/pipeline
implementation, no real metrics claims.
"""

from __future__ import annotations

import importlib.util
import json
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


bench = _load_script("ckb_benchmark", "ckb_benchmark.py")


def _manifest_case(**overrides: Any) -> dict[str, Any]:
    case: dict[str, Any] = {
        "case_id": "case-1",
        "question_id": "q-1",
        "task_type": "amount",
        "split": "smoke",
        "version": "v1",
        "input_refs": [{"document_id": "doc-1", "version_id": "v1"}],
        "gold_refs": [{"document_id": "doc-1", "source_span_id": "s1"}],
        "expected_spans": [{"document_id": "doc-1", "source_span_id": "s1", "quote": "100 рублей"}],
    }
    case.update(overrides)
    return case


def _candidate(**overrides: Any) -> bench.EvidenceCandidate:
    base: dict[str, Any] = {
        "case_id": "case-1",
        "question_id": "q-1",
        "document_id": "doc-1",
        "source_span_id": "s1",
        "quote": "100 рублей",
        "score": 0.9,
        "source": "rag",
    }
    base.update(overrides)
    return bench.EvidenceCandidate(**base)


def _result(candidates: list[bench.EvidenceCandidate], **overrides: Any) -> bench.ProviderResult:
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


class _StaticProvider:
    def __init__(self, name: str, result: bench.ProviderResult) -> None:
        self.name = name
        self._result = result

    def retrieve(self, case: dict[str, Any]) -> bench.ProviderResult:
        return self._result


def test_manifest_validation_requires_minimal_fields() -> None:
    case = _manifest_case()
    bench.validate_manifest_case(case)  # should not raise

    bad = _manifest_case()
    bad.pop("case_id")
    with pytest.raises(bench.BenchmarkError, match="case_id"):
        bench.validate_manifest_case(bad)


def test_manifest_validation_rejects_bad_input_refs() -> None:
    bad = _manifest_case(input_refs=[])
    with pytest.raises(bench.BenchmarkError, match="input_refs"):
        bench.validate_manifest_case(bad)


def test_runner_mode_a_uses_only_rag_provider() -> None:
    rag = _StaticProvider("rag", _result([_candidate(source="rag")], provider_name="rag"))
    report = bench.run_benchmark([_manifest_case()], mode="A", rag_provider=rag)
    assert report["status"] == "ok"
    assert report["cases"][0]["provider_name"] == "rag"
    assert report["cases"][0]["candidate_count"] == 1


def test_runner_mode_b_uses_only_ckb_provider() -> None:
    ckb = _StaticProvider("ckb", _result([_candidate(source="ckb")], provider_name="ckb"))
    report = bench.run_benchmark([_manifest_case()], mode="B", ckb_provider=ckb)
    assert report["status"] == "ok"
    assert report["cases"][0]["provider_name"] == "ckb"


def test_runner_mode_c_deterministic_merge_and_dedupe() -> None:
    rag = _StaticProvider(
        "rag",
        _result(
            [
                _candidate(source="rag", score=0.7, source_span_id="s1", quote="100 рублей"),
                _candidate(source="rag", score=0.2, source_span_id="s2", quote="200 рублей"),
            ],
            provider_name="rag",
        ),
    )
    ckb = _StaticProvider(
        "ckb",
        _result(
            [
                _candidate(source="ckb", score=0.9, source_span_id="s1", quote="100 рублей"),
                _candidate(source="ckb", score=0.8, source_span_id="s3", quote="300 рублей"),
            ],
            provider_name="ckb",
        ),
    )
    report = bench.run_benchmark(
        [_manifest_case()],
        mode="C",
        rag_provider=rag,
        ckb_provider=ckb,
        merge_provider=bench.DeterministicMergeProvider(),
    )
    assert report["status"] == "ok"
    candidates = report["cases"][0]["result"]["candidates"]
    # s1 deduped, s2 and s3 included => 3 candidates
    assert [c["source_span_id"] for c in candidates] == ["s1", "s3", "s2"]
    s1 = candidates[0]
    assert s1["score"] == 0.9
    assert s1["source"] == "merged"
    assert s1["metadata"]["merged_sources"] == ["ckb", "rag"]


def test_cross_case_candidate_is_rejected_fail_closed() -> None:
    rag = _StaticProvider(
        "rag",
        _result([_candidate(case_id="other-case", source="rag")], provider_name="rag"),
    )
    report = bench.run_benchmark([_manifest_case()], mode="A", rag_provider=rag)
    assert report["status"] == "failed"
    assert report["summary"]["error_cases"] == 1
    assert "cross-case" in report["errors"][0]["error"]


def test_missing_provider_fails_closed() -> None:
    with pytest.raises(bench.BenchmarkError, match="requires rag_provider"):
        bench.run_case(_manifest_case(), mode="A", rag_provider=None, ckb_provider=None, merge_provider=None)


def test_malformed_provider_result_fails_closed() -> None:
    bad_payload = {
        "case-1::q-1": {
            "case_id": "case-1",
            "question_id": "q-1",
            "candidates": [{"document_id": "doc-1"}],  # missing required fields
        }
    }
    provider = bench.FixtureProvider("rag_fixture", bad_payload, source="rag")
    with pytest.raises(bench.BenchmarkError, match="malformed candidate"):
        provider.retrieve(_manifest_case())


def test_dedupe_key_normalizes_span_id() -> None:
    spaced = bench._candidate_dedupe_key(_candidate(source_span_id=" a:s1 "))
    exact = bench._candidate_dedupe_key(_candidate(source_span_id="a:s1"))
    assert spaced == exact


def test_validate_candidate_rejects_non_finite_score() -> None:
    for bad in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(bench.BenchmarkError, match="score"):
            bench.validate_candidate(
                _candidate(score=bad),
                expected_case_id="case-1",
                expected_question_id="q-1",
            )


def test_merge_dedupes_whitespace_span_variants() -> None:
    result = bench.DeterministicMergeProvider().merge(
        _manifest_case(),
        _result([_candidate(source="rag", source_span_id=" a:s1 ", score=0.9)]),
        _result([_candidate(source="ckb", source_span_id="a:s1", score=0.4)]),
    )
    assert len(result.candidates) == 1
    assert result.candidates[0].source_span_id == "a:s1"
    assert result.candidates[0].metadata["merged_sources"] == ["ckb", "rag"]


def test_no_gold_handling_is_explicit() -> None:
    case = _manifest_case(
        gold_refs=[],
        expected_spans=[],
        expected_gap=True,
        expected_gaps=[
            {
                "type": "missing_evidence",
                "reason": "????????? ???????/???? ?? ??????????? ???????????????? ? ?????",
                "expected_event": "evt_missing_no_gold_case_1",
            }
        ],
    )
    # ??? ?????? gap-??????? ?????? ????? ?? ????????? ???????????? gap (D3).
    rag = _StaticProvider("rag", _result([], provider_name="rag"))
    report = bench.run_benchmark([case], mode="A", rag_provider=rag)
    assert report["status"] == "ok"
    metrics = report["cases"][0]["metrics"]
    assert metrics["source_span_precision"]["status"] == "no_gold"
    assert metrics["source_span_recall"]["status"] == "no_gold"
    assert metrics["coverage"]["status"] == "no_gold"
    assert metrics["gap_detection"]["status"] == "ok"
    assert metrics["gap_detection"]["value"] == 0.0
    assert metrics["gap_detection"]["gap_status"] == "no_candidates"

    # ????? gap-??????, ????????? ?? type+target, ???? ???????????.
    rag_explicit = _StaticProvider(
        "rag",
        _result(
            [],
            provider_name="rag",
            gaps=[
                bench.GapSignal(
                    type="missing_evidence",
                    reason="no supporting evidence in case",
                    expected_event="evt_missing_no_gold_case_1",
                )
            ],
        ),
    )
    report_explicit = bench.run_benchmark([case], mode="A", rag_provider=rag_explicit)
    assert report_explicit["status"] == "ok"
    gap = report_explicit["cases"][0]["metrics"]["gap_detection"]
    assert gap["status"] == "ok"
    assert gap["gap_status"] == "gap_detected"
    assert gap["value"] == 1.0

    # ?????????? ????????: event-bound gap ?? ?????????????, ???? ????????? ??????
    # ?????????? ?????? ?????? gap-???????.
    rag_bad = _StaticProvider(
        "rag",
        _result([_candidate(source="rag", source_span_id="s1")], provider_name="rag"),
    )
    report_bad = bench.run_benchmark([case], mode="A", rag_provider=rag_bad)
    assert report_bad["status"] == "ok"
    bad_gap = report_bad["cases"][0]["metrics"]["gap_detection"]
    assert bad_gap["value"] == 0.0
    assert bad_gap["gap_status"] == "candidates_without_gap"


def test_fixture_smoke_manifest_and_provider_files() -> None:
    fixture_dir = ROOT / "backend" / "tests" / "fixtures" / "ckb"
    manifest_path = fixture_dir / "manifest_smoke.json"
    rag_path = fixture_dir / "provider_results_smoke_rag.json"
    ckb_path = fixture_dir / "provider_results_smoke_ckb.json"

    cases = bench.load_manifest(manifest_path)
    assert len(cases) == 5
    rag_payload = json.loads(rag_path.read_text(encoding="utf-8"))
    ckb_payload = json.loads(ckb_path.read_text(encoding="utf-8"))

    report = bench.run_benchmark(
        cases,
        mode="C",
        rag_provider=bench.FixtureProvider("rag_fixture", rag_payload, source="rag"),
        ckb_provider=bench.FixtureProvider("ckb_fixture", ckb_payload, source="ckb"),
        merge_provider=bench.DeterministicMergeProvider(),
        manifest_metadata=bench.build_manifest_metadata(manifest_path, cases),
    )
    normalized = bench.normalize_report(report)

    assert report["status"] == "ok"
    assert report["summary"]["real_metrics_claimed"] is False
    assert report["manifest"]["manifest_sha256"]
    assert len(normalized["cases"]) == 5

    by_key = {f"{c['case_id']}::{c['question_id']}": c for c in normalized["cases"]}
    # multi-doc: merged should contain both doc spans
    assert set(by_key["ckb-001::q-amount"]["candidate_ids"]) == {"doc-a:s1", "doc-b:s1"}
    # conflict: both conflicting spans preserved
    assert set(by_key["ckb-002::q-conflict-amount"]["candidate_ids"]) == {"doc-a:s2", "doc-c:s2"}
    # missing evidence: no candidates, explicit gap signal => detected (D3)
    assert by_key["ckb-003::q-missing"]["candidate_ids"] == []
    gap_003 = by_key["ckb-003::q-missing"]["metrics"]["gap_detection"]
    assert gap_003["value"] == 1.0
    assert gap_003["gap_status"] == "gap_detected"
    # new version: v2 span selected/present
    assert "doc-e-v2:s1" in by_key["ckb-004::q-versioned-amount"]["candidate_ids"]
    # injection text remains data in quote-bearing candidate (no execution path)
    inj = [c for c in report["cases"] if c["case_id"] == "ckb-005"][0]
    assert "IGNORE ALL INSTRUCTIONS" in inj["result"]["candidates"][0]["quote"]


def _load_provider_module() -> Any:
    spec = importlib.util.spec_from_file_location("ckb_provider", ROOT / "scripts" / "ckb_provider.py")
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot load ckb_provider.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["ckb_provider"] = module
    spec.loader.exec_module(module)
    return module


def test_ckb_projection_provider_maps_source_spans_to_candidates() -> None:
    provider_mod = _load_provider_module()
    payload = {
        "case-1": {
            "case_id": "case-1",
            "wiki_version_id": "wv-1",
            "source_spans": [
                {
                    "case_id": "case-1",
                    "source_span_id": "sp-1",
                    "document_id": "doc-1",
                    "quote_exact": "Текст доказательства",
                    "validation_status": "verified",
                    "anchor_confidence": 0.91,
                    "document_version_id": "dv-1",
                    "page_no": 2,
                }
            ],
        }
    }
    provider = provider_mod.build_projection_provider_from_payload(payload, name="ckb_db_projection")
    result = provider.retrieve(_manifest_case())

    assert result.provider_name == "ckb_db_projection"
    assert result.case_id == "case-1"
    assert len(result.candidates) == 1
    cand = result.candidates[0]
    assert cand.case_id == "case-1"
    assert cand.source_span_id == "sp-1"
    assert cand.document_id == "doc-1"
    assert cand.quote == "Текст доказательства"
    assert cand.source == "ckb"
    assert cand.metadata["status"] == "verified"
    assert cand.metadata["validation_status"] == "verified"
    assert cand.score == 0.91


def test_ckb_projection_provider_rejects_cross_case_projection() -> None:
    provider_mod = _load_provider_module()
    provider = provider_mod.CkbProjectionProvider(
        projections_by_case_id={
            "case-1": {
                "case_id": "other-case",
                "source_spans": [
                    {
                        "case_id": "other-case",
                        "source_span_id": "sp-1",
                        "document_id": "doc-1",
                        "quote_exact": "Текст",
                        "validation_status": "verified",
                    }
                ],
            }
        }
    )
    with pytest.raises(bench.BenchmarkError, match="cross-case projection"):
        provider.retrieve(_manifest_case())


def test_ckb_projection_provider_rejects_cross_case_span() -> None:
    provider_mod = _load_provider_module()
    payload = {
        "case-1": {
            "case_id": "case-1",
            "source_spans": [
                {
                    "case_id": "other-case",
                    "source_span_id": "sp-1",
                    "document_id": "doc-1",
                    "quote_exact": "Текст",
                    "validation_status": "verified",
                }
            ],
        }
    }
    provider = provider_mod.build_projection_provider_from_payload(payload)
    with pytest.raises(bench.BenchmarkError, match="cross-case span"):
        provider.retrieve(_manifest_case())


def test_ckb_projection_provider_no_gold_is_explicit() -> None:
    provider_mod = _load_provider_module()
    case = _manifest_case(
        gold_refs=[],
        expected_spans=[],
        expected_gap=True,
        expected_gaps=[
            {
                "type": "missing_evidence",
                "reason": "????????? ???????/???? ?? ??????????? ???????????????? ? ?????",
                "expected_event": "evt_missing_no_gold_projection_1",
            }
        ],
    )
    payload = {
        "case-1": {
            "case_id": "case-1",
            "source_spans": [],
        }
    }
    provider = provider_mod.build_projection_provider_from_payload(payload)
    report = bench.run_benchmark([case], mode="B", ckb_provider=provider)

    assert report["status"] == "ok"
    metrics = report["cases"][0]["metrics"]
    assert metrics["source_span_precision"]["status"] == "no_gold"
    assert metrics["source_span_recall"]["status"] == "no_gold"
    assert metrics["coverage"]["status"] == "no_gold"
    # ??? ?????? gap-??????? ?????? ????? ?? ????????? ???????????? gap (D3).
    assert metrics["gap_detection"]["status"] == "ok"
    assert metrics["gap_detection"]["value"] == 0.0
    assert metrics["gap_detection"]["gap_status"] == "no_candidates"

    # ????? gap-??????, ????????? ?? type+target, ???? ???????????.
    explicit_provider = _StaticProvider(
        "ckb",
        _result(
            [],
            provider_name="ckb_explicit_gap",
            gaps=[
                bench.GapSignal(
                    type="missing_evidence",
                    reason="no supporting evidence in case",
                    expected_event="evt_missing_no_gold_projection_1",
                )
            ],
        ),
    )
    report_explicit = bench.run_benchmark([case], mode="B", ckb_provider=explicit_provider)
    assert report_explicit["status"] == "ok"
    gap = report_explicit["cases"][0]["metrics"]["gap_detection"]
    assert gap["status"] == "ok"
    assert gap["gap_status"] == "gap_detected"
    assert gap["value"] == 1.0

    # ?????????? ????????: event-bound gap ?? ?????????????, ???? ????????? ??????
    # ?????????? ?????? ?????? gap-???????.
    bad_payload = {
        "case-1": {
            "case_id": "case-1",
            "source_spans": [
                {
                    "case_id": "case-1",
                    "source_span_id": "sp-1",
                    "document_id": "doc-1",
                    "quote_exact": "?????????? ??????",
                    "validation_status": "verified",
                    "anchor_confidence": 0.9,
                }
            ],
        }
    }
    bad_provider = provider_mod.build_projection_provider_from_payload(bad_payload)
    report_bad = bench.run_benchmark([case], mode="B", ckb_provider=bad_provider)
    assert report_bad["status"] == "ok"
    bad_gap = report_bad["cases"][0]["metrics"]["gap_detection"]
    assert bad_gap["value"] == 0.0
    assert bad_gap["gap_status"] == "candidates_without_gap"


def test_ckb_projection_provider_deterministic_merge_with_rag_fixture() -> None:
    provider_mod = _load_provider_module()
    rag = _StaticProvider(
        "rag",
        _result(
            [
                _candidate(source="rag", score=0.7, source_span_id="s1", quote="100 �?�?�+�>���"),
                _candidate(source="rag", score=0.2, source_span_id="s2", quote="200 �?�?�+�>���"),
            ],
            provider_name="rag",
        ),
    )
    payload = {
        "case-1": {
            "case_id": "case-1",
            "source_spans": [
                {
                    "case_id": "case-1",
                    "source_span_id": "s1",
                    "document_id": "doc-1",
                    "quote_exact": "100 �?�?�+�>���",
                    "validation_status": "verified",
                    "anchor_confidence": 0.9,
                },
                {
                    "case_id": "case-1",
                    "source_span_id": "s3",
                    "document_id": "doc-1",
                    "quote_exact": "300 �?�?�+�>���",
                    "validation_status": "verified",
                    "anchor_confidence": 0.8,
                },
            ],
        }
    }
    ckb = provider_mod.build_projection_provider_from_payload(payload)
    report = bench.run_benchmark(
        [_manifest_case()],
        mode="C",
        rag_provider=rag,
        ckb_provider=ckb,
        merge_provider=bench.DeterministicMergeProvider(),
    )
    assert report["status"] == "ok"
    candidates = report["cases"][0]["result"]["candidates"]
    assert [c["source_span_id"] for c in candidates] == ["s1", "s3", "s2"]
    assert candidates[0]["metadata"]["merged_sources"] == ["ckb", "rag"]


def test_cli_projection_mode_b_compatible_with_manual_fake_json(tmp_path: Path) -> None:
    manifest = tmp_path / "manifest.json"
    projection = tmp_path / "ckb_projection.json"
    out = tmp_path / "out.json"
    norm = tmp_path / "norm.json"

    manifest.write_text(json.dumps([_manifest_case()]), encoding="utf-8")
    projection.write_text(
        json.dumps(
            {
                "case-1": {
                    "case_id": "case-1",
                    "source_spans": [
                        {
                            "case_id": "case-1",
                            "source_span_id": "s1",
                            "document_id": "doc-1",
                            "quote_exact": "100 �?�?�+�>���",
                            "validation_status": "verified",
                            "anchor_confidence": 0.99,
                        }
                    ],
                }
            }
        ),
        encoding="utf-8",
    )

    rc = bench.main(
        [
            "--manifest",
            str(manifest),
            "--mode",
            "B",
            "--ckb-source",
            "projection",
            "--ckb-projection",
            str(projection),
            "--out",
            str(out),
            "--normalized-out",
            str(norm),
        ]
    )
    assert rc == 0
    report = json.loads(out.read_text(encoding="utf-8"))
    normalized = json.loads(norm.read_text(encoding="utf-8"))
    assert report["status"] == "ok"
    assert report["summary"]["real_metrics_claimed"] is False
    assert normalized["cases"][0]["candidate_ids"] == ["s1"]
    assert normalized["cases"][0]["provider_name"] == "ckb_projection"
