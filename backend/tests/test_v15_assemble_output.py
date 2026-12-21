"""Тесты сборки вывода v15 из results.json."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest


def _load_module():
    root = Path(__file__).resolve().parents[2]
    module_path = root / "scripts" / "kaggle" / "v15_eval" / "assemble_output.py"
    if not module_path.exists():
        pytest.skip(f"assemble_output.py отсутствует: {module_path}", allow_module_level=True)
    spec = importlib.util.spec_from_file_location("v15_assemble_under_test", module_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


a = _load_module()


def _results(arms: dict | None = None, details: list | None = None) -> dict:
    return {
        "arms": arms if arms is not None else {"drtulu_lora": {"draft_coverage": 0.5}},
        "details": details if details is not None else [{"id": "case-1", "task": "draft"}],
    }


def _write_variant(root: Path, variant: str, payload: dict) -> Path:
    path = root / f"v15_{variant}"
    path.mkdir(parents=True)
    (path / "results.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def test_assembles_summary_and_details(tmp_path: Path) -> None:
    _write_variant(tmp_path, "baseline", _results())
    _write_variant(tmp_path, "schema", _results())

    report = a.assemble(tmp_path)
    assert report["variants"] == ["baseline", "schema"]
    summary = json.loads((tmp_path / "v15_summary.json").read_text(encoding="utf-8"))
    assert set(summary["runs"]) == {"baseline", "schema"}
    assert summary["runs"]["baseline"]["arms"]["drtulu_lora"]["draft_coverage"] == 0.5
    for variant in ("baseline", "schema"):
        details = (tmp_path / f"v15_{variant}" / "results_details.jsonl").read_text(encoding="utf-8")
        assert json.loads(details.strip())["id"] == "case-1"


def test_existing_details_not_rewritten_without_force(tmp_path: Path) -> None:
    variant_dir = _write_variant(tmp_path, "baseline", _results())
    details_path = variant_dir / "results_details.jsonl"
    details_path.write_text('{"id": "old"}\n', encoding="utf-8")

    report = a.assemble(tmp_path)
    assert report["written_details"] == []
    assert json.loads(details_path.read_text(encoding="utf-8").strip())["id"] == "old"

    report = a.assemble(tmp_path, force=True)
    assert report["written_details"]
    assert json.loads(details_path.read_text(encoding="utf-8").strip())["id"] == "case-1"


def test_missing_arms_fails_closed(tmp_path: Path) -> None:
    path = tmp_path / "v15_baseline"
    path.mkdir()
    (path / "results.json").write_text(json.dumps({"details": [{"id": "x"}]}), encoding="utf-8")
    with pytest.raises(a.AssembleError):
        a.assemble(tmp_path)


def test_empty_details_fails_closed(tmp_path: Path) -> None:
    path = tmp_path / "v15_baseline"
    path.mkdir()
    (path / "results.json").write_text(
        json.dumps({"arms": {"drtulu_lora": {}}, "details": []}), encoding="utf-8"
    )
    with pytest.raises(a.AssembleError):
        a.assemble(tmp_path)


def test_no_variant_dirs_fails_closed(tmp_path: Path) -> None:
    with pytest.raises(a.AssembleError):
        a.assemble(tmp_path)


def test_broken_json_fails_closed(tmp_path: Path) -> None:
    path = tmp_path / "v15_baseline"
    path.mkdir()
    (path / "results.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(a.AssembleError):
        a.assemble(tmp_path)


def test_bad_variant_dir_name_fails_closed(tmp_path: Path) -> None:
    path = tmp_path / "v15_"
    path.mkdir()
    (path / "results.json").write_text(json.dumps(_results()), encoding="utf-8")
    with pytest.raises(a.AssembleError):
        a.assemble(tmp_path)
