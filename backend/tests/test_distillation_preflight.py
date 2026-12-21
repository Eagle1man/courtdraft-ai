"""Preflight-проверки окружения перед обучением."""

from __future__ import annotations

import importlib.util
import subprocess
import sys

import pytest

from app.distillation.training.preflight import (
    PreflightReport,
    Requirement,
    TrainingNotPossible,
    check_environment,
    require_environment,
)

EXPECTED_NAMES = ["torch", "transformers", "peft", "cuda", "vram", "ram", "disk"]


def test_torch_requirement_matches_environment() -> None:
    """Проверка torch должна совпадать с фактом установки.

    Раньше тест требовал «torch отсутствует» — это свойство машины, а не
    кода. На ноутбуке проекта torch нет, но проверки могут идти в общем
    venv, где он есть; тогда тест падал не по делу. Проверяем инвариант:
    blocker есть ровно тогда, когда пакета нет.
    """
    report = check_environment()
    torch_req = next(req for req in report.requirements if req.name == "torch")
    installed = importlib.util.find_spec("torch") is not None

    assert torch_req.ok is installed
    assert ("torch" in report.blockers()) is (not installed)


def test_summary_is_non_empty_string() -> None:
    report = check_environment()

    summary = report.summary()
    assert isinstance(summary, str)
    assert summary.strip()


def test_requirements_contain_all_seven_names() -> None:
    report = check_environment()

    names = [req.name for req in report.requirements]
    assert names == EXPECTED_NAMES


def test_require_environment_raises_with_blockers() -> None:
    with pytest.raises(TrainingNotPossible) as exc_info:
        require_environment()

    message = str(exc_info.value)
    assert "Обучение невозможно" in message
    for blocker in check_environment().blockers():
        assert blocker in message


def test_zero_disk_and_ram_thresholds_do_not_crash() -> None:
    report = check_environment(min_disk_gb=0, min_ram_gb=0)

    assert isinstance(report, PreflightReport)
    names = [req.name for req in report.requirements]
    assert "disk" in names
    assert "ram" in names
    disk = next(req for req in report.requirements if req.name == "disk")
    ram = next(req for req in report.requirements if req.name == "ram")
    assert disk.ok is True
    assert ram.ok is True


def test_internal_check_error_does_not_raise(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _boom(_path: str = ".") -> object:
        raise RuntimeError("disk boom")

    monkeypatch.setattr("app.distillation.training.preflight.shutil.disk_usage", _boom)

    report = check_environment()

    disk = next(req for req in report.requirements if req.name == "disk")
    assert disk.ok is False
    assert "disk boom" in disk.detail


def test_import_does_not_pull_torch() -> None:
    # torch на этой машине не установлен; импорт preflight не должен его тянуть.
    code = (
        "import importlib, sys\n"
        "importlib.import_module('app.distillation.training.preflight')\n"
        "print(any(name == 'torch' or name.startswith('torch.') for name in sys.modules))\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr + result.stdout
    assert result.stdout.strip() == "False"


def test_failed_requirement_has_non_empty_detail() -> None:
    report = check_environment()

    failed = [req for req in report.requirements if not req.ok]
    assert failed, "ожидались невыполненные требования на машине без torch"
    for req in failed:
        assert isinstance(req, Requirement)
        assert req.detail.strip()
