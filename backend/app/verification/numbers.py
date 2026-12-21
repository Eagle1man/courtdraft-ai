"""Единая нормализация денежных сумм в копейках.

До этого модуля одно и то же число считалось по-разному в трёх местах:
движок резал копейки, eval_draft считал их в int, eval_harness — в целые
рубли с допуском ±1. Из-за этого «13/13 совпало» нельзя было сравнить с
«7/16 совпало». Здесь один канон: сумма → целое число копеек (Decimal,
ROUND_HALF_UP).
"""

from __future__ import annotations

import contextlib
import re
from decimal import ROUND_HALF_UP, Decimal

_AMOUNT_RE = re.compile(r"(?<![\d.,])(\d{1,3}(?:[ \u00a0]\d{3})+|\d+)(?:[.,](\d{1,2}))?(?![\d])")
_KOPECK = Decimal("0.01")


def to_kopecks(whole: str, fraction: str | None = None) -> int:
    """Сумма в рублях (и опционально копейках) → копейки."""
    digits = whole.replace(" ", "").replace("\u00a0", "").replace(",", ".")
    value = Decimal(digits + (f".{fraction}" if fraction else ""))
    return int((value.quantize(_KOPECK, rounding=ROUND_HALF_UP) * 100).to_integral_value())


def amounts_kopecks(text: str) -> set[int]:
    """Все числа текста как суммы в копейках (фильтр мелких — на вызывающем)."""
    found: set[int] = set()
    for match in _AMOUNT_RE.finditer(text or ""):
        with contextlib.suppress(Exception):
            value = to_kopecks(match.group(1), match.group(2))
            if value:
                found.add(value)
    return found


def normalize_amount_strings(values: list[str] | set[str]) -> set[str]:
    """Привести уже извлечённые суммы EvidencePack к канону «копейки»."""
    result: set[str] = set()
    for raw in values:
        cleaned = str(raw).replace("\u00a0", " ").strip()
        match = _AMOUNT_RE.search(cleaned)
        if match is None:
            continue
        with contextlib.suppress(Exception):
            result.add(str(to_kopecks(match.group(1), match.group(2))))
    return result


_MONEY_RE = re.compile(
    _AMOUNT_RE.pattern + r"\s*(?:руб(?:л(?:ей|я|ь))?|₽|коп(?:еек|ей|ек)?)",
    re.IGNORECASE,
)
_CURRENCY_RE = re.compile(r"руб|₽|коп", re.IGNORECASE)


def money_amounts_kopecks(text: str) -> set[int]:
    """Денежные суммы: число рядом с валютой, в копейках.

    Даты, номера статей и ИНН сюда не попадают — именно они давали 123
    ложных «выдуманных числа» в аудите groundedness.
    """
    found: set[int] = set()
    for match in _MONEY_RE.finditer(text or ""):
        with contextlib.suppress(Exception):
            value = to_kopecks(match.group(1), match.group(2))
            if value:
                found.add(value)
    return found


def amounts_str(text: str) -> set[str]:
    """То же, что amounts_kopecks, но строками — для сравнения в движке."""
    return {str(value) for value in amounts_kopecks(text)}
