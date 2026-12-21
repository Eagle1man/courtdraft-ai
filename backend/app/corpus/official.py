"""Загрузка сведённых редакций кодексов с официального портала.

Источник — официальный интернет-портал правовой информации
(actual.pravo.gov.ru), у которого есть read-only API. В отличие от
`publication.pravo.gov.ru`, здесь лежит **сведённый** текст с учётом
изменений, а не отдельные законы о поправках — именно он нужен для
проверки норм на дату события.

Ограничения намеренно жёсткие:

* короткий список УК/УПК (``CODES``) и отдельный список сведённых актов
  ``OFFICIAL_ACTS`` (ГК ч. 1–4, ГПК, СК, НК ч. 1–2) с поиском по точному
  названию и номеру закона;
* только API-путь ``/api/ebpi/`` на хосте портала;
* не чаще одного запроса в секунду, не более 20 запросов за запуск;
* берётся только редакция с ``actual=true`` (или на дату ``as_of``),
  официальная и полная;
* редакционные сноски «(в ред. ФЗ от …)» удаляются: это не текст нормы.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import quote, urlparse

from app.datasets.law_corpus import LawArticle, parse_articles

from .errors import CorpusError

API = "http://actual.pravo.gov.ru:8000/api/ebpi/"
ALLOWED_HOST = "actual.pravo.gov.ru"
API_PREFIX = "/api/ebpi/"
USER_AGENT = "courtdraft-ai official codes fetcher (local, read-only)"
MIN_DELAY = 1.0
MAX_REQUESTS = 20
TIMEOUT = 60


@dataclass(frozen=True, slots=True)
class CodeSpec:
    """Ожидаемые реквизиты кодекса: без сверки номеров не берём текст."""

    code: str
    name: str
    law_number: str
    part: str = ""


CODES: dict[str, CodeSpec] = {
    "УК": CodeSpec("УК", "Уголовный кодекс Российской Федерации", "63-ФЗ"),
    "УПК": CodeSpec(
        "УПК", "Уголовно-процессуальный кодекс Российской Федерации", "174-ФЗ"
    ),
}

#: Сведённые акты, нужные для проверки гражданских дел. Ключ — часть акта
#: (у ГК/НК их несколько), а ``code`` — кодекс в корпусе. Названия и номера
#: законов сверяются с карточкой портала: без точного совпадения текст не
#: берётся.
OFFICIAL_ACTS: dict[str, CodeSpec] = {
    "ГК.1": CodeSpec(
        "ГК",
        "Гражданский кодекс Российской Федерации. Часть первая",
        "51-ФЗ",
        "часть первая",
    ),
    "ГК.2": CodeSpec(
        "ГК",
        "Гражданский кодекс Российской Федерации. Часть вторая",
        "14-ФЗ",
        "часть вторая",
    ),
    "ГК.3": CodeSpec(
        "ГК",
        "Гражданский кодекс Российской Федерации. Часть третья",
        "146-ФЗ",
        "часть третья",
    ),
    "ГК.4": CodeSpec(
        "ГК",
        "Гражданский кодекс Российской Федерации. Часть четвертая",
        "230-ФЗ",
        "часть четвертая",
    ),
    "ГПК": CodeSpec(
        "ГПК",
        "Гражданский процессуальный кодекс Российской Федерации",
        "138-ФЗ",
    ),
    "СК": CodeSpec(
        "СК",
        "Семейный кодекс Российской Федерации",
        "223-ФЗ",
    ),
    "НК.1": CodeSpec(
        "НК",
        "Налоговый кодекс Российской Федерации. Часть первая",
        "146-ФЗ",
        "часть первая",
    ),
    "НК.2": CodeSpec(
        "НК",
        "Налоговый кодекс Российской Федерации. Часть вторая",
        "117-ФЗ",
        "часть вторая",
    ),
}


@dataclass(frozen=True, slots=True)
class EditionPeriod:
    """Выбранная официальная редакция и период её действия."""

    redaction: dict[str, Any]
    effective_from: date
    effective_to: date | None


@dataclass(frozen=True, slots=True)
class OfficialDocument:
    """Найденный документ и выбранная редакция."""

    spec: CodeSpec
    docid: int
    document_hash: str
    redid: int
    edition_date: str
    edition_caption: str
    source_url: str


@dataclass(frozen=True, slots=True)
class FetchResult:
    """Записи статей и данные о редакции для происхождения."""

    records: tuple[dict[str, Any], ...]
    documents: tuple[OfficialDocument, ...]


Getter = Callable[[str], bytes]
Sleeper = Callable[[float], None]


def _http_get(url: str) -> bytes:
    # Схема и хост проверены в PortalClient.json до вызова; здесь только
    # повторная проверка перенаправления.
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})  # noqa: S310
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:  # noqa: S310
        if urlparse(response.geturl()).hostname != ALLOWED_HOST:
            raise CorpusError("портал перенаправил запрос на другой хост")
        payload = response.read()
        return bytes(payload)


def check_url(url: str) -> None:
    """Впустить только read-only API официального портала."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise CorpusError(f"недопустимая схема URL: {url}")
    if parsed.hostname != ALLOWED_HOST:
        raise CorpusError(f"запрос к чужому хосту запрещён: {url}")
    path = PurePosixPath(parsed.path)
    if not str(path).startswith(API_PREFIX) or ".." in path.parts:
        raise CorpusError(f"запрос вне API-пути портала запрещён: {url}")


class PortalClient:
    """Клиент с фиксированным темпом и жёстким лимитом запросов."""

    def __init__(
        self,
        *,
        get: Getter | None = None,
        sleep: Sleeper | None = None,
        min_delay: float = MIN_DELAY,
        max_requests: int = MAX_REQUESTS,
    ) -> None:
        self.get = get or _http_get
        self.sleep = sleep or time.sleep
        self.min_delay = min_delay
        self.max_requests = max_requests
        self.requests = 0
        self._last: float | None = None

    def json(self, url: str) -> dict[str, Any]:
        check_url(url)
        if self._last is not None:
            remaining = self.min_delay - (time.monotonic() - self._last)
            if remaining > 0:
                self.sleep(remaining)
        self.requests += 1
        if self.requests > self.max_requests:
            raise CorpusError(
                f"превышен лимит запросов к порталу ({self.max_requests}); "
                "массовая выгрузка не поддерживается"
            )
        data = self.get(url)
        self._last = time.monotonic()
        try:
            payload = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise CorpusError(f"портал вернул не JSON: {url}") from error
        if not isinstance(payload, dict):
            raise CorpusError(f"портал вернул не объект JSON: {url}")
        return payload


def _attrsearch_url(name: str) -> str:
    query = [
        {"AttrId": 7, "AttrMode": 1, "Words": [name]},
        {"AttrId": 999, "AttrMode": 1, "Words": [10, "type", 20220701, 0, 1]},
    ]
    return API + "attrsearch/?bpa=ebpi&q=" + quote(
        json.dumps(query, ensure_ascii=False), safe=""
    )


def find_document(client: PortalClient, spec: CodeSpec) -> tuple[int, str]:
    """Найти кодекс по точному названию и номеру закона.

    Поиск выдаёт и поправки: они содержат то же название в тексте.
    Отбираем только документ, у которого реквизит — «Кодекс … № N-ФЗ».
    Два подходящих документа — ошибка: выбирать наугад нельзя.
    """
    payload = client.json(_attrsearch_url(spec.name))
    found = [
        item
        for item in payload.get("docs", [])
        if isinstance(item, dict)
        and str(item.get("docpassing", "")).startswith("Кодекс")
        and spec.law_number in str(item.get("docpassing", ""))
    ]
    if len(found) != 1:
        raise CorpusError(
            f"{spec.code}: найдено {len(found)} документов с номером "
            f"{spec.law_number}; нужен ровно один"
        )
    item = found[0]
    return int(item["docid"]), str(item["dochash"])


def select_redaction(client: PortalClient, document_hash: str, spec: CodeSpec) -> dict[str, Any]:
    """Выбрать единственную актуальную официальную полную редакцию."""
    url = API + "redactions/?bpa=ebpi&t=" + quote(
        json.dumps({"hash": document_hash}, ensure_ascii=False), safe=""
    )
    payload = client.json(url)
    if payload.get("error"):
        raise CorpusError(f"{spec.code}: ошибка портала: {payload['error']}")
    current = [
        item
        for item in payload.get("redactions", [])
        if isinstance(item, dict)
        and (item.get("actual") is True or "актуальн" in str(item.get("redstatus", "")).lower())
    ]
    if len(current) != 1:
        raise CorpusError(
            f"{spec.code}: актуальных редакций {len(current)}, ожидалась одна"
        )
    redaction = current[0]
    if not redaction.get("redofficial") or not redaction.get("redcompleted"):
        raise CorpusError(f"{spec.code}: редакция не официальная или неполная")
    if not redaction.get("hascontent") or not redaction.get("contentcomplete"):
        raise CorpusError(f"{spec.code}: у редакции нет полного текста")
    return redaction


def fetch_html(client: PortalClient, redid: int, spec: CodeSpec) -> tuple[str, str]:
    """Получить HTML сведённого текста и его отпечаток."""
    url = API + f"redtext?bpa=ebpi&t={redid}&ttl=0"
    payload = client.json(url)
    html = str(payload.get("redtext", ""))
    if "<html" not in html.lower() or not re.search(r"Статья\s+\d+", html):
        raise CorpusError(f"{spec.code}: портал вернул пустой или неожиданный текст")
    return html, hashlib.sha256(html.encode("utf-8")).hexdigest()


def _restore_dotted_article_numbers(soup: Any) -> None:
    """Вернуть точку в дробных номерах статей вида «333.19».

    Портал отдаёт заголовок «Статья 333<span class="W9">19</span>. …»:
    дробная часть вынесена в отдельный span без точки. Без восстановления
    «333.19» превращается в «33319» и статья НК о госпошлине теряется.
    Правим только заголовки статей (p.H), не трогая ссылки внутри текста.
    """
    for heading in soup.select("p.H"):
        text = heading.get_text("", strip=True)
        if not text.startswith("Статья "):
            continue
        for span in heading.find_all("span", class_="W9"):
            value = span.get_text(strip=True)
            if not value or value.startswith("."):
                continue
            previous = span.find_previous_sibling(string=True)
            if previous is None or not re.search(r"\d\s*$", str(previous)):
                continue
            span.string = f".{value}"
        # Собираем заголовок в один текстовый узел: иначе get_text("\n")
        # вставит перевод строки между «333» и «.19» и regex заголовка
        # прочитает «Статья 333» с названием «19».
        flat = heading.get_text("", strip=True)
        heading.clear()
        heading.append(flat)


def parse_official_html(html: str, *, code: str) -> list[LawArticle]:
    """Разобрать HTML в статьи, убрав редакционные сноски.

    Сноски «(в ред. Федерального закона от …)» — метаданные издания, а
    не часть нормы. Если их не убрать, они попадут в текст статьи и в
    обучающий корпус.
    """
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "lxml")
    for node in soup.select("span.mark, script, style"):
        node.decompose()
    _restore_dotted_article_numbers(soup)
    return parse_articles(soup.get_text("\n"), code=code)


def fetch_codes(
    codes: tuple[str, ...],
    *,
    client: PortalClient | None = None,
    max_articles: int = 0,
) -> FetchResult:
    """Собрать статьи выбранных кодексов из официальной редакции."""
    if not codes:
        raise CorpusError("не указан ни один кодекс")
    unknown = [code for code in codes if code not in CODES]
    if unknown:
        raise CorpusError(f"неподдерживаемые кодексы: {', '.join(unknown)}")

    session = client or PortalClient()
    records: list[dict[str, Any]] = []
    documents: list[OfficialDocument] = []

    for code in codes:
        spec = CODES[code]
        docid, document_hash = find_document(session, spec)
        redaction = select_redaction(session, document_hash, spec)
        html, html_sha = fetch_html(session, int(redaction["redid"]), spec)
        effective_from = str(redaction.get("reddatetimed", ""))[:10]
        edition = str(redaction.get("redcaption", ""))
        articles = parse_official_html(html, code=code)
        if not articles:
            raise CorpusError(f"{code}: не найдено ни одной статьи в официальном тексте")
        if max_articles:
            articles = articles[:max_articles]
        source = (
            "http://actual.pravo.gov.ru/content/content.html#hash="
            f"{document_hash}&bpa=ebpi"
        )
        documents.append(
            OfficialDocument(
                spec=spec,
                docid=docid,
                document_hash=document_hash,
                redid=int(redaction["redid"]),
                edition_date=effective_from,
                edition_caption=edition,
                source_url=source,
            )
        )
        for article in articles:
            if not article.text.strip():
                continue
            records.append(
                {
                    "kind": "law",
                    "code": code,
                    "article": article.number,
                    "title": article.title,
                    "part": article.part,
                    "text": article.text,
                    "effective_from": effective_from,
                    "effective_to": "",
                    "edition": edition,
                    "source": source,
                    "source_sha256": html_sha,
                    "source_locator": f"redid:{redaction['redid']}:art:{article.number}",
                }
            )
    return FetchResult(records=tuple(records), documents=tuple(documents))


def _redaction_date(item: dict[str, Any]) -> date | None:
    """Дата редакции из карточки портала (``reddatetimed`` или ``reddate``)."""
    raw = str(item.get("reddatetimed") or "").strip()
    if len(raw) >= 10:
        try:
            return date.fromisoformat(raw[:10])
        except ValueError:
            pass
    red = str(item.get("reddate") or "").strip()
    if len(red) == 8 and red.isdigit():
        try:
            return date(int(red[:4]), int(red[4:6]), int(red[6:8]))
        except ValueError:
            return None
    return None


def _fetch_redactions(
    client: PortalClient, document_hash: str, spec: CodeSpec
) -> list[dict[str, Any]]:
    url = API + "redactions/?bpa=ebpi&t=" + quote(
        json.dumps({"hash": document_hash}, ensure_ascii=False), safe=""
    )
    payload = client.json(url)
    if payload.get("error"):
        raise CorpusError(f"{spec.code}: ошибка портала: {payload['error']}")
    raw = payload.get("redactions")
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, dict)]


def select_redaction_period(
    client: PortalClient,
    document_hash: str,
    spec: CodeSpec,
    *,
    as_of: date | None = None,
) -> EditionPeriod:
    """Выбрать официальную полную редакцию и период её действия.

    Без ``as_of`` берётся единственная ``actual=true``. С ``as_of`` —
    последняя официальная полная редакция с датой не позже ``as_of``;
    будущие/не вступившие в силу редакции не выбираются. ``effective_to`` —
    день перед следующей официальной редакцией (или ``None``, если её нет).
    Неоднозначность (несколько подходящих на одну дату) — ошибка, а не
    выбор первой попавшейся.
    """
    items = _fetch_redactions(client, document_hash, spec)
    official: list[tuple[date, dict[str, Any]]] = []
    for item in items:
        if not (
            item.get("redofficial") is True
            and item.get("redcompleted") is True
            and item.get("hascontent") is True
            and item.get("contentcomplete") is True
        ):
            continue
        moment = _redaction_date(item)
        if moment is None:
            continue
        official.append((moment, item))
    if not official:
        raise CorpusError(f"{spec.code}: нет официальных полных редакций")

    if as_of is None:
        current = [
            (moment, item)
            for moment, item in official
            if item.get("actual") is True
            or "актуальн" in str(item.get("redstatus", "")).lower()
        ]
        if len(current) != 1:
            raise CorpusError(
                f"{spec.code}: актуальных редакций {len(current)}, ожидалась одна"
            )
        chosen_date, chosen = current[0]
    else:
        eligible = [
            (moment, item)
            for moment, item in official
            if moment <= as_of
            and "не вступившая" not in str(item.get("redcaption", "")).lower()
        ]
        if not eligible:
            raise CorpusError(
                f"{spec.code}: нет официальной редакции на {as_of.isoformat()}"
            )
        latest_date = max(moment for moment, _ in eligible)
        at_date = [item for moment, item in eligible if moment == latest_date]
        if len(at_date) != 1:
            raise CorpusError(
                f"{spec.code}: неоднозначная редакция на {as_of.isoformat()} "
                f"({len(at_date)} записей)"
            )
        chosen_date = latest_date
        chosen = at_date[0]

    later = sorted(moment for moment, _ in official if moment > chosen_date)
    effective_to = later[0] - timedelta(days=1) if later else None
    return EditionPeriod(
        redaction=chosen,
        effective_from=chosen_date,
        effective_to=effective_to,
    )


def fetch_official_edition(
    act_key: str,
    *,
    client: PortalClient | None = None,
    as_of: date | None = None,
    max_articles: int = 0,
) -> FetchResult:
    """Собрать статьи официальной сведённой редакции акта (actual/api).

    ``act_key`` — из ``OFFICIAL_ACTS`` (ГК.1..4, ГПК, СК, НК.1..2). Записи
    пригодны для ``scripts/import_laws.py``: содержат текст, редакцию,
    период действия, официальный URL и SHA-256 исходного HTML.
    """
    spec = OFFICIAL_ACTS.get(act_key)
    if spec is None:
        known = ", ".join(sorted(OFFICIAL_ACTS))
        raise CorpusError(f"неизвестный акт {act_key!r}; известны: {known}")

    session = client or PortalClient(max_requests=8)
    docid, document_hash = find_document(session, spec)
    period = select_redaction_period(session, document_hash, spec, as_of=as_of)
    redaction = period.redaction
    redid = int(redaction["redid"])
    html, html_sha = fetch_html(session, redid, spec)
    articles = parse_official_html(html, code=spec.code)
    if not articles:
        raise CorpusError(f"{act_key}: не найдено ни одной статьи в официальном тексте")
    if max_articles:
        articles = articles[:max_articles]

    edition = str(redaction.get("redcaption", "")).strip()
    source_url = (
        "https://actual.pravo.gov.ru/content/content.html"
        f"#hash={document_hash}&bpa=ebpi&redid={redid}"
    )
    fetched_at = datetime.now(UTC).isoformat(timespec="seconds")
    records: list[dict[str, Any]] = []
    for article in articles:
        if not article.text.strip():
            continue
        records.append(
            {
                "kind": "law",
                "code": spec.code,
                "article": article.number,
                "title": article.title,
                "part": article.part or spec.part,
                "text": article.text,
                "edition": edition,
                "effective_from": period.effective_from.isoformat(),
                "effective_to": (
                    period.effective_to.isoformat()
                    if period.effective_to is not None
                    else None
                ),
                "source_url": source_url,
                "source": {
                    "file": f"{act_key}_{redid}.html",
                    "locator": f"redid:{redid}:art:{article.number}",
                    "sha256": html_sha,
                },
                "source_sha256": html_sha,
                "source_locator": f"redid:{redid}:art:{article.number}",
                "official": True,
                "act_key": act_key,
                "document_title": spec.name,
                "document_number": spec.law_number,
                "document_part": spec.part,
                "document_id": docid,
                "document_hash": document_hash,
                "redid": redid,
                "redcaption": edition,
                "redofficial": True,
                "redcompleted": True,
                "fetched_at": fetched_at,
            }
        )
    document = OfficialDocument(
        spec=spec,
        docid=docid,
        document_hash=document_hash,
        redid=redid,
        edition_date=period.effective_from.isoformat(),
        edition_caption=edition,
        source_url=source_url,
    )
    return FetchResult(records=tuple(records), documents=(document,))

