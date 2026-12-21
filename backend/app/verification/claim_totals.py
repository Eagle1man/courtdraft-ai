"""Сверка просительной части с ценой иска и的材料ами.

Раньше «суммы суда найдены» проверялось пересечением множеств: удвоение
позиции в просительной части не замечалось, а потерянная пеня ( St. 236 ТК)
не меняла цену иска. Здесь считается сумма позиций и сравнивается с ценой.
"""

from __future__ import annotations

import contextlib
import re
from dataclasses import dataclass

_REQUEST_RE = re.compile(r"ПРОШУ|ПРОСИМ|ПРОСИТ", re.IGNORECASE)
_END_RE = re.compile(r"Приложени|Дата:|Подпись", re.IGNORECASE)
_FEE_WORD_RE = re.compile(r"пошлин|издерж|расход", re.IGNORECASE)
_ITEM_RE = re.compile(r"взыскать|присудить|возложить", re.IGNORECASE)


@dataclass(frozen=True)
class TotalFinding:
    kind: str  # EXACT_TOTAL_MISMATCH | DOUBLE_RECOVERY
    severity: str
    reason: str
    quote: str = ""


def _request_block(text: str) -> str:
    match = _REQUEST_RE.search(text or "")
    if match is None:
        return ""
    tail = (text or "")[match.end() :]
    end = _END_RE.search(tail)
    return tail[: end.start()] if end else tail


def _money_in_line(line: str, skip_fee: bool = True) -> list[int]:
    from app.verification.numbers import _AMOUNT_RE, to_kopecks

    out: list[int] = []
    for match in _AMOUNT_RE.finditer(line):
        context = line[max(0, match.start() - 12) : match.end() + 24].lower()
        if skip_fee and re.search(r"пошлин|издерж|расход", context):
            continue
        with contextlib.suppress(Exception):
            value = to_kopecks(match.group(1), match.group(2))
            if value:
                out.append(value)
    return out


def claim_items(text: str) -> list[tuple[int, str]]:
    """Позиции просительной части: (сумма в копейках, строка)."""
    items: list[tuple[int, str]] = []
    for raw in _request_block(text).splitlines():
        line = raw.strip()
        if not line or not _ITEM_RE.search(line):
            continue
        amounts = _money_in_line(line)
        if not amounts:
            continue
        # в строке могут быть и даты/ ставки; требование — максимальная сумма
        items.append((max(amounts), line[:200]))
    return items


def check_totals(text: str, stated_price_kopecks: int | None) -> list[TotalFinding]:
    """Сумма требований против цены иска и дубликатов."""
    items = claim_items(text)
    findings: list[TotalFinding] = []
    if not items:
        return findings

    seen: dict[int, str] = {}
    for amount, line in items:
        if amount in seen:
            findings.append(
                TotalFinding(
                    kind="DOUBLE_RECOVERY",
                    severity="HIGH",
                    reason=(
                        f"одна и та же сумма {amount / 100:,.2f} ₽ встречается "
                        "в двух пунктах просительной части — проверьте двойное взыскание"
                    ),
                    quote=line,
                )
            )
        else:
            seen[amount] = line

    if stated_price_kopecks is not None and items:
        total = sum(amount for amount, _ in items)
        # Ценная сумма иска по наследству/доле может быть больше просительной
        # части на порядок — это другая метрика, а не потерянная позиция.
        if stated_price_kopecks > 5 * total:
            return findings
        if abs(total - stated_price_kopecks) > 100:  # > 1 руб.
            findings.append(
                TotalFinding(
                    kind="EXACT_TOTAL_MISMATCH",
                    severity="HIGH",
                    reason=(
                        f"сумма позиций просительной части {total / 100:,.2f} ₽ "
                        f"не совпадает с ценой иска {stated_price_kopecks / 100:,.2f} ₽ "
                        f"(разница {(total - stated_price_kopecks) / 100:,.2f} ₽)"
                    ),
                    quote="; ".join(line for _, line in items[:3])[:200],
                )
            )
    return findings
