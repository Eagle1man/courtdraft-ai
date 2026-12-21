from __future__ import annotations

import pytest

from app.drafting.inflection import to_genitive, to_instrumental
from app.drafting.morphology import decline_full_name, name_variants


@pytest.mark.parametrize(
    ("name", "case", "expected"),
    [
        ("Смирнова Ольга Викторовна", "genitive", "Смирновой Ольги Викторовны"),
        (
            "Смирнова Ольга Викторовна",
            "instrumental",
            "Смирновой Ольгой Викторовной",
        ),
        ("Кузнецов Андрей Павлович", "genitive", "Кузнецова Андрея Павловича"),
        (
            "Кузнецов Андрей Павлович",
            "instrumental",
            "Кузнецовым Андреем Павловичем",
        ),
    ],
)
def test_decline_full_name(name: str, case: str, expected: str) -> None:
    result = decline_full_name(name, case)
    assert result.status == "derived"
    assert result.value == expected


def test_organization_and_incomplete_name_are_not_guessed() -> None:
    assert decline_full_name('ООО «Ромашка»', "genitive").status == "unsupported"
    assert decline_full_name("Иванов Иван", "genitive").status == "unsupported"


def test_legacy_inflection_keeps_fallback_and_new_case_is_available() -> None:
    assert (
        to_instrumental("Кузнецов Андрей Павлович")
        == "Кузнецовым Андреем Павловичем"
    )
    assert to_genitive('ООО «Ромашка»') == 'ООО «Ромашка»'


def test_name_variants_include_all_confirmed_cases() -> None:
    variants = name_variants("Смирнова Ольга Викторовна")
    assert "Смирнова Ольга Викторовна" in variants
    assert "Смирновой Ольги Викторовны" in variants
    assert "Смирновой Ольгой Викторовной" in variants
