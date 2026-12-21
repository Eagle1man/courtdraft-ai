from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = BACKEND_DIR / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import eval_v4_report  # noqa: E402


@pytest.fixture()
def sample_results() -> dict[str, object]:
    return {
        "eval_path": "eval/sample.jsonl",
        "arms": {
            "baseline": {
                "n": 2,
                "fact_recall": 0.5,
                "draft_coverage": 0.75,
                "link_accuracy": 1.0,
                "citation_precision": 0.5,
                "hallucination_count_avg": 1.5,
                "tool_call_valid": 0.8,
                "refusal_on_negative": 1.0,
                "avg_steps": 3.2,
            },
            "candidate": {
                "n": 1,
                "fact_recall": 1.0,
                "draft_coverage": 1.0,
                "link_accuracy": 0.0,
                "citation_precision": 1.0,
                "hallucination_count_avg": 0,
                "tool_call_valid": 1.0,
                "refusal_on_negative": 0.0,
                "avg_steps": 2,
            },
        },
        "details": [
            {
                "id": "ex-1",
                "task": "qa",
                "metrics": {
                    "fact_recall": 0.0,
                    "link_accuracy": True,
                    "draft_coverage": 0.5,
                },
            },
            {
                "id": "ex-2",
                "task": "qa",
                "metrics": {
                    "fact_recall": 1.0,
                    "link_accuracy": False,
                    "draft_coverage": 1.0,
                },
            },
            {
                "id": "ex-3",
                "task": "draft",
                "metrics": {
                    "fact_recall": 0.5,
                    "link_accuracy": True,
                    "draft_coverage": 0.25,
                },
            },
        ],
    }


def test_build_report_contains_totals(sample_results: dict[str, object]) -> None:
    report = eval_v4_report.build_report(sample_results)

    assert report["totals"] == {"arms": 2, "details": 3, "tasks": 2}
    assert len(report["arms"]) == 2
    assert len(report["tasks"]) == 2
    assert report["worst_fact_recall"][0]["id"] == "ex-1"


def test_render_markdown_contains_arms_and_task_table(
    sample_results: dict[str, object],
) -> None:
    report = eval_v4_report.build_report(sample_results)
    md = eval_v4_report.render_markdown(report)

    assert "baseline" in md
    assert "candidate" in md
    assert "## Tasks" in md
    assert "| task | count | fact_recall_avg | link_accuracy_avg | draft_coverage_avg |" in md
    assert "| qa | 2 | 50.0% | 50.0% | 75.0% |" in md


def test_write_report_creates_json_and_md(
    tmp_path: Path, sample_results: dict[str, object]
) -> None:
    results_path = tmp_path / "results.json"
    results_path.write_text(
        json.dumps(sample_results, ensure_ascii=False),
        encoding="utf-8",
    )

    report = eval_v4_report.build_report(
        eval_v4_report.load_results(results_path)
    )
    md_path, json_path = eval_v4_report.write_report(report, tmp_path / "out")

    assert md_path.exists()
    assert json_path.exists()

    md = md_path.read_text(encoding="utf-8")
    assert "baseline" in md
    assert "candidate" in md
    assert "## Tasks" in md

    parsed = json.loads(json_path.read_text(encoding="utf-8"))
    assert "totals" in parsed
    assert parsed["totals"]["arms"] == 2


def test_missing_keys_become_na(tmp_path: Path) -> None:
    results = {
        "arms": {"baseline": {"n": 1, "fact_recall": None}},
        "details": [{"id": "x", "task": "qa", "metrics": {"draft_coverage": 0.5}}],
    }
    report = eval_v4_report.build_report(results)
    md = eval_v4_report.render_markdown(report)

    assert "n/a" in md
    parsed = json.loads(json.dumps(report))
    assert parsed["totals"]["arms"] == 1


def test_cli_on_synthetic_file(tmp_path: Path, sample_results: dict[str, object]) -> None:
    results_path = tmp_path / "results.json"
    out_dir = tmp_path / "out"
    results_path.write_text(
        json.dumps(sample_results, ensure_ascii=False),
        encoding="utf-8",
    )

    cmd = [
        sys.executable,
        str(SCRIPTS_DIR / "eval_v4_report.py"),
        "--results",
        str(results_path),
        "--out",
        str(out_dir),
    ]
    completed = subprocess.run(cmd, capture_output=True, text=True, check=False)

    assert completed.returncode == 0, completed.stdout + "\n" + completed.stderr
    report_json = out_dir / "report.json"
    report_md = out_dir / "report.md"
    assert report_json.exists()
    assert report_md.exists()

    parsed = json.loads(report_json.read_text(encoding="utf-8"))
    assert parsed["totals"]["details"] == 3
    md = report_md.read_text(encoding="utf-8")
    assert "baseline" in md
    assert "## Tasks" in md
