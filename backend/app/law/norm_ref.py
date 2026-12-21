"""Структурированная ссылка на норму права.

Номер статьи без части, пункта, подпункта и редакции неоднозначен: «ст. 330 ГК»
и «ст. 330 ч. 2 п. 1 ГК» — разные нормы. Модуль выделяет компоненты и сравнивает
ссылки так, чтобы лишняя конкретика не терялась, а отсутствующая в эталоне —
не требовалась.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict

# Порядок важен: «ГПК» раньше «ГК», иначе подстрока совпадёт не с тем кодексом.
_CODE_MARKERS: tuple[str, ...] = (
    "ГПК",
    "АПК",
    "КАС",
    "УПК",
    "ГК",
    "УК",
    "ТК",
    "НК",
    "ЖК",
    "СК",
    "КоАП",
    "Закон",
    "Приказ",
    "ФЗ",
)

# Падежные/полные названия кодексов -> короткий код. Порядок важен:
# процессуальные до родственных материальных (ГПК до ГК, УПК до УК).
_CODE_NAME_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"гражданск\w*\s+процессуальн\w*(?:\s+кодекс\w*)?", "ГПК"),
    (r"арбитражн\w*\s+процессуальн\w*(?:\s+кодекс\w*)?", "АПК"),
    (r"уголовно\s*-?\s*процессуальн\w*(?:\s+кодекс\w*)?", "УПК"),
    (r"административн\w*\s+судопроизводств\w*(?:\s+кодекс\w*)?", "КАС"),
    (r"гражданск\w*(?:\s+кодекс\w*)?", "ГК"),
    (r"семейн\w*(?:\s+кодекс\w*)?", "СК"),
    (r"трудов\w*(?:\s+кодекс\w*)?", "ТК"),
    (r"налогов\w*(?:\s+кодекс\w*)?", "НК"),
    (r"жилищн\w*(?:\s+кодекс\w*)?", "ЖК"),
    (r"земельн\w*(?:\s+кодекс\w*)?", "ЗК"),
    (r"бюджетн\w*(?:\s+кодекс\w*)?", "БК"),
    (r"уголовно\s*-?\s*исполнительн\w*(?:\s+кодекс\w*)?", "УИК"),
    (r"уголовн\w*(?:\s+кодекс\w*)?", "УК"),
    (r"административн\w*(?:\s+правонарушени\w*)?(?:\s+кодекс\w*)?", "КОАП"),
)

_ARTICLE_RE = re.compile(r"(?:ст\.?\s*|стать[яеию]\s*)(\d+(?:\.\d+)?)", re.IGNORECASE)
_PART_RE = re.compile(r"(?:ч\.?\s*|част[ьи]\s*)(\d+)", re.IGNORECASE)
# пп. ловим до п., иначе «пп.» разрежется как «п.»
_SUBPARAGRAPH_RE = re.compile(
    r"(?:пп\.?\s*|подпункт[аеу]?\s*)[«\"']?([а-яёa-z\d]+)[»\"']?",
    re.IGNORECASE,
)
_PARAGRAPH_RE = re.compile(
    r"(?<![а-яёa-z])(?:п\.?\s*|пункт[аеу]?\s*)(\d+(?:\.\d+)*)",
    re.IGNORECASE,
)
_EDITION_RE = re.compile(
    r"(?:ред\.?\s*от\s*|в\s+редакции\s+(?:от\s*)?)"
    r"(\d{1,2}[./]\d{1,2}[./]\d{2,4})",
    re.IGNORECASE,
)
_NUMBER_RE = re.compile(r"\d[\d\s\u00a0]*(?:[.,]\d+)*")


def _numbers(text: str) -> set[str]:
    result: set[str] = set()
    for item in _NUMBER_RE.findall(text):
        value = item.replace(" ", "").replace("\u00a0", "").rstrip(".,")
        if value:
            result.add(value)
    return result


def _normalize_date(raw: str) -> str:
    match = re.fullmatch(r"(\d{1,2})[./](\d{1,2})[./](\d{2,4})", raw.strip())
    if match is None:
        return raw.strip()
    day, month, year = match.groups()
    if len(year) == 2:
        year = f"20{year}"
    return f"{int(year):04d}-{int(month):02d}-{int(day):02d}"


class NormRef(BaseModel):
    """Ссылка на норму, разложенная на сравнимые компоненты."""

    model_config = ConfigDict(frozen=True)

    code: str = ""
    article: str = ""
    part: str = ""
    paragraph: str = ""
    subparagraph: str = ""
    edition_date: str = ""
    raw: str = ""

    def is_checkable(self) -> bool:
        """Норму можно проверять по тексту, только если известна статья."""
        return bool(self.article)

    def components(self) -> dict[str, str]:
        """Только заполненные компоненты, без служебного raw."""
        result: dict[str, str] = {}
        for name, value in (
            ("code", self.code),
            ("article", self.article),
            ("part", self.part),
            ("paragraph", self.paragraph),
            ("subparagraph", self.subparagraph),
            ("edition_date", self.edition_date),
        ):
            if value:
                result[name] = value
        return result


def _extract_code(text: str) -> str:
    upper = text.upper()
    for marker in _CODE_MARKERS:
        if marker in {"ЗАКОН", "ПРИКАЗ", "ФЗ"}:
            if marker.lower() in text.lower():
                return marker
            continue
        pattern = rf"(?<![А-ЯA-Z]){re.escape(marker.upper())}(?![А-ЯA-Z])"
        if re.search(pattern, upper):
            return marker
    # Фолбэк: полные/падежные названия ("Гражданского кодекса", "семейного").
    for pattern, code in _CODE_NAME_PATTERNS:
        if re.search(pattern, text, re.IGNORECASE):
            return code
    return ""


def _mentions_code(quote: str, code: str) -> bool:
    """Кодекс упомянут отдельным словом, а не случайной подстрокой."""
    if not code:
        return True
    if code in {"Закон", "Приказ", "ФЗ"}:
        return code.lower() in quote.lower()
    pattern = rf"(?<![А-ЯЁA-Z]){re.escape(code.upper())}(?![А-ЯЁA-Z])"
    return re.search(pattern, quote.upper()) is not None


def parse_norm_ref(text: str) -> NormRef:
    """Извлечь компоненты ссылки на норму из произвольной строки."""
    raw = text
    article_match = _ARTICLE_RE.search(text)
    part_match = _PART_RE.search(text)
    sub_match = _SUBPARAGRAPH_RE.search(text)
    paragraph_match = _PARAGRAPH_RE.search(text)
    edition_match = _EDITION_RE.search(text)

    article = article_match.group(1) if article_match else ""
    part = part_match.group(1) if part_match else ""
    subparagraph = sub_match.group(1).lower() if sub_match else ""
    paragraph = paragraph_match.group(1) if paragraph_match else ""
    edition_date = _normalize_date(edition_match.group(1)) if edition_match else ""

    return NormRef(
        code=_extract_code(text),
        article=article,
        part=part,
        paragraph=paragraph,
        subparagraph=subparagraph,
        edition_date=edition_date,
        raw=raw,
    )


def _find_part(quote: str, part: str) -> bool:
    pattern = rf"(?:ч\.?\s*|част[ьи]\s*){re.escape(part)}(?![\d.])"
    return re.search(pattern, quote, re.IGNORECASE) is not None


def _find_paragraph(quote: str, paragraph: str) -> bool:
    pattern = rf"(?<![а-яёa-z])(?:п\.?\s*|пункт[аеу]?\s*){re.escape(paragraph)}(?![\d.])"
    return re.search(pattern, quote, re.IGNORECASE) is not None


def _find_subparagraph(quote: str, subparagraph: str) -> bool:
    pattern = (
        rf"(?:пп\.?\s*|подпункт[аеу]?\s*)[«\"']?{re.escape(subparagraph)}[»\"']?"
    )
    return re.search(pattern, quote, re.IGNORECASE) is not None


def _find_edition(quote: str, edition_date: str) -> bool:
    normalized_target = _normalize_date(edition_date)
    for match in _EDITION_RE.finditer(quote):
        if _normalize_date(match.group(1)) == normalized_target:
            return True
    # Дата может быть записана без префикса «ред. от», но с тем же значением.
    for raw_date in re.finditer(r"\d{1,2}[./]\d{1,2}[./]\d{2,4}", quote):
        if _normalize_date(raw_date.group(0)) == normalized_target:
            return True
    return False


def covers(ref: NormRef, quote: str) -> bool:
    """Проверить, покрывает ли выдержка все заполненные компоненты ссылки."""
    if not ref.is_checkable():
        return False
    if ref.article not in _numbers(quote):
        return False
    if not _mentions_code(quote, ref.code):
        return False
    if ref.part and not _find_part(quote, ref.part):
        return False
    if ref.paragraph and not _find_paragraph(quote, ref.paragraph):
        return False
    if ref.subparagraph and not _find_subparagraph(quote, ref.subparagraph):
        return False
    return not (ref.edition_date and not _find_edition(quote, ref.edition_date))


def covered_norms(refs: Sequence[NormRef], quote: str) -> list[NormRef]:
    """Отобрать ссылки, которые выдержка покрывает полностью."""
    return [ref for ref in refs if covers(ref, quote)]
