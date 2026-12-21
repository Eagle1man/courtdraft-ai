"""Egress guard: fail-closed проверка, что адрес локальный.

Система LOCAL ONLY, материалы дел — персональные данные. Любой адрес,
кроме локального, отклоняется ДО соединения. Если разобрать адрес не
удалось, это не «наверное локально», а отказ.
"""

from __future__ import annotations

import ipaddress
from urllib.parse import SplitResult, urlsplit

# "0.0.0.0" здесь — маркер локального адреса для проверки, не bind.
_LOCAL_HOST_NAMES = frozenset({"localhost", "::1", "0.0.0.0", "[::1]"})  # noqa: S104
_LOCAL_SUFFIXES = (".localhost", ".local", ".internal", ".lan")
_LOCAL_NETWORKS = (
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("169.254.0.0/16"),
)
# CGNAT 100.64.0.0/10 — не RFC1918 и по умолчанию считается внешним.
# Диапазон не маршрутизируется в публичный интернет и используется
# Tailscale/ZeroTier, поэтому для стенда его можно включить явным флагом
# ALLOW_CGNAT_LOCAL_HOSTS. Молчаливое расширение egress запрещено.
_CGNAT_NETWORK = ipaddress.ip_network("100.64.0.0/10")
_ALLOWED_SCHEMES = frozenset({"http", "https"})


class EgressDenied(RuntimeError):  # noqa: N818 - имя задано контрактом задачи
    """Адрес не является локальным или не может быть безопасно разобран."""


def _normalize_host(host: str) -> str:
    value = host.strip().lower()
    if value.startswith("[") and value.endswith("]"):
        return value[1:-1]
    return value


def is_local_host(host: str, *, allow_cgnat: bool = False) -> bool:
    """Проверяет, что хост относится к локальному/приватному диапазону.

    ``allow_cgnat=True`` дополнительно признаёт локальным CGNAT 100.64.0.0/10
    (Tailscale/ZeroTier). По умолчанию диапазон внешний.
    """
    raw = host.strip().lower()
    if not raw:
        return False

    if raw in _LOCAL_HOST_NAMES:
        return True
    if raw.endswith(_LOCAL_SUFFIXES):
        return True

    normalized = _normalize_host(raw)
    if not normalized:
        return False

    try:
        address = ipaddress.ip_address(normalized)
    except ValueError:
        return False

    if any(address in network for network in _LOCAL_NETWORKS):
        return True
    return allow_cgnat and address in _CGNAT_NETWORK


def _has_userinfo(parts: SplitResult) -> bool:
    return bool(parts.username or parts.password)


def is_local_url(url: str, *, allow_cgnat: bool = False) -> bool:
    """Проверяет, что URL указывает на локальный адрес по разрешённой схеме."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return False

    scheme = parts.scheme.lower()
    if scheme not in _ALLOWED_SCHEMES:
        return False

    if _has_userinfo(parts):
        return False

    hostname = parts.hostname
    if hostname is None:
        return False

    return is_local_host(hostname, allow_cgnat=allow_cgnat)


def assert_local_url(url: str, *, allow_cgnat: bool = False) -> None:
    """Отклоняет URL, если он не локальный. Fail-closed."""
    if not is_local_url(url, allow_cgnat=allow_cgnat):
        raise EgressDenied(f"Внешний или неразобранный URL запрещён: {url!r}")


def assert_local_base_url(base_url: str, *, allow_cgnat: bool = False) -> None:
    """Отклоняет базовый адрес провайдера, если он не локальный. Fail-closed."""
    if not is_local_url(base_url, allow_cgnat=allow_cgnat):
        raise EgressDenied(
            f"Внешний или неразобранный базовый URL запрещён: {base_url!r}"
        )
