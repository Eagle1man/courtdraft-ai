"""Адаптер БСР (bank of court decisions, bsr.sudrf.ru) для практики.

Парсинг построен на локальных HTML-фикстурах и помечен как требующий проверки
на живом сайте. Публичный интерфейс БСР исторически использует формы/POST для
поиска; адаптер не выполняет POST и возвращает unsupported:post_required для
таких сценариев. Сетевой обход выключен по умолчанию.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from html.parser import HTMLParser
from pathlib import Path
from typing import Literal
from urllib.parse import urljoin, urlparse

from adapters.base import (
    AdapterError,
    Allowlist,
    BaseAdapter,
    FetchResponse,
    SourceUnavailable,
    decode_body,
    detect_captcha,
)
from adapters.http import (
    AdapterRunResult,
    HttpConfig,
    NetworkDisabled,
    PoliteFetcher,
    RobotsBlocked,
)
from models import DocCandidate, PracticeItem, article_sort_key
from pravo_diff import RU_MONTHS, make_ref

DEFAULT_BSR_HOSTS = frozenset({"bsr.sudrf.ru"})
BASE_URL = "https://bsr.sudrf.ru/"
MIN_TEXT_LENGTH = 60

CASE_NUMBER_RE = re.compile(
    r"(?:№\s*)?([А-ЯA-Z0-9]{1,6}[-/]\d{1,7}(?:[-/][A-Za-zА-Яа-я0-9]+)?(?:/\d{2,4})?)"
)
DATE_RE = re.compile(r"(\d{2})\.(\d{2})\.(\d{4})")
DATE_RU_RE = re.compile(
    r"(\d{1,2})\s+(января|февраля|марта|апреля|мая|июня|июля|августа|сентября"
    r"|октября|ноября|декабря)\s+(\d{4})",
    re.IGNORECASE,
)

_NUMBER = r"\d+(?:\.\d+)?"
_CODE = r"УК|УПК|ГК|АПК|ГПК|КоАП|КАС|ТК|СК|ЖК|НК"
_LIST_RE = re.compile(
    rf"стать\w*\s+((?:{_NUMBER}(?:\s*,\s*|\s+и\s+|\s+)?)+)\s*({_CODE})\s*(?:РФ)?",
    re.IGNORECASE,
)
_ITEM_RE = re.compile(
    rf"ст\.?\s*({_NUMBER})(?:\s*ч\.\s*{_NUMBER})?(?:\s*п\.\s*[а-яё0-9]+)?"
    rf"\s*({_CODE})\s*(?:РФ)?",
    re.IGNORECASE,
)

_BLOCK_TAGS = frozenset(
    {"p", "div", "br", "li", "tr", "td", "h1", "h2", "h3", "article", "section", "pre"}
)
_SKIP_TAGS = frozenset({"script", "style", "noscript"})


class BsrPolicyError(AdapterError):
    """Нарушение политики обхода БСР."""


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


def parse_articles(text: str) -> tuple[str, ...]:
    refs: set[str] = set()
    for match in _LIST_RE.finditer(text):
        code = match.group(2)
        for number in re.findall(_NUMBER, match.group(1)):
            refs.add(make_ref(number, code))
    for match in _ITEM_RE.finditer(text):
        refs.add(make_ref(match.group(1), match.group(2)))
    return tuple(sorted(refs, key=lambda ref: article_sort_key(ref.split()[1])))


def _parse_iso_date(value: str) -> str:
    match = DATE_RE.search(value)
    if match is not None:
        day, month, year = (int(match.group(1)), int(match.group(2)), int(match.group(3)))
        try:
            return date(year, month, day).isoformat()
        except ValueError:
            return ""
    ru_match = DATE_RU_RE.search(value)
    if ru_match is not None:
        month_num = RU_MONTHS.get(ru_match.group(2).lower())
        if month_num is None:
            return ""
        try:
            return date(int(ru_match.group(3)), month_num, int(ru_match.group(1))).isoformat()
        except ValueError:
            return ""
    return ""


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: list[str] = []
        self._skip_depth = 0
        self.links: list[tuple[str, str]] = []
        self._href: str | None = None
        self._link_text: list[str] = []

    @property
    def text(self) -> str:
        return _clean_text("".join(self._parts))

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if tag in _SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth:
            return
        if tag == "a":
            self._href = attributes.get("href")
            self._link_text = []
        if tag in _BLOCK_TAGS:
            self._parts.append("\n")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag in {"br"}:
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if self._skip_depth:
            return
        if tag == "a":
            if self._href:
                label = _clean_text("".join(self._link_text))
                self.links.append((self._href, label))
            self._href = None
            self._link_text = []
        if tag in _BLOCK_TAGS:
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth:
            return
        self._parts.append(data)
        if self._href is not None:
            self._link_text.append(data)


@dataclass(frozen=True)
class BsrCard:
    url: str
    title: str
    case_number: str
    date: str
    court: str
    instance: str
    text: str
    articles: tuple[str, ...]


def make_bsr_allowlist(hosts: frozenset[str] | None = None) -> Allowlist:
    return Allowlist(domains=DEFAULT_BSR_HOSTS if hosts is None else hosts)


def _is_allowed_bsr_url(url: str, allowlist: Allowlist) -> str:
    host = allowlist.check(url)
    return host


def parse_list_html(
    html: str,
    *,
    base_url: str = BASE_URL,
    allowlist: Allowlist | None = None,
) -> list[str]:
    """Извлечь ссылки на карточки из HTML списка (структура по фикстуре)."""
    allow = allowlist or make_bsr_allowlist()
    parser = _TextExtractor()
    parser.feed(html)
    parser.close()
    urls: list[str] = []
    seen: set[str] = set()
    for href, _label in parser.links:
        absolute = urljoin(base_url, href)
        try:
            _is_allowed_bsr_url(absolute, allow)
        except Exception:
            continue
        path = urlparse(absolute).path
        # Фикстурный/ожидаемый паттерн. Требует проверки на живом сайте.
        if not re.search(r"/(modules\.php|card|act|document|bsr/)", path, re.IGNORECASE):
            continue
        if absolute in seen:
            continue
        seen.add(absolute)
        urls.append(absolute)
    return urls


def parse_card_html(html: str, *, url: str, allowlist: Allowlist | None = None) -> BsrCard:
    """Разобрать карточку БСР из HTML (структура по фикстуре)."""
    allow = allowlist or make_bsr_allowlist()
    _is_allowed_bsr_url(url, allow)
    parser = _TextExtractor()
    parser.feed(html)
    parser.close()
    text = parser.text
    if len(text) < MIN_TEXT_LENGTH:
        raise AdapterError(f"{url}: текст карточки слишком короткий ({len(text)} символов)")

    title = ""
    title_match = re.search(r"<h1[^>]*>(.*?)</h1>", html, re.IGNORECASE | re.DOTALL)
    if title_match is not None:
        title = _clean_text(re.sub(r"<[^>]+>", " ", title_match.group(1)))
    if not title:
        for line in text.splitlines():
            if line.strip():
                title = line.strip()[:300]
                break
    if not title:
        raise AdapterError(f"{url}: не найден заголовок карточки")

    case_match = CASE_NUMBER_RE.search(title) or CASE_NUMBER_RE.search(text)
    case_number = case_match.group(1) if case_match is not None else ""
    date_value = _parse_iso_date(title) or _parse_iso_date(text)

    court = ""
    court_match = re.search(r"(?:Суд|Судья)\s*:\s*([^\n<]+)", text, re.IGNORECASE)
    if court_match is not None:
        court = _clean_text(court_match.group(1))
    if not court:
        court = "Суд (БСР)"

    instance = "Первая инстанция"
    lowered = f"{title}\n{text[:1000]}".lower()
    if "апелляц" in lowered:
        instance = "Апелляция"
    elif "кассац" in lowered:
        instance = "Кассация"
    elif "надзор" in lowered:
        instance = "Надзор"

    articles = parse_articles(text)
    return BsrCard(
        url=url,
        title=title,
        case_number=case_number,
        date=date_value,
        court=court,
        instance=instance,
        text=text,
        articles=articles,
    )


class BsrAdapter(BaseAdapter):
    """Адаптер БСР. Сетевой обход выключен по умолчанию."""

    domain = "bsr.sudrf.ru"
    trust = "official"
    rate_limit = (2, 5)

    def __init__(
        self,
        *,
        fetcher: PoliteFetcher | None = None,
        config: HttpConfig | None = None,
        fixture_index: str | Path | None = None,
        allowed_hosts: frozenset[str] | None = None,
    ) -> None:
        self.allowlist = make_bsr_allowlist(allowed_hosts)
        self._config = config or HttpConfig(enabled=False)
        self._fetcher = fetcher or PoliteFetcher(config=self._config, allowlist=self.allowlist)
        self._fixture_index = fixture_index

    def health(self) -> bool:
        return bool(self._config.enabled or self._fixture_index is not None)

    def discover(self) -> list[str]:
        """Ссылки из фикстурного индекса. Живой поиск через POST не поддерживается."""
        if self._fixture_index is None:
            if not self._config.enabled:
                return []
            # Поиск в БСР требует формы/POST — не выполняем.
            raise SourceUnavailable("bsr: live discover требует POST/форму (unsupported)")
        html = Path(self._fixture_index).read_text(encoding="utf-8")
        return parse_list_html(html, allowlist=self.allowlist)[: self._config.max_pages]

    def parse(self, response: FetchResponse) -> DocCandidate | None:
        self.allowlist.check(response.url)
        self._guard_status(response)
        self.guard_response(response)
        card = parse_card_html(decode_body(response), url=response.url, allowlist=self.allowlist)
        return self._to_candidate(card)

    def _guard_status(self, response: FetchResponse) -> None:
        if response.status_code in {401, 403, 429}:
            raise SourceUnavailable(
                f"{self.domain}: blocked HTTP {response.status_code} for {response.url}"
            )
        if response.status_code != 200:
            raise SourceUnavailable(
                f"{self.domain}: HTTP {response.status_code} for {response.url}"
            )

    def _to_candidate(self, card: BsrCard) -> DocCandidate:
        requisites: dict[str, object] = {
            "title": card.title,
            "court": card.court,
            "case_no": card.case_number,
            "instance": card.instance,
            "level": card.instance,
            "articles": list(card.articles),
            "doc_id": urlparse(card.url).path.rstrip("/").split("/")[-1] or "bsr_doc",
        }
        if card.date:
            requisites["date"] = card.date
        return DocCandidate(
            url=card.url,
            kind="practice",
            requisites=requisites,
            text=card.text,
            trust=self.trust,
        )

    def to_practice_item(self, card: BsrCard, *, doc_ref: str) -> PracticeItem | None:
        if not card.date or not card.case_number or not card.articles:
            return None
        host = (urlparse(card.url).hostname or "").lower()
        official_hosts = {domain.lower() for domain in self.allowlist.domains}
        is_official = host in official_hosts or any(
            host == domain or host.endswith("." + domain) for domain in official_hosts
        )
        trust: Literal["official", "aggregator"] = "official" if is_official else "aggregator"
        try:
            return PracticeItem(
                doc_ref=doc_ref,
                title=card.title,
                court=card.court,
                instance=card.instance,
                date=date.fromisoformat(card.date),
                level=card.instance,
                trust=trust,
                articles=card.articles,
                case_no=card.case_number,
            )
        except Exception:
            return None

    def fetch_and_parse(self, url: str) -> AdapterRunResult:
        if not self._config.enabled:
            return AdapterRunResult(status="disabled", reason="network disabled")
        try:
            self.allowlist.check(url)
            request = self._fetcher.build_request(url)
            response = self._fetcher.fetch(request)
        except NetworkDisabled:
            return AdapterRunResult(status="disabled", reason="network disabled")
        except RobotsBlocked as exc:
            return AdapterRunResult(status="blocked", reason=str(exc), blocked=(url,))
        except BsrPolicyError as exc:
            return AdapterRunResult(status="blocked", reason=str(exc), blocked=(url,))
        except Exception as exc:
            return AdapterRunResult(status="error", reason=f"{type(exc).__name__}: {exc}")

        if response.status_code in {401, 403, 429}:
            return AdapterRunResult(
                status="blocked",
                reason=f"http_{response.status_code}",
                blocked=(url,),
            )

        body_text = decode_body(response)
        if detect_captcha(body_text):
            return AdapterRunResult(status="blocked", reason="captcha", blocked=(url,))

        try:
            self.guard_response(response)
            card = parse_card_html(body_text, url=url, allowlist=self.allowlist)
        except Exception as exc:
            return AdapterRunResult(status="error", reason=f"{type(exc).__name__}: {exc}")

        candidate = self._to_candidate(card)
        practice_item = self.to_practice_item(card, doc_ref="docs_00001")
        items = (practice_item,) if practice_item is not None else ()
        return AdapterRunResult(
            status="ok",
            reason="parsed",
            items=(candidate,),
            practice_items=items,
        )

    def search(self, query: str) -> AdapterRunResult:
        """Поиск в БСР. POST/формы не поддерживаются — возвращает unsupported."""
        if not self._config.enabled:
            return AdapterRunResult(status="disabled", reason="network disabled")
        # Публичный интерфейс БСР требует POST/форму для поиска.
        # Адаптер намеренно не выполняет POST.
        return AdapterRunResult(status="unsupported", reason="unsupported:post_required")
