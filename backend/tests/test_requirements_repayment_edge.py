"""Крайние случаи гарда частичной оплаты / остатка долга.

Только EvidencePack + функции requirements, без сети и БД.
"""

from __future__ import annotations

from app.agents.evidence_pack import EvidenceItem, EvidencePack
from app.drafting.requirements import (
    MoneyClaim,
    Outcome,
    _repayment_amount,
    confirm_claim_amounts,
)


def _pack(*items: EvidenceItem) -> EvidencePack:
    pack = EvidencePack(
        case_number="2-EDGE/2026",
        court_name="Суд",
        category="взыскание долга",
    )
    for item in items:
        pack.items.append(item)
    return pack


def _claim_item(text: str, doc: str = "01_claim.txt") -> EvidenceItem:
    return EvidenceItem(
        category="claims",
        text=text,
        source_document=doc,
        source_type="CLAIM",
    )


def _debt_claim(amount: int, *, kopecks: int = 0, basis: str = "основной долг") -> MoneyClaim:
    return MoneyClaim(
        amount=amount,
        kopecks=kopecks,
        basis=basis,
        source="01_claim.txt",
        outcome=Outcome.SATISFIED,
    )


class TestRepaymentAmountEdgeCases:
    def test_state_fee_payment_not_treated_as_debt_repayment(self) -> None:
        """Оплата госпошлины не считается частичной оплатой долга."""
        pack = _pack(
            _claim_item(
                "Истец просит взыскать долг 500 000 руб. "
                "Оплачена госпошлина 9 200 руб."
            )
        )
        assert _repayment_amount(pack) is None

        # И confirm_claim_amounts не уменьшает долг из-за госпошлины.
        claims = [_debt_claim(500_000)]
        confirmed = confirm_claim_amounts(pack, claims)
        assert len(confirmed) == 1
        assert confirmed[0].amount == 500_000

    def test_repayment_without_amount_does_not_reduce(self) -> None:
        """Возврат/оплата без суммы ничего не вычитает."""
        pack = _pack(
            _claim_item(
                "Истец просит взыскать долг 500 000 руб. "
                "Ответчик частично оплатил долг, подтверждающих документов нет."
            )
        )
        assert _repayment_amount(pack) is None

        claims = [_debt_claim(500_000)]
        confirmed = confirm_claim_amounts(pack, claims)
        assert len(confirmed) == 1
        # Сумма не подменяется вычисленным остатком (его не из чего вычислить).
        assert confirmed[0].amount == 500_000


class TestPartialPaymentBalance:
    def test_partial_payment_with_evidenced_balance_uses_balance(self) -> None:
        """Частичная оплата с доказанным остатком: gross не взыскивается."""
        pack = _pack(
            _claim_item(
                "Взыскать основной долг 500 000 руб. "
                "Ответчиком оплачено 200 000 руб., "
                "остаток задолженности составляет 300 000 руб."
            )
        )
        claims = [_debt_claim(500_000)]
        confirmed = confirm_claim_amounts(pack, claims)

        amounts = [c.amount for c in confirmed if c.amount is not None]
        assert 300_000 in amounts
        assert 500_000 not in amounts
        # Не должно появиться выдуманных сумм.
        assert all(a in {300_000} for a in amounts)

    def test_balance_named_but_amount_not_extracted_becomes_none(self) -> None:
        """Остаток назван словами, но сумма не извлечена -> amount None."""
        # В тексте есть маркер "остаток долга" и есть платёж с суммой,
        # но самой суммы остатка (300 000) в материалах как числа нет.
        pack = _pack(
            _claim_item(
                "Взыскать основной долг 500 000 руб. "
                "Ответчиком оплачено 200 000 руб., "
                "остаток долга до настоящего времени не погашен."
            )
        )
        claims = [_debt_claim(500_000)]
        confirmed = confirm_claim_amounts(pack, claims)

        assert len(confirmed) == 1
        # Не gross и не вычисленный остаток: сумма требует проверки.
        assert confirmed[0].amount is None

    def test_balance_claim_present_gross_dropped_balance_kept(self) -> None:
        """Требование-остаток уже есть в иске: оно сохраняется, gross отбрасывается."""
        pack = _pack(
            _claim_item(
                "Взыскать основной долг 500 000 руб. "
                "Ответчиком оплачено 200 000 руб., "
                "взыскать остаток долга 300 000 руб."
            )
        )
        # Извлечение дало обе суммы как отдельные требования.
        claims = [
            _debt_claim(500_000, basis="основной долг"),
            _debt_claim(300_000, basis="остаток долга"),
        ]
        confirmed = confirm_claim_amounts(pack, claims)

        amounts = [(c.basis, c.amount) for c in confirmed]
        # Остаток сохранён.
        assert any(a == 300_000 and "остаток" in b.lower() for b, a in amounts)
        # Полная историческая сумма не должна остаться как взыскиваемая.
        assert not any(a == 500_000 for _, a in amounts)

    def test_idempotent_repeated_confirm(self) -> None:
        """Повторный вызов confirm_claim_amounts не меняет результат."""
        pack = _pack(
            _claim_item(
                "Взыскать основной долг 500 000 руб. "
                "Ответчиком оплачено 200 000 руб., "
                "остаток задолженности составляет 300 000 руб."
            )
        )
        claims = [_debt_claim(500_000)]
        once = confirm_claim_amounts(pack, claims)
        twice = confirm_claim_amounts(pack, once)

        assert [(c.basis, c.amount, c.kopecks) for c in twice] == [
            (c.basis, c.amount, c.kopecks) for c in once
        ]

    def test_no_invented_balance_when_not_evidenced_arithmetically(self) -> None:
        """Платёж не подтверждён арифметикой — gross не заменяется на вычисленный остаток."""
        # Платёж есть (200 000), но остаток 300 000 нигде в материалах не назван
        # и маркера "остаток долга/задолженности" нет. Арифметика не подтверждена.
        pack = _pack(
            _claim_item(
                "Взыскать основной долг 500 000 руб. "
                "Ответчиком оплачено 200 000 руб."
            )
        )
        claims = [_debt_claim(500_000)]
        confirmed = confirm_claim_amounts(pack, claims)

        assert len(confirmed) == 1
        # Главное правило: не выдумывать 300 000.
        assert confirmed[0].amount != 300_000
        # Gross остаётся как заявленная сумма (арифметика не доказана).
        assert confirmed[0].amount == 500_000
