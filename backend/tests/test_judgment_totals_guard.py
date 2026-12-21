"""Страж: резолюция не подменяет сумму долга суммой займа и не теряет проценты.

Регрессия по E2E-дефекту: иск о долге 300 000 + проценты 12 500 + пошлина 9 200
при договоре займа на 500 000. Баг: в резолюцию попала сумма займа (500 000),
проценты 12 500 пропали из «РЕШИЛ», при этом было написано «в полном объёме».
"""

from __future__ import annotations

from app.agents.draft_agent import _build_operative_section
from app.agents.evidence_pack import EvidenceItem, EvidencePack
from app.drafting.requirements import extract_requirements

# Точный текст иска из E2E-дефекта: ОДИН пункт с тремя суммами.
# Глагол «взыскать» стоит только один раз, дальше идёт перечисление
# через запятую. Именно на нём проценты 12 500 терялись.
EXACT_CLAIM_TEXT = (
    "1. Взыскать с Петрова Петра Петровича в пользу Иванова Ивана Ивановича "
    "задолженность по договору займа в размере 300 000 рублей, проценты "
    "12 500 рублей, расходы по госпошлине 9 200 рублей."
)


def _defect_pack() -> EvidencePack:
    """Материалы из E2E-дефекта: долг 300к, проценты 12.5к, пошлина 9.2к, займ 500к."""
    pack = EvidencePack(case_number="2-1/2026", court_name="Районный суд")
    pack.items.append(
        EvidenceItem(
            category="claims",
            text=(
                "Просит взыскать с ответчика задолженность по договору займа "
                "в размере 300 000 рублей, проценты за пользование займом "
                "в размере 12 500 рублей, расходы по уплате государственной "
                "пошлины в размере 9 200 рублей."
            ),
            source_document="isk.docx",
            source_type="CLAIM",
        )
    )
    pack.items.append(
        EvidenceItem(
            category="evidence",
            text=(
                "Договор займа от 01.01.2025. Заимодавец передал заемщику "
                "сумму займа 500 000 рублей. Заемщик обязался возвратить "
                "сумму займа в срок до 01.06.2025."
            ),
            source_document="dogovor_zaima.pdf",
            source_type="CONTRACT",
        )
    )
    pack.items.append(
        EvidenceItem(
            category="procedural",
            text="Судебное заседание проведено, стороны явились.",
            source_document="protokol.pdf",
            source_type="PROTOCOL",
        )
    )
    return pack


class TestJudgmentTotalsGuard:
    def test_operative_uses_debt_not_loan_and_total_matches_awarded(self) -> None:
        """Сумма займа 500 000 не подменяет долг; итог = сумма взысканного, не 509 200."""
        section = _build_operative_section(
            {
                "key": "operative",
                "name": "Резолютивная часть",
                "purpose": "",
                "required_fields": [],
            },
            _defect_pack(),
        )
        text = section.text

        # Сумма займа (тело договора) не должна попасть в резолюцию как взыскиваемый долг.
        assert "500 000 руб. 00 коп. (задолженность по договору займа)" not in text
        assert "509 200" not in text

        # Долг присутствует.
        assert "300 000" in text

        # Проценты заявлены с суммой и должны быть взысканы (или явно помечены как пробел).
        interest_awarded = "12 500" in text
        interest_flagged = section.needs_review or any(
            "процент" in gap.lower() for gap in section.gaps
        )
        assert interest_awarded or interest_flagged, (
            "Проценты 12 500 заявлены, но не попали в резолюцию и не помечены пробелом: "
            f"needs_review={section.needs_review}, gaps={section.gaps}"
        )

        # Пошлина присутствует.
        assert "9 200" in text

        # Итог равен сумме фактически взысканного (300000 + 12500 + 9200 = 321700),
        # а не сумме займа + проценты + пошлина.
        assert "321 700" in text

        # Если взыскано меньше заявленного — нельзя писать «в полном объёме».
        claimed_total = 300_000 + 12_500 + 9_200
        awarded_total = 0
        for amount in (300_000, 12_500, 9_200):
            if f"{amount:,}".replace(",", " ") in text:
                awarded_total += amount
        if awarded_total < claimed_total:
            assert "в полном объёме" not in text.lower()
            assert section.needs_review or "частич" in text.lower()


def _exact_claim_pack() -> EvidencePack:
    """Пакет с точным текстом иска: один пункт, три суммы, договор на 500к."""
    pack = EvidencePack(case_number="2-1/2026", court_name="Районный суд")
    pack.items.append(
        EvidenceItem(
            category="claims",
            text=EXACT_CLAIM_TEXT,
            source_document="isk.docx",
            source_type="CLAIM",
        )
    )
    pack.items.append(
        EvidenceItem(
            category="evidence",
            text=(
                "Договор займа от 01.01.2025. Заимодавец передал заемщику "
                "сумму займа 500 000 рублей. Заемщик обязался возвратить "
                "сумму займа в срок до 01.06.2025."
            ),
            source_document="dogovor_zaima.pdf",
            source_type="CONTRACT",
        )
    )
    return pack


class TestOneClauseWithSeveralRequirements:
    """Один пункт иска с перечислением — несколько требований, не одно.

    Пошлина в требования по существу не входит: она распределяется
    отдельным пунктом по ст. 98 ГПК РФ (см. tests/test_fee_to_budget.py:
    пошлина, названная «задолженностью», — регрессия real-08). Поэтому
    extract_requirements возвращает долг и проценты, а 9 200 руб.
    пошлины берёт extract_fee_and_costs.
    """

    def test_extract_requirements_splits_single_clause(self) -> None:
        money, others, unrecognised = extract_requirements(_exact_claim_pack())

        assert others == []
        assert unrecognised == []
        assert len(money) == 2, [(c.basis, c.amount, c.kopecks) for c in money]

        amounts = {(int(claim.amount), claim.kopecks) for claim in money if claim.amount is not None}
        assert amounts == {(300_000, 0), (12_500, 0)}, amounts

        # У каждого требования свой источник — иск, а не договор.
        assert {claim.source for claim in money} == {"isk.docx"}

    def test_fee_is_not_a_substantive_claim_but_is_extracted(self) -> None:
        money, _others, _unrecognised = extract_requirements(_exact_claim_pack())
        assert 9_200 not in {claim.amount for claim in money}

        from app.drafting.requirements import extract_fee_and_costs

        fee, _costs = extract_fee_and_costs(_exact_claim_pack())
        assert fee == 9_200

    def test_operative_has_interest_and_total_from_claim(self) -> None:
        section = _build_operative_section(
            {"key": "operative", "name": "РЕШИЛ", "purpose": "", "required_fields": []},
            _exact_claim_pack(),
        )
        text = section.text

        assert "300 000" in text
        assert "12 500" in text, text
        assert "9 200" in text
        # Итог = 300 000 + 12 500 + 9 200, пошлина не считается дважды.
        assert "321 700" in text, text
        # Сумма займа из договора не подменяет долг.
        assert "500 000" not in text


class TestSingleRequirementBackwardCompatible:
    """Один пункт с одним требованием работает как раньше."""

    def test_single_money_requirement(self) -> None:
        pack = EvidencePack(case_number="2-1/2026", court_name="Районный суд")
        pack.items.append(
            EvidenceItem(
                category="claims",
                text=(
                    "1. Взыскать с Петрова Петра Петровича в пользу Иванова "
                    "Ивана Ивановича задолженность по договору займа "
                    "в размере 150 000 рублей."
                ),
                source_document="isk.docx",
                source_type="CLAIM",
            )
        )

        money, others, unrecognised = extract_requirements(pack)

        assert others == []
        assert unrecognised == []
        assert len(money) == 1
        assert money[0].amount == 150_000
        assert money[0].kopecks == 0

