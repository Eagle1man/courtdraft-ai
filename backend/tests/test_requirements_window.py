"""Регрессии для привязки суммы к основанию через соседнюю клаузу."""

from __future__ import annotations

from app.agents.evidence_pack import EvidenceItem, EvidencePack
from app.drafting.requirements import extract_requirements


def _pack(*texts: str, name: str = "01_claim.txt", category: str = "claims") -> EvidencePack:
    return EvidencePack(
        items=[
            EvidenceItem(
                category=category,
                text=text,
                source_document=name,
                source_type="иск",
                order=index + 1,
            )
            for index, text in enumerate(texts)
        ]
    )


def test_amount_after_vzyskat_binds_to_basis_in_next_clause() -> None:
    money, _others, unrecognised = extract_requirements(
        _pack("Просит взыскать с ответчика 3722 руб. 40 коп., мотивируя тем, что имеется задолженность.")
    )
    assert len(money) == 1
    claim = money[0]
    assert claim.basis == "задолженность по договору"
    assert claim.amount == 3722
    assert claim.kopecks == 40
    assert not any("не указана сумма" in note.lower() for note in unrecognised)


def test_amount_binds_to_basis_in_next_sentence() -> None:
    # Основание в первом предложении без суммы, сумма во втором.
    money, _others, _unrecognised = extract_requirements(
        _pack("Прошу взыскать задолженность.\nСумма составляет 1 500 рублей.")
    )
    debt = [c for c in money if c.basis == "задолженность по договору"]
    assert debt
    assert debt[0].amount == 1500


def test_no_bind_when_other_requirement_between_amount_and_basis() -> None:
    # Между суммой после "взыскать" и основанием стоит другое требование/основание.
    money, _others, _unrecognised = extract_requirements(
        _pack(
            "Просит взыскать 5 000 руб., взыскать неустойку, мотивируя тем, что имеется задолженность."
        )
    )
    debt = [c for c in money if c.basis == "задолженность по договору"]
    # Не должны приписать 5000 рублей задолженности через чужое требование.
    assert not any(c.amount == 5000 and c.basis == "задолженность по договору" for c in money)
    # Основание без своей суммы должно остаться явным (None), а не угаданным.
    assert all(c.amount != 5000 for c in debt)


def test_no_amount_no_invention() -> None:
    money, _others, _unrecognised = extract_requirements(
        _pack("Прошу взыскать задолженность по договору.")
    )
    debt = [c for c in money if c.basis == "задолженность по договору"]
    assert debt
    assert debt[0].amount is None


def test_dedupe_debt_and_principal_same_amount_same_source() -> None:
    money, _others, _unrecognised = extract_requirements(
        _pack(
            "Прошу взыскать задолженность в размере 15 400 рублей.",
            "Прошу взыскать основной долг в размере 15 400 рублей.",
        )
    )
    same = [c for c in money if c.amount == 15400 and c.kopecks == 0]
    assert len(same) == 1
    assert same[0].basis == "основной долг"


def test_dedupe_does_not_collapse_different_amounts() -> None:
    money, _others, _unrecognised = extract_requirements(
        _pack(
            "Прошу взыскать задолженность в размере 15 400 рублей.",
            "Прошу взыскать основной долг в размере 10 000 рублей.",
        )
    )
    amounts = sorted((c.amount, c.kopecks, c.basis) for c in money if c.amount in {15400, 10000})
    assert (10000, 0, "основной долг") in amounts
    assert (15400, 0, "задолженность по договору") in amounts
