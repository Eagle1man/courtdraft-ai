from __future__ import annotations

from typing import Any

import pytest

from app.agents.draft_agent import generate_draft
from app.agents.evidence_pack import EvidenceItem, EvidencePack
from app.config import Settings
from app.draft_orchestrator.repair import RepairIssue, RepairOutcome, RepairStatus
from app.llm.base import LLMRequest, LLMResponse


def _template() -> dict[str, Any]:
    return {
        "name": "civil_judgment",
        "sections": [
            {
                "key": "motivating",
                "name": "Мотивировочная часть",
                "purpose": "Оценка доказательств",
                "prompt_hint": "Кратко.",
                "evidence_categories": ["claims", "evidence"],
            },
            {
                "key": "operative",
                "name": "Резолютивная часть",
                "purpose": "Исход",
                "prompt_hint": "Кратко.",
                "evidence_categories": ["claims"],
            },
        ],
    }


def _pack() -> EvidencePack:
    pack = EvidencePack(
        case_number="2-100/2026",
        court_name="Районный суд г. Москвы",
        category="Взыскание долга",
        participants=["Истец: ООО Ромашка", "Ответчик: ООО Лотос"],
        amounts=["150000"],
        dates=["15 марта 2026"],
    )
    pack.items = [
        EvidenceItem(
            category="claims",
            text="Истец просит взыскать 150000 руб. по договору поставки.",
            source_document="claim.txt",
            source_type="CLAIM",
            amounts=["150000"],
        ),
        EvidenceItem(
            category="evidence",
            text="Накладная подтверждает поставку товара на сумму 150000 руб.",
            source_document="invoice.txt",
            source_type="EVIDENCE",
            amounts=["150000"],
        ),
    ]
    pack.documents = {
        "claim.txt": "Исковое заявление. Просим взыскать 150000 руб. за товар.",
        "invoice.txt": "Накладная на сумму 150000 руб. от 15 марта 2026.",
    }
    return pack


class SeqProvider:
    name = "fake"
    _model = "fake-model"

    def __init__(self, responses: list[dict[str, Any]]) -> None:
        self._responses = list(responses)
        self.calls: list[LLMRequest] = []

    async def generate(self, request: LLMRequest) -> LLMResponse:
        self.calls.append(request)
        spec = self._responses.pop(0) if self._responses else {"text": ""}
        return LLMResponse(
            text=spec.get("text", ""),
            model="fake-model",
            tokens_in=1,
            tokens_out=1,
            latency_ms=1,
            finish_reason=spec.get("finish_reason"),
            is_mock=False,
        )


def _good_text() -> str:
    # >=200 chars, contains source name for citation check, no truncation markers.
    return (
        "Суд установил, что истец передал ответчику товар по накладной claim.txt, "
        "а ответчик оплату в размере 150000 руб. не произвёл. Доказательства "
        "подтверждают факт поставки и размер задолженности. Оснований для отказа "
        "в удовлетворении требований не имеется."
    )


@pytest.mark.asyncio
async def test_repair_not_called_for_rules_sections(monkeypatch: pytest.MonkeyPatch) -> None:
    called = {"n": 0}

    async def _fake_repair(*args: Any, **kwargs: Any) -> RepairOutcome:
        called["n"] += 1
        return RepairOutcome(section_key="x", status=RepairStatus.NO_ISSUES, text="x", attempts=0)

    monkeypatch.setattr("app.agents.draft_agent.repair_section", _fake_repair)
    provider = SeqProvider([])
    settings = Settings(_env_file=None, model_sections="")

    result = await generate_draft(_pack(), _template(), provider=provider, settings=settings)

    assert called["n"] == 0
    # rules-built sections should still be present
    assert {s.key for s in result.sections} == {"motivating", "operative"}
    assert all(s.built_by == "rules" for s in result.sections)


@pytest.mark.asyncio
async def test_repair_not_called_when_generated(monkeypatch: pytest.MonkeyPatch) -> None:
    called = {"n": 0}

    async def _fake_repair(*args: Any, **kwargs: Any) -> RepairOutcome:
        called["n"] += 1
        return RepairOutcome(section_key="x", status=RepairStatus.NO_ISSUES, text="x", attempts=0)

    monkeypatch.setattr("app.agents.draft_agent.repair_section", _fake_repair)
    provider = SeqProvider([{"text": _good_text(), "finish_reason": "stop"}])
    settings = Settings(_env_file=None, model_sections="motivating")

    result = await generate_draft(
        _pack(),
        _template(),
        provider=provider,
        settings=settings,
        only_sections=["motivating"],
    )

    assert called["n"] == 0
    section = result.sections[0]
    assert section.text.strip()
    assert section.generation_status == "GENERATED"


@pytest.mark.asyncio
async def test_repair_called_on_empty_output(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    async def _fake_repair(section_key: str, text: str, **kwargs: Any) -> RepairOutcome:
        seen["section_key"] = section_key
        seen["text"] = text
        seen["has_regenerate"] = callable(kwargs.get("regenerate"))
        seen["present_sources"] = kwargs.get("present_sources")
        return RepairOutcome(
            section_key=section_key,
            status=RepairStatus.UNFIXED,
            text=text,
            attempts=1,
            unsolved=[RepairIssue(code="EMPTY_OR_TOO_SHORT", message="empty")],
        )

    monkeypatch.setattr("app.agents.draft_agent.repair_section", _fake_repair)
    # two attempts both return empty -> EMPTY_OUTPUT
    provider = SeqProvider([{"text": "", "finish_reason": "stop"}, {"text": "", "finish_reason": "stop"}])
    settings = Settings(_env_file=None, model_sections="motivating")

    await generate_draft(
        _pack(),
        _template(),
        provider=provider,
        settings=settings,
        only_sections=["motivating"],
    )

    assert seen["section_key"] == "motivating"
    assert seen["has_regenerate"] is True
    assert "claim.txt" in (seen["present_sources"] or [])


@pytest.mark.asyncio
async def test_repair_called_on_output_truncated(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    async def _fake_repair(section_key: str, text: str, **kwargs: Any) -> RepairOutcome:
        seen["called"] = True
        seen["text"] = text
        return RepairOutcome(
            section_key=section_key,
            status=RepairStatus.UNFIXED,
            text=text,
            attempts=1,
            unsolved=[RepairIssue(code="TRUNCATED", message="truncated")],
        )

    monkeypatch.setattr("app.agents.draft_agent.repair_section", _fake_repair)
    truncated = "Суд установил, что " + ("факт " * 60)  # non-empty but truncated
    provider = SeqProvider([
        {"text": truncated, "finish_reason": "length"},
        {"text": truncated, "finish_reason": "length"},
    ])
    settings = Settings(_env_file=None, model_sections="motivating")

    result = await generate_draft(
        _pack(),
        _template(),
        provider=provider,
        settings=settings,
        only_sections=["motivating"],
    )

    assert seen.get("called") is True
    # repair was unsuccessful; original truncated result is preserved
    assert result.sections[0].generation_status == "OUTPUT_TRUNCATED"
    assert result.sections[0].text.strip() != ""


@pytest.mark.asyncio
async def test_successful_repair_replaces_empty_text(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _fake_repair(section_key: str, text: str, **kwargs: Any) -> RepairOutcome:
        return RepairOutcome(
            section_key=section_key,
            status=RepairStatus.FIXED,
            text=_good_text(),
            attempts=1,
            resolved=["EMPTY_OR_TOO_SHORT"],
        )

    monkeypatch.setattr("app.agents.draft_agent.repair_section", _fake_repair)
    provider = SeqProvider([{"text": "", "finish_reason": "stop"}, {"text": "", "finish_reason": "stop"}])
    settings = Settings(_env_file=None, model_sections="motivating")

    result = await generate_draft(
        _pack(),
        _template(),
        provider=provider,
        settings=settings,
        only_sections=["motivating"],
    )

    section = result.sections[0]
    assert "150000" in section.text
    assert section.text.strip() != ""
    assert section.needs_review is True
    assert any("repair" in gap.lower() for gap in section.gaps)
    assert section.generation_status  # not lost


@pytest.mark.asyncio
async def test_unsuccessful_repair_does_not_break_fallback() -> None:
    # Real repair_section with regenerate that always returns empty.
    provider = SeqProvider(
        [
            {"text": "", "finish_reason": "stop"},
            {"text": "", "finish_reason": "stop"},
            # repair attempts (max 2)
            {"text": "", "finish_reason": "stop"},
            {"text": "", "finish_reason": "stop"},
        ]
    )
    settings = Settings(_env_file=None, model_sections="motivating")

    result = await generate_draft(
        _pack(),
        _template(),
        provider=provider,
        settings=settings,
        only_sections=["motivating"],
    )

    section = result.sections[0]
    # Existing behavior preserved: no crash, section returned.
    # For motivating, original flow may fall back to rules builder after
    # marker stripping; repair must not make this worse.
    assert len(result.sections) == 1
    assert section.needs_review is True
    assert isinstance(section.text, str)


@pytest.mark.asyncio
async def test_repair_does_not_loop_more_than_two_attempts() -> None:
    # Provider returns empty for initial 2 attempts, then empty for repair calls.
    provider = SeqProvider([{"text": "", "finish_reason": "stop"} for _ in range(10)])
    settings = Settings(_env_file=None, model_sections="motivating")

    result = await generate_draft(
        _pack(),
        _template(),
        provider=provider,
        settings=settings,
        only_sections=["motivating"],
    )

    assert len(result.sections) == 1
    # 2 initial attempts + at most 2 repair attempts = <= 4
    assert len(provider.calls) <= 4


@pytest.mark.asyncio
async def test_existing_behavior_for_normal_answer_unchanged() -> None:
    provider = SeqProvider([{"text": _good_text(), "finish_reason": "stop"}])
    settings = Settings(_env_file=None, model_sections="motivating")

    result = await generate_draft(
        _pack(),
        _template(),
        provider=provider,
        settings=settings,
        only_sections=["motivating"],
    )

    section = result.sections[0]
    assert section.key == "motivating"
    assert "150000" in section.text
    assert section.generation_status == "GENERATED"
    assert not any("repair" in gap.lower() for gap in section.gaps)
    # only one model call needed
    assert len(provider.calls) == 1
