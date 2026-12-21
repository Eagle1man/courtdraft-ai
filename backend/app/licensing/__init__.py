"""Проверка лицензионного файла без интернета и внешних библиотек.

Публичный ключ вшит в код: подменить его можно только пересобрав программу,
а подпись выпускается приватным ключом правообладателя.

Лицензия — JSON-файл. Проверяются: подпись RSA-2048/PKCS#1 v1.5/SHA-256,
срок действия, продукт, версия, привязка к HWID/флешке (если указана).
"""
from __future__ import annotations

import hashlib
import json
import logging
import secrets
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

PUBLIC_N = int(
    "14724192427571590068983586853407806102273739531726731067613897287762046494378181823681046993305218934250813894091648350273395858209926930791468792248287632652352697317827586983154793086575032893802577483304309706832855498414564910213812114450211118809610803488226668768083457339476473500718369626916402983245679960994695091412771368764745037909378947379919020614292104678865739434225939471488088815353015012957317390391279715323207656986431814262717712226427811469779292916012440481267002361250432435925344729719749398048035132725718194935085343214640891876831583588685540241221268966316062574496156412150583119054141"
)
PUBLIC_E = 65537

PRODUCT = "Помощник в суде"
EXPECTED_VERSION = "1.0.0"
DIGEST_INFO_PREFIX = bytes.fromhex("3031300d060960864801650304020105000420")


@dataclass(frozen=True, slots=True)
class LicenseStatus:
    active: bool
    # active | not_found | invalid_signature | expired | wrong_product |
    # not_yet_valid | wrong_machine | wrong_usb | error
    state: str
    detail: str
    holder: str = ""
    seats: int = 0
    valid_until: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "active": self.active,
            "state": self.state,
            "detail": self.detail,
            "holder": self.holder,
            "seats": self.seats,
            "valid_until": self.valid_until,
        }


def _canonical(data: dict[str, Any]) -> bytes:
    clean = {k: v for k, v in data.items() if k != "signature"}
    text = json.dumps(clean, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return text.encode("utf-8")


def _verify_rsa(payload: bytes, signature: bytes) -> bool:
    k = (PUBLIC_N.bit_length() + 7) // 8
    if len(signature) != k:
        return False
    try:
        m = pow(int.from_bytes(signature, "big"), PUBLIC_E, PUBLIC_N)
        em = m.to_bytes(k, "big")
    except (ValueError, OverflowError):
        return False
    digest = hashlib.sha256(payload).digest()
    t = DIGEST_INFO_PREFIX + digest
    ps_len = k - 3 - len(t)
    expected = b"\x00\x01" + b"\xff" * ps_len + b"\x00" + t
    return secrets.compare_digest(em, expected)


def _parse_date(value: str) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value[:10])
    except (ValueError, TypeError):
        return None


def check_license(path: Path, *, today: date | None = None) -> LicenseStatus:
    """Проверить файл лицензии. Никогда не бросает исключения наружу."""
    today = today or datetime.now().date()
    try:
        if not path.is_file():
            return LicenseStatus(False, "not_found", "Лицензионный файл не найден")

        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            return LicenseStatus(False, "invalid_signature", "Неверный формат лицензии")

        holder = str(data.get("holder", ""))
        seats = int(data.get("seats", 0) or 0)
        until_s = str(data.get("valid_until", ""))

        try:
            signature = bytes.fromhex(str(data.get("signature", "")))
        except ValueError:
            return LicenseStatus(False, "invalid_signature", "Неверный формат подписи",
                                 holder, seats, until_s)

        base = LicenseStatus(False, "invalid_signature", "Подпись не подтверждена",
                             holder, seats, until_s)
        if not _verify_rsa(_canonical(data), signature):
            return base

        product = str(data.get("product", PRODUCT))
        version = str(data.get("product_version", ""))
        if product != PRODUCT:
            return LicenseStatus(False, "wrong_product",
                                 f"Лицензия на продукт: {product}", holder, seats, until_s)
        if version and version != EXPECTED_VERSION:
            return LicenseStatus(False, "wrong_product",
                                 f"Версия лицензии {version} не подходит",
                                 holder, seats, until_s)

        # Привязка к HWID компьютера
        expected_hwid = str(data.get("machine_id", "") or "").strip()
        if expected_hwid:
            from .machine_id import get_hwid

            current = get_hwid()
            if not current:
                return LicenseStatus(False, "hwid_unavailable",
                                     "Не удалось определить HWID компьютера",
                                     holder, seats, until_s)
            if current.upper() != expected_hwid.upper():
                return LicenseStatus(False, "wrong_machine",
                                     "Лицензия выдана для другого компьютера",
                                     holder, seats, until_s)

        # Привязка к флешке (volume_id)
        expected_vol = str(data.get("volume_id", "") or "").strip()
        if expected_vol:
            from .usb_key import usb_key_id

            current_vol = usb_key_id()
            if not current_vol:
                return LicenseStatus(False, "wrong_usb",
                                     "Не найдена флешка с лицензией",
                                     holder, seats, until_s)
            if current_vol.upper() != expected_vol.upper():
                return LicenseStatus(False, "wrong_usb",
                                     "Лицензия выдана для другой флешки",
                                     holder, seats, until_s)

        valid_from = _parse_date(str(data.get("valid_from", "")))
        valid_until = _parse_date(until_s)
        if valid_from and today < valid_from:
            return LicenseStatus(False, "not_yet_valid",
                                 f"Лицензия действует с {data.get('valid_from')}",
                                 holder, seats, until_s)
        if valid_until and today > valid_until:
            return LicenseStatus(False, "expired",
                                 f"Срок лицензии истёк {until_s}", holder, seats, until_s)

        return LicenseStatus(True, "active", "Лицензия действует",
                             holder, seats, until_s)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Ошибка проверки лицензии: %s", exc)
        return LicenseStatus(False, "error", f"Ошибка проверки: {exc}")


def check_license_auto(fallback: Path, *, today: date | None = None) -> tuple[LicenseStatus, str]:
    """Сначала ищет лицензию на флешке, потом по обычному пути.

    Возвращает (статус, откуда взята лицензия).
    """
    from .usb_key import find_license_on_usb

    usb = find_license_on_usb()
    if usb is not None:
        return check_license(usb, today=today), str(usb)
    return check_license(fallback, today=today), str(fallback)
