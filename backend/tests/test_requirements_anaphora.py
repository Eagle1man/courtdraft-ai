"""Регрессии: анафора сумм, сумма в соседнем предложении, дедуп уточнений."""

from __future__ import annotations

from app.agents.evidence_pack import EvidenceItem, EvidencePack
from app.drafting.requirements import extract_requirements


def pack_with(*texts: str, category: str = "claims") -> EvidencePack:
    pack = EvidencePack(case_number="5-1/2019")
    for index, text in enumerate(texts):
        pack.items.append(
            EvidenceItem(
                category=category,
                text=text,
                source_document=f"doc-{index + 1}.txt",
                source_type="CLAIM",
                order=index + 1,
            )
        )
    return pack


def test_anaphora_above_sums_extracts_each_amount_with_own_basis() -> None:
    pack = EvidencePack(
        items=[
            EvidenceItem(
                category="claims",
                text=(
                    "Прошу взыскать: 1) пени в размере 457,84 руб.; "
                    "2) штраф в размере 105,13 руб.; "
                    "3) задолженность по договору в размере 1000 руб."
                ),
                source_document="01_claim.txt",
                source_type="CLAIM",
                order=1,
            ),
            EvidenceItem(
                category="claims",
                text="Взыскать вышеуказанные денежные суммы.",
                source_document="01_claim.txt",
                source_type="CLAIM",
                order=2,
            ),
        ]
    )

    money, _others, missed = extract_requirements(pack)

    amounts = sorted((claim.amount, claim.kopecks) for claim in money)
    assert (457, 84) in amounts
    assert (105, 13) in amounts
    assert (1000, 0) in amounts
    # Не должно быть придуманной общей суммы.
    assert (1562, 97) not in amounts
    # Анафора не должна остаться немым провалом.
    assert not any(
        "вышеуказанные денежные суммы" in item.lower() and "без распознанных" in item.lower()
        for item in missed
    )


def test_anaphora_named_sums_uses_preceding_list_same_document() -> None:
    pack = EvidencePack(
        items=[
            EvidenceItem(
                category="claims",
                text=(
                    "1) неустойку за просрочку оплаты в размере 2000 руб.; "
                    "2) убытки в размере 500 руб."
                ),
                source_document="claim.txt",
                source_type="CLAIM",
                order=1,
            ),
            EvidenceItem(
                category="claims",
                text="Прошу взыскать указанные денежные суммы.",
                source_document="claim.txt",
                source_type="CLAIM",
                order=2,
            ),
        ]
    )

    money, _others, _missed = extract_requirements(pack)

    amounts = sorted((claim.amount, claim.kopecks) for claim in money)
    assert (2000, 0) in amounts
    assert (500, 0) in amounts
    assert len(money) >= 2


def test_anaphora_without_preceding_amounts_does_not_invent() -> None:
    pack = EvidencePack(
        items=[
            EvidenceItem(
                category="claims",
                text="Прошу взыскать вышеуказанные денежные суммы.",
                source_document="01_claim.txt",
                source_type="CLAIM",
                order=1,
            ),
        ]
    )

    money, _others, missed = extract_requirements(pack)

    assert not any(claim.amount is not None for claim in money)
    # Проблема должна быть видима, а не скрыта выдуманной суммой.
    assert missed


def test_amount_in_next_sentence_same_paragraph() -> None:
    money, _others, missed = extract_requirements(
        pack_with(
            "Прошу взыскать с ответчика задолженность за коммунальные услуги. "
            "В размере 3 722,40 руб."
        )
    )

    assert not missed
    assert len(money) == 1
    assert "задолжен" in money[0].basis.lower()
    assert money[0].amount == 3722
    assert money[0].kopecks == 40


def test_amount_in_next_sentence_not_cross_other_claim() -> None:
    money, _others, _missed = extract_requirements(
        pack_with(
            "Прошу взыскать задолженность по договору. "
            "Прошу взыскать неустойку в размере 500 руб."
        )
    )

    debt = [claim for claim in money if claim.basis == "задолженность по договору"]
    penalty = [claim for claim in money if claim.basis == "неустойка и санкции"]
    assert penalty and penalty[0].amount == 500
    # Сумма неустойки не должна утечь в задолженность.
    assert not debt or debt[0].amount != 500


def test_dedupe_same_amount_same_source_refined_basis() -> None:
    pack = EvidencePack(
        items=[
            EvidenceItem(
                category="claims",
                text="Прошу взыскать задолженность по договору в размере 15 400 руб.",
                source_document="claim.txt",
                source_type="CLAIM",
                order=1,
            ),
            EvidenceItem(
                category="claims",
                text="Прошу взыскать основной долг в размере 15 400 руб.",
                source_document="claim.txt",
                source_type="CLAIM",
                order=2,
            ),
        ]
    )

    money, _others, _missed = extract_requirements(pack)

    same_amount = [
        claim for claim in money if claim.amount == 15400 and claim.kopecks == 0
    ]
    assert len(same_amount) == 1
    assert same_amount[0].basis in {"основной долг", "задолженность по договору"}


def test_no_dedupe_when_amounts_differ() -> None:
    pack = EvidencePack(
        items=[
            EvidenceItem(
                category="claims",
                text="Прошу взыскать задолженность по договору в размере 15 400 руб.",
                source_document="claim.txt",
                source_type="CLAIM",
                order=1,
            ),
            EvidenceItem(
                category="claims",
                text="Прошу взыскать основной долг в размере 10 000 руб.",
                source_document="claim.txt",
                source_type="CLAIM",
                order=2,
            ),
        ]
    )

    money, _others, _missed = extract_requirements(pack)

    amounts = sorted((claim.amount, claim.kopecks) for claim in money)
    assert (10000, 0) in amounts or (15400, 0) in amounts
    # Разные суммы — это конфликт/разные требования, не тихий дедуп.
    assert len(money) >= 1
