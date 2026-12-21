"""Проверки сборки автономного HTML для разметки."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts import gold_bundle


def prepare_case(root: Path, case_id: str = "case-1") -> Path:
    case = root / "gold" / case_id
    (case).mkdir(parents=True)
    (case / "input-facts.json").write_text(
        json.dumps(
            {
                "task": "facts",
                "items": [
                    {"item_id": "f-1", "case_id": case_id, "source_id": "01-иск", "quote": "Оплачено 150 000 руб.", "start": 0, "end": 22}
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (case / "input-linking.json").write_text(
        json.dumps({"task": "linking", "pairs": []}), encoding="utf-8"
    )
    source = root / "gold" / "source" / case_id
    source.mkdir(parents=True)
    (source / "01-иск.txt").write_text("Оплачено 150 000 руб. по договору.", encoding="utf-8")
    return case


def test_embed_json_does_not_close_script_tag() -> None:
    payload = {"quote": "до </script> после"}
    embedded = gold_bundle.embed_json(payload)
    assert "</script>" not in embedded
    assert json.loads(embedded)["quote"] == "до </script> после"


def test_bundle_is_self_contained(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    prepare_case(tmp_path)
    monkeypatch.setattr(gold_bundle, "DATA_DIR", tmp_path / "gold")
    monkeypatch.setattr(gold_bundle, "SOURCE_DIR", tmp_path / "gold" / "source")
    monkeypatch.setattr(gold_bundle, "list_cases", lambda *a, **k: [])

    target = gold_bundle.build_bundle("case-1", out_dir=tmp_path / "out")
    html = target.read_text(encoding="utf-8")

    assert target.name == "case-1.html"
    assert 'src="app.js"' not in html
    assert 'href="styles.css"' not in html
    assert "<style>" in html
    assert "window.__GOLD_BUNDLE__" in html
    assert "Оплачено 150 000 руб. по договору." in html
    assert "f-1" in html


def test_bundle_without_sources_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    prepare_case(tmp_path)
    monkeypatch.setattr(gold_bundle, "DATA_DIR", tmp_path / "gold")
    monkeypatch.setattr(gold_bundle, "SOURCE_DIR", tmp_path / "gold" / "source")
    monkeypatch.setattr(gold_bundle, "list_cases", lambda *a, **k: [])
    (tmp_path / "gold" / "source" / "case-1" / "01-иск.txt").unlink()

    with pytest.raises(FileNotFoundError):
        gold_bundle.build_bundle("case-1", out_dir=tmp_path / "out")
