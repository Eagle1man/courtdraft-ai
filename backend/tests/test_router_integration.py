from __future__ import annotations

import pytest

from app.agents.draft_agent import generate_draft
from app.agents.evidence_pack import EvidenceItem, EvidencePack
from app.config import Settings
from app.llm.base import LLMRequest, LLMResponse
from app.llm.mock import MockLLMProvider


def _template() -> dict:
    return {
        "name": "civil_judgment",
        "sections": [
            {
                "key": "introductory",
                "name": "Вводная часть",
                "purpose": "Суд, дата, стороны",
                "prompt_hint": "Кратко.",
                "evidence_categories": ["case_metadata", "participants"],
            },
            {
                "key": "descriptive",
                "name": "Описательная часть",
                "purpose": "Требования и позиция",
                "prompt_hint": "Кратко.",
                "evidence_categories": ["claims", "objections"],
            },
            {
                "key": "objections",
                "name": "Возражения ответчика",
                "purpose": "Возражения",
                "prompt_hint": "Кратко.",
                "evidence_categories": ["objections"],
            },
            {
                "key": "established",
                "name": "Установленные обстоятельства",
                "purpose": "Факты",
                "prompt_hint": "Кратко.",
                "evidence_categories": ["evidence", "claims"],
            },
            {
                "key": "motivating",
                "name": "Мотивировочная часть",
                "purpose": "Оценка доказательств",
                "prompt_hint": "Кратко.",
                "evidence_categories": ["legal_position", "evidence"],
            },
            {
                "key": "operative",
                "name": "Резолютивная часть",
                "purpose": "Итог",
                "prompt_hint": "Кратко.",
                "evidence_categories": ["claims"],
            },
        ],
    }


def _pack() -> EvidencePack:
    pack = EvidencePack(
        case_number="2-100/2026",
        court_name="Районный суд г. Приморска",
        category="Гражданское дело",
        participants=["Истец: ООО Ромашка", "Ответчик: ООО Лотос"],
        amounts=["150000", "5000"],
        dates=["15 марта 2026"],
    )
    pack.items = [
        EvidenceItem(
            category="claims",
            text="Истец просит взыскать 150000 руб. задолженности по договору.",
            source_document="claim.txt",
            source_type="CLAIM",
            amounts=["150000"],
        ),
        EvidenceItem(
            category="objections",
            text="Ответчик возражал, просил применить ст. 333 ГК РФ и снизить неустойку.",
            source_document="objections.txt",
            source_type="OBJECTION",
        ),
        EvidenceItem(
            category="evidence",
            text="Накладная подтверждает поставку товара на сумму 150000 руб.",
            source_document="invoice.txt",
            source_type="EVIDENCE",
            amounts=["150000"],
        ),
        EvidenceItem(
            category="legal_position",
            text="В силу ст. 309 ГК РФ обязательства должны исполняться надлежащим образом.",
            source_document="claim.txt",
            source_type="CLAIM",
        ),
    ]
    pack.documents = {
        "claim.txt": "Исковое заявление. Просим взыскать 150000 руб.",
        "objections.txt": "Возражения. Просим снизить неустойку.",
        "invoice.txt": "Накладная на сумму 150000 руб.",
    }
    return pack


class CountingMockLLMProvider(MockLLMProvider):
    def __init__(self) -> None:
        super().__init__(latency_ms=0)
        self.calls: list[LLMRequest] = []

    async def generate(self, request: LLMRequest) -> LLMResponse:
        self.calls.append(request)
        return await super().generate(request)


@pytest.mark.asyncio
async def test_normal_template_all_six_sections_order_preserved() -> None:
    provider = CountingMockLLMProvider()
    settings = Settings(_env_file=None, model_sections="established,motivating")

    result = await generate_draft(
        _pack(),
        _template(),
        provider=provider,
        settings=settings,
    )

    assert [s.key for s in result.sections] == [
        "introductory",
        "descriptive",
        "objections",
        "established",
        "motivating",
        "operative",
    ]
    assert len(result.sections) == 6


@pytest.mark.asyncio
async def test_blocked_operative_becomes_skip_with_reason() -> None:
    provider = CountingMockLLMProvider()
    reason = "Раздел <operative> заблокирован: нет достоверной суммы"
    settings = Settings(_env_file=None, model_sections="established,motivating")

    result = await generate_draft(
        _pack(),
        _template(),
        provider=provider,
        settings=settings,
        blocked_sections={"operative": reason},
    )

    operative = next(s for s in result.sections if s.key == "operative")
    assert operative.text == ""
    assert operative.needs_review is True
    assert operative.error == reason
    assert operative.generation_status == "PREFLIGHT_BLOCKED"
    # Остальные секции на месте.
    assert [s.key for s in result.sections] == [
        "introductory",
        "descriptive",
        "objections",
        "established",
        "motivating",
        "operative",
    ]


@pytest.mark.asyncio
async def test_only_sections_filters() -> None:
    provider = CountingMockLLMProvider()
    settings = Settings(_env_file=None, model_sections="established,motivating")

    result = await generate_draft(
        _pack(),
        _template(),
        provider=provider,
        settings=settings,
        only_sections=["descriptive", "operative"],
    )

    assert [s.key for s in result.sections] == ["descriptive", "operative"]


@pytest.mark.asyncio
async def test_allowed_model_sections_empty_builds_model_sections_by_rules() -> None:
    provider = CountingMockLLMProvider()
    settings = Settings(_env_file=None, model_sections="")

    result = await generate_draft(
        _pack(),
        _template(),
        provider=provider,
        settings=settings,
    )

    established = next(s for s in result.sections if s.key == "established")
    motivating = next(s for s in result.sections if s.key == "motivating")
    assert established.built_by == "rules"
    assert motivating.built_by == "rules"
    # Модель не должна вызываться ни для одной секции.
    assert provider.calls == []


@pytest.mark.asyncio
async def test_unknown_key_goes_to_rules_not_model() -> None:
    provider = CountingMockLLMProvider()
    settings = Settings(_env_file=None, model_sections="established,motivating")
    template = {
        "name": "custom",
        "sections": [
            {
                "key": "custom_unknown",
                "name": "Нестандартная секция",
                "purpose": "Тест",
                "prompt_hint": "Кратко.",
                "evidence_categories": ["case_metadata"],
            }
        ],
    }

    result = await generate_draft(
        _pack(),
        template,
        provider=provider,
        settings=settings,
    )

    assert len(result.sections) == 1
    section = result.sections[0]
    assert section.key == "custom_unknown"
    assert section.built_by == "rules"
    assert provider.calls == []


@pytest.mark.asyncio
async def test_model_not_called_for_rules_sections() -> None:
    provider = CountingMockLLMProvider()
    # Разрешаем модели только motivating, чтобы было ровно 1 model-секция.
    settings = Settings(_env_file=None, model_sections="motivating")

    result = await generate_draft(
        _pack(),
        _template(),
        provider=provider,
        settings=settings,
    )

    rules_keys = {"introductory", "descriptive", "objections", "established", "operative"}
    for section in result.sections:
        if section.key in rules_keys:
            assert section.built_by == "rules", section.key
            # У rules-секций нет токенов модели.
            assert section.prompt_tokens == 0
            assert section.completion_tokens == 0

    motivating = next(s for s in result.sections if s.key == "motivating")
    # Мотивировочная должна идти через модель (may still be marked needs_review by mock, but path is model).
    # Модель вызывалась только для model-секций (здесь 1 секция = 1+ попыток, но не 6).
    assert len(provider.calls) >= 1
    assert len(provider.calls) < len(result.sections)
    # На model-секции есть модель/статус генерации от провайдера.
    assert motivating.model == "mock-llm-v0"
