"""Fail-closed проверки разрешения редакции нормы по дате."""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest

from app.services.legal_sources import EditionResolver, LegalProvisionHit


class _StaticAdapter:
    """Возвращает заранее заданную норму без обращения к внешним источникам."""

    def __init__(self, hit: LegalProvisionHit) -> None:
        self.hit = hit

    def get_provision_sync(
        self,
        code: str,
        article: str,
        *,
        part: str | None = None,
        point: str | None = None,
        as_of: date | None = None,
    ) -> LegalProvisionHit:
        return self.hit

    async def get_provision(
        self,
        code: str,
        article: str,
        *,
        part: str | None = None,
        point: str | None = None,
        as_of: date | None = None,
    ) -> LegalProvisionHit:
        return self.hit

    async def search_provisions(
        self,
        query: str,
        *,
        code: str | None = None,
        as_of: date | None = None,
        limit: int = 10,
    ) -> list[LegalProvisionHit]:
        return []

    async def get_source_metadata(self, act_id: str | None = None) -> dict[str, Any]:
        return {}


def _derived_hit(
    metadata: dict[str, Any], *, source_status: str = "official_consolidated"
) -> LegalProvisionHit:
    return LegalProvisionHit(
        code="ГК",
        article="309",
        source_status=source_status,
        consolidation_status="derived_consolidation",
        history_available=True,
        metadata=metadata,
    )


@pytest.mark.parametrize("metadata", [{}, {"in_force_on_date": None}])
def test_history_does_not_confirm_date_without_explicit_metadata(
    metadata: dict[str, Any],
) -> None:
    """История и производная консолидация не заменяют проверку даты."""
    resolution = EditionResolver(_StaticAdapter(_derived_hit(metadata))).resolve_sync(
        "ГК", "309", as_of=date(2024, 1, 1)
    )

    assert resolution.status == "date_unresolved"
    assert resolution.details["in_force_on_date"] is None
    assert resolution.details["in_force_on_date"] is not True
    assert "in_force_on_date_not_confirmed" in resolution.limitations


def test_explicit_date_confirmation_resolves_derived_edition() -> None:
    """Явное True остаётся достаточным подтверждением при наличии истории."""
    resolution = EditionResolver(
        _StaticAdapter(_derived_hit({"in_force_on_date": True}))
    ).resolve_sync("ГК", "309", as_of=date(2024, 1, 1))

    assert resolution.status == "resolved"
    assert resolution.details["in_force_on_date"] is True


def test_secondary_derived_consolidation_with_in_force_true_is_not_resolved() -> None:
    """Точный сценарий ревью: производные данные не становятся официальной редакцией."""
    hit = _derived_hit(
        {"in_force_on_date": True}, source_status="secondary_dataset"
    )

    resolution = EditionResolver(_StaticAdapter(hit)).resolve_sync(
        "ГК", "309", as_of=date(2024, 1, 1)
    )

    assert resolution.status == "edition_unverified"
    assert resolution.details["source_status"] == "secondary_dataset"
    assert resolution.details["consolidation_status"] == "derived_consolidation"
    assert "official_source_required" in resolution.limitations


@pytest.mark.parametrize("consolidation_status", ["history_unverified", "secondary_dataset"])
def test_official_source_with_unverified_consolidation_is_not_resolved(
    consolidation_status: str,
) -> None:
    hit = LegalProvisionHit(
        code="ГК",
        article="309",
        source_status="official",
        consolidation_status=consolidation_status,
        history_available=True,
        metadata={"in_force_on_date": True},
    )

    resolution = EditionResolver(_StaticAdapter(hit)).resolve_sync(
        "ГК", "309", as_of=date(2024, 1, 1)
    )

    assert resolution.status == "edition_unverified"
    assert "consolidation_not_verified" in resolution.limitations


def test_explicit_not_in_force_remains_unresolved() -> None:
    """Явное False не должно превращаться в подтверждённую редакцию."""
    resolution = EditionResolver(
        _StaticAdapter(_derived_hit({"in_force_on_date": False}))
    ).resolve_sync("ГК", "309", as_of=date(2024, 1, 1))

    assert resolution.status == "date_unresolved"
    assert resolution.details["in_force_on_date"] is False
    assert "not_in_force_on_date" in resolution.limitations


def test_truthy_non_boolean_is_not_explicit_confirmation() -> None:
    """Строка или число не считаются булевым подтверждением действия нормы."""
    resolution = EditionResolver(
        _StaticAdapter(_derived_hit({"in_force_on_date": "confirmed"}))
    ).resolve_sync("ГК", "309", as_of=date(2024, 1, 1))

    assert resolution.status == "edition_unverified"
    assert resolution.details["in_force_on_date"] == "confirmed"
    assert resolution.details["in_force_on_date"] is not True
    assert "in_force_on_date_not_confirmed" in resolution.limitations


def test_missing_history_stays_unverified_even_with_explicit_true() -> None:
    """Подтверждение даты не отменяет отсутствие проверенной истории."""
    hit = LegalProvisionHit(
        code="ГК",
        article="309",
        consolidation_status="history_unverified",
        history_available=False,
        metadata={"in_force_on_date": True},
    )
    resolution = EditionResolver(_StaticAdapter(hit)).resolve_sync(
        "ГК", "309", as_of=date(2024, 1, 1)
    )

    assert resolution.status == "edition_unverified"
    assert resolution.details["in_force_on_date"] is True
