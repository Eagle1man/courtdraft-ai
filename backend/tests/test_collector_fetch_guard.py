from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path


def _run(*args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "scripts/collector_package.py", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def _prepare_package(tmp_path: Path, backend: Path) -> Path:
    """Create a minimal valid package with one known item (no network)."""
    request = tmp_path / "request.json"
    package_dir = tmp_path / "pkg"

    result = _run(
        "init-request",
        "--out",
        str(request),
        "--request-id",
        "req-fetch-guard",
        cwd=backend,
    )
    assert result.returncode == 0, result.stdout + result.stderr

    payload = json.loads(request.read_text(encoding="utf-8"))
    payload["items"] = [
        {
            "item_id": "law-gk-309",
            "kind": "law",
            "query": "GK art. 309",
            "source_allowlist": ["pravo.gov.ru"],
        }
    ]
    request.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )

    result = _run(
        "init-package",
        "--package-dir",
        str(package_dir),
        "--request",
        str(request),
        "--package-id",
        "pkg-fetch-guard",
        cwd=backend,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return package_dir


def test_fetch_rejects_non_https_url(tmp_path: Path) -> None:
    backend = Path(__file__).resolve().parents[1]
    package_dir = _prepare_package(tmp_path, backend)

    result = _run(
        "fetch",
        "--package-dir",
        str(package_dir),
        "--item-id",
        "law-gk-309",
        "--source-url",
        "http://pravo.gov.ru/proxy/ips/?doc=test",
        cwd=backend,
    )

    assert result.returncode == 2
    combined = (result.stdout + result.stderr).lower()
    assert "https" in combined
    # Guard must trigger before any download attempt: no fetched file created.
    assert not (package_dir / "files" / "law-gk-309.html").exists()


def test_fetch_rejects_host_outside_allowlist(tmp_path: Path) -> None:
    backend = Path(__file__).resolve().parents[1]
    package_dir = _prepare_package(tmp_path, backend)

    result = _run(
        "fetch",
        "--package-dir",
        str(package_dir),
        "--item-id",
        "law-gk-309",
        "--source-url",
        "https://example.com/law.txt",
        cwd=backend,
    )

    assert result.returncode == 2
    combined = (result.stdout + result.stderr).lower()
    assert "allowlist" in combined
    assert not (package_dir / "files" / "law-gk-309.html").exists()


def test_fetch_rejects_disallowed_extension(tmp_path: Path) -> None:
    backend = Path(__file__).resolve().parents[1]
    package_dir = _prepare_package(tmp_path, backend)

    # URL is https and host is in allowlist; only the extension is invalid.
    # The command must reject before downloading.
    result = _run(
        "fetch",
        "--package-dir",
        str(package_dir),
        "--item-id",
        "law-gk-309",
        "--source-url",
        "https://pravo.gov.ru/proxy/ips/?doc=test",
        "--ext",
        "exe",
        cwd=backend,
    )

    assert result.returncode == 2
    combined = (result.stdout + result.stderr).lower()
    assert "exe" in combined or "расшир" in combined or "ext" in combined
    # No file should be written for a rejected extension.
    files_dir = package_dir / "files"
    assert not any(files_dir.iterdir()) if files_dir.exists() else True


def test_fetch_rejects_unknown_item_id(tmp_path: Path) -> None:
    backend = Path(__file__).resolve().parents[1]
    package_dir = _prepare_package(tmp_path, backend)

    result = _run(
        "fetch",
        "--package-dir",
        str(package_dir),
        "--item-id",
        "missing-item",
        "--source-url",
        "https://pravo.gov.ru/proxy/ips/?doc=test",
        cwd=backend,
    )

    assert result.returncode == 2
    combined = result.stdout + result.stderr
    assert "missing-item" in combined
    assert "request.json" in combined
    assert not (package_dir / "files" / "missing-item.html").exists()
