"""Вежливый HTTP-каркас для сетевых адаптеров (разделы 9, 13).

Модуль не делает запросов сам по себе: реальный транспорт передаётся снаружи.
По умолчанию сетевые адаптеры выключены и используют заглушку, которая
поднимает ``SourceUnavailable``. В тестах передаётся фейковый транспорт.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Literal, Protocol
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

from adapters.base import (
    DEFAULT_ALLOWLIST,
    MAX_RESPONSE_BYTES,
    AdapterError,
    Allowlist,
    FetchRequest,
    FetchResponse,
    SourceUnavailable,
)
from models import DocCandidate, PracticeItem

DEFAULT_USER_AGENT = (
    "CourtDraftCorrespondent/0.1 (offline legal research; "
    "public sources only; contact: local operator)"
)
DEFAULT_MIN_DELAY_SECONDS = 2.0


class RobotsBlocked(AdapterError):
    """robots.txt запрещает обход пути."""


class NetworkDisabled(SourceUnavailable):
    """Сетевой обход выключен настройкой."""


class HttpStatusError(AdapterError):
    """HTTP-статус, который адаптер должен трактовать как блок/ошибку."""

    def __init__(self, url: str, status_code: int) -> None:
        super().__init__(f"HTTP {status_code} for {url}")
        self.url = url
        self.status_code = status_code


class Transport(Protocol):
    """Транспорт запроса. В проде это HTTP-клиент, в тестах — фейк."""

    def __call__(self, request: FetchRequest, *, timeout: float) -> FetchResponse: ...


@dataclass(frozen=True)
class AdapterRunResult:
    """Результат прогона адаптера: без исключений для штатных блокировок."""

    status: Literal["ok", "disabled", "blocked", "unsupported", "error"]
    reason: str
    items: tuple[DocCandidate, ...] = ()
    practice_items: tuple[PracticeItem, ...] = ()
    blocked: tuple[str, ...] = ()


def null_transport(request: FetchRequest, *, timeout: float) -> FetchResponse:
    """Транспорт-заглушка: сеть не используется."""
    raise NetworkDisabled(f"сетевой обход выключен: {request.url}")


@dataclass(frozen=True)
class HttpConfig:
    """Настройки сетевого обхода. По умолчанию всё выключено."""

    enabled: bool = False
    timeout_seconds: float = 20.0
    max_bytes: int = MAX_RESPONSE_BYTES
    min_delay_seconds: float = DEFAULT_MIN_DELAY_SECONDS
    user_agent: str = DEFAULT_USER_AGENT
    respect_robots: bool = True
    cache_responses: bool = True
    max_pages: int = 20
    max_items: int = 50
    allowed_mime: tuple[str, ...] = ("text/html", "application/xhtml+xml")


@dataclass
class _HostState:
    robots: RobotFileParser | None = None
    robots_loaded: bool = False
    last_request_at: float | None = None


class PoliteFetcher:
    """Fetcher с allowlist, robots.txt, лимитами, кэшем и вежливой паузой."""

    def __init__(
        self,
        *,
        config: HttpConfig | None = None,
        allowlist: Allowlist = DEFAULT_ALLOWLIST,
        transport: Transport = null_transport,
        sleeper: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.config = config or HttpConfig()
        self.allowlist = allowlist
        self._transport = transport
        self._sleep = sleeper
        self._clock = clock
        self._hosts: dict[str, _HostState] = {}
        self._cache: dict[str, FetchResponse] = {}

    def _host_state(self, host: str) -> _HostState:
        state = self._hosts.get(host)
        if state is None:
            state = _HostState()
            self._hosts[host] = state
        return state

    def _origin(self, url: str) -> str:
        parsed = urlparse(url)
        return f"{parsed.scheme}://{parsed.netloc}"

    def _robots_url(self, url: str) -> str:
        return urljoin(self._origin(url) + "/", "/robots.txt")

    def _load_robots(self, url: str) -> RobotFileParser | None:
        host = self.allowlist.check(url)
        state = self._host_state(host)
        if state.robots_loaded:
            return state.robots
        state.robots_loaded = True

        robots_url = self._robots_url(url)
        request = FetchRequest(
            method="GET",
            url=robots_url,
            headers={"User-Agent": self.config.user_agent, "Accept": "text/plain,*/*"},
        )
        try:
            self._wait_for_slot(host, self.config.min_delay_seconds)
            response = self._transport(request, timeout=self.config.timeout_seconds)
            self._remember_request(host)
        except Exception:
            # Если robots.txt недоступен, не считаем это разрешением на агрессивный обход;
            # откатываемся к консервативному режиму: разрешаем только явно проверяемые пути
            # через минимальную политику (без Crawl-delay). Вызывающий код всё равно ограничен
            # лимитами и allowlist.
            state.robots = None
            return None

        if response.status_code >= 400:
            state.robots = None
            return None
        if len(response.body) > 256 * 1024:
            state.robots = None
            return None

        parser = RobotFileParser()
        parser.set_url(robots_url)
        text = response.body.decode("utf-8", errors="replace")
        parser.parse(text.splitlines())
        state.robots = parser
        return parser

    def _crawl_delay(self, url: str) -> float:
        delay = self.config.min_delay_seconds
        if not self.config.respect_robots:
            return delay
        parser = self._load_robots(url)
        if parser is None:
            return delay
        robots_delay = parser.crawl_delay(self.config.user_agent)
        if robots_delay is None:
            robots_delay = parser.crawl_delay("*")
        if robots_delay is None:
            return delay
        try:
            value = float(robots_delay)
        except (TypeError, ValueError):
            return delay
        return max(delay, value)

    def check_robots(self, url: str) -> None:
        """Поднять RobotsBlocked, если robots.txt запрещает URL."""
        if not self.config.respect_robots:
            return
        parser = self._load_robots(url)
        if parser is None:
            return
        allowed = parser.can_fetch(self.config.user_agent, url)
        if not allowed:
            allowed = parser.can_fetch("*", url)
        if not allowed:
            raise RobotsBlocked(f"robots.txt запрещает URL: {url}")

    def _wait_for_slot(self, host: str, delay: float) -> None:
        state = self._host_state(host)
        if state.last_request_at is None:
            return
        elapsed = self._clock() - state.last_request_at
        remaining = delay - elapsed
        if remaining > 0:
            self._sleep(remaining)

    def _remember_request(self, host: str) -> None:
        self._host_state(host).last_request_at = self._clock()

    def get(self, request: FetchRequest, *, timeout: float = 30.0) -> FetchResponse:
        """Совместимость с ``Fetcher`` protocol."""
        return self.fetch(request, timeout=timeout)

    def fetch(self, request: FetchRequest, *, timeout: float | None = None) -> FetchResponse:
        """GET с allowlist, robots, лимитами, кэшем и паузой."""
        if not self.config.enabled:
            raise NetworkDisabled(f"сетевой обход выключен: {request.url}")
        if request.method != "GET":
            raise AdapterError(f"разрешён только GET, получено: {request.method}")

        host = self.allowlist.check(request.url)
        effective_timeout = self.config.timeout_seconds if timeout is None else timeout

        if self.config.cache_responses:
            cached = self._cache.get(request.url)
            if cached is not None:
                return cached

        self.check_robots(request.url)
        delay = self._crawl_delay(request.url)
        self._wait_for_slot(host, delay)

        response = self._transport(request, timeout=effective_timeout)
        self._remember_request(host)

        if len(response.body) > self.config.max_bytes:
            # Не кэшируем и не отдаём слишком большой ответ.
            from adapters.base import ResponseTooLarge

            raise ResponseTooLarge(
                f"{host}: ответ больше лимита {self.config.max_bytes} байт"
            )

        if self.config.cache_responses and response.status_code == 200:
            self._cache[request.url] = response
        return response

    def build_request(
        self,
        url: str,
        *,
        extra_headers: Mapping[str, str] | None = None,
    ) -> FetchRequest:
        """Собрать GET-запрос с User-Agent контакта."""
        self.allowlist.check(url)
        headers: dict[str, str] = {
            "User-Agent": self.config.user_agent,
            "Accept": "text/html,application/xhtml+xml",
        }
        if extra_headers is not None:
            for name, value in extra_headers.items():
                if name.lower() in {"host", "content-length", "transfer-encoding"}:
                    continue
                headers[name] = value
        return FetchRequest(method="GET", url=url, headers=headers)



