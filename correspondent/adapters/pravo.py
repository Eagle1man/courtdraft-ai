"""Адаптер pravo.gov.ru: официальное опубликование НПА (раздел 9, 10).

В MVP работает на фикстурах: ``discover`` читает сохранённую индексную
страницу, ``parse`` — сохранённую страницу публикации. Сети нет вообще, поэтому
тесты не дёргают источник и не зависят от его доступности (раздел 19).

Разбор реквизитов — регэкспы, без LLM. Вытащенный текст подаётся дальше как
данные: адаптер ничего не «понимает» и не исполняет.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin

from adapters.base import (
    AdapterError,
    BaseAdapter,
    FetchResponse,
    SourceUnavailable,
    decode_body,
)
from models import DocCandidate, article_sort_key, code_to_id
from pravo_diff import RU_MONTHS, collect_fragments, extract_mentioned_articles

_BASE_URL = "https://pravo.gov.ru"

_BLOCK_TAGS = frozenset(
    {"p", "div", "br", "li", "tr", "td", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article"}
)

_DOC_TYPES = (
    "Федеральный конституционный закон",
    "Федеральный закон",
    "Кодекс",
    "Постановление Правительства",
    "Указ Президента",
)

# Проверяем длинные названия раньше коротких: «Уголовно-процессуальный кодекс»
# не должен срабатывать как «Уголовный кодекс».
_CODE_PHRASES: tuple[tuple[str, str], ...] = (
    ("Уголовно-процессуальный кодекс", "УПК"),
    ("Гражданский процессуальный кодекс", "ГПК"),
    ("Арбитражный процессуальный кодекс", "АПК"),
    ("Кодекс об административных правонарушениях", "КоАП"),
    ("Кодекс Российской Федерации об административных правонарушениях", "КоАП"),
    ("Уголовный кодекс", "УК"),
    ("Гражданский кодекс", "ГК"),
    ("Трудовой кодекс", "ТК"),
    ("Семейный кодекс", "СК"),
    ("Жилищный кодекс", "ЖК"),
    ("Налоговый кодекс", "НК"),
)

_RE_NUMBER = re.compile(r"№\s*(\d+)-ФЗ")
_RE_SIGNED_RU = re.compile(
    r"от\s+(\d{1,2})\s+(января|февраля|марта|апреля|мая|июня|июля|августа|сентября"
    r"|октября|ноября|декабря)\s+(\d{4})",
    re.IGNORECASE,
)
_RE_PUBLISHED_NUMERIC = re.compile(
    r"Опубликован\w*:?\s*(\d{1,2})\.(\d{2})\.(\d{4})", re.IGNORECASE
)
_RE_PUBLISHED_RU = re.compile(
    r"Опубликован\w*:?\s*(\d{1,2})\s+(января|февраля|марта|апреля|мая|июня|июля|августа"
    r"|сентября|октября|ноября|декабря)\s+(\d{4})",
    re.IGNORECASE,
)
_RE_SPACES = re.compile(r"[ \t]+\n")


class _PageParser(HTMLParser):
    """Извлечь видимый текст и ссылки.

    Содержимое ``script``/``style`` в текст не попадает: это не данные документа,
    а исполняемый контекст страницы (раздел 13).
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: list[str] = []
        self._links: list[str] = []
        self._skipped = 0

    @property
    def text(self) -> str:
        return "".join(self._parts)

    @property
    def links(self) -> tuple[str, ...]:
        return tuple(self._links)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style"}:
            self._skipped += 1
            return
        if tag in _BLOCK_TAGS:
            self._parts.append("\n")
        if tag == "a":
            href = dict(attrs).get("href")
            if href:
                self._links.append(href)

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style"}:
            self._skipped = max(0, self._skipped - 1)
            return
        if tag in _BLOCK_TAGS:
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skipped:
            return
        self._parts.append(data)


@dataclass(frozen=True)
class ParsedPage:
    """Результат разбора HTML: видимый текст и ссылки."""

    text: str
    links: tuple[str, ...]


def parse_html(html: str) -> ParsedPage:
    """Разобрать HTML без сторонних библиотек: в MVP стек ограничен стандартной библиотекой."""
    parser = _PageParser()
    parser.feed(html)
    parser.close()
    text = _RE_SPACES.sub("\n", parser.text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return ParsedPage(text=text, links=parser.links)


def _read_source(source: str | Path) -> str:
    """Прочитать фикстуру: путь к файлу либо HTML-строка."""
    if isinstance(source, Path) or (isinstance(source, str) and "<" not in source):
        path = Path(source)
        if not path.is_file():
            raise SourceUnavailable(f"фикстура не найдена: {path}")
        raw = path.read_bytes()
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            return raw.decode("cp1251")
    return str(source)


def _iso(day: int, month: int, year: int) -> str | None:
    try:
        return dt.date(year, month, day).isoformat()
    except ValueError:
        return None


def detect_code(text: str) -> str | None:
    """Кодекс по названию публикации."""
    for phrase, code in _CODE_PHRASES:
        if phrase.lower() in text.lower():
            return code
    return None


def extract_requisites(text: str) -> dict[str, object]:
    """Реквизиты публикации: тип, номер, даты, кодекс, статьи (раздел 11).

    Возвращаются только найденные поля. Отсутствие реквизита не додумывается.
    """
    requisites: dict[str, object] = {}

    first_line = next((line.strip() for line in text.splitlines() if line.strip()), "")
    if first_line:
        requisites["title"] = first_line[:200]

    for doc_type in _DOC_TYPES:
        if doc_type.lower() in text.lower():
            requisites["doc_type"] = doc_type
            break

    number_match = _RE_NUMBER.search(text)
    if number_match is not None:
        requisites["number"] = f"{number_match.group(1)}-ФЗ"

    signed_match = _RE_SIGNED_RU.search(text)
    if signed_match is not None:
        month = RU_MONTHS[signed_match.group(2).lower()]
        value = _iso(int(signed_match.group(1)), month, int(signed_match.group(3)))
        if value is not None:
            requisites["signed_date"] = value

    published_numeric = _RE_PUBLISHED_NUMERIC.search(text)
    if published_numeric is not None:
        value = _iso(
            int(published_numeric.group(1)),
            int(published_numeric.group(2)),
            int(published_numeric.group(3)),
        )
        if value is not None:
            requisites["published_date"] = value
    else:
        published_ru = _RE_PUBLISHED_RU.search(text)
        if published_ru is not None:
            month = RU_MONTHS[published_ru.group(2).lower()]
            value = _iso(int(published_ru.group(1)), month, int(published_ru.group(3)))
            if value is not None:
                requisites["published_date"] = value

    code = detect_code(text)
    if code is not None:
        requisites["code"] = code
        requisites["code_id"] = code_to_id(code)

    fragments = collect_fragments(text)
    if fragments:
        articles = sorted(fragments, key=article_sort_key)
        requisites["articles"] = articles
        if code is not None:
            requisites["mentioned_articles"] = extract_mentioned_articles(text, code=code)

    return requisites


class PravoAdapter(BaseAdapter):
    """Адаптер pravo.gov.ru на фикстурах."""

    domain = "pravo.gov.ru"
    trust = "official"
    rate_limit = (3, 7)

    def __init__(self, *, fixture_index: str | Path | None = None) -> None:
        self._fixture_index = fixture_index

    def health(self) -> bool:
        """В фикстурном режиме источник считается доступным; живого обхода в MVP нет."""
        return self._fixture_index is not None

    def discover(self) -> list[str]:
        """Ссылки из фикстурной индексной страницы. Небезопасные и чужие отбрасываются."""
        if self._fixture_index is None:
            raise SourceUnavailable("живой обход pravo.gov.ru в MVP не реализован")
        html = _read_source(self._fixture_index)
        page = parse_html(html)
        found: list[str] = []
        for href in page.links:
            url = urljoin(_BASE_URL, href)
            try:
                self.allowlist.check(url)
            except AdapterError:
                continue
            if "/document/" not in url and not url.lower().endswith((".html", ".htm")):
                continue
            if url not in found:
                found.append(url)
        return found

    def parse(self, response: FetchResponse) -> DocCandidate | None:
        """Разобрать страницу публикации. Не наш формат — ``None``."""
        self.guard_response(response)
        page = parse_html(decode_body(response))
        requisites = extract_requisites(page.text)
        has_articles = bool(collect_fragments(page.text))
        if not has_articles and "number" not in requisites:
            return None
        return DocCandidate(
            url=response.url,
            kind="norm",
            requisites=requisites,
            text=page.text,
            trust=self.trust,
        )
