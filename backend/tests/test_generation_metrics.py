"""Тесты расчёта метрик генерации проекта (ТЗ раздел 11.2)."""

from __future__ import annotations

import pytest

from app.llm.generation_metrics import (
    DraftRun,
    GenerationMetrics,
    MetricValue,
    SectionOutcome,
    compute_metrics,
    format_metrics,
)


def _metric_map(metrics: GenerationMetrics) -> dict[str, MetricValue]:
    return {
        "preflight_ready_rate": metrics.preflight_ready_rate,
        "generation_start_rate": metrics.generation_start_rate,
        "section_completion_rate": metrics.section_completion_rate,
        "draft_completion_rate": metrics.draft_completion_rate,
        "truncation_rate": metrics.truncation_rate,
        "empty_output_rate": metrics.empty_output_rate,
        "citation_coverage": metrics.citation_coverage,
        "source_integrity_rate": metrics.source_integrity_rate,
        "claim_support_rate": metrics.claim_support_rate,
    }


class TestComputeMetricsEmpty:
    def test_empty_runs_all_none(self) -> None:
        metrics = compute_metrics([])

        for name, metric in _metric_map(metrics).items():
            assert metric.value is None, name
            assert metric.denominator == 0, name
            assert metric.numerator == 0, name
            assert metric.note == "нет данных", name

    def test_empty_runs_not_zero(self) -> None:
        metrics = compute_metrics([])

        assert metrics.preflight_ready_rate.value is None
        assert metrics.section_completion_rate.value is None


class TestPreflightAndStart:
    def test_preflight_ready_rate(self) -> None:
        runs = [
            DraftRun(case_id="c1", preflight_decision="READY", sections=[], document_completed=False),
            DraftRun(case_id="c2", preflight_decision="BLOCKED", sections=[], document_completed=False),
            DraftRun(
                case_id="c3",
                preflight_decision="READY_WITH_GAPS",
                sections=[],
                document_completed=False,
            ),
            DraftRun(case_id="c4", preflight_decision="READY", sections=[], document_completed=False),
        ]

        metric = compute_metrics(runs).preflight_ready_rate

        assert metric.value == pytest.approx(0.5)
        assert metric.numerator == 2
        assert metric.denominator == 4

    def test_ready_with_gaps_not_counted_as_ready(self) -> None:
        runs = [
            DraftRun(
                case_id="c1",
                preflight_decision="READY_WITH_GAPS",
                sections=[],
                document_completed=False,
            )
        ]

        metric = compute_metrics(runs).preflight_ready_rate

        assert metric.value == 0.0
        assert metric.numerator == 0
        assert metric.denominator == 1

    def test_generation_start_rate_no_generated_is_zero(self) -> None:
        runs = [
            DraftRun(
                case_id="c1",
                preflight_decision="READY",
                sections=[
                    SectionOutcome(section_key="facts", status="PREFLIGHT_BLOCKED"),
                    SectionOutcome(section_key="legal", status="EMPTY_OUTPUT"),
                ],
                document_completed=False,
            )
        ]

        metric = compute_metrics(runs).generation_start_rate

        assert metric.value == 0.0
        assert metric.numerator == 0
        assert metric.denominator == 1

    def test_generation_start_counts_truncated_as_started(self) -> None:
        runs = [
            DraftRun(
                case_id="c1",
                preflight_decision="READY",
                sections=[SectionOutcome(section_key="facts", status="OUTPUT_TRUNCATED")],
                document_completed=False,
            ),
            DraftRun(
                case_id="c2",
                preflight_decision="BLOCKED",
                sections=[SectionOutcome(section_key="facts", status="PREFLIGHT_BLOCKED")],
                document_completed=False,
            ),
        ]

        metric = compute_metrics(runs).generation_start_rate

        assert metric.value == pytest.approx(0.5)
        assert metric.numerator == 1
        assert metric.denominator == 2


class TestSectionAndDocumentRates:
    def test_section_completion_excludes_preflight_blocked(self) -> None:
        runs = [
            DraftRun(
                case_id="c1",
                preflight_decision="READY_WITH_GAPS",
                sections=[
                    SectionOutcome(section_key="intro", status="GENERATED"),
                    SectionOutcome(section_key="facts", status="PREFLIGHT_BLOCKED"),
                    SectionOutcome(section_key="legal", status="OUTPUT_TRUNCATED"),
                    SectionOutcome(section_key="operative", status="PREFLIGHT_BLOCKED"),
                ],
                document_completed=False,
            )
        ]

        metric = compute_metrics(runs).section_completion_rate

        assert metric.value == pytest.approx(0.5)
        assert metric.numerator == 1
        assert metric.denominator == 2

    def test_draft_completion_rate(self) -> None:
        runs = [
            DraftRun(case_id="c1", preflight_decision="READY", sections=[], document_completed=True),
            DraftRun(case_id="c2", preflight_decision="READY", sections=[], document_completed=False),
            DraftRun(case_id="c3", preflight_decision="READY", sections=[], document_completed=True),
        ]

        metric = compute_metrics(runs).draft_completion_rate

        assert metric.value == pytest.approx(2 / 3)
        assert metric.numerator == 2
        assert metric.denominator == 3


class TestGenerationOutcomes:
    def test_truncation_and_empty_use_attempted_denominator(self) -> None:
        runs = [
            DraftRun(
                case_id="c1",
                preflight_decision="READY",
                sections=[
                    SectionOutcome(section_key="intro", status="GENERATED"),
                    SectionOutcome(section_key="facts", status="OUTPUT_TRUNCATED"),
                    SectionOutcome(section_key="legal", status="EMPTY_OUTPUT"),
                    SectionOutcome(section_key="evidence", status="GENERATION_ERROR"),
                    SectionOutcome(section_key="operative", status="PREFLIGHT_BLOCKED"),
                    SectionOutcome(section_key="extra", status="READY"),
                ],
                document_completed=False,
            )
        ]

        metrics = compute_metrics(runs)

        assert metrics.truncation_rate.value == pytest.approx(0.25)
        assert metrics.truncation_rate.numerator == 1
        assert metrics.truncation_rate.denominator == 4
        assert metrics.empty_output_rate.value == pytest.approx(0.25)
        assert metrics.empty_output_rate.numerator == 1
        assert metrics.empty_output_rate.denominator == 4

    def test_citation_coverage_uses_generated_only(self) -> None:
        runs = [
            DraftRun(
                case_id="c1",
                preflight_decision="READY",
                sections=[
                    SectionOutcome(section_key="a", status="GENERATED", has_citations=True),
                    SectionOutcome(section_key="b", status="GENERATED", has_citations=False),
                    SectionOutcome(section_key="c", status="OUTPUT_TRUNCATED", has_citations=True),
                    SectionOutcome(section_key="d", status="EMPTY_OUTPUT", has_citations=True),
                ],
                document_completed=False,
            )
        ]

        metric = compute_metrics(runs).citation_coverage

        assert metric.value == pytest.approx(0.5)
        assert metric.numerator == 1
        assert metric.denominator == 2


class TestTrustRates:
    def test_source_integrity_rate(self) -> None:
        runs = [
            DraftRun(
                case_id="c1",
                preflight_decision="READY",
                sections=[],
                document_completed=True,
                source_integrity_checked=10,
                source_integrity_valid=8,
            ),
            DraftRun(
                case_id="c2",
                preflight_decision="READY",
                sections=[],
                document_completed=True,
                source_integrity_checked=5,
                source_integrity_valid=5,
            ),
        ]

        metric = compute_metrics(runs).source_integrity_rate

        assert metric.value == pytest.approx(13 / 15)
        assert metric.numerator == 13
        assert metric.denominator == 15

    def test_claim_support_rate(self) -> None:
        runs = [
            DraftRun(
                case_id="c1",
                preflight_decision="READY",
                sections=[],
                document_completed=True,
                claims_checked=4,
                claims_supported=3,
            ),
            DraftRun(
                case_id="c2",
                preflight_decision="READY",
                sections=[],
                document_completed=False,
                claims_checked=2,
                claims_supported=1,
            ),
        ]

        metric = compute_metrics(runs).claim_support_rate

        assert metric.value == pytest.approx(4 / 6)
        assert metric.numerator == 4
        assert metric.denominator == 6

    def test_zero_denominators_return_none_not_zero(self) -> None:
        runs = [
            DraftRun(
                case_id="c1",
                preflight_decision="BLOCKED",
                sections=[SectionOutcome(section_key="facts", status="PREFLIGHT_BLOCKED")],
                document_completed=False,
                source_integrity_checked=0,
                source_integrity_valid=0,
                claims_checked=0,
                claims_supported=0,
            )
        ]

        metrics = compute_metrics(runs)

        assert metrics.truncation_rate.value is None
        assert metrics.truncation_rate.note == "нет данных"
        assert metrics.empty_output_rate.value is None
        assert metrics.citation_coverage.value is None
        assert metrics.source_integrity_rate.value is None
        assert metrics.claim_support_rate.value is None
        # При этом есть прогоны/секции, поэтому эти метрики определены.
        assert metrics.preflight_ready_rate.value == 0.0
        assert metrics.section_completion_rate.value is None


class TestFormatAndSerialization:
    def test_format_metrics_contains_na_and_fractions(self) -> None:
        metrics = compute_metrics([])

        table = format_metrics(metrics)

        assert "| Метрика | Значение | n/d | Примечание |" in table
        assert "| Preflight ready rate | n/a | 0/0 | нет данных |" in table
        assert "Source integrity rate" in table
        assert table.count("n/a") == 9

    def test_format_metrics_formats_percentage(self) -> None:
        metrics = compute_metrics(
            [
                DraftRun(
                    case_id="c1",
                    preflight_decision="READY",
                    sections=[SectionOutcome(section_key="facts", status="GENERATED", has_citations=True)],
                    document_completed=True,
                    source_integrity_checked=2,
                    source_integrity_valid=1,
                    claims_checked=4,
                    claims_supported=3,
                )
            ]
        )

        table = format_metrics(metrics)

        assert "| Preflight ready rate | 100.00% | 1/1 | - |" in table
        assert "| Source integrity rate | 50.00% | 1/2 | - |" in table
        assert "| Claim support rate | 75.00% | 3/4 | - |" in table

    def test_models_are_serializable(self) -> None:
        run = DraftRun(
            case_id="c1",
            preflight_decision="READY",
            sections=[SectionOutcome(section_key="facts", status="GENERATED", chars=120, has_citations=True)],
            document_completed=True,
            source_integrity_checked=1,
            source_integrity_valid=1,
            claims_checked=2,
            claims_supported=2,
        )
        metrics = compute_metrics([run])

        # Dataclasses должны быть пригодны для безопасной сериализации через asdict/ручное извлечение.
        from dataclasses import asdict

        payload = asdict(metrics)
        assert payload["preflight_ready_rate"]["value"] == 1.0
        assert payload["citation_coverage"]["numerator"] == 1
        assert run.sections[0].section_key == "facts"


class TestMixedRun:
    def test_mixed_realistic_run(self) -> None:
        runs = [
            DraftRun(
                case_id="case-ready",
                preflight_decision="READY",
                sections=[
                    SectionOutcome("intro", "GENERATED", chars=500, has_citations=True),
                    SectionOutcome("facts", "GENERATED", chars=900, has_citations=False),
                    SectionOutcome("legal", "OUTPUT_TRUNCATED", chars=420, has_citations=False),
                    SectionOutcome("evidence", "EMPTY_OUTPUT", chars=0, has_citations=False),
                ],
                document_completed=False,
                source_integrity_checked=4,
                source_integrity_valid=3,
                claims_checked=5,
                claims_supported=4,
            ),
            DraftRun(
                case_id="case-gaps",
                preflight_decision="READY_WITH_GAPS",
                sections=[
                    SectionOutcome("intro", "GENERATED", chars=300, has_citations=True),
                    SectionOutcome("facts", "PREFLIGHT_BLOCKED", chars=0, has_citations=False),
                    SectionOutcome("operative", "GENERATION_ERROR", chars=0, has_citations=False),
                ],
                document_completed=False,
                source_integrity_checked=2,
                source_integrity_valid=2,
                claims_checked=1,
                claims_supported=1,
            ),
            DraftRun(
                case_id="case-blocked",
                preflight_decision="BLOCKED",
                sections=[
                    SectionOutcome("intro", "PREFLIGHT_BLOCKED", chars=0, has_citations=False),
                    SectionOutcome("facts", "PREFLIGHT_BLOCKED", chars=0, has_citations=False),
                ],
                document_completed=False,
                source_integrity_checked=0,
                source_integrity_valid=0,
                claims_checked=0,
                claims_supported=0,
            ),
        ]

        metrics = compute_metrics(runs)

        assert metrics.preflight_ready_rate == MetricValue(1 / 3, 1, 3, "")
        assert metrics.generation_start_rate == MetricValue(2 / 3, 2, 3, "")
        # GENERATED = intro,facts(case-ready), intro(case-gaps) = 3; non-blocked = 7 total - 3 blocked = 4? Wait compute.
        # Sections total 9: case-ready 4 (none blocked) + case-gaps 3 (1 blocked) + case-blocked 2 (2 blocked) = 9.
        # Non-blocked = 4 + 2 + 0 = 6. Generated = intro,facts(case-ready), intro(case-gaps) = 3.
        assert metrics.section_completion_rate == MetricValue(3 / 6, 3, 6, "")
        assert metrics.draft_completion_rate == MetricValue(0.0, 0, 3, "")
        # Attempted = GENERATED/OUTPUT_TRUNCATED/EMPTY_OUTPUT/GENERATION_ERROR: case-ready 4, case-gaps 2 (GENERATED + GENERATION_ERROR), case-blocked 0 => 6.
        assert metrics.truncation_rate == MetricValue(1 / 6, 1, 6, "")
        assert metrics.empty_output_rate == MetricValue(1 / 6, 1, 6, "")
        # Citation coverage: generated sections are 3, cited ones are intro(case-ready) and intro(case-gaps)=2.
        assert metrics.citation_coverage == MetricValue(2 / 3, 2, 3, "")
        assert metrics.source_integrity_rate == MetricValue(5 / 6, 5, 6, "")
        assert metrics.claim_support_rate == MetricValue(5 / 6, 5, 6, "")
