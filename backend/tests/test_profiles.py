"""Две версии продукта: profile civil/criminal в одной кодовой базе."""

from __future__ import annotations

from app.config import ProductProfile, Settings
from app.services.health_service import _base_components


class TestProductProfile:
    def test_default_is_civil(self) -> None:
        assert Settings().product_profile is ProductProfile.CIVIL

    def test_criminal_profile_value(self) -> None:
        cfg = Settings(product_profile=ProductProfile.CRIMINAL)
        assert cfg.product_profile.value == "criminal"

    def test_profile_in_health(self) -> None:
        components = _base_components(Settings())
        profile = [item for item in components if item.name == "Profile"]
        assert len(profile) == 1
        assert profile[0].detail == "civil"

    def test_criminal_flag_kept_for_backward_compatibility(self) -> None:
        cfg = Settings(product_profile=ProductProfile.CRIMINAL, criminal_enabled=False)
        assert cfg.product_profile is ProductProfile.CRIMINAL
        assert cfg.criminal_enabled is False
