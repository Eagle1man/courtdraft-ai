from __future__ import annotations

import hashlib
import unicodedata

import pytest

from app.services.ckb.canonical_text import (
    NORMALIZATION_VERSION,
    PAGE_BREAK_TEMPLATE,
    build_canonical_text,
    sha256_text,
)
from app.services.ckb.source_verifier import (
    VERIFIER_NAME,
    SourceSpanVerificationInput,
    verify_source_span,
)


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class TestCanonicalTextProperties:
    def test_deterministic_ordering_by_page_no_then_id(self) -> None:
        pages = [
            {"id": "b", "page_no": 2, "text": "P2-B"},
            {"id": "a", "page_no": 1, "text": "P1-A"},
            {"id": "a", "page_no": 2, "text": "P2-A"},
        ]
        result = build_canonical_text(pages)
        assert [p["page_no"] for p in result.page_map] == [1, 2, 2]
        assert [p["page_id"] for p in result.page_map] == ["a", "a", "b"]
        assert result.canonical_text.index("P1-A") < result.canonical_text.index("P2-A")
        assert result.canonical_text.index("P2-A") < result.canonical_text.index("P2-B")

    def test_separator_exact_and_page_map_offsets(self) -> None:
        pages = [
            {"id": "p1", "page_no": 1, "text": "First"},
            {"id": "p2", "page_no": 2, "text": "Second"},
            {"id": "p3", "page_no": 3, "text": "Third"},
        ]
        result = build_canonical_text(pages)
        sep_2 = PAGE_BREAK_TEMPLATE.format(page_no=2)
        sep_3 = PAGE_BREAK_TEMPLATE.format(page_no=3)
        assert result.canonical_text == f"First{sep_2}Second{sep_3}Third"
        assert sep_2 == "\n\n[[CKB_PAGE_BREAK:2]]\n\n"
        assert sep_3 == "\n\n[[CKB_PAGE_BREAK:3]]\n\n"

        for entry in result.page_map:
            start = entry["page_start_offset"]
            end = entry["page_end_offset"]
            assert 0 <= start <= end <= len(result.canonical_text)
            sliced = result.canonical_text[start:end]
            expected = {1: "First", 2: "Second", 3: "Third"}[entry["page_no"]]
            assert sliced == expected
            assert entry["separator_before"] == (
                "" if entry["page_no"] == 1 else PAGE_BREAK_TEMPLATE.format(page_no=entry["page_no"])
            )
            if entry["page_no"] < 3:
                assert entry["separator_after"] == PAGE_BREAK_TEMPLATE.format(page_no=entry["page_no"] + 1)
            else:
                assert entry["separator_after"] == ""

    def test_empty_pages_and_empty_document(self) -> None:
        empty = build_canonical_text([])
        assert empty.canonical_text == ""
        assert empty.canonical_text_hash == _hash("")
        assert empty.page_map == []
        assert empty.page_count == 0
        assert empty.char_count == 0
        assert empty.canonical_text_version == f"{NORMALIZATION_VERSION}:{_hash('')}"

        with_empty = build_canonical_text(
            [
                {"id": "p1", "page_no": 1, "text": ""},
                {"id": "p2", "page_no": 2, "text": "X"},
                {"id": "p3", "page_no": 3, "text": ""},
            ]
        )
        assert with_empty.page_count == 3
        assert (
            with_empty.canonical_text[
                with_empty.page_map[0]["page_start_offset"] : with_empty.page_map[0]["page_end_offset"]
            ]
            == ""
        )
        assert (
            with_empty.canonical_text[
                with_empty.page_map[1]["page_start_offset"] : with_empty.page_map[1]["page_end_offset"]
            ]
            == "X"
        )
        assert (
            with_empty.canonical_text[
                with_empty.page_map[2]["page_start_offset"] : with_empty.page_map[2]["page_end_offset"]
            ]
            == ""
        )

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("line1\r\nline2\rline3\nline4", "line1\nline2\nline3\nline4"),
            ("\r\n", "\n"),
            ("A\rB\r\nC", "A\nB\nC"),
        ],
    )
    def test_crlf_normalization_is_deterministic(self, text: str, expected: str) -> None:
        result = build_canonical_text([{"id": "p1", "page_no": 1, "text": text}])
        assert result.canonical_text == expected
        assert "\r" not in result.canonical_text

    def test_unicode_and_nfc_inputs_are_deterministic(self) -> None:
        # NFC and NFD are distinct byte sequences; builder must be deterministic
        # and preserve exact content (no hidden normalization beyond line endings).
        nfd = "Cafe\u0301"  # decomposed
        nfc = unicodedata.normalize("NFC", nfd)
        pages_nfc = [{"id": "p1", "page_no": 1, "text": nfc}]
        pages_nfd = [{"id": "p1", "page_no": 1, "text": nfd}]

        r1 = build_canonical_text(pages_nfc)
        r2 = build_canonical_text(pages_nfc)
        r3 = build_canonical_text(pages_nfd)
        assert r1.canonical_text == r2.canonical_text
        assert r1.canonical_text_hash == r2.canonical_text_hash
        assert r1.page_map == r2.page_map
        # Different Unicode forms remain distinct unless implementation normalizes them.
        # This asserts determinism and makes the current behavior explicit.
        assert r1.canonical_text == nfc
        assert r3.canonical_text == nfd
        assert (r1.canonical_text == r3.canonical_text) is (nfc == nfd)

        unicode_text = "Ёжик №1 — тест © 漢字 😀"
        ru = build_canonical_text([{"id": "p1", "page_no": 1, "text": unicode_text}])
        assert ru.canonical_text == unicode_text
        assert ru.page_map[0]["page_end_offset"] == len(unicode_text)

    def test_huge_page_boundaries_offsets_are_correct(self) -> None:
        big1 = "A" * 100_000
        big2 = "B" * 80_000 + "\n" + "C" * 20_000
        result = build_canonical_text(
            [
                {"id": "p1", "page_no": 1, "text": big1},
                {"id": "p2", "page_no": 2, "text": big2},
            ]
        )
        assert result.char_count == len(result.canonical_text)
        p1, p2 = result.page_map
        assert p1["page_start_offset"] == 0
        assert p1["page_end_offset"] == 100_000
        assert result.canonical_text[p1["page_start_offset"] : p1["page_end_offset"]] == big1
        sep = PAGE_BREAK_TEMPLATE.format(page_no=2)
        assert result.canonical_text[p1["page_end_offset"] : p1["page_end_offset"] + len(sep)] == sep
        assert p2["page_start_offset"] == 100_000 + len(sep)
        assert p2["page_end_offset"] == p2["page_start_offset"] + len(big2)
        assert result.canonical_text[p2["page_start_offset"] : p2["page_end_offset"]] == big2
        assert result.canonical_text_hash == _hash(result.canonical_text)

    def test_hash_stability_across_repeated_builds(self) -> None:
        pages = [
            {"id": "z", "page_no": 3, "text": "third\r\nline"},
            {"id": "a", "page_no": 1, "text": "first"},
            {"id": "m", "page_no": 2, "text": "second"},
        ]
        results = [build_canonical_text(list(pages)) for _ in range(5)]
        first = results[0]
        for other in results[1:]:
            assert other.canonical_text == first.canonical_text
            assert other.canonical_text_hash == first.canonical_text_hash
            assert other.canonical_text_version == first.canonical_text_version
            assert other.page_map == first.page_map
            assert other.normalization_version == NORMALIZATION_VERSION
        assert first.canonical_text_hash == sha256_text(first.canonical_text)


class TestSourceVerifierProperties:
    def test_verified_exact_match(self) -> None:
        canonical = "Prefix Hello world suffix"
        quote = "Hello world"
        start = canonical.index(quote)
        end = start + len(quote)
        res = verify_source_span(
            SourceSpanVerificationInput(
                canonical_text=canonical,
                char_start=start,
                char_end=end,
                quote_exact=quote,
                quote_sha256=_hash(quote),
            )
        )
        assert res.status == "verified"
        assert res.reason == "exact_offset_quote_hash_match"
        assert res.recomputed_quote_exact == quote
        assert res.recomputed_quote_sha256 == _hash(quote)
        assert res.anchor_confidence == 1.0
        assert res.validator == VERIFIER_NAME

    @pytest.mark.parametrize(
        ("char_start", "char_end", "reason"),
        [
            (5, 5, "empty_or_reversed_span"),  # char_start == char_end
            (5, 4, "empty_or_reversed_span"),  # reversed
            (-1, 3, "negative_offset"),
            (0, -1, "negative_offset"),
        ],
    )
    def test_invalid_offsets(self, char_start: int, char_end: int, reason: str) -> None:
        canonical = "abcdef"
        res = verify_source_span(
            SourceSpanVerificationInput(
                canonical_text=canonical,
                char_start=char_start,
                char_end=char_end,
                quote_exact="a",
                quote_sha256=_hash("a"),
            )
        )
        assert res.status == "invalid"
        assert res.reason == reason
        assert res.anchor_confidence == 0.0

    @pytest.mark.parametrize(
        ("char_start", "char_end"),
        [
            (0, 999),
            (len("short") + 1, len("short") + 2),
            (0, len("short") + 1),
        ],
    )
    def test_out_of_bounds(self, char_start: int, char_end: int) -> None:
        canonical = "short"
        res = verify_source_span(
            SourceSpanVerificationInput(
                canonical_text=canonical,
                char_start=char_start,
                char_end=char_end,
                quote_exact="short",
                quote_sha256=_hash("short"),
            )
        )
        assert res.status == "invalid"
        assert res.reason == "offset_out_of_bounds"

    def test_hash_mismatch(self) -> None:
        canonical = "Hello world"
        quote = "Hello"
        res = verify_source_span(
            SourceSpanVerificationInput(
                canonical_text=canonical,
                char_start=0,
                char_end=5,
                quote_exact=quote,
                quote_sha256=_hash("WRONG"),
            )
        )
        assert res.status == "unverified"
        assert res.reason == "quote_hash_mismatch"
        assert res.recomputed_quote_exact == quote
        assert res.recomputed_quote_sha256 == _hash(quote)

    def test_version_mismatch_is_stale(self) -> None:
        canonical = "Hello world"
        quote = "Hello"
        actual_hash = _hash(canonical)
        res = verify_source_span(
            SourceSpanVerificationInput(
                canonical_text=canonical,
                char_start=0,
                char_end=5,
                quote_exact=quote,
                quote_sha256=_hash(quote),
                expected_canonical_text_hash="deadbeef",
                actual_canonical_text_hash=actual_hash,
            )
        )
        assert res.status == "stale"
        assert res.reason == "canonical_text_hash_mismatch"

        res_v = verify_source_span(
            SourceSpanVerificationInput(
                canonical_text=canonical,
                char_start=0,
                char_end=5,
                quote_exact=quote,
                quote_sha256=_hash(quote),
                expected_canonical_text_version="v1:aaa",
                actual_canonical_text_version="v1:bbb",
            )
        )
        assert res_v.status == "stale"
        assert res_v.reason == "canonical_text_version_mismatch"

    def test_quote_mismatch_unverified(self) -> None:
        canonical = "Hello world"
        # offsets point to "Hello" but quote claims "world" (different text, different hash)
        res = verify_source_span(
            SourceSpanVerificationInput(
                canonical_text=canonical,
                char_start=0,
                char_end=5,
                quote_exact="world",
                quote_sha256=_hash("world"),
            )
        )
        assert res.status == "unverified"
        assert res.reason == "quote_and_hash_mismatch"
        assert res.recomputed_quote_exact == "Hello"

    def test_normalized_only_match_is_ambiguous_not_verified(self) -> None:
        canonical = "Hello   world"
        quote = "Hello world"  # whitespace differs
        res = verify_source_span(
            SourceSpanVerificationInput(
                canonical_text=canonical,
                char_start=0,
                char_end=len(canonical),
                quote_exact=quote,
                quote_sha256=_hash(quote),
            )
        )
        assert res.status == "ambiguous"
        assert res.reason == "normalized_match_but_not_exact"
        assert res.anchor_confidence == 0.0

    def test_missing_quote_empty_string_is_not_verified(self) -> None:
        canonical = "Hello world"
        # Empty quote with valid non-empty offsets: recomputed quote is "Hello",
        # so this is a mismatch (missing/empty provided quote).
        res = verify_source_span(
            SourceSpanVerificationInput(
                canonical_text=canonical,
                char_start=0,
                char_end=5,
                quote_exact="",
                quote_sha256=_hash(""),
            )
        )
        assert res.status != "verified"
        assert res.status in {"ambiguous", "unverified", "invalid", "stale"}
        assert res.recomputed_quote_exact == "Hello"

    def test_no_text_find_fallback_when_offsets_wrong_but_quote_exists_elsewhere(self) -> None:
        # The quote exists elsewhere in the canonical text, but offsets point to a different span.
        # A text.find-based verifier would incorrectly "verify" this; ours must not.
        canonical = "AAA TARGET BBB TARGET CCC"
        quote = "TARGET"
        wrong_start = 0
        wrong_end = 6  # points to "AAA TA" (not TARGET)
        assert canonical[wrong_start:wrong_end] != quote
        assert canonical.find(quote) != wrong_start  # fuzzy/text.find would locate elsewhere

        res = verify_source_span(
            SourceSpanVerificationInput(
                canonical_text=canonical,
                char_start=wrong_start,
                char_end=wrong_end,
                quote_exact=quote,
                quote_sha256=_hash(quote),
            )
        )
        assert res.status != "verified"
        assert res.status in {"ambiguous", "unverified"}
        assert res.recomputed_quote_exact == canonical[wrong_start:wrong_end]

    def test_no_text_find_fallback_when_exact_quote_at_different_offset(self) -> None:
        canonical = "foo bar foo"
        quote = "foo"
        # point to "bar" region, while "foo" exists at 0 and 8
        res = verify_source_span(
            SourceSpanVerificationInput(
                canonical_text=canonical,
                char_start=4,
                char_end=7,
                quote_exact=quote,
                quote_sha256=_hash(quote),
            )
        )
        assert res.status == "unverified"
        assert res.recomputed_quote_exact == "bar"

    def test_all_statuses_enum_safe_and_no_exception_leaks(self) -> None:
        allowed = {"verified", "ambiguous", "unverified", "invalid", "stale"}
        canonical = "Hello world"
        quote = "Hello"
        cases = [
            SourceSpanVerificationInput(  # verified
                canonical_text=canonical,
                char_start=0,
                char_end=5,
                quote_exact=quote,
                quote_sha256=_hash(quote),
            ),
            SourceSpanVerificationInput(  # stale hash
                canonical_text=canonical,
                char_start=0,
                char_end=5,
                quote_exact=quote,
                quote_sha256=_hash(quote),
                expected_canonical_text_hash="bad",
                actual_canonical_text_hash=_hash(canonical),
            ),
            SourceSpanVerificationInput(  # stale version
                canonical_text=canonical,
                char_start=0,
                char_end=5,
                quote_exact=quote,
                quote_sha256=_hash(quote),
                expected_canonical_text_version="v1:a",
                actual_canonical_text_version="v1:b",
            ),
            SourceSpanVerificationInput(  # invalid missing offsets
                canonical_text=canonical,
                char_start=None,
                char_end=None,
                quote_exact=quote,
                quote_sha256=_hash(quote),
            ),
            SourceSpanVerificationInput(  # invalid negative
                canonical_text=canonical,
                char_start=-1,
                char_end=2,
                quote_exact=quote,
                quote_sha256=_hash(quote),
            ),
            SourceSpanVerificationInput(  # invalid reversed/empty
                canonical_text=canonical,
                char_start=2,
                char_end=2,
                quote_exact=quote,
                quote_sha256=_hash(quote),
            ),
            SourceSpanVerificationInput(  # invalid out of bounds
                canonical_text=canonical,
                char_start=0,
                char_end=999,
                quote_exact=quote,
                quote_sha256=_hash(quote),
            ),
            SourceSpanVerificationInput(  # ambiguous normalized-only
                canonical_text="Hello   world",
                char_start=0,
                char_end=len("Hello   world"),
                quote_exact="Hello world",
                quote_sha256=_hash("Hello world"),
            ),
            SourceSpanVerificationInput(  # unverified hash mismatch
                canonical_text=canonical,
                char_start=0,
                char_end=5,
                quote_exact=quote,
                quote_sha256=_hash("wrong"),
            ),
            SourceSpanVerificationInput(  # unverified both mismatch
                canonical_text=canonical,
                char_start=0,
                char_end=5,
                quote_exact="world",
                quote_sha256=_hash("world"),
            ),
        ]

        seen: set[str] = set()
        for payload in cases:
            res = verify_source_span(payload)
            assert res.status in allowed
            assert isinstance(res.reason, str) and res.reason
            assert res.validator == VERIFIER_NAME
            assert isinstance(res.anchor_confidence, float)
            assert 0.0 <= res.anchor_confidence <= 1.0
            seen.add(res.status)

        # Ensure the test actually exercises every declared status.
        assert seen == allowed
