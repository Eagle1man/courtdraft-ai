"""Тесты детектора зависимости документов."""

from __future__ import annotations

from app.fav.dependency import (
    classify_dependency,
    find_verbatim_fragment,
    normalize,
    similarity,
)
from app.fav.schema import DependencyKind


def _make_words(prefix: str, count: int) -> str:
    # Детерминированный набор слов: важно, чтобы токены были уникальными
    # в рамках теста и не зависели от внешних данных.
    return " ".join(f"{prefix}{i}" for i in range(count))


def test_identical_text_is_derived() -> None:
    text = "Суд установил, что договор поставки был заключён сторонами 01.02.2024."
    assert classify_dependency(text, text) == DependencyKind.DERIVED


def test_two_words_replaced_out_of_hundred_is_not_independent() -> None:
    words = [f"слово{i}" for i in range(100)]
    original = " ".join(words)
    changed_words = list(words)
    changed_words[10] = "замена1"
    changed_words[80] = "замена2"
    changed = " ".join(changed_words)

    result = classify_dependency(changed, original)
    assert result in {DependencyKind.DERIVED, DependencyKind.PARTIALLY_DEPENDENT}
    assert result != DependencyKind.INDEPENDENT


def test_independent_texts() -> None:
    child = (
        "Истец просил взыскать задолженность по договору аренды нежилого помещения "
        "за период с января по март."
    )
    parent = (
        "Свидетель пояснил, что в момент дорожно-транспортного происшествия "
        "видимость была ограничена из-за тумана."
    )
    assert classify_dependency(child, parent) == DependencyKind.INDEPENDENT


def test_child_contains_long_verbatim_insert_from_parent() -> None:
    fragment = ("дословный фрагмент протокола судебного заседания " * 8).strip()
    assert len(fragment) >= 200

    parent = f"Начало документа. {fragment} Конец документа."
    child = f"Иная преамбула. {fragment} Иные выводы суда."
    assert classify_dependency(child, parent) == DependencyKind.PARTIALLY_DEPENDENT


def test_empty_text_is_unknown() -> None:
    text = "Непустой текст документа."
    assert classify_dependency("", text) == DependencyKind.UNKNOWN
    assert classify_dependency(text, "   ") == DependencyKind.UNKNOWN
    assert classify_dependency("", "") == DependencyKind.UNKNOWN


def test_similarity_is_symmetric() -> None:
    left = "Суд удовлетворил исковые требования в полном объёме."
    right = "Суд удовлетворил исковые требования частично."
    assert similarity(left, right) == similarity(right, left)


def test_find_verbatim_fragment_finds_insertion_at_least_200_chars() -> None:
    fragment = ("важная дословная вставка из первичного документа " * 6).strip()
    assert len(fragment) >= 200

    parent = f"Преамбула. {fragment} Завершение."
    child = f"Другой заголовок. {fragment} Другой вывод."
    found = find_verbatim_fragment(child, parent, min_len=200)
    assert found is not None
    assert len(found) >= 200
    assert found in parent
    assert found in child


def test_find_verbatim_fragment_returns_none_for_short_coincidence() -> None:
    # Общий кусок намеренно короче порога: функция не должна считать его
    # «дословной вставкой» для зависимости.
    short_common = "короткое совпадение"
    assert len(short_common) < 200
    parent = f"Начало {short_common} конец документа."
    child = f"Другое начало {short_common} иной конец."
    assert find_verbatim_fragment(child, parent, min_len=200) is None


def test_normalize_removes_yo_case_and_extra_spaces() -> None:
    raw = "  Ёжик,   приехал  в  Санкт-Петербург!  "
    assert normalize(raw) == "ежик приехал в санкт-петербург"
