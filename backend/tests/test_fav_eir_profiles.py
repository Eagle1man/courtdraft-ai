"""Профили событий FAV: правила сравнения и обязательных полей.

Профиль — это конфигурация линковки. Ошибка в профиле даёт тихо неверную
склейку, поэтому тесты фиксируют не только состав, но и запреты валидации.
"""

from __future__ import annotations

import pytest

from app.fav.eir_profiles import (
    EirProfile,
    get_profile,
    load_profiles,
    validate_profiles,
)


def _profile(**overrides: object) -> EirProfile:
    data: dict[str, object] = {
        "event_type": "TEST",
        "required_fields": [],
        "date_policy": "EXACT",
        "tolerance_days": 0,
        "amount_policy": "NONE",
        "composite_allowed": True,
    }
    data.update(overrides)
    return EirProfile.model_validate(data)


def test_load_profiles_reads_all_seven_profiles() -> None:
    profiles = load_profiles()

    assert set(profiles) == {
        "PAYMENT",
        "CONTRACT",
        "DELIVERY",
        "HEARING",
        "COURT_ACT",
        "DAMAGE",
        "UNKNOWN_EVENT_TYPE",
    }


def test_payment_profile_uses_rounded_amount_policy() -> None:
    assert get_profile("PAYMENT").amount_policy == "ROUNDED"


def test_delivery_profile_has_three_day_tolerance() -> None:
    profile = get_profile("DELIVERY")

    assert profile.date_policy == "TOLERANCE_DAYS"
    assert profile.tolerance_days == 3


def test_unknown_profile_name_falls_back_to_unknown_event_type() -> None:
    profile = get_profile("НЕТ_ТАКОГО")

    assert profile.event_type == "UNKNOWN_EVENT_TYPE"


def test_validate_profiles_rejects_negative_tolerance_days() -> None:
    profiles = {"BAD": _profile(tolerance_days=-1)}

    with pytest.raises(ValueError, match="tolerance_days"):
        validate_profiles(profiles)


def test_validate_profiles_rejects_tolerance_for_exact_policy() -> None:
    profiles = {"BAD": _profile(date_policy="EXACT", tolerance_days=2)}

    with pytest.raises(ValueError, match="TOLERANCE_DAYS"):
        validate_profiles(profiles)


def test_validate_profiles_rejects_unknown_required_field() -> None:
    profiles = {"BAD": _profile(required_fields=["amount", "currency"])}

    with pytest.raises(ValueError, match="required_fields"):
        validate_profiles(profiles)


def test_default_json_parses_and_passes_validation() -> None:
    profiles = load_profiles()

    validate_profiles(profiles)
    assert all(isinstance(profile, EirProfile) for profile in profiles.values())
