"""Тесты отчёта о потерях фактов по этапам пайплайна."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.relevance.loss_report import (
    STAGES,
    build_case_report,
    main,
    render_markdown,
)


class TestBuildCaseReport:
    def test_all_stages_set_sum_matches_total(self) -> None:
        report = build_case_report(
            case_id="case-1",
            facts_total=100,
            reachable=70,
            selected_covered=40,
            source_allowed=95,
            segmented=90,
            ranked=80,
            budgeted=60,
        )

        assert sum(stage.lost for stage in report.stages) + 40 == 100
        assert report.lost_total() == 60

    def test_source_filter_loss_is_correct(self) -> None:
        report = build_case_report(
            case_id="case-2",
            facts_total=50,
            reachable=40,
            selected_covered=30,
            source_allowed=45,
            segmented=42,
            ranked=40,
            budgeted=35,
        )

        source = next(stage for stage in report.stages if stage.stage == "source_filter")
        assert source.lost == 5
        assert source.remaining == 45

    def test_none_stage_is_skipped(self) -> None:
        report = build_case_report(
            case_id="case-3",
            facts_total=20,
            reachable=15,
            selected_covered=10,
            source_allowed=None,
            segmented=None,
            ranked=15,
            budgeted=None,
        )

        stage_names = [stage.stage for stage in report.stages]
        assert "source_filter" not in stage_names
        assert "segmenter" not in stage_names
        assert "token_budget" not in stage_names
        assert "candidate" in stage_names
        assert "selector" in stage_names

    def test_lost_total_with_partial_data(self) -> None:
        report = build_case_report(
            case_id="case-4",
            facts_total=30,
            reachable=20,
            selected_covered=12,
            source_allowed=None,
            segmented=None,
            ranked=None,
            budgeted=None,
        )

        assert report.lost_total() == 30 - 12

    def test_stage_order_is_fixed(self) -> None:
        report = build_case_report(
            case_id="case-5",
            facts_total=10,
            reachable=8,
            selected_covered=5,
            source_allowed=9,
            segmented=9,
            ranked=8,
            budgeted=7,
        )

        assert [stage.stage for stage in report.stages] == list(STAGES)


class TestRenderMarkdown:
    def test_contains_case_id_and_stage_names(self) -> None:
        report = build_case_report(
            case_id="case-md",
            facts_total=10,
            reachable=8,
            selected_covered=5,
            source_allowed=9,
            segmented=9,
            ranked=8,
            budgeted=7,
        )

        md = render_markdown([report])

        assert "case-md" in md
        for stage in STAGES:
            assert stage in md

    def test_marks_stage_with_max_loss(self) -> None:
        report = build_case_report(
            case_id="case-max",
            facts_total=100,
            reachable=70,
            selected_covered=65,
            source_allowed=70,  # source_filter lost 30
            segmented=70,
            ranked=70,
            budgeted=70,
        )

        md = render_markdown([report])

        assert "source_filter" in md
        assert "Больше всего потерь на этапе: source_filter" in md


class TestMain:
    def test_writes_file_and_returns_zero(self, tmp_path: Path) -> None:
        input_path = tmp_path / "input.json"
        out_path = tmp_path / "out.md"
        payload = [
            {
                "case_id": "case-main",
                "facts_total": 10,
                "reachable": 8,
                "selected_covered": 6,
                "source_allowed": 9,
                "segmented": 9,
                "ranked": 8,
                "budgeted": 7,
            }
        ]
        input_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

        code = main(["--input", str(input_path), "--out", str(out_path)])

        assert code == 0
        assert out_path.exists()
        content = out_path.read_text(encoding="utf-8")
        assert "case-main" in content

    def test_empty_list_returns_two(self, tmp_path: Path) -> None:
        input_path = tmp_path / "input.json"
        out_path = tmp_path / "out.md"
        input_path.write_text("[]", encoding="utf-8")

        code = main(["--input", str(input_path), "--out", str(out_path)])

        assert code == 2

    def test_missing_file_returns_two_without_traceback(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        missing = tmp_path / "missing.json"
        out_path = tmp_path / "out.md"

        code = main(["--input", str(missing), "--out", str(out_path)])

        assert code == 2
        captured = capsys.readouterr()
        assert "Traceback" not in captured.err
        assert "Traceback" not in captured.out
