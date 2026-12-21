import importlib.util
import io
import json
import sys
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
GOLD = ROOT / "backend" / "tests" / "fixtures" / "ckb_gold"


def _load_benchmark() -> Any:
    spec = importlib.util.spec_from_file_location(
        "ckb_benchmark_run_kind_contract", ROOT / "scripts" / "ckb_benchmark.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["ckb_benchmark_run_kind_contract"] = module
    spec.loader.exec_module(module)
    return module


bench = _load_benchmark()


def _run_main(argv: list[str]) -> tuple[int, str, str]:
    stdout = io.StringIO()
    stderr = io.StringIO()
    with redirect_stdout(stdout), redirect_stderr(stderr):
        code = bench.main(argv)
    return code, stdout.getvalue(), stderr.getvalue()


def _load_manifest_cases() -> list[dict[str, Any]]:
    return bench.load_manifest(GOLD / "manifest.json")


def _provider_payloads() -> tuple[dict[str, Any], dict[str, Any]]:
    rag = bench.load_json(GOLD / "provider_results_rag.json")
    ckb = bench.load_json(GOLD / "provider_results_ckb.json")
    assert isinstance(rag, dict)
    assert isinstance(ckb, dict)
    return rag, ckb


def _make_report(**overrides: Any) -> dict[str, Any]:
    report: dict[str, Any] = {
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
        "summary": {"total_cases": 0, "ok_cases": 0, "error_cases": 0},
        "manifest": {},
        "aggregate_metrics": {},
        "cases": [],
        "errors": [],
    }
    report.update(overrides)
    return report


def test_fixture_provider_is_marked_oracle_fixture_and_not_claimable() -> None:
    cases = _load_manifest_cases()
    rag_payload, _ = _provider_payloads()
    rag_provider = bench.FixtureProvider("rag_fixture", rag_payload, source="rag")

    report = bench.run_benchmark(
        cases,
        mode="A",
        rag_provider=rag_provider,
        manifest_metadata=bench.build_manifest_metadata(GOLD / "manifest.json", cases),
    )

    assert report["run_kind"] == "smoke_oracle_fixture"
    assert report["candidate_source_kind"] == "oracle_fixture"
    assert report["real_metrics_claimed"] is False
    assert report["claims_allowed"] is False
    assert "oracle_fixture" in report["claim_block_reason"]
    assert "quality claims" in report["claim_block_reason"].lower() or "forbidden" in report["claim_block_reason"].lower()
    assert report["summary"]["run_kind"] == "smoke_oracle_fixture"
    assert report["summary"]["candidate_source_kind"] == "oracle_fixture"
    assert report["summary"]["claims_allowed"] is False


def test_assert_quality_claims_allowed_rejects_oracle_and_evaluation_trace_d012() -> None:
    oracle = _make_report(
        run_kind="smoke_oracle_fixture",
        candidate_source_kind="oracle_fixture",
        claims_allowed=False,
        claim_block_reason=(
            "candidate_source_kind=oracle_fixture: candidates come from hand-crafted/oracle fixtures; "
            "aggregated quality claims are forbidden (P0-E/D1)."
        ),
    )
    with pytest.raises(bench.BenchmarkError, match="quality claims are forbidden"):
        bench.assert_quality_claims_allowed(oracle)

    evaluation_trace = _make_report(
        run_kind="evaluation_trace",
        candidate_source_kind="real_trace",
        claims_allowed=False,
        claim_block_reason=(
            "quality claims are forbidden until real gold/adjudication exists (D-012); "
            "harness metrics are non-claimable in this mode."
        ),
    )
    # D-012: even evaluation_trace is non-claimable until real adjudication exists.
    with pytest.raises(bench.BenchmarkError, match="D-012|quality claims are forbidden"):
        bench.assert_quality_claims_allowed(evaluation_trace)


def test_normalize_report_preserves_run_kind_fields_and_rejects_missing_fail_closed() -> None:
    raw = _make_report(
        summary={
            "total_cases": 1,
            "ok_cases": 1,
            "error_cases": 0,
            "fail_closed": True,
            "real_metrics_claimed": False,
            "run_kind": "smoke_oracle_fixture",
            "candidate_source_kind": "oracle_fixture",
            "claims_allowed": False,
            "claim_block_reason": "candidate_source_kind=oracle_fixture: forbidden (P0-E/D1).",
        }
    )

    normalized = bench.normalize_report(raw)
    assert normalized["run_kind"] == "smoke_oracle_fixture"
    assert normalized["candidate_source_kind"] == "oracle_fixture"
    assert normalized["real_metrics_claimed"] is False
    assert normalized["claims_allowed"] is False
    assert "oracle_fixture" in normalized["claim_block_reason"]

    for field in (
        "run_kind",
        "candidate_source_kind",
        "real_metrics_claimed",
        "claims_allowed",
        "claim_block_reason",
    ):
        bad = dict(raw)
        bad.pop(field)
        with pytest.raises(bench.BenchmarkError, match="missing required fields"):
            bench.normalize_report(bad)


def test_normalize_report_rejects_invalid_run_kind_and_source_kind() -> None:
    bad_kind = _make_report(run_kind="bad_kind")
    with pytest.raises(bench.BenchmarkError, match="run_kind"):
        bench.normalize_report(bad_kind)

    bad_source = _make_report(candidate_source_kind="bad_source")
    with pytest.raises(bench.BenchmarkError, match="candidate_source_kind"):
        bench.normalize_report(bad_source)


def test_cli_rejects_invalid_run_kind(tmp_path: Path) -> None:
    out = tmp_path / "report.json"
    code_or_err: Any
    try:
        code_or_err = bench.main(
            [
                "--manifest",
                str(GOLD / "manifest.json"),
                "--mode",
                "A",
                "--rag-results",
                str(GOLD / "provider_results_rag.json"),
                "--run-kind",
                "not_a_real_kind",
                "--out",
                str(out),
            ]
        )
    except SystemExit as exc:
        code_or_err = exc.code
    # argparse should reject invalid choice
    assert code_or_err != 0


def test_evaluation_trace_reflected_in_report_but_claims_still_blocked() -> None:
    class _EmptyProvider:
        name = "empty_real_trace"

        def retrieve(self, case: dict[str, Any]) -> bench.ProviderResult:
            return bench.ProviderResult(
                case_id=str(case["case_id"]),
                question_id=str(case["question_id"]),
                candidates=[],
                latency_ms=0.0,
                provider_name=self.name,
                raw={"source": "real_trace"},
                raw_candidates=[],
            )

    cases = [
        {
            "case_id": "case-real-trace",
            "question_id": "q-real-trace",
            "task_type": "simple",
            "split": "dev",
            "version": "v1",
            "input_refs": [{"document_id": "doc-1", "version_id": "v1"}],
            "gold_refs": [],
            "expected_spans": [],
            "gold_spans": [],
            "expected_conflicts": [],
            "expected_conflict_groups": [],
            "expected_gaps": [],
            "expected_gap": False,
        }
    ]

    report = bench.run_benchmark(
        cases,
        mode="A",
        rag_provider=_EmptyProvider(),
        manifest_metadata={
            "manifest_path": "synthetic",
            "manifest_sha256": "x",
            "manifest_version": bench.MANIFEST_VERSION,
            "case_count": 1,
            "cases": [],
        },
        run_kind="evaluation_trace",
        candidate_source_kind="real_trace",
        ckb_source=None,
    )
    normalized = bench.normalize_report(report)
    for payload in (report, normalized):
        assert payload["run_kind"] == "evaluation_trace"
        assert payload["candidate_source_kind"] == "real_trace"
        assert payload["real_metrics_claimed"] is False
        assert payload["claims_allowed"] is False
        assert "D-012" in payload["claim_block_reason"]


def test_cli_rejects_conflicting_candidate_source_kind_for_fixture_provider() -> None:
    with pytest.raises(bench.BenchmarkError, match="conflicts with provider wiring"):
        bench.main(
            [
                "--manifest",
                str(GOLD / "manifest.json"),
                "--mode",
                "A",
                "--rag-results",
                str(GOLD / "provider_results_rag.json"),
                "--run-kind",
                "evaluation_trace",
                "--candidate-source-kind",
                "real_trace",
            ]
        )


def test_cli_evaluation_trace_reflected_in_report_for_non_fixture_provider(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class _EmptyProvider:
        name = "empty_projection"

        def retrieve(self, case: dict[str, Any]) -> bench.ProviderResult:
            return bench.ProviderResult(
                case_id=str(case["case_id"]),
                question_id=str(case["question_id"]),
                candidates=[],
                latency_ms=0.0,
                provider_name=self.name,
                raw={"source": "synthetic_projection"},
                raw_candidates=[],
            )

    def _fake_build_ckb_provider(*, args: Any, cases: list[dict[str, Any]]) -> Any:
        return _EmptyProvider()

    monkeypatch.setattr(bench, "_build_ckb_provider", _fake_build_ckb_provider)

    out = tmp_path / "report.json"
    norm = tmp_path / "norm.json"
    code, stdout, stderr = _run_main(
        [
            "--manifest",
            str(GOLD / "manifest.json"),
            "--mode",
            "B",
            "--ckb-source",
            "projection",
            "--ckb-projection",
            str(tmp_path / "dummy_projection.json"),
            "--run-kind",
            "evaluation_trace",
            "--candidate-source-kind",
            "synthetic_projection",
            "--out",
            str(out),
            "--normalized-out",
            str(norm),
        ]
    )
    assert code == 0
    raw = json.loads(out.read_text(encoding="utf-8"))
    normalized = json.loads(norm.read_text(encoding="utf-8"))
    for payload in (raw, normalized):
        assert payload["run_kind"] == "evaluation_trace"
        assert payload["candidate_source_kind"] == "synthetic_projection"
        assert payload["real_metrics_claimed"] is False
        assert payload["claims_allowed"] is False
        assert "D-012" in payload["claim_block_reason"]
    combined = stdout + stderr
    assert "run_kind=evaluation_trace" in combined
    assert "candidate_source_kind=synthetic_projection" in combined
    assert "claims_allowed=false" in combined


def test_cli_banner_contains_required_fields_for_oracle_fixture(capsys: pytest.CaptureFixture[str]) -> None:
    code = bench.main(
        [
            "--manifest",
            str(GOLD / "manifest.json"),
            "--mode",
            "A",
            "--rag-results",
            str(GOLD / "provider_results_rag.json"),
        ]
    )
    captured = capsys.readouterr()
    combined = captured.out + captured.err
    assert code == 0
    assert "run_kind=smoke_oracle_fixture" in combined
    assert "candidate_source_kind=oracle_fixture" in combined
    assert "claims_allowed=false" in combined
    assert "quality claims запрещены" in combined


def test_claims_allowed_true_is_rejected_by_contract() -> None:
    bad = _make_report(claims_allowed=True, claim_block_reason="should not be allowed")
    with pytest.raises(bench.BenchmarkError, match="claims_allowed=true is forbidden"):
        bench.validate_run_kind_contract(bad)
