"""Кэш ответов модели на уровне провайдера.

Проверяется то, ради чего кэш включён по умолчанию: повторный вызов с тем же
входом не идёт в модель, но помечается `cached=True`, а изменение модели,
температуры или JSON-схемы даёт другую запись. Высокая температура обходит
кэш, потому что там ответы обязаны различаться (best-of-N).
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from app.config import LLMProviderName, Settings
from app.llm import build_llm_provider
from app.llm.base import LLMProvider, LLMRequest, LLMResponse, LLMRole
from app.llm.caching_provider import CachingLLMProvider
from app.llm.ollama_provider import OllamaProvider
from app.model_routing.cache import ResponseCache, reset_response_cache


class _CountingProvider:
    """Провайдер-счётчик: кэш без счётчика вызовов недоказуем."""

    name = "counting"

    def __init__(self, *, model: str = "test-model", temperature: float = 0.0) -> None:
        self._model = model
        self._temperature = temperature
        self.calls = 0

    async def generate(self, request: LLMRequest) -> LLMResponse:
        self.calls += 1
        text = f"ответ-{self.calls}: {request.messages[-1].content}"
        if request.json_mode or request.json_schema is not None:
            text = json.dumps({"text": text}, ensure_ascii=False)
        return LLMResponse(
            text=text,
            model=self._model,
            provider=self.name,
            is_mock=True,
            latency_ms=1000,
        )

    async def generate_json(
        self,
        request: LLMRequest,
        *,
        default: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        response = await self.generate(request)
        return {"text": response.text}

    async def health(self) -> bool:
        return True


def _request(prompt: str = "текст", **overrides: Any) -> LLMRequest:
    options: dict[str, Any] = {
        "max_tokens": 420,
        "temperature": 0.1,
        **overrides,
    }
    return LLMRequest(
        messages=[
            {"role": "system", "content": "системный промпт"},
            {"role": "user", "content": prompt},
        ],
        role=LLMRole.GENERATION,
        **options,
    )


class TestCachingProvider:
    def teardown_method(self) -> None:
        reset_response_cache()

    async def test_second_identical_call_is_cached(self) -> None:
        provider = _CountingProvider()
        cached_provider = CachingLLMProvider(provider, ResponseCache())

        first = await cached_provider.generate(_request())
        second = await cached_provider.generate(_request())

        assert provider.calls == 1
        assert first.cached is False
        assert second.cached is True
        assert second.text == first.text

    async def test_cached_flag_defaults_to_false(self) -> None:
        assert LLMResponse(text="x").cached is False

    async def test_different_model_is_a_miss(self) -> None:
        cache = ResponseCache()
        left_provider = _CountingProvider(model="model-a")
        right_provider = _CountingProvider(model="model-b")
        left = CachingLLMProvider(left_provider, cache)
        right = CachingLLMProvider(right_provider, cache)

        await left.generate(_request())
        await right.generate(_request())

        assert left_provider.calls == 1
        assert right_provider.calls == 1

    async def test_different_temperature_is_a_miss(self) -> None:
        cache = ResponseCache()
        left_provider = _CountingProvider()
        right_provider = _CountingProvider()
        left = CachingLLMProvider(left_provider, cache)
        right = CachingLLMProvider(right_provider, cache)

        await left.generate(_request(temperature=0.0))
        await right.generate(_request(temperature=0.1))

        assert left_provider.calls == 1
        assert right_provider.calls == 1

    async def test_different_json_schema_is_a_miss(self) -> None:
        cache = ResponseCache()
        provider = _CountingProvider()
        cached_provider = CachingLLMProvider(provider, cache)

        await cached_provider.generate(_request(json_schema={"type": "object", "properties": {"a": {}}}))
        await cached_provider.generate(_request(json_schema={"type": "object", "properties": {"b": {}}}))

        assert provider.calls == 2

    async def test_high_temperature_bypasses_cache(self) -> None:
        provider = _CountingProvider()
        cached_provider = CachingLLMProvider(provider, ResponseCache())

        first = await cached_provider.generate(_request(temperature=0.7))
        second = await cached_provider.generate(_request(temperature=0.7))

        assert provider.calls == 2
        assert first.cached is False
        assert second.cached is False

    async def test_generate_json_is_cached(self) -> None:
        provider = _CountingProvider()
        cached_provider = CachingLLMProvider(provider, ResponseCache())

        first = await cached_provider.generate_json(_request())
        second = await cached_provider.generate_json(_request())

        assert provider.calls == 1
        assert first == second
        assert "ответ-1" in first["text"]

    async def test_overflow_does_not_break_calls(self) -> None:
        provider = _CountingProvider()
        cached_provider = CachingLLMProvider(provider, ResponseCache(max_entries=1))

        for index in range(3):
            response = await cached_provider.generate(_request(f"вопрос-{index}"))
            assert response.text
        assert provider.calls == 3


class TestFactoryWiring:
    def teardown_method(self) -> None:
        reset_response_cache()

    @staticmethod
    def _settings(**overrides: Any) -> Settings:
        base: dict[str, Any] = {
            "llm_provider": LLMProviderName.OLLAMA,
            "ollama_enabled": True,
            "ollama_model": "qwen3.5:4b",
        }
        base.update(overrides)
        return Settings(_env_file=None, **base)

    def test_factory_wraps_real_provider_by_default(self) -> None:
        provider = build_llm_provider(self._settings())
        assert isinstance(provider, CachingLLMProvider)
        assert isinstance(provider.inner, OllamaProvider)
        assert provider.name == "ollama"
        assert provider._model == "qwen3.5:4b"

    def test_disabled_flag_returns_raw_provider(self) -> None:
        provider = build_llm_provider(self._settings(response_cache_enabled=False))
        assert isinstance(provider, OllamaProvider)
        assert not isinstance(provider, CachingLLMProvider)

    def test_mock_is_not_wrapped(self) -> None:
        provider = build_llm_provider(Settings(_env_file=None, llm_provider=LLMProviderName.MOCK))
        assert provider.name == "mock"
        assert not isinstance(provider, CachingLLMProvider)

    async def test_provider_satisfies_protocol(self) -> None:
        provider = build_llm_provider(self._settings())
        assert isinstance(provider, LLMProvider)


class TestDefaults:
    def test_cache_defaults(self) -> None:
        settings = Settings(_env_file=None)
        assert settings.response_cache_enabled is True
        assert settings.response_cache_ttl_seconds == 86400
        assert settings.response_cache_max_entries == 500
        assert settings.response_cache_max_temperature == pytest.approx(0.1)
