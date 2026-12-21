"""Детерминированное ранжирование выдержек по юридическим сигналам.

Выдержки идут в модель в порядке нарезки, но для юридической проверки
важнее фрагменты с суммами, датами, отрицаниями, процессуальными событиями
и ссылками на нормы. Ранжирование здесь — чистая функция без побочных
эффектов: одинаковый вход даёт одинаковый порядок.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from app.criminal.excerpts import Excerpt

# Суммы: группы тысяч через пробел/неразрывный пробел, опциональные копейки
# и/или валютное обозначение. Примеры: «150 000 руб.», «1 000,50 руб.»,
# «5000₽».
_AMOUNT_RE = re.compile(
    r"\b\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?:[.,]\d{2})?"
    r"(?:\s*(?:руб(?:л(?:ей|я|ь))?\.?|коп(?:еек|ейки|ейка)?\.?|₽))?"
    r"|"
    r"\b\d+(?:[.,]\d{2})?\s*(?:руб(?:л(?:ей|я|ь))?\.?|коп(?:еек|ейки|ейка)?\.?|₽)",
    re.IGNORECASE,
)

# Календарные даты: dd.mm.yyyy и yyyy-mm-dd.
_DATE_RE = re.compile(r"\b\d{1,2}\.\d{1,2}\.\d{4}\b|\b(?:19|20)\d{2}-\d{1,2}-\d{1,2}\b")

# Отрицания: фиксированный набор маркеров из требований.
_NEGATION_RE = re.compile(
    r"не был\b|не является\b|не\s|нет\s|отсутств",
    re.IGNORECASE,
)

# Процессуальные маркеры: стемы/префиксы, чтобы ловить формы слова.
_PROCEDURAL_RE = re.compile(
    r"суд\b|заседани|определил|решил|установил|ходатайств",
    re.IGNORECASE,
)

# Нормативные ссылки: элементы пунктов/частей/статей и коды.
_NORM_RE = re.compile(
    r"ст\.\s*|статья\b|ч\.\s*|п\.\s*"
    r"|(?<![А-Яа-яЁёA-Za-z])(?:ГК|УК|ГПК|УПК|КАС|ТК|НК)(?:\s*РФ)?(?![А-Яа-яЁёA-Za-z])",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class RankWeights:
    """Веса сигналов ранжирования. Сумма по умолчанию равна 1.0."""

    amount: float = 0.30
    date: float = 0.20
    negation: float = 0.15
    procedural: float = 0.15
    norm: float = 0.10
    length: float = 0.10


@dataclass(frozen=True)
class ExcerptSignals:
    """Сырые сигналы, извлечённые из текста выдержки."""

    amounts: int
    dates: int
    negations: int
    procedural: int
    norms: int
    length: int


def _count(pattern: re.Pattern[str], text: str) -> int:
    return len(pattern.findall(text))


def signals(text: str) -> ExcerptSignals:
    """Извлечь детерминированные сигналы из текста."""
    return ExcerptSignals(
        amounts=_count(_AMOUNT_RE, text),
        dates=_count(_DATE_RE, text),
        negations=_count(_NEGATION_RE, text),
        procedural=_count(_PROCEDURAL_RE, text),
        norms=_count(_NORM_RE, text),
        length=len(text),
    )


def _saturated(count: int) -> float:
    """Насыщение счётчика: лишние повторы не доминируют над другими сигналами."""
    return min(count, 3) / 3


def signal_score(values: ExcerptSignals, weights: RankWeights = RankWeights()) -> float:
    """Посчитать взвешенный score в диапазоне [0, 1]."""
    length_score = 1.0 - min(1.0, abs(values.length - 600) / 1200)
    total = (
        weights.amount * _saturated(values.amounts)
        + weights.date * _saturated(values.dates)
        + weights.negation * _saturated(values.negations)
        + weights.procedural * _saturated(values.procedural)
        + weights.norm * _saturated(values.norms)
        + weights.length * length_score
    )
    if total < 0.0:
        return 0.0
    if total > 1.0:
        return 1.0
    return total


def score_text(text: str, weights: RankWeights = RankWeights()) -> float:
    """Удобная обёртка: сигналы + score для произвольного текста."""
    return signal_score(signals(text), weights)


def rank_excerpts(
    excerpts: Sequence[Excerpt], weights: RankWeights = RankWeights()
) -> list[Excerpt]:
    """Отсортировать выдержки по score убыв., при равенстве — по number возр."""
    scored = [(score_text(item.text, weights), item.number, item) for item in excerpts]
    scored.sort(key=lambda row: (-row[0], row[1]))
    return [item for _, _, item in scored]


def select_with_budget(
    excerpts: Sequence[Excerpt],
    *,
    max_items: int,
    max_chars: int,
    weights: RankWeights = RankWeights(),
) -> list[Excerpt]:
    """Выбрать лучшие выдержки, укладываясь в лимиты количества и символов.

    Сначала ранжируем, затем набираем в порядке score. Выдержка длиннее
    max_chars пропускается целиком, чтобы не терять хвост без явного решения.
    Результат сохраняет порядок по score.
    """
    if max_items <= 0 or max_chars <= 0:
        return []

    ranked = rank_excerpts(excerpts, weights)
    selected: list[Excerpt] = []
    total_chars = 0
    for item in ranked:
        if len(selected) >= max_items:
            break
        item_len = len(item.text)
        if item_len > max_chars:
            continue
        if total_chars + item_len > max_chars:
            continue
        selected.append(item)
        total_chars += item_len
    return selected
