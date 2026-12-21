from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

from app.passport_ai.assembler import derive_missing
from app.passport_ai.models import FactCandidate, FactStatus, Locator


def test_passport_declension_is_derived_from_confirmed_name() -> None:
    field_map = json.loads(
        (Path(__file__).parents[2] / "artifacts" / "passport" / "field_map.json").read_text(
            "utf-8"
        )
    )
    locator = Locator(document_id="doc-1", filename="card.docx")
    plaintiff = FactCandidate(
        id="p1",
        role="plaintiff_name",
        value_raw="Смирнова Ольга Викторовна",
        value_norm="Смирнова Ольга Викторовна",
        quote="Смирнова Ольга Викторовна",
        locator=locator,
        status=FactStatus.SUPPORTED,
    )
    defendant = FactCandidate(
        id="d1",
        role="defendant_name",
        value_raw="Кузнецов Андрей Павлович",
        value_norm="Кузнецов Андрей Павлович",
        quote="Кузнецов Андрей Павлович",
        locator=locator,
        status=FactStatus.SUPPORTED,
    )

    derived = derive_missing(
        {"plaintiff_name": plaintiff, "defendant_name": defendant},
        field_map["fields"],
        field_map,
    )

    assert derived["plaintiff_genitive"].value_norm == "Смирновой Ольги Викторовны"
    assert (
        derived["plaintiff_instrumental"].value_norm
        == "Смирновой Ольгой Викторовной"
    )
    assert derived["defendant_genitive"].value_norm == "Кузнецова Андрея Павловича"
    assert (
        derived["defendant_instrumental"].value_norm
        == "Кузнецовым Андреем Павловичем"
    )
    assert all(item.status == FactStatus.DERIVED for item in derived.values())
    assert derived["plaintiff_genitive"].source_fact_ids == ["p1"]
    assert derived["defendant_genitive"].source_fact_ids == ["d1"]


def test_unreviewed_and_ambiguous_names_do_not_become_derived() -> None:
    field_map = json.loads(
        (Path(__file__).parents[2] / "artifacts" / "passport" / "field_map.json").read_text(
            "utf-8"
        )
    )
    locator = Locator(document_id="doc-1", filename="card.docx")
    unreviewed = FactCandidate(
        role="plaintiff_name",
        value_raw="Смирнова Ольга Викторовна",
        value_norm="Смирнова Ольга Викторовна",
        quote="Смирнова Ольга Викторовна",
        locator=locator,
        status=FactStatus.NEEDS_REVIEW,
    )
    ambiguous = FactCandidate(
        id="amb1",
        role="defendant_name",
        value_raw="Иванов Абдал Иванович",
        value_norm="Иванов Абдал Иванович",
        quote="Иванов Абдал Иванович",
        locator=locator,
        status=FactStatus.SUPPORTED,
    )

    derived = derive_missing(
        {"plaintiff_name": unreviewed, "defendant_name": ambiguous},
        field_map["fields"],
        field_map,
    )

    assert "plaintiff_genitive" not in derived
    assert derived["defendant_genitive"].status == FactStatus.AMBIGUOUS
    assert derived["defendant_genitive"].value_norm is None
    assert derived["defendant_genitive"].source_fact_ids == ["amb1"]


def test_derived_values_require_confirmed_sources() -> None:
    field_map = json.loads(
        (Path(__file__).parents[2] / "artifacts" / "passport" / "field_map.json").read_text(
            "utf-8"
        )
    )
    locator = Locator(document_id="doc-1", filename="card.docx")
    loan = FactCandidate(
        role="obligation_amount",
        value_raw="250 000",
        value_norm=Decimal("250000"),
        quote="250 000",
        locator=locator,
        status=FactStatus.NEEDS_REVIEW,
    )
    repaid = FactCandidate(
        role="paid_amount",
        value_raw="50 000",
        value_norm=Decimal("50000"),
        quote="50 000",
        locator=locator,
        status=FactStatus.NEEDS_REVIEW,
    )

    derived = derive_missing(
        {"obligation_amount": loan, "paid_amount": repaid},
        field_map["fields"],
        field_map,
    )
    for role in ("debt_amount", "interest_base", "claim_amount", "claim_total"):
        assert role not in derived
