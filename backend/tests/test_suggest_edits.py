"""Детерминированные варианны редактирования без языковой модели."""

from __future__ import annotations

import pytest

from app.drafting.suggest_edits import GapSpot, suggest_variants


@pytest.mark.asyncio
async def test_missing_provider_returns_five_fallbacks() -> None:
    spot = GapSpot(
        spot_id="spot-1",
        start=0,
        end=1,
        original="[требует проверки]",
        section="facts",
        reason="источник не указан",
        context="Факт требует подтверждения.",
    )

    variants = await suggest_variants(
        spot,
        [{"document": "doc.txt", "quote": "подтверждённый фрагмент"}],
        None,
        "claim",
        use_llm=True,
    )

    assert len(variants) == 5
    assert all("[требует проверки]" in item for item in variants[:2])
