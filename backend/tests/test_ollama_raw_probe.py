"""Сырой probe: параметры Ollama и формат системного промпта видны в запросе."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "ollama_raw_probe.py"


@pytest.fixture(scope="module")
def probe() -> ModuleType:
    spec = importlib.util.spec_from_file_location("ollama_raw_probe", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_probe_payload_uses_system_message(probe: ModuleType) -> None:
    payload = probe.build_probe_payload(
        prompt="Промпт раздела",
        model="vichr:latest",
        num_ctx=2048,
        temperature=0.2,
        repeat_penalty=1.05,
        max_tokens=300,
        system_format="system",
        reasoning=False,
    )

    assert [m["role"] for m in payload["messages"]] == ["system", "user"]
    assert "помощник судьи" in payload["messages"][0]["content"]
    assert payload["options"] == {
        "num_ctx": 2048,
        "temperature": 0.2,
        "repeat_penalty": 1.05,
        "num_predict": 300,
        "keep_alive": "30m",
    }
    assert payload["think"] is False


def test_probe_payload_user_only_and_none(probe: ModuleType) -> None:
    common = {
        "prompt": "Промпт раздела",
        "model": "vichr:latest",
        "num_ctx": 4096,
        "temperature": 0.1,
        "repeat_penalty": 1.0,
        "max_tokens": 420,
        "reasoning": True,
    }

    user_only = probe.build_probe_payload(system_format="user-only", **common)
    none = probe.build_probe_payload(system_format="none", **common)

    assert len(user_only["messages"]) == 1
    assert user_only["messages"][0]["role"] == "user"
    assert "помощник судьи" in user_only["messages"][0]["content"]
    assert len(none["messages"]) == 1
    assert none["messages"][0]["content"] == "Промпт раздела"
    assert user_only["think"] is True


def test_probe_payload_rejects_unknown_system_format(probe: ModuleType) -> None:
    with pytest.raises(ValueError, match="формат системного промпта"):
        probe.build_probe_payload(
            prompt="Промпт",
            model="vichr:latest",
            num_ctx=4096,
            temperature=0.1,
            repeat_penalty=1.0,
            max_tokens=420,
            system_format="developer",
            reasoning=False,
        )
