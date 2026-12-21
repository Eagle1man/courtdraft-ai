from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from app.validation.evidence import QuoteStatus, check_quote, normalize

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "provenance" / "cases.json"


def _load_payload() -> dict[str, object]:
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


def _cases() -> list[dict[str, object]]:
    payload = _load_payload()
    cases = payload["cases"]
    assert isinstance(cases, list)
    return cases


def _case_by_id(case_id: str) -> dict[str, object]:
    for case in _cases():
        if case["id"] == case_id:
            return case
    raise AssertionError(f"case not found: {case_id}")


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _slice(text: str, start: int, end: int) -> str:
    return text[start:end]


def _in_bounds(text: str, start: int, end: int) -> bool:
    return 0 <= start <= end <= len(text)


def _match_count(text: str, quote: str) -> int:
    if not quote:
        return 0
    return text.count(quote)


class TestProvenanceFixturesSchema:
    def test_fixture_has_expected_shape(self) -> None:
        payload = _load_payload()
        assert payload["normalization_version"] == "norm_v1"
        cases = payload["cases"]
        assert isinstance(cases, list)
        assert 5 <= len(cases) <= 8

        required = {
            "id",
            "expected",
            "source_text",
            "quote",
            "char_start",
            "char_end",
            "page_number",
            "text_hash",
            "version",
        }
        seen_ids: set[str] = set()
        for case in cases:
            assert required.issubset(case.keys())
            case_id = case["id"]
            assert isinstance(case_id, str) and case_id
            assert case_id not in seen_ids
            seen_ids.add(case_id)

    def test_fixture_covers_required_scenarios(self) -> None:
        expectations = {case["expected"] for case in _cases()}
        assert "exact" in expectations
        assert "normalized" in expectations
        assert "ambiguous" in expectations
        assert "invalid_offset" in expectations
        assert "empty_quote" in expectations

        pages = {case["page_number"] for case in _cases()}
        assert len(pages) >= 2

        texts = " ".join(str(case["source_text"]) + " " + str(case["quote"]) for case in _cases())
        assert "ё" in texts.lower() or "ё" in texts


@pytest.mark.parametrize("case", _cases(), ids=lambda case: str(case["id"]))
def test_case_basic_invariants(case: dict[str, object]) -> None:
    source_text = str(case["source_text"])
    quote = str(case["quote"])
    start = int(case["char_start"])
    end = int(case["char_end"])
    page_number = int(case["page_number"])
    version = str(case["version"])

    assert page_number >= 1
    assert version
    assert case["text_hash"] == _sha256_text(source_text)

    # Границы всегда должны быть целыми и неотрицательными в fixture.
    assert isinstance(case["char_start"], int)
    assert isinstance(case["char_end"], int)
    assert start >= 0
    assert end >= 0

    if case["expected"] in {"exact", "normalized", "ambiguous"}:
        assert _in_bounds(source_text, start, end)
    if case["expected"] == "invalid_offset":
        assert not _in_bounds(source_text, start, end)
    if case["expected"] == "empty_quote":
        assert quote == ""


@pytest.mark.parametrize(
    "case",
    [case for case in _cases() if case["expected"] == "exact"],
    ids=lambda case: str(case["id"]),
)
def test_exact_cases_match_slice_and_validator(case: dict[str, object]) -> None:
    source_text = str(case["source_text"])
    quote = str(case["quote"])
    start = int(case["char_start"])
    end = int(case["char_end"])

    actual = _slice(source_text, start, end)
    assert actual == quote
    assert _match_count(source_text, quote) == 1

    result = check_quote(quote, source_text)
    assert result.status == QuoteStatus.EXACT
    assert result.start == start
    assert result.end == end


@pytest.mark.parametrize(
    "case",
    [case for case in _cases() if case["expected"] == "normalized"],
    ids=lambda case: str(case["id"]),
)
def test_normalized_cases_match_after_normalization(case: dict[str, object]) -> None:
    source_text = str(case["source_text"])
    quote = str(case["quote"])
    start = int(case["char_start"])
    end = int(case["char_end"])

    actual = _slice(source_text, start, end)
    # Для normalized-кейса сырой срез не обязан совпадать с quote побайтно/посимвольно.
    assert actual != quote
    assert normalize(actual) == normalize(quote)

    result = check_quote(quote, source_text)
    assert result.status == QuoteStatus.NORMALIZED


def test_ambiguous_case_is_detected() -> None:
    case = _case_by_id("ambiguous_quote")
    source_text = str(case["source_text"])
    quote = str(case["quote"])
    start = int(case["char_start"])
    end = int(case["char_end"])

    # Срез указывает на валидное вхождение, но это не снимает неоднозначность.
    assert _slice(source_text, start, end) == quote
    assert _match_count(source_text, quote) == int(case["match_count"])
    assert int(case["match_count"]) > 1

    # Текущий validator подтверждает наличие совпадения, но не разрешает ambiguous.
    result = check_quote(quote, source_text)
    assert result.status in {QuoteStatus.EXACT, QuoteStatus.NORMALIZED}


def test_invalid_offset_case_is_caught() -> None:
    case = _case_by_id("invalid_offset_out_of_range")
    source_text = str(case["source_text"])
    quote = str(case["quote"])
    start = int(case["char_start"])
    end = int(case["char_end"])

    assert not _in_bounds(source_text, start, end)
    # Срез сам по себе в Python не бросает IndexError, поэтому границы проверяем явно.
    # Для provenance это невалидный кейс: offsets не указывают на допустимый span.
    assert end > len(source_text)

    # Даже если quote встречается в тексте, provenance с невалидными offsets нельзя принимать.
    assert quote in source_text
    # Корректные offsets для этой quote существуют, но fixture намеренно хранит сломанные.
    correct_start = source_text.index(quote)
    assert (correct_start, correct_start + len(quote)) != (start, end)


def test_empty_quote_case_is_caught() -> None:
    case = _case_by_id("empty_quote")
    source_text = str(case["source_text"])
    quote = str(case["quote"])

    assert quote == ""
    result = check_quote(quote, source_text)
    assert result.status == QuoteStatus.ABSENT


def test_unicode_yo_case_present_and_exact() -> None:
    case = _case_by_id("unicode_yo_exact_page2")
    source_text = str(case["source_text"])
    quote = str(case["quote"])

    assert "ё" in source_text
    assert "ё" in quote
    assert _slice(source_text, int(case["char_start"]), int(case["char_end"])) == quote


def test_multi_page_cases_present() -> None:
    pages = sorted({int(case["page_number"]) for case in _cases()})
    assert 1 in pages
    assert 2 in pages
    assert 3 in pages

    page3 = _case_by_id("multi_page_page3")
    assert int(page3["page_number"]) == 3
    assert _slice(
        str(page3["source_text"]), int(page3["char_start"]), int(page3["char_end"])
    ) == str(page3["quote"])


def test_normalized_yo_case_uses_yo_folding() -> None:
    case = _case_by_id("normalized_yo")
    source_text = str(case["source_text"])
    quote = str(case["quote"])
    actual = _slice(source_text, int(case["char_start"]), int(case["char_end"]))

    assert "ё" in actual
    assert "ё" not in quote
    assert normalize(actual) == normalize(quote)
