"""Итоговая сумма требования из расчётного документа.

Зачем отдельно от ``requirements``: там окно требования начинается с
глагола «взыскать», потому что оно рассчитано на текст иска. В материалах
дела расчёт выглядит иначе — «Основной долг — 300 000. Итого требования:
360 000». Глагола нет, окно не открывается, сумма не извлекается, и дальше
по цепочке не считается ни цена иска, ни пошлина, ни подсудность.

Модуль разбирает только строки-итоги и подписи сумм. Он не решает, что
взыскать: он отвечает на вопрос «какая сумма написана итогом», а решение
остаётся за человеком.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_MONEY_RE = re.compile(r"(?<![\d.,])(\d{1,3}(?:[ \u00a0]\d{3})+|\d+)(?:[.,](\d{1,2}))?(?![\d])")

#: Строка-итог. «Итого требования», «Итого обоснованные требования
#: (по суду)», «Итого —», «Итого 22 000» — всё это итог.
_TOTAL_RE = re.compile(r"\b(?:итого|всего)\b", re.IGNORECASE)

#: Подписи сумм, если строки «Итого» нет вовсе (дело 004: перерасчёт без
#: итоговой строки). Порядок важен: сначала то, что заявлено истцом.
_LABELS: tuple[re.Pattern[str], ...] = (
    re.compile(r"сумм\w*\s+долга", re.IGNORECASE),
    re.compile(r"основн\w*\s+долг", re.IGNORECASE),
    re.compile(r"возврат\s+предоплат", re.IGNORECASE),
    re.compile(r"стоимость\s+устранения", re.IGNORECASE),
    re.compile(r"не\s+выполнено", re.IGNORECASE),
    re.compile(r"\bостаток\b", re.IGNORECASE),
)


_LABEL_MONEY_RE = re.compile(r"(\d[\d\s\u00a0]{0,12})\s*(?:руб(?:л(?:ей|я|ь))?|₽)", re.IGNORECASE)


@dataclass(frozen=True)
class CalcTotal:
    """Итог расчёта с указанием, откуда он взят."""

    amount: float
    label: str
    quote: str


def _to_amount(whole: str, frac: str | None) -> float | None:
    cleaned = whole.replace(" ", "").replace("\u00a0", "")
    try:
        value = float(cleaned + (f".{frac}" if frac else ""))
    except ValueError:
        return None
    if value <= 0 or value > 10**12:
        return None
    return value


def _last_amount(line: str) -> float | None:
    """Последняя сумма в строке.

    В итоговой строке их обычно одна. В строке с формулой
    («300 000 × 0,20 × (365 / 365) = 60 000») последняя — результат,
    а не слагаемое.
    """
    matches = list(_MONEY_RE.finditer(line))
    # «… 10 263,29 … рубля 29 копеек»: голые «29 копеек» — не итог, а
    # дробная часть уже найденной суммы.
    decimal_matches = [match for match in matches if match.group(2)]
    if decimal_matches:
        matches = decimal_matches
    amount = None
    for match in matches:
        parsed = _to_amount(match.group(1), match.group(2))
        if parsed is not None:
            amount = parsed
    return amount


def _clean(line: str) -> str:
    return re.sub(r"\s+", " ", line.replace("\xa0", " ")).strip()


def totals_from_text(text: str) -> list[CalcTotal]:
    """Все строки-итоги документа, в порядке появления."""
    found: list[CalcTotal] = []
    for raw in (text or "").splitlines():
        line = _clean(raw)
        if not line or not _TOTAL_RE.search(line):
            continue
        amount = _last_amount(line)
        if amount is None:
            continue
        found.append(CalcTotal(amount=amount, label="итого", quote=line[:200]))
    return found


def total_from_text(text: str) -> CalcTotal | None:
    """Итог расчёта: строка «Итого», иначе подписанная сумма.

    «Итого обоснованные требования (по суду)» предпочтительнее суммы
    истца: это сумма, которую расчёт признаёт обоснованной. Обе остаются
    в тексте, но цена иска и пошлина считаются от итога.
    """
    explicit = totals_from_text(text)
    if explicit:
        return explicit[-1]
    for raw in (text or "").splitlines():
        line = _clean(raw)
        if not line:
            continue
        for label in _LABELS:
            if not label.search(line):
                continue
            # Подпись без валюты — слишком слабый признак: в расписке
            # «проценты из расчёта 20% годовых» давало цену иска 20 руб.
            money = _LABEL_MONEY_RE.search(line)
            if money is None:
                continue
            amount = _to_amount(money.group(1).replace(",", "."), None)
            if amount is None:
                continue
            return CalcTotal(amount=amount, label=label.pattern, quote=line[:200])
    return None


# ── Таблица «Верный расчёт (суд)» ─────────────────────────────────────


def court_total_from_text(text: str) -> CalcTotal | None:
    """Итог из колонки «Верный расчёт (суд)» таблицы расчёта.

    В делах 023/026/032/035/036 итог даётся не отдельной строкой, а
    второй колонкой таблицы: «Итого | 450 000 | 380 000». Первая колонка —
    сумма истца, вторая — сумма, которую признал суд. Для проверки иска
    нужна вторая: именно её можно противопоставить заявленной цене.
    """
    lines = (text or "").splitlines()
    column = None
    for raw in lines:
        cells = [c.strip() for c in raw.strip().strip("|").split("|")]
        header_idx = next(
            (
                i
                for i, cell in enumerate(cells)
                if "верный расч" in cell.lower()
                or "по договору (верно)" in cell.lower()
                or "по суду" in cell.lower()
            ),
            None,
        )
        if header_idx is not None:
            column = header_idx
            continue
        if column is None or header_idx is not None:
            continue
        if len(cells) <= column:
            continue
        label = cells[0].lower()
        if not any(word in label for word in ("итого", "разница", "всего")):
            continue
        money = _MONEY_RE.search(cells[column].replace("\u00a0", " "))
        if money is None:
            continue
        amount = _to_amount(money.group(1).replace(",", "."), None)
        if amount is None:
            continue
        return CalcTotal(amount=amount, label="верный расчёт", quote=_clean(raw)[:200])
    return None


def total_from_texts(texts: list[str]) -> CalcTotal | None:
    """Итог по нескольким документам: первый документ, где он есть."""
    for text in texts:
        found = court_total_from_text(text) or total_from_text(text)
        if found is not None:
            return found
    return None
