"""Тесты для scripts/kaggle/eval_stats.py (статистика повторных прогонов eval)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _load() -> object:
    spec = importlib.util.spec_from_file_location(
        "eval_stats", ROOT / "scripts" / "kaggle" / "eval_stats.py"
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot load eval_stats.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["eval_stats"] = module
    spec.loader.exec_module(module)
    return module


stats = _load()


def _write_results(path: Path, arm_metrics: dict[str, object], arm_name: str = "arm") -> Path:
    payload = {"arms": {arm_name: arm_metrics}, "details": []}
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


class TestSummarize:
    def test_mean_std_min_max(self) -> None:
        result = stats.summarize([1.0, 2.0, 3.0, 4.0])
        assert result["n"] == 4
        assert result["mean"] == pytest.approx(2.5)
        assert result["min"] == 1.0
        assert result["max"] == 4.0
        # population std: sqrt(((1.5)^2 + (0.5)^2 + (0.5)^2 + (1.5)^2)/4) = sqrt(1.25)
        assert result["std"] == pytest.approx(1.118033988749895)

    def test_empty(self) -> None:
        result = stats.summarize([])
        assert result["n"] == 0
        assert result["mean"] is None


class TestBootstrapCI:
    def test_mean_ci_contains_mean_and_is_ordered(self) -> None:
        values = [0.4, 0.5, 0.6, 0.55, 0.45, 0.52]
        ci = stats.bootstrap_ci_mean(values, n_boot=5000, seed=42)
        assert ci is not None
        lo, hi = ci
        mean = sum(values) / len(values)
        assert lo < mean < hi
        assert 0.3 < lo < hi < 0.7

    def test_deterministic_seed(self) -> None:
        values = [0.1, 0.2, 0.3, 0.4, 0.9, 0.8]
        a = stats.bootstrap_ci_mean(values, n_boot=2000, seed=123)
        b = stats.bootstrap_ci_mean(values, n_boot=2000, seed=123)
        assert a == b

    def test_n_less_than_2_returns_none(self) -> None:
        assert stats.bootstrap_ci_mean([0.5], n_boot=100, seed=0) is None
        assert stats.bootstrap_ci_mean([], n_boot=100, seed=0) is None


class TestBootstrapDelta:
    def test_identical_runs_delta_zero_ci_contains_zero(self) -> None:
        base = [0.5, 0.6, 0.55, 0.58]
        cand = [0.5, 0.6, 0.55, 0.58]
        ci = stats.bootstrap_ci_delta(base, cand, n_boot=4000, seed=7)
        assert ci is not None
        lo, hi = ci
        assert lo <= 0.0 <= hi
        # Одинаковые выборки значений -> CI строго вокруг 0.
        assert lo == pytest.approx(0.0)
        assert hi == pytest.approx(0.0)

    def test_clear_improvement(self) -> None:
        base = [0.40, 0.42, 0.41, 0.43, 0.39]
        cand = [0.70, 0.72, 0.71, 0.73, 0.69]
        ci = stats.bootstrap_ci_delta(base, cand, n_boot=5000, seed=0)
        assert ci is not None
        lo, hi = ci
        assert lo > 0.2
        assert hi > lo

    def test_n_less_than_2_returns_none(self) -> None:
        assert stats.bootstrap_ci_delta([0.1], [0.2, 0.3], n_boot=100, seed=0) is None
        assert stats.bootstrap_ci_delta([0.1, 0.2], [0.3], n_boot=100, seed=0) is None

    def test_independent_when_sizes_differ(self) -> None:
        # Разные длины выборок: используется независимый bootstrap, не парный.
        base = [0.4, 0.5, 0.45]
        cand = [0.6, 0.65]
        ci = stats.bootstrap_ci_delta(base, cand, n_boot=3000, seed=1)
        assert ci is not None
        lo, hi = ci
        assert lo < hi


class TestWilson:
    def test_zero_zero_returns_none(self) -> None:
        assert stats.wilson_ci(0, 0) is None

    def test_19_of_21_around_0905(self) -> None:
        ci = stats.wilson_ci(19, 21)
        assert ci is not None
        lo, hi = ci
        point = 19 / 21
        assert lo < point < hi
        # Wilson 95% for 19/21: (0.7109, 0.9735)
        assert lo == pytest.approx(0.7109, abs=0.01)
        assert hi == pytest.approx(0.9735, abs=0.01)

    def test_full_success(self) -> None:
        ci = stats.wilson_ci(5, 5)
        assert ci is not None
        lo, hi = ci
        assert lo > 0.5
        assert hi == pytest.approx(1.0)

    def test_zero_success(self) -> None:
        ci = stats.wilson_ci(0, 10)
        assert ci is not None
        lo, hi = ci
        assert lo == pytest.approx(0.0)
        assert hi < 0.4

    def test_invalid_raises(self) -> None:
        with pytest.raises(ValueError):
            stats.wilson_ci(5, 2)


class TestLoadAndCollect:
    def test_load_results_from_dir(self, tmp_path: Path) -> None:
        run_dir = tmp_path / "run1"
        run_dir.mkdir()
        _write_results(
            run_dir / "results.json",
            {"fact_recall": 0.5, "citation_precision": 0.8, "link_accuracy": 1.0,
             "refusal_on_negative": 0.2, "draft_coverage": 0.3, "hallucination_count_avg": 0.1},
        )
        data = stats.load_results(run_dir)
        assert "arms" in data

    def test_select_arm_single(self) -> None:
        arm = stats.select_arm({"arms": {"only": {"fact_recall": 0.5}}})
        assert arm["fact_recall"] == 0.5

    def test_select_arm_by_name(self) -> None:
        data = {"arms": {"a": {"fact_recall": 0.1}, "b": {"fact_recall": 0.2}}}
        assert stats.select_arm(data, arm="b")["fact_recall"] == 0.2

    def test_select_arm_missing_raises(self) -> None:
        with pytest.raises(ValueError, match="not found"):
            stats.select_arm({"arms": {"a": {}}}, arm="nope")

    def test_collect_metric_values_aggregates(self, tmp_path: Path) -> None:
        for i, recall in enumerate([0.4, 0.6, 0.5]):
            run_dir = tmp_path / f"run{i}"
            run_dir.mkdir()
            _write_results(
                run_dir / "results.json",
                {
                    "fact_recall": recall,
                    "citation_precision": 0.8,
                    "link_accuracy": 1.0,
                    "refusal_on_negative": 0.0,
                    "draft_coverage": 0.2,
                    "hallucination_count_avg": 0.1 * i,
                },
            )
        collected = stats.collect_metric_values([tmp_path / "run0", tmp_path / "run1", tmp_path / "run2"])
        assert collected["fact_recall"] == [0.4, 0.6, 0.5]
        assert collected["hallucination_count_avg"] == pytest.approx([0.0, 0.1, 0.2])

    def test_collect_skips_none_and_missing(self, tmp_path: Path) -> None:
        run_dir = tmp_path / "run"
        run_dir.mkdir()
        _write_results(run_dir / "results.json", {"fact_recall": None, "citation_precision": 0.7})
        collected = stats.collect_metric_values([run_dir])
        assert collected["fact_recall"] == []
        assert collected["citation_precision"] == [0.7]


class TestReportAndCLI:
    def _make_runs(self, tmp_path: Path, values: list[float], prefix: str) -> list[Path]:
        paths: list[Path] = []
        for i, v in enumerate(values):
            d = tmp_path / f"{prefix}{i}"
            d.mkdir(parents=True, exist_ok=True)
            _write_results(
                d / "results.json",
                {
                    "fact_recall": v,
                    "citation_precision": v,
                    "link_accuracy": v,
                    "refusal_on_negative": v,
                    "draft_coverage": v,
                    "hallucination_count_avg": 1.0 - v,
                },
            )
            paths.append(d)
        return paths

    def test_report_single_run_mentions_n_ge_2(self, tmp_path: Path) -> None:
        runs = self._make_runs(tmp_path, [0.5], "r")
        report = stats.build_report(runs, seed=0, n_boot=200)
        assert "n>=2" in report
        assert ": 1" in report

    def test_report_comparison_has_delta_and_verdict(self, tmp_path: Path) -> None:
        base = self._make_runs(tmp_path / "base", [0.40, 0.41, 0.42, 0.39], "b")
        cand = self._make_runs(tmp_path / "cand", [0.80, 0.81, 0.82, 0.79], "c")
        report = stats.build_report(cand, baseline_paths=base, seed=0, n_boot=2000)
        assert "baseline mean" in report
        assert "candidate mean" in report
        assert "delta" in report
        assert "95% CI delta" in report
        assert "baseline n" in report

    def test_cli_smoke_writes_file(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        runs = self._make_runs(tmp_path, [0.5, 0.6, 0.55], "run")
        out = tmp_path / "out.md"
        code = stats.main([*(str(p) for p in runs), "--out", str(out), "--boot", "500", "--seed", "1"])
        assert code == 0
        assert out.exists()
        text = out.read_text(encoding="utf-8")
        assert "fact_recall" in text
        assert "95% CI mean" in text
        captured = capsys.readouterr()
        assert "eval-" in captured.out

    def test_cli_comparison_with_baseline(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        base = self._make_runs(tmp_path / "base", [0.4, 0.5], "b")
        cand = self._make_runs(tmp_path / "cand", [0.4, 0.5], "c")
        code = stats.main([
            *(str(p) for p in cand),
            "--baseline", *(str(p) for p in base),
            "--boot", "500",
            "--seed", "0",
        ])
        assert code == 0
        out = capsys.readouterr().out
        assert "baseline" in out
        assert "delta" in out.lower()
