r"""Показать ID флешки для выпуска лицензии «только с этой флешки».

Вставьте флешку и запустите:
    python tools\get_usb_id.py

Затем скопируйте license.lic на эту флешку (в корень).
Программа будет работать только при подключённой флешке.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from app.licensing.usb_key import removable_drives, usb_key_id  # noqa: E402


def main() -> int:
    drives = removable_drives()
    if not drives:
        print("Флешка не найдена. Вставьте флешку и повторите.", file=sys.stderr)
        return 1
    print("Найдены съёмные диски:", ", ".join(drives))
    key = usb_key_id()
    if not key:
        print("Не удалось прочитать серийный номер флешки.", file=sys.stderr)
        return 1
    print("ID флешки:")
    print(key)
    print()
    print("Отправьте этот код правообладателю и скопируйте полученную")
    print("license.lic в корень этой флешки.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
