"""Регрессии lock-файла: пины уникальны и соответствуют рабочему runtime."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LOCK = ROOT / "installer" / "requirements.lock.txt"
_REQUIREMENT = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==([^\s;]+)$")


def _requirements() -> dict[str, str]:
    requirements: dict[str, str] = {}
    for line_number, raw_line in enumerate(LOCK.read_text(encoding="utf-8").splitlines(), 1):
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        match = _REQUIREMENT.fullmatch(line)
        assert match is not None, f"неподдерживаемая строка lock: {line_number}: {line}"
        name, version = match.groups()
        normalized = re.sub(r"[-_.]+", "-", name).lower()
        assert normalized not in requirements, f"дубль зависимости {name} в строке {line_number}"
        requirements[normalized] = version
    return requirements


def test_lock_has_unique_distribution_names() -> None:
    assert "packaging" in _requirements()


def test_packaging_matches_portable_runtime() -> None:
    # Python 3.12.10 в рабочей установке импортирует packaging 26.3.
    assert _requirements()["packaging"] == "26.3"
