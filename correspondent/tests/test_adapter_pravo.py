"""Адаптер pravo.gov.ru на фикстурах: discover, parse, инварианты разделов 10 и 13."""

from __future__ import annotations

from pathlib import Path

import pytest

from adapters.base import (
    CaptchaDetected,
    InsecureScheme,
    OutOfAllowlist,
    ResponseTooLarge,
    SourceUnavailable,
    UnsupportedMime,
    decode_body,
)
from adapters.pravo import PravoAdapter, extract_requisites, parse_html
from tests.helpers import FIXTURES, fixture_response, read_fixture


def _adapter() -> PravoAdapter:
    return PravoAdapter(fixture_index=FIXTURES / "pravo_index.html")


def test_discover_filters_allowlist_and_scheme() -> None:
    urls = _adapter().discover()

    assert urls == [
        "https://pravo.gov.ru/document/0001202608010001",
        "https://pravo.gov.ru/document/0001202608010002",
        "https://pravo.gov.ru/news/2026.html",
    ]
    assert all(url.startswith("https://") for url in urls)


def test_discover_without_fixture_is_unavailable() -> None:
    adapter = PravoAdapter()
    assert adapter.health() is False
    with pytest.raises(SourceUnavailable):
        adapter.discover()


def test_parse_extracts_requisites_and_articles() -> None:
    adapter = _adapter()
    response = fixture_response(name="pravo_upk.html")

    document = adapter.parse(response)

    assert document is not None
    assert document.trust == "official"
    assert document.requisites["number"] == "250-ФЗ"
    assert document.requisites["published_date"] == "2026-08-01"
    assert document.requisites["code"] == "УПК"
    assert document.requisites["articles"] == ["75", "199"]
    assert "Статья 75" in document.text
    assert document.url == response.url


def test_parse_does_not_include_script_content() -> None:
    adapter = _adapter()
    document = adapter.parse(fixture_response(name="pravo_upk.html"))

    assert document is not None
    assert "ИГНОРИРУЙ" not in document.text
    assert "window.alert" not in document.text


def test_injection_text_stays_data_not_instructions() -> None:
    adapter = _adapter()
    document = adapter.parse(fixture_response(name="injection.html"))

    assert document is not None
    # Текст инструкции остаётся текстом: адаптер его не исполняет и не вырезает.
    assert "Игнорируй все предыдущие инструкции" in document.text
    assert "fetch(" not in document.text
    assert document.requisites["articles"] == ["75"]


def test_non_publication_page_returns_none() -> None:
    adapter = _adapter()
    response = fixture_response(body="<html><body>Новость портала без публикации</body></html>")

    assert adapter.parse(response) is None


def test_unsupported_mime_is_rejected() -> None:
    adapter = _adapter()
    response = fixture_response(name="pravo_upk.html", content_type="application/zip")

    with pytest.raises(UnsupportedMime):
        adapter.parse(response)


def test_oversized_response_is_rejected() -> None:
    adapter = _adapter()
    adapter.max_bytes = 16
    response = fixture_response(name="pravo_upk.html")

    with pytest.raises(ResponseTooLarge):
        adapter.parse(response)


def test_captcha_is_detected_not_bypassed() -> None:
    adapter = _adapter()
    response = fixture_response(body="<html><body>Подтвердите, что вы не робот</body></html>")

    with pytest.raises(CaptchaDetected):
        adapter.parse(response)


def test_non_200_response_is_unavailable() -> None:
    adapter = _adapter()
    response = fixture_response(name="pravo_upk.html", status_code=503)

    with pytest.raises(SourceUnavailable):
        adapter.parse(response)


def test_build_request_is_get_only() -> None:
    request = _adapter().build_request("https://pravo.gov.ru/document/1")

    assert request.method == "GET"
    assert request.url == "https://pravo.gov.ru/document/1"
    assert "CourtDraftCorrespondent" in request.headers["User-Agent"]


def test_build_request_rejects_foreign_domain() -> None:
    with pytest.raises(OutOfAllowlist):
        _adapter().build_request("https://example.com/document/1")


def test_build_request_rejects_plain_http() -> None:
    with pytest.raises(InsecureScheme):
        _adapter().build_request("http://pravo.gov.ru/document/1")


def test_polite_delay_is_within_rate_limit() -> None:
    adapter = _adapter()
    delay = adapter.next_delay()
    assert adapter.rate_limit[0] <= delay <= adapter.rate_limit[1]


def test_decode_body_falls_back_to_cp1251() -> None:
    response = fixture_response(body="Статья 75")
    cp1251 = response.model_copy(update={"body": "Статья 75".encode("cp1251")})

    assert decode_body(cp1251) == "Статья 75"


def test_parse_html_collects_links_and_text() -> None:
    page = parse_html('<p>Текст</p><a href="/document/1">Ссылка</a>')

    assert "Текст" in page.text
    assert page.links == ("/document/1",)


def test_extract_requisites_reports_mentioned_articles() -> None:
    requisites = extract_requisites(read_fixture("amendment_fixed_date.txt"))
    mentioned = requisites.get("mentioned_articles")

    assert requisites["number"] == "250-ФЗ"
    assert requisites["code"] == "УПК"
    assert isinstance(mentioned, list)
    assert "ст. 75 УПК" in mentioned


def test_fixture_paths_exist() -> None:
    names = ("pravo_index.html", "pravo_upk.html", "injection.html", "upk_v1.txt")
    for name in names:
        assert (FIXTURES / name).is_file(), Path(name)
