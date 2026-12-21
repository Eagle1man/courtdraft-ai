"""Тесты отчёта сравнения baseline и студента."""

from __future__ import annotations

import json
from pathlib import Path

from app.distillation.evaluation.compare import BootstrapInterval, Comparison, TaskScore
from app.distillation.evaluation.report import (
    build_report,
    to_markdown,
    write_report,
)
from app.distillation.schema import TaskType


def _score(
    task_type: TaskType,
    *,
    baseline: float,
    student: float,
    delta: float,
    cases: int = 10,
) -> TaskScore:
    return TaskScore(
        task_type=task_type,
        baseline=baseline,
        student=student,
        delta=delta,
        cases=cases,
    )


def _comparison(
    scores: list[TaskScore],
    intervals: dict[str, BootstrapInterval],
    *,
    seed: int = 42,
) -> Comparison:
    return Comparison(scores=scores, intervals=intervals, seed=seed)


def test_improved_when_growth_without_regressions() -> None:
    scores = [_score(TaskType.FACT_EXTRACTION, baseline=0.50, student=0.70, delta=0.20)]
    intervals = {
        TaskType.FACT_EXTRACTION.value: BootstrapInterval(low=0.05, high=0.35, confidence=0.95),
    }

    report = build_report(_comparison(scores, intervals), title="Eval")

    assert report.verdict == "IMPROVED"


def test_regressed_when_drop_without_growth() -> None:
    scores = [_score(TaskType.DATE_EXTRACTION, baseline=0.80, student=0.60, delta=-0.20)]
    intervals = {
        TaskType.DATE_EXTRACTION.value: BootstrapInterval(low=-0.35, high=-0.05, confidence=0.95),
    }

    report = build_report(_comparison(scores, intervals), title="Eval")

    assert report.verdict == "REGRESSED"


def test_mixed_when_growth_and_regression() -> None:
    scores = [
        _score(TaskType.FACT_EXTRACTION, baseline=0.50, student=0.70, delta=0.20),
        _score(TaskType.DATE_EXTRACTION, baseline=0.80, student=0.60, delta=-0.20),
    ]
    intervals = {
        TaskType.FACT_EXTRACTION.value: BootstrapInterval(low=0.05, high=0.35, confidence=0.95),
        TaskType.DATE_EXTRACTION.value: BootstrapInterval(low=-0.35, high=-0.05, confidence=0.95),
    }

    report = build_report(_comparison(scores, intervals), title="Eval")

    assert report.verdict == "MIXED"


def test_no_effect_on_empty_task_list() -> None:
    report = build_report(_comparison([], {}), title="Empty")

    assert report.verdict == "NO_EFFECT"


def test_summary_contains_baseline_student_delta() -> None:
    scores = [_score(TaskType.FACT_EXTRACTION, baseline=0.50, student=0.60, delta=0.10)]
    intervals = {
        TaskType.FACT_EXTRACTION.value: BootstrapInterval(low=0.02, high=0.18, confidence=0.95),
    }

    report = build_report(_comparison(scores, intervals), title="Eval")

    assert "FACT_EXTRACTION" in report.summary
    assert "baseline 0.50" in report.summary
    assert "student 0.60" in report.summary
    assert "delta +0.10" in report.summary
    assert "CI [0.02, 0.18]" in report.summary


def test_to_markdown_contains_table_and_ci_warning() -> None:
    scores = [_score(TaskType.FACT_EXTRACTION, baseline=0.50, student=0.60, delta=0.10)]
    intervals = {
        TaskType.FACT_EXTRACTION.value: BootstrapInterval(low=0.02, high=0.18, confidence=0.95),
    }
    report = build_report(_comparison(scores, intervals), title="Report")

    markdown = to_markdown(report)

    assert "# Report" in markdown
    assert "**Вердикт:**" in markdown
    assert "| Task | baseline | student | delta | CI |" in markdown
    assert "| FACT_EXTRACTION | 0.50 | 0.60 | +0.10 | [0.02, 0.18] |" in markdown
    assert "Улучшение считается доказанным только при CI выше нуля." in markdown


def test_write_report_creates_valid_json(tmp_path: Path) -> None:
    scores = [_score(TaskType.FACT_EXTRACTION, baseline=0.50, student=0.60, delta=0.10)]
    intervals = {
        TaskType.FACT_EXTRACTION.value: BootstrapInterval(low=0.02, high=0.18, confidence=0.95),
    }
    report = build_report(_comparison(scores, intervals), title="Eval")
    path = tmp_path / "nested" / "report.json"

    write_report(report, path)

    assert path.exists()
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["verdict"] == "IMPROVED"
    assert data["title"] == "Eval"


def test_as_dict_contains_verdict_and_scores() -> None:
    scores = [_score(TaskType.FACT_EXTRACTION, baseline=0.50, student=0.60, delta=0.10)]
    intervals = {
        TaskType.FACT_EXTRACTION.value: BootstrapInterval(low=0.02, high=0.18, confidence=0.95),
    }
    report = build_report(_comparison(scores, intervals), title="Eval")

    data = report.as_dict()

    assert data["verdict"] == "IMPROVED"
    assert "comparison" in data
    comparison = data["comparison"]
    assert isinstance(comparison, dict)
    scores_data = comparison["scores"]
    assert isinstance(scores_data, list)
    assert len(scores_data) == 1
    assert scores_data[0]["task_type"] == "FACT_EXTRACTION"


def test_markdown_row_order_matches_scores_order() -> None:
    scores = [
        _score(TaskType.DATE_EXTRACTION, baseline=0.40, student=0.50, delta=0.10),
        _score(TaskType.FACT_EXTRACTION, baseline=0.70, student=0.80, delta=0.10),
        _score(TaskType.AMOUNT_EXTRACTION, baseline=0.30, student=0.35, delta=0.05),
    ]
    intervals = {
        TaskType.DATE_EXTRACTION.value: BootstrapInterval(low=0.01, high=0.20, confidence=0.95),
        TaskType.FACT_EXTRACTION.value: BootstrapInterval(low=0.01, high=0.20, confidence=0.95),
        TaskType.AMOUNT_EXTRACTION.value: BootstrapInterval(low=-0.01, high=0.10, confidence=0.95),
    }
    report = build_report(_comparison(scores, intervals), title="Order")

    markdown = to_markdown(report)
    date_pos = markdown.index("| DATE_EXTRACTION |")
    fact_pos = markdown.index("| FACT_EXTRACTION |")
    amount_pos = markdown.index("| AMOUNT_EXTRACTION |")

    assert date_pos < fact_pos < amount_pos
