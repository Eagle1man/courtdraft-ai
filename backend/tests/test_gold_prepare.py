"""Проверки подготовки входа для страницы Gold-разметки."""

from __future__ import annotations

import json
from pathlib import Path

from scripts.gold_prepare import (
    build_facts,
    build_pairs,
    first_amount,
    guess_type,
    is_candidate,
    split_sentences,
)

TEXT = (
    "Поставщик обязался передать товар до 01.02.2020. "
    "Покупатель оплатил 150 000 руб. по договору поставки. "
    "Ответчик не поставил товар в срок и не вернул предоплату. "
    "Суд установил, что обязательство не исполнено."
)


def test_split_sentences_returns_exact_slices() -> None:
    spans = split_sentences(TEXT)
    assert spans
    for start, end, sentence in spans:
        assert TEXT[start:end] == sentence


def test_amount_is_extracted_from_thousands() -> None:
    assert first_amount("Оплачено 150 000 руб. 00 коп.") == 150000.0


def test_candidate_requires_signal() -> None:
    assert is_candidate("Покупатель оплатил 150 000 руб. по договору поставки.")
    assert not is_candidate("Стороны встретились.")


def test_short_line_with_amount_is_a_candidate() -> None:
    """«Цена иска: 223 430,35 руб.» — 27 знаков, и общий порог её выбрасывал."""
    assert is_candidate("Цена иска: 223 430,35 руб.")
    assert is_candidate("Сумма займа: 250 000,00 руб.")


def test_short_line_without_signal_is_not_a_candidate() -> None:
    assert not is_candidate("2 | Копия | 1")
    assert not is_candidate("Суд решил:")


def test_split_sentences_keeps_short_lines_with_amounts() -> None:
    text = "Остаток основного долга: 200 000,00 руб.\n\nЦена иска: 223 430,35 руб.\n"
    quotes = [sentence for _, _, sentence in split_sentences(text)]
    assert any("Цена иска" in quote for quote in quotes)


def test_split_does_not_break_after_year_abbreviation() -> None:
    """«28.06.2012 г.» — дата целиком, а не обрубок «Однако 28.06.2012 г.»."""
    text = "Однако 28.06.2012 г. произошло дорожно-транспортное происшествие при выезде."
    quotes = [sentence for _, _, sentence in split_sentences(text)]
    assert quotes == [text]


def test_split_does_not_break_after_article_abbreviation() -> None:
    text = "Расчёт процентов по ст. 395 ГК РФ за период просрочки приложен к иску."
    quotes = [sentence for _, _, sentence in split_sentences(text)]
    assert quotes == [text]


def test_split_does_not_break_after_initials() -> None:
    text = "Иск подан И. И. Ивановым 15.03.2025 в мировой суд участка № 3."
    quotes = [sentence for _, _, sentence in split_sentences(text)]
    assert quotes == [text]


def test_split_breaks_at_newline_even_after_abbreviation() -> None:
    """Перевод строки — структура документа, а не часть предложения."""
    text = "Оплата по договору 150 000 руб.\nЦена иска: 150 000,00 руб."
    quotes = [sentence for _, _, sentence in split_sentences(text)]
    assert len(quotes) == 2
    assert quotes[1].startswith("Цена иска")


def test_split_breaks_at_real_sentence_end() -> None:
    text = "Суд установил состав правонарушения. Ответчик вину не признал."
    quotes = [sentence for _, _, sentence in split_sentences(text)]
    assert len(quotes) == 2


def test_fact_type_is_guessed_from_words() -> None:
    assert guess_type("Оплата произведена платёжным поручением") == "PAYMENT"
    assert guess_type("Товар передан по накладной") == "DELIVERY"


def test_build_facts_is_deterministic_and_ids_are_sequential() -> None:
    documents = [("case-1", "doc-1", TEXT)]
    first = build_facts(documents, 100)
    second = build_facts(documents, 100)
    assert first == second
    assert [item["item_id"] for item in first] == [
        f"f-{index:05d}" for index in range(1, len(first) + 1)
    ]
    assert all(item["quote"] for item in first)


def test_build_pairs_never_pairs_same_document() -> None:
    facts = build_facts([("case-1", "doc-1", TEXT)], 100)
    assert build_pairs(facts, 100) == []


def test_build_pairs_prefers_shared_signals() -> None:
    documents = [
        ("case-1", "01-иск", "10.02.2024 между сторонами заключён договор займа на 100 000 руб."),
        ("case-1", "02-расписка", "10.02.2024 я получил по договору займа 100 000 руб."),
        ("case-1", "03-отзыв", "15.05.2024 стороны обсуждали порядок возврата долга."),
    ]
    facts = build_facts(documents, 100)
    pairs = build_pairs(facts, 10)

    assert pairs
    first = pairs[0]
    assert first["mention_a"]["source_id"] != first["mention_b"]["source_id"]
    quotes = first["mention_a"]["quote"] + first["mention_b"]["quote"]
    assert "10.02.2024" in quotes
    assert pairs[0]["mention_a"].get("source_id")


def test_headings_are_not_paired() -> None:
    """Заголовок раздела не сравнивают по смыслу: в парах он только мешает."""
    documents = [
        ("case-1", "01-иск", "10.02.2024 заключён договор займа на 100 000 руб."),
        ("case-1", "05-протокол", "ХОД СУДЕБНОГО ЗАСЕДАНИЯ\n10.02.2024 рассмотрено дело по договору на 100 000 руб."),
        ("case-1", "06-установлено", "ОБСТОЯТЕЛЬСТВА, УСТАНОВЛЕННЫЕ СУДОМ\n10.02.2024 договор на 100 000 руб. подтверждён."),
    ]
    facts = build_facts(documents, 100)
    pairs = build_pairs(facts, 10)
    for pair in pairs:
        for side in ("mention_a", "mention_b"):
            assert not pair[side]["quote"].isupper()


def test_build_pairs_skip_service_notes() -> None:
    documents = [
        ("case-1", "01-иск", "10.02.2024 заключён договор займа на 100 000 руб."),
        ("case-1", "02-расписка", "10.02.2024 получено 100 000 руб. по договору."),
        ("case-1", "03-опись", "Связь с делом: 10.02.2024 договор займа на 100 000 руб. подтверждён."),
    ]
    facts = build_facts(documents, 100)
    pairs = build_pairs(facts, 10)

    for pair in pairs:
        for side in ("mention_a", "mention_b"):
            assert not pair[side]["quote"].startswith("Связь с делом")


def test_output_matches_page_schema(tmp_path: Path) -> None:
    facts = build_facts([("case-1", "doc-1", TEXT)], 10)
    pairs = build_pairs(facts, 10)
    (tmp_path / "facts.json").write_text(
        json.dumps({"task": "facts", "items": facts}, ensure_ascii=False),
        encoding="utf-8",
    )
    payload = json.loads((tmp_path / "facts.json").read_text(encoding="utf-8"))
    assert payload["task"] == "facts"
    for item in payload["items"]:
        assert {"item_id", "case_id", "source_id", "quote", "start", "end"} <= set(item)
    for pair in pairs:
        assert {"pair_id", "case_id", "mention_a", "mention_b"} <= set(pair)


def test_service_files_are_not_used_as_case_material(tmp_path: Path) -> None:
    """CONTROL.md содержит эталонные значения, а не текст дела."""
    case = tmp_path / "case"
    case.mkdir()
    (case / "01-claim.txt").write_text("Оплачено 150 000 руб. по договору поставки.", encoding="utf-8")
    (case / "CONTROL.md").write_text("amount = 150000 рублей", encoding="utf-8")

    from scripts.gold_prepare import main

    out = tmp_path / "out"
    code = main(["--source", str(case), "--out", str(out), "--max-facts", "10", "--max-pairs", "10"])
    assert code == 0
    payload = json.loads((out / "input-facts.json").read_text(encoding="utf-8"))
    sources = {item["source_id"] for item in payload["items"]}
    assert "CONTROL" not in sources
