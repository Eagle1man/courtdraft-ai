"""Проверка воспроизводимости сборки без запуска сервера."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"

REQUIRED_FILES = [
    "backend/app/main.py",
    "backend/app/api/routes/claims.py",
    "backend/app/api/routes/speech.py",
    "backend/app/drafting/claim_builder.py",
    "backend/app/licensing/__init__.py",
    "backend/app/auth/__init__.py",
    "backend/app/harnesses/__init__.py",
    "backend/app/schemas/claim.py",
    "backend/app/services/case_evidence_ingestion.py",
    "backend/app/masking/__init__.py",
    "installer/requirements.lock.txt",
    "backend/tests/data/resol_fixtures.sha256",
]


def main() -> int:
    problems: list[str] = []
    for rel in REQUIRED_FILES:
        if not (ROOT / rel).is_file():
            problems.append(f"отсутствует: {rel}")

    tracked = subprocess.run(
        ["git", "ls-files"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()
    forbidden = [
        name
        for name in tracked
        if Path(name).name in {".env", "dev.key", "qa.key", "sec.key"}
        or name.endswith(".key")
    ]
    if forbidden:
        problems.append(f"секреты в git: {forbidden}")

    compile_result = subprocess.run(
        [sys.executable, "-m", "compileall", "-q", "app"],
        cwd=BACKEND,
        capture_output=True,
        text=True,
        check=False,
    )
    if compile_result.returncode:
        problems.append(f"compileall: {compile_result.stderr[-500:]}")

    if problems:
        print("REPRODUCIBLE_BUILD_FAILED")
        for item in problems:
            print("-", item)
        return 1
    print("REPRODUCIBLE_BUILD_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
