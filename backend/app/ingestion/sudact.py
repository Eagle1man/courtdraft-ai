"""СудАкт: разбор карточки документа и правила вежливого сбора.

Зачем отдельный модуль. Разбор чужой вёрстки и политика обхода — это не
одно и то же, и смешивать их в скрипте нельзя: политику хочется проверять
тестами без сети, а разбор — на сохранённом HTML.

Рамки сбора (согласованы с человеком, зафиксированы в коде, а не в
комментариях):

* только карточки документов `/arbitral|regular|magistrate|vsrf/doc/<id>/`;
* только то, что разрешает robots.txt: print/ajax/save/send запрещены;
* не чаще одного запроса в секунду — быстрее нельзя даже по флагу;
* ни поиска, ни листания, ни sitemap-обхода: список ссылок даёт человек.
  Массовая выкачка базы — это и ст. 1334 ГК (смежное право изготовителя
  базы), и выход за пределы исследовательской выборки;
* текст обезличивается ДО записи на диск; сырой текст на диск не попадает.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from hashlib import sha256
from urllib.parse import urlparse

from bs4 import BeautifulSoup

PORTALS = ("arbitral", "regular", "magistrate", "vsrf")

DOC_PATH_RE = re.compile(r"^/(arbitral|regular|magistrate|vsrf)/doc/([A-Za-z0-9]{6,20})/?$")
ALLOWED_HOSTS = frozenset({"sudact.ru", "www.sudact.ru"})

# Пути, запрещённые robots.txt СудАкта для любого агента. Список повторяет
# robots.txt на 2026-11-17 и проверяется ещё раз при каждом запуске: сайт
# может измениться, а агент об этом не узнает.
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

MIN_DELAY_SECONDS = 1.0
HARD_LIMIT = 500

CASE_NUMBER_RE = re.compile(r"№\s*([А-ЯA-Z]?\d{1,4}[-/]\d{1,7}(?:/\d{1,7})?/\d{4})")
DATE_RE = re.compile(r"(\d{1,2})\s+([а-яё]+)\s+(\d{4})")
MONTHS = {
    "января": 1, "февраля": 2, "марта": 3, "апреля": 4, "мая": 5, "июня": 6,
    "июля": 7, "августа": 8, "сентября": 9, "октября": 10, "ноября": 11,
    "декабря": 12,
}


class CollectionPolicyError(ValueError):
    """Нарушение рамок сбора: такой запрос делать нельзя."""


@dataclass(frozen=True)
class SudactDocument:
    url: str
    portal: str
    doc_id: str
    title: str
    court: str
    case_number: str
    decision_date: str
    text: str
    participants: list[str] = field(default_factory=list)

    def as_record(self) -> dict[str, object]:
        return {
            "source_url": self.url,
            "source": "sudact.ru",
            "portal": self.portal,
            "doc_id": self.doc_id,
            "title": self.title,
            "court": self.court,
            "case_number": self.case_number,
            "decision_date": self.decision_date,
            "participants": list(self.participants),
            "license": "public_judicial_act",
        }


def doc_id_from_url(url: str) -> tuple[str, str]:
    """Вернуть (portal, doc_id) и проверить, что это карточка документа."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise CollectionPolicyError(f"{url}: разрешены только http(s)-ссылки")
    if parsed.netloc.lower() not in ALLOWED_HOSTS:
        raise CollectionPolicyError(
            f"{url}: источник должен быть sudact.ru, получено {parsed.netloc!r}"
        )
    path = parsed.path
    match = DOC_PATH_RE.match(path)
    if not match:
        raise CollectionPolicyError(
            f"{url}: разрешены только карточки документов вида "
            f"/arbitral/doc/<id>/, получено {path!r}"
        )
    portal, doc_id = match.group(1), match.group(2)
    for pattern in DISALLOWED_PATTERNS:
        if pattern.search(path):
            raise CollectionPolicyError(f"{url}: путь запрещён robots.txt ({pattern.pattern})")
    return portal, doc_id


def check_delay(delay: float) -> float:
    """Нижняя граница частоты: медленнее можно, быстрее — нет."""
    if delay < MIN_DELAY_SECONDS:
        raise CollectionPolicyError(
            f"задержка {delay} с меньше минимальной {MIN_DELAY_SECONDS} с: "
            "сбор идёт не быстрее одного запроса в секунду"
        )
    return float(delay)


def check_limit(limit: int) -> int:
    if limit <= 0:
        raise CollectionPolicyError("--limit обязателен и должен быть больше нуля")
    if limit > HARD_LIMIT:
        raise CollectionPolicyError(
            f"лимит {limit} больше жёсткого предела {HARD_LIMIT}: это уже не выборка"
        )
    return limit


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


COURT_KIND_MAX_LEN = 60


def _region_in_parens(value: str) -> tuple[str, str]:
    """Отделить регион в скобках в конце строки, с вложенными скобками.

    «Булунский судебный участок №7 (Республика Саха (Якутия))» — регион
    содержит свои скобки, поэтому ищем парную скобку от конца, а не берём
    первое совпадение регуляркой.
    """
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
    """Разобрать строку суда sudact: «Судебный участок (регион) - Вид. Суть спора: …».

    Регион берётся из самой строки, а не из параметра запроса: фильтр
    `magistrate-area` на бесплатном доступе не применяется, и подставлять
    запрошенный регион в запись нельзя — это была бы выдуманная метка.

    Если региона в строке нет, возвращается пустая строка и вызывающий код
    обязан написать `не определено` вместо догадки.
    """
    head = value.strip()
    subject = ""
    if "Суть спора:" in head:
        head, subject = head.split("Суть спора:", 1)
        head, subject = head.strip(), subject.strip()
    kind = ""
    if " - " in head:
        name_part, tail = head.rsplit(" - ", 1)
        if 0 < len(tail) <= COURT_KIND_MAX_LEN and "(" not in tail:
            head, kind = name_part.strip(), tail.strip()
    name, region = _region_in_parens(head)
    return {
        "court_name": _clean_text(name),
        "region": region,
        "sudact_kind": kind,
        "subject": subject,
    }


def strip_ad_tail(text: str) -> str:
    """Отрезать рекламный хвост sudact.ru.

    На странице акта после подписи судьи стоит вставка «AdFox STARTПлощадка:
    sudact.ru …». В текст она попадает как обычный абзац, и её видно в каждом
    документе. Режем только при явной подписи вставки: если «AdFox START»
    встретилось без «Площадка: sudact.ru» рядом, текст акта не трогаем — лучше
    оставить мусор, чем отрезать резолютивную часть.
    """
    index = text.find("AdFox START")
    if index < 0:
        return text
    if "Площадка: sudact.ru" not in text[index : index + 200]:
        return text
    return text[:index].rstrip()


def parse_document(html: str, url: str) -> SudactDocument:
    """Разобрать карточку документа. Битый HTML — исключение, а не пустой текст."""
    portal, doc_id = doc_id_from_url(url)
    soup = BeautifulSoup(html, "html.parser")

    h1 = soup.find("h1")
    title = _clean_text(h1.get_text(" ")) if h1 else ""
    if not title:
        raise ValueError(f"{url}: не найден заголовок документа — вёрстка изменилась")

    justice = soup.select_one(".b-justice")
    court = _clean_text(justice.get_text(" ")) if justice else ""

    container = soup.select_one("td.h-col1-inner3")
    if container is None:
        raise ValueError(f"{url}: не найден контейнер текста документа")

    for tag in container.select("script, style, iframe, ins"):
        tag.decompose()
    for tag in container.select("div.footer_adv, div.h-col1-spacer, div.adv_inside_text"):
        tag.decompose()

    body_parts: list[str] = []
    anchor = container.find("hr", class_="hr-h1")
    if anchor is None:
        raise ValueError(f"{url}: не найден разделитель текста документа")
    for sibling in anchor.next_siblings:
        name = getattr(sibling, "name", None)
        if name is None:
            body_parts.append(str(sibling))
            continue
        if name == "h3":
            break
        # <br> — это перенос, а не «пустой текст»: get_text() на нём даёт
        # пустую строку, и без явной ветки весь акт склеивается в одну
        # строку («области241050, …»). Абзацы тоже ставим с новых строк.
        if name == "br":
            body_parts.append("\n")
        elif name in ("p", "div", "tr", "li", "table", "center"):
            body_parts.append("\n" + sibling.get_text("\n") + "\n")
        else:
            body_parts.append(sibling.get_text("\n"))

    text = _clean_text("".join(body_parts))
    text = strip_ad_tail(text)
    if len(text) < 80:
        raise ValueError(f"{url}: текст документа подозрительно короткий ({len(text)} символов)")

    case_match = CASE_NUMBER_RE.search(text)
    case_number = case_match.group(1) if case_match else ""

    decision_date = ""
    date_match = DATE_RE.search(title)
    if date_match:
        day, month, year = date_match.groups()
        month_number = MONTHS.get(month.lower())
        if month_number:
            decision_date = f"{year}-{month_number:02d}-{int(day):02d}"

    participants = [
        _clean_text(link.get_text(" "))
        for link in soup.select('a[href*="/participant/"]')
    ]

    return SudactDocument(
        url=url,
        portal=portal,
        doc_id=doc_id,
        title=title,
        court=court,
        case_number=case_number,
        decision_date=decision_date,
        text=text,
        participants=[p for p in participants if p],
    )


def read_url_list(lines: Iterable[str]) -> list[str]:
    """Прочитать список ссылок: по одной в строке, `#` — комментарий."""
    urls: list[str] = []
    for line in lines:
        line = line.strip().strip("\ufeff\u200b")
        if not line or line.startswith("#"):
            continue
        urls.append(line)
    return urls


def dedupe(urls: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for url in urls:
        try:
            _, doc_id = doc_id_from_url(url)
        except CollectionPolicyError:
            if url not in seen:
                seen.add(url)
                result.append(url)
            continue
        key = f"doc:{doc_id}"
        if key in seen:
            continue
        seen.add(key)
        result.append(url)
    return result


def text_sha256(text: str) -> str:
    return sha256(text.encode("utf-8")).hexdigest()
