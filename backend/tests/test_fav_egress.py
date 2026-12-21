"""Тесты egress guard: fail-closed проверка локальности адресов."""

from __future__ import annotations

import pytest

from app.fav.egress import (
    EgressDenied,
    assert_local_base_url,
    assert_local_url,
    is_local_host,
    is_local_url,
)


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:11434",
        "http://127.0.0.1:8000",
        "http://192.168.1.5:8080",
        "http://10.0.0.7",
        "http://172.16.0.3",
    ],
)
def test_local_urls_allowed(url: str) -> None:
    assert is_local_url(url) is True
    assert_local_url(url)


def test_172_32_outside_private_range() -> None:
    assert is_local_url("http://172.32.0.3") is False
    with pytest.raises(EgressDenied):
        assert_local_url("http://172.32.0.3")


def test_external_api_denied() -> None:
    assert is_local_url("https://api.openai.com") is False
    with pytest.raises(EgressDenied):
        assert_local_url("https://api.openai.com")


def test_userinfo_masking_denied() -> None:
    url = "https://user:pass@localhost"
    assert is_local_url(url) is False
    with pytest.raises(EgressDenied):
        assert_local_url(url)


def test_non_http_scheme_denied() -> None:
    assert is_local_url("ftp://localhost") is False
    with pytest.raises(EgressDenied):
        assert_local_url("ftp://localhost")


@pytest.mark.parametrize("value", ["", "not a url", "http:///missing-host", "::::"])
def test_empty_or_garbage_denied(value: str) -> None:
    assert is_local_url(value) is False
    with pytest.raises(EgressDenied, match="запрещён"):
        assert_local_url(value)


@pytest.mark.parametrize("host", ["::1", "[::1]"])
def test_ipv6_loopback_local(host: str) -> None:
    assert is_local_host(host) is True


def test_ipv6_loopback_url_local() -> None:
    assert is_local_url("http://[::1]") is True
    assert is_local_url("http://[::1]:11434") is True


def test_assert_local_base_url_accepts_local() -> None:
    assert_local_base_url("http://localhost:11434")


def test_assert_local_base_url_rejects_external() -> None:
    with pytest.raises(EgressDenied, match="базовый URL"):
        assert_local_base_url("https://api.openai.com")


def test_is_local_host_rejects_empty_and_unknown() -> None:
    assert is_local_host("") is False
    assert is_local_host("example.com") is False


def test_cgnat_denied_by_default() -> None:
    url = "http://100.106.122.50:11434"
    assert is_local_host("100.106.122.50") is False
    assert is_local_url(url) is False
    with pytest.raises(EgressDenied):
        assert_local_url(url)
    with pytest.raises(EgressDenied, match="базовый URL"):
        assert_local_base_url(url)


def test_cgnat_allowed_with_flag() -> None:
    url = "http://100.106.122.50:11434"
    assert is_local_host("100.106.122.50", allow_cgnat=True) is True
    assert is_local_url(url, allow_cgnat=True) is True
    assert_local_url(url, allow_cgnat=True)
    assert_local_base_url(url, allow_cgnat=True)


@pytest.mark.parametrize(
    "host",
    ["100.64.0.1", "100.127.255.254", "100.100.100.100", "100.106.122.50"],
)
def test_cgnat_range_boundaries_allowed_with_flag(host: str) -> None:
    assert is_local_host(host, allow_cgnat=True) is True


@pytest.mark.parametrize(
    "host",
    ["100.63.255.255", "100.128.0.1", "99.99.99.99", "101.0.0.1"],
)
def test_outside_cgnat_range_denied_even_with_flag(host: str) -> None:
    assert is_local_host(host) is False
    assert is_local_host(host, allow_cgnat=True) is False


@pytest.mark.parametrize("allow_cgnat", [False, True])
def test_public_address_denied_with_any_flag(allow_cgnat: bool) -> None:
    assert is_local_url("http://8.8.8.8", allow_cgnat=allow_cgnat) is False
    with pytest.raises(EgressDenied):
        assert_local_url("http://8.8.8.8", allow_cgnat=allow_cgnat)
