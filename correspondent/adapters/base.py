"""Контракт адаптера источника (раздел 10 спецификации).

Инварианты, которые проверяются тестами:

1. Адаптер не пишет в сеть ничего, кроме GET: запрос строится только
   ``build_request`` с фиксированным методом.
2. Адаптер не интерпретирует содержимое страницы как инструкции: текст —
   данные, никаких исполняемых конструкций (анти-инъекция, раздел 13).
3. Ошибка сети/разбора поднимается вызывающему коду исключением, а не
   «частично заполненным» объектом.
4. Домены — только из allowlist, только HTTPS, только разрешённые MIME и
   размер до 50 МБ.

Сам обход в MVP не реализован: адаптеры работают на фикстурах. Сетевой клиент
подключается снаружи через ``Fetcher`` — это оставляет контур Б без исходящих
соединений, пока обход не разрешён явно.
"""

from __future__ import annotations

import abc
import random
from collections.abc import Mapping
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, field_validator

from models import DocCandidate

MAX_RESPONSE_BYTES = 50 * 1024 * 1024
ALLOWED_MIME: tuple[str, ...] = ("text/html", "application/pdf")

# Источники из раздела 9. Список меняется только вручную (раздел 13).
DEFAULT_DOMAINS: frozenset[str] = frozenset(
    {
        "pravo.gov.ru",
        "vsrf.ru",
        "bsr.sudrf.ru",
        "sudact.ru",
        "kad.arbitr.ru",
        "судебныерешения.рф",
    }
)

# Признаки капчи. Капча не обходится: источник уходит в cooldown (раздел 9).
CAPTCHA_MARKERS: tuple[str, ...] = (
    "captcha",
    "recaptcha",
    "hcaptcha",
    "подтвердите, что вы не робот",
    "введите символы с картинки",
    "проверка на робота",
)


class AdapterError(RuntimeError):
    """Ошибка адаптера. Всегда поднимается наверх, не гасится внутри."""


class OutOfAllowlist(AdapterError):
    """Домен вне allowlist."""


class InsecureScheme(AdapterError):
    """Не HTTPS."""


class UnsupportedMime(AdapterError):
    """MIME вне разрешённого списка."""


class ResponseTooLarge(AdapterError):
    """Ответ больше лимита 50 МБ."""


class SourceUnavailable(AdapterError):
    """Источник недоступен либо отдал не-200."""


class CaptchaDetected(AdapterError):
    """Источник требует капчу. Обход запрещён, нужен cooldown и ручной добор."""

    def __init__(self, domain: str) -> None:
        super().__init__(f"источник {domain} требует капчу — обход не выполняется")
        self.domain = domain


class Allowlist(BaseModel):
    """Список разрешённых доменов. Проверка по домену и поддоменам."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    domains: frozenset[str]

    @field_validator("domains")
    @classmethod
    def _normalize(cls, value: frozenset[str]) -> frozenset[str]:
        normalized = frozenset(domain.strip().lower() for domain in value if domain.strip())
        if not normalized:
            raise ValueError("allowlist не может быть пустым")
        return normalized

    def check(self, url: str) -> str:
        """Вернуть хост либо поднять ошибку. HTTPS обязателен."""
        if not url.startswith("https://"):
            raise InsecureScheme(f"допустим только HTTPS: {url!r}")
        host = (url.split("://", 1)[1].split("/", 1)[0].split("@")[-1].split(":")[0]).lower()
        if not host:
            raise OutOfAllowlist(f"не удалось определить домен: {url!r}")
        for domain in self.domains:
            if host == domain or host.endswith("." + domain):
                return host
        raise OutOfAllowlist(f"домен {host} отсутствует в allowlist")


DEFAULT_ALLOWLIST = Allowlist(domains=DEFAULT_DOMAINS)


class FetchRequest(BaseModel):
    """Запрос к источнику. Метод зафиксирован: только GET."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    method: Literal["GET"] = "GET"
    url: str
    headers: Mapping[str, str] = Field(default_factory=dict)

    @field_validator("url")
    @classmethod
    def _check_url(cls, value: str) -> str:
        if not value.startswith("https://"):
            raise ValueError("допустимы только HTTPS-адреса")
        return value


class FetchResponse(BaseModel):
    """Ответ источника. Тело — байты: кодировку определяет адаптер."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    url: str
    status_code: int
    content_type: str
    body: bytes
    etag: str | None = None
    last_modified: str | None = None

    @field_validator("url")
    @classmethod
    def _check_url(cls, value: str) -> str:
        if not value.startswith("https://"):
            raise ValueError("допустимы только HTTPS-адреса")
        return value


class Fetcher(Protocol):
    """Сетевой клиент снаружи. В MVP не реализован — адаптеры работают на фикстурах."""

    def get(self, request: FetchRequest, *, timeout: float = 30.0) -> FetchResponse: ...


def decode_body(response: FetchResponse) -> str:
    """Декодировать тело: UTF-8, затем windows-1251 (типично для судов), затем замена."""
    for encoding in ("utf-8", "cp1251"):
        try:
            return response.body.decode(encoding)
        except UnicodeDecodeError:
            continue
    return response.body.decode("utf-8", errors="replace")


def detect_captcha(text: str) -> bool:
    """Есть ли на странице признаки капчи."""
    lowered = text.lower()
    return any(marker in lowered for marker in CAPTCHA_MARKERS)


class BaseAdapter(abc.ABC):
    """Базовый адаптер источника."""

    domain: str = ""
    rate_limit: tuple[int, int] = (3, 7)
    requires_js: bool = False
    trust: Literal["official", "aggregator"] = "official"
    allowlist: Allowlist = DEFAULT_ALLOWLIST
    allowed_mime: tuple[str, ...] = ALLOWED_MIME
    max_bytes: int = MAX_RESPONSE_BYTES
    user_agent: str = (
        "CourtDraftCorrespondent/0.1 (offline legal research; "
        "public sources only; contact: local operator)"
    )

    @abc.abstractmethod
    def discover(self) -> list[str]:
        """URL-адреса для обхода: индексные страницы или лента публикаций."""

    @abc.abstractmethod
    def parse(self, response: FetchResponse) -> DocCandidate | None:
        """Сырой ответ → кандидат документа. ``None`` = не наш формат."""

    @abc.abstractmethod
    def health(self) -> bool:
        """Доступность источника. ``False`` → источник пропускается в прогоне."""

    def build_request(
        self,
        url: str,
        *,
        extra_headers: Mapping[str, str] | None = None,
    ) -> FetchRequest:
        """Собрать GET-запрос. Другого метода адаптер построить не может."""
        self.allowlist.check(url)
        headers: dict[str, str] = {
            "User-Agent": self.user_agent,
            "Accept": "text/html,application/pdf",
        }
        if extra_headers is not None:
            for name, value in extra_headers.items():
                if name.lower() in {"host", "content-length", "transfer-encoding"}:
                    continue
                headers[name] = value
        return FetchRequest(method="GET", url=url, headers=headers)

    def next_delay(self, rng: random.Random | None = None) -> float:
        """Вежливая пауза между запросами (раздел 13)."""
        generator = rng or random.Random()
        return generator.uniform(*self.rate_limit)

    def guard_response(self, response: FetchResponse) -> None:
        """Проверить ответ до разбора. Любое нарушение — исключение наверх."""
        if response.status_code != 200:
            raise SourceUnavailable(f"{self.domain}: HTTP {response.status_code}")
        mime = response.content_type.split(";", 1)[0].strip().lower()
        if mime not in self.allowed_mime:
            raise UnsupportedMime(f"{self.domain}: недопустимый MIME {mime!r}")
        if len(response.body) > self.max_bytes:
            raise ResponseTooLarge(f"{self.domain}: ответ больше {self.max_bytes} байт")
        if detect_captcha(decode_body(response)):
            raise CaptchaDetected(self.domain)
