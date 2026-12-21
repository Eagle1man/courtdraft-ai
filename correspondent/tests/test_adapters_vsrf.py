"""Тесты сетевого адаптера vsrf.ru (фикстуры, без живой сети)."""

from __future__ import annotations

import pytest

from adapters.base import FetchRequest, FetchResponse, OutOfAllowlist
from adapters.http import HttpConfig, PoliteFetcher
from adapters.vsrf import VsrfAdapter, parse_card_html, parse_list_html
from tests.helpers import FIXTURES

VSRF_LIST_URL = "https://vsrf.ru/documents/"
VSRF_CARD_URL = "https://vsrf.ru/documents/act-1001/"
VSRF_CARD_2_URL = "https://vsrf.ru/documents/act-1002/"


def _read(name: str) -> str:
    return (FIXTURES / "vsrf" / name).read_text(encoding="utf-8")


def _response(
    url: str,
    name: str,
    *,
    status_code: int = 200,
    content_type: str = "text/html; charset=utf-8",
) -> FetchResponse:
    return FetchResponse(
        url=url,
        status_code=status_code,
        content_type=content_type,
        body=_read(name).encode("utf-8"),
    )


class FakeTransport:
    def __init__(self, responses: dict[str, FetchResponse] | None = None) -> None:
        self.responses = responses or {}
        self.calls: list[tuple[str, float]] = []

    def __call__(self, request: FetchRequest, *, timeout: float) -> FetchResponse:
        self.calls.append((request.url, timeout))
        if request.url not in self.responses:
            raise AssertionError(f"unexpected URL: {request.url}")
        return self.responses[request.url]


def _config(*, enabled: bool = True) -> HttpConfig:
    return HttpConfig(
        enabled=enabled,
        min_delay_seconds=2.0,
        timeout_seconds=5.0,
        max_pages=10,
        max_items=10,
    )


def test_parse_list_fixture_filters_foreign_and_dedupes() -> None:
    urls = parse_list_html(_read("list.html"))
    assert urls == [VSRF_CARD_URL, VSRF_CARD_2_URL]


def test_parse_card_fixture_extracts_requisites() -> None:
    card = parse_card_html(_read("card_1001.html"), url=VSRF_CARD_URL)
    assert card.case_number == "5-КГ25-100"
    assert card.date == "2026-03-12"
    assert "Верховного Суда" in card.court
    assert card.instance == "Кассация"
    assert "ст. 432 ГК" in " ".join(card.articles) or "ст. 309 ГК" in " ".join(card.articles)
    assert "Судебная коллегия" in card.text
    assert card.url == VSRF_CARD_URL


def test_parse_response_returns_practice_candidate() -> None:
    adapter = VsrfAdapter(config=_config(enabled=False))
    doc = adapter.parse(_response(VSRF_CARD_URL, "card_1001.html"))
    assert doc is not None
    assert doc.kind == "practice"
    assert doc.trust == "official"
    assert doc.requisites["case_no"] == "5-КГ25-100"
    assert doc.requisites["date"] == "2026-03-12"
    articles = doc.requisites["articles"]
    assert isinstance(articles, list)
    assert any("432" in str(a) for a in articles)


def test_allowlist_blocks_foreign_host() -> None:
    adapter = VsrfAdapter(config=_config(enabled=True))
    with pytest.raises(OutOfAllowlist):
        adapter.parse(_response("https://example.com/documents/act-1001/", "card_1001.html"))


def test_disabled_adapter_returns_disabled_result() -> None:
    adapter = VsrfAdapter(config=_config(enabled=False))
    result = adapter.fetch_and_parse(VSRF_CARD_URL)
    assert result.status == "disabled"
    assert result.items == ()
    assert result.practice_items == ()


def test_discover_disabled_without_fixture_is_empty() -> None:
    adapter = VsrfAdapter(config=_config(enabled=False))
    assert adapter.discover() == []


def test_robots_blocks_url() -> None:
    robots = FetchResponse(
        url="https://vsrf.ru/robots.txt",
        status_code=200,
        content_type="text/plain",
        body=b"User-agent: *\nDisallow: /documents/\n",
    )
    transport = FakeTransport({robots.url: robots})
    fetcher = PoliteFetcher(
        config=_config(enabled=True),
        allowlist=VsrfAdapter.allowlist,
        transport=transport,
        sleeper=lambda _: None,
    )
    adapter = VsrfAdapter(fetcher=fetcher, config=_config(enabled=True))
    result = adapter.fetch_and_parse(VSRF_CARD_URL)
    assert result.status == "blocked"
    assert "robots.txt" in result.reason
    assert transport.calls == [("https://vsrf.ru/robots.txt", 5.0)]


def test_http_403_returns_blocked() -> None:
    robots = FetchResponse(
        url="https://vsrf.ru/robots.txt",
        status_code=200,
        content_type="text/plain",
        body=b"User-agent: *\nAllow: /\n",
    )
    blocked = FetchResponse(
        url=VSRF_CARD_URL, status_code=403, content_type="text/html", body=b"forbidden"
    )
    transport = FakeTransport({robots.url: robots, blocked.url: blocked})
    fetcher = PoliteFetcher(
        config=_config(enabled=True),
        allowlist=VsrfAdapter.allowlist,
        transport=transport,
        sleeper=lambda _: None,
    )
    adapter = VsrfAdapter(fetcher=fetcher, config=_config(enabled=True))
    result = adapter.fetch_and_parse(VSRF_CARD_URL)
    assert result.status == "blocked"
    assert result.reason == "http_403"
    assert result.blocked == (VSRF_CARD_URL,)


def test_http_429_returns_blocked() -> None:
    robots = FetchResponse(
        url="https://vsrf.ru/robots.txt",
        status_code=200,
        content_type="text/plain",
        body=b"User-agent: *\nAllow: /\n",
    )
    limited = FetchResponse(
        url=VSRF_CARD_URL, status_code=429, content_type="text/html", body=b"rate limited"
    )
    transport = FakeTransport({robots.url: robots, limited.url: limited})
    fetcher = PoliteFetcher(
        config=_config(enabled=True),
        allowlist=VsrfAdapter.allowlist,
        transport=transport,
        sleeper=lambda _: None,
    )
    adapter = VsrfAdapter(fetcher=fetcher, config=_config(enabled=True))
    result = adapter.fetch_and_parse(VSRF_CARD_URL)
    assert result.status == "blocked"
    assert result.reason == "http_429"


def test_captcha_returns_blocked_without_retry() -> None:
    robots = FetchResponse(
        url="https://vsrf.ru/robots.txt",
        status_code=200,
        content_type="text/plain",
        body=b"User-agent: *\nAllow: /\n",
    )
    captcha = FetchResponse(
        url=VSRF_CARD_URL,
        status_code=200,
        content_type="text/html; charset=utf-8",
        body=b"<html><body>captcha</body></html>",
    )
    transport = FakeTransport({robots.url: robots, captcha.url: captcha})
    fetcher = PoliteFetcher(
        config=_config(enabled=True),
        allowlist=VsrfAdapter.allowlist,
        transport=transport,
        sleeper=lambda _: None,
    )
    adapter = VsrfAdapter(fetcher=fetcher, config=_config(enabled=True))
    result = adapter.fetch_and_parse(VSRF_CARD_URL)
    assert result.status == "blocked"
    assert result.reason == "captcha"
    # robots + one page fetch, no retries
    assert len(transport.calls) == 2


def test_cache_prevents_second_network_call() -> None:
    robots = FetchResponse(
        url="https://vsrf.ru/robots.txt",
        status_code=200,
        content_type="text/plain",
        body=b"User-agent: *\nAllow: /\n",
    )
    page = _response(VSRF_CARD_URL, "card_1001.html")
    transport = FakeTransport({robots.url: robots, page.url: page})
    sleeps: list[float] = []
    fetcher = PoliteFetcher(
        config=_config(enabled=True),
        allowlist=VsrfAdapter.allowlist,
        transport=transport,
        sleeper=sleeps.append,
        clock=_Clock([0.0, 0.0, 1.0, 1.0]).__call__,
    )
    request = fetcher.build_request(VSRF_CARD_URL)
    first = fetcher.fetch(request)
    second = fetcher.fetch(request)
    assert first.body == second.body
    # robots + one real page fetch
    assert [url for url, _ in transport.calls].count(VSRF_CARD_URL) == 1


class _Clock:
    def __init__(self, values: list[float]) -> None:
        self._values = values
        self._index = 0

    def __call__(self) -> float:
        value = self._values[min(self._index, len(self._values) - 1)]
        self._index += 1
        return value


def test_rate_limit_waits_for_delay() -> None:
    robots = FetchResponse(
        url="https://vsrf.ru/robots.txt",
        status_code=200,
        content_type="text/plain",
        body=b"User-agent: *\nAllow: /\n",
    )
    page1 = _response(VSRF_CARD_URL, "card_1001.html")
    page2 = _response(VSRF_CARD_2_URL, "card_1002.html")
    transport = FakeTransport({robots.url: robots, page1.url: page1, page2.url: page2})
    sleeps: list[float] = []
    # monotonic clock advances slowly so second page needs waiting
    ticks = iter([100.0, 100.0, 100.1, 100.1, 100.2, 100.2, 100.3])
    fetcher = PoliteFetcher(
        config=_config(enabled=True),
        allowlist=VsrfAdapter.allowlist,
        transport=transport,
        sleeper=sleeps.append,
        clock=lambda: next(ticks),
    )
    fetcher.fetch(fetcher.build_request(VSRF_CARD_URL))
    fetcher.fetch(fetcher.build_request(VSRF_CARD_2_URL))
    assert sleeps  # была пауза
    assert max(sleeps) > 0


def test_official_flag_requires_official_domain_and_requisites() -> None:
    adapter = VsrfAdapter(config=_config(enabled=False))
    card = parse_card_html(_read("card_1001.html"), url=VSRF_CARD_URL)
    item = adapter.to_practice_item(card, doc_ref="docs_00001")
    assert item is not None
    assert item.trust == "official"
    assert item.case_no == "5-КГ25-100"

    bad_card = parse_card_html(_read("card_no_date.html"), url=VSRF_CARD_URL)
    assert adapter.to_practice_item(bad_card, doc_ref="docs_00002") is None


def test_discover_respects_max_pages_limit() -> None:
    index = FIXTURES / "vsrf" / "list.html"
    config = HttpConfig(enabled=False, max_pages=1)
    adapter = VsrfAdapter(config=config, fixture_index=index)
    urls = adapter.discover()
    assert len(urls) == 1


def test_fetch_and_parse_does_not_use_network_when_disabled() -> None:
    # transport would explode if called
    def boom(request: FetchRequest, *, timeout: float) -> FetchResponse:
        raise AssertionError("network must not be used")

    fetcher = PoliteFetcher(
        config=_config(enabled=False),
        allowlist=VsrfAdapter.allowlist,
        transport=boom,
        sleeper=lambda _: None,
    )
    adapter = VsrfAdapter(fetcher=fetcher, config=_config(enabled=False))
    result = adapter.fetch_and_parse(VSRF_CARD_URL)
    assert result.status == "disabled"
