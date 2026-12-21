"""Тест: ссылка «вышеуказанные денежные суммы» подтягивает сумму из предыдущих items."""

from __future__ import annotations

from app.agents.evidence_pack import EvidenceItem, EvidencePack
from app.drafting.requirements import extract_requirements


def test_above_sums_uses_previous_same_document_item() -> None:
    pack = EvidencePack(
        items=[
            EvidenceItem(
                category="claims",
                text="Задолженность составляет 457 руб. 84 коп.",
                source_document="01_claim.txt",
                source_type="CLAIM",
                order=1,
            ),
            EvidenceItem(
                category="claims",
                text="Прошу взыскать вышеуказанные денежные суммы.",
                source_document="01_claim.txt",
                source_type="CLAIM",
                order=2,
            ),
        ],
    )

    money, _others, _unrecognised = extract_requirements(pack)

    assert any(
        claim.amount == 457 and claim.kopecks == 84 and claim.source == "01_claim.txt"
        for claim in money
    ), money


def test_above_sums_does_not_cross_document_boundary() -> None:
    pack = EvidencePack(
        items=[
            EvidenceItem(
                category="claims",
                text="Задолженность составляет 457 руб. 84 коп.",
                source_document="02_other.txt",
                source_type="CLAIM",
                order=1,
            ),
            EvidenceItem(
                category="claims",
                text="Прошу взыскать вышеуказанные денежные суммы.",
                source_document="01_claim.txt",
                source_type="CLAIM",
                order=2,
            ),
        ],
    )

    money, _others, _unrecognised = extract_requirements(pack)

    assert not any(
        claim.amount == 457 and claim.kopecks == 84
        for claim in money
    ), money
