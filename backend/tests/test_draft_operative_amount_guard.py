"""Регрессия: резолютивная часть не должна взыскивать сумму больше остатка долга.

Синтетический кейс по дефекту 2-115/2026 v6 (RESOL_AWARD_EXCEEDS_CLAIM):
в иске долг 500 000, оплачено 200 000, остаток 300 000, проценты 12 500,
госпошлина 9 200. В резолюции нельзя присуждать 500 000 как основной долг.
"""

from __future__ import annotations

import pytest

from app.agents.draft_agent import _build_operative_section, generate_draft
from app.agents.evidence_pack import EvidenceItem, EvidencePack
from app.llm.base import LLMProvider, LLMRequest, LLMResponse
from app.verification.resol_checks import check_resolution


class WrongLLM(LLMProvider):
    """Модель, которая пытается присудить полную сумму долга (регрессия)."""

    name = "wrong"

    async def generate(self, request: LLMRequest) -> LLMResponse:
        return LLMResponse(
            text=(
                "Взыскать с ответчика в пользу истца задолженность в размере "
                "500 000 руб. 00 коп., проценты 12 500 руб. 00 коп., "
                "госпошлину 9 200 руб. 00 коп."
            ),
            is_mock=False,
            model="wrong",
        )

    async def health(self) -> bool:
        return True

    @property
    def model_name(self) -> str:
        return "wrong"


def _pack() -> EvidencePack:
    pack = EvidencePack(
        case_number="2-115/2026",
        court_name="Районный суд г. Москвы",
        category="взыскание задолженности по договору займа",
    )
    pack.items.append(
        EvidenceItem(
            category="claims",
            text=(
                "Истец просит взыскать с ответчика задолженность по договору займа "
                "в размере 500 000 руб., из которых ответчиком оплачено 200 000 руб., "
                "остаток задолженности составляет 300 000 руб., "
                "проценты за пользование займом в размере 12 500 руб., "
                "расходы по оплате государственной пошлины в размере 9 200 руб."
            ),
            source_document="isk.docx",
            source_type="CLAIM",
        )
    )
    return pack


def _operative_template() -> dict[str, object]:
    return {
        "sections": [
            {
                "key": "operative",
                "name": "Резолютивная часть",
                "purpose": "",
                "required_fields": [],
            }
        ]
    }


class TestPartialPaymentBalance:
    def test_rules_build_uses_balance_not_gross_debt(self) -> None:
        """Правила берут остаток 300 000, а не полную сумму долга 500 000."""
        section = _build_operative_section(
            {"key": "operative", "name": "Резолютивная часть"},
            _pack(),
        )
        text = section.text

        assert "500 000" not in text
        assert "300 000 руб. 00 коп." in text
        assert "12 500 руб. 00 коп." in text
        assert "9 200 руб. 00 коп." in text
        # Итог: 300 000 + 12 500 + 9 200 = 321 700
        assert "321 700" in text

    @pytest.mark.asyncio
    async def test_generate_draft_does_not_award_gross_debt(self) -> None:
        """Полный проход generate_draft не должен выдавать 500 000."""
        result = await generate_draft(
            _pack(),
            _operative_template(),
            provider=WrongLLM(),
        )
        assert len(result.sections) == 1
        text = result.sections[0].text

        assert "500 000" not in text
        assert "300 000" in text
        assert "321 700" in text

    def test_verification_still_catches_overclaim(self) -> None:
        """RESOL_AWARD_EXCEEDS_CLAIM обязан ловить внешний текст с 500 000."""
        bad_operative = (
            "Взыскать с ответчика в пользу истца задолженность по договору "
            "займа в размере 500 000 руб. 00 коп., проценты за пользование "
            "займом в размере 12 500 руб. 00 коп., расходы по оплате "
            "государственной пошлины в размере 9 200 руб. 00 коп."
        )
        # Цена иска/заявленная сумма: остаток 300 000 + проценты 12 500.
        findings = check_resolution(bad_operative, {"claim_price": 312_500.0})
        codes = {finding.id for finding in findings}
        assert "RESOL_AWARD_EXCEEDS_CLAIM" in codes
