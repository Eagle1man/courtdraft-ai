"""Проверки добора: карточки, где «Да» без выбранного типа."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.gold_followup import build_followup, items_needing_type


def test_only_fact_without_type_is_needed() -> None:
    answers = [
        {"item_id": "f-1", "decision": "FACT", "fact_type": "оплата"},
        {"item_id": "f-2", "decision": "FACT", "fact_type": ""},
        {"item_id": "f-3", "decision": "NO_FACT"},
        {"item_id": "f-4", "decision": "FACT", "fact_type": "  "},
    ]
    assert items_needing_type(answers) == ["f-2", "f-4"]


def test_followup_keeps_original_items(tmp_path: Path) -> None:
    export = tmp_path / "export.json"
    export.write_text(
        json.dumps(
            {
                "schema": "gold-v1",
                "task": "facts",
                "answers": [
                    {"item_id": "f-1", "decision": "FACT", "fact_type": "оплата"},
                    {"item_id": "f-2", "decision": "FACT", "fact_type": ""},
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    source = tmp_path / "input-facts.json"
    source.write_text(
        json.dumps(
            {
                "task": "facts",
                "items": [
                    {"item_id": "f-1", "quote": "Оплачено", "start": 0, "end": 8},
                    {"item_id": "f-2", "quote": "Передано", "start": 10, "end": 18},
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    target, wanted = build_followup(export, source)

    assert wanted == ["f-2"]
    payload = json.loads(target.read_text(encoding="utf-8"))
    assert payload["task"] == "facts"
    assert [item["item_id"] for item in payload["items"]] == ["f-2"]
    assert payload["items"][0]["quote"] == "Передано"
    assert target.name == "input-facts-need-type.json"


def test_followup_refuses_when_nothing_is_missing(tmp_path: Path) -> None:
    export = tmp_path / "export.json"
    export.write_text(
        json.dumps(
            {
                "schema": "gold-v1",
                "answers": [{"item_id": "f-1", "decision": "FACT", "fact_type": "оплата"}],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    source = tmp_path / "input-facts.json"
    source.write_text(
        json.dumps({"task": "facts", "items": [{"item_id": "f-1", "quote": "x"}]}, ensure_ascii=False),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="недоделанных"):
        build_followup(export, source)


def test_followup_reports_unknown_item(tmp_path: Path) -> None:
    export = tmp_path / "export.json"
    export.write_text(
        json.dumps(
            {
                "schema": "gold-v1",
                "answers": [{"item_id": "f-99", "decision": "FACT", "fact_type": ""}],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    source = tmp_path / "input-facts.json"
    source.write_text(
        json.dumps({"task": "facts", "items": [{"item_id": "f-1", "quote": "x"}]}, ensure_ascii=False),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="f-99"):
        build_followup(export, source)
