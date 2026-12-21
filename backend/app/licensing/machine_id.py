"""Идентификация компьютера для привязки лицензии (HWID).

Работает офлайн, без внешних библиотек. HWID — это локальный идентификатор
ОС/железа, который сохраняется при переустановке Windows, но меняется при
замене системного диска или материнской платы.

Использование:
    python tools/get_hwid.py           — показать HWID этого компьютера
"""
from __future__ import annotations

import hashlib
import logging
import platform
import shutil
import subprocess
import sys

logger = logging.getLogger(__name__)


def _raw_machine_id() -> str:
    """Достать MachineGuid (Windows) или /etc/machine-id (Linux)."""
    system = platform.system()
    if system == "Windows":
        executable = shutil.which("reg")
        if executable is not None:
            try:
                result = subprocess.run(  # noqa: S603 - системная утилита и фиксированные аргументы
                    [
                        executable,
                        "query",
                        r"HKLM\SOFTWARE\Microsoft\Cryptography",
                        "/v",
                        "MachineGuid",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                for line in result.stdout.splitlines():
                    if "MachineGuid" in line:
                        parts = line.split()
                        if parts:
                            return parts[-1]
            except Exception:
                logger.debug("Не удалось прочитать MachineGuid", exc_info=True)
    else:
        for path in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
            try:
                with open(path, encoding="utf-8") as f:
                    value = f.read().strip()
                if value:
                    return value
            except OSError:
                continue
    # Fallback: серийный номер диска/материнки через команды ОС
    try:
        if system == "Windows":
            executable = shutil.which("wmic")
            if executable is not None:
                result = subprocess.run(  # noqa: S603 - системная утилита и фиксированные аргументы
                    [executable, "csproduct", "get", "UUID"],
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
                if len(lines) > 1:
                    return lines[1]
    except Exception:
        logger.debug("Не удалось прочитать аппаратный UUID", exc_info=True)
    return ""


def get_hwid() -> str:
    """Вернуть короткий стабильный HWID (SHA-256 от MachineGuid)."""
    raw = _raw_machine_id()
    if not raw:
        return ""
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest().upper()
    # 16 символов — удобно диктовать/копировать, достаточно для защиты
    return "-".join(digest[i:i + 4] for i in range(0, 16, 4))


if __name__ == "__main__":
    hwid = get_hwid()
    if hwid:
        print("HWID этого компьютера:")
        print(hwid)
        print()
        print("Отправьте его правообладателю для выпуска лицензии.")
    else:
        print("Не удалось определить HWID. Сообщите об этом правообладателю.", file=sys.stderr)
        sys.exit(1)
