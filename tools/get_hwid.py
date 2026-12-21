r"""Показать HWID этого компьютера для выпуска лицензии.

Запуск:
    python tools\get_hwid.py

Отправьте выведенный код правообладателю. Он выпустит license.lic,
привязанный к вашему компьютеру, и вышлет отдельным файлом.

HWID — это не секрет и не пароль. Это идентификатор компьютера,
нужный только для того, чтобы лицензия не работала на чужом ПК.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from app.licensing.machine_id import get_hwid  # noqa: E402


def main() -> int:
    hwid = get_hwid()
    if not hwid:
        print("Не удалось определить HWID автоматически.", file=sys.stderr)
        print("Сообщите об этом правообладателю.", file=sys.stderr)
        return 1
    print("HWID этого компьютера:")
    print(hwid)
    print()
    print("Отправьте этот код правообладателю для выпуска лицензии.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
