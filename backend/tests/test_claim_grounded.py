"""Проверка, что извлечённая сумма действительно есть в документе."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from claim_quality import amount_in_text  # noqa: E402


def test_amount_with_comma_found() -> None:
    assert amount_in_text(372240, "задолженность 3 722,40 руб.")


def test_small_amount_found() -> None:
    assert amount_in_text(45784, "пени 457,84 руб.")


def test_absent_amount_not_found() -> None:
    assert not amount_in_text(500000, "в тексте другой суммы нет")


def test_partial_number_not_matched() -> None:
    assert not amount_in_text(372240, "номер 13 722 401 не сумма")
