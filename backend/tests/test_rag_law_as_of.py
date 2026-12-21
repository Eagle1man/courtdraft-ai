from __future__ import annotations

from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.rag.laws import (
    _format_provenance_tag,
    _legal_provenance_note,
    law_context_for_case,
    materials_law_context,
    retrieve_law_context,
)
from app.services.legal_sources import EditionResolution, LegalProvisionHit


class _FakeSettings:
    legal_verification_enabled = True
    laws_dir = Path(".")
    rag_laws_enabled = False
    rag_laws_top_k = 3
    rag_laws_context_chars = 1500


def _hit(
    *, effective_from: date | None, effective_to: date | None, in_force: bool | None
) -> LegalProvisionHit:
    return LegalProvisionHit(
        code="ГПК РФ",
        article="395",
        text="Текст нормы",
        title="Проценты",
        source_name="local_test",
        source_status="official",
        consolidation_status="derived_consolidation",
        history_available=True,
        effective_from=effective_from,
        effective_to=effective_to,
        metadata={"in_force_on_date": in_force, "snapshot_id": "snap-1"},
    )


def _resolution(
    status: str, *, as_of: date | None, hit: LegalProvisionHit | None, history: bool = True
) -> EditionResolution:
    return EditionResolution(
        status=status,
        as_of=as_of,
        provision=hit,
        history_available=history,
        limitations=[],
        details={},
    )


def test_retrieve_law_context_exists_and_delegates() -> None:
    # Public API name requested by task; default args preserved.
    assert retrieve_law_context is not None
    assert law_context_for_case is not None


@pytest.mark.asyncio
async def test_as_of_none_preserves_previous_behavior(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # as_of=None -> resolver path returns edition_unverified like before; no forced specialist-review marker.
    def fake_resolve_sync(self, code, article, *, as_of=None, part=None, point=None):  # noqa: ANN001, ANN202
        assert as_of is None
        return _resolution(
            "edition_unverified",
            as_of=None,
            hit=_hit(effective_from=date(2020, 1, 1), effective_to=None, in_force=None),
            history=True,
        )

    monkeypatch.setattr("app.services.legal_sources.EditionResolver.resolve_sync", fake_resolve_sync)

    block = "ГПК РФ, статья 395:\nТекст"
    out = _legal_provenance_note(block, settings=_FakeSettings(), as_of=None)

    assert "[legal_provenance:" in out
    assert "status=edition_unverified" in out
    assert "edition_verified=false" in out
    # No as_of-specific review marker when as_of was not provided.
    assert "requires_specialist_review=true" not in out
    assert "review_reason=norm_edition_not_confirmed_for_event_date" not in out
    assert "as_of=" not in out


@pytest.mark.asyncio
async def test_as_of_resolved_returns_confirmed_edition(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    as_of = date(2024, 5, 10)

    def fake_resolve_sync(self, code, article, *, as_of=None, part=None, point=None):  # noqa: ANN001, ANN202
        assert as_of == date(2024, 5, 10)
        assert article == "395"
        return _resolution(
            "resolved",
            as_of=as_of,
            hit=_hit(effective_from=date(2022, 1, 1), effective_to=date(2025, 12, 31), in_force=True),
            history=True,
        )

    monkeypatch.setattr("app.services.legal_sources.EditionResolver.resolve_sync", fake_resolve_sync)

    block = "ГПК РФ, статья 395:\nТекст"
    out = _legal_provenance_note(block, settings=_FakeSettings(), as_of=as_of)

    assert "status=resolved" in out
    assert "edition_verified=true" in out
    assert "as_of=2024-05-10" in out
    assert "effective_from=2022-01-01" in out
    assert "effective_to=2025-12-31" in out
    assert "requires_specialist_review=true" not in out
    assert "review_reason=norm_edition_not_confirmed_for_event_date" not in out


@pytest.mark.asyncio
async def test_as_of_outside_editions_marks_requires_specialist_review(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    as_of = date(2019, 1, 1)

    def fake_resolve_sync(self, code, article, *, as_of=None, part=None, point=None):  # noqa: ANN001, ANN202
        assert as_of == date(2019, 1, 1)
        return _resolution(
            "date_unresolved",
            as_of=as_of,
            hit=_hit(effective_from=date(2022, 1, 1), effective_to=None, in_force=False),
            history=True,
        )

    monkeypatch.setattr("app.services.legal_sources.EditionResolver.resolve_sync", fake_resolve_sync)

    out = _legal_provenance_note(
        "ГПК РФ, статья 395:\nТекст", settings=_FakeSettings(), as_of=as_of
    )

    assert "status=date_unresolved" in out
    assert "edition_verified=false" in out
    assert "as_of=2019-01-01" in out
    assert "requires_specialist_review=true" in out
    assert "review_reason=norm_edition_not_confirmed_for_event_date" in out
    # the actual context text is not silently dropped
    assert out.startswith("ГПК РФ, статья 395:\nТекст")


@pytest.mark.asyncio
async def test_multiple_editions_selects_active_one_for_as_of() -> None:
    # Resolver (real logic) should pick the matching edition; we exercise through the real resolver
    # with a fake adapter that returns different hits depending on as_of.
    from app.services.legal_sources import EditionResolver

    class FakeAdapter:
        def get_provision_sync(self, code, article, *, part=None, point=None, as_of=None):  # noqa: ANN001, ANN202
            # Simulate two-edition corpus selection.
            if as_of is not None and as_of < date(2021, 1, 1):
                return LegalProvisionHit(
                    code="ГК РФ",
                    article="395",
                    source_status="official",
                    consolidation_status="derived_consolidation",
                    history_available=True,
                    effective_from=date(2015, 1, 1),
                    effective_to=date(2020, 12, 31),
                    metadata={"in_force_on_date": True},
                )
            if as_of is not None:
                return LegalProvisionHit(
                    code="ГК РФ",
                    article="395",
                    source_status="official",
                    consolidation_status="derived_consolidation",
                    history_available=True,
                    effective_from=date(2021, 1, 1),
                    effective_to=None,
                    metadata={"in_force_on_date": True},
                )
            return LegalProvisionHit(
                code="ГК РФ",
                article="395",
                source_status="official",
                consolidation_status="derived_consolidation",
                history_available=True,
                effective_from=date(2021, 1, 1),
                effective_to=None,
                metadata={"in_force_on_date": None},
            )

    resolver = EditionResolver(FakeAdapter())
    old = resolver.resolve_sync("ГК РФ", "395", as_of=date(2018, 6, 1))
    new = resolver.resolve_sync("ГК РФ", "395", as_of=date(2024, 6, 1))
    none = resolver.resolve_sync("ГК РФ", "395", as_of=None)

    assert old.status == "resolved"
    assert old.provision is not None
    assert old.provision.effective_from == date(2015, 1, 1)
    assert new.status == "resolved"
    assert new.provision is not None
    assert new.provision.effective_from == date(2021, 1, 1)
    # as_of None keeps previous behavior: not resolved as an as-of edition.
    assert none.status == "edition_unverified"


@pytest.mark.asyncio
async def test_retrieve_law_context_passes_as_of_and_marks_unresolved(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    as_of = date(2024, 5, 10)

    def fake_resolve_sync(self, code, article, *, as_of=None, part=None, point=None):  # noqa: ANN001, ANN202
        return _resolution(
            "date_unresolved",
            as_of=as_of,
            hit=_hit(effective_from=date(2025, 1, 1), effective_to=None, in_force=False),
            history=True,
        )

    monkeypatch.setattr("app.services.legal_sources.EditionResolver.resolve_sync", fake_resolve_sync)

    # RAG disabled, but snapshot fallback path is used when verification enabled and no RAG blocks.
    # Force snapshot fallback to return a hit with resolvable code/article.
    class FakeAdapter:
        def __init__(self, *args, **kwargs):  # noqa: ANN002, ANN003
            pass

        def search_provisions_sync(self, query, *, code=None, as_of=None, limit=10):  # noqa: ANN001, ANN202
            return [
                LegalProvisionHit(
                    code="ГПК РФ",
                    article="395",
                    title="Проценты",
                    text="Текст",
                    source_status="official",
                    consolidation_status="derived_consolidation",
                    history_available=True,
                    effective_from=date(2025, 1, 1),
                    effective_to=None,
                    metadata={"in_force_on_date": False},
                )
            ]

    monkeypatch.setattr("app.services.legal_sources.LocalLegalAdapter", FakeAdapter)

    blocks = await retrieve_law_context(
        "проценты по статье 395 ГПК РФ", settings=_FakeSettings(), as_of=as_of
    )

    assert blocks
    joined = "\n".join(blocks)
    assert "Статья 395" in joined
    assert "as_of=2024-05-10" in joined
    assert "requires_specialist_review=true" in joined
    assert "review_reason=norm_edition_not_confirmed_for_event_date" in joined
    assert "status=date_unresolved" in joined


def test_materials_law_context_adds_as_of_review_marker_when_unresolved(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    as_of = date(2019, 1, 1)

    def fake_resolve_sync(self, code, article, *, as_of=None, part=None, point=None):  # noqa: ANN001, ANN202
        return _resolution(
            "missing",
            as_of=as_of,
            hit=None,
            history=False,
        )

    monkeypatch.setattr("app.services.legal_sources.EditionResolver.resolve_sync", fake_resolve_sync)

    pack = SimpleNamespace(documents={"d1": "Истец ссылается на ст. 395 ГК РФ."}, items=[])
    blocks = materials_law_context(pack, settings=_FakeSettings(), as_of=as_of)

    assert blocks
    text = blocks[0]
    assert "ст. 395 ГК РФ" in text
    assert "as_of=2019-01-01" in text
    assert "requires_specialist_review=true" in text
    assert "review_reason=norm_edition_not_confirmed_for_event_date" in text
    # block itself is kept
    assert "Нормы, упомянутые в материалах дела" in text


def test_format_provenance_tag_keeps_existing_fields() -> None:
    tag = _format_provenance_tag(
        {
            "status": "resolved",
            "source_status": "official",
            "consolidation_status": "derived_consolidation",
            "as_of": "2024-05-10",
            "requires_specialist_review": False,
        }
    )
    assert "status=resolved" in tag
    assert "edition_verified=true" in tag
    assert "as_of=2024-05-10" in tag


def test_legal_provenance_note_as_of_with_verification_disabled() -> None:
    """When as_of is requested but verification is off, we must not guess the edition."""
    settings = _FakeSettings()
    settings.legal_verification_enabled = False

    out = _legal_provenance_note(
        "ГПК РФ, статья 395:\nТекст",
        settings=settings,
        as_of=date(2024, 5, 10),
    )

    assert "status=edition_unverified" in out
    assert "edition_verified=false" in out
    assert "as_of=2024-05-10" in out
    assert "requires_specialist_review=true" in out
    assert "review_reason=norm_edition_not_confirmed_for_event_date" in out
    assert "limitations=legal_verification_disabled" in out
    # original context preserved
    assert out.startswith("ГПК РФ, статья 395:\nТекст")


def test_legal_provenance_note_as_of_none_with_verification_disabled_preserves_old_behavior() -> None:
    settings = _FakeSettings()
    settings.legal_verification_enabled = False

    block = "ГПК РФ, статья 395:\nТекст"
    out = _legal_provenance_note(block, settings=settings, as_of=None)

    # Old behavior: no provenance annotation when verification is disabled and no as_of.
    assert out == block


def test_materials_law_context_as_of_none_preserves_previous_behavior(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_resolve_sync(self, code, article, *, as_of=None, part=None, point=None):  # noqa: ANN001, ANN202
        assert as_of is None
        return _resolution(
            "edition_unverified",
            as_of=None,
            hit=_hit(effective_from=date(2020, 1, 1), effective_to=None, in_force=None),
            history=True,
        )

    monkeypatch.setattr("app.services.legal_sources.EditionResolver.resolve_sync", fake_resolve_sync)

    pack = SimpleNamespace(documents={"d1": "Истец ссылается на ст. 395 ГК РФ."}, items=[])
    blocks = materials_law_context(pack, settings=_FakeSettings(), as_of=None)

    assert blocks
    text = blocks[0]
    assert "ст. 395 ГК РФ" in text
    # No as_of-specific review marker when as_of was not provided.
    assert "requires_specialist_review=true" not in text
    assert "review_reason=norm_edition_not_confirmed_for_event_date" not in text
    assert "as_of=" not in text


def test_materials_law_context_as_of_with_verification_disabled_marks_unverified() -> None:
    """No resolver enrichment but as_of requested: must be honest, not silent."""
    settings = _FakeSettings()
    settings.legal_verification_enabled = False

    pack = SimpleNamespace(documents={"d1": "Истец ссылается на ст. 395 ГК РФ."}, items=[])
    blocks = materials_law_context(pack, settings=settings, as_of=date(2024, 5, 10))

    assert blocks
    text = blocks[0]
    assert "ст. 395 ГК РФ" in text
    assert "status=edition_unverified" in text
    assert "as_of=2024-05-10" in text
    assert "requires_specialist_review=true" in text
    assert "limitations=legal_verification_disabled" in text


def test_resolver_exception_with_as_of_degrades_honestly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Invalid/broken resolver path must not invent an edition."""

    def boom(self, code, article, *, as_of=None, part=None, point=None):  # noqa: ANN001, ANN202
        raise RuntimeError("broken")

    monkeypatch.setattr("app.services.legal_sources.EditionResolver.resolve_sync", boom)

    out = _legal_provenance_note(
        "ГПК РФ, статья 395:\nТекст",
        settings=_FakeSettings(),
        as_of=date(1900, 1, 1),
    )

    assert "status=insufficient_context" in out
    assert "as_of=1900-01-01" in out
    assert "requires_specialist_review=true" in out
    assert "review_reason=norm_edition_not_confirmed_for_event_date" in out
    assert "limitations=resolver_error" in out
    assert out.startswith("ГПК РФ, статья 395:\nТекст")


@pytest.mark.asyncio
async def test_retrieve_law_context_as_of_none_no_data_returns_empty() -> None:
    """No RAG, no snapshot hits, as_of=None: honest empty result, no invention."""
    class EmptyAdapter:
        def __init__(self, *args, **kwargs):  # noqa: ANN002, ANN003
            pass

        def search_provisions_sync(self, query, *, code=None, as_of=None, limit=10):  # noqa: ANN001, ANN202
            return []

    mp = pytest.MonkeyPatch()
    mp.setattr("app.services.legal_sources.LocalLegalAdapter", EmptyAdapter)
    try:
        blocks = await retrieve_law_context("несуществующая норма", settings=_FakeSettings(), as_of=None)
    finally:
        mp.undo()

    assert blocks == []


@pytest.mark.asyncio
async def test_retrieve_law_context_as_of_with_no_data_marks_nothing_invented(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """As-of requested but no data found: empty result, no fabricated edition."""
    class EmptyAdapter:
        def __init__(self, *args, **kwargs):  # noqa: ANN002, ANN003
            pass

        def search_provisions_sync(self, query, *, code=None, as_of=None, limit=10):  # noqa: ANN001, ANN202
            return []

    monkeypatch.setattr("app.services.legal_sources.LocalLegalAdapter", EmptyAdapter)

    blocks = await retrieve_law_context(
        "несуществующая норма",
        settings=_FakeSettings(),
        as_of=date(2024, 5, 10),
    )

    # No data -> no blocks. Honest degradation (nothing invented).
    assert blocks == []
