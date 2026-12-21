"""Deterministic source-span verifier for CKB (P0-B).

Verifies anchors against canonical text only. No text.find fallback.
"""

from __future__ import annotations

import hashlib
import unicodedata
from dataclasses import dataclass
from typing import Literal

ValidationStatus = Literal["verified", "ambiguous", "unverified", "invalid", "stale"]

VERIFIER_NAME = "ckb_canonical_offset_verifier_v1"


@dataclass(frozen=True, slots=True)
class SourceSpanVerificationInput:
    canonical_text: str
    char_start: int | None
    char_end: int | None
    quote_exact: str
    quote_sha256: str
    expected_canonical_text_hash: str | None = None
    actual_canonical_text_hash: str | None = None
    expected_canonical_text_version: str | None = None
    actual_canonical_text_version: str | None = None


@dataclass(frozen=True, slots=True)
class SourceSpanVerificationResult:
    status: ValidationStatus
    validator: str
    reason: str
    recomputed_quote_exact: str | None
    recomputed_quote_sha256: str | None
    anchor_confidence: float


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _normalize_for_comparison(value: str) -> str:
    # Deterministic, conservative normalization for ambiguity detection only.
    # It must never be used to compute publishable offsets.
    normalized = unicodedata.normalize("NFKC", value).replace("\r\n", "\n").replace("\r", "\n")
    # Collapse whitespace runs.
    return " ".join(normalized.split()).strip().casefold()


def verify_source_span(payload: SourceSpanVerificationInput) -> SourceSpanVerificationResult:
    """Verify a source span against canonical text.

    Fail-closed: any mismatch/ambiguity/staleness => non-verified.
    """

    actual_hash = payload.actual_canonical_text_hash or sha256_text(payload.canonical_text)
    if payload.expected_canonical_text_hash and payload.expected_canonical_text_hash != actual_hash:
        return _result("stale", "canonical_text_hash_mismatch", None, None, 0.0)
    if (
        payload.expected_canonical_text_version
        and payload.actual_canonical_text_version
        and payload.expected_canonical_text_version != payload.actual_canonical_text_version
    ):
        return _result("stale", "canonical_text_version_mismatch", None, None, 0.0)

    if payload.char_start is None or payload.char_end is None:
        return _result("invalid", "missing_offsets", None, None, 0.0)
    if payload.char_start < 0 or payload.char_end < 0:
        return _result("invalid", "negative_offset", None, None, 0.0)
    if payload.char_end <= payload.char_start:
        return _result("invalid", "empty_or_reversed_span", None, None, 0.0)
    if payload.char_end > len(payload.canonical_text):
        return _result("invalid", "offset_out_of_bounds", None, None, 0.0)

    recomputed_quote = payload.canonical_text[payload.char_start : payload.char_end]
    recomputed_hash = sha256_text(recomputed_quote)

    quote_hash_matches = payload.quote_sha256 == recomputed_hash
    quote_exact_matches = payload.quote_exact == recomputed_quote

    if quote_exact_matches and quote_hash_matches:
        return _result(
            "verified", "exact_offset_quote_hash_match", recomputed_quote, recomputed_hash, 1.0
        )

    # Hash mismatch must not be masked by normalized equality: the exact quote
    # matched but its integrity hash is wrong => unverified, not ambiguous.
    if quote_exact_matches and not quote_hash_matches:
        return _result("unverified", "quote_hash_mismatch", recomputed_quote, recomputed_hash, 0.0)
    if quote_hash_matches and not quote_exact_matches:
        return _result("unverified", "quote_exact_mismatch", recomputed_quote, recomputed_hash, 0.0)

    # Fuzzy/normalized equality is never enough for verified status.
    if _normalize_for_comparison(payload.quote_exact) == _normalize_for_comparison(
        recomputed_quote
    ):
        return _result(
            "ambiguous", "normalized_match_but_not_exact", recomputed_quote, recomputed_hash, 0.0
        )

    return _result(
        "unverified", "quote_and_hash_mismatch", recomputed_quote, recomputed_hash, 0.0
    )


def _result(
    status: ValidationStatus,
    reason: str,
    recomputed_quote_exact: str | None,
    recomputed_quote_sha256: str | None,
    anchor_confidence: float,
) -> SourceSpanVerificationResult:
    return SourceSpanVerificationResult(
        status=status,
        validator=VERIFIER_NAME,
        reason=reason,
        recomputed_quote_exact=recomputed_quote_exact,
        recomputed_quote_sha256=recomputed_quote_sha256,
        anchor_confidence=anchor_confidence,
    )
