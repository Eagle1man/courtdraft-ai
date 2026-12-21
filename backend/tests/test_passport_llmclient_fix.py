"""Регрессионные тесты для passport_ai.llmclient."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from app.llm.base import LLMResponse, LLMUsage
from app.passport_ai.llmclient import (
    HostAdapter,
    LLMError,
    MockPassportLLM,
    OpenAICompat,
    PassportLLMUnavailableError,
    make_llm,
)


class _AsyncProvider:
    name = "test-provider"

    def __init__(self, text: str = '{"ok": true}') -> None:
        self.text = text
        self.calls = 0

    async def generate(self, request: Any) -> LLMResponse:
        self.calls += 1
        self.last_request = request
        return LLMResponse(
            text=self.text,
            usage=LLMUsage(prompt_tokens=1, completion_tokens=1),
            model="test-model",
            provider=self.name,
            is_mock=False,
        )


def test_host_adapter_returns_parsed_json() -> None:
    adapter = HostAdapter(_AsyncProvider('{"role":"judge","value":1}'))

    result = asyncio.run(adapter.generate_json("system", "user"))

    assert result == {"role": "judge", "value": 1}


def test_host_adapter_calls_provider_once() -> None:
    provider = _AsyncProvider('{"ok": true}')
    adapter = HostAdapter(provider)

    result = asyncio.run(adapter.generate_json("sys", "usr"))

    assert result == {"ok": True}
    assert provider.calls == 1


def test_host_adapter_invalid_json_raises_clear_error() -> None:
    adapter = HostAdapter(_AsyncProvider("not-json"))

    with pytest.raises(LLMError, match="JSON"):
        asyncio.run(adapter.generate_json("sys", "usr"))


def test_host_adapter_generate_json_does_not_use_to_thread(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _boom(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("asyncio.to_thread не должен использоваться")

    monkeypatch.setattr(asyncio, "to_thread", _boom)
    adapter = HostAdapter(_AsyncProvider('{"ok": true}'))

    result = asyncio.run(adapter.generate_json("sys", "usr"))

    assert result == {"ok": True}


def test_openai_compat_cloud_forbidden_does_not_make_network_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.config import get_settings

    class _BoomClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            raise AssertionError("сетевой вызов не должен выполняться")

        async def __aenter__(self) -> _BoomClient:
            return self

        async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
            return None

        async def post(self, *args: Any, **kwargs: Any) -> Any:
            raise AssertionError("сетевой вызов не должен выполняться")

    monkeypatch.setattr("httpx.AsyncClient", _BoomClient)
    get_settings.cache_clear()
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("ALLOW_CLOUD_LLM", "false")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")

    client = OpenAICompat("https://example.invalid/v1", "test-key", "gpt-test")

    with pytest.raises(PassportLLMUnavailableError, match="запрещ|не выполнен|настро"):
        asyncio.run(client.generate_json("sys", "usr"))

    get_settings.cache_clear()


def test_make_llm_mock_mode_returns_mock(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config import get_settings

    get_settings.cache_clear()
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    monkeypatch.delenv("PASSPORT_LLM_BASE_URL", raising=False)
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)

    assert isinstance(make_llm("mock"), MockPassportLLM)
    get_settings.cache_clear()


def test_make_llm_auto_without_real_provider_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.config import get_settings

    get_settings.cache_clear()
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    monkeypatch.setenv("ALLOW_CLOUD_LLM", "false")
    monkeypatch.delenv("PASSPORT_LLM_BASE_URL", raising=False)
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)

    with pytest.raises(PassportLLMUnavailableError, match="PASSPORT_LLM_MODE=mock"):
        make_llm("auto")

    get_settings.cache_clear()


def test_make_llm_openai_mode_with_base_url_returns_compat(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PASSPORT_LLM_BASE_URL", "https://example.invalid/v1")
    client = make_llm("openai")
    assert isinstance(client, OpenAICompat)


def test_mock_passport_llm_returns_given_answer() -> None:
    llm = MockPassportLLM({"answer": 42})

    result = asyncio.run(llm.generate_json("sys", "usr"))

    assert result == {"answer": 42}


def test_mock_passport_llm_returns_empty_dict_for_non_dict_answer() -> None:
    llm = MockPassportLLM(answer=None)  # type: ignore[arg-type]
    llm.answer = ["not", "a", "dict"]  # type: ignore[assignment]

    result = asyncio.run(llm.generate_json("sys", "usr"))

    assert result == {}
