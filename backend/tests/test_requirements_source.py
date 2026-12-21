"""Источник требования берётся из документа, а не литералом."""

from __future__ import annotations

from app.agents.evidence_pack import EvidenceItem, EvidencePack
from app.drafting.requirements import extract_requirements


def test_prepaid_claims_take_source_from_item() -> None:
    pack = EvidencePack(
        items=[
            EvidenceItem(
                category="claims",
                text=(
                    "Прошу взыскать переплату пенсии 5000 руб. и федеральную "
                    "социальную доплату 3000 руб."
                ),
                source_document="09_extra_claim.txt",
                source_type="иск",
                order=1,
            )
        ],
    )
    money, _others, _unrecognised = extract_requirements(pack)
    claims = {claim.basis: claim for claim in money}

    assert "переплата пенсии" in claims
    assert claims["переплата пенсии"].source == "09_extra_claim.txt"
    assert claims["федеральная социальная доплата"].source == "09_extra_claim.txt"
