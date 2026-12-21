"""Проверки слияния экспортов разметки."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.gold_merge import merge_exports


def _export(*answers: dict[str, object]) -> dict[str, object]:
    return {
        "schema": "gold-v1",
        "task": "facts",
        "annotator": "орлов",
        "exported_at": "2026-12-01T23:16:00",
        "answers": list(answers),
    }


def test_later_file_wins_by_card_id() -> None:
    base = _export(
        {"item_id": "f-1", "decision": "FACT", "fact_type": "заседание"},
        {"item_id": "f-2", "decision": "NO_FACT"},
    )
    add = _export({"item_id": "f-1", "decision": "FACT", "fact_type": "документ"})

    merged, report = merge_exports(base, [add])

    answers = {answer["item_id"]: answer for answer in merged["answers"]}
    assert answers["f-1"]["fact_type"] == "документ"
    assert answers["f-2"]["decision"] == "NO_FACT"
    assert report["total"] == 2
    assert report["replaced"] == ["f-1"]


def test_new_cards_are_appended() -> None:
    base = _export({"item_id": "f-1", "decision": "NO_FACT"})
    add = _export({"item_id": "f-9", "decision": "FACT", "fact_type": "оплата"})

    merged, _ = merge_exports(base, [add])

    assert [answer["item_id"] for answer in merged["answers"]] == ["f-1", "f-9"]


def test_cards_missing_from_case_are_dropped() -> None:
    """После пересборки материала номер мог сдвинуться — чужой ответ не берём."""
    base = _export(
        {"item_id": "f-1", "decision": "FACT", "fact_type": "оплата"},
        {"item_id": "f-77", "decision": "FACT", "fact_type": "оплата"},
    )

    merged, report = merge_exports(base, [], known_ids={"f-1"})

    assert [answer["item_id"] for answer in merged["answers"]] == ["f-1"]
    assert report["dropped"] == ["f-77"]


def test_answer_without_id_is_refused() -> None:
    base = _export({"decision": "FACT", "fact_type": "оплата"})
    with pytest.raises(ValueError, match="item_id"):
        merge_exports(base, [])


def test_export_without_answers_is_refused() -> None:
    with pytest.raises(ValueError, match="answers"):
        merge_exports({"schema": "gold-v1"}, [])


def test_cli_writes_merged_file(tmp_path: Path) -> None:
    from scripts.gold_merge import main

    base = tmp_path / "base.json"
    base.write_text(json.dumps(_export({"item_id": "f-1", "decision": "NO_FACT"}), ensure_ascii=False), encoding="utf-8")
    add = tmp_path / "add.json"
    add.write_text(
        json.dumps(_export({"item_id": "f-1", "decision": "FACT", "fact_type": "оплата"}), ensure_ascii=False),
        encoding="utf-8",
    )
    out = tmp_path / "merged.json"

    assert main(["--base", str(base), "--add", str(add), "--out", str(out)]) == 0
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["answers"][0]["fact_type"] == "оплата"
