"""Тесты трехуровневой метрики релевантности: нарезка, выбор, end-to-end."""

from __future__ import annotations

from scripts.relevance.score import (
    ReferenceCase,
    grade,
    summarize,
)

FACT_A = "перечисление 150000 рублей"
FACT_B = "заключение договора аренды"
FACT_C = "возврат суммы 50000 рублей"
FACT_D = "акт приема передачи"

QUOTE_A = "Истец перечислил 150000 рублей на счёт ответчика."
QUOTE_B = "Между сторонами заключён договор аренды помещения."
QUOTE_C = "Ответчик должен произвести возврат суммы 50000 рублей."
QUOTE_D = "Стороны подписали акт приема передачи имущества."
QUOTE_NOISE = "Погода в день судебного заседания была солнечной."

NORM_GK = "ст. 15 ГК РФ"
QUOTE_NORM_GK = "Согласно ст. 15 ГК РФ убытки подлежат возмещению."


def _case(
    *,
    facts: tuple[str, ...] = (FACT_A, FACT_B),
    norms: tuple[str, ...] = (),
) -> ReferenceCase:
    return ReferenceCase(
        case_id="stages-1",
        text="Синтетический текст дела.",
        key_facts=facts,
        norms=norms,
    )


class TestStageMetrics:
    def test_candidate_recall_one_when_pool_has_all_facts(self) -> None:
        case = _case(facts=(FACT_A, FACT_B))
        pool = (QUOTE_A, QUOTE_B)
        metrics = grade(case, [QUOTE_A], pool=pool)
        assert metrics.candidate_recall == 1.0

    def test_candidate_recall_half_when_pool_has_half_facts(self) -> None:
        case = _case(facts=(FACT_A, FACT_B))
        pool = (QUOTE_A, QUOTE_NOISE)
        metrics = grade(case, [QUOTE_A], pool=pool)
        assert metrics.candidate_recall == 0.5

    def test_selector_recall_one_when_selected_covers_all_reachable(self) -> None:
        case = _case(facts=(FACT_A, FACT_B))
        pool = (QUOTE_A, QUOTE_B)
        metrics = grade(case, [QUOTE_A, QUOTE_B], pool=pool)
        assert metrics.selector_recall == 1.0

    def test_selector_recall_half_when_selected_covers_half_reachable(self) -> None:
        case = _case(facts=(FACT_A, FACT_B))
        pool = (QUOTE_A, QUOTE_B)
        metrics = grade(case, [QUOTE_A], pool=pool)
        assert metrics.selector_recall == 0.5

    def test_end_to_end_recall_zero_on_empty_selected(self) -> None:
        case = _case(facts=(FACT_A, FACT_B, FACT_C, FACT_D))
        pool = (QUOTE_A, QUOTE_B, QUOTE_C, QUOTE_D)
        metrics = grade(case, [], pool=pool)
        assert metrics.end_to_end_recall == 0.0

    def test_facts_total_equals_number_of_key_facts(self) -> None:
        case = _case(facts=(FACT_A, FACT_B, FACT_C))
        metrics = grade(case, [QUOTE_A], pool=(QUOTE_A, QUOTE_B, QUOTE_C))
        assert metrics.facts_total == 3

    def test_norm_without_article_not_in_norms_total(self) -> None:
        case = _case(norms=(NORM_GK, "обычай делового оборота"))
        metrics = grade(case, [QUOTE_NORM_GK], pool=(QUOTE_NORM_GK,))
        assert metrics.norms_total == 1
        assert metrics.norm_total == 1

    def test_norm_in_pool_but_not_selected(self) -> None:
        case = _case(facts=(FACT_A,), norms=(NORM_GK,))
        pool = (QUOTE_A, QUOTE_NORM_GK)
        metrics = grade(case, [QUOTE_A], pool=pool)
        assert metrics.norm_candidate_recall == 1.0
        assert metrics.norm_selector_recall == 0.0
        assert metrics.norm_end_to_end_recall == 0.0

    def test_summarize_aggregates_new_fields_and_keeps_old_keys(self) -> None:
        case1 = _case(facts=(FACT_A, FACT_B), norms=(NORM_GK,))
        case2 = _case(facts=(FACT_A, FACT_B), norms=(NORM_GK,))
        metrics1 = grade(case1, [QUOTE_A, QUOTE_NORM_GK], pool=(QUOTE_A, QUOTE_B, QUOTE_NORM_GK))
        metrics2 = grade(case2, [QUOTE_A], pool=(QUOTE_A, QUOTE_B, QUOTE_NORM_GK))
        summary = summarize([metrics1, metrics2]).as_dict()

        assert summary["cases"] == 2
        assert "recall" in summary
        assert "norm_recall" in summary
        assert "precision" in summary
        assert "facts_covered" in summary
        assert "facts_reachable" in summary

        assert summary["candidate_recall"] == 1.0
        assert summary["selector_recall"] == 0.5
        assert summary["end_to_end_recall"] == 0.5
        assert summary["norm_candidate_recall"] == 1.0
        assert summary["norm_selector_recall"] == 0.5
        assert summary["norm_end_to_end_recall"] == 0.5
        assert summary["norms_total"] == 1.0

    def test_recall_unchanged_on_old_scenario(self) -> None:
        case = ReferenceCase(
            case_id="synthetic-1",
            text="Суд установил факт.",
            key_facts=(FACT_A, FACT_B),
            norms=("ст. 15 ГК РФ",),
        )
        pool = (QUOTE_A, QUOTE_NOISE)
        metrics = grade(case, [QUOTE_A], pool=pool)
        assert metrics.facts_total == 2
        assert metrics.facts_reachable == 1
        assert metrics.facts_covered == 1
        assert metrics.recall == 1.0
