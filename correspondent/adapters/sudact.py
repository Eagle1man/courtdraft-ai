"""Адаптер СудАкт: карточки судебных актов (разделы 9–11).

Логика разбора и рамки сбора перенесены из основного проекта
(``backend/app/ingestion/sudact.py``) без расширения:

* только карточки ``/<arbitral|regular|magistrate|vsrf>/doc/<id>/``;
* ``print``, ``ajax``, ``send``, ``save``, ``check_captcha`` запрещены
  robots.txt и отсекаются до запроса;
* поиск, пагинация и массовая выкачка не выполняются: список ссылок модуль
  получает готовым (фикстура в MVP, человек — в эксплуатации). Массовая
  выкачка базы — это ещё и ст. 1334 ГК;
* темп 5–10 секунд на запрос (раздел 9).

Доверие — ``aggregator``: реквизиты СудАкта служат наводкой, подтверждать их
нужно в официальной карточке (раздел 9). Поэтому ``trust`` в кандидате всегда
``aggregator``, а манифест помечает такие карточки как требующие проверки.

Текст СудАкт обезличивает сам (ФИО → «ФИО2», числа вырезаны). Для поиска это
недостаток источника, а не наша ошибка: адаптер не «дополняет» текст догадками.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlparse

from adapters.base import (
    AdapterError,
    BaseAdapter,
    FetchResponse,
    SourceUnavailable,
    decode_body,
)
from models import DocCandidate, article_sort_key
from pravo_diff import RU_MONTHS, make_ref

PORTALS = ("arbitral", "regular", "magistrate", "vsrf")
DOC_PATH_RE = re.compile(r"^/(arbitral|regular|magistrate|vsrf)/doc/([A-Za-z0-9]{6,20})/?$")
ALLOWED_HOSTS = frozenset({"sudact.ru", "www.sudact.ru"})

# Пути, запрещённые robots.txt СудАкта. Проверяются и при discover, и при parse:
# список может измениться, а агент об этом не узнает.
DISALLOWED_PATTERNS = (
    re.compile(r"/(vsrf|regular|arbitral|magistrate|law)/doc/print/"),
    re.compile(r"/(vsrf|regular|arbitral|magistrate|law)/doc_ajax/"),
    re.compile(r"/doc/(send|save)/"),
    re.compile(r"/law/(send|save|print)/"),
    re.compile(r"/defence/check_captcha/"),
    re.compile(r"/bookmark/"),
    re.compile(r"/account/"),
    re.compile(r"/qa/answers"),
)

BASE_URL = "https://sudact.ru"
MIN_TEXT_LENGTH = 80

CASE_NUMBER_RE = re.compile(
    r"№\s*([А-ЯA-Z]?\d{1,4}[-/]\d{1,7}(?:/\d{1,7})?/\d{4})"
)
DATE_RE = re.compile(
    r"(\d{1,2})\s+(января|февраля|марта|апреля|мая|июня|июля|августа|сентября"
    r"|октября|ноября|декабря)\s+(\d{4})",
    re.IGNORECASE,
)

_NUMBER = r"\d+(?:\.\d+)?"
_CODE = r"УК|УПК|ГК|АПК|ГПК|КоАП"
_LIST_RE = re.compile(
    rf"стать\w*\s+((?:{_NUMBER}(?:\s*,\s*|\s+и\s+|\s+)?)+)\s*({_CODE})\s*(?:РФ)?",
    re.IGNORECASE,
)
_ITEM_RE = re.compile(
    rf"ст\.?\s*({_NUMBER})(?:\s*ч\.\s*{_NUMBER})?(?:\s*п\.\s*[а-яё])?"
    rf"\s*({_CODE})\s*(?:РФ)?",
    re.IGNORECASE,
)

# Портал СудАкта → (инстанция, уровень). Портал берётся из URL, а не угадывается.
_PORTAL_LEVELS: dict[str, tuple[str, str]] = {
    "regular": ("первая инстанция", "суд первой инстанции"),
    "magistrate": ("первая инстанция", "мировой судья"),
    "arbitral": ("первая инстанция", "арбитражный суд"),
    "vsrf": ("кассация", "кассация ВС"),
}

_BLOCK_TAGS = frozenset({"p", "div", "br", "tr", "li", "table", "center", "td"})
_SKIP_TAGS = frozenset({"script", "style", "iframe", "ins"})
_AD_TAGS = frozenset({"div"})


class SudactPolicyError(AdapterError):
    """Нарушение рамок сбора: такой адрес обходить нельзя."""


def doc_url_parts(url: str) -> tuple[str, str]:
    """Проверить, что URL — карточка документа СудАкта. Вернуть (портал, doc_id)."""
    parsed = urlparse(url)
    if parsed.scheme != "https":
        raise SudactPolicyError(f"{url}: допустим только HTTPS")
    if (parsed.hostname or "").lower() not in ALLOWED_HOSTS:
        raise SudactPolicyError(f"{url}: источник должен быть sudact.ru")
    match = DOC_PATH_RE.match(parsed.path)
    if match is None:
        raise SudactPolicyError(
            f"{url}: разрешены только карточки /<portal>/doc/<id>/, получено {parsed.path!r}"
        )
    for pattern in DISALLOWED_PATTERNS:
        if pattern.search(parsed.path):
            raise SudactPolicyError(f"{url}: путь запрещён robots.txt")
    return match.group(1), match.group(2)


def dedupe_urls(urls: list[str]) -> list[str]:
    """Убрать повторы по doc_id; невалидные адреса отбрасываются."""
    seen: set[str] = set()
    result: list[str] = []
    for url in urls:
        try:
            _, doc_id = doc_url_parts(url)
        except SudactPolicyError:
            continue
        if doc_id in seen:
            continue
        seen.add(doc_id)
        result.append(url)
    return result


def parse_articles(text: str) -> tuple[str, ...]:
    """Статьи, на которые ссылается акт, в канонических реквизитах.

    Поддержаны две формы: перечисление («статьями 15, 309 ГК РФ») и одиночная
    ссылка («ст. 75 УПК»). Номера без кодекса не принимаются: без кодека
    реквизит неоднозначен.
    """
    refs: set[str] = set()
    for match in _LIST_RE.finditer(text):
        code = match.group(2)
        for number in re.findall(_NUMBER, match.group(1)):
            refs.add(make_ref(number, code))
    for match in _ITEM_RE.finditer(text):
        refs.add(make_ref(match.group(1), match.group(2)))
    return tuple(sorted(refs, key=lambda ref: article_sort_key(ref.split()[1])))


def _clean_text(value: str) -> str:
    value = value.replace("\xa0", " ")
    value = re.sub(r"[ \t]+", " ", value)
    lines = [line.strip() for line in value.splitlines()]
    collapsed: list[str] = []
    for line in lines:
        if not line and collapsed and not collapsed[-1]:
            continue
        collapsed.append(line)
    return "\n".join(collapsed).strip()


def _region_in_parens(value: str) -> tuple[str, str]:
    """Отделить регион в скобках в конце, учитывая вложенные скобки."""
    stripped = value.rstrip()
    if not stripped.endswith(")"):
        return value, ""
    depth = 0
    for index in range(len(stripped) - 1, -1, -1):
        char = stripped[index]
        if char == ")":
            depth += 1
        elif char == "(":
            depth -= 1
            if depth == 0:
                return stripped[:index].strip(), stripped[index + 1 : -1].strip()
    return value, ""


def parse_court(value: str) -> dict[str, str]:
    """Строка суда СудАкта → суд, регион, вид, предмет спора.

    Регион берётся из самой строки: фильтры СудАкта не работают, и подставлять
    запрошенный регион было бы выдуманной меткой.
    """
    head = value.strip()
    subject = ""
    if "Суть спора:" in head:
        head, subject = head.split("Суть спора:", 1)
        head, subject = head.strip(), subject.strip()
    kind = ""
    if " - " in head:
        name_part, tail = head.rsplit(" - ", 1)
        if 0 < len(tail) <= 60 and "(" not in tail:
            head, kind = name_part.strip(), tail.strip()
    name, region = _region_in_parens(head)
    return {
        "court_name": _clean_text(name),
        "region": region,
        "court_kind": kind,
        "subject": subject,
    }


def strip_ad_tail(text: str) -> str:
    """Отрезать рекламную вставку СудАкта, не рискуя резолютивной частью.

    Режем только при явной подписи «AdFox START» + «Площадка: sudact.ru» рядом.
    Иначе оставляем мусор: лучше лишний абзац, чем потерянный текст акта.
    """
    index = text.find("AdFox START")
    if index < 0:
        return text
    if "Площадка: sudact.ru" not in text[index : index + 200]:
        return text
    return text[:index].rstrip()


class _SudactPageParser(HTMLParser):
    """Малый разбор карточки: заголовок, блок суда, текст акта, ссылки.

    Дерева не строим: нужны четыре конкретных места разметки. Границы текста —
    ``hr.hr-h1`` (начало) и ``h3`` (конец), как в основном проекте.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._title: list[str] = []
        self._justice: list[str] = []
        self._body: list[str] = []
        self._links: list[str] = []
        self._in_h1 = False
        self._justice_depth = 0
        self._container_depth = 0
        self._skip_depth = 0
        self._ad_depth = 0
        self._body_started = False
        self._body_stopped = False

    @property
    def title(self) -> str:
        return _clean_text("".join(self._title))

    @property
    def court(self) -> str:
        return _clean_text("".join(self._justice))

    @property
    def text(self) -> str:
        return _clean_text("".join(self._body))

    @property
    def links(self) -> tuple[str, ...]:
        return tuple(self._links)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        classes = attributes.get("class") or ""

        if tag in _SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth:
            return

        if tag == "a" and attributes.get("href"):
            href = attributes["href"]
            if href is not None:
                self._links.append(href)

        if tag == "h1":
            self._in_h1 = True
        if tag == "div" and "b-justice" in classes:
            self._justice_depth += 1
        if tag == "td" and "h-col1-inner3" in classes:
            self._container_depth += 1

        if self._container_depth and not self._body_stopped:
            if tag == "hr" and "hr-h1" in classes:
                self._body_started = True
                return
            if tag == "h3":
                self._body_stopped = True
                return
            if tag in _AD_TAGS and any(
                marker in classes for marker in ("footer_adv", "h-col1-spacer", "adv_inside_text")
            ):
                self._ad_depth += 1
                self._skip_depth += 1
                return
            if self._body_started and tag in _BLOCK_TAGS:
                self._body.append("\n")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if tag == "div" and self._ad_depth:
            self._ad_depth -= 1
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if tag == "h1":
            self._in_h1 = False
        if tag == "div" and self._justice_depth:
            self._justice_depth -= 1
        if tag == "td" and self._container_depth:
            self._container_depth -= 1
        if (
            tag in _BLOCK_TAGS
            and self._body_started
            and not self._body_stopped
            and self._container_depth
        ):
            self._body.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth:
            return
        if self._in_h1:
            self._title.append(data)
        if self._justice_depth:
            self._justice.append(data)
        if self._container_depth and self._body_started and not self._body_stopped:
            self._body.append(data)


@dataclass(frozen=True)
class SudactPage:
    """Разобранная карточка: без решений о релевантности."""

    title: str
    court: str
    text: str
    links: tuple[str, ...]


def parse_page(html: str) -> SudactPage:
    """Разобрать карточку. Пустой заголовок или текст — исключение наверху."""
    parser = _SudactPageParser()
    parser.feed(html)
    parser.close()
    return SudactPage(
        title=parser.title,
        court=parser.court,
        text=strip_ad_tail(parser.text),
        links=parser.links,
    )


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


def _decision_date(title: str, text: str) -> str:
    """Дата акта из заголовка (при отсутствии — из текста). ``""`` = не распознана.

    Некорректная календарная дата («31 февраля») считается нераспознанной:
    подставлять соседнюю дату нельзя.
    """
    match = DATE_RE.search(title) or DATE_RE.search(text)
    if match is None:
        return ""
    month = RU_MONTHS.get(match.group(2).lower())
    if month is None:
        return ""
    try:
        return date(int(match.group(3)), month, int(match.group(1))).isoformat()
    except ValueError:
        return ""


class SudactAdapter(BaseAdapter):
    """Адаптер СудАкта на фикстурах. Доверие — ``aggregator``."""

    domain = "sudact.ru"
    trust = "aggregator"
    rate_limit = (5, 10)

    def __init__(self, *, fixture_index: str | Path | None = None) -> None:
        self._fixture_index = fixture_index

    def health(self) -> bool:
        """В фикстурном режиме источник доступен; живого обхода в MVP нет."""
        return self._fixture_index is not None

    def discover(self) -> list[str]:
        """Ссылки на карточки из фикстурного списка. Поиск и пагинация не выполняются."""
        if self._fixture_index is None:
            raise SourceUnavailable("живой обход sudact.ru в MVP не реализован")
        page = parse_page(_read_source(self._fixture_index))
        resolved = [urljoin(BASE_URL + "/", href) for href in page.links]
        return dedupe_urls(resolved)

    def parse(self, response: FetchResponse) -> DocCandidate | None:
        """Карточка акта → кандидат практики. Не карточка — ошибка политики."""
        self.allowlist.check(response.url)
        self.guard_response(response)
        portal, doc_id = doc_url_parts(response.url)

        page = parse_page(decode_body(response))
        if not page.title:
            raise AdapterError(f"{response.url}: не найден заголовок — вёрстка изменилась")
        if len(page.text) < MIN_TEXT_LENGTH:
            raise AdapterError(
                f"{response.url}: текст подозрительно короткий ({len(page.text)} символов)"
            )

        court = parse_court(page.court)
        instance, level = _PORTAL_LEVELS[portal]
        case_match = CASE_NUMBER_RE.search(f"{page.title}\n{page.text}")
        decision_date = _decision_date(page.title, page.text)

        requisites: dict[str, object] = {
            "title": page.title,
            "court": court["court_name"],
            "region": court["region"],
            "court_kind": court["court_kind"],
            "subject": court["subject"],
            "case_no": case_match.group(1) if case_match is not None else "",
            "instance": instance,
            "level": level,
            "articles": list(parse_articles(page.text)),
            "portal": portal,
            "doc_id": doc_id,
        }
        if decision_date:
            requisites["date"] = decision_date

        return DocCandidate(
            url=response.url,
            kind="practice",
            requisites=requisites,
            text=page.text,
            trust=self.trust,
        )
