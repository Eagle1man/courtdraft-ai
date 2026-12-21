"""Проверка готовности correspondent к запуску (без сети).

Модуль даёт машинно-читаемый отчёт: можно ли запускать harvest/bridge в
текущей конфигурации. Секреты (значение ключа exchange) в отчёт не попадают.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from adapters.base import DEFAULT_ALLOWLIST
from exchange import ENV_KEY, MIN_KEY_BYTES, RECEIPTS_DIR, RESULTS_DIR, TASKS_DIR
from models import Receipt

ReadinessStatus = Literal["ready", "degraded", "blocked"]
Severity = Literal["error", "warning", "info"]

# Мягкие пороги: переполнение не блокирует, но сигнализирует.
MAX_DIR_FILES_WARNING = 10_000
MAX_EXPIRED_ACTIVE_RECEIPTS_WARNING = 50
# Порог для "много файлов" в одном каталоге exchange.
DIR_NAMES = (TASKS_DIR, RESULTS_DIR, RECEIPTS_DIR, "reports")

NETWORK_ACK_ENV = "CORRESPONDENT_NETWORK_ACK"
NETWORK_ACK_VALUE = "yes"


@dataclass(frozen=True)
class ReadinessCheck:
    name: str
    ok: bool
    severity: Severity
    detail: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "ok": self.ok,
            "severity": self.severity,
            "detail": self.detail,
        }


@dataclass
class ReadinessReport:
    status: ReadinessStatus
    checks: list[ReadinessCheck] = field(default_factory=list)
    checked_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    network_mode: bool = False
    exchange: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "network_mode": self.network_mode,
            "exchange": self.exchange,
            "checked_at": self.checked_at.isoformat(),
            "checks": [check.to_dict() for check in self.checks],
        }


def _status_from_checks(checks: list[ReadinessCheck]) -> ReadinessStatus:
    has_error = any(not check.ok and check.severity == "error" for check in checks)
    has_warning = any(not check.ok and check.severity == "warning" for check in checks)
    if has_error:
        return "blocked"
    if has_warning:
        return "degraded"
    return "ready"


def _check_exchange_key(env: Mapping[str, str]) -> ReadinessCheck:
    raw = env.get(ENV_KEY)
    if raw is None or not raw.strip():
        return ReadinessCheck(
            name="exchange_key",
            ok=False,
            severity="error",
            detail=f"переменная {ENV_KEY} не задана",
        )
    value = raw.strip()
    # Не раскрываем значение/формат секрета сверх минимально необходимого.
    if len(value) < MIN_KEY_BYTES:
        return ReadinessCheck(
            name="exchange_key",
            ok=False,
            severity="error",
            detail=f"{ENV_KEY} задан, но короче {MIN_KEY_BYTES} символов",
        )
    return ReadinessCheck(
        name="exchange_key",
        ok=True,
        severity="info",
        detail=f"{ENV_KEY} задан (длина достаточная)",
    )


def _check_exchange_dir(exchange: Path | None) -> list[ReadinessCheck]:
    checks: list[ReadinessCheck] = []
    if exchange is None:
        checks.append(
            ReadinessCheck(
                name="exchange_dir",
                ok=False,
                severity="warning",
                detail="каталог exchange не указан; проверка путей пропущена",
            )
        )
        return checks

    exists = exchange.exists()
    if exists and not exchange.is_dir():
        checks.append(
            ReadinessCheck(
                name="exchange_dir",
                ok=False,
                severity="error",
                detail="путь exchange существует, но это не каталог",
            )
        )
        return checks

    if exists:
        checks.append(
            ReadinessCheck(
                name="exchange_dir",
                ok=True,
                severity="info",
                detail="каталог exchange существует",
            )
        )
    else:
        # Проверяем, что каталог можно создать (родитель существует/создаваем).
        parent = exchange.parent
        creatable = parent.exists() or _can_create(exchange)
        if creatable:
            checks.append(
                ReadinessCheck(
                    name="exchange_dir",
                    ok=False,
                    severity="warning",
                    detail="каталог exchange отсутствует, но может быть создан",
                )
            )
        else:
            checks.append(
                ReadinessCheck(
                    name="exchange_dir",
                    ok=False,
                    severity="error",
                    detail="каталог exchange отсутствует и не может быть создан",
                )
            )
        return checks

    # Проверка на переполнение каталогов.
    for name in DIR_NAMES:
        directory = exchange / name
        if not directory.is_dir():
            continue
        count = _count_files(directory)
        if count > MAX_DIR_FILES_WARNING:
            checks.append(
                ReadinessCheck(
                    name=f"dir_size:{name}",
                    ok=False,
                    severity="warning",
                    detail=(
                        f"в {name}/ {count} файлов — выше мягкого порога "
                        f"{MAX_DIR_FILES_WARNING}"
                    ),
                )
            )
        else:
            checks.append(
                ReadinessCheck(
                    name=f"dir_size:{name}",
                    ok=True,
                    severity="info",
                    detail=f"в {name}/ {count} файлов (в пределах порога)",
                )
            )
    return checks


def _can_create(path: Path) -> bool:
    # Не создаём реально; проверяем наличие первого существующего предка.
    try:
        current = path
        while not current.exists():
            parent = current.parent
            if parent == current:
                return False
            current = parent
        return current.is_dir()
    except OSError:
        return False


def _count_files(directory: Path) -> int:
    try:
        return sum(1 for item in directory.rglob("*") if item.is_file())
    except OSError:
        return 0


def _check_requests_available() -> ReadinessCheck:
    try:
        import requests as _requests  # noqa: F401
    except Exception:
        return ReadinessCheck(
            name="requests",
            ok=False,
            severity="error",
            detail="пакет requests недоступен (нужен для сетевого режима)",
        )
    return ReadinessCheck(
        name="requests",
        ok=True,
        severity="info",
        detail="пакет requests доступен",
    )


def _check_network_ack(env: Mapping[str, str]) -> ReadinessCheck:
    value = env.get(NETWORK_ACK_ENV, "")
    if value.strip().lower() == NETWORK_ACK_VALUE:
        return ReadinessCheck(
            name="network_ack",
            ok=True,
            severity="info",
            detail=f"{NETWORK_ACK_ENV} подтверждён",
        )
    return ReadinessCheck(
        name="network_ack",
        ok=False,
        severity="error",
        detail=(
            f"для сетевого запуска требуется явное подтверждение: "
            f"{NETWORK_ACK_ENV}={NETWORK_ACK_VALUE}"
        ),
    )


def _check_allowlist() -> ReadinessCheck:
    hosts = DEFAULT_ALLOWLIST.domains
    if not hosts:
        return ReadinessCheck(
            name="allowlist",
            ok=False,
            severity="error",
            detail="allowlist пуст",
        )
    return ReadinessCheck(
        name="allowlist",
        ok=True,
        severity="info",
        detail=f"allowlist содержит {len(hosts)} домен(ов)",
    )


def _check_delay() -> ReadinessCheck:
    # Минимальная задержка зашита в HttpConfig/build_adapters как >= 2.0.
    # Проверяем фактическое дефолтное значение конфигурации.
    from adapters.http import HttpConfig

    min_delay = HttpConfig().min_delay_seconds
    if min_delay < 2.0:
        return ReadinessCheck(
            name="min_delay",
            ok=False,
            severity="error",
            detail=f"MIN_DELAY_SECONDS={min_delay} ниже безопасного порога 2.0",
        )
    return ReadinessCheck(
        name="min_delay",
        ok=True,
        severity="info",
        detail=f"MIN_DELAY_SECONDS={min_delay}",
    )


def _check_user_agent() -> ReadinessCheck:
    from adapters.http import HttpConfig

    ua = HttpConfig().user_agent
    # "Контакт" — практический признак: есть email/URL/слово contact/operator.
    lowered = ua.lower()
    has_contact = any(token in lowered for token in ("contact", "@", "operator", "http"))
    if not has_contact:
        return ReadinessCheck(
            name="user_agent",
            ok=False,
            severity="error",
            detail="USER_AGENT не содержит контакт (contact/@/operator/url)",
        )
    return ReadinessCheck(
        name="user_agent",
        ok=True,
        severity="info",
        detail="USER_AGENT содержит контакт",
    )


def check_readiness(
    exchange: Path | None = None,
    env: Mapping[str, str] | None = None,
    *,
    network: bool = False,
    now: datetime | None = None,
) -> ReadinessReport:
    """Проверяет готовность correspondent без сетевых запросов.

    Args:
        exchange: каталог exchange (может не существовать).
        env: источник переменных окружения (по умолчанию os.environ).
        network: проверять сетевые предусловия.
        now: фиксированное время (для тестов).
    """
    source_env: Mapping[str, str] = os.environ if env is None else env
    moment = now or datetime.now(UTC)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)

    checks: list[ReadinessCheck] = []
    checks.append(_check_exchange_key(source_env))
    checks.extend(_check_exchange_dir(exchange))
    checks.append(_check_allowlist())
    checks.append(_check_delay())
    checks.append(_check_user_agent())
    checks.append(_check_expired_active_receipts(exchange, moment))

    if network:
        checks.append(_check_requests_available())
        checks.append(_check_network_ack(source_env))
        checks.append(_check_network_flag(source_env))

    return ReadinessReport(
        status=_status_from_checks(checks),
        checks=checks,
        checked_at=moment,
        network_mode=network,
        exchange=str(exchange) if exchange is not None else None,
    )


def _check_expired_active_receipts(exchange: Path | None, now: datetime) -> ReadinessCheck:
    if exchange is None:
        return ReadinessCheck(
            name="expired_active_receipts",
            ok=True,
            severity="info",
            detail="проверка просроченных активных квитанций пропущена (exchange не задан)",
        )
    receipts_dir = exchange / RECEIPTS_DIR
    tasks_dir = exchange / TASKS_DIR
    if not receipts_dir.is_dir():
        return ReadinessCheck(
            name="expired_active_receipts",
            ok=True,
            severity="info",
            detail="каталог receipts отсутствует, просроченных активных квитанций нет",
        )

    expired_active = 0
    for path in receipts_dir.glob("*.json"):
        if path.name.endswith(".sig"):
            continue
        try:
            receipt = Receipt.model_validate_json(path.read_bytes())
        except Exception:
            continue
        if receipt.state not in {"accepted", "running"}:
            continue
        task_path = tasks_dir / f"{receipt.task_id}.json"
        if not task_path.is_file():
            expired_active += 1
            continue
        try:
            from models import TaskV2

            task = TaskV2.model_validate_json(task_path.read_bytes())
        except Exception:
            expired_active += 1
            continue
        expires_at = task.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        if expires_at <= now:
            expired_active += 1

    if expired_active > MAX_EXPIRED_ACTIVE_RECEIPTS_WARNING:
        return ReadinessCheck(
            name="expired_active_receipts",
            ok=False,
            severity="warning",
            detail=(
                f"просроченных активных квитанций: {expired_active} "
                f"(порог {MAX_EXPIRED_ACTIVE_RECEIPTS_WARNING})"
            ),
        )
    return ReadinessCheck(
        name="expired_active_receipts",
        ok=True,
        severity="info",
        detail=f"просроченных активных квитанций: {expired_active}",
    )


def _check_network_flag(env: Mapping[str, str]) -> ReadinessCheck:
    # network_enabled в harvest управляется явным CLI-флагом --allow-network.
    # Здесь фиксируем, что env-переменные сети не отключают/не путают режим:
    # наличие NETWORK_* не считается включением без флага.
    prefix = "CORRESPONDENT_NETWORK_"
    network_keys = sorted(key for key in env if key.startswith(prefix) and key != NETWORK_ACK_ENV)
    if network_keys:
        return ReadinessCheck(
            name="network_env",
            ok=True,
            severity="info",
            detail=(
                "сетевые env-параметры заданы "
                f"({len(network_keys)} шт.); режим включается только явным флагом CLI"
            ),
        )
    return ReadinessCheck(
        name="network_env",
        ok=True,
        severity="info",
        detail="сетевые env-параметры не заданы; режим включается только явным флагом CLI",
    )


def has_network_ack(env: Mapping[str, str] | None = None) -> bool:
    """Проверяет явное подтверждение сетевого запуска."""
    source_env: Mapping[str, str] = os.environ if env is None else env
    return source_env.get(NETWORK_ACK_ENV, "").strip().lower() == NETWORK_ACK_VALUE


def require_network_ack(env: Mapping[str, str] | None = None) -> None:
    """Бросает понятную ошибку, если нет явного подтверждения сети."""
    if has_network_ack(env):
        return
    raise RuntimeError(
        f"Сетевой запуск заблокирован: задайте {NETWORK_ACK_ENV}={NETWORK_ACK_VALUE} "
        "для явного подтверждения (без этого --allow-network не выполняется)."
    )
