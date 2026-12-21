"""Ограничение расхода облачного API в рублях."""

from __future__ import annotations

import pytest

from app.llm.base import LLMError
from app.llm.openai_provider import OpenAIProvider


def _provider(budget: float) -> OpenAIProvider:
    return OpenAIProvider(
        base_url="https://api.deepseek.com",
        api_key="test",  # noqa: S106
        model="deepseek-chat",
        model_auto=False,
        budget_rub=budget,
        price_in=1_000_000.0,
        price_out=1_000_000.0,
    )


class TestBudget:
    def test_default_unlimited(self) -> None:
        provider = _provider(0.0)
        assert provider.budget_rub == 0.0
        provider._check_budget(100.0)

    def test_limit_rejects_next_call(self) -> None:
        provider = _provider(0.01)
        with pytest.raises(LLMError, match="лимит облачного бюджета"):
            provider._check_budget(0.02)

    def test_spent_accumulates(self) -> None:
        provider = _provider(0.05)
        provider._spent_rub = 0.04
        assert provider.spent_rub == pytest.approx(0.04)
        with pytest.raises(LLMError, match="лимит облачного бюджета"):
            provider._check_budget(0.02)
