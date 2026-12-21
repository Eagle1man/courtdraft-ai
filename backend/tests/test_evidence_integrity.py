"""Тесты детерминированного валидатора целостности EvidenceFragment.

Проверяем только чистую логику: границы, совпадение цитаты по offsets,
hash, версия источника и fail-closed поведение при отсутствии source.
"""

from __future__ import annotations

import hashlib

from app.verification.evidence_integrity import (
    EvidenceFragmentStatus,
    FragmentInput,
    IntegrityStatus,
    validate_fragment,
)


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def test_valid_exact_match() -> None:
    """Точное совпадение по offsets даёт VALID и предложение SOURCE_VERIFIED."""
    source = "Истец просит взыскать долг в размере 10000 рублей."
    quote = "взыскать долг в размере 10000 рублей"
    start = source.index(quote)
    fragment = FragmentInput(
        quote=quote,
        char_start=start,
        char_end=start + len(quote),
        text_hash=_sha256(quote),
        source_version="docv1:page:1:hash:abc",
    )

    result = validate_fragment(
        fragment,
        source_text=source,
        source_version="docv1:page:1:hash:abc",
    )

    assert result.ok is True
    assert result.status == IntegrityStatus.VALID
    assert result.suggested_fragment_status == EvidenceFragmentStatus.SOURCE_VERIFIED
    assert result.match_mode == "exact"
    assert result.normalized_quote


def test_normalized_match_requires_review() -> None:
    """Совпадение после нормализации подтверждает позицию, но не exact-match.

    Это ловит OCR/вёрсточные расхождения (пробелы, ё/е, тире, кавычки),
    но не повышает статус до SOURCE_VERIFIED автоматически.
    """
    source = "Суд установил:   оплата  не\u00a0произведена — долг «подтверждён»."
    # В цитате другая раскладка пробелов/кавычек/тире и регистр.
    quote = "оплата не произведена - долг \"подтверждён\""
    normalized_source_start = source.index("оплата")
    # Берём фактический срез из source, но quote передаём "грязную".
    end = source.index("подтверждён»") + len("подтверждён»")
    fragment = FragmentInput(
        quote=quote,
        char_start=normalized_source_start,
        char_end=end,
        text_hash=None,
        source_version="v1",
    )

    result = validate_fragment(fragment, source_text=source, source_version="v1")

    assert result.ok is True
    assert result.status == IntegrityStatus.VALID
    assert result.match_mode == "normalized"
    assert result.suggested_fragment_status == EvidenceFragmentStatus.REVIEW_REQUIRED
    assert "нормализации" in result.reason.lower()


def test_mismatch_quote() -> None:
    """Если по offsets лежит другой текст, это MISMATCH (fail-closed)."""
    source = "Ответчик оплатил 5000 рублей."
    fragment = FragmentInput(
        quote="Ответчик оплатил 9000 рублей.",
        char_start=0,
        char_end=len("Ответчик оплатил 5000 рублей."),
        source_version="v1",
    )

    result = validate_fragment(fragment, source_text=source, source_version="v1")

    assert result.ok is False
    assert result.status == IntegrityStatus.MISMATCH
    assert result.suggested_fragment_status == EvidenceFragmentStatus.REVIEW_REQUIRED


def test_out_of_range_offsets() -> None:
    """Выход offsets за границы текста не должен подтверждать фрагмент."""
    source = "Короткий текст."
    fragment = FragmentInput(
        quote="текст",
        char_start=9,
        char_end=999,
        source_version="v1",
    )

    result = validate_fragment(fragment, source_text=source, source_version="v1")

    assert result.ok is False
    assert result.status == IntegrityStatus.OUT_OF_RANGE
    assert result.suggested_fragment_status == EvidenceFragmentStatus.REVIEW_REQUIRED


def test_out_of_range_when_offsets_missing() -> None:
    """Отсутствующие offsets — fail-closed: позиция не доказана."""
    source = "Текст документа."
    fragment = FragmentInput(quote="Текст", char_start=None, char_end=5, source_version="v1")

    result = validate_fragment(fragment, source_text=source, source_version="v1")

    assert result.ok is False
    assert result.status == IntegrityStatus.OUT_OF_RANGE


def test_version_mismatch() -> None:
    """Offsets от другой версии текста нельзя считать подтверждением."""
    source = "Акт подписан 01.02.2024."
    quote = "Акт подписан 01.02.2024."
    fragment = FragmentInput(
        quote=quote,
        char_start=0,
        char_end=len(quote),
        text_hash=_sha256(quote),
        source_version="docv1:page:1:hash:old",
    )

    result = validate_fragment(
        fragment,
        source_text=source,
        source_version="docv1:page:1:hash:new",
        expected_version="docv1:page:1:hash:new",
    )

    assert result.ok is False
    assert result.status == IntegrityStatus.VERSION_MISMATCH
    assert result.suggested_fragment_status == EvidenceFragmentStatus.REVIEW_REQUIRED


def test_empty_quote() -> None:
    """Пустая цитата не является доказательством."""
    result = validate_fragment(
        FragmentInput(quote="   ", char_start=0, char_end=0, source_version="v1"),
        source_text="Любой текст",
        source_version="v1",
    )

    assert result.ok is False
    assert result.status == IntegrityStatus.EMPTY_QUOTE
    assert result.suggested_fragment_status == EvidenceFragmentStatus.REVIEW_REQUIRED


def test_missing_source_is_fail_closed() -> None:
    """Без source text подтвердить фрагмент нельзя."""
    fragment = FragmentInput(
        quote="Сумма долга 1000 рублей",
        char_start=0,
        char_end=23,
        source_version="v1",
    )

    result = validate_fragment(fragment, source_text=None, source_version="v1")

    assert result.ok is False
    assert result.status == IntegrityStatus.SOURCE_UNAVAILABLE
    assert result.suggested_fragment_status == EvidenceFragmentStatus.SOURCE_UNAVAILABLE


def test_hash_mismatch() -> None:
    """Несовпадение hash означает, что проверяется не тот фрагмент."""
    source = "Сумма задолженности составляет 5000 рублей."
    quote = "Сумма задолженности составляет 5000 рублей."
    fragment = FragmentInput(
        quote=quote,
        char_start=0,
        char_end=len(quote),
        text_hash=_sha256("другая цитата"),
        source_version="v1",
    )

    result = validate_fragment(fragment, source_text=source, source_version="v1")

    assert result.ok is False
    assert result.status == IntegrityStatus.MISMATCH
    assert result.suggested_fragment_status == EvidenceFragmentStatus.REVIEW_REQUIRED
    assert "хэш" in result.reason.lower()


def test_hash_matches_source_slice() -> None:
    """Hash может быть посчитан от фактического среза source text."""
    source = "Договор № 12 от 01.01.2024."
    quote = "Договор № 12"
    start = source.index(quote)
    end = start + len(quote)
    fragment = FragmentInput(
        quote=quote,
        char_start=start,
        char_end=end,
        text_hash=_sha256(source[start:end]),
        source_version="v1",
    )

    result = validate_fragment(fragment, source_text=source, source_version="v1")

    assert result.ok is True
    assert result.status == IntegrityStatus.VALID


def test_version_mismatch_against_expected_version() -> None:
    """expected_version имеет приоритет как эталон целевой версии."""
    source = "Подпись стороны."
    quote = "Подпись стороны."
    fragment = FragmentInput(
        quote=quote,
        char_start=0,
        char_end=len(quote),
        source_version="v1",
    )

    result = validate_fragment(
        fragment,
        source_text=source,
        source_version="v2",
        expected_version="v2",
    )

    # fragment.source_version (v1) != expected_version (v2) => fail-closed.
    assert result.ok is False
    assert result.status == IntegrityStatus.VERSION_MISMATCH


def test_result_to_dict_serializes_enums() -> None:
    """Сериализация нужна для логов/аудита и не должна терять статус."""
    source = "Текст."
    quote = "Текст."
    result = validate_fragment(
        FragmentInput(quote=quote, char_start=0, char_end=len(quote), source_version="v1"),
        source_text=source,
        source_version="v1",
    )

    payload = result.to_dict()

    assert payload["status"] == "VALID"
    assert payload["suggested_fragment_status"] == "SOURCE_VERIFIED"
    assert payload["ok"] is True
    assert payload["match_mode"] == "exact"
