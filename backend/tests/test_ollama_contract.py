"""Контрактные тесты Ollama-провайдера и фабрики.

Ловят расхождение сигнатуры/параметров до старта на стенде: именно из-за такого
расхождения `build_llm_provider` падал с TypeError при передаче top_k/top_p.
"""

from __future__ import annotations

import inspect
import logging
from typing import Any

import pytest

from app.config import LLMProviderName, Settings
from app.llm import (
    _OLLAMA_INIT_PARAMS,
    _filter_ollama_kwargs,
    build_llm_provider,
)
from app.llm.mock import MockLLMProvider
from app.llm.ollama_provider import OllamaProvider


def _raw(provider: Any) -> Any:
    """Снять кэширующую обёртку, если она есть.

    build_llm_provider по умолчанию оборачивает реального провайдера кэшем
    ответов; контрактные проверки относятся к самому провайдеру.
    """
    from app.llm.caching_provider import CachingLLMProvider

    return provider.inner if isinstance(provider, CachingLLMProvider) else provider


def _ollama_settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "llm_provider": LLMProviderName.OLLAMA,
        "ollama_enabled": True,
        "ollama_base_url": "http://127.0.0.1:11434",
        "ollama_model": "qwen3.5:4b",
        "ollama_timeout_sec": 120,
        "ollama_num_ctx": 8192,
        "ollama_temperature": 0.0,
        "ollama_top_k": 1,
        "ollama_top_p": 1.0,
        "ollama_repeat_penalty": 1.0,
    }
    base.update(overrides)
    return Settings(**base)


# Набор параметров, которые фабрика обязана уметь передать провайдеру.
# Если добавить параметр сюда и в фабрику, но забыть в провайдере (или наоборот),
# тест-страж ниже упадёт с понятным сообщением до деплоя на стенд.
FACTORY_OLLAMA_KWARGS = {
    "base_url",
    "model",
    "timeout_sec",
    "num_ctx",
    "temperature",
    "top_k",
    "top_p",
    "repeat_penalty",
}


class TestOllamaProviderSignature:
    def test_init_signature_contains_sampling_params(self) -> None:
        params = set(inspect.signature(OllamaProvider.__init__).parameters) - {"self"}
        required = {"base_url", "model", "timeout_sec", "num_ctx", "temperature", "top_k", "top_p", "repeat_penalty"}
        missing = required - params
        assert not missing, (
            "OllamaProvider.__init__ потерял параметры контракта: "
            f"{sorted(missing)}. Сигнатура: {sorted(params)}"
        )

    def test_init_signature_has_expected_optional_defaults(self) -> None:
        sig = inspect.signature(OllamaProvider.__init__)
        assert sig.parameters["top_k"].default == 1
        assert sig.parameters["top_p"].default == 1.0
        assert sig.parameters["repeat_penalty"].default == 1.0
        assert sig.parameters["temperature"].default == 0.0
        assert sig.parameters["num_ctx"].default == 8192
        assert sig.parameters["timeout_sec"].default == 120

    def test_factory_kwargs_match_provider_signature_guard(self) -> None:
        actual = set(inspect.signature(OllamaProvider.__init__).parameters) - {"self"}
        missing = FACTORY_OLLAMA_KWARGS - actual
        assert not missing, (
            "Фабрика передаёт параметры, которых нет в OllamaProvider.__init__: "
            f"{sorted(missing)}. Фабрика: {sorted(FACTORY_OLLAMA_KWARGS)}. "
            f"Провайдер: {sorted(actual)}. Обновите провайдер или фабрику вместе."
        )

    def test_runtime_supported_params_cover_factory_contract(self) -> None:
        missing = FACTORY_OLLAMA_KWARGS - set(_OLLAMA_INIT_PARAMS)
        assert not missing, (
            "Модульный кэш поддерживаемых параметров (_OLLAMA_INIT_PARAMS) не знает о: "
            f"{sorted(missing)}. Это приведёт к тихому отбрасыванию параметров."
        )


class TestBuildOllamaProvider:
    def test_builds_ollama_provider_with_all_params(self) -> None:
        provider = _raw(build_llm_provider(_ollama_settings()))
        assert isinstance(provider, OllamaProvider)
        assert provider.name == "ollama"
        assert provider._base_url == "http://127.0.0.1:11434"
        assert provider._model == "qwen3.5:4b"
        assert provider._timeout == 120
        assert provider._num_ctx == 8192
        assert provider._temperature == 0.0
        assert provider._top_k == 1
        assert provider._top_p == 1.0
        assert provider._repeat_penalty == 1.0

    def test_timeout_sec_override_is_passed(self) -> None:
        provider = _raw(build_llm_provider(_ollama_settings(ollama_timeout_sec=120), timeout_sec=7))
        assert isinstance(provider, OllamaProvider)
        assert provider._timeout == 7

    def test_model_override_is_passed(self) -> None:
        provider = _raw(build_llm_provider(_ollama_settings(), model="custom:model"))
        assert isinstance(provider, OllamaProvider)
        assert provider._model == "custom:model"

    def test_disabled_ollama_returns_mock_without_exception(self) -> None:
        provider = build_llm_provider(_ollama_settings(ollama_enabled=False))
        assert isinstance(provider, MockLLMProvider)
        assert provider.name == "mock"

    def test_mock_provider_selected_when_llm_provider_mock(self) -> None:
        provider = build_llm_provider(Settings(llm_provider=LLMProviderName.MOCK))
        assert isinstance(provider, MockLLMProvider)


class TestOllamaProviderValidation:
    def test_accepts_boundary_values(self) -> None:
        provider = OllamaProvider(
            base_url="http://localhost:11434",
            model="qwen3.5:4b",
            top_k=1,
            top_p=1.0,
            temperature=0.0,
            num_ctx=1,
            timeout_sec=1,
            repeat_penalty=0.01,
        )
        assert provider._top_k == 1
        assert provider._top_p == 1.0

    def test_accepts_top_k_zero(self) -> None:
        # top_k=0 используется Ollama как "без ограничения top-k".
        provider = OllamaProvider(base_url="http://localhost:11434", model="m", top_k=0)
        assert provider._top_k == 0

    @pytest.mark.parametrize(
        ("kwargs", "message_part"),
        [
            ({"top_k": -1}, "top_k"),
            ({"top_p": 0.0}, "top_p"),
            ({"top_p": -0.1}, "top_p"),
            ({"top_p": 1.1}, "top_p"),
            ({"temperature": -0.01}, "temperature"),
            ({"num_ctx": 0}, "num_ctx"),
            ({"timeout_sec": 0}, "timeout_sec"),
            ({"repeat_penalty": 0.0}, "repeat_penalty"),
        ],
    )
    def test_rejects_invalid_values_with_clear_error(
        self, kwargs: dict[str, Any], message_part: str
    ) -> None:
        with pytest.raises(ValueError) as exc_info:
            OllamaProvider(base_url="http://localhost:11434", model="m", **kwargs)
        assert message_part in str(exc_info.value)


class TestFactoryRobustness:
    def test_filters_unsupported_optional_params_and_logs(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        # Имитируем старый провайдер на стенде: сигнатура без top_k/top_p.
        old_params = frozenset({"base_url", "model", "timeout_sec", "num_ctx", "temperature", "repeat_penalty"})
        kwargs = {
            "base_url": "http://localhost:11434",
            "model": "m",
            "timeout_sec": 30,
            "num_ctx": 4096,
            "temperature": 0.1,
            "top_k": 1,
            "top_p": 1.0,
            "repeat_penalty": 1.0,
        }

        with caplog.at_level(logging.WARNING):
            # Подменяем кэш сигнатуры локально через monkeypatch-подобный приём.
            from app import llm as llm_pkg

            original = llm_pkg._OLLAMA_INIT_PARAMS
            try:
                llm_pkg._OLLAMA_INIT_PARAMS = old_params  # type: ignore[misc]
                filtered = _filter_ollama_kwargs(kwargs)
            finally:
                llm_pkg._OLLAMA_INIT_PARAMS = original  # type: ignore[misc]

        assert "top_k" not in filtered
        assert "top_p" not in filtered
        assert filtered["base_url"] == "http://localhost:11434"
        assert filtered["repeat_penalty"] == 1.0
        assert any("top_k" in rec.message and "top_p" in rec.message for rec in caplog.records)
        assert any("Обновите backend/app/llm/ollama_provider.py" in rec.message for rec in caplog.records)

    def test_factory_builds_provider_when_stand_provider_lacks_sampling_params(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Интеграционный сценарий: на стенде старый OllamaProvider без top_k/top_p."""

        class OldStandProvider:
            name = "ollama"

            def __init__(
                self,
                base_url: str,
                model: str,
                *,
                timeout_sec: int = 120,
                num_ctx: int = 8192,
                temperature: float = 0.0,
                repeat_penalty: float = 1.0,
            ) -> None:
                self.base_url = base_url
                self.model = model
                self.timeout_sec = timeout_sec
                self.num_ctx = num_ctx
                self.temperature = temperature
                self.repeat_penalty = repeat_penalty

        from app import llm as llm_pkg

        monkeypatch.setattr(llm_pkg, "OllamaProvider", OldStandProvider)
        monkeypatch.setattr(
            llm_pkg,
            "_OLLAMA_INIT_PARAMS",
            frozenset(inspect.signature(OldStandProvider.__init__).parameters) - {"self"},
        )

        provider = _raw(build_llm_provider(_ollama_settings()))

        assert isinstance(provider, OldStandProvider)
        assert provider.model == "qwen3.5:4b"
        assert provider.timeout_sec == 120
        assert provider.num_ctx == 8192
        assert not hasattr(provider, "top_k")

    def test_real_constructor_errors_are_not_masked(self) -> None:
        # Невалидное значение должно дать ValueError от конструктора, а не тихий fallback.
        with pytest.raises(ValueError, match="top_p"):
            build_llm_provider(_ollama_settings(ollama_top_p=0.0))
