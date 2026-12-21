"""Практика конкретного судьи: пометка актов и отбор похожих по нормам.

Зачем отдельный модуль. «Превью» по судье — это не поиск вообще, а три шага:
акты судьи помечаются суррогатным ключом, отбираются те, где совпали статьи
задания, и ранжируются по числу совпадений. Никаких ФИО: ключ считает контур А,
сюда приходит только хеш.

Сопоставление — по статье, а не по части-пункту (раздел 6): «ст. 75 ч.1 УПК»
и «ст. 75 УПК» — одна сигнатура.
"""

from __future__ import annotations

from collections.abc import Sequence

from models import JUDGE_KEY_RE, DocCandidate, PracticeText, norm_signature


class JudgePracticeError(ValueError):
    """Некорректный ключ судьи или входные данные отбора."""


def tag_judge(document: DocCandidate, judge_key: str) -> DocCandidate:
    """Пометить акт ключом судьи, не меняя текст и остальные реквизиты."""
    if JUDGE_KEY_RE.match(judge_key) is None:
        raise JudgePracticeError("judge_key ожидается в виде «jg_<hex>»")
    requisites = dict(document.requisites)
    requisites["judge_key"] = judge_key
    return document.model_copy(update={"requisites": requisites})


def norm_overlap(item: PracticeText, norm_refs: Sequence[str]) -> int:
    """Сколько разных статей задания упомянуто в акте."""
    wanted = {signature for ref in norm_refs if (signature := norm_signature(ref)) is not None}
    if not wanted:
        return 0
    actual = {
        signature
        for ref in item.articles
        if (signature := norm_signature(ref)) is not None
    }
    return len(wanted & actual)


def select_relevant(
    items: Sequence[PracticeText],
    norm_refs: Sequence[str],
    *,
    min_overlap: int = 1,
    limit: int = 10,
) -> list[tuple[PracticeText, int]]:
    """Отобрать акты судьи по совпадению норм.

    Порядок: больше совпадений → свежее → стабильный doc_ref. ``min_overlap=1``
    означает «хотя бы одна статья из задания»; акты без совпадений не
    выдаются вовсе, чтобы не выдавать случайную практику за похожую.
    """
    if limit <= 0:
        raise JudgePracticeError("limit должен быть положительным")
    if min_overlap < 1:
        raise JudgePracticeError("min_overlap должен быть не меньше единицы")

    scored = [
        (item, norm_overlap(item, norm_refs))
        for item in items
        if item.judge_key is not None
    ]
    relevant = [pair for pair in scored if pair[1] >= min_overlap]
    relevant.sort(key=lambda pair: (-pair[1], -pair[0].date.toordinal(), pair[0].doc_ref))
    return relevant[:limit]
