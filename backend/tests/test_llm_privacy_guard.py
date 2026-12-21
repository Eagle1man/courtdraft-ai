from __future__ import annotations

import httpx
import pytest

from app.llm.base import LLMMessage, LLMPrivacyError, LLMRequest
from app.llm.openai_provider import OpenAIProvider
from app.masking import mask_text


def _provider(handler) -> OpenAIProvider:
    return OpenAIProvider(
        base_url="https://example.invalid/v1",
        api_key="test-key",
        model="test-model",
        model_auto=False,
        transport=httpx.MockTransport(handler),
    )


async def test_external_request_with_raw_pii_is_blocked_before_http() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    provider = _provider(handler)
    request = LLMRequest(
        messages=[
            LLMMessage(role="user", content="Истец Смирнова Ольга Викторовна")
        ]
    )
    with pytest.raises(LLMPrivacyError, match="Внешняя отправка заблокирована"):
        await provider.generate(request)
    assert calls == 0


async def test_masked_request_is_allowed() -> None:
    masked = mask_text("Истец Смирнова Ольга Викторовна", secret="test").text

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    response = await _provider(handler).generate(
        LLMRequest(messages=[LLMMessage(role="user", content=masked)])
    )
    assert response.text == "ok"


async def test_model_response_with_pii_is_blocked() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {"content": "Смирнова Ольга Викторовна"},
                        "finish_reason": "stop",
                    }
                ]
            },
        )

    with pytest.raises(LLMPrivacyError, match="персональные данные"):
        await _provider(handler).generate(
            LLMRequest(messages=[LLMMessage(role="user", content="Верни JSON")])
        )


async def test_json_schema_and_stop_are_checked_before_http() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    request = LLMRequest(
        messages=[LLMMessage(role="user", content="Безопасный запрос")],
        json_schema={"properties": {"name": {"examples": ["Смирнова Ольга"]}}},
        stop=["Смирнова Ольга Викторовна"],
    )
    with pytest.raises(LLMPrivacyError):
        await _provider(handler).generate(request)
    assert calls == 0


async def test_generate_json_does_not_hide_privacy_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={})

    with pytest.raises(LLMPrivacyError):
        await _provider(handler).generate_json(
            LLMRequest(
                messages=[
                    LLMMessage(role="user", content="Кузнецов Андрей Павлович")
                ]
            ),
            default={"fallback": True},
        )
