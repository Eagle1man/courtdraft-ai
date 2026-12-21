"""Проверки списка карточек на переразметку."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.gold_redo import build_redo, split_ids


def _source(tmp_path: Path) -> Path:
    path = tmp_path / "input-facts.json"
    path.write_text(
        json.dumps(
            {
                "task": "facts",
                "items": [
                    {"item_id": "f-00001", "quote": "первый", "start": 0, "end": 6},
                    {"item_id": "f-00002", "quote": "второй", "start": 7, "end": 13},
                    {"item_id": "f-00003", "quote": "третий", "start": 14, "end": 20},
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return path


def test_split_ids_accepts_commas_and_semicolons() -> None:
    assert split_ids("f-1, f-2; f-3 ,f-1") == ["f-1", "f-2", "f-3"]


def test_redo_keeps_original_items(tmp_path: Path) -> None:
    source = _source(tmp_path)
    target, count = build_redo(source, ["f-00002", "f-00003"])

    assert count == 2
    assert target.name == "input-facts-redo.json"
    payload = json.loads(target.read_text(encoding="utf-8"))
    assert [item["item_id"] for item in payload["items"]] == ["f-00002", "f-00003"]
    assert payload["items"][0]["quote"] == "второй"


def test_unknown_card_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="f-00099"):
        build_redo(_source(tmp_path), ["f-00099"])


def test_empty_list_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="пуст"):
        build_redo(_source(tmp_path), [])
