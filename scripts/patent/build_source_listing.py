"""Листинг депонируемых файлов для заявки (приложение к документу сведений).

Собирает те же файлы, что перечислены в разделе 4 patent_content.py, в один
текстовый файл с шапкой: путь, размер, SHA-256. Секреты и данные дел в
листинг не попадают по построению — список фиксирован.

Запуск::

    python scripts/patent/build_source_listing.py
"""

from __future__ import annotations

import hashlib
from datetime import date
from pathlib import Path

import patent_content

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "artifacts" / "patent" / "source_listing.txt"


def main() -> int:
    lines: list[str] = [
        "Помощник в суде — листинг депонируемых файлов",
        f"Дата: {date.today().isoformat()}",
        "Состав соответствует разделу 4 документа «Дополнительные сведения от разработчика».",
        "",
    ]
    for relative, *_ in patent_content.DEPOSIT:
        path = ROOT / relative
        if not path.exists():
            raise SystemExit(f"нет файла: {relative}")
        data = path.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        lines.append("=" * 78)
        lines.append(f"Файл: {relative}")
        lines.append(f"Байт: {len(data)}")
        lines.append(f"SHA-256: {digest}")
        lines.append("=" * 78)
        lines.append(data.decode("utf-8", "ignore").rstrip("\n"))
        lines.append("")

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    print(f"готово: {OUT} ({OUT.stat().st_size} байт, файлов: {len(patent_content.DEPOSIT)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
