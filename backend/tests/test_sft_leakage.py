"""SFT-датасет не должен видеть готовый ответ суда во входе."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

from app.agents.evidence_pack import load_template
from app.verification.leakage import resolution_markers, strip_resolution

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "dataset" / "build_sft.py"


@pytest.fixture(scope="module")
def build_sft() -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_sft", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_strip_resolution_removes_court_speech() -> None:
    text = "Истец просит взыскать 100 руб.\n\nСуд установил: требование не подлежит удовлетворению."
    cleaned, removed = strip_resolution(text)

    assert removed > 0
    assert "Суд установил" not in cleaned
    assert resolution_markers(text)
    assert not resolution_markers(cleaned)


def test_sft_pack_uses_only_materials(build_sft: ModuleType) -> None:
    record = {
        "case_number": "1-1/2026",
        "descriptive": "Истец просит взыскать 111 руб. по договору.",
        "established": "Суд установил: взыскать 999999 руб. с ответчика.",
    }
    section = next(
        item for item in load_template()["sections"] if item["key"] == "established"
    )

    pack = build_sft._pack_for(record, section)

    assert "999999" not in pack.documents["решение.txt"]
    assert "999999" not in pack.items[0].text
    assert "111" in pack.documents["решение.txt"]
    assert "999999" not in pack.amounts
