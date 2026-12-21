"""Сверка ссылок на судебную практику с локальным корпусом.

Проверка намеренно ничего не решает о применимости практики. Она отвечает
на один узкий вопрос: есть ли упомянутый акт (постановление Пленума,
определение ВС, обзор, дело) в локальном корпусе. Ответ «нет» означает
только «в корпусе не найдено», а не «практика неверная».

Сверка детерминированная: читается JSONL корпуса (те же записи, что идут в
Practice RAG), сравниваются реквизиты — номер, дата, номер дела. Модель и
эмбеддинги не вызываются: verification работает синхронно, а проверка не
должна зависеть от доступности Ollama/Qdrant. Если корпуса нет или он пуст,
проверка не выдаёт замечаний, а вызывающий код отмечает в отчёте, что
ссылки на практику не проверялись.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

#: Названия месяцев в датах вида «24 марта 2016».
_MONTHS: dict[str, int] = {
    "января": 1,
    "февраля": 2,
    "марта": 3,
    "апреля": 4,
    "мая": 5,
    "июня": 6,
    "июля": 7,
    "августа": 8,
    "сентября": 9,
    "октября": 10,
    "ноября": 11,
    "декабря": 12,
}
_MONTH_NAMES: dict[int, str] = {number: name for name, number in _MONTHS.items()}

#: Номер дела: «2-456/2025», «А40-12345/2023», «5-КГ18-300», «2 - 456 / 2025».
_CASE_NUMBER = (
    r"(?:\d+(?:\s*[-–—/]\s*[0-9A-Za-zА-Яа-яЁё]+)+"
    r"|[0-9A-Za-zА-Яа-яЁё][0-9A-Za-zА-Яа-яЁё/\-–—]*)"
)

#: Виды ссылок на практику. Фрагмент ограничен предложением: реквизиты
#: (дата, №) берутся из него же, а не из соседнего абзаца.
_REF_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "plenum",
        re.compile(
            r"постановлени\w*\s+Пленума(?:(?!\.\s+[А-ЯЁA-Z]).){0,220}",
            re.IGNORECASE,
        ),
    ),
    (
        "presidium",
        re.compile(
            r"постановлени\w*\s+Президиума(?:(?!\.\s+[А-ЯЁA-Z]).){0,220}",
            re.IGNORECASE,
        ),
    ),
    (
        "definition",
        re.compile(
            r"определени\w*\s+(?:Судебной\s+коллегии|Верховного\s+Суда|ВС\s+РФ)"
            r"(?:(?!\.\s+[А-ЯЁA-Z]).){0,220}",
            re.IGNORECASE,
        ),
    ),
    (
        "review",
        re.compile(
            r"обзор\w*\s+(?:судебной\s+)?практик\w*(?:(?!\.\s+[А-ЯЁA-Z]).){0,220}",
            re.IGNORECASE,
        ),
    ),
)
_CASE_REF_RE = re.compile(
    r"\b(?:по\s+)?дел[ауеом]?\s*№\s*(" + _CASE_NUMBER + r")", re.IGNORECASE
)
_NUMBER_RE = re.compile(r"(?:№|N(?=\s*\d))\s*(" + _CASE_NUMBER + r")", re.IGNORECASE)
_DOTTED_DATE_RE = re.compile(r"\b(\d{1,2})\.(\d{1,2})\.(\d{4})\b")
_WORD_DATE_RE = re.compile(
    r"\b(\d{1,2})\s+(января|февраля|марта|апреля|мая|июня|июля|августа|"
    r"сентября|октября|ноября|декабря)\s+(\d{4})",
    re.IGNORECASE,
)
_YEAR_RE = re.compile(r"\b(?:19|20)\d{2}\b")

#: Признак вида практики, который обязан встретиться в записи корпуса.
_MARKERS: dict[str, str] = {
    "plenum": "пленум",
    "presidium": "президиум",
    "definition": "определен",
    "review": "обзор",
}

#: Разобранный корпус кэшируется по пути, mtime и размеру: файл практики
#: большой, а verify_draft вызывается многократно.
_CACHE: dict[tuple[str, int, int], tuple[str, ...]] = {}


@dataclass(frozen=True)
class PracticeReference:
    """Ссылка на практику, извлечённая из текста проекта."""

    kind: str
    fragment: str
    case_number: str = ""
    numbers: tuple[str, ...] = ()
    dates: tuple[str, ...] = ()
    years: tuple[str, ...] = ()

    @property
    def verifiable(self) -> bool:
        """Можно ли сверить ссылку по реквизитам.

        «Обзор судебной практики» без года и номера проверить не с чем:
        такая ссылка пропускается, а не объявляется отсутствующей.
        """
        return bool(self.case_number or self.numbers or self.dates or self.years)


@dataclass(frozen=True)
class PracticeFinding:
    """Ссылка, которой не нашлось в локальном корпусе."""

    fragment: str
    reason: str


def _normalize(text: str) -> str:
    """Нижний регистр, ё→е, тире к дефису, сжатые пробелы."""
    lowered = (text or "").lower().replace("ё", "е")
    lowered = lowered.replace("№", " n ")
    lowered = re.sub(r"[–—−]", "-", lowered)
    return " ".join(lowered.split())


def _normalize_case(value: str) -> str:
    """Номер дела без пробелов и висящей пунктуации."""
    return re.sub(r"\s+", "", _normalize(value)).strip(".,;:")


def _fragment(raw: str) -> str:
    """Фрагмент ссылки в одну строку, без хвостовой пунктуации."""
    cleaned = " ".join((raw or "").split())
    cleaned = cleaned.strip(" .,;:")
    return cleaned[:200]


def _dates_in(fragment: str) -> tuple[str, ...]:
    """Даты ссылки в ISO-виде (YYYY-MM-DD)."""
    found: list[str] = []
    for match in _DOTTED_DATE_RE.finditer(fragment):
        day, month, year = int(match.group(1)), int(match.group(2)), int(match.group(3))
        if 1 <= month <= 12 and 1 <= day <= 31:
            iso = f"{year:04d}-{month:02d}-{day:02d}"
            if iso not in found:
                found.append(iso)
    for match in _WORD_DATE_RE.finditer(fragment):
        month = _MONTHS[match.group(2).lower()]
        day, year = int(match.group(1)), int(match.group(3))
        if 1 <= day <= 31:
            iso = f"{year:04d}-{month:02d}-{day:02d}"
            if iso not in found:
                found.append(iso)
    return tuple(found)


def _numbers_in(fragment: str) -> tuple[str, ...]:
    """Номера после «№»: «№ 7», «№ 5-КГ18-300»."""
    found: list[str] = []
    for match in _NUMBER_RE.finditer(fragment):
        number = _normalize_case(match.group(1))
        if number and number not in found:
            found.append(number)
    return tuple(found)


def _years_in(fragment: str) -> tuple[str, ...]:
    """Годы в ссылке на обзор: «обзор практики за 2019 год»."""
    found: list[str] = []
    for match in _YEAR_RE.finditer(fragment):
        year = match.group(0)
        if year not in found:
            found.append(year)
    return tuple(found)


def _references(text: str, own_case_numbers: frozenset[str]) -> list[PracticeReference]:
    """Извлечь ссылки на практику, не считая номер собственного дела.

    «Дело № …» в вводной части — номер рассматриваемого дела, а не ссылка
    на практику. Поэтому номера из карточки и материалов исключаются.
    """
    references: list[PracticeReference] = []
    occupied: list[tuple[int, int]] = []
    for kind, pattern in _REF_PATTERNS:
        for match in pattern.finditer(text):
            fragment = _fragment(match.group(0))
            if not fragment:
                continue
            dates = _dates_in(fragment)
            numbers = _numbers_in(fragment)
            years = () if dates else (_years_in(fragment) if kind == "review" else ())
            references.append(
                PracticeReference(
                    kind=kind,
                    fragment=fragment,
                    numbers=numbers,
                    dates=dates,
                    years=years,
                )
            )
            occupied.append(match.span())

    for match in _CASE_REF_RE.finditer(text):
        if any(start <= match.start() < end for start, end in occupied):
            continue
        case_number = _normalize_case(match.group(1))
        if not case_number or case_number in own_case_numbers:
            continue
        references.append(
            PracticeReference(
                kind="case",
                fragment=_fragment(match.group(0)),
                case_number=case_number,
            )
        )
    return references


def _date_variants(iso: str) -> tuple[str, ...]:
    """Формы даты, встречающиеся в реквизитах корпуса."""
    year, month, day = (int(part) for part in iso.split("-"))
    month_name = _MONTH_NAMES[month]
    return (
        f"{year:04d}-{month:02d}-{day:02d}",
        f"{day:02d}.{month:02d}.{year:04d}",
        f"{day}.{month}.{year}",
        f"{day:02d} {month_name} {year}",
        f"{day} {month_name} {year}",
    )


def _contains_number(haystack: str, number: str) -> bool:
    """Номер встречается как отдельное число, а не часть другого."""
    if number.isdigit():
        return re.search(rf"(?<!\d){re.escape(number)}(?!\d)", haystack) is not None
    return number in haystack


def _reference_matches(haystack: str, reference: PracticeReference) -> bool:
    """Совпали ли реквизиты ссылки с одной записью корпуса."""
    if reference.kind == "case":
        return bool(reference.case_number) and reference.case_number in haystack
    marker = _MARKERS.get(reference.kind, "")
    if marker and marker not in haystack:
        return False
    if reference.dates and not any(
        variant in haystack
        for iso in reference.dates
        for variant in _date_variants(iso)
    ):
        return False
    if reference.numbers and not all(
        _contains_number(haystack, number) for number in reference.numbers
    ):
        return False
    if reference.years and not reference.dates and not any(
        year in haystack for year in reference.years
    ):
        return False
    return bool(reference.dates or reference.numbers or reference.years)


def _source_text(value: object) -> list[str]:
    """Пути/локаторы источника из payload, если они есть."""
    if not isinstance(value, dict):
        return []
    parts: list[str] = []
    for key in ("file", "locator"):
        item = value.get(key)
        if isinstance(item, str) and item.strip():
            parts.append(item.strip())
    return parts


def _haystack(row: dict[str, Any]) -> str:
    """Одна запись корпуса как нормализованная строка реквизитов.

    Полный текст многомегабайтного акта не нужен: реквизиты (номер, дата,
    суд, заголовок) стоят в начале и в полях записи. Берётся ограниченный
    префикс текста — этого хватает для шапки «Дело № …».
    """
    parts = [
        str(row.get(key) or "")
        for key in ("case_ref", "court", "decision_date", "title", "summary")
    ]
    text = row.get("text")
    if isinstance(text, str):
        parts.append(text[:800])
    parts.extend(_source_text(row.get("source")))
    return _normalize(" ".join(parts))


def _load_haystacks(path: Path | None) -> tuple[str, ...]:
    """Прочитать JSONL корпуса с кэшем по mtime и размеру."""
    if path is None:
        return ()
    stat = path.stat()
    key = (str(path), stat.st_mtime_ns, stat.st_size)
    cached = _CACHE.get(key)
    if cached is not None:
        return cached

    haystacks: list[str] = []
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                logger.warning("Запись корпуса практики пропущена: некорректный JSON")
                continue
            if not isinstance(row, dict):
                continue
            haystack = _haystack(row)
            if haystack:
                haystacks.append(haystack)

    _CACHE.clear()
    _CACHE[key] = tuple(haystacks)
    return _CACHE[key]


class PracticeCorpus:
    """Локальный корпус практики, готовый к сверке ссылок.

    `available=False` — корпус не найден, пуст, недоступен или проверка
    выключена. Причина лежит в `skip_reason` и попадает в отчёт проверки:
    отсутствие замечаний не должно выглядеть как «практика проверена».
    """

    def __init__(
        self,
        path: Path | None,
        *,
        available: bool,
        skip_reason: str = "",
    ) -> None:
        self._path = path
        self.available = available
        self.skip_reason = skip_reason
        self.references_checked = 0
        self._haystacks: tuple[str, ...] | None = None

    @classmethod
    def load(cls, path: Path, *, enabled: bool = True) -> PracticeCorpus:
        """Открыть корпус без разбора: файл читается только при ссылках."""
        if not enabled:
            return cls(
                None,
                available=False,
                skip_reason="проверка ссылок на практику выключена в настройках",
            )
        try:
            if not path.is_file():
                return cls(
                    path,
                    available=False,
                    skip_reason=f"локальный корпус практики не найден: {path}",
                )
            if path.stat().st_size <= 0:
                return cls(
                    path,
                    available=False,
                    skip_reason="локальный корпус практики пуст",
                )
        except OSError as exc:
            return cls(
                path,
                available=False,
                skip_reason=(
                    "локальный корпус практики недоступен: "
                    f"{type(exc).__name__}"
                ),
            )
        return cls(path, available=True)

    def check(
        self,
        text: str,
        *,
        own_case_numbers: Iterable[str] = (),
    ) -> list[PracticeFinding]:
        """Ссылки, которых нет в корпусе. Пустой корпус — пустой список."""
        own = frozenset(_normalize_case(number) for number in own_case_numbers if number)
        references = _references(text, own)
        if not references or not self.available:
            return []

        self.references_checked += len(references)
        haystacks = self._haystacks if self._haystacks is not None else self._read()
        if not haystacks:
            self.available = False
            self.skip_reason = "локальный корпус практики пуст"
            return []

        findings: list[PracticeFinding] = []
        seen: set[str] = set()
        for reference in references:
            if not reference.verifiable or reference.fragment in seen:
                continue
            seen.add(reference.fragment)
            if any(_reference_matches(row, reference) for row in haystacks):
                continue
            findings.append(
                PracticeFinding(
                    fragment=reference.fragment,
                    reason=(
                        "ссылка на практику не найдена в локальном корпусе: "
                        f"{reference.fragment}"
                    ),
                )
            )
        return findings

    def _read(self) -> tuple[str, ...]:
        try:
            self._haystacks = _load_haystacks(self._path)
        except OSError as exc:
            logger.warning(
                "Корпус практики не прочитан: %s: %s", type(exc).__name__, exc
            )
            self._haystacks = ()
        return self._haystacks


__all__ = [
    "PracticeCorpus",
    "PracticeFinding",
    "PracticeReference",
]
