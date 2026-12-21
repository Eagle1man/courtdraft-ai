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


def test_collector_package_verify_and_stage_import(tmp_path: Path) -> None:
    backend = Path(__file__).resolve().parents[1]
    request = tmp_path / "request.json"
    package_dir = tmp_path / "pkg"
    inbox = tmp_path / "inbox"
    source_file = tmp_path / "gk309.txt"
    source_file.write_text("Статья 309. Общие положения", encoding="utf-8", newline="\n")

    r = _run("init-request", "--out", str(request), "--request-id", "req-001", cwd=backend)
    assert r.returncode == 0, r.stdout + r.stderr

    payload = json.loads(request.read_text(encoding="utf-8"))
    payload["items"] = [
        {
            "item_id": "law-gk-309",
            "kind": "law",
            "query": "ГК РФ ст. 309",
            "source_allowlist": ["pravo.gov.ru"],
        }
    ]
    request.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")

    r = _run("init-package", "--package-dir", str(package_dir), "--request", str(request), "--package-id", "pkg-001", cwd=backend)
    assert r.returncode == 0, r.stdout + r.stderr

    r = _run(
        "add",
        "--package-dir",
        str(package_dir),
        "--item-id",
        "law-gk-309",
        "--kind",
        "law",
        "--file",
        str(source_file),
        "--source-url",
        "https://pravo.gov.ru/proxy/ips/?doc=test",
        "--content-type",
        "text/plain",
        cwd=backend,
    )
    assert r.returncode == 0, r.stdout + r.stderr

    r = _run("verify", "--package-dir", str(package_dir), cwd=backend)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "OK" in r.stdout

    r = _run("stage-import", "--package-dir", str(package_dir), "--inbox", str(inbox), cwd=backend)
    assert r.returncode == 0, r.stdout + r.stderr
    staged = inbox / "pkg-001"
    assert (staged / "manifest.json").exists()
    assert (staged / "request.json").exists()
    assert (staged / "files" / "gk309.txt").exists()
    report = json.loads((staged / "import_report.json").read_text(encoding="utf-8"))
    assert report["status"] == "staged"
    assert report["files_copied"] == 1


def test_collector_package_detects_hash_mismatch(tmp_path: Path) -> None:
    backend = Path(__file__).resolve().parents[1]
    request = tmp_path / "request.json"
    package_dir = tmp_path / "pkg"
    source_file = tmp_path / "law.txt"
    source_file.write_text("v1", encoding="utf-8", newline="\n")

    _run("init-request", "--out", str(request), "--request-id", "req-002", cwd=backend)
    payload = json.loads(request.read_text(encoding="utf-8"))
    payload["items"] = [{"item_id": "x", "kind": "law", "query": "q", "source_allowlist": ["pravo.gov.ru"]}]
    request.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    _run("init-package", "--package-dir", str(package_dir), "--request", str(request), "--package-id", "pkg-002", cwd=backend)
    r = _run(
        "add",
        "--package-dir",
        str(package_dir),
        "--item-id",
        "x",
        "--kind",
        "law",
        "--file",
        str(source_file),
        "--source-url",
        "https://pravo.gov.ru/proxy/ips/?doc=test",
        cwd=backend,
    )
    assert r.returncode == 0, r.stdout + r.stderr

    (package_dir / "files" / "law.txt").write_text("tampered", encoding="utf-8", newline="\n")
    r = _run("verify", "--package-dir", str(package_dir), cwd=backend)
    assert r.returncode == 2
    assert "sha256" in (r.stdout + r.stderr).lower()
