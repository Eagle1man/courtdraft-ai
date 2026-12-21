"""Deterministic canonical text builder for CKB (P0-A/P0-B).

No DB access, no LLM, no text.find-based anchor verification.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol

NORMALIZATION_VERSION = "ckb_canonical_v1"
PAGE_BREAK_TEMPLATE = "\n\n[[CKB_PAGE_BREAK:{page_no}]]\n\n"


class PageLike(Protocol):
    """Minimal page shape needed for canonicalization."""

    id: Any
    page_no: int
    text: str


@dataclass(frozen=True, slots=True)
class CanonicalPageInput:
    page_no: int
    page_id: str
    text: str


@dataclass(frozen=True, slots=True)
class CanonicalPageMapEntry:
    page_no: int
    page_id: str
    page_start_offset: int
    page_end_offset: int
    separator_before: str
    separator_after: str


@dataclass(frozen=True, slots=True)
class CanonicalTextBuildResult:
    canonical_text: str
    canonical_text_hash: str
    canonical_text_version: str
    normalization_version: str
    page_map: list[dict[str, Any]]
    page_count: int
    char_count: int


def _normalize_newlines(text: str) -> str:
    # Deterministic normalization: normalize line endings only; preserve content.
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _page_sort_key(page: CanonicalPageInput) -> tuple[int, str]:
    return (page.page_no, page.page_id)


def _coerce_page(page: Any) -> CanonicalPageInput:
    if isinstance(page, dict):
        page_no = page.get("page_no", page.get("page_number"))
        page_id = page.get("id", page.get("page_id"))
        text = page.get("text", "")
    else:
        page_no = getattr(page, "page_no", None)
        if page_no is None:
            page_no = page.page_number
        page_id = getattr(page, "id", None)
        if page_id is None:
            page_id = page.page_id
        text = getattr(page, "text", "")
    if page_no is None or page_id is None:
        raise ValueError("page must provide page_no/page_number and id/page_id")
    return CanonicalPageInput(page_no=int(page_no), page_id=str(page_id), text=str(text or ""))


def build_canonical_text(pages: Sequence[Any]) -> CanonicalTextBuildResult:
    """Build canonical text and page map from ordered document pages.

    Ordering is deterministic: page_no ASC, page_id ASC.
    Page boundaries are explicit separators; offsets are computed over the final
    canonical string (not via text.find).
    """

    normalized_pages = sorted((_coerce_page(page) for page in pages), key=_page_sort_key)

    parts: list[str] = []
    page_map: list[dict[str, Any]] = []
    cursor = 0

    for index, page in enumerate(normalized_pages):
        page_text = _normalize_newlines(page.text)
        separator_before = PAGE_BREAK_TEMPLATE.format(page_no=page.page_no) if index > 0 else ""
        separator_after = (
            PAGE_BREAK_TEMPLATE.format(page_no=normalized_pages[index + 1].page_no)
            if index + 1 < len(normalized_pages)
            else ""
        )

        if separator_before:
            parts.append(separator_before)
            cursor += len(separator_before)

        page_start = cursor
        parts.append(page_text)
        cursor += len(page_text)
        page_end = cursor

        page_map.append(
            {
                "page_no": page.page_no,
                "page_id": page.page_id,
                "page_start_offset": page_start,
                "page_end_offset": page_end,
                "separator_before": separator_before,
                "separator_after": separator_after,
            }
        )

    canonical_text = "".join(parts)
    canonical_hash = sha256_text(canonical_text)
    canonical_text_version = f"{NORMALIZATION_VERSION}:{canonical_hash}"
    return CanonicalTextBuildResult(
        canonical_text=canonical_text,
        canonical_text_hash=canonical_hash,
        canonical_text_version=canonical_text_version,
        normalization_version=NORMALIZATION_VERSION,
        page_map=page_map,
        page_count=len(normalized_pages),
        char_count=len(canonical_text),
    )


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def build_input_fingerprint(payload: dict[str, Any]) -> str:
    """Deterministic fingerprint for build idempotency.

    Payload must contain only JSON-serializable data. Keys are sorted.
    """

    canonical_json = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=_json_default,
    )
    return sha256_text(canonical_json)


def _json_default(value: Any) -> Any:
    if hasattr(value, "isoformat"):
        isoformat = getattr(value, "isoformat", None)
        if callable(isoformat):
            try:
                return isoformat()
            except (TypeError, ValueError):
                return str(value)
    return str(value)
