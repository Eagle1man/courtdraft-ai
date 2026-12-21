"""Тесты реестра источников и подсчёта независимости."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.fav.schema import DependencyKind, SourceDocument
from app.fav.sources import SourceRegistry

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)


def _source(
    source_id: str,
    *,
    dependency: DependencyKind = DependencyKind.INDEPENDENT,
    root_source_id: str | None = None,
) -> SourceDocument:
    return SourceDocument(
        source_id=source_id,
        case_id="c-1",
        case_family_id="fam-1",
        dependency=dependency,
        root_source_id=root_source_id,
        added_at=NOW,
    )


def test_add_and_get() -> None:
    registry = SourceRegistry()
    source = _source("s-1")

    registry.add(source)

    assert registry.get("s-1") == source


def test_add_duplicate_raises_value_error() -> None:
    registry = SourceRegistry()
    registry.add(_source("s-1"))

    with pytest.raises(ValueError, match="s-1"):
        registry.add(_source("s-1"))


def test_root_of_returns_self_for_root_source() -> None:
    registry = SourceRegistry()
    registry.add(_source("root", dependency=DependencyKind.INDEPENDENT))

    assert registry.root_of("root") == "root"


def test_root_of_follows_two_level_chain() -> None:
    registry = SourceRegistry()
    registry.add(_source("root"))
    registry.add(
        _source("mid", dependency=DependencyKind.DERIVED, root_source_id="root")
    )
    registry.add(
        _source("leaf", dependency=DependencyKind.DERIVED, root_source_id="mid")
    )

    assert registry.root_of("leaf") == "root"


def test_root_of_cycle_raises_value_error() -> None:
    registry = SourceRegistry()
    registry.add(_source("a", dependency=DependencyKind.DERIVED, root_source_id="b"))
    registry.add(_source("b", dependency=DependencyKind.DERIVED, root_source_id="a"))

    with pytest.raises(ValueError, match="[Цц]икл"):
        registry.root_of("a")


def test_independent_sources_keeps_only_independent() -> None:
    registry = SourceRegistry()
    registry.add(_source("s-ind", dependency=DependencyKind.INDEPENDENT))
    registry.add(
        _source("s-der", dependency=DependencyKind.DERIVED, root_source_id="s-ind")
    )
    registry.add(
        _source(
            "s-part",
            dependency=DependencyKind.PARTIALLY_DEPENDENT,
            root_source_id="s-ind",
        )
    )
    registry.add(_source("s-unk", dependency=DependencyKind.UNKNOWN))

    assert registry.independent_sources(
        ["s-ind", "s-der", "s-part", "s-unk"]
    ) == ["s-ind"]


def test_derived_from_same_root_does_not_increase_independent_count() -> None:
    registry = SourceRegistry()
    registry.add(_source("root"))
    registry.add(
        _source("copy-a", dependency=DependencyKind.DERIVED, root_source_id="root")
    )
    registry.add(
        _source("copy-b", dependency=DependencyKind.DERIVED, root_source_id="root")
    )

    assert registry.independent_count(["copy-a", "copy-b"]) == 0
    assert registry.independent_count(["root", "copy-a", "copy-b"]) == 1


def test_result_is_sorted_by_source_id() -> None:
    registry = SourceRegistry()
    registry.add(_source("s-10"))
    registry.add(_source("s-02"))
    registry.add(_source("s-01"))

    assert registry.independent_sources(["s-10", "s-02", "s-01"]) == [
        "s-01",
        "s-02",
        "s-10",
    ]


def test_unknown_source_id_raises_key_error() -> None:
    registry = SourceRegistry()

    with pytest.raises(KeyError, match="missing"):
        registry.get("missing")
