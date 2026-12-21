"""Значения по умолчанию обязаны совпадать с installer/env.template."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.config import Settings

TEMPLATE = Path(__file__).resolve().parents[2] / "installer" / "env.template"


def _template_value(name: str) -> str:
    for line in TEMPLATE.read_text(encoding="utf-8").splitlines():
        if line.startswith(f"{name}="):
            return line.split("=", 1)[1].strip()
    raise AssertionError(f"{name} отсутствует в env.template")


def test_default_ollama_model_matches_template(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OLLAMA_MODEL", raising=False)
    settings = Settings(_env_file=None)
    assert settings.ollama_model == _template_value("OLLAMA_MODEL")
