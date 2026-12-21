from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

MODULE_PATH = (
    Path(__file__).resolve().parents[2] / "scripts" / "kaggle" / "eval_metrics_report.py"
)


def _load_module():
    spec = importlib.util.spec_from_file_location("eval_metrics_report", MODULE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _sample_data(*, details: list[dict] | None = None, include_details: bool = True) -> dict:
    data: dict = {
        "arms": {
            "arm_a": {
                "n": 10,
                "fact_recall": 0.5,
                "citation_precision": 0.75,
                "link_accuracy": 1.0,
                "refusal_on_negative": 0.0,
                "draft_coverage": 0.25,
                "tool_call_valid": 1.0,
                "avg_steps": 3.2,
                "hallucination_count_avg": 0.1,
            }
        }
    }
    if include_details:
        data["details"] = details if details is not None else []
    return data


def _write_results(tmp_path: Path, data: dict, name: str = "results.json") -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def test_extract_arms_reads_all_arms() -> None:
    mod = _load_module()
    data = _sample_data()
    data["arms"]["arm_b"] = {"n": 2, "fact_recall": 0.0}

    arms = mod.extract_arms(data)

    assert list(arms.keys()) == ["arm_a", "arm_b"]
    assert arms["arm_a"]["n"] == 10
    assert arms["arm_b"]["fact_recall"] == 0.0


def test_extract_draft_stats_handles_missing_details() -> None:
    mod = _load_module()

    stats = mod.extract_draft_stats(None)

    assert stats["draft_tasks"] == 0
    assert stats["draft_non_empty"] == 0
    assert stats["draft_with_citations"] == 0
    assert stats["draft_avg_answer_len_chars"] is None


def test_extract_draft_stats_counts_draft_tasks_only() -> None:
    mod = _load_module()
    details = [
        {"task": "draft", "arm": "arm_a", "answer_text": "abc", "citations": []},
        {"task": "fact", "arm": "arm_a", "answer_text": "nope", "citations": ["x"]},
        {"task": "draft", "arm": "arm_b", "answer_text": "defg", "citations": []},
    ]

    stats = mod.extract_draft_stats(details, arm="arm_a")

    assert stats["draft_tasks"] == 1


def test_extract_draft_stats_counts_non_empty_answers() -> None:
    mod = _load_module()
    details = [
        {"task": "draft", "arm": "arm_a", "answer_text": "ответ", "citations": []},
        {"task": "draft", "arm": "arm_a", "answer_text": "   ", "citations": []},
        {"task": "draft", "arm": "arm_a", "answer_text": None, "citations": []},
        {"task": "draft", "arm": "arm_a", "citations": []},
    ]

    stats = mod.extract_draft_stats(details, arm="arm_a")

    assert stats["draft_tasks"] == 4
    assert stats["draft_non_empty"] == 1


def test_extract_draft_stats_counts_citations() -> None:
    mod = _load_module()
    details = [
        {"task": "draft", "arm": "arm_a", "answer_text": "a", "citations": ["doc1"]},
        {"task": "draft", "arm": "arm_a", "answer_text": "b", "citations": []},
        {"task": "draft", "arm": "arm_a", "answer_text": "c", "citations": None},
    ]

    stats = mod.extract_draft_stats(details, arm="arm_a")

    assert stats["draft_with_citations"] == 1


def test_extract_draft_stats_avg_length() -> None:
    mod = _load_module()
    details = [
        {"task": "draft", "arm": "arm_a", "answer_text": "ab", "citations": []},
        {"task": "draft", "arm": "arm_a", "answer_text": "abcd", "citations": []},
        {"task": "draft", "arm": "arm_a", "answer_text": None, "citations": []},
    ]

    stats = mod.extract_draft_stats(details, arm="arm_a")

    assert stats["draft_avg_answer_len_chars"] == pytest.approx((2 + 4 + 0) / 3)


def test_build_report_marks_missing_preflight_fields_as_na(tmp_path: Path) -> None:
    mod = _load_module()
    result = _write_results(tmp_path, _sample_data())

    report = mod.build_report([result])

    assert "n/a (нет поля в results.json)" in report
    assert "preflight_ready_rate" in report
    assert "draft_completion_rate" in report


def test_build_report_contains_arm_and_n(tmp_path: Path) -> None:
    mod = _load_module()
    result = _write_results(tmp_path, _sample_data())

    report = mod.build_report([result])

    assert "| arm_a | 10 |" in report
    assert "results.json" in report


def test_missing_file_raises_clear_error(tmp_path: Path) -> None:
    mod = _load_module()
    missing = tmp_path / "nope" / "results.json"

    with pytest.raises(FileNotFoundError, match="results.json not found"):
        mod.build_report([missing])


def test_resolve_result_paths_accepts_directory(tmp_path: Path) -> None:
    mod = _load_module()
    run_dir = tmp_path / "eval_lora"
    run_dir.mkdir()
    expected = run_dir / "results.json"
    expected.write_text("{}", encoding="utf-8")

    resolved = mod.resolve_result_paths([run_dir])

    assert resolved == [expected]
