"""Отчёт о потерях фактов по этапам пайплайна релевантности.

Показывает, на каком этапе теряются факты: source filter → segmenter →
candidate → token budget → selector. Без гейта: сумма потерь и
selected_covered сходится с facts_total.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from pydantic import Field

_BACKEND_ROOT = Path(__file__).resolve().parents[2]
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

from app.distillation.schema import CdtpModel  # noqa: E402

STAGES: tuple[str, ...] = (
    "source_filter",
    "segmenter",
    "candidate",
    "token_budget",
    "selector",
)


class StageLoss(CdtpModel):
    """Потеря фактов на одном этапе."""

    stage: str
    lost: int
    remaining: int
    reason: str = ""


class CaseLossReport(CdtpModel):
    """Разложение потерь по этапам для одного дела."""

    case_id: str
    facts_total: int
    stages: list[StageLoss] = Field(default_factory=list)

    def lost_total(self) -> int:
        return self.facts_total - self._selected_covered()

    def _selected_covered(self) -> int:
        if not self.stages:
            return self.facts_total
        return self.stages[-1].remaining


def _stage_values(
    *,
    reachable: int,
    selected_covered: int,
    source_allowed: int | None,
    segmented: int | None,
    ranked: int | None,
    budgeted: int | None,
) -> list[tuple[str, int | None]]:
    # reachable — обязательная метрика достижимости кандидатов (как в score.py);
    # ranked, если задан, уточняет этап candidate после ранжирования.
    candidate = ranked if ranked is not None else reachable
    return [
        ("source_filter", source_allowed),
        ("segmenter", segmented),
        ("candidate", candidate),
        ("token_budget", budgeted),
        ("selector", selected_covered),
    ]


def build_case_report(
    *,
    case_id: str,
    facts_total: int,
    reachable: int,
    selected_covered: int,
    source_allowed: int | None = None,
    segmented: int | None = None,
    ranked: int | None = None,
    budgeted: int | None = None,
) -> CaseLossReport:
    """Построить отчёт по потерям фактов на этапах пайплайна."""
    if facts_total < 0:
        raise ValueError("facts_total must be non-negative")
    for name, value in (
        ("reachable", reachable),
        ("selected_covered", selected_covered),
        ("source_allowed", source_allowed),
        ("segmented", segmented),
        ("ranked", ranked),
        ("budgeted", budgeted),
    ):
        if value is not None and value < 0:
            raise ValueError(f"{name} must be non-negative")

    raw = _stage_values(
        reachable=reachable,
        selected_covered=selected_covered,
        source_allowed=source_allowed,
        segmented=segmented,
        ranked=ranked,
        budgeted=budgeted,
    )

    stages: list[StageLoss] = []
    prev_remaining = facts_total
    for stage, value in raw:
        if value is None:
            continue
        lost = prev_remaining - value
        if lost < 0:
            raise ValueError(
                f"stage {stage} remaining ({value}) exceeds previous remaining ({prev_remaining})"
            )
        stages.append(StageLoss(stage=stage, lost=lost, remaining=value))
        prev_remaining = value

    return CaseLossReport(case_id=case_id, facts_total=facts_total, stages=stages)


def render_markdown(reports: Sequence[CaseLossReport]) -> str:
    """Отрендерить отчёты в markdown-таблицу с итогом."""
    lines: list[str] = [
        "# Отчёт о потерях по этапам",
        "",
        "| case | stage | lost | remaining |",
        "| --- | --- | ---: | ---: |",
    ]

    stage_totals: dict[str, int] = dict.fromkeys(STAGES, 0)
    total_lost = 0
    for report in reports:
        for stage in report.stages:
            lines.append(
                f"| {report.case_id} | {stage.stage} | {stage.lost} | {stage.remaining} |"
            )
            if stage.stage in stage_totals:
                stage_totals[stage.stage] += stage.lost
            else:
                stage_totals[stage.stage] = stage.lost
        total_lost += report.lost_total()

    lines.append("")
    if stage_totals:
        max_stage = max(stage_totals, key=lambda name: stage_totals[name])
        max_lost = stage_totals[max_stage]
    else:
        max_stage = "n/a"
        max_lost = 0
    lines.append(
        f"Итого потеряно: {total_lost}. Больше всего потерь на этапе: {max_stage} ({max_lost})."
    )
    lines.append("")
    return "\n".join(lines)


def _load_reports(path: Path) -> list[CaseLossReport]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ValueError(f"file not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid json: {path}") from exc

    if not isinstance(raw, list):
        raise ValueError("input must be a JSON list")
    if not raw:
        raise ValueError("input list is empty")

    reports: list[CaseLossReport] = []
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            raise ValueError(f"item {index} must be an object")
        reports.append(_report_from_dict(item, index))
    return reports


def _report_from_dict(item: dict[str, Any], index: int) -> CaseLossReport:
    try:
        case_id = str(item["case_id"])
        facts_total = int(item["facts_total"])
        reachable = int(item["reachable"])
        selected_covered = int(item["selected_covered"])
    except KeyError as exc:
        raise ValueError(f"item {index} missing required field: {exc.args[0]}") from exc
    except (TypeError, ValueError) as exc:
        raise ValueError(f"item {index} has invalid field type") from exc

    def _opt_int(name: str) -> int | None:
        value = item.get(name)
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, (int, float, str)):
            raise ValueError(f"item {index} has invalid field type: {name}")
        try:
            return int(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"item {index} has invalid field type: {name}") from exc

    return build_case_report(
        case_id=case_id,
        facts_total=facts_total,
        reachable=reachable,
        selected_covered=selected_covered,
        source_allowed=_opt_int("source_allowed"),
        segmented=_opt_int("segmented"),
        ranked=_opt_int("ranked"),
        budgeted=_opt_int("budgeted"),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Построить markdown-отчёт о потерях фактов по этапам."
    )
    parser.add_argument("--input", required=True, type=Path, help="JSON со списком кейсов")
    parser.add_argument("--out", required=True, type=Path, help="Путь для markdown-отчёта")
    args = parser.parse_args(argv)

    try:
        reports = _load_reports(args.input)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    markdown = render_markdown(reports)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(markdown, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
