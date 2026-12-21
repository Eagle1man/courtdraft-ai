"""Проверки правок разметки по указанию разметчика."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.gold_correct import apply_corrections, main


def _export(*answers: dict[str, object]) -> dict[str, object]:
    return {"schema": "gold-v1", "task": "facts", "answers": list(answers)}


def test_correction_changes_only_named_fields() -> None:
    export = _export(
        {"item_id": "f-1", "decision": "FACT", "fact_type": "заседание", "amount": "72"}
    )
    corrected, journal = apply_corrections(
        export, [{"item_id": "f-1", "set": {"fact_type": "норма права"}}]
    )
    answer = corrected["answers"][0]
    assert answer["fact_type"] == "норма права"
    assert answer["amount"] == "72"
    assert len(journal) == 1
    assert "заседание" in journal[0] and "норма права" in journal[0]


def test_correction_records_reason() -> None:
    export = _export({"item_id": "f-1", "decision": "FACT", "fact_type": "заседание"})
    _, journal = apply_corrections(
        export,
        [{"item_id": "f-1", "set": {"fact_type": "норма права"}, "reason": "ст. 61 ГПК РФ"}],
    )
    assert "ст. 61 ГПК РФ" in journal[0]


def test_unchanged_value_is_not_logged() -> None:
    export = _export({"item_id": "f-1", "decision": "FACT", "fact_type": "оплата"})
    _, journal = apply_corrections(
        export, [{"item_id": "f-1", "set": {"fact_type": "оплата"}}]
    )
    assert journal == []


def test_unknown_item_is_refused() -> None:
    with pytest.raises(ValueError, match="f-99"):
        apply_corrections(
            _export({"item_id": "f-1", "decision": "FACT", "fact_type": "оплата"}),
            [{"item_id": "f-99", "set": {"fact_type": "иное"}}],
        )


def test_unknown_field_is_refused() -> None:
    """Правка не должна менять служебные поля вроде span."""
    with pytest.raises(ValueError, match="span"):
        apply_corrections(
            _export({"item_id": "f-1", "decision": "FACT", "fact_type": "оплата"}),
            [{"item_id": "f-1", "set": {"span": {"start": 0}}}],
        )


def test_main_writes_corrected_file_and_log(tmp_path: Path) -> None:
    export = tmp_path / "export.json"
    export.write_text(
        json.dumps(_export({"item_id": "f-1", "decision": "FACT", "fact_type": ""}), ensure_ascii=False),
        encoding="utf-8",
    )
    corrections = tmp_path / "corrections.json"
    corrections.write_text(
        json.dumps(
            [{"item_id": "f-1", "set": {"fact_type": "оплата"}, "reason": "перечисление"}],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    out = tmp_path / "out.json"
    log = tmp_path / "log.md"

    assert main(["--export", str(export), "--corrections", str(corrections), "--out", str(out), "--log", str(log)]) == 0
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["answers"][0]["fact_type"] == "оплата"
    text = log.read_text(encoding="utf-8")
    assert "f-1.fact_type" in text
    assert "перечисление" in text
