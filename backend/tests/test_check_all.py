from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest


def _load_check_all():
    root = Path(__file__).resolve().parents[2]
    script = root / "scripts" / "check_all.py"
    spec = importlib.util.spec_from_file_location("check_all", script)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


check_all = _load_check_all()


def _make_repo(tmp_path: Path) -> Path:
    (tmp_path / "backend" / "app").mkdir(parents=True)
    (tmp_path / "backend" / "tests").mkdir(parents=True)
    (tmp_path / "correspondent" / "tests").mkdir(parents=True)
    (tmp_path / "frontend").mkdir(parents=True)
    (tmp_path / "scripts").mkdir(parents=True)

    # Минимальные файлы, чтобы план строился детерминированно.
    (tmp_path / "backend" / "tests" / "test_a.py").write_text(
        "def test_a():\n    assert True\n", encoding="utf-8", newline="\n"
    )
    (tmp_path / "backend" / "tests" / "test_b.py").write_text(
        "def test_b():\n    assert True\n", encoding="utf-8", newline="\n"
    )
    (tmp_path / "correspondent" / "tests" / "test_c.py").write_text(
        "def test_c():\n    assert True\n", encoding="utf-8", newline="\n"
    )
    (tmp_path / "frontend" / "app.js").write_text("console.log('ok');\n", encoding="utf-8", newline="\n")
    (tmp_path / "frontend" / "pipeline.js").write_text(
        "console.log('ok');\n", encoding="utf-8", newline="\n"
    )
    (tmp_path / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8", newline="\n")
    return tmp_path


def test_list_shows_steps(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    root = _make_repo(tmp_path)
    code = check_all.main(["--root", str(root), "--list"])
    out = capsys.readouterr().out
    assert code == 0
    assert "backend-ruff" in out
    assert "backend-mypy" in out
    assert "backend-pytest:test_a" in out
    assert "correspondent-ruff" in out
    assert "correspondent-pytest:test_c" in out
    assert "frontend-node-check:app.js" in out
    assert "docker-compose-config" in out


def test_select_only_group(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    root = _make_repo(tmp_path)
    code = check_all.main(["--root", str(root), "--only", "backend-pytest", "--list"])
    out = capsys.readouterr().out
    assert code == 0
    assert "backend-pytest:test_a" in out
    assert "backend-pytest:test_b" in out
    assert "backend-ruff" not in out
    assert "correspondent-ruff" not in out


def test_select_skip(tmp_path: Path) -> None:
    root = _make_repo(tmp_path)
    steps = check_all.build_steps(root)
    selected = check_all.select_steps(steps, skip=["docker-compose-config", "frontend-node-check"])
    ids = [step.id for step in selected]
    assert "docker-compose-config" not in ids
    assert not any(step_id.startswith("frontend-node-check:") for step_id in ids)
    assert "backend-ruff" in ids


def test_select_exact_chunk(tmp_path: Path) -> None:
    root = _make_repo(tmp_path)
    steps = check_all.build_steps(root)
    selected = check_all.select_steps(steps, only=["backend-pytest:test_b"])
    assert [step.id for step in selected] == ["backend-pytest:test_b"]


def test_unknown_selector_returns_error(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    root = _make_repo(tmp_path)
    code = check_all.main(["--root", str(root), "--only", "nope", "--list"])
    err = capsys.readouterr().err
    assert code == 2
    assert "unknown step selector" in err


def test_run_step_timeout(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    step = check_all.Step(
        id="slow-step",
        group="slow",
        cmd=[sys.executable, "-c", "print('x')"],
        cwd=tmp_path,
        timeout_s=1,
    )

    def fake_run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
        raise subprocess.TimeoutExpired(cmd=step.cmd, timeout=1, output="partial out", stderr=b"partial err")

    monkeypatch.setattr(check_all.subprocess, "run", fake_run)
    result = check_all.run_step(step, tmp_path / "logs")
    assert result.status == "timeout"
    assert result.exit_code is None
    assert "timeout" in result.reason
    log = (tmp_path / "logs" / "slow-step.log").read_text(encoding="utf-8")
    assert "TIMEOUT AFTER 1s" in log
    assert "partial out" in log
    assert "partial err" in log


def test_run_step_failure_exit_code(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    step = check_all.Step(
        id="fail-step",
        group="fail",
        cmd=[sys.executable, "-c", "import sys; sys.exit(3)"],
        cwd=tmp_path,
        timeout_s=10,
    )

    def fake_run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(step.cmd, 3, stdout="boom", stderr="bad")

    monkeypatch.setattr(check_all.subprocess, "run", fake_run)
    result = check_all.run_step(step, tmp_path / "logs")
    assert result.status == "failed"
    assert result.exit_code == 3
    assert result.reason == "exit code 3"
    log = (tmp_path / "logs" / "fail-step.log").read_text(encoding="utf-8")
    assert "EXIT CODE: 3" in log
    assert "boom" in log


def test_logs_dir_created_and_summary_json_valid(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    root = _make_repo(tmp_path)
    logs_dir = tmp_path / "artifacts" / "checks" / "manual"

    def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(cmd, 0, stdout="ok\n", stderr="")

    monkeypatch.setattr(check_all.subprocess, "run", fake_run)
    code = check_all.main(
        [
            "--root",
            str(root),
            "--only",
            "backend-ruff",
            "--logs-dir",
            str(logs_dir),
        ]
    )
    assert code == 0
    assert logs_dir.exists()
    summary_path = logs_dir / "summary.json"
    assert summary_path.exists()
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    assert summary["schema_version"] == 1
    assert summary["overall"] == "passed"
    assert summary["counts"]["passed"] == 1
    assert summary["counts"]["failed"] == 0
    assert isinstance(summary["steps"], list)
    step = summary["steps"][0]
    assert step["id"] == "backend-ruff"
    assert step["status"] == "passed"
    assert step["log_file"] == "backend-ruff.log"
    # В summary нет содержимого исходников/логов, только путь.
    assert "stdout" not in step
    assert "stderr" not in step


def test_main_returns_2_on_failure(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    root = _make_repo(tmp_path)
    logs_dir = tmp_path / "logs"

    def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="lint error")

    monkeypatch.setattr(check_all.subprocess, "run", fake_run)
    code = check_all.main(
        ["--root", str(root), "--only", "backend-ruff", "--logs-dir", str(logs_dir)]
    )
    assert code == 2
    summary = json.loads((logs_dir / "summary.json").read_text(encoding="utf-8"))
    assert summary["overall"] == "failed"
    assert summary["counts"]["failed"] == 1


def test_node_missing_is_skipped(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    root = _make_repo(tmp_path)
    logs_dir = tmp_path / "logs"

    monkeypatch.setattr(check_all.shutil, "which", lambda name: None)
    code = check_all.main(
        [
            "--root",
            str(root),
            "--only",
            "frontend-node-check",
            "--logs-dir",
            str(logs_dir),
        ]
    )
    # Нет node -> шаги skipped, но это не падение проверки.
    assert code == 0
    summary = json.loads((logs_dir / "summary.json").read_text(encoding="utf-8"))
    assert summary["counts"]["skipped"] == 2
    assert summary["counts"]["failed"] == 0
    assert all(step["status"] == "skipped" for step in summary["steps"])
    assert all("executable not found: node" in step["reason"] for step in summary["steps"])


def test_no_network_commands_in_plan(tmp_path: Path) -> None:
    root = _make_repo(tmp_path)
    steps = check_all.build_steps(root)
    forbidden = {"curl", "wget", "invoke-webrequest", "iwr", "ssh", "scp"}
    for step in steps:
        lowered = [part.lower() for part in step.cmd]
        assert not forbidden.intersection(lowered)
        assert not any(part.startswith("http://") for part in lowered)
        assert not any(part.startswith("https://") for part in lowered)


def test_docker_compose_step_only_when_compose_exists(tmp_path: Path) -> None:
    root = _make_repo(tmp_path)
    steps_with = check_all.build_steps(root)
    assert any(step.id == "docker-compose-config" for step in steps_with)

    (root / "docker-compose.yml").unlink()
    steps_without = check_all.build_steps(root)
    assert not any(step.id == "docker-compose-config" for step in steps_without)


def test_docker_compose_v1_is_reported_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Result:
        returncode = 125
        stdout = ""
        stderr = "unknown shorthand flag: 'q' in -q"

    monkeypatch.setattr(check_all.subprocess, "run", lambda *args, **kwargs: _Result())
    available, reason = check_all._docker_compose_available()
    assert available is False
    assert "docker compose v2 недоступен" in reason
