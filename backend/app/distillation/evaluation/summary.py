"""Метрика качества summary для CDTP-оценки.

В val-наборе эталонный summary может отсутствовать. В этом случае метрика
не должна притворяться нулевым качеством модели: отсутствие эталона —
«не измерено», а не «ноль».
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from pydantic import Field

from app.distillation.schema import CdtpModel

_TOKEN_RE = re.compile(r"[^\W_]+", flags=re.UNICODE)
_STOP_WORDS = frozenset(
    {
        "и",
        "в",
        "во",
        "на",
        "по",
        "с",
        "со",
        "к",
        "о",
        "об",
        "от",
        "до",
        "из",
        "за",
        "для",
        "что",
        "это",
        "как",
        "при",
        "не",
        "или",
        "а",
        "но",
    }
)


class SummaryScore(CdtpModel):
    """Результат сравнения предсказанного summary с эталоном."""

    f1: float = Field(ge=0.0, le=1.0)
    precision: float = Field(ge=0.0, le=1.0)
    recall: float = Field(ge=0.0, le=1.0)
    gold_present: bool
    predicted_present: bool


class SummaryAggregate(CdtpModel):
    """Агрегат по набору примеров.

    ``mean_f1`` считается только по записям, где эталон присутствует.
    Если таких записей нет, значение ``None`` означает «не измерено».
    """

    mean_f1: float | None
    gold_present: int
    total: int
    coverage: float


def _clamp01(value: float) -> float:
    """Зажать метрику в допустимый диапазон [0, 1]."""
    if value <= 0.0:
        return 0.0
    if value >= 1.0:
        return 1.0
    return value


def normalize_tokens(text: str) -> set[str]:
    """Нормализовать текст в множество значимых токенов."""
    normalized = text.lower().replace("ё", "е")
    tokens: set[str] = set()
    for match in _TOKEN_RE.finditer(normalized):
        token = match.group(0)
        if len(token) < 3:
            continue
        if token in _STOP_WORDS:
            continue
        tokens.add(token)
    return tokens


def _as_text(value: object) -> str:
    """Привести значение к тексту для скоринга; не-строки считаются пустыми."""
    if not isinstance(value, str):
        return ""
    return value.strip()


def score_summary(predicted: object, gold: object) -> SummaryScore:
    """Посчитать token-F1 между предсказанием и эталоном."""
    gold_text = _as_text(gold)
    predicted_text = _as_text(predicted)
    gold_present = bool(gold_text)
    predicted_present = bool(predicted_text)

    if not gold_present or not predicted_present:
        return SummaryScore(
            f1=0.0,
            precision=0.0,
            recall=0.0,
            gold_present=gold_present,
            predicted_present=predicted_present,
        )

    gold_tokens = normalize_tokens(gold_text)
    predicted_tokens = normalize_tokens(predicted_text)
    overlap = len(predicted_tokens & gold_tokens)

    precision = overlap / len(predicted_tokens) if predicted_tokens else 0.0
    recall = overlap / len(gold_tokens) if gold_tokens else 0.0
    denom = precision + recall
    f1 = (2.0 * precision * recall / denom) if denom > 0.0 else 0.0

    return SummaryScore(
        f1=_clamp01(f1),
        precision=_clamp01(precision),
        recall=_clamp01(recall),
        gold_present=True,
        predicted_present=True,
    )


def aggregate_summary(scores: Sequence[SummaryScore]) -> SummaryAggregate:
    """Агрегировать summary-метрики, игнорируя записи без эталона."""
    total = len(scores)
    gold_scores = [score for score in scores if score.gold_present]
    gold_present = len(gold_scores)
    coverage = (gold_present / total) if total > 0 else 0.0
    mean_f1 = (
        _clamp01(sum(score.f1 for score in gold_scores) / gold_present)
        if gold_present > 0
        else None
    )
    return SummaryAggregate(
        mean_f1=mean_f1,
        gold_present=gold_present,
        total=total,
        coverage=_clamp01(coverage),
    )
