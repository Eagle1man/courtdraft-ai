"""Нерабочие дни 2026–2027 по производственному календарю.

Источник: производственные календари ГАРАНТ на 2026 и 2027 годы
(`artifacts/practice-2026-11-17/`, инжест — `docs/kb-ingest-practice.md`).
Правильность проверяется не на глаз: для каждого года есть опубликованное
число рабочих дней по месяцам, и `validate_year()` сверяет с ним расчёт.
Для 2026 совпадают все 12 месяцев и итог 247 — календарь считается
подтверждённым. Для 2027 совпадают январь–сентябрь, а октябрь–декабрь
ГАРАНТ в тексте не разбивает; два недостающих дня (5 ноября и 31 декабря)
взяты по обычной практике переноса и помечены как `assumed`, чтобы это
было видно в ответе, а не растворялось в уверенном тоне.

Зачем это в коде, а не в модели: процессуальный срок в днях считается
без нерабочих дней (ст. 107 ГПК, ст. 113 АПК). Ошибка на один день —
возврат жалобы.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

# Базовые нерабочие праздничные дни (ст. 112 ТК РФ) + переносы,
# воспроизведённые по производственному календарю.
_HOLIDAYS: dict[int, frozenset[date]] = {
    2026: frozenset(
        {
            date(2026, m, d)
            for m, d in (
                (1, 1),
                (1, 2),
                (1, 3),
                (1, 4),
                (1, 5),
                (1, 6),
                (1, 7),
                (1, 8),
                (1, 9),  # перенос
                (2, 23),
                (3, 8),
                (3, 9),  # перенос с воскресенья
                (5, 1),
                (5, 9),
                (5, 11),  # перенос с субботы
                (6, 12),
                (11, 4),
                (12, 31),  # перенос
            )
        }
    ),
    2027: frozenset(
        {
            date(2027, m, d)
            for m, d in (
                (1, 1),
                (1, 2),
                (1, 3),
                (1, 4),
                (1, 5),
                (1, 6),
                (1, 7),
                (1, 8),
                (2, 23),
                (3, 8),
                (5, 1),
                (5, 3),
                (5, 9),
                (5, 10),
                (6, 12),
                (6, 14),
                (11, 4),
                (11, 5),
                (12, 31),
            )
        }
    ),
}

# Дни, которых в опубликованной таблице по месяцам нет, но без которых
# не сходится итог года. Держим отдельно: их видно в ответе.
_ASSUMED: dict[int, frozenset[date]] = {
    2026: frozenset(),
    2027: frozenset({date(2027, 11, 5), date(2027, 12, 31)}),
}

# Опубликованные рабочие дни по месяцам (ГАРАНТ), 5-дневная неделя.
PUBLISHED_WORKDAYS: dict[int, dict[int, int]] = {
    2026: {1: 15, 2: 19, 3: 21, 4: 22, 5: 19, 6: 21, 7: 23, 8: 21, 9: 22, 10: 22, 11: 20, 12: 22},
    2027: {1: 15, 2: 19, 3: 22, 4: 22, 5: 19, 6: 21, 7: 22, 8: 22, 9: 22},
}

SUPPORTED_YEARS = tuple(sorted(_HOLIDAYS))
CalendarStatus = Literal["validated", "partially_assumed", "unknown"]


@dataclass(frozen=True)
class YearCheck:
    year: int
    status: CalendarStatus
    computed_workdays: int
    published_workdays: int | None
    mismatched_months: tuple[int, ...]
    assumed_days: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "year": self.year,
            "status": self.status,
            "computed_workdays": self.computed_workdays,
            "published_workdays": self.published_workdays,
            "mismatched_months": list(self.mismatched_months),
            "assumed_days": list(self.assumed_days),
        }


def holidays_for(year: int) -> frozenset[date]:
    return _HOLIDAYS.get(year, frozenset())


def is_working_day(day: date) -> bool:
    """Рабочий ли день: без суббот, воскресений и нерабочих праздничных."""
    if day.weekday() >= 5:
        return False
    return day not in holidays_for(day.year)


def calendar_status(year: int) -> CalendarStatus:
    if year not in _HOLIDAYS:
        return "unknown"
    return "partially_assumed" if _ASSUMED.get(year) else "validated"


def workdays_in_month(year: int, month: int) -> int:
    n = calendar.monthrange(year, month)[1]
    return sum(1 for d in range(1, n + 1) if is_working_day(date(year, month, d)))


def workdays_in_year(year: int) -> int:
    return sum(workdays_in_month(year, m) for m in range(1, 13))


def validate_year(year: int) -> YearCheck:
    """Сверить расчёт с опубликованной таблицей. Не верить себе на слово."""
    published = PUBLISHED_WORKDAYS.get(year) or {}
    mismatched = tuple(
        m for m, expected in published.items() if workdays_in_month(year, m) != expected
    )
    total_published = 247 if year in (2026, 2027) else None
    status: CalendarStatus
    if not published:
        status = "unknown"
    elif (
        mismatched
        or (total_published and workdays_in_year(year) != total_published)
        or _ASSUMED.get(year)
    ):
        status = "partially_assumed"
    else:
        status = "validated"
    return YearCheck(
        year=year,
        status=status,
        computed_workdays=workdays_in_year(year),
        published_workdays=total_published,
        mismatched_months=mismatched,
        assumed_days=tuple(d.isoformat() for d in sorted(_ASSUMED.get(year, frozenset()))),
    )
