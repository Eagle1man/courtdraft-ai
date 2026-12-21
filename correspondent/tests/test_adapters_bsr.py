"""Тесты сетевого адаптера БСР (фикстуры, без живой сети)."""

from __future__ import annotations

from adapters.base import FetchRequest, FetchResponse, OutOfAllowlist
from adapters.bsr import BsrAdapter, make_bsr_allowlist, parse_card_html, parse_list_html
from adapters.http import HttpConfig, PoliteFetcher
from tests.helpers import FIXTURES

BSR_LIST_URL = "https://bsr.sudrf.ru/"
BSR_CARD_URL = "https://bsr.sudrf.ru/modules.php?name=sud_delo&srv_num=1&name_op=doc&number=2001"
BSR_CARD_2_URL = "https://bsr.sudrf.ru/modules.php?name=sud_delo&srv_num=1&name_op=doc&number=2002"
VSRF_CARD_URL = "https://vsrf.ru/documents/act-1001/"


def _read(name: str) -> str:
    return (FIXTURES / "bsr" / name).read_text(encoding="utf-8")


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


def test_parse_list_fixture_filters_foreign_hosts() -> None:
    urls = parse_list_html(_read("list.html"))
    assert urls == [BSR_CARD_URL, BSR_CARD_2_URL]


def test_parse_card_fixture_extracts_requisites() -> None:
    card = parse_card_html(_read("card_2001.html"), url=BSR_CARD_URL)
    assert card.case_number == "2-200/2025"
    assert card.date == "2025-01-10"
    assert "суд" in card.court.lower()
    assert card.instance == "Первая инстанция"
    assert "ст. 158 УК" in " ".join(card.articles)
    assert "материалы дела" in card.text.lower()


def test_parse_response_returns_practice_candidate() -> None:
    adapter = BsrAdapter(config=_config(enabled=False))
    doc = adapter.parse(_response(BSR_CARD_URL, "card_2001.html"))
    assert doc is not None
    assert doc.kind == "practice"
    assert doc.trust == "official"
    assert doc.requisites["case_no"] == "2-200/2025"
    assert doc.requisites["date"] == "2025-01-10"


def test_allowlist_blocks_foreign_host() -> None:
    adapter = BsrAdapter(config=_config(enabled=True))
    try:
        adapter.parse(
            _response(
                "https://example.com/modules.php?name=sud_delo&number=2001",
                "card_2001.html",
            )
        )
    except OutOfAllowlist:
        pass
    else:
        raise AssertionError("expected OutOfAllowlist")


def test_disabled_adapter_returns_disabled_result() -> None:
    adapter = BsrAdapter(config=_config(enabled=False))
    result = adapter.fetch_and_parse(BSR_CARD_URL)
    assert result.status == "disabled"
    assert result.items == ()


def test_discover_disabled_without_fixture_is_empty() -> None:
    adapter = BsrAdapter(config=_config(enabled=False))
    assert adapter.discover() == []


def test_robots_blocks_url() -> None:
    robots = FetchResponse(
        url="https://bsr.sudrf.ru/robots.txt",
        status_code=200,
        content_type="text/plain",
        body=b"User-agent: *\nDisallow: /modules.php\n",
    )
    transport = FakeTransport({robots.url: robots})
    fetcher = PoliteFetcher(
        config=_config(enabled=True),
        allowlist=make_bsr_allowlist(),
        transport=transport,
        sleeper=lambda _: None,
    )
    adapter = BsrAdapter(fetcher=fetcher, config=_config(enabled=True))
    result = adapter.fetch_and_parse(BSR_CARD_URL)
    assert result.status == "blocked"
    assert "robots.txt" in result.reason


def test_http_403_returns_blocked() -> None:
    robots = FetchResponse(
        url="https://bsr.sudrf.ru/robots.txt",
        status_code=200,
        content_type="text/plain",
        body=b"User-agent: *\nAllow: /\n",
    )
    blocked = FetchResponse(
        url=BSR_CARD_URL, status_code=403, content_type="text/html", body=b"forbidden"
    )
    transport = FakeTransport({robots.url: robots, blocked.url: blocked})
    fetcher = PoliteFetcher(
        config=_config(enabled=True),
        allowlist=make_bsr_allowlist(),
        transport=transport,
        sleeper=lambda _: None,
    )
    adapter = BsrAdapter(fetcher=fetcher, config=_config(enabled=True))
    result = adapter.fetch_and_parse(BSR_CARD_URL)
    assert result.status == "blocked"
    assert result.reason == "http_403"


def test_http_429_returns_blocked() -> None:
    robots = FetchResponse(
        url="https://bsr.sudrf.ru/robots.txt",
        status_code=200,
        content_type="text/plain",
        body=b"User-agent: *\nAllow: /\n",
    )
    limited = FetchResponse(
        url=BSR_CARD_URL, status_code=429, content_type="text/html", body=b"rate limited"
    )
    transport = FakeTransport({robots.url: robots, limited.url: limited})
    fetcher = PoliteFetcher(
        config=_config(enabled=True),
        allowlist=make_bsr_allowlist(),
        transport=transport,
        sleeper=lambda _: None,
    )
    adapter = BsrAdapter(fetcher=fetcher, config=_config(enabled=True))
    result = adapter.fetch_and_parse(BSR_CARD_URL)
    assert result.status == "blocked"
    assert result.reason == "http_429"


def test_search_returns_unsupported_for_post_interface() -> None:
    adapter = BsrAdapter(config=_config(enabled=True))
    result = adapter.search("статья 158 УК РФ")
    assert result.status == "unsupported"
    assert result.reason == "unsupported:post_required"


def test_cache_prevents_second_network_call() -> None:
    robots = FetchResponse(
        url="https://bsr.sudrf.ru/robots.txt",
        status_code=200,
        content_type="text/plain",
        body=b"User-agent: *\nAllow: /\n",
    )
    page = _response(BSR_CARD_URL, "card_2001.html")
    transport = FakeTransport({robots.url: robots, page.url: page})
    ticks = iter([100.0, 100.0, 100.1, 100.1, 100.2])
    fetcher = PoliteFetcher(
        config=_config(enabled=True),
        allowlist=make_bsr_allowlist(),
        transport=transport,
        sleeper=lambda _: None,
        clock=lambda: next(ticks),
    )
    request = fetcher.build_request(BSR_CARD_URL)
    fetcher.fetch(request)
    fetcher.fetch(request)
    assert [url for url, _ in transport.calls].count(BSR_CARD_URL) == 1


def test_official_flag_requires_official_domain_and_requisites() -> None:
    adapter = BsrAdapter(config=_config(enabled=False))
    card = parse_card_html(_read("card_2001.html"), url=BSR_CARD_URL)
    item = adapter.to_practice_item(card, doc_ref="docs_00001")
    assert item is not None
    assert item.trust == "official"
    assert item.case_no == "2-200/2025"


def test_configured_allowlist_rejects_other_bsr_host() -> None:
    allowlist = make_bsr_allowlist(frozenset({"bsr.sudrf.ru"}))
    urls = parse_list_html(
        '<a href="https://other.sudrf.ru/modules.php?name=sud_delo&name_op=doc&number=1">x</a>',
        allowlist=allowlist,
    )
    assert urls == []


def test_build_adapters_disabled_by_default() -> None:
    from adapters import BsrAdapter as BsrAdapterType
    from adapters import VsrfAdapter as VsrfAdapterType
    from adapters import build_adapters

    adapters = build_adapters()
    assert len(adapters) == 2
    assert isinstance(adapters[0], VsrfAdapterType)
    assert isinstance(adapters[1], BsrAdapterType)
    assert adapters[0].discover() == []
    assert adapters[1].discover() == []
    assert adapters[0].fetch_and_parse(VSRF_CARD_URL).status == "disabled"
    assert adapters[1].fetch_and_parse(BSR_CARD_URL).status == "disabled"
