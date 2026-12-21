"""Адаптеры источников контура Б: контракт и реализации."""

from __future__ import annotations

from typing import Any

from adapters.base import (
    ALLOWED_MIME,
    DEFAULT_ALLOWLIST,
    AdapterError,
    Allowlist,
    BaseAdapter,
    CaptchaDetected,
    Fetcher,
    FetchRequest,
    FetchResponse,
    InsecureScheme,
    OutOfAllowlist,
    ResponseTooLarge,
    SourceUnavailable,
    UnsupportedMime,
    decode_body,
    detect_captcha,
)
from adapters.bsr import BsrAdapter, BsrPolicyError
from adapters.http import (
    AdapterRunResult,
    HttpConfig,
    NetworkDisabled,
    PoliteFetcher,
    RobotsBlocked,
    Transport,
    null_transport,
)
from adapters.pravo import PravoAdapter, extract_requisites, parse_html
from adapters.sudact import (
    SudactAdapter,
    SudactPolicyError,
    dedupe_urls,
    doc_url_parts,
    parse_articles,
    parse_court,
    parse_page,
)
from adapters.sudact_judge import SudactJudgeAdapter
from adapters.vsrf import VsrfAdapter, VsrfPolicyError

__all__ = [
    "ALLOWED_MIME",
    "DEFAULT_ALLOWLIST",
    "AdapterError",
    "AdapterRunResult",
    "Allowlist",
    "BaseAdapter",
    "BsrAdapter",
    "BsrPolicyError",
    "CaptchaDetected",
    "FetchRequest",
    "FetchResponse",
    "Fetcher",
    "HttpConfig",
    "InsecureScheme",
    "NetworkDisabled",
    "OutOfAllowlist",
    "PoliteFetcher",
    "PravoAdapter",
    "ResponseTooLarge",
    "RobotsBlocked",
    "SourceUnavailable",
    "SudactAdapter",
    "SudactJudgeAdapter",
    "SudactPolicyError",
    "Transport",
    "UnsupportedMime",
    "VsrfAdapter",
    "VsrfPolicyError",
    "build_adapters",
    "decode_body",
    "dedupe_urls",
    "detect_captcha",
    "doc_url_parts",
    "extract_requisites",
    "null_transport",
    "parse_articles",
    "parse_court",
    "parse_html",
    "parse_page",
]


def _setting(settings: Any, name: str, default: Any = None) -> Any:
    if settings is None:
        return default
    if isinstance(settings, dict):
        return settings.get(name, default)
    return getattr(settings, name, default)


def _as_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"1", "true", "yes", "on"}:
            return True
        if normalized in {"0", "false", "no", "off", ""}:
            return False
    return default


def build_adapters(settings: Any = None) -> list[BaseAdapter]:
    """Построить сетевые адаптеры практики.

    По умолчанию сетевые адаптеры выключены (network_enabled=False). При
    выключенных адаптерах вызовы возвращают disabled/пустой результат, не ошибку.
    """
    network_enabled = _as_bool(_setting(settings, "network_enabled", False), False)
    timeout_seconds = float(_setting(settings, "network_timeout_seconds", 20.0) or 20.0)
    max_bytes = int(_setting(settings, "network_max_bytes", 50 * 1024 * 1024) or 50 * 1024 * 1024)
    min_delay = float(_setting(settings, "network_min_delay_seconds", 2.0) or 2.0)
    max_pages = int(_setting(settings, "network_max_pages", 20) or 20)
    max_items = int(_setting(settings, "network_max_items", 50) or 50)
    default_ua = (
        "CourtDraftCorrespondent/0.1 (offline legal research; "
        "public sources only; contact: local operator)"
    )
    user_agent = str(_setting(settings, "network_user_agent", default_ua))
    respect_robots = _as_bool(_setting(settings, "network_respect_robots", True), True)
    bsr_hosts_raw = _setting(settings, "bsr_hosts", None)
    bsr_hosts: frozenset[str] | None = None
    if isinstance(bsr_hosts_raw, (list, tuple, set, frozenset)):
        bsr_hosts = frozenset(
            str(item).strip().lower() for item in bsr_hosts_raw if str(item).strip()
        )

    config = HttpConfig(
        enabled=network_enabled,
        timeout_seconds=timeout_seconds,
        max_bytes=max_bytes,
        min_delay_seconds=max(min_delay, 2.0),
        user_agent=user_agent,
        respect_robots=respect_robots,
        cache_responses=True,
        max_pages=max_pages,
        max_items=max_items,
    )
    fetcher = PoliteFetcher(config=config, transport=null_transport)
    return [
        VsrfAdapter(fetcher=fetcher, config=config),
        BsrAdapter(fetcher=fetcher, config=config, allowed_hosts=bsr_hosts),
    ]
