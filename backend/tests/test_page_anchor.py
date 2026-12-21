"""Тесты для детерминированного разрешения page anchors."""

from __future__ import annotations

from app.services.page_anchor import (
    PageAnchor,
    PageInput,
    resolve_page_anchor,
    resolve_page_anchors,
)


class TestResolvePageAnchorSinglePage:
    def test_resolves_range_inside_single_page(self) -> None:
        pages = [PageInput(page_number=1, text="abcdefghij", char_start=100, char_end=110)]

        anchor = resolve_page_anchor(pages, 102, 107)

        assert anchor == PageAnchor(
            page_number=1,
            page_char_start=100,
            page_char_end=110,
            local_start=2,
            local_end=7,
        )

    def test_resolves_with_derived_contiguous_offsets(self) -> None:
        # Когда глобальные offsets не заданы, модуль вычисляет их последовательно.
        pages = [
            PageInput(page_number=1, text="aaaa"),
            PageInput(page_number=2, text="bbbbbb"),
        ]

        anchor = resolve_page_anchor(pages, 5, 8)

        assert anchor == PageAnchor(
            page_number=2,
            page_char_start=4,
            page_char_end=10,
            local_start=1,
            local_end=4,
        )


class TestResolvePageAnchorBoundary:
    def test_range_end_at_page_boundary_stays_on_page(self) -> None:
        pages = [
            PageInput(page_number=1, text="abcd", char_start=0, char_end=4),
            PageInput(page_number=2, text="efgh", char_start=4, char_end=8),
        ]

        anchor = resolve_page_anchor(pages, 2, 4)

        assert anchor == PageAnchor(
            page_number=1,
            page_char_start=0,
            page_char_end=4,
            local_start=2,
            local_end=4,
        )

    def test_range_start_at_page_boundary_uses_next_page(self) -> None:
        pages = [
            PageInput(page_number=1, text="abcd", char_start=0, char_end=4),
            PageInput(page_number=2, text="efgh", char_start=4, char_end=8),
        ]

        anchor = resolve_page_anchor(pages, 4, 6)

        assert anchor == PageAnchor(
            page_number=2,
            page_char_start=4,
            page_char_end=8,
            local_start=0,
            local_end=2,
        )

    def test_empty_range_at_boundary_is_resolved(self) -> None:
        pages = [
            PageInput(page_number=1, text="abcd", char_start=0, char_end=4),
            PageInput(page_number=2, text="efgh", char_start=4, char_end=8),
        ]

        resolution = resolve_page_anchors(pages, 4, 4)

        assert resolution.status == "resolved"
        assert resolution.reason == "ok"
        # Граница принадлежит обеим страницам как допустимая точка; primary — первая по порядку.
        assert resolution.primary == PageAnchor(
            page_number=1,
            page_char_start=0,
            page_char_end=4,
            local_start=4,
            local_end=4,
        )
        assert resolution.anchors[1] == PageAnchor(
            page_number=2,
            page_char_start=4,
            page_char_end=8,
            local_start=0,
            local_end=0,
        )


class TestResolvePageAnchorMultiPage:
    def test_returns_primary_anchor_and_full_list(self) -> None:
        pages = [
            PageInput(page_number=10, text="hello", char_start=0, char_end=5),
            PageInput(page_number=11, text="world", char_start=5, char_end=10),
        ]

        resolution = resolve_page_anchors(pages, 3, 8)
        primary = resolve_page_anchor(pages, 3, 8)

        assert resolution.status == "resolved"
        assert resolution.reason == "ok"
        assert resolution.anchors == [
            PageAnchor(
                page_number=10,
                page_char_start=0,
                page_char_end=5,
                local_start=3,
                local_end=5,
            ),
            PageAnchor(
                page_number=11,
                page_char_start=5,
                page_char_end=10,
                local_start=0,
                local_end=3,
            ),
        ]
        assert primary == resolution.anchors[0]

    def test_partial_coverage_returns_reason_and_no_primary(self) -> None:
        # Между страницами разрыв [5, 7) — диапазон покрыть нельзя.
        pages = [
            PageInput(page_number=1, text="abcde", char_start=0, char_end=5),
            PageInput(page_number=2, text="hi", char_start=7, char_end=9),
        ]

        resolution = resolve_page_anchors(pages, 3, 8)

        assert resolution.status == "partial"
        assert resolution.reason in {"range_not_fully_covered", "range_has_gap"}
        assert resolve_page_anchor(pages, 3, 8) is None
        assert [anchor.page_number for anchor in resolution.anchors] == [1, 2]


class TestResolvePageAnchorEmptyPages:
    def test_empty_pages_do_not_break_resolution(self) -> None:
        pages = [
            PageInput(page_number=1, text="", char_start=0, char_end=0),
            PageInput(page_number=2, text="data", char_start=0, char_end=4),
            PageInput(page_number=3, text="", char_start=4, char_end=4),
        ]

        anchor = resolve_page_anchor(pages, 1, 3)

        assert anchor == PageAnchor(
            page_number=2,
            page_char_start=0,
            page_char_end=4,
            local_start=1,
            local_end=3,
        )

    def test_no_pages_returns_clear_reason(self) -> None:
        resolution = resolve_page_anchors([], 0, 1)

        assert resolution.status == "unresolved"
        assert resolution.reason == "no_pages"
        assert resolution.primary is None
        assert resolve_page_anchor([], 0, 1) is None


class TestResolvePageAnchorOutOfRange:
    def test_out_of_range_returns_none_and_reason(self) -> None:
        pages = [PageInput(page_number=3, text="abc", char_start=10, char_end=13)]

        resolution = resolve_page_anchors(pages, 0, 2)

        assert resolution.status == "unresolved"
        assert resolution.reason == "out_of_range"
        assert resolve_page_anchor(pages, 0, 2) is None

    def test_reversed_range_is_rejected(self) -> None:
        pages = [PageInput(page_number=1, text="abc", char_start=0, char_end=3)]

        resolution = resolve_page_anchors(pages, 2, 1)

        assert resolution.status == "unresolved"
        assert resolution.reason == "reversed_range"
        assert resolve_page_anchor(pages, 2, 1) is None


class TestResolvePageAnchorUnicode:
    def test_unicode_offsets_use_python_text_indices(self) -> None:
        text = "A😀Bé"  # индексы: A(0) 😀(1) B(2) é(3)
        pages = [PageInput(page_number=7, text=text, char_start=50, char_end=54)]

        anchor = resolve_page_anchor(pages, 51, 53)

        assert anchor is not None
        assert anchor.local_start == 1
        assert anchor.local_end == 3
        assert text[anchor.local_start : anchor.local_end] == "😀B"

    def test_unicode_across_pages(self) -> None:
        pages = [
            PageInput(page_number=1, text="Прив", char_start=0, char_end=4),
            PageInput(page_number=2, text="ет🙂", char_start=4, char_end=7),
        ]

        resolution = resolve_page_anchors(pages, 3, 6)

        assert resolution.status == "resolved"
        assert resolution.anchors[0].local_start == 3
        assert resolution.anchors[0].local_end == 4
        assert resolution.anchors[1].local_start == 0
        assert resolution.anchors[1].local_end == 2


class TestResolvePageAnchorInvalidInput:
    def test_overlapping_pages_are_rejected(self) -> None:
        pages = [
            PageInput(page_number=1, text="abcd", char_start=0, char_end=4),
            PageInput(page_number=2, text="cdef", char_start=2, char_end=6),
        ]

        resolution = resolve_page_anchors(pages, 1, 2)

        assert resolution.status == "unresolved"
        assert resolution.reason.startswith("overlapping_page_ranges:")
        assert resolve_page_anchor(pages, 1, 2) is None

    def test_text_length_mismatch_is_rejected(self) -> None:
        pages = [PageInput(page_number=1, text="abc", char_start=0, char_end=10)]

        resolution = resolve_page_anchors(pages, 0, 1)

        assert resolution.status == "unresolved"
        assert resolution.reason.startswith("page_text_length_mismatch:")
        assert resolve_page_anchor(pages, 0, 1) is None

    def test_mixed_offset_modes_are_rejected(self) -> None:
        pages = [
            PageInput(page_number=1, text="abc", char_start=0, char_end=3),
            PageInput(page_number=2, text="def"),
        ]

        resolution = resolve_page_anchors(pages, 0, 1)

        assert resolution.status == "unresolved"
        assert resolution.reason == "mixed_page_offset_modes"
