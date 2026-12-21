"""Тесты подготовки обучающих данных из Gold."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from gold_to_training import assign_split, fact_answer  # noqa: E402


def test_split_is_deterministic() -> None:
    first = assign_split("case-2-101-2025")
    assert first == assign_split("case-2-101-2025")
    assert first in {"train", "val", "test"}


def test_split_differs_for_different_cases() -> None:
    splits = {assign_split(f"case-{index}") for index in range(200)}
    assert splits == {"train", "val", "test"}


def test_fact_answer_is_valid_json() -> None:
    import json

    payload = json.loads(
        fact_answer(
            [
                {"quote": "Остаток долга 80 000 руб.", "fact_type": "задолженность", "amount": 80000.0},
                {"quote": "Договор заключён.", "fact_type": "договор", "amount": None},
            ]
        )
    )
    assert payload[0]["quote"] == "Остаток долга 80 000 руб."
    assert payload[0]["amount"] == 80000.0
    assert payload[1]["fact_type"] == "договор"


def test_fact_answer_keeps_quotes_verbatim() -> None:
    import json

    quote = "Сумма займа: 250 000,00 руб."
    payload = json.loads(fact_answer([{"quote": quote, "fact_type": "договор", "amount": 250000.0}]))
    assert payload[0]["quote"] == quote
