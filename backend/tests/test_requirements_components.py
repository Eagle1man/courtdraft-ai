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
            )
        )
    return pack


def test_multiple_amounts_in_one_sentence_split_into_claims() -> None:
    money, others, missed = extract_requirements(
        pack_with("Прошу взыскать 5000 руб. и 3000 руб.")
    )

    assert not others
    assert not missed
    amounts = sorted((claim.amount, claim.kopecks) for claim in money)
    assert amounts == [(3000, 0), (5000, 0)]
    bases = {claim.basis for claim in money}
    assert len(bases) == 2
    assert all(basis for basis in bases)


def test_amount_in_neighbor_sentence_same_paragraph_is_picked_up() -> None:
    money, _others, missed = extract_requirements(
        pack_with("Прошу взыскать задолженность по договору. В размере 5000 рублей.")
    )

    assert not missed
    assert len(money) == 1
    assert money[0].basis == "задолженность по договору"
    assert money[0].amount == 5000
    assert money[0].kopecks == 0
