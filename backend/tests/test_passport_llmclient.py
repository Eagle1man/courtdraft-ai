"""Контракт passport LLM: явный mock разрешён, silent fallback запрещён."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import NoReturn

import pytest

from app.passport_ai.llmclient import (
    MockPassportLLM,
    PassportLLMUnavailableError,
    make_llm,
)


def test_mock_mode_returns_explicit_mock_llm(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PASSPORT_LLM_MODE", "mock")

    llm = make_llm()

    assert isinstance(llm, MockPassportLLM)
    assert asyncio.run(llm.generate_json("sys", "usr")) == {}


def test_auto_without_configuration_fails_instead_of_mock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.config import get_settings

    get_settings.cache_clear()
    monkeypatch.setenv("PASSPORT_LLM_MODE", "auto")
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    monkeypatch.setenv("ALLOW_CLOUD_LLM", "false")
    monkeypatch.delenv("PASSPORT_LLM_BASE_URL", raising=False)
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)

    with pytest.raises(PassportLLMUnavailableError) as excinfo:
        make_llm("auto")

    message = str(excinfo.value)
    assert "PASSPORT_LLM_MODE=mock" in message
    assert "недоступ" in message.lower()
    get_settings.cache_clear()


def test_host_mode_without_real_provider_fails_instead_of_mock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.config import get_settings

    get_settings.cache_clear()
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    monkeypatch.delenv("PASSPORT_LLM_BASE_URL", raising=False)
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)

    with pytest.raises(PassportLLMUnavailableError):
        make_llm("host")

    get_settings.cache_clear()


def test_auto_real_provider_error_is_not_masked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.config import get_settings

    get_settings.cache_clear()
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    monkeypatch.delenv("PASSPORT_LLM_BASE_URL", raising=False)
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)

    def _boom(_settings):  # type: ignore[no-untyped-def]
        raise RuntimeError("boom")

    monkeypatch.setattr("app.llm.build_llm_provider", _boom)

    with pytest.raises(PassportLLMUnavailableError) as excinfo:
        make_llm("auto")

    assert "не удалось инициализировать" in str(excinfo.value)
    get_settings.cache_clear()


def test_host_real_provider_error_is_not_masked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.config import get_settings

    get_settings.cache_clear()
    monkeypatch.delenv("PASSPORT_LLM_BASE_URL", raising=False)
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)

    def _boom(_settings):  # type: ignore[no-untyped-def]
        raise RuntimeError("boom")

    monkeypatch.setattr("app.llm.build_llm_provider", _boom)

    with pytest.raises(RuntimeError, match="boom"):
        make_llm("host")

    get_settings.cache_clear()


def test_openai_compat_mock_provider_is_reported_as_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Если фабрика вернула mock (облако запрещено), это явная деградация."""
    from app.config import get_settings
    from app.passport_ai.llmclient import OpenAICompat

    get_settings.cache_clear()
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("ALLOW_CLOUD_LLM", "false")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")

    client = OpenAICompat("https://example.invalid/v1", "test-key", "gpt-test")

    with pytest.raises(PassportLLMUnavailableError):
        asyncio.run(client.generate_json("sys", "usr"))

    get_settings.cache_clear()


def test_passport_route_returns_503_when_auto_llm_unavailable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Маршрут анализа должен вернуть честную деградацию, а не fake-результат."""
    from fastapi import HTTPException
    from starlette.requests import Request

    from app.api.routes import passport as passport_route

    # Артефакты паспорта нужны для конструктора сервиса.
    artifacts = tmp_path / "artifacts" / "passport"
    artifacts.mkdir(parents=True)
    (artifacts / "passport_contract.json").write_text("{}", encoding="utf-8")
    (artifacts / "field_map.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(passport_route, "_AI_ROOT", tmp_path)

    class _Settings:
        storage_dir = str(tmp_path / "storage")

    scope = {"type": "http", "app": type("A", (), {"state": type("S", (), {"settings": _Settings()})()})()}
    request = Request(scope)

    def _boom() -> NoReturn:
        raise PassportLLMUnavailableError("нет провайдера")

    monkeypatch.setattr(passport_route, "make_llm", _boom)

    with pytest.raises(HTTPException) as excinfo:
        passport_route._ai_service(request, require_llm=True)

    assert excinfo.value.status_code == 503
    assert "LLM для passport недоступна, режим mock не включён" in str(excinfo.value.detail)

def test_default_mode_without_env_is_mock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Дефолтный режим passport LLM — явный mock, без скрытой деградации."""
    monkeypatch.delenv("PASSPORT_LLM_MODE", raising=False)

    llm = make_llm()

    assert isinstance(llm, MockPassportLLM)
    assert llm.name == "mock-passport"
