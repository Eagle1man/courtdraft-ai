"""Поиск съёмного носителя с лицензией (USB-ключ).

Идея: лицензия лежит НЕ на диске компьютера, а на флешке. Программа
находит её автоматически. Нет флешки → демо-режим.

Дополнительная защита: в лицензии можно указать серийный номер тома
(volume_id) — тогда лицензия работает только с конкретной флешкой.

Работает через Win32 API (ctypes), без WMI и внешних библиотек.
"""
from __future__ import annotations

import ctypes
import hashlib
import logging
import os
import platform
from pathlib import Path

logger = logging.getLogger(__name__)


def removable_drives() -> list[str]:
    """Список съёмных дисков Windows (DriveType == DRIVE_REMOVABLE)."""
    if platform.system() != "Windows":
        return []
    kernel = ctypes.windll.kernel32
    out: list[str] = []
    for code in range(ord("A"), ord("Z") + 1):
        root = f"{chr(code)}:\\"
        try:
            dtype = kernel.GetDriveTypeW(ctypes.c_wchar_p(root))
            if dtype == 2:  # DRIVE_REMOVABLE
                out.append(root)
        except Exception:
            logger.debug("Не удалось проверить съёмный диск %s", root, exc_info=True)
            continue
    return out


def volume_serial(path: str) -> str:
    """Серийный номер тома для диска/пути (например, 'E:\\')."""
    if platform.system() != "Windows":
        return ""
    drive = os.path.splitdrive(str(path))[0] or str(path)
    if not drive.endswith("\\"):
        drive += "\\"
    kernel = ctypes.windll.kernel32
    sn = ctypes.c_uint32()
    vol = ctypes.create_unicode_buffer(256)
    maxlen = ctypes.c_uint32()
    flags = ctypes.c_uint32()
    fs = ctypes.create_unicode_buffer(256)
    try:
        ok = kernel.GetVolumeInformationW(
            ctypes.c_wchar_p(drive), vol, 256,
            ctypes.byref(sn), ctypes.byref(maxlen), ctypes.byref(flags),
            fs, 256,
        )
        return f"{sn.value:08X}" if ok else ""
    except Exception:
        return ""


def find_license_on_usb(filename: str = "license.lic") -> Path | None:
    """Найти license.lic на съёмном диске. Вернуть путь или None.

    Ищет в корне и в папке «Помощник в суде» — чтобы лицензию можно было
    положить рядом с установщиком, не удаляя файлы заказчика.
    """
    for drive in removable_drives():
        root = Path(drive)
        for candidate in (
            root / filename,
            root / "Помощник в суде" / filename,
            root / "Pomoshnik-v-sude" / filename,
        ):
            if candidate.is_file():
                return candidate
    return None


def usb_key_id() -> str:
    """Короткий ID первого съёмного диска (для привязки лицензии к флешке)."""
    drives = removable_drives()
    if not drives:
        return ""
    serial = volume_serial(drives[0])
    if not serial:
        return ""
    digest = hashlib.sha256(serial.encode("utf-8")).hexdigest().upper()
    return "-".join(digest[i:i + 4] for i in range(0, 12, 4))
