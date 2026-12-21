"""Разрешение глобальных char offsets в page anchors.

Детерминированный модуль: не обращается к БД, не угадывает страницы и offsets.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class PageInput:
    """Страница документа для разрешения anchor.

    ``char_start``/``char_end`` — глобальные offsets в versioned document text
    (граница ``[char_start, char_end)``). Если offsets не заданы, они
    вычисляются последовательно из длин ``text`` в порядке списка; это
    корректно только когда список страниц представляет непрерывный документ
    без пропусков.
    """

    page_number: int
    text: str
    char_start: int | None = None
    char_end: int | None = None


@dataclass(frozen=True, slots=True)
class PageAnchor:
    """Результат привязки глобального диапазона к странице."""

    page_number: int
    page_char_start: int
    page_char_end: int
    local_start: int
    local_end: int


@dataclass(frozen=True, slots=True)
class PageAnchorResolution:
    """Детальный результат разрешения диапазона.

    ``status``:
    - ``resolved`` — диапазон полностью разрешён;
    - ``partial`` — разрешена только часть диапазона;
    - ``unresolved`` — разрешить не удалось.
    """

    anchors: list[PageAnchor]
    status: str
    reason: str

    @property
    def primary(self) -> PageAnchor | None:
        """Первый anchor диапазона (primary)."""
        return self.anchors[0] if self.anchors else None


@dataclass(frozen=True, slots=True)
class _NormalizedPage:
    page_number: int
    char_start: int
    char_end: int

    @property
    def length(self) -> int:
        return self.char_end - self.char_start


def _normalize_pages(pages: Sequence[PageInput]) -> tuple[list[_NormalizedPage], str | None]:
    """Проверяет страницы и возвращает нормализованные глобальные диапазоны."""
    normalized: list[_NormalizedPage] = []
    cursor = 0
    has_explicit = any(page.char_start is not None or page.char_end is not None for page in pages)

    for index, page in enumerate(pages):
        if not isinstance(page.page_number, int) or page.page_number < 1:
            return [], f"invalid_page_number_at_index:{index}"

        text = page.text
        if not isinstance(text, str):
            return [], f"invalid_page_text_at_index:{index}"

        start = page.char_start
        end = page.char_end

        if (start is None) != (end is None):
            return [], f"incomplete_page_offsets:page_number={page.page_number}"

        if start is None or end is None:
            if has_explicit:
                return [], "mixed_page_offset_modes"
            start = cursor
            end = cursor + len(text)
            cursor = end
        else:
            if start < 0 or end < start:
                return [], f"invalid_page_offsets:page_number={page.page_number}"
            expected_len = end - start
            actual_len = len(text)
            if expected_len != actual_len:
                return [], (
                    "page_text_length_mismatch:"
                    f"page_number={page.page_number}:expected={expected_len}:actual={actual_len}"
                )

        normalized.append(
            _NormalizedPage(
                page_number=page.page_number,
                char_start=start,
                char_end=end,
            )
        )

    # Проверяем пересечения. Разрывы допустимы, пустые страницы допустимы.
    ordered = sorted(
        normalized,
        key=lambda item: (item.char_start, item.char_end, item.page_number),
    )
    previous: _NormalizedPage | None = None
    for item in ordered:
        if previous is None:
            previous = item
            continue
        # Нулевой диапазон в точке границы не считается пересечением.
        if item.char_start < previous.char_end and previous.length > 0 and item.length > 0:
            return [], (
                "overlapping_page_ranges:"
                f"page_number={previous.page_number}:next_page_number={item.page_number}"
            )
        previous = item

    return ordered, None


def _validate_range(char_start: int, char_end: int) -> str | None:
    if not isinstance(char_start, int) or not isinstance(char_end, int):
        return "invalid_range_type"
    if char_start < 0 or char_end < 0:
        return "negative_offset"
    if char_end < char_start:
        return "reversed_range"
    return None


def _anchor_for_page(page: _NormalizedPage, char_start: int, char_end: int) -> PageAnchor | None:
    """Строит anchor для пересечения диапазона со страницей."""
    overlap_start = max(char_start, page.char_start)
    overlap_end = min(char_end, page.char_end)

    # Пустой диапазон разрешаем только в точной границе страницы.
    if char_start == char_end:
        if not (page.char_start <= char_start <= page.char_end):
            return None
        local = char_start - page.char_start
        return PageAnchor(
            page_number=page.page_number,
            page_char_start=page.char_start,
            page_char_end=page.char_end,
            local_start=local,
            local_end=local,
        )

    if overlap_start >= overlap_end:
        return None

    return PageAnchor(
        page_number=page.page_number,
        page_char_start=page.char_start,
        page_char_end=page.char_end,
        local_start=overlap_start - page.char_start,
        local_end=overlap_end - page.char_start,
    )


def resolve_page_anchors(
    pages: Sequence[PageInput],
    char_start: int,
    char_end: int,
) -> PageAnchorResolution:
    """Разрешает глобальный диапазон в список page anchors.

    Возвращает понятную причину в ``reason`` когда разрешение невозможно.
    Offsets не выдумываются: при неконсистентных/неполных входных данных
    результат будет ``unresolved``.
    """
    range_error = _validate_range(char_start, char_end)
    if range_error is not None:
        return PageAnchorResolution(anchors=[], status="unresolved", reason=range_error)

    normalized, pages_error = _normalize_pages(pages)
    if pages_error is not None:
        return PageAnchorResolution(anchors=[], status="unresolved", reason=pages_error)
    if not normalized:
        return PageAnchorResolution(anchors=[], status="unresolved", reason="no_pages")

    anchors: list[PageAnchor] = []
    for page in normalized:
        anchor = _anchor_for_page(page, char_start, char_end)
        if anchor is not None:
            anchors.append(anchor)

    if not anchors:
        return PageAnchorResolution(anchors=[], status="unresolved", reason="out_of_range")

    covered_start = anchors[0].page_char_start + anchors[0].local_start
    covered_end = anchors[-1].page_char_start + anchors[-1].local_end

    if char_start == char_end:
        return PageAnchorResolution(anchors=anchors, status="resolved", reason="ok")

    # Проверяем, что диапазон покрыт полностью без пропусков по страницам.
    if covered_start != char_start or covered_end != char_end:
        return PageAnchorResolution(
            anchors=anchors,
            status="partial",
            reason="range_not_fully_covered",
        )

    cursor = covered_start
    for anchor in anchors:
        anchor_global_start = anchor.page_char_start + anchor.local_start
        anchor_global_end = anchor.page_char_start + anchor.local_end
        if anchor_global_start != cursor:
            return PageAnchorResolution(
                anchors=anchors,
                status="partial",
                reason="range_has_gap",
            )
        cursor = anchor_global_end

    if cursor != char_end:
        return PageAnchorResolution(
            anchors=anchors,
            status="partial",
            reason="range_not_fully_covered",
        )

    return PageAnchorResolution(anchors=anchors, status="resolved", reason="ok")


def resolve_page_anchor(
    pages: Sequence[PageInput],
    char_start: int,
    char_end: int,
) -> PageAnchor | None:
    """Возвращает primary anchor для диапазона или ``None``.

    Primary — первая страница диапазона. Для multi-page диапазона используйте
    ``resolve_page_anchors``.
    """
    resolution = resolve_page_anchors(pages, char_start, char_end)
    if resolution.status != "resolved":
        return None
    return resolution.primary
