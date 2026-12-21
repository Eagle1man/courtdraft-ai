"""Суммы с десятичной запятой и мелкие требования не должны теряться."""

from __future__ import annotations

from app.agents.evidence_pack import EvidenceItem, EvidencePack
from app.drafting.requirements import extract_requirements


def _claims(text: str) -> list:
    pack = EvidencePack(
        items=[
            EvidenceItem(
                category="claims",
                text=text,
                source_document="01_claim.txt",
                source_type="иск",
                order=1,
            )
        ]
    )
    money, _others, _unrecognised = extract_requirements(pack)
    return money


def test_comma_decimals_are_parsed() -> None:
    claims = _claims("Прошу взыскать с ответчика задолженность в размере 3 722,40 руб.")
    assert claims
    assert claims[0].amount == 3722
    assert claims[0].kopecks == 40


def test_small_amount_below_thousand_is_kept() -> None:
    claims = _claims("Прошу взыскать с ответчика задолженность 457,84 руб.")
    assert claims
    assert claims[0].amount == 457
    assert claims[0].kopecks == 84


def test_plain_amount_still_parsed() -> None:
    claims = _claims("Прошу взыскать с ответчика задолженность 73 989 руб.")
    assert claims
    assert claims[0].amount == 73989


def test_parenthetical_words_and_repeated_kopecks() -> None:
    claims = _claims(
        "Прошу взыскать с ответчика задолженность 250 000,00 "
        "(Двести пятьдесят тысяч) рублей 00 копеек."
    )
    assert claims
    assert claims[0].amount == 250000
    assert claims[0].kopecks == 0


def test_single_ruble_with_kopecks_is_kept() -> None:
    claims = _claims("Прошу взыскать с ответчика пени 1 руб. 01 коп.")
    assert claims
    assert claims[0].amount == 1
    assert claims[0].kopecks == 1


def test_five_rubles_five_kopecks() -> None:
    claims = _claims("Прошу взыскать с ответчика задолженность 5 рублей 5 копеек.")
    assert claims
    assert claims[0].amount == 5
    assert claims[0].kopecks == 5


def test_space_after_decimal_comma_is_not_split() -> None:
    claims = _claims("Прошу взыскать с ответчика неустойку 1561, 37 руб.")
    assert claims
    assert claims[0].amount == 1561
    assert claims[0].kopecks == 37


def test_year_without_currency_is_not_amount() -> None:
    claims = _claims("Прошу взыскать задолженность за 2019 год")
    assert all(claim.amount is None for claim in claims)
