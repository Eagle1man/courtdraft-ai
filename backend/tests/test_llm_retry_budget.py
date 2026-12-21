"""Подход из OA-задачи: независимые бюджеты повторов для разных отказов.

Сначала тест воспроизводит дефект: общий бюджет повторов смешивает
сетевые ошибки и пустые ответы, из-за чего один тип отказа съедает
попытки другого.
"""

from __future__ import annotations

import asyncio

import httpx
import pytest

from app.llm.base import LLMError, LLMMessage, LLMRequest, LLMRole
from app.llm.openai_provider import OpenAIProvider


def _response(content: str, status: int = 200) -> httpx.Response:
    body = {
        "choices": [
            {
                "message": {"role": "assistant", "content": content},
                "finish_reason": "length" if not content else "stop",
            }
        ]
    }
    return httpx.Response(status, json=body)


def _provider(handler: object, **kwargs: object) -> OpenAIProvider:
    return OpenAIProvider(
        base_url="https://example.invalid",
        api_key="test",  # noqa: S106
        model="test-model",
        model_auto=False,
        transport=httpx.MockTransport(handler),  # type: ignore[arg-type]
        **kwargs,  # type: ignore[arg-type]
    )


def _request() -> LLMRequest:
    return LLMRequest(
        messages=[LLMMessage(role="user", content="тест")],
        role=LLMRole.REASONING,
        max_tokens=100,
    )


class TestRetryBudgets:
    def test_constructor_accepts_independent_budgets(self) -> None:
        provider = _provider(lambda request: _response("ok"), transport_retries=3, empty_retry_budget=2)
        assert provider.transport_retries == 3
        assert provider.empty_retry_budget == 2

    def test_transport_budget_exhausted(self) -> None:
        calls = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return _response("", status=503)

        provider = _provider(handler, transport_retries=1, retry_delay=0)
        with pytest.raises(LLMError, match="OpenAI API"):
            asyncio.run(provider.generate(_request()))
        assert calls == 2

    def test_empty_response_budget_independent(self) -> None:
        calls = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return _response("")

        provider = _provider(handler, transport_retries=0, empty_retry_budget=2, retry_delay=0)
        with pytest.raises(LLMError, match="пустой ответ"):
            asyncio.run(provider.generate(_request()))
        assert calls == 3
