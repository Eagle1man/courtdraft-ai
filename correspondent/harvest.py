"""Сбор публичной практики адаптерами контура Б в knowledge-пакет exchange.

Модуль связывает существующие адаптеры с CLI: без включённой сети адаптеры
возвращают disabled и пакет не создаётся. С живой сетью (явный флаг CLI) обход
идёт только через PoliteFetcher с allowlist/robots/rate-limit.

В пакет попадают только записи с полными реквизитами. Тексты документов и ПДн
в отчёт не пишутся.
"""

from __future__ import annotations

import json
import os
import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from adapters import AdapterRunResult, build_adapters
from adapters.http import HttpConfig, Transport
from bundle import BUNDLE_MAX_BYTES, build_bundle, practice_text_from_document
from exchange import canonical_json
from models import DocCandidate, PracticeText

ENV_NETWORK_PREFIX = "CORRESPONDENT_NETWORK_"


class HarvestError(RuntimeError):
    """Ошибка запуска harvest, которую нужно показать оператору."""


class _AdapterLike(Protocol):
    def discover(self) -> list[str]: ...

    def fetch_and_parse(self, url: str) -> AdapterRunResult: ...


@dataclass(frozen=True)
class HarvestConfig:
    exchange: Path
    adapters: list[_AdapterLike] | None = None
    limit: int = 20
    report_dir: Path | None = None
    now: datetime | None = None


@dataclass
class HarvestItem:
    adapter: str
    url: str
    status: str
    reason: str
    case_ref: str | None = None

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "adapter": self.adapter,
            "url": self.url,
            "status": self.status,
            "reason": self.reason,
        }
        if self.case_ref is not None:
            payload["case_ref"] = self.case_ref
        return payload


@dataclass
class HarvestReport:
    generated_at: datetime
    exchange: str
    limit: int
    adapters: list[str]
    items: list[HarvestItem] = field(default_factory=list)
    package_path: str | None = None

    def _count(self, status: str) -> int:
        return sum(1 for item in self.items if item.status == status)

    def summary(self) -> dict[str, Any]:
        counts = {
            "discovered": sum(1 for item in self.items if item.status == "discovered"),
            "fetched": sum(1 for item in self.items if item.status == "parsed"),
            "saved": sum(1 for item in self.items if item.status == "saved"),
            "duplicates": sum(1 for item in self.items if item.status == "duplicate"),
            "skipped_incomplete": sum(
                1 for item in self.items if item.status == "skipped:incomplete"
            ),
            "blocked": sum(1 for item in self.items if item.status == "blocked"),
            "disabled": sum(1 for item in self.items if item.status == "disabled"),
            "unsupported": sum(1 for item in self.items if item.status == "unsupported"),
            "errors": sum(1 for item in self.items if item.status == "error"),
        }
        payload: dict[str, Any] = {
            "generated_at": self.generated_at.isoformat(),
            "exchange": self.exchange,
            "limit": self.limit,
            "adapters": list(self.adapters),
            "counts": counts,
            "items": [item.as_dict() for item in self.items],
        }
        if self.package_path is not None:
            payload["package_path"] = self.package_path
        return payload


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _write_text_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp-{secrets.token_hex(4)}")
    try:
        temporary.write_text(text, encoding="utf-8", newline="\n")
        temporary.replace(path)
    finally:
        if temporary.exists():
            temporary.unlink()


def _safe_case_ref(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = " ".join(value.split()).strip()
    return cleaned or None


def _normalize_instance(value: str) -> str:
    return " ".join(value.casefold().split())


def _dedupe_key(case_ref: str, decision_date: str, instance: str) -> str:
    return "|".join([case_ref.casefold().strip(), decision_date, _normalize_instance(instance)])


def _is_complete_candidate(candidate: DocCandidate) -> tuple[bool, str]:
    req = candidate.requisites
    case_ref = _safe_case_ref(req.get("case_no") or req.get("case_ref"))
    court = _safe_case_ref(req.get("court"))
    decision_date = _safe_case_ref(req.get("date") or req.get("decision_date"))
    instance = _safe_case_ref(req.get("instance"))
    region = _safe_case_ref(req.get("region"))
    articles = req.get("articles")
    if not case_ref:
        return False, "missing:case_ref"
    if not court:
        return False, "missing:court"
    if not decision_date:
        return False, "missing:decision_date"
    if not instance:
        return False, "missing:instance"
    if not region:
        return False, "missing:region"
    if not isinstance(articles, (list, tuple)) or not [a for a in articles if str(a).strip()]:
        return False, "missing:articles"
    return True, "ok"


def _candidate_case_ref(candidate: DocCandidate) -> str | None:
    req = candidate.requisites
    return _safe_case_ref(req.get("case_no") or req.get("case_ref"))


def _candidate_decision_date(candidate: DocCandidate) -> str | None:
    req = candidate.requisites
    return _safe_case_ref(req.get("date") or req.get("decision_date"))


def _candidate_instance(candidate: DocCandidate) -> str | None:
    req = candidate.requisites
    return _safe_case_ref(req.get("instance"))


def _package_name(moment: datetime) -> str:
    stamp = moment.astimezone(UTC).strftime("%Y%m%d-%H%M%S")
    return f"harvest-{stamp}.knowledge.json"


def _report_name(moment: datetime) -> str:
    stamp = moment.astimezone(UTC).strftime("%Y%m%d-%H%M%S")
    return f"harvest-{stamp}.report.json"


def _ensure_exchange_layout(exchange: Path) -> None:
    (exchange / "results").mkdir(parents=True, exist_ok=True)


def _select_candidate(result: AdapterRunResult) -> DocCandidate | None:
    for item in result.items:
        if isinstance(item, DocCandidate):
            return item
    return None


def _adapter_name(adapter: object) -> str:
    name = getattr(adapter, "domain", None)
    if isinstance(name, str) and name:
        return name
    return type(adapter).__name__


def _as_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off", ""}:
        return False
    return default


def _as_float(value: str | None, default: float) -> float:
    if value is None or not value.strip():
        return default
    try:
        return float(value)
    except ValueError:
        return default


def _as_int(value: str | None, default: int) -> int:
    if value is None or not value.strip():
        return default
    try:
        return int(value)
    except ValueError:
        return default


def _network_settings_from_env() -> dict[str, object]:
    """Настройки сети только из CORRESPONDENT_NETWORK_* env."""
    # enabled управляется явным флагом CLI; здесь читаем параметры транспорта.
    settings: dict[str, object] = {
        "network_enabled": True,
        "network_timeout_seconds": _as_float(
            os.environ.get(f"{ENV_NETWORK_PREFIX}TIMEOUT_SECONDS"), 20.0
        ),
        "network_max_bytes": _as_int(
            os.environ.get(f"{ENV_NETWORK_PREFIX}MAX_BYTES"), 50 * 1024 * 1024
        ),
        "network_min_delay_seconds": _as_float(
            os.environ.get(f"{ENV_NETWORK_PREFIX}MIN_DELAY_SECONDS"), 2.0
        ),
        "network_max_pages": _as_int(os.environ.get(f"{ENV_NETWORK_PREFIX}MAX_PAGES"), 20),
        "network_max_items": _as_int(os.environ.get(f"{ENV_NETWORK_PREFIX}MAX_ITEMS"), 50),
        "network_respect_robots": _as_bool(
            os.environ.get(f"{ENV_NETWORK_PREFIX}RESPECT_ROBOTS"), True
        ),
    }
    user_agent = os.environ.get(f"{ENV_NETWORK_PREFIX}USER_AGENT")
    if user_agent and user_agent.strip():
        settings["network_user_agent"] = user_agent.strip()
    bsr_hosts = os.environ.get(f"{ENV_NETWORK_PREFIX}BSR_HOSTS")
    if bsr_hosts and bsr_hosts.strip():
        hosts = [part.strip().lower() for part in bsr_hosts.split(",") if part.strip()]
        if hosts:
            settings["bsr_hosts"] = hosts
    return settings


def _requests_transport() -> Transport:
    try:
        import requests as _requests
    except Exception as exc:  # pragma: no cover - covered via CLI test
        raise HarvestError(
            "для --allow-network нужен пакет requests (или иной HTTP-транспорт); "
            "сеть не включена"
        ) from exc

    def transport(request: Any, *, timeout: float) -> Any:
        from adapters.base import FetchResponse

        response = _requests.get(
            request.url,
            headers=dict(request.headers),
            timeout=timeout,
            allow_redirects=True,
        )
        content_type = response.headers.get("Content-Type", "")
        return FetchResponse(
            url=str(response.url),
            status_code=int(response.status_code),
            content_type=content_type,
            body=response.content,
        )

    return transport


def build_network_adapters(
    *,
    allow_without_ack: bool = False,
    env: dict[str, str] | None = None,
) -> list[Any]:
    """Собрать сетевые адаптеры из env. Вызывается только при явном allow-network."""

    from readiness import has_network_ack

    source_env = os.environ if env is None else env
    if not allow_without_ack and not has_network_ack(source_env):
        raise HarvestError(
            "сетевой запуск заблокирован: задайте CORRESPONDENT_NETWORK_ACK=yes "
            "для явного подтверждения (--allow-network без ACK не выполняется)"
        )
    settings = _network_settings_from_env()
    adapters: list[Any] = list(build_adapters(settings))
    transport = _requests_transport()
    for adapter in adapters:
        fetcher = getattr(adapter, "_fetcher", None)
        if fetcher is not None and hasattr(fetcher, "_transport"):
            fetcher._transport = transport
        # если адаптер строил config с enabled=False по какой-то причине — не форсируем молча
        config = getattr(adapter, "_config", None)
        if isinstance(config, HttpConfig) and not config.enabled:
            raise HarvestError("сетевые адаптеры не включены настройками")
    return adapters


def run_harvest(config: HarvestConfig) -> HarvestReport:
    """Прогнать адаптеры и сложить валидные карточки в knowledge-пакет."""
    if config.limit <= 0:
        raise HarvestError("limit должен быть положительным")

    moment = config.now or _utc_now()
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    if config.adapters is not None:
        adapters: list[Any] = list(config.adapters)
    else:
        adapters = list(build_adapters(settings=None))
    report = HarvestReport(
        generated_at=moment,
        exchange=str(config.exchange),
        limit=config.limit,
        adapters=[_adapter_name(adapter) for adapter in adapters],
    )

    _ensure_exchange_layout(config.exchange)

    texts: list[PracticeText] = []
    seen: set[str] = set()
    discovered_total = 0

    for adapter in adapters:
        adapter_name = _adapter_name(adapter)
        try:
            links = adapter.discover()
        except Exception as exc:
            report.items.append(
                HarvestItem(
                    adapter=adapter_name,
                    url="",
                    status="error",
                    reason=f"discover:{type(exc).__name__}",
                )
            )
            continue

        for link in links:
            if discovered_total >= config.limit:
                break
            discovered_total += 1
            report.items.append(
                HarvestItem(
                    adapter=adapter_name,
                    url=str(link),
                    status="discovered",
                    reason="listed",
                )
            )

            try:
                result = adapter.fetch_and_parse(str(link))
            except Exception as exc:
                report.items.append(
                    HarvestItem(
                        adapter=adapter_name,
                        url=str(link),
                        status="error",
                        reason=f"fetch:{type(exc).__name__}",
                    )
                )
                continue

            if result.status in {"blocked", "disabled", "unsupported"}:
                report.items.append(
                    HarvestItem(
                        adapter=adapter_name,
                        url=str(link),
                        status=result.status,
                        reason=result.reason or result.status,
                    )
                )
                continue
            if result.status != "ok":
                report.items.append(
                    HarvestItem(
                        adapter=adapter_name,
                        url=str(link),
                        status="error",
                        reason=result.reason or "unknown_error",
                    )
                )
                continue

            candidate = _select_candidate(result)
            if candidate is None:
                report.items.append(
                    HarvestItem(
                        adapter=adapter_name,
                        url=str(link),
                        status="skipped:incomplete",
                        reason="missing:candidate",
                    )
                )
                continue

            complete, missing_reason = _is_complete_candidate(candidate)
            case_ref = _candidate_case_ref(candidate)
            if not complete:
                report.items.append(
                    HarvestItem(
                        adapter=adapter_name,
                        url=str(link),
                        status="skipped:incomplete",
                        reason=missing_reason,
                        case_ref=case_ref,
                    )
                )
                continue

            decision_date = _candidate_decision_date(candidate)
            instance = _candidate_instance(candidate)
            assert case_ref is not None
            assert decision_date is not None
            assert instance is not None
            dedupe = _dedupe_key(case_ref, decision_date, instance)
            if dedupe in seen:
                report.items.append(
                    HarvestItem(
                        adapter=adapter_name,
                        url=str(link),
                        status="duplicate",
                        reason="duplicate:case_ref+decision_date+instance",
                        case_ref=case_ref,
                    )
                )
                continue

            doc_ref = f"docs_{len(texts) + 1:05d}"
            try:
                practice_text = practice_text_from_document(candidate, doc_ref)
            except Exception as exc:
                report.items.append(
                    HarvestItem(
                        adapter=adapter_name,
                        url=str(link),
                        status="skipped:incomplete",
                        reason=f"invalid:{type(exc).__name__}",
                        case_ref=case_ref,
                    )
                )
                continue
            if practice_text is None:
                report.items.append(
                    HarvestItem(
                        adapter=adapter_name,
                        url=str(link),
                        status="skipped:incomplete",
                        reason="missing:required_fields",
                        case_ref=case_ref,
                    )
                )
                continue

            seen.add(dedupe)
            texts.append(practice_text)
            report.items.append(
                HarvestItem(
                    adapter=adapter_name,
                    url=str(link),
                    status="saved",
                    reason="parsed",
                    case_ref=case_ref,
                )
            )

        if discovered_total >= config.limit:
            break

    if texts:
        package_id = f"pkg_harvest_{moment.astimezone(UTC).strftime('%Y%m%d_%H%M%S')}"
        bundle = build_bundle(
            package_id=package_id,
            generated_at=moment,
            practice=texts,
            max_bytes=BUNDLE_MAX_BYTES,
        )
        out_name = _package_name(moment)
        out_path = config.exchange / "results" / out_name
        _write_text_atomic(out_path, canonical_json(bundle))
        report.package_path = str(out_path)

    report_dir = config.report_dir or (config.exchange / "reports")
    report_path = report_dir / _report_name(moment)
    report_payload = json.dumps(report.summary(), ensure_ascii=False, indent=2) + "\n"
    _write_text_atomic(report_path, report_payload)
    return report
