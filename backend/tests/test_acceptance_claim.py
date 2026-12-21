"""A25 не превращает отсутствующий эталон или манифест в PASS."""

from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
SCRIPT = BACKEND / "scripts" / "acceptance_claim.py"
_TARGETS: dict[str, tuple[Path, Path]] = {
    "resol_fixtures.json": (
        Path("tests/data/resol_fixtures.json"),
        Path("tests/data/resol_fixtures.sha256"),
    ),
    "expected_claim.txt": (
        Path("tests/fixtures/case_2-101-2025/expected_claim.txt"),
        Path("tests/data/expected_claim.sha256"),
    ),
}
_A25_PROBE = """
import runpy
import sys

namespace = runpy.run_path(sys.argv[1])
result = next(item for item in namespace["RESULTS"] if item[0] == "A25")
print(result[2])
print(result[3])
raise SystemExit(0 if result[2] == "PASS" else 2)
"""


def _run_a25(backend_root: Path) -> subprocess.CompletedProcess[str]:
    script_dir = backend_root / "scripts"
    script_dir.mkdir(parents=True, exist_ok=True)
    script_copy = script_dir / SCRIPT.name
    shutil.copyfile(SCRIPT, script_copy)
    return subprocess.run(
        [sys.executable, "-c", _A25_PROBE, str(script_copy)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=30,
    )


def _write_pair(
    backend_root: Path,
    name: str,
    content: bytes = b"etalon",
    *,
    with_baseline: bool = True,
) -> None:
    target_relative, baseline_relative = _TARGETS[name]
    target = backend_root / target_relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content)
    if with_baseline:
        baseline = backend_root / baseline_relative
        baseline.parent.mkdir(parents=True, exist_ok=True)
        baseline.write_text(hashlib.sha256(content).hexdigest(), encoding="utf-8")


@pytest.mark.parametrize("name", sorted(_TARGETS))
def test_a25_fails_when_fixture_is_missing(tmp_path: Path, name: str) -> None:
    for other in _TARGETS:
        if other != name:
            _write_pair(tmp_path, other)

    result = _run_a25(tmp_path)

    assert result.returncode == 2, result.stderr
    status, detail = result.stdout.splitlines()
    assert status == "FAIL"
    assert f"отсутствует эталон {name}" == detail


@pytest.mark.parametrize("name", sorted(_TARGETS))
def test_a25_fails_without_manifest_and_does_not_create_it(
    tmp_path: Path, name: str
) -> None:
    for other in _TARGETS:
        _write_pair(tmp_path, other, with_baseline=other != name)
    baseline = tmp_path / _TARGETS[name][1]

    result = _run_a25(tmp_path)

    assert result.returncode == 2, result.stderr
    status, detail = result.stdout.splitlines()
    assert status == "FAIL"
    assert f"отсутствует манифест {baseline.name}" == detail
    assert not baseline.exists()


@pytest.mark.parametrize("name", sorted(_TARGETS))
def test_a25_fails_when_fixture_hash_changed(tmp_path: Path, name: str) -> None:
    for other in _TARGETS:
        _write_pair(tmp_path, other, b"original")
    (tmp_path / _TARGETS[name][0]).write_bytes(b"changed")

    result = _run_a25(tmp_path)

    assert result.returncode == 2, result.stderr
    status, detail = result.stdout.splitlines()
    assert status == "FAIL"
    assert detail.startswith(f"изменён эталон {name}:")


def test_a25_passes_only_when_both_fixtures_match_manifests(tmp_path: Path) -> None:
    _write_pair(tmp_path, "resol_fixtures.json", b"resol")
    _write_pair(tmp_path, "expected_claim.txt", b"claim")

    result = _run_a25(tmp_path)

    assert result.returncode == 0, result.stderr
    status, detail = result.stdout.splitlines()
    assert status == "PASS"
    assert detail == hashlib.sha256(b"resol").hexdigest()[:16]


def test_checked_in_fixture_hashes_are_preserved() -> None:
    expected_hashes = {
        "resol_fixtures.json": (
            "d3d5e59d8e2b72c5229d02258c88e30dbce93a5c1c1884e4a145e0c85f2d8f21"
        ),
        "expected_claim.txt": (
            "ee678881f96add69690a30cbc3bf2e8103db241e1004e4c8d6db1c7beeed6497"
        ),
    }
    for name, expected in expected_hashes.items():
        target_relative, baseline_relative = _TARGETS[name]
        digest = hashlib.sha256((BACKEND / target_relative).read_bytes()).hexdigest()
        assert digest == expected
        assert (BACKEND / baseline_relative).read_text(encoding="utf-8").strip() == expected
