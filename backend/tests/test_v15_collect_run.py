"""Tests for scripts/kaggle/v15_eval/collect_run.py."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest


def _load_module() -> object:
    script_path = Path(__file__).resolve().parents[2] / "scripts" / "kaggle" / "v15_eval" / "collect_run.py"
    spec = importlib.util.spec_from_file_location("collect_run_under_test", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


V15_VARIANTS = [
    "v15_baseline",
    "v15_schema",
    "v15_schema_example",
    "v15_constrained",
    "v15_evidence_pack",
]


def _make_v15_tree(root: Path) -> Path:
    v15 = root / "v15"
    v15.mkdir(parents=True, exist_ok=True)
    _fill_v15_root(v15)
    return v15


def _make_flat_v15_tree(root: Path) -> Path:
    """kernels output без --unzip скачивает файлы по отдельности: layout может быть плоским."""
    root.mkdir(parents=True, exist_ok=True)
    _fill_v15_root(root)
    return root


def _fill_v15_root(v15: Path) -> None:
    (v15 / "v15_summary.json").write_text('{"runs": {}}', encoding="utf-8")
    for name in V15_VARIANTS:
        d = v15 / name
        d.mkdir(parents=True, exist_ok=True)
        (d / "results_details.jsonl").write_text('{"id":"x"}\n', encoding="utf-8")
        (d / "results.json").write_text('{"arms":{},"details":[]}', encoding="utf-8")


def _fake_postrun() -> dict:
    return {
        "variants": {
            "baseline": {"arms": {"drtulu_lora": {"acceptance": {"verdict": "PASS"}}}},
            "schema": {"arms": {"drtulu_lora": {"acceptance": {"verdict": "FAIL"}}}},
        }
    }


def _fake_compare() -> dict:
    return {"overall_verdict": "PASS", "rule_summary": {"total": 1, "pass": 1, "fail": 0, "no_data": 0}}


class FakeProc:
    def __init__(self, returncode: int = 0, stdout: str = "", stderr: str = ""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


@pytest.fixture()
def mod():
    return _load_module()


def test_successful_scenario(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, mod) -> None:
    out_dir = tmp_path / "out"
    eval_path = tmp_path / "eval.jsonl"
    eval_path.write_text("{}", encoding="utf-8")
    base_postrun = tmp_path / "base_postrun.json"
    base_postrun.write_text("{}", encoding="utf-8")
    log_path = out_dir / "collect_run.log"

    calls: list[dict] = []

    def fake_run(cmd, cwd=None, stdout=None, stderr=None, text=None, encoding=None, errors=None, check=None):
        calls.append({"cmd": list(cmd), "cwd": cwd})
        # simulate download creating expected files
        if cmd[:3] == ["kaggle", "kernels", "output"]:
            _make_v15_tree(out_dir)
            return FakeProc(0)
        # simulate postrun writing output
        if "postrun_report.py" in cmd[1]:
            out_idx = cmd.index("--out") + 1
            Path(cmd[out_idx]).write_text(json.dumps(_fake_postrun()), encoding="utf-8")
            return FakeProc(0)
        # simulate compare writing output
        if "compare_runs.py" in cmd[1]:
            out_idx = cmd.index("--out") + 1
            Path(cmd[out_idx]).write_text(json.dumps(_fake_compare()), encoding="utf-8")
            return FakeProc(0)
        # diagnostics
        if "draft_diagnostics.py" in cmd[1]:
            out_idx = cmd.index("--out") + 1
            Path(cmd[out_idx]).write_text("{}", encoding="utf-8")
            return FakeProc(0)
        return FakeProc(0)

    sleeps: list[int] = []
    monkeypatch.setattr(mod.subprocess, "run", fake_run)
    monkeypatch.setattr(mod.time, "sleep", lambda s: sleeps.append(s))

    rc = mod.main(
        [
            "--kernel",
            "owner/kernel",
            "--out-dir",
            str(out_dir),
            "--eval",
            str(eval_path),
            "--base-postrun",
            str(base_postrun),
            "--attempts",
            "3",
            "--wait-seconds",
            "5",
            "--log",
            str(log_path),
        ]
    )

    assert rc == 0
    assert log_path.exists()
    log_text = log_path.read_text(encoding="utf-8")
    assert "RESULT: OK" in log_text
    assert "overall_verdict" in log_text
    assert "baseline/drtulu_lora=PASS" in log_text

    # expected order: download, postrun, compare, 5x diagnostics
    names = [Path(c["cmd"][1]).name if len(c["cmd"]) > 1 else c["cmd"][0] for c in calls]
    assert names[0] == "kaggle" or calls[0]["cmd"][0] == "kaggle"
    assert "postrun_report.py" in names
    assert "compare_runs.py" in names
    diag_indices = [i for i, n in enumerate(names) if n == "draft_diagnostics.py"]
    assert len(diag_indices) == 5
    assert names.index("postrun_report.py") < names.index("compare_runs.py")
    assert names.index("compare_runs.py") < diag_indices[0]
    # download before postrun
    download_indices = [i for i, c in enumerate(calls) if c["cmd"][:3] == ["kaggle", "kernels", "output"]]
    assert download_indices == [0]
    assert sleeps == []


def test_download_retries_then_success(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, mod) -> None:
    out_dir = tmp_path / "out"
    eval_path = tmp_path / "eval.jsonl"
    eval_path.write_text("{}", encoding="utf-8")
    base_postrun = tmp_path / "base_postrun.json"
    base_postrun.write_text("{}", encoding="utf-8")
    log_path = out_dir / "collect_run.log"

    calls: list[list[str]] = []
    download_count = 0

    def fake_run(cmd, cwd=None, stdout=None, stderr=None, text=None, encoding=None, errors=None, check=None):
        nonlocal download_count
        calls.append(list(cmd))
        if cmd[:3] == ["kaggle", "kernels", "output"]:
            download_count += 1
            if download_count < 3:
                return FakeProc(1)
            _make_v15_tree(out_dir)
            return FakeProc(0)
        if "postrun_report.py" in cmd[1]:
            Path(cmd[cmd.index("--out") + 1]).write_text(json.dumps(_fake_postrun()), encoding="utf-8")
            return FakeProc(0)
        if "compare_runs.py" in cmd[1]:
            Path(cmd[cmd.index("--out") + 1]).write_text(json.dumps(_fake_compare()), encoding="utf-8")
            return FakeProc(0)
        if "draft_diagnostics.py" in cmd[1]:
            Path(cmd[cmd.index("--out") + 1]).write_text("{}", encoding="utf-8")
            return FakeProc(0)
        return FakeProc(0)

    sleeps: list[int] = []
    monkeypatch.setattr(mod.subprocess, "run", fake_run)
    monkeypatch.setattr(mod.time, "sleep", lambda s: sleeps.append(s))

    rc = mod.main(
        [
            "--out-dir",
            str(out_dir),
            "--eval",
            str(eval_path),
            "--base-postrun",
            str(base_postrun),
            "--attempts",
            "5",
            "--wait-seconds",
            "7",
            "--log",
            str(log_path),
        ]
    )

    assert rc == 0
    kaggle_calls = [c for c in calls if c[:3] == ["kaggle", "kernels", "output"]]
    assert len(kaggle_calls) == 3
    assert sleeps == [7, 7]
    log_text = log_path.read_text(encoding="utf-8")
    assert "exit_code=1" in log_text
    assert "exit_code=0" in log_text

def test_download_fails_all_attempts(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, mod) -> None:
    out_dir = tmp_path / "out"
    eval_path = tmp_path / "eval.jsonl"
    eval_path.write_text("{}", encoding="utf-8")
    base_postrun = tmp_path / "base_postrun.json"
    base_postrun.write_text("{}", encoding="utf-8")
    log_path = out_dir / "collect_run.log"

    calls: list[list[str]] = []

    def fake_run(cmd, cwd=None, stdout=None, stderr=None, text=None, encoding=None, errors=None, check=None):
        calls.append(list(cmd))
        return FakeProc(2)

    monkeypatch.setattr(mod.subprocess, "run", fake_run)
    monkeypatch.setattr(mod.time, "sleep", lambda s: None)

    rc = mod.main(
        [
            "--out-dir",
            str(out_dir),
            "--eval",
            str(eval_path),
            "--base-postrun",
            str(base_postrun),
            "--attempts",
            "2",
            "--wait-seconds",
            "1",
            "--log",
            str(log_path),
        ]
    )

    assert rc == 1
    kaggle_calls = [c for c in calls if c[:3] == ["kaggle", "kernels", "output"]]
    assert len(kaggle_calls) == 2
    # No analysis commands.
    assert not any("postrun_report.py" in c[1] for c in calls if len(c) > 1)
    assert not any("compare_runs.py" in c[1] for c in calls if len(c) > 1)
    assert not any("draft_diagnostics.py" in c[1] for c in calls if len(c) > 1)
    log_text = log_path.read_text(encoding="utf-8")
    assert "RESULT: FAIL" in log_text


def test_postrun_failure_stops_chain(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, mod) -> None:
    out_dir = tmp_path / "out"
    _make_v15_tree(out_dir)
    eval_path = tmp_path / "eval.jsonl"
    eval_path.write_text("{}", encoding="utf-8")
    base_postrun = tmp_path / "base_postrun.json"
    base_postrun.write_text("{}", encoding="utf-8")
    log_path = out_dir / "collect_run.log"

    calls: list[list[str]] = []

    def fake_run(cmd, cwd=None, stdout=None, stderr=None, text=None, encoding=None, errors=None, check=None):
        calls.append(list(cmd))
        if "postrun_report.py" in cmd[1]:
            return FakeProc(1)
        return FakeProc(0)

    monkeypatch.setattr(mod.subprocess, "run", fake_run)
    monkeypatch.setattr(mod.time, "sleep", lambda s: None)

    rc = mod.main(
        [
            "--skip-download",
            "--out-dir",
            str(out_dir),
            "--eval",
            str(eval_path),
            "--base-postrun",
            str(base_postrun),
            "--log",
            str(log_path),
        ]
    )

    assert rc == 1
    names = [Path(c[1]).name for c in calls if len(c) > 1]
    assert "postrun_report.py" in names
    assert "compare_runs.py" not in names
    assert "draft_diagnostics.py" not in names
    log_text = log_path.read_text(encoding="utf-8")
    assert "postrun_report failed" in log_text


def test_skip_download_skips_kaggle(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, mod) -> None:
    out_dir = tmp_path / "out"
    _make_v15_tree(out_dir)
    eval_path = tmp_path / "eval.jsonl"
    eval_path.write_text("{}", encoding="utf-8")
    base_postrun = tmp_path / "base_postrun.json"
    base_postrun.write_text("{}", encoding="utf-8")
    log_path = out_dir / "collect_run.log"

    calls: list[list[str]] = []

    def fake_run(cmd, cwd=None, stdout=None, stderr=None, text=None, encoding=None, errors=None, check=None):
        calls.append(list(cmd))
        if "postrun_report.py" in cmd[1]:
            Path(cmd[cmd.index("--out") + 1]).write_text(json.dumps(_fake_postrun()), encoding="utf-8")
            return FakeProc(0)
        if "compare_runs.py" in cmd[1]:
            Path(cmd[cmd.index("--out") + 1]).write_text(json.dumps(_fake_compare()), encoding="utf-8")
            return FakeProc(0)
        if "draft_diagnostics.py" in cmd[1]:
            Path(cmd[cmd.index("--out") + 1]).write_text("{}", encoding="utf-8")
            return FakeProc(0)
        return FakeProc(0)

    monkeypatch.setattr(mod.subprocess, "run", fake_run)
    monkeypatch.setattr(mod.time, "sleep", lambda s: None)

    rc = mod.main(
        [
            "--skip-download",
            "--out-dir",
            str(out_dir),
            "--eval",
            str(eval_path),
            "--base-postrun",
            str(base_postrun),
            "--log",
            str(log_path),
        ]
    )

    assert rc == 0
    assert not any(c[:3] == ["kaggle", "kernels", "output"] for c in calls)
    log_text = log_path.read_text(encoding="utf-8")
    assert "skipped (--skip-download)" in log_text


def test_missing_expected_files_after_successful_download_retries(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, mod
) -> None:
    out_dir = tmp_path / "out"
    eval_path = tmp_path / "eval.jsonl"
    eval_path.write_text("{}", encoding="utf-8")
    base_postrun = tmp_path / "base_postrun.json"
    base_postrun.write_text("{}", encoding="utf-8")
    log_path = out_dir / "collect_run.log"

    calls: list[list[str]] = []

    def fake_run(cmd, cwd=None, stdout=None, stderr=None, text=None, encoding=None, errors=None, check=None):
        calls.append(list(cmd))
        # kaggle returns success but creates nothing
        if cmd[:3] == ["kaggle", "kernels", "output"]:
            return FakeProc(0)
        return FakeProc(0)

    monkeypatch.setattr(mod.subprocess, "run", fake_run)
    monkeypatch.setattr(mod.time, "sleep", lambda s: None)

    rc = mod.main(
        [
            "--out-dir",
            str(out_dir),
            "--eval",
            str(eval_path),
            "--base-postrun",
            str(base_postrun),
            "--attempts",
            "3",
            "--wait-seconds",
            "1",
            "--log",
            str(log_path),
        ]
    )

    assert rc == 1
    kaggle_calls = [c for c in calls if c[:3] == ["kaggle", "kernels", "output"]]
    assert len(kaggle_calls) == 3
    assert not any("postrun_report.py" in c[1] for c in calls if len(c) > 1)
    log_text = log_path.read_text(encoding="utf-8")
    assert "expected outputs missing" in log_text


def test_no_real_subprocess_called(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, mod) -> None:
    """Guard: if monkeypatch were missing, this would try to run kaggle."""
    out_dir = tmp_path / "out"
    _make_v15_tree(out_dir)
    eval_path = tmp_path / "eval.jsonl"
    eval_path.write_text("{}", encoding="utf-8")
    base_postrun = tmp_path / "base_postrun.json"
    base_postrun.write_text("{}", encoding="utf-8")

    marker = {"called": False}

    def fake_run(cmd, cwd=None, stdout=None, stderr=None, text=None, encoding=None, errors=None, check=None):
        marker["called"] = True
        if len(cmd) > 1 and "postrun_report.py" in cmd[1]:
            Path(cmd[cmd.index("--out") + 1]).write_text(json.dumps(_fake_postrun()), encoding="utf-8")
        if len(cmd) > 1 and "compare_runs.py" in cmd[1]:
            Path(cmd[cmd.index("--out") + 1]).write_text(json.dumps(_fake_compare()), encoding="utf-8")
        if len(cmd) > 1 and "draft_diagnostics.py" in cmd[1]:
            Path(cmd[cmd.index("--out") + 1]).write_text("{}", encoding="utf-8")
        return FakeProc(0)

    monkeypatch.setattr(mod.subprocess, "run", fake_run)
    monkeypatch.setattr(mod.time, "sleep", lambda s: (_ for _ in ()).throw(AssertionError("sleep called")))

    rc = mod.main(
        [
            "--skip-download",
            "--out-dir",
            str(out_dir),
            "--eval",
            str(eval_path),
            "--base-postrun",
            str(base_postrun),
            "--log",
            str(out_dir / "log.txt"),
        ]
    )
    assert rc == 0
    assert marker["called"] is True

def test_command_arguments_shape(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, mod) -> None:
    out_dir = tmp_path / "out"
    _make_v15_tree(out_dir)
    eval_path = tmp_path / "eval.jsonl"
    eval_path.write_text("{}", encoding="utf-8")
    base_postrun = tmp_path / "base.json"
    base_postrun.write_text("{}", encoding="utf-8")
    log_path = out_dir / "collect_run.log"

    calls: list[list[str]] = []

    def fake_run(cmd, cwd=None, stdout=None, stderr=None, text=None, encoding=None, errors=None, check=None):
        calls.append(list(cmd))
        if len(cmd) > 1 and "postrun_report.py" in cmd[1]:
            Path(cmd[cmd.index("--out") + 1]).write_text(json.dumps(_fake_postrun()), encoding="utf-8")
        if len(cmd) > 1 and "compare_runs.py" in cmd[1]:
            Path(cmd[cmd.index("--out") + 1]).write_text(json.dumps(_fake_compare()), encoding="utf-8")
        if len(cmd) > 1 and "draft_diagnostics.py" in cmd[1]:
            Path(cmd[cmd.index("--out") + 1]).write_text("{}", encoding="utf-8")
        return FakeProc(0)

    monkeypatch.setattr(mod.subprocess, "run", fake_run)
    monkeypatch.setattr(mod.time, "sleep", lambda s: None)

    rc = mod.main(
        [
            "--skip-download",
            "--out-dir",
            str(out_dir),
            "--eval",
            str(eval_path),
            "--base-postrun",
            str(base_postrun),
            "--log",
            str(log_path),
        ]
    )
    assert rc == 0

    postrun = next(c for c in calls if len(c) > 1 and "postrun_report.py" in c[1])
    assert "--summary" in postrun
    assert str(out_dir / "v15" / "v15_summary.json") in postrun
    assert "--details-dir" in postrun
    assert str(out_dir / "v15") in postrun
    assert "--eval" in postrun
    assert str(eval_path) in postrun

    compare = next(c for c in calls if len(c) > 1 and "compare_runs.py" in c[1])
    assert compare[compare.index("--base") + 1] == str(base_postrun)
    assert compare[compare.index("--candidate") + 1] == str(out_dir / "postrun.json")
    assert "--base-details" in compare
    assert compare[compare.index("--candidate-details") + 1] == str(out_dir / "v15")

    diags = [c for c in calls if len(c) > 1 and "draft_diagnostics.py" in c[1]]
    assert len(diags) == 5
    detail_args = [c[c.index("--details") + 1] for c in diags]
    assert str(out_dir / "v15" / "v15_baseline" / "results_details.jsonl") in detail_args
    for c in diags:
        assert c[c.index("--eval") + 1] == str(eval_path)
        assert "--out" in c


def test_download_command_uses_only_supported_kaggle_cli_args(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, mod
) -> None:
    """Регресс: kaggle-cli `kernels output` не знает --unzip (и других выдуманных флагов)."""
    out_dir = tmp_path / "out"
    eval_path = tmp_path / "eval.jsonl"
    eval_path.write_text("{}", encoding="utf-8")
    base_postrun = tmp_path / "base.json"
    base_postrun.write_text("{}", encoding="utf-8")
    log_path = out_dir / "collect_run.log"

    calls: list[list[str]] = []

    def fake_run(cmd, cwd=None, stdout=None, stderr=None, text=None, encoding=None, errors=None, check=None):
        calls.append(list(cmd))
        if cmd[:3] == ["kaggle", "kernels", "output"]:
            _make_v15_tree(out_dir)
            return FakeProc(0)
        if len(cmd) > 1 and "postrun_report.py" in cmd[1]:
            Path(cmd[cmd.index("--out") + 1]).write_text(json.dumps(_fake_postrun()), encoding="utf-8")
        if len(cmd) > 1 and "compare_runs.py" in cmd[1]:
            Path(cmd[cmd.index("--out") + 1]).write_text(json.dumps(_fake_compare()), encoding="utf-8")
        if len(cmd) > 1 and "draft_diagnostics.py" in cmd[1]:
            Path(cmd[cmd.index("--out") + 1]).write_text("{}", encoding="utf-8")
        return FakeProc(0)

    monkeypatch.setattr(mod.subprocess, "run", fake_run)
    monkeypatch.setattr(mod.time, "sleep", lambda s: None)

    rc = mod.main(
        [
            "--kernel",
            "owner/kernel",
            "--out-dir",
            str(out_dir),
            "--eval",
            str(eval_path),
            "--base-postrun",
            str(base_postrun),
            "--log",
            str(log_path),
        ]
    )
    assert rc == 0

    download = next(c for c in calls if c[:3] == ["kaggle", "kernels", "output"])
    assert download[:4] == ["kaggle", "kernels", "output", "owner/kernel"]
    assert download[download.index("-p") + 1] == str(out_dir)
    # Проверено по `kaggle kernels output --help` установленного kaggle-cli.
    supported_flags = {
        "-p",
        "--path",
        "-w",
        "--wp",
        "-o",
        "--force",
        "-q",
        "--quiet",
        "--file-pattern",
        "--page-size",
        "--page-token",
    }
    used_flags = {arg for arg in download if arg.startswith("-")}
    assert used_flags <= supported_flags
    assert "--unzip" not in download


def test_flat_output_layout_accepted(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, mod) -> None:
    """Без --unzip файлы могут лежать плоско в out_dir, а не в out_dir/v15."""
    out_dir = tmp_path / "out"
    _make_flat_v15_tree(out_dir)
    eval_path = tmp_path / "eval.jsonl"
    eval_path.write_text("{}", encoding="utf-8")
    base_postrun = tmp_path / "base.json"
    base_postrun.write_text("{}", encoding="utf-8")
    log_path = out_dir / "collect_run.log"

    def fake_run(cmd, cwd=None, stdout=None, stderr=None, text=None, encoding=None, errors=None, check=None):
        if len(cmd) > 1 and "postrun_report.py" in cmd[1]:
            Path(cmd[cmd.index("--out") + 1]).write_text(json.dumps(_fake_postrun()), encoding="utf-8")
        if len(cmd) > 1 and "compare_runs.py" in cmd[1]:
            Path(cmd[cmd.index("--out") + 1]).write_text(json.dumps(_fake_compare()), encoding="utf-8")
        if len(cmd) > 1 and "draft_diagnostics.py" in cmd[1]:
            Path(cmd[cmd.index("--out") + 1]).write_text("{}", encoding="utf-8")
        return FakeProc(0)

    monkeypatch.setattr(mod.subprocess, "run", fake_run)
    monkeypatch.setattr(mod.time, "sleep", lambda s: None)

    rc = mod.main(
        [
            "--skip-download",
            "--out-dir",
            str(out_dir),
            "--eval",
            str(eval_path),
            "--base-postrun",
            str(base_postrun),
            "--log",
            str(log_path),
        ]
    )

    assert rc == 0
    log_text = log_path.read_text(encoding="utf-8")
    assert f"collect_run: v15_root={out_dir}" in log_text
    assert "RESULT: OK" in log_text
