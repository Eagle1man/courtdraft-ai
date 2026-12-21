"""Таймаут генерации раздела черновика.

Баг (E2E на ВМ, qwen2.5:7b на CPU): общий OLLAMA_TIMEOUT_SEC=120 с
недостаточен для генерации раздела, модель не укладывается и раздел
пропадает с пометкой «не сгенерирован». Таймаут раздела вынесен в
отдельную настройку, чтобы не трогать быстрые health/preflight.
"""

from __future__ import annotations

import pytest

from app.agents.draft_agent import generate_draft
from app.agents.evidence_pack import EvidenceItem, EvidencePack
from app.config import Settings
from app.llm.base import LLMProvider, LLMRequest, LLMResponse


class _DummyProvider(LLMProvider):
    name = "dummy"

    def __init__(self) -> None:
        self.calls: list[str] = []

    async def generate(self, request: LLMRequest) -> LLMResponse:
        self.calls.append(request.messages[-1].content)
        return LLMResponse(text="Текст раздела.", is_mock=False, model="dummy")

    async def generate_json(
        self, request: LLMRequest, *, default: dict[str, object] | None = None
    ) -> dict[str, object]:
        return dict(default or {})

    async def health(self) -> bool:
        return True


def _pack() -> EvidencePack:
    pack = EvidencePack(case_number="А-1/2026", court_name="Арбитражный суд")
    pack.items.append(
        EvidenceItem(
            category="claims",
            text="Истец просит взыскать долг 100 000 руб.",
            source_document="иск.pdf",
            source_type="CLAIM",
        )
    )
    return pack


def _template() -> dict[str, object]:
    return {
        "sections": [
            {"key": "established", "name": "УСТАНОВИЛ", "purpose": "", "required_fields": []}
        ]
    }


def test_draft_section_timeout_default() -> None:
    """Дефолт больше общего 120 с: 7B на CPU не укладывается в 120 с."""
    settings = Settings(_env_file=None)
    assert settings.draft_section_timeout_sec == 300
    assert settings.ollama_timeout_sec == 120


def test_draft_section_timeout_read_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DRAFT_SECTION_TIMEOUT_SEC", "450")
    settings = Settings(_env_file=None)
    assert settings.draft_section_timeout_sec == 450


@pytest.mark.asyncio
async def test_generate_draft_uses_section_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    """При заданном значении generate_draft строит провайдер именно с ним."""
    captured: dict[str, object] = {}
    dummy = _DummyProvider()

    def fake_build_llm_provider(
        settings: Settings | None = None,
        *,
        model: str | None = None,
        timeout_sec: int | None = None,
    ) -> LLMProvider:
        captured["timeout_sec"] = timeout_sec
        captured["model"] = model
        return dummy

    monkeypatch.setattr(
        "app.agents.draft_agent.build_llm_provider", fake_build_llm_provider
    )

    settings = Settings(
        _env_file=None,
        draft_section_timeout_sec=450,
        ollama_timeout_sec=120,
        llm_provider="mock",
    )

    result = await generate_draft(_pack(), _template(), settings=settings)

    assert captured["timeout_sec"] == 450
    assert result.sections
    assert dummy.calls  # модель действительно вызвана для раздела


@pytest.mark.asyncio
async def test_generate_draft_keeps_larger_ollama_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Если оператор уже поднял OLLAMA_TIMEOUT_SEC выше, не занижаем его.

    Раньше генерация черновика использовала OLLAMA_TIMEOUT_SEC напрямую.
    Поэтому существующая установка с OLLAMA_TIMEOUT_SEC=900 должна сохранить
    прежний (более щадящий) лимит для черновика.
    """
    captured: dict[str, object] = {}

    def fake_build_llm_provider(
        settings: Settings | None = None,
        *,
        model: str | None = None,
        timeout_sec: int | None = None,
    ) -> LLMProvider:
        captured["timeout_sec"] = timeout_sec
        return _DummyProvider()

    monkeypatch.setattr(
        "app.agents.draft_agent.build_llm_provider", fake_build_llm_provider
    )

    settings = Settings(
        _env_file=None,
        draft_section_timeout_sec=300,
        ollama_timeout_sec=900,
        llm_provider="ollama",
        ollama_enabled=True,
    )

    await generate_draft(_pack(), _template(), settings=settings)

    assert captured["timeout_sec"] == 900
