"""Сверка и синхронизация таблицы DEPOSIT в scripts/patent/patent_content.py.

Зачем: таблица раздела 4 патентного документа и приложение А должны
описывать один и тот же срез программы. Ручное обновление после правок
кода приводит к расхождениям строк/байт/контрольных сумм (см. be03402).
Скрипт делает проверку воспроизводимой и даёт один шаг для обновления.

Правила подсчёта (сверены с фактическими файлами репозитория):
- строки = количество переводов строк в тексте файла, text.count("\\n");
  для файлов проекта это совпадает с len(text.splitlines()), потому что
  файлы заканчиваются переводом строки;
- байты = размер файла на диске в байтах (len(raw_bytes)), что для UTF-8
  без BOM совпадает с len(text.encode("utf-8"));
- sha8 = первые 8 шестнадцатеричных символов SHA-256 от raw-байтов файла.

Запуск из корня репозитория::

    python scripts/patent/sync_deposit.py --check
    python scripts/patent/sync_deposit.py --update
"""

from __future__ import annotations

import argparse
import hashlib
import re
import sys
from pathlib import Path

DEPOSIT_BLOCK_RE = re.compile(r"(?ms)^DEPOSIT\s*=\s*\[(?P<body>.*?)\]\n")
ENTRY_RE = re.compile(
    r'\(\s*"(?P<path>[^"]+)"\s*,\s*"(?P<lines>[^"]+)"\s*,'
    r'\s*"(?P<bytes>[^"]+)"\s*,\s*"(?P<sha8>[^"]+)"\s*\)'
)

# Формат числа в существующем DEPOSIT: пробел как разделитель тысяч.
THOUSANDS_SEP = " "


def default_root() -> Path:
    # scripts/patent/sync_deposit.py -> parents[2] = корень репозитория.
    return Path(__file__).resolve().parents[2]


def default_content_path(root: Path) -> Path:
    return root / "scripts" / "patent" / "patent_content.py"


def format_number(value: int) -> str:
    """Форматирует число как в DEPOSIT: 2362 -> '2 362', 407 -> '407'."""
    if value < 0:
        raise ValueError(f"отрицательное значение: {value}")
    text = str(value)
    parts: list[str] = []
    while text:
        parts.append(text[-3:])
        text = text[:-3]
    return THOUSANDS_SEP.join(reversed(parts))


def parse_number(text: str) -> int:
    compact = text.replace(THOUSANDS_SEP, "").replace("\u00a0", "")
    if not compact.isdigit():
        raise ValueError(f"не число из DEPOSIT: {text!r}")
    return int(compact)


def compute_entry(root: Path, relative: str) -> tuple[str, str, str, str]:
    """Считает фактические метрики файла и возвращает запись DEPOSIT."""
    path = root / Path(relative)
    if not path.exists():
        raise FileNotFoundError(f"файл из DEPOSIT не найден: {relative}")
    raw = path.read_bytes()
    text = raw.decode("utf-8")
    lines = text.count("\n")
    size = len(raw)
    sha8 = hashlib.sha256(raw).hexdigest()[:8]
    return (relative, format_number(lines), format_number(size), sha8)


def parse_deposit(content: str) -> list[tuple[str, str, str, str]]:
    match = DEPOSIT_BLOCK_RE.search(content)
    if not match:
        raise ValueError("блок DEPOSIT = [...] не найден в patent_content.py")
    entries = [
        (m.group("path"), m.group("lines"), m.group("bytes"), m.group("sha8"))
        for m in ENTRY_RE.finditer(match.group("body"))
    ]
    if not entries:
        raise ValueError("блок DEPOSIT найден, но записей не обнаружено")
    return entries


def render_deposit_block(entries: list[tuple[str, str, str, str]]) -> str:
    lines = ["DEPOSIT = ["]
    for path, line_count, byte_count, sha8 in entries:
        lines.append(f'    ("{path}", "{line_count}", "{byte_count}", "{sha8}"),')
    lines.append("]")
    return "\n".join(lines) + "\n"


def replace_deposit_block(content: str, entries: list[tuple[str, str, str, str]]) -> str:
    match = DEPOSIT_BLOCK_RE.search(content)
    if not match:
        raise ValueError("блок DEPOSIT = [...] не найден в patent_content.py")
    replacement = render_deposit_block(entries)
    return content[: match.start()] + replacement + content[match.end() :]


def collect_mismatches(
    root: Path, entries: list[tuple[str, str, str, str]]
) -> list[dict[str, str]]:
    mismatches: list[dict[str, str]] = []
    for path, lines, size, sha8 in entries:
        actual = compute_entry(root, path)
        _, actual_lines, actual_size, actual_sha8 = actual
        diff_fields: list[str] = []
        if actual_lines != lines:
            diff_fields.append(f"строки: {lines} -> {actual_lines}")
        if actual_size != size:
            diff_fields.append(f"байты: {size} -> {actual_size}")
        if actual_sha8 != sha8:
            diff_fields.append(f"sha8: {sha8} -> {actual_sha8}")
        if diff_fields:
            mismatches.append(
                {
                    "path": path,
                    "expected": f"{lines}, {size}, {sha8}",
                    "actual": f"{actual_lines}, {actual_size}, {actual_sha8}",
                    "diff": "; ".join(diff_fields),
                }
            )
    return mismatches


def check_deposit(root: Path, content_path: Path) -> tuple[bool, list[dict[str, str]], int]:
    content = content_path.read_text(encoding="utf-8")
    entries = parse_deposit(content)
    mismatches = collect_mismatches(root, entries)
    return (len(mismatches) == 0, mismatches, len(entries))


def update_deposit(root: Path, content_path: Path) -> tuple[bool, list[dict[str, str]], int]:
    content = content_path.read_text(encoding="utf-8")
    entries = parse_deposit(content)
    mismatches = collect_mismatches(root, entries)
    actual_entries = [compute_entry(root, path) for path, *_ in entries]
    updated = replace_deposit_block(content, actual_entries)
    changed = updated != content
    if changed:
        tmp_path = content_path.with_suffix(content_path.suffix + ".tmp")
        tmp_path.write_text(updated, encoding="utf-8", newline="\n")
        tmp_path.replace(content_path)
    return (changed, mismatches, len(entries))


def _print_report(ok: bool, mismatches: list[dict[str, str]], total: int) -> None:
    print(f"Записей в DEPOSIT: {total}")
    if ok:
        print("Расхождений нет: все записи совпадают с фактическими файлами.")
        return
    print(f"Найдено расхождений: {len(mismatches)}")
    for item in mismatches:
        print(f"- {item['path']}")
        print(f"  было:  {item['expected']}")
        print(f"  стало: {item['actual']}")
        print(f"  diff:  {item['diff']}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Проверяет или обновляет блок DEPOSIT в scripts/patent/patent_content.py "
            "по фактическим файлам репозитория."
        )
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--check",
        action="store_true",
        help="только проверить совпадение (режим по умолчанию)",
    )
    mode.add_argument(
        "--update",
        action="store_true",
        help="пересчитать DEPOSIT и атомарно переписать patent_content.py",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=None,
        help="корень репозитория (по умолчанию определяется от расположения скрипта)",
    )
    parser.add_argument(
        "--content",
        type=Path,
        default=None,
        help="путь к patent_content.py (для тестов/проверки копии)",
    )
    return parser


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    root = args.root.resolve() if args.root is not None else default_root()
    content_path = (
        args.content.resolve()
        if args.content is not None
        else default_content_path(root)
    )
    if not content_path.exists():
        print(f"Ошибка: файл не найден: {content_path}", file=sys.stderr)
        return 2

    try:
        if args.update:
            changed, mismatches, total = update_deposit(root, content_path)
            _print_report(len(mismatches) == 0, mismatches, total)
            if changed:
                print(f"Обновлён файл: {content_path}")
                print(
                    "Следующий шаг: python scripts/patent/build_patent_answers.py"
                )
            else:
                print("Изменений нет: DEPOSIT уже актуален.")
            return 0

        ok, mismatches, total = check_deposit(root, content_path)
        _print_report(ok, mismatches, total)
        return 0 if ok else 1
    except (FileNotFoundError, ValueError, UnicodeDecodeError) as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
