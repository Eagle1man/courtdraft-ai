from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest


def _load_eval_module():
    repo_root = Path(__file__).resolve().parents[2]
    runtime_path = repo_root / "scripts" / "kaggle" / "v15_eval" / "runtime" / "eval_drtulu.py"
    artifact_path = repo_root / "artifacts" / "eval_bundle" / "eval" / "eval_drtulu.py"
    runtime_dir = runtime_path.parent
    if runtime_dir.exists():
        # Runtime — source of truth. При наличии runtime нельзя молча пропускать тест.
        if not runtime_path.exists():
            raise AssertionError(
                f"runtime существует, но eval_drtulu.py отсутствует: {runtime_path}"
            )
        eval_path = runtime_path
    elif artifact_path.exists():
        eval_path = artifact_path
    else:
        pytest.skip(
            f"eval-код недоступен (нет runtime и artifacts): {runtime_path}",
            allow_module_level=True,
        )
    eval_dir = str(eval_path.parent)
    if eval_dir not in sys.path:
        sys.path.insert(0, eval_dir)
    spec = importlib.util.spec_from_file_location("eval_drtulu_v15_test", eval_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module

class _FakeGenerator:
    def __init__(self) -> None:
        self.last_raw_output = (
            '<answer>{"answer":"Срок исковой давности составляет 3 года.","citations":[],"norms":[],'
            '"needs_review":false,"gaps":[]}</answer>'
        )
        self.last_parse_status = "valid_json"
        self.answer_finish_reason = "eos"
        self.answer_truncated = False
        self.answer_generated_tokens = 12
        self.v15_variant = "schema"

    def __call__(self, messages, **kwargs):  # noqa: ANN001, ANN003
        return self.last_raw_output


def test_evaluate_example_captures_telemetry(tmp_path: Path) -> None:
    mod = _load_eval_module()
    eval_jsonl = tmp_path / "eval.jsonl"
    example = {
        "id": "ex1",
        "case_id": "case1",
        "task": "fact",
        "split": "test",
        "messages": [{"role": "user", "content": "Каков срок?"}],
        "expected": {"key_facts": ["3 года"]},
        "meta": {},
    }
    eval_jsonl.write_text(json.dumps(example, ensure_ascii=False) + "\n", encoding="utf-8")
    cases_dir = tmp_path / "cases"
    cases_dir.mkdir()

    examples = mod.load_examples(eval_jsonl)
    assert len(examples) == 1

    row = mod.evaluate_example(examples[0], _FakeGenerator(), cases_dir)

    assert row["raw"] == _FakeGenerator().last_raw_output
    assert row["parse_status"] == "valid_json"
    assert row["finish_reason"] == "eos"
    assert row["truncated"] is False
    assert row["generated_tokens"] == 12
    assert row["variant"] == "schema"
    # telemetry is present alongside existing keys
    assert row["id"] == "ex1"
    assert row["task"] == "fact"
    assert "metrics" in row
    # case_docs is carried for v15 content metrics but must not leak to reports
    assert isinstance(row.get("case_docs"), dict)


def test_attach_v15_metrics_adds_format_and_content() -> None:
    mod = _load_eval_module()
    report = {
        "eval_path": "x.jsonl",
        "cases_dir": "cases",
        "arms": {"arm_a": {"n": 1}},
        "details": {
            "arm_a": [
                {
                    "id": "ex1",
                    "case_id": "case1",
                    "task": "fact",
                    "raw": '<answer>{"answer":"ok","citations":[],"norms":[],"needs_review":false,"gaps":[]}</answer>',
                    "parse_status": "valid_json",
                    "answer_json": {
                        "answer": "ok",
                        "citations": [],
                        "norms": [],
                        "needs_review": False,
                        "gaps": [],
                    },
                    "answer_text": "ok",
                    "expected": {"key_facts": ["ok"]},
                    "meta": {},
                    "case_docs": {},
                }
            ]
        },
    }

    out = mod.attach_v15_metrics(report)
    arm = out["arms"]["arm_a"]
    assert "v15_format" in arm
    assert "v15_content" in arm
    assert "v15_format_ok" in arm
    assert "v15_draft_coverage_positive_is_not_enough" in arm
    assert isinstance(out["v15_contract"]["source"], str)


def test_write_reports_writes_json_md_and_details_jsonl(tmp_path: Path) -> None:
    mod = _load_eval_module()
    row = {
        "id": "ex1",
        "case_id": "case1",
        "task": "fact",
        "split": "test",
        "arm": "arm_a",
        "output": "<answer>{}</answer>",
        "answer_text": "ok",
        "answer_json": {"answer": "ok", "citations": [], "norms": [], "needs_review": False, "gaps": []},
        "answer_parse_error": None,
        "raw": "<answer>{}</answer>",
        "parse_status": "valid_json",
        "finish_reason": "eos",
        "truncated": False,
        "generated_tokens": 12,
        "variant": "schema",
        "case_docs": {"doc1": "secret should not leak"},
        "metrics": {
            "fact_recall": 1.0,
            "citation_precision": None,
            "citation_precision_ok": 0,
            "citation_precision_total": 0,
            "hallucination_count": 0,
            "tool_call_valid": None,
            "tool_calls_valid": 0,
            "tool_calls_total": 0,
            "refusal_on_negative": None,
            "draft_coverage": None,
            "link_accuracy": None,
            "link_cited_both": None,
            "steps": 1,
        },
        "meta": {},
        "expected": {},
    }
    report = {
        "eval_path": "x.jsonl",
        "cases_dir": "cases",
        "arms": {
            "arm_a": {
                "n": 1,
                "fact_recall": 1.0,
                "draft_coverage": None,
                "link_accuracy": None,
                "citation_precision": None,
                "hallucination_count_avg": 0.0,
                "tool_call_valid": None,
                "refusal_on_negative": None,
                "avg_steps": 1.0,
                "v15_format": {"wrapper_compliance_rate": 1.0, "json_parse_rate": 1.0, "schema_valid_rate": 1.0, "citation_source_valid_rate": 0.0},
                "v15_content": {"fact_recall": 1.0, "draft_coverage": 0.0, "link_accuracy": 0.0, "citation_precision": 0.0, "hallucination_avg": 0.0, "refusal_on_negative": 0.0},
                "v15_format_ok": True,
                "v15_draft_coverage_positive_is_not_enough": False,
            }
        },
        "details": {"arm_a": [row]},
        "v15_contract": {"source": "eval:reduced_answer"},
    }

    out_json = tmp_path / "results.json"
    out_md = tmp_path / "results.md"
    mod.write_reports(report, out_json, out_md)

    assert out_json.exists()
    assert out_md.exists()
    details_path = tmp_path / "results_details.jsonl"
    assert details_path.exists()

    saved = json.loads(out_json.read_text(encoding="utf-8"))
    assert saved["v15_contract"]["source"] == "eval:reduced_answer"
    assert saved["details"][0]["parse_status"] == "valid_json"
    assert saved["details"][0]["finish_reason"] == "eos"
    assert saved["details"][0]["truncated"] is False
    assert saved["details"][0]["generated_tokens"] == 12
    assert saved["details"][0]["variant"] == "schema"
    assert "case_docs" not in saved["details"][0]

    jsonl_rows = [json.loads(line) for line in details_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(jsonl_rows) == 1
    jr = jsonl_rows[0]
    assert jr["raw"] == "<answer>{}</answer>"
    assert jr["parse_status"] == "valid_json"
    assert jr["finish_reason"] == "eos"
    assert jr["truncated"] is False
    assert jr["generated_tokens"] == 12
    assert jr["variant"] == "schema"
    assert "case_docs" not in jr

    md = out_md.read_text(encoding="utf-8")
    assert "## V15 format vs content" in md
    assert "coverage_not_enough" in md
