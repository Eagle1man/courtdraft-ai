"""Сравнение заявленного расчёта с обоснованным по строкам таблиц.

В делах 045–060 эталонная сумма лежит не в одной итоговой строке, а в
таблице «По данным истца | Верный расчёт (суд)». Одна итоговая цифра
скрывает природу ошибки (аванс, депозит, остатки, лимит, двойное
взыскание). Модуль читает таблицу построчно и возвращает каждое
расхождение с подписью строки и обеими суммами.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_MONEY_RE = re.compile(r"(\d[\d\s\u00a0]{0,15}(?:[.,]\d{1,2})?)")
_CLAIM_HEADERS = (
    "по данным истца",
    "заявлено истцом",
    "первоначально",
    "заявлено",
)
_RIGHT_HEADERS = (
    "верный расчёт",
    "верный расчет",
    "по суду",
    "после уточнения",
    "по договору",
    "верно по",
)


@dataclass(frozen=True)
class CalcPair:
    item: str
    claimed: float
    court: float


def calculation_pairs(text: str) -> list[CalcPair]:
    """Пары «заявлено / обоснованно» из таблиц материалов."""
    pairs: list[CalcPair] = []
    seen: set[tuple[str, float, float]] = set()
    claim_col = right_col = None
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        header_like = any(
            word in " ".join(cells).lower()
            for word in ("наименование", "показатель", "период", "мес.", "дней", "ставка")
        ) and not any(_amount(cell) for cell in cells)
        if header_like:
            header = _header_columns(cells)
            claim_col, right_col = header if header else (None, None)
            continue
        if claim_col is None or right_col is None:
            continue
        if max(claim_col, right_col) >= len(cells):
            continue
        label = cells[0].strip("* ")
        if re.match(r"^(дни|мес|количество|ставка|период)\b", label, re.I):
            continue
        claimed = _amount(cells[claim_col])
        justified = _amount(cells[right_col])
        if claimed is None or justified is None or claimed <= justified + 1:
            continue
        key = (label, claimed, justified)
        if key in seen:
            continue
        seen.add(key)
        pairs.append(CalcPair(label, claimed, justified))
    return pairs


@dataclass(frozen=True)
class CalcFinding:
    kind: str  # CALCULATION_OVERSTATED | OFFSET_NOT_APPLIED
    severity: str  # HIGH | MEDIUM
    reason: str
    quote: str = ""


def _amount(cell: str) -> float | None:
    match = _MONEY_RE.search(cell.replace("\u00a0", " "))
    if not match:
        return None
    try:
        value = float(match.group(1).replace(" ", "").replace(",", "."))
    except ValueError:
        return None
    return value if 0 < value < 10**12 else None


def _header_columns(cells: list[str]) -> tuple[int, int] | None:
    claim = next(
        (
            i
            for i, cell in enumerate(cells)
            if any(h in cell.lower() for h in _CLAIM_HEADERS)
        ),
        None,
    )
    right = next(
        (
            i
            for i, cell in enumerate(cells)
            if any(h in cell.lower() for h in _RIGHT_HEADERS)
        ),
        None,
    )
    if claim is None or right is None or claim == right:
        return None
    return claim, right


def compare_calculation_tables(text: str) -> list[CalcFinding]:
    findings: list[CalcFinding] = []
    seen: set[tuple[str, float, float]] = set()
    claim_col = right_col = None
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        header_like = any(
            word in " ".join(cells).lower()
            for word in ("наименование", "показатель", "период", "мес.", "дней", "ставка")
        ) and not any(_amount(cell) for cell in cells)
        if header_like:
            header = _header_columns(cells)
            claim_col, right_col = header if header else (None, None)
            continue
        if claim_col is None or right_col is None:
            continue
        label = cells[0].strip("* ")
        if re.match(r"^(дни|мес|количество|ставка|период)\b", label, re.I):
            continue
        if max(claim_col, right_col) >= len(cells):
            continue
        label = cells[0].strip("* ")
        claimed = _amount(cells[claim_col])
        justified = _amount(cells[right_col])
        if claimed is None or justified is None:
            continue
        if claimed <= justified + 1:
            continue
        key = (label, claimed, justified)
        if key in seen:
            continue
        seen.add(key)
        delta = claimed - justified
        findings.append(
            CalcFinding(
                kind="CALCULATION_OVERSTATED",
                severity="HIGH" if delta / max(justified, 1) > 0.05 else "MEDIUM",
                reason=(
                    f"по строке «{label}» заявлено {claimed:,.2f} ₽, "
                    f"обоснованно {justified:,.2f} ₽ — завышение "
                    f"{delta:,.2f} ₽"
                ),
                quote=line[:200],
            )
        )
    return findings
