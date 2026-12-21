"""Тесты бюджетов вывода (output budgets) по типам задач (ТЗ §6.4)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.llm.output_budget import (
    DEFAULT_OUTPUT_BUDGETS,
    OutputBudget,
    OutputTask,
    budget_for,
    describe_budgets,
    is_output_truncated,
    resolve_max_tokens,
)


class TestOutputTaskDefaults:
    def test_all_tasks_have_positive_budget(self) -> None:
        for task in OutputTask:
            budget = DEFAULT_OUTPUT_BUDGETS[task]
            assert budget.max_tokens > 0
            assert budget.task is task
            assert budget.rationale.strip()

    def test_defaults_cover_exactly_all_tasks(self) -> None:
        assert set(DEFAULT_OUTPUT_BUDGETS.keys()) == set(OutputTask)

    def test_expected_default_values(self) -> None:
        assert DEFAULT_OUTPUT_BUDGETS[OutputTask.FACT_EXTRACTION].max_tokens == 600
        assert DEFAULT_OUTPUT_BUDGETS[OutputTask.LEGAL_QA].max_tokens == 500
        assert DEFAULT_OUTPUT_BUDGETS[OutputTask.DRAFT_OPERATIVE].max_tokens == 700
        assert DEFAULT_OUTPUT_BUDGETS[OutputTask.DRAFT_SECTION].max_tokens == 900
        assert DEFAULT_OUTPUT_BUDGETS[OutputTask.DRAFT_FULL].max_tokens == 2400


class TestBudgetFor:
    def test_returns_default_when_no_overrides(self) -> None:
        budget = budget_for(OutputTask.LEGAL_QA)
        assert budget == DEFAULT_OUTPUT_BUDGETS[OutputTask.LEGAL_QA]

    def test_returns_default_when_task_not_in_overrides(self) -> None:
        budget = budget_for(
            OutputTask.LEGAL_QA,
            overrides={OutputTask.FACT_EXTRACTION: 999},
        )
        assert budget.max_tokens == 500

    def test_applies_positive_override(self) -> None:
        budget = budget_for(OutputTask.DRAFT_SECTION, overrides={OutputTask.DRAFT_SECTION: 1200})
        assert budget.max_tokens == 1200
        assert budget.task is OutputTask.DRAFT_SECTION
        # исходный дефолт не мутировал
        assert DEFAULT_OUTPUT_BUDGETS[OutputTask.DRAFT_SECTION].max_tokens == 900

    @pytest.mark.parametrize("bad_value", [0, -1, -100])
    def test_override_non_positive_raises(self, bad_value: int) -> None:
        with pytest.raises(ValueError, match="должен быть > 0"):
            budget_for(OutputTask.FACT_EXTRACTION, overrides={OutputTask.FACT_EXTRACTION: bad_value})


class TestResolveMaxTokens:
    def test_without_request_returns_task_budget(self) -> None:
        assert resolve_max_tokens(OutputTask.DRAFT_FULL) == 2400

    def test_none_request_returns_task_budget(self) -> None:
        assert resolve_max_tokens(OutputTask.DRAFT_FULL, request_max_tokens=None) == 2400

    def test_smaller_request_is_used(self) -> None:
        assert resolve_max_tokens(OutputTask.DRAFT_FULL, request_max_tokens=1000) == 1000

    def test_larger_request_is_capped_to_budget(self) -> None:
        assert resolve_max_tokens(OutputTask.LEGAL_QA, request_max_tokens=5000) == 500

    def test_equal_request_returns_budget(self) -> None:
        assert resolve_max_tokens(OutputTask.DRAFT_SECTION, request_max_tokens=900) == 900

    def test_zero_request_falls_back_to_budget(self) -> None:
        # 0 не считается заданным положительным лимитом
        assert resolve_max_tokens(OutputTask.DRAFT_SECTION, request_max_tokens=0) == 900

    def test_negative_request_falls_back_to_budget(self) -> None:
        assert resolve_max_tokens(OutputTask.DRAFT_SECTION, request_max_tokens=-5) == 900

    def test_override_affects_resolution(self) -> None:
        overrides = {OutputTask.DRAFT_OPERATIVE: 300}
        assert resolve_max_tokens(OutputTask.DRAFT_OPERATIVE, overrides=overrides) == 300
        # запрос больше override — обрезаем до override (бюджета задачи)
        assert (
            resolve_max_tokens(OutputTask.DRAFT_OPERATIVE, request_max_tokens=500, overrides=overrides)
            == 300
        )
        # запрос меньше override — берём запрос
        assert (
            resolve_max_tokens(OutputTask.DRAFT_OPERATIVE, request_max_tokens=200, overrides=overrides)
            == 200
        )


class TestIsOutputTruncated:
    @pytest.mark.parametrize("reason", ["length", "max_tokens", "max_output_tokens"])
    def test_truncation_reasons(self, reason: str) -> None:
        assert is_output_truncated(reason) is True

    def test_case_insensitive(self) -> None:
        assert is_output_truncated("LENGTH") is True
        assert is_output_truncated("Max_Tokens") is True
        assert is_output_truncated("MAX_OUTPUT_TOKENS") is True

    def test_none_is_false(self) -> None:
        assert is_output_truncated(None) is False

    def test_other_reasons_are_false(self) -> None:
        assert is_output_truncated("stop") is False
        assert is_output_truncated("eos") is False
        assert is_output_truncated("") is False
        assert is_output_truncated("error") is False

    def test_whitespace_is_handled(self) -> None:
        assert is_output_truncated("  length  ") is True


class TestOutputBudgetModel:
    def test_rejects_zero_max_tokens(self) -> None:
        with pytest.raises(ValidationError):
            OutputBudget(task=OutputTask.LEGAL_QA, max_tokens=0, rationale="x")

    def test_rejects_negative_max_tokens(self) -> None:
        with pytest.raises(ValidationError):
            OutputBudget(task=OutputTask.LEGAL_QA, max_tokens=-10, rationale="x")

    def test_frozen(self) -> None:
        budget = OutputBudget(task=OutputTask.LEGAL_QA, max_tokens=100, rationale="x")
        with pytest.raises(ValidationError):
            budget.max_tokens = 200  # type: ignore[misc]

    def test_serialization(self) -> None:
        budget = DEFAULT_OUTPUT_BUDGETS[OutputTask.FACT_EXTRACTION]
        data = budget.model_dump()
        assert data["task"] == "fact_extraction"
        assert data["max_tokens"] == 600
        assert isinstance(data["rationale"], str)

        restored = OutputBudget.model_validate(data)
        assert restored == budget

    def test_json_roundtrip(self) -> None:
        budget = DEFAULT_OUTPUT_BUDGETS[OutputTask.DRAFT_FULL]
        payload = budget.model_dump_json()
        restored = OutputBudget.model_validate_json(payload)
        assert restored == budget


class TestDescribeBudgets:
    def test_contains_all_tasks(self) -> None:
        table = describe_budgets()
        for task in OutputTask:
            assert task.value in table

    def test_contains_all_values(self) -> None:
        table = describe_budgets()
        for budget in DEFAULT_OUTPUT_BUDGETS.values():
            assert str(budget.max_tokens) in table

    def test_markdown_table_shape(self) -> None:
        table = describe_budgets()
        lines = table.strip().splitlines()
        assert lines[0].startswith("| Задача")
        assert lines[1].startswith("|---")
        # header + separator + 5 tasks
        assert len(lines) == 2 + len(OutputTask)
