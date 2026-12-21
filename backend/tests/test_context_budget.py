from __future__ import annotations

import pytest

from app.llm.context_budget import (
    ContextBudget,
    ContextFragment,
    ContextSelection,
    build_budget,
    estimate_tokens,
    select_fragments,
)


def _fragment(
    fragment_id: str,
    text: str = "текст",
    *,
    source: str = "test",
    required: bool = False,
    priority: int = 0,
) -> ContextFragment:
    return ContextFragment(
        fragment_id=fragment_id,
        text=text,
        source=source,
        required=required,
        priority=priority,
    )


class TestContextBudget:
    def test_available_input_tokens_calculated(self) -> None:
        budget = ContextBudget(context_window=8192, reserved_output_tokens=1024, safety_margin=256)

        assert budget.available_input_tokens == 6912

    def test_available_input_tokens_zero_is_allowed(self) -> None:
        budget = ContextBudget(context_window=100, reserved_output_tokens=60, safety_margin=40)

        assert budget.available_input_tokens == 0

    def test_negative_available_raises_value_error(self) -> None:
        with pytest.raises(ValueError, match="отрицательный"):
            ContextBudget(context_window=100, reserved_output_tokens=80, safety_margin=30)

    @pytest.mark.parametrize(
        ("kwargs", "field_name"),
        [
            ({"context_window": 0, "reserved_output_tokens": 1, "safety_margin": 1}, "context_window"),
            ({"context_window": -1, "reserved_output_tokens": 1, "safety_margin": 1}, "context_window"),
            ({"context_window": 10, "reserved_output_tokens": 0, "safety_margin": 1}, "reserved_output_tokens"),
            ({"context_window": 10, "reserved_output_tokens": 1, "safety_margin": 0}, "safety_margin"),
        ],
    )
    def test_non_positive_fields_rejected(self, kwargs: dict[str, int], field_name: str) -> None:
        with pytest.raises(Exception) as exc_info:
            ContextBudget(**kwargs)

        assert field_name in str(exc_info.value)


class TestBuildBudget:
    def test_build_budget_wrapper(self) -> None:
        budget = build_budget(context_window=4096, reserved_output=512, safety_margin=128)

        assert isinstance(budget, ContextBudget)
        assert budget.context_window == 4096
        assert budget.reserved_output_tokens == 512
        assert budget.safety_margin == 128
        assert budget.available_input_tokens == 3456

    def test_build_budget_default_safety_margin(self) -> None:
        budget = build_budget(context_window=2048, reserved_output=256)

        assert budget.safety_margin == 512
        assert budget.available_input_tokens == 1280


class TestEstimateTokens:
    def test_estimate_tokens_grows_with_length(self) -> None:
        short = estimate_tokens("Привет")
        longer = estimate_tokens("Привет, это более длинный русский текст для оценки токенов.")

        assert short > 0
        assert longer > short

    def test_estimate_tokens_cyrillic_is_positive(self) -> None:
        assert estimate_tokens("Исковое заявление о взыскании задолженности") > 0

    def test_estimate_tokens_uses_tokenizer_when_provided(self) -> None:
        calls: list[str] = []

        def fake_tokenizer(text: str) -> int:
            calls.append(text)
            return 42

        result = estimate_tokens("любой текст", tokenizer=fake_tokenizer)

        assert result == 42
        assert calls == ["любой текст"]

    def test_estimate_tokens_without_tokenizer_is_conservative_formula(self) -> None:
        text = "абвгде"  # 6 символов

        assert estimate_tokens(text) == 2  # ceil(6/3)

    def test_estimate_tokens_empty_string_returns_one(self) -> None:
        # По формуле max(1, ceil(len(text)/3)) пустая строка даёт 1.
        assert estimate_tokens("") == 1


class TestSelectFragments:
    def test_all_fragments_fit_complete_true(self) -> None:
        budget = build_budget(context_window=1000, reserved_output=100, safety_margin=100)
        fragments = [
            _fragment("a", "короткий текст", priority=1),
            _fragment("b", "ещё текст", priority=2),
        ]

        result = select_fragments(fragments, budget)

        assert isinstance(result, ContextSelection)
        assert result.complete is True
        assert result.truncated is False
        assert result.excluded == []
        assert set(result.included) == {"a", "b"}
        assert result.used_tokens > 0
        assert result.used_tokens <= result.available_tokens

    def test_higher_priority_included_when_budget_tight(self) -> None:
        budget = build_budget(context_window=120, reserved_output=10, safety_margin=10)
        low = _fragment("low", "x" * 90, priority=1)      # 30 токенов
        high = _fragment("high", "y" * 90, priority=10)   # 30 токенов
        # available = 100, оба по 30 помещаются? 60 <= 100 да. Нужно сделать тесно.
        budget = build_budget(context_window=50, reserved_output=10, safety_margin=10)
        # available = 30, ровно один фрагмент
        result = select_fragments([low, high], budget)

        assert result.included == ["high"]
        assert len(result.excluded) == 1
        assert result.excluded[0]["fragment_id"] == "low"

    def test_required_included_even_with_low_priority(self) -> None:
        budget = build_budget(context_window=50, reserved_output=10, safety_margin=10)
        # available = 30
        optional_high = _fragment("optional", "z" * 90, priority=100)
        required_low = _fragment("required", "r" * 90, priority=-10, required=True)

        result = select_fragments([optional_high, required_low], budget)

        assert "required" in result.included
        assert "optional" not in result.included
        assert result.excluded[0]["fragment_id"] == "optional"

    def test_required_not_fitting_raises_value_error(self) -> None:
        budget = build_budget(context_window=40, reserved_output=10, safety_margin=10)
        # available = 20
        required = _fragment("req", "очень длинный обязательный текст" * 10, required=True)

        with pytest.raises(ValueError, match="Обязательные фрагменты не помещаются"):
            select_fragments([required], budget)

    def test_excluded_contains_reason_and_tokens(self) -> None:
        budget = build_budget(context_window=50, reserved_output=10, safety_margin=10)
        # available = 30
        keep = _fragment("keep", "a" * 30, priority=5)   # 10 токенов
        drop = _fragment("drop", "b" * 90, priority=1)   # 30 токенов, не влезет после keep? 10+30>30

        result = select_fragments([keep, drop], budget)

        assert result.included == ["keep"]
        assert result.truncated is True
        assert result.complete is False
        assert result.excluded == [
            {
                "fragment_id": "drop",
                "reason": "не хватает бюджета",
                "tokens": 30,
            }
        ]

    def test_truncated_true_when_exclusion_happens(self) -> None:
        budget = build_budget(context_window=40, reserved_output=10, safety_margin=10)
        # available = 20
        fragments = [_fragment("a", "a" * 30), _fragment("b", "b" * 30)]  # по 10 токенов, оба помещаются
        ok = select_fragments(fragments, budget)
        assert ok.truncated is False

        tight_budget = build_budget(context_window=35, reserved_output=10, safety_margin=10)
        # available = 15, только один
        truncated = select_fragments(fragments, tight_budget)
        assert truncated.truncated is True
        assert truncated.complete is False
        assert len(truncated.excluded) == 1

    def test_tokenizer_is_used_for_counting(self) -> None:
        budget = build_budget(context_window=100, reserved_output=10, safety_margin=10)
        # available = 80
        fragments = [
            _fragment("a", "первый", priority=2),
            _fragment("b", "второй", priority=1),
        ]

        def tokenizer(text: str) -> int:
            return {"первый": 50, "второй": 50}.get(text, 1)

        result = select_fragments(fragments, budget, tokenizer=tokenizer)

        # Первый (priority 2) занимает 50, второй тоже 50 — итого 100 > 80, второй не влезет.
        assert result.included == ["a"]
        assert result.excluded[0]["fragment_id"] == "b"
        assert result.excluded[0]["tokens"] == 50
        assert result.used_tokens == 50

    def test_stable_order_for_equal_priority(self) -> None:
        budget = build_budget(context_window=70, reserved_output=10, safety_margin=10)
        # available = 50, по 10 токенов каждый => все 5 помещаются
        fragments = [_fragment(f"f{i}", "x" * 30, priority=1) for i in range(5)]

        result = select_fragments(fragments, budget)

        # При равном priority сохраняется исходный порядок отбора.
        assert result.included == ["f0", "f1", "f2", "f3", "f4"]

    def test_required_fragments_keep_original_order(self) -> None:
        budget = build_budget(context_window=100, reserved_output=10, safety_margin=10)
        fragments = [
            _fragment("r1", "a" * 30, required=True, priority=1),
            _fragment("opt", "b" * 30, required=False, priority=100),
            _fragment("r2", "c" * 30, required=True, priority=1),
        ]

        result = select_fragments(fragments, budget)

        # Обязательные идут первыми в исходном порядке, затем влезшие необязательные.
        assert result.included == ["r1", "r2", "opt"]

    def test_large_high_priority_excluded_but_smaller_lower_priority_fits(self) -> None:
        budget = build_budget(context_window=50, reserved_output=10, safety_margin=10)
        # available = 30
        big_high = _fragment("big", "x" * 120, priority=10)  # 40 токенов
        small_low = _fragment("small", "y" * 30, priority=1)  # 10 токенов

        result = select_fragments([big_high, small_low], budget)

        assert result.included == ["small"]
        assert result.excluded[0]["fragment_id"] == "big"
        assert result.excluded[0]["reason"] == "не хватает бюджета"
