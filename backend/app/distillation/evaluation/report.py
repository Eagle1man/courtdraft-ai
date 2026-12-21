"""Отчёт по сравнению baseline и студента.

Превращает статистическое сравнение в человекочитаемый вердикт: где
улучшение доказано интервалом, а где данных недостаточно для вывода.
"""

from __future__ import annotations

import json
from pathlib import Path

from app.distillation.evaluation.compare import Comparison
from app.distillation.schema import CdtpModel


class EvaluationReport(CdtpModel):
    """Итог сравнения с вердиктом для решения о принятии модели."""

    title: str
    comparison: Comparison
    verdict: str  # "IMPROVED" | "REGRESSED" | "MIXED" | "NO_EFFECT"
    summary: str

    def as_dict(self) -> dict[str, object]:
        """Сериализовать отчёт в JSON-совместимый словарь."""
        return self.model_dump(mode="json")


def _format_score_line(
    *,
    task_type: str,
    baseline: float,
    student: float,
    delta: float,
    low: float,
    high: float,
) -> str:
    return (
        f"{task_type}: baseline {baseline:.2f} -> student {student:.2f} "
        f"(delta {delta:+.2f}, CI [{low:.2f}, {high:.2f}])"
    )


def build_report(comparison: Comparison, *, title: str) -> EvaluationReport:
    """Построить отчёт и вердикт по результатам сравнения."""
    improved = comparison.improved_tasks()
    regressed = comparison.regressed_tasks()

    if improved and not regressed:
        verdict = "IMPROVED"
    elif regressed and not improved:
        verdict = "REGRESSED"
    elif improved and regressed:
        verdict = "MIXED"
    else:
        verdict = "NO_EFFECT"

    lines: list[str] = []
    for score in comparison.scores:
        interval = comparison.intervals[score.task_type.value]
        lines.append(
            _format_score_line(
                task_type=score.task_type.value,
                baseline=score.baseline,
                student=score.student,
                delta=score.delta,
                low=interval.low,
                high=interval.high,
            )
        )
    summary = "\n".join(lines)

    return EvaluationReport(
        title=title,
        comparison=comparison,
        verdict=verdict,
        summary=summary,
    )


def to_markdown(report: EvaluationReport) -> str:
    """Отрендерить отчёт в Markdown с таблицей и предупреждением про CI."""
    lines: list[str] = [
        f"# {report.title}",
        "",
        f"**Вердикт:** {report.verdict}",
        "",
        "| Task | baseline | student | delta | CI |",
        "| --- | ---: | ---: | ---: | --- |",
    ]

    for score in report.comparison.scores:
        interval = report.comparison.intervals[score.task_type.value]
        ci_text = f"[{interval.low:.2f}, {interval.high:.2f}]"
        lines.append(
            f"| {score.task_type.value} | {score.baseline:.2f} | {score.student:.2f} | "
            f"{score.delta:+.2f} | {ci_text} |"
        )

    lines.extend(
        [
            "",
            "Улучшение считается доказанным только при CI выше нуля.",
        ]
    )
    return "\n".join(lines)


def write_report(report: EvaluationReport, path: Path) -> None:
    """Записать отчёт в JSON-файл."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(report.as_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
