"""Практика судьи: пометка актов и отбор похожих по нормам."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from judge_practice import JudgePracticeError, norm_overlap, select_relevant, tag_judge
from models import DocCandidate, PracticeText

KEY = "jg_0123456789abcdef"
URL = "https://sudact.ru/regular/doc/AbCd123456/"
TODAY = date.today()


def _item(
    doc_ref: str,
    days_ago: int,
    articles: tuple[str, ...],
    *,
    judge_key: str | None = KEY,
) -> PracticeText:
    return PracticeText(
        doc_ref=doc_ref,
        content_hash="c" * 64,
        title="Решение по гражданскому делу № 2-1234/2025",
        text="Текст судебного акта.",
        source_url=URL,
        court="Ленинский районный суд",
        instance="первая инстанция",
        date=TODAY - timedelta(days=days_ago),
        level="суд первой инстанции",
        trust="official",
        articles=articles,
        judge_key=judge_key,
    )


def test_tag_judge_adds_key_without_touching_text() -> None:
    document = DocCandidate(
        url=URL,
        kind="practice",
        requisites={"court": "Ленинский районный суд"},
        text="Текст судебного акта.",
        trust="aggregator",
    )

    tagged = tag_judge(document, KEY)

    assert tagged.requisites["judge_key"] == KEY
    assert tagged.text == document.text
    assert "judge_key" not in document.requisites


def test_tag_judge_rejects_invalid_key() -> None:
    document = DocCandidate(url=URL, kind="practice", text="Текст.", trust="official")
    with pytest.raises(JudgePracticeError):
        tag_judge(document, "судья-иванов")


def test_norm_overlap_is_article_level() -> None:
    item = _item("docs_00001", 10, ("ст. 75 УПК", "ст. 199 УПК"))

    assert norm_overlap(item, ["ст. 75 ч.1 УПК", "ст. 105 УК"]) == 1
    assert norm_overlap(item, ["ст. 75 УПК", "ст. 199 ч.2 УПК"]) == 2
    assert norm_overlap(item, []) == 0


def test_select_relevant_ranks_by_overlap_then_date() -> None:
    two = _item("docs_00001", 30, ("ст. 75 УПК", "ст. 199 УПК"))
    one_old = _item("docs_00002", 60, ("ст. 75 УПК",))
    one_new = _item("docs_00003", 5, ("ст. 199 УПК",))
    unrelated = _item("docs_00004", 1, ("ст. 105 УК",))

    selected = select_relevant(
        [unrelated, one_old, one_new, two],
        ["ст. 75 УПК", "ст. 199 УПК"],
    )

    assert [(item.doc_ref, overlap) for item, overlap in selected] == [
        ("docs_00001", 2),
        ("docs_00003", 1),
        ("docs_00002", 1),
    ]


def test_select_relevant_skips_untagged_items() -> None:
    tagged = _item("docs_00001", 10, ("ст. 75 УПК",))
    untagged = _item("docs_00002", 9, ("ст. 75 УПК",), judge_key=None)

    selected = select_relevant([tagged, untagged], ["ст. 75 УПК"])

    assert [item.doc_ref for item, _ in selected] == ["docs_00001"]


def test_select_relevant_respects_limit_and_threshold() -> None:
    items = [
        _item("docs_00001", 10, ("ст. 75 УПК", "ст. 199 УПК")),
        _item("docs_00002", 20, ("ст. 75 УПК",)),
    ]

    assert len(select_relevant(items, ["ст. 75 УПК", "ст. 199 УПК"], limit=1)) == 1
    assert select_relevant(items, ["ст. 105 УК"]) == []
    assert len(select_relevant(items, ["ст. 75 УПК"], min_overlap=2)) == 0


def test_select_relevant_rejects_bad_parameters() -> None:
    with pytest.raises(JudgePracticeError):
        select_relevant([], ["ст. 75 УПК"], limit=0)
    with pytest.raises(JudgePracticeError):
        select_relevant([], ["ст. 75 УПК"], min_overlap=0)
