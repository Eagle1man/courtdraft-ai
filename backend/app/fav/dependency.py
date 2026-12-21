"""Классификация зависимости между документами/фрагментами.

Копия протокола из другого дела не подтверждает факт: если текст произведён
от другого (копия, цитата, пересказ), это один голос, а не два. Модуль
даёт детерминированную эвристику зависимости по текстовому сходству.
"""

from __future__ import annotations

import re
from collections import Counter

from app.fav.schema import DependencyKind

# Пунктуация по краям слов: убираем всё, кроме букв, цифр и подчёркивания,
# чтобы "договор," и "договор" считались одним токеном.
_EDGE_PUNCT_RE = re.compile(r"^[^\w]+|[^\w]+$", re.UNICODE)
# Для схлопывания пробелов.
_WS_RE = re.compile(r"\s+")


def normalize(text: str) -> str:
    """Нормализовать текст для сравнения.

    Нижний регистр, ё->е, схлопывание пробелов, снятие пунктуации по краям
    слов. Внутренняя пунктуация (например, дефис в составном слове) через
    токенизацию не режется намеренно: важнее не склеить разные слова.
    """
    lowered = text.lower().replace("ё", "е")
    tokens = _WS_RE.split(lowered.strip())
    cleaned: list[str] = []
    for token in tokens:
        if not token:
            continue
        stripped = _EDGE_PUNCT_RE.sub("", token)
        if stripped:
            cleaned.append(stripped)
    return " ".join(cleaned)


def _tokens(text: str) -> list[str]:
    normalized = normalize(text)
    if not normalized:
        return []
    return normalized.split(" ")


def similarity(left: str, right: str) -> float:
    """Доля общих токенов (Jaccard) на нормализованном тексте.

    Пустые тексты (без токенов после нормализации) дают 0.0, чтобы пустота
    не считалась «полным совпадением» с пустотой.
    """
    left_tokens = _tokens(left)
    right_tokens = _tokens(right)
    if not left_tokens or not right_tokens:
        return 0.0

    left_counts = Counter(left_tokens)
    right_counts = Counter(right_tokens)
    intersection = sum((left_counts & right_counts).values())
    union = sum((left_counts | right_counts).values())
    if union == 0:
        return 0.0
    return intersection / union


def find_verbatim_fragment(child: str, parent: str, min_len: int = 200) -> str | None:
    """Самый длинный общий дословный фрагмент длиной >= min_len.

    Простая реализация: скользящее окно по более короткой строке с проверкой
    вхождения в более длинную. Идём от максимальной возможной длины вниз,
    поэтому первый найденный фрагмент — самый длинный.
    """
    if min_len <= 0:
        # Нулевая/отрицательная граница не имеет смысла; считаем, что
        # подходящего «значимого» фрагмента нет.
        return None
    if len(child) < min_len or len(parent) < min_len:
        return None

    # Окно двигаем по короткой строке — меньше итераций, проверка `in` по длинной.
    short, long = (child, parent) if len(child) <= len(parent) else (parent, child)
    max_len = len(short)
    for size in range(max_len, min_len - 1, -1):
        for start in range(0, len(short) - size + 1):
            fragment = short[start : start + size]
            if fragment in long:
                return fragment
    return None


def classify_dependency(child: str, parent: str) -> DependencyKind:
    """Классифицировать зависимость child от parent по текстовому сходству.

    UNKNOWN            — любой текст пустой.
    DERIVED            — similarity >= 0.9 (почти дословная копия).
    PARTIALLY_DEPENDENT — есть дословный фрагмент >= 200 символов или
                          similarity >= 0.6.
    INDEPENDENT        — иначе.
    """
    if not child.strip() or not parent.strip():
        return DependencyKind.UNKNOWN

    sim = similarity(child, parent)
    if sim >= 0.9:
        return DependencyKind.DERIVED

    if sim >= 0.6 or find_verbatim_fragment(child, parent, min_len=200) is not None:
        return DependencyKind.PARTIALLY_DEPENDENT

    return DependencyKind.INDEPENDENT
