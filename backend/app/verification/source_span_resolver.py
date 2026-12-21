"""Deterministic source-span resolver for evidence provenance.

The module locates a quote inside source text and returns confirmed offsets.
It performs no I/O, no DB access, and no LLM calls.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

MatchMethod = Literal["exact", "normalized"]

_QUOTE_MAP: dict[str, str] = {
    "\u00ab": '"',  # «
    "\u00bb": '"',  # »
    "\u201e": '"',  # „
    "\u201c": '"',  # “
    "\u201d": '"',  # ”
    "\u201f": '"',  # ‟
    "\u2033": '"',  # ″
    "\u2036": '"',  # ‶
    "\u275d": '"',  # ❝
    "\u275e": '"',  # ❞
    "\uff02": '"',  # fullwidth
    "'": "'",
    "\u2018": "'",  # ‘
    "\u2019": "'",  # ’
    "\u201a": "'",  # ‚
    "\u2032": "'",  # ′
    "\u2035": "'",  # ‵
    "\uff07": "'",  # fullwidth
}


@dataclass(frozen=True, slots=True)
class SpanCandidate:
    """A possible quote location in the searched text."""

    char_start: int
    char_end: int
    method: MatchMethod
    score: float


@dataclass(frozen=True, slots=True)
class SpanResolution:
    """Result of resolving a quote against source text."""

    found: bool
    char_start: int | None
    char_end: int | None
    page_number: int | None
    method: MatchMethod | None
    confidence: float
    reason: str
    candidates: tuple[SpanCandidate, ...] = field(default_factory=tuple)


@dataclass(frozen=True, slots=True)
class _NormChar:
    char: str
    orig_start: int
    orig_end: int


def _normalize_char(char: str) -> str:
    """Normalize a single character for soft matching."""
    mapped = _QUOTE_MAP.get(char, char)
    if mapped == "ё" or mapped == "Ё":
        mapped = "е" if mapped == "ё" else "Е"
    return mapped.casefold()


def _build_normalized(text: str) -> tuple[str, tuple[_NormChar, ...]]:
    """Build normalized text and a per-character map to original offsets.

    Whitespace runs are collapsed to a single space to make matching tolerant to
    line breaks and spacing differences. Each normalized character keeps the
    original offset range it represents, so a match can be mapped back without
    inventing offsets.
    """
    normalized: list[str] = []
    mapping: list[_NormChar] = []
    index = 0
    length = len(text)

    while index < length:
        current = text[index]
        if current.isspace():
            run_start = index
            index += 1
            while index < length and text[index].isspace():
                index += 1
            # Keep a single space unless this is a leading/trailing run that
            # becomes empty after outer trim; trimming is handled later.
            normalized.append(" ")
            mapping.append(_NormChar(" ", run_start, index))
            continue

        normalized_char = _normalize_char(current)
        normalized.append(normalized_char)
        mapping.append(_NormChar(normalized_char, index, index + 1))
        index += 1

    # Trim leading/trailing normalized spaces while preserving offset mapping.
    start = 0
    end = len(mapping)
    while start < end and mapping[start].char == " ":
        start += 1
    while end > start and mapping[end - 1].char == " ":
        end -= 1

    trimmed_mapping = tuple(mapping[start:end])
    return "".join(item.char for item in trimmed_mapping), trimmed_mapping


def _find_all(haystack: str, needle: str, *, start: int = 0) -> list[int]:
    positions: list[int] = []
    offset = max(0, start)
    step = max(1, len(needle))
    while True:
        found = haystack.find(needle, offset)
        if found < 0:
            return positions
        positions.append(found)
        offset = found + step


def _exact_candidates(source_text: str, quote: str, *, search_from: int) -> list[SpanCandidate]:
    positions = _find_all(source_text, quote, start=search_from)
    return [
        SpanCandidate(char_start=pos, char_end=pos + len(quote), method="exact", score=1.0)
        for pos in positions
    ]


def _normalized_candidates(
    source_text: str,
    quote: str,
    *,
    search_from: int,
) -> list[SpanCandidate]:
    norm_quote, _ = _build_normalized(quote)
    if not norm_quote:
        return []

    norm_source, mapping = _build_normalized(source_text)
    if not norm_source or not mapping:
        return []

    # Do not search before search_from: skip normalized chars whose original range
    # ends at or before search_from.
    min_norm_index = 0
    for idx, item in enumerate(mapping):
        if item.orig_start >= search_from:
            min_norm_index = idx
            break
    else:
        return []

    positions = _find_all(norm_source, norm_quote, start=min_norm_index)
    candidates: list[SpanCandidate] = []
    seen: set[tuple[int, int]] = set()
    for pos in positions:
        end_pos = pos + len(norm_quote) - 1
        if end_pos >= len(mapping):
            continue
        orig_start = mapping[pos].orig_start
        orig_end = mapping[end_pos].orig_end
        if orig_start < search_from:
            continue
        key = (orig_start, orig_end)
        if key in seen:
            continue
        seen.add(key)
        candidates.append(
            SpanCandidate(
                char_start=orig_start,
                char_end=orig_end,
                method="normalized",
                score=0.9,
            )
        )
    return candidates


def _resolution(
    *,
    found: bool,
    page_number: int | None,
    method: MatchMethod | None,
    confidence: float,
    reason: str,
    candidates: list[SpanCandidate],
    selected: SpanCandidate | None,
) -> SpanResolution:
    return SpanResolution(
        found=found,
        char_start=selected.char_start if selected is not None else None,
        char_end=selected.char_end if selected is not None else None,
        page_number=page_number,
        method=method,
        confidence=confidence,
        reason=reason,
        candidates=tuple(candidates),
    )


def _merge_candidates(
    exact: list[SpanCandidate],
    normalized: list[SpanCandidate],
) -> list[SpanCandidate]:
    """Merge candidates by location, preferring exact method metadata."""
    by_location: dict[tuple[int, int], SpanCandidate] = {}
    for candidate in normalized:
        by_location[(candidate.char_start, candidate.char_end)] = candidate
    for candidate in exact:
        by_location[(candidate.char_start, candidate.char_end)] = candidate
    return sorted(by_location.values(), key=lambda item: (item.char_start, item.char_end))


def resolve_span(
    source_text: str,
    quote: str,
    *,
    page_text: str | None = None,
    page_number: int | None = None,
    search_from: int = 0,
) -> SpanResolution:
    """Resolve a quote to a confirmed span.

    The function searches ``page_text`` when provided, otherwise ``source_text``.
    Offsets are returned relative to the searched text. For exact matches the
    invariant ``haystack[start:end] == quote`` holds. For normalized matches the
    returned range points to the original text location, but the original quote
    string is preserved by the caller and not rewritten here.
    """

    if not isinstance(source_text, str):
        raise TypeError("source_text must be a string")
    if not isinstance(quote, str):
        raise TypeError("quote must be a string")
    if search_from < 0:
        raise ValueError("search_from must not be negative")

    haystack = page_text if page_text is not None else source_text
    if haystack == "":
        return _resolution(
            found=False,
            page_number=page_number,
            method=None,
            confidence=0.0,
            reason="empty_source_text",
            candidates=[],
            selected=None,
        )
    if quote == "":
        return _resolution(
            found=False,
            page_number=page_number,
            method=None,
            confidence=0.0,
            reason="empty_quote",
            candidates=[],
            selected=None,
        )
    if search_from > len(haystack):
        return _resolution(
            found=False,
            page_number=page_number,
            method=None,
            confidence=0.0,
            reason="search_from_out_of_range",
            candidates=[],
            selected=None,
        )

    exact = _exact_candidates(haystack, quote, search_from=search_from)
    normalized = _normalized_candidates(haystack, quote, search_from=search_from)
    candidates = _merge_candidates(exact, normalized)

    if len(candidates) == 1:
        selected = candidates[0]
        if selected.method == "exact":
            return _resolution(
                found=True,
                page_number=page_number,
                method="exact",
                confidence=1.0,
                reason="exact_match",
                candidates=candidates,
                selected=selected,
            )
        return _resolution(
            found=True,
            page_number=page_number,
            method="normalized",
            confidence=0.9,
            reason="normalized_match",
            candidates=candidates,
            selected=selected,
        )

    if len(candidates) > 1:
        has_exact = any(candidate.method == "exact" for candidate in candidates)
        has_normalized = any(candidate.method == "normalized" for candidate in candidates)
        if has_exact and not has_normalized:
            method: MatchMethod = "exact"
            reason = "ambiguous_exact_match"
        elif has_normalized and not has_exact:
            method = "normalized"
            reason = "ambiguous_normalized_match"
        else:
            # Mixed exact+normalized means the quote appears in more than one
            # location after normalization; resolving would be unsafe.
            method = "normalized"
            reason = "ambiguous_normalized_match"
        return _resolution(
            found=False,
            page_number=page_number,
            method=method,
            confidence=0.0,
            reason=reason,
            candidates=candidates,
            selected=None,
        )

    return _resolution(
        found=False,
        page_number=page_number,
        method=None,
        confidence=0.0,
        reason="not_found",
        candidates=[],
        selected=None,
    )


__all__ = [
    "MatchMethod",
    "SpanCandidate",
    "SpanResolution",
    "resolve_span",
]
