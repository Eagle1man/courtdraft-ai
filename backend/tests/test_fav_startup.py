"""Тесты fail-closed проверки локальности конфигурации при старте."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.config import EmbeddingProviderName, LLMProviderName
from app.fav.startup import LocalOnlyViolation, check_local_only, describe_check


def _settings(**overrides: object) -> SimpleNamespace:
    """Минимальный набор настроек, который читает проверка."""
    base: dict[str, object] = {
        "llm_provider": LLMProviderName.MOCK,
        "embedding_provider": EmbeddingProviderName.MOCK,
        "ollama_enabled": False,
        "ollama_base_url": "http://localhost:11434",
        "allow_cgnat_local_hosts": False,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def test_mock_providers_pass() -> None:
    check_local_only(_settings())


def test_ollama_localhost_passes() -> None:
    check_local_only(
        _settings(
            llm_provider=LLMProviderName.OLLAMA,
            ollama_enabled=True,
            ollama_base_url="http://localhost:11434",
        )
    )


def test_ollama_external_url_rejected() -> None:
    with pytest.raises(LocalOnlyViolation):
        check_local_only(
            _settings(
                llm_provider=LLMProviderName.OLLAMA,
                ollama_enabled=True,
                ollama_base_url="https://api.example.com",
            )
        )


def test_cgnat_ollama_rejected_by_default() -> None:
    with pytest.raises(LocalOnlyViolation, match="100.106.122.50"):
        check_local_only(
            _settings(
                llm_provider=LLMProviderName.OLLAMA,
                ollama_enabled=True,
                ollama_base_url="http://100.106.122.50:11434",
            )
        )


def test_cgnat_ollama_allowed_by_flag() -> None:
    check_local_only(
        _settings(
            llm_provider=LLMProviderName.OLLAMA,
            ollama_enabled=True,
            ollama_base_url="http://100.106.122.50:11434",
            allow_cgnat_local_hosts=True,
        )
    )


def test_cloud_llm_provider_rejected() -> None:
    with pytest.raises(LocalOnlyViolation):
        check_local_only(_settings(llm_provider=LLMProviderName.OPENAI))


def test_cloud_embedding_provider_rejected() -> None:
    # EmbeddingProviderName содержит только локальные значения; строка
    # имитирует случайное или будущее облачное значение из конфигурации.
    with pytest.raises(LocalOnlyViolation):
        check_local_only(_settings(embedding_provider="openai"))


def test_error_message_contains_problem_value() -> None:
    with pytest.raises(LocalOnlyViolation) as exc_info:
        check_local_only(
            _settings(
                ollama_enabled=True,
                ollama_base_url="https://evil.example.com/v1",
            )
        )
    assert "https://evil.example.com/v1" in str(exc_info.value)


def test_describe_check_returns_non_empty_string_without_secrets() -> None:
    settings = _settings(
        llm_provider=LLMProviderName.MOCK,
        embedding_provider=EmbeddingProviderName.MOCK,
        ollama_enabled=False,
        ollama_base_url="http://localhost:11434",
    )
    result = describe_check(settings)

    assert isinstance(result, str)
    assert result.strip()
    # В описании не должно быть адресов и секретов — только статусы.
    assert "localhost" not in result
    assert "11434" not in result
    assert "secret" not in result.lower()
    assert "password" not in result.lower()
