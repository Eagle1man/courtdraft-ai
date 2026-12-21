"""Кросс-секционная проверка собранного проекта судебного акта.

Модуль сравнивает разделы между собой: порядок, полноту, суммы, даты и
повторяющиеся абзацы. Внешних источников нет — только переданный текст.
"""

from __future__ import annotations

import re
from datetime import date
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from app.drafting.date_guard import extract_dates
from app.verification.numbers import to_kopecks


class ConsistencyCode(StrEnum):
    """Код проблемы консистентности между разделами."""

    MISSING_SECTION = "MISSING_SECTION"
    EMPTY_SECTION = "EMPTY_SECTION"
    ORDER_VIOLATION = "ORDER_VIOLATION"
    DUPLICATE_SECTION = "DUPLICATE_SECTION"
    AMOUNT_NOT_SUPPORTED = "AMOUNT_NOT_SUPPORTED"
    DATE_NOT_SUPPORTED = "DATE_NOT_SUPPORTED"
    AMOUNT_CONTRADICTION = "AMOUNT_CONTRADICTION"
    DATE_CONTRADICTION = "DATE_CONTRADICTION"
    REPEATED_PARAGRAPH = "REPEATED_PARAGRAPH"


class SectionText(BaseModel):
    """Текст раздела документа для кросс-проверки."""

    model_config = ConfigDict(extra="forbid")

    key: str = Field(min_length=1)
    title: str = Field(min_length=1)
    text: str
    status: str = "READY"


class ConsistencyIssue(BaseModel):
    """Одна проблема консистентности."""

    model_config = ConfigDict(extra="forbid")

    code: ConsistencyCode
    sections: list[str] = Field(default_factory=list)
    message: str
    blocking: bool


class CrossSectionReport(BaseModel):
    """Результат кросс-секционной проверки."""

    model_config = ConfigDict(extra="forbid")

    issues: list[ConsistencyIssue] = Field(default_factory=list)
    checked_sections: list[str] = Field(default_factory=list)
    blocking_count: int = 0
    review_required: bool = False
    complete: bool = True


# Локальное выражение для поиска денежных сумм с позициями. Нормализация
# значения выполняется через to_kopecks из verification.numbers, чтобы не
# расходиться с каноном проекта.
_AMOUNT_RE = re.compile(
    r"(?<![\d.,])(\d{1,3}(?:[ \u00a0]\d{3})+|\d+)(?:[.,](\d{1,2}))?"
    r"\s*(?:руб(?:л(?:ей|я|ь))?\.?|₽|р\.|коп(?:еек|ейки|йка|ек)?)",
    re.IGNORECASE,
)

# Маркеры-слова, по которым сравнивается "одна и та же сумма события".
_AMOUNT_MARKERS: tuple[str, ...] = (
    "взыскать",
    "взыскании",
    "уплатить",
    "оплатить",
    "задолженност",
    "долг",
    "пошлин",
    "расход",
    "неустойк",
    "процент",
    "итого",
    "всего",
)

_MIN_PARAGRAPH_LEN = 80


def _is_empty(text: str) -> bool:
    return not text.strip()


def _normalize_paragraph(text: str) -> str:
    """Нормализовать абзац для сравнения повторов."""
    lowered = text.lower().replace("ё", "е")
    return re.sub(r"\s+", " ", lowered).strip()


def _extract_amounts_with_pos(text: str) -> list[tuple[int, int, int]]:
    """Найти суммы как (start, end, kopecks)."""
    found: list[tuple[int, int, int]] = []
    for match in _AMOUNT_RE.finditer(text or ""):
        try:
            value = to_kopecks(match.group(1), match.group(2))
        except (ArithmeticError, ValueError):
            value = 0
        if value <= 0:
            continue
        found.append((match.start(), match.end(), value))
    return found


def _amounts_set(text: str) -> set[int]:
    """Набор нормализованных сумм в копейках."""
    return {value for _, _, value in _extract_amounts_with_pos(text)}


def _marker_before(text: str, start: int) -> str | None:
    """Найти маркер суммы в окне перед числом."""
    window = text[max(0, start - 80) : start].lower()
    for marker in _AMOUNT_MARKERS:
        if marker in window:
            return marker
    return None


def _extract_dates_with_pos(text: str) -> list[tuple[int, int, str, date]]:
    """Найти даты с позициями.

    Возвращает (start, end, raw, value). Нормализация значения берётся из
    extract_dates, а позиции нужны для эвристики "одинаковая фраза перед датой".
    """
    # extract_dates возвращает (raw, value) без позиций; сопоставляем по raw.
    found: list[tuple[int, int, str, date]] = []
    source = text or ""
    for raw, value in extract_dates(source):
        # Ищем все вхождения raw, чтобы не потерять повторяющиеся даты.
        for match in re.finditer(re.escape(raw), source):
            found.append((match.start(), match.end(), raw, value))
    # Убираем дубли по позиции.
    uniq: dict[tuple[int, int], tuple[int, int, str, date]] = {}
    for item in found:
        uniq[(item[0], item[1])] = item
    return sorted(uniq.values(), key=lambda item: item[0])


def _date_phrase_key(text: str, start: int) -> str:
    """Ключ события: нормализованные 40 символов перед датой."""
    prefix = text[max(0, start - 40) : start].lower().replace("ё", "е")
    prefix = re.sub(r"\s+", " ", prefix).strip()
    # Отбрасываем совсем короткий шум, чтобы не склеивать нерелевантное.
    return prefix[-40:]


def _non_empty_sections(sections: list[SectionText]) -> list[SectionText]:
    return [section for section in sections if not _is_empty(section.text)]


def _section_by_key(sections: list[SectionText], key: str) -> SectionText | None:
    lowered = key.lower()
    for section in sections:
        if section.key.lower() == lowered:
            return section
    return None


def validate_document(
    sections: list[SectionText],
    *,
    expected_order: list[str] | None = None,
) -> CrossSectionReport:
    """Проверить согласованность разделов документа между собой.

    Проверка детерминированная: только сравнение переданного текста.
    """
    issues: list[ConsistencyIssue] = []
    checked_sections = [section.key for section in sections]

    _check_duplicates(sections, issues)
    _check_expected_sections(sections, expected_order, issues)
    _check_order(sections, expected_order, issues)
    _check_amounts(sections, issues)
    _check_dates(sections, issues)
    _check_repeated_paragraphs(sections, issues)

    blocking_count = sum(1 for issue in issues if issue.blocking)
    return CrossSectionReport(
        issues=issues,
        checked_sections=checked_sections,
        blocking_count=blocking_count,
        review_required=blocking_count > 0,
        complete=blocking_count == 0,
    )


def _check_duplicates(sections: list[SectionText], issues: list[ConsistencyIssue]) -> None:
    seen: dict[str, str] = {}
    for section in sections:
        lowered = section.key.lower()
        if lowered in seen:
            issues.append(
                ConsistencyIssue(
                    code=ConsistencyCode.DUPLICATE_SECTION,
                    sections=[seen[lowered], section.key],
                    message=f"Раздел с ключом '{section.key}' встречается более одного раза.",
                    blocking=True,
                )
            )
        else:
            seen[lowered] = section.key


def _check_expected_sections(
    sections: list[SectionText],
    expected_order: list[str] | None,
    issues: list[ConsistencyIssue],
) -> None:
    if not expected_order:
        return
    for key in expected_order:
        section = _section_by_key(sections, key)
        if section is None:
            issues.append(
                ConsistencyIssue(
                    code=ConsistencyCode.MISSING_SECTION,
                    sections=[key],
                    message=f"Ожидаемый раздел '{key}' отсутствует.",
                    blocking=True,
                )
            )
            continue
        if _is_empty(section.text):
            issues.append(
                ConsistencyIssue(
                    code=ConsistencyCode.EMPTY_SECTION,
                    sections=[key],
                    message=f"Ожидаемый раздел '{key}' пустой.",
                    blocking=True,
                )
            )


def _check_order(
    sections: list[SectionText],
    expected_order: list[str] | None,
    issues: list[ConsistencyIssue],
) -> None:
    if not expected_order:
        return
    order_index = {key.lower(): index for index, key in enumerate(expected_order)}
    present: list[tuple[int, str]] = []
    for section in sections:
        lowered = section.key.lower()
        if lowered in order_index:
            present.append((order_index[lowered], section.key))
    # Проверяем, что индексы ожидаемого порядка идут неубывающе.
    last_index = -1
    last_key = ""
    for index, key in present:
        if index < last_index:
            issues.append(
                ConsistencyIssue(
                    code=ConsistencyCode.ORDER_VIOLATION,
                    sections=[last_key, key],
                    message=(
                        f"Нарушен порядок разделов: '{key}' идёт после "
                        f"'{last_key}', но должен стоять раньше."
                    ),
                    blocking=True,
                )
            )
            # Не обновляем last_index, чтобы поймать дальнейшие нарушения.
            continue
        last_index = index
        last_key = key


def _check_amounts(sections: list[SectionText], issues: list[ConsistencyIssue]) -> None:
    operative = _section_by_key(sections, "operative")
    others = [
        section
        for section in _non_empty_sections(sections)
        if section.key.lower() != "operative"
    ]
    other_amounts: set[int] = set()
    for section in others:
        other_amounts.update(_amounts_set(section.text))

    if operative is not None and not _is_empty(operative.text):
        operative_amounts = _amounts_set(operative.text)
        for amount in sorted(operative_amounts):
            if amount not in other_amounts:
                issues.append(
                    ConsistencyIssue(
                        code=ConsistencyCode.AMOUNT_NOT_SUPPORTED,
                        sections=["operative"],
                        message=(
                            f"Сумма {amount} (в копейках) из резолютивной части "
                            "не найдена в других разделах."
                        ),
                        blocking=True,
                    )
                )

    # Противоречие: один маркер -> разные суммы в разных разделах.
    marker_values: dict[str, dict[int, set[str]]] = {}
    for section in _non_empty_sections(sections):
        for start, _end, value in _extract_amounts_with_pos(section.text):
            marker = _marker_before(section.text, start)
            if marker is None:
                continue
            marker_values.setdefault(marker, {}).setdefault(value, set()).add(section.key)

    for marker, values_map in sorted(marker_values.items()):
        if len(values_map) <= 1:
            continue
        involved_sections: list[str] = []
        for keys in values_map.values():
            for key in sorted(keys):
                if key not in involved_sections:
                    involved_sections.append(key)
        # Противоречие фиксируем только если разные значения встречаются
        # в разных разделах (или в нескольких разделах в целом).
        if len(involved_sections) < 2:
            continue
        values_text = ", ".join(str(value) for value in sorted(values_map))
        issues.append(
            ConsistencyIssue(
                code=ConsistencyCode.AMOUNT_CONTRADICTION,
                sections=involved_sections,
                message=(
                    f"По маркеру '{marker}' в разных разделах указаны разные суммы "
                    f"(копейки): {values_text}."
                ),
                blocking=True,
            )
        )


def _check_dates(sections: list[SectionText], issues: list[ConsistencyIssue]) -> None:
    operative = _section_by_key(sections, "operative")
    others = [
        section
        for section in _non_empty_sections(sections)
        if section.key.lower() != "operative"
    ]
    other_dates: set[date] = set()
    for section in others:
        other_dates.update(value for _, value in extract_dates(section.text))

    if operative is not None and not _is_empty(operative.text):
        seen_dates: set[date] = set()
        for _raw, value in extract_dates(operative.text):
            if value in other_dates or value in seen_dates:
                continue
            seen_dates.add(value)
            issues.append(
                ConsistencyIssue(
                    code=ConsistencyCode.DATE_NOT_SUPPORTED,
                    sections=["operative"],
                    message=(
                        f"Дата {value.isoformat()} из резолютивной части "
                        "не найдена в других разделах."
                    ),
                    blocking=False,
                )
            )

    # Противоречие дат по одинаковой фразе перед датой.
    phrase_map: dict[str, dict[date, set[str]]] = {}
    for section in _non_empty_sections(sections):
        for start, _end, _raw, value in _extract_dates_with_pos(section.text):
            phrase = _date_phrase_key(section.text, start)
            # Слишком короткая фраза даёт ложные срабатывания.
            if len(phrase) < 10:
                continue
            phrase_map.setdefault(phrase, {}).setdefault(value, set()).add(section.key)

    for phrase, values_map in sorted(phrase_map.items()):
        if len(values_map) <= 1:
            continue
        involved_sections: list[str] = []
        for keys in values_map.values():
            for key in sorted(keys):
                if key not in involved_sections:
                    involved_sections.append(key)
        if len(involved_sections) < 2:
            continue
        dates_text = ", ".join(
            value.isoformat() for value in sorted(values_map, key=lambda item: item.isoformat())
        )
        issues.append(
            ConsistencyIssue(
                code=ConsistencyCode.DATE_CONTRADICTION,
                sections=involved_sections,
                message=(
                    "Для одинакового контекста перед датой "
                    f"('{phrase}') указаны разные даты: {dates_text}."
                ),
                blocking=True,
            )
        )


def _check_repeated_paragraphs(
    sections: list[SectionText], issues: list[ConsistencyIssue]
) -> None:
    # paragraph -> first section key
    seen: dict[str, str] = {}
    reported: set[tuple[str, str]] = set()
    for section in sections:
        for raw_paragraph in re.split(r"\n\s*\n+", section.text or ""):
            normalized = _normalize_paragraph(raw_paragraph)
            if len(normalized) <= _MIN_PARAGRAPH_LEN:
                continue
            first = seen.get(normalized)
            if first is None:
                seen[normalized] = section.key
                continue
            if first.lower() == section.key.lower():
                continue
            a, b = sorted([first.lower(), section.key.lower()])
            pair: tuple[str, str] = (a, b)
            if pair in reported:
                continue
            reported.add(pair)
            issues.append(
                ConsistencyIssue(
                    code=ConsistencyCode.REPEATED_PARAGRAPH,
                    sections=[first, section.key],
                    message="Один и тот же абзац повторяется в разных разделах.",
                    blocking=False,
                )
            )

