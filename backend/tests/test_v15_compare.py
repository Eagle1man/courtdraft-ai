"""Тесты локального сравнения результатов v15 A-E."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest


def _load_compare_module():
    root = Path(__file__).resolve().parents[2]
    module_path = root / "scripts" / "kaggle" / "v15_eval" / "compare.py"
    if not module_path.exists():
        pytest.skip(f"compare.py отсутствует: {module_path}", allow_module_level=True)
    spec = importlib.util.spec_from_file_location("v15_compare_under_test", module_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


compare = _load_compare_module()


def _write_run(root: Path, variant: str, *, truncated: bool) -> None:
    run = root / f"v15_{variant}"
    run.mkdir(parents=True)
    payload = {
        "v15_contract": {"source": "eval:reduced_answer"},
        "arms": {
            "drtulu_lora": {
                "n": 1,
                "v15_format": {
                    "wrapper_compliance_rate": 1.0,
                    "json_parse_rate": 1.0,
                    "schema_valid_rate": 1.0,
                    "citation_source_valid_rate": 1.0,
                },
                "v15_content": {
                    "fact_recall": 0.5,
                    "draft_coverage": 0.0,
                    "link_accuracy": 0.0,
                    "citation_precision": 1.0,
                    "hallucination_avg": 0.0,
                    "refusal_on_negative": 0.0,
                },
            }
        },
    }
    (run / "results.json").write_text(json.dumps(payload), encoding="utf-8")
    detail = {
        "arm": "drtulu_lora",
        "truncated": truncated,
        "finish_reason": "length" if truncated else "eos",
        "parse_status": "valid_json",
    }
    (run / "results_details.jsonl").write_text(json.dumps(detail) + "\n", encoding="utf-8")


def test_collect_and_render(tmp_path: Path) -> None:
    _write_run(tmp_path, "baseline", truncated=False)
    _write_run(tmp_path, "schema", truncated=True)
    comparison = compare.collect(tmp_path)
    assert comparison["variants_found"] == ["baseline", "schema"]
    assert comparison["runs"]["schema"]["arms"]["drtulu_lora"]["telemetry"]["truncation_rate"] == 1.0

    markdown = compare.render_markdown(comparison)
    assert "| Variant | Arm |" in markdown
    assert "`schema` / `drtulu_lora`" in markdown
    assert "truncated=1" in markdown


def test_empty_root_reports_nothing(tmp_path: Path) -> None:
    comparison = compare.collect(tmp_path)
    assert comparison["variants_found"] == []
    assert "No `v15_*/results.json` found." in compare.render_markdown(comparison)
