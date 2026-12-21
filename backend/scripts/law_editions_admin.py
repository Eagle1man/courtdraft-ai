"""Администрирование локального реестра подтверждённых редакций норм.

Реестр хранит только подтверждённые человеком записи. Скрипт не обращается к
сети, не ищет источники и не подтверждает редакции самостоятельно.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.services.norm_editions import (  # noqa: E402
    DEFAULT_REGISTRY_PATH,
    NormEditionRecord,
    load_registry,
    register_edition,
)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Проверка и ручное пополнение локального реестра редакций норм "
            "(без сети, только подтверждённые человеком записи)."
        )
    )
    parser.add_argument(
        "--registry",
        type=Path,
        default=DEFAULT_REGISTRY_PATH,
        help="Путь к registry.json (по умолчанию штатный реестр проекта).",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("check", help="Проверить реестр и вывести число записей.")
    subparsers.add_parser("list", help="Показать записи реестра кратко.")

    add_parser = subparsers.add_parser(
        "add",
        help="Добавить подтверждённую запись (только с --confirm).",
    )
    add_parser.add_argument("--code", required=True, help="Кодекс/акт, например: ГПК РФ")
    add_parser.add_argument("--article", required=True, help="Статья/пункт, например: 131")
    add_parser.add_argument(
        "--edition-label",
        required=True,
        help="Метка редакции из официального источника.",
    )
    add_parser.add_argument(
        "--effective-from",
        required=True,
        help="Дата начала действия (YYYY-MM-DD).",
    )
    add_parser.add_argument(
        "--effective-to",
        default=None,
        help="Дата окончания действия (YYYY-MM-DD) или не указывать.",
    )
    add_parser.add_argument("--source-name", required=True, help="Название источника.")
    add_parser.add_argument(
        "--source-url",
        required=True,
        help="URL или устойчивый идентификатор источника.",
    )
    add_parser.add_argument(
        "--confirmed-at",
        required=True,
        help="Дата/время ручного подтверждения (ISO 8601).",
    )
    add_parser.add_argument(
        "--confirm",
        action="store_true",
        help="Явное подтверждение: запись проверена человеком по источнику.",
    )
    add_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Показать, что будет записано, но не менять файл.",
    )

    return parser


def _parse_iso_date(value: str, *, field: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"Поле {field}: ожидается дата YYYY-MM-DD, получено {value!r}") from exc


def _parse_iso_datetime(value: str, *, field: str) -> datetime:
    try:
        return datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(
            f"Поле {field}: ожидается ISO datetime, получено {value!r}"
        ) from exc


def _print_record(index: int, record: NormEditionRecord) -> None:
    effective_to = record.effective_to.isoformat() if record.effective_to else "открыто"
    status = "подтверждена" if record.confirmed else "НЕ подтверждена"
    print(
        f"{index}. {record.code} ст. {record.article} | {record.edition_label} | "
        f"{record.effective_from.isoformat()}..{effective_to} | {status} | "
        f"источник: {record.source.name} ({record.source.url_or_id})"
    )


def _cmd_check(registry_path: Path) -> int:
    try:
        registry = load_registry(registry_path)
    except Exception as exc:  # noqa: BLE001
        print(f"ОШИБКА: реестр невалиден: {registry_path}", file=sys.stderr)
        print(f"Причина: {exc}", file=sys.stderr)
        return 2

    print(f"OK: реестр валиден: {registry_path}")
    print(f"Записей: {len(registry.entries)}")
    return 0


def _cmd_list(registry_path: Path) -> int:
    try:
        registry = load_registry(registry_path)
    except Exception as exc:  # noqa: BLE001
        print(f"ОШИБКА: не удалось прочитать реестр: {registry_path}", file=sys.stderr)
        print(f"Причина: {exc}", file=sys.stderr)
        return 2

    print(f"Реестр: {registry_path}")
    print(f"Записей: {len(registry.entries)}")
    if not registry.entries:
        print("Записей нет. Реестр пуст — это допустимое состояние.")
        return 0
    for index, record in enumerate(registry.entries, start=1):
        _print_record(index, record)
    return 0


def _build_record(args: argparse.Namespace) -> NormEditionRecord:
    effective_from = _parse_iso_date(args.effective_from, field="--effective-from")
    effective_to = (
        _parse_iso_date(args.effective_to, field="--effective-to")
        if args.effective_to
        else None
    )
    confirmed_at = _parse_iso_datetime(args.confirmed_at, field="--confirmed-at")
    payload = {
        "code": args.code,
        "article": args.article,
        "edition_label": args.edition_label,
        "effective_from": effective_from.isoformat(),
        "effective_to": effective_to.isoformat() if effective_to else None,
        "source": {
            "name": args.source_name,
            "url_or_id": args.source_url,
        },
        "confirmed": bool(args.confirm),
        "confirmed_at": confirmed_at.isoformat(),
    }
    return NormEditionRecord.model_validate(payload)


def _cmd_add(args: argparse.Namespace) -> int:
    registry_path: Path = args.registry

    if not args.confirm:
        print(
            "ОТКАЗ: запись не подтверждена человеком. "
            "Добавление возможно только с флагом --confirm после проверки официального источника.",
            file=sys.stderr,
        )
        return 2

    try:
        record = _build_record(args)
    except Exception as exc:  # noqa: BLE001
        print("ОШИБКА: запись не прошла проверку.", file=sys.stderr)
        print(f"Причина: {exc}", file=sys.stderr)
        return 2

    try:
        registry = load_registry(registry_path)
    except Exception as exc:  # noqa: BLE001
        print(f"ОШИБКА: реестр невалиден, добавление остановлено: {registry_path}", file=sys.stderr)
        print(f"Причина: {exc}", file=sys.stderr)
        return 2

    if args.dry_run:
        try:
            updated = register_edition(
                record,
                registry=registry,
                registry_path=registry_path,
                save=False,
            )
        except Exception as exc:  # noqa: BLE001
            print("ОШИБКА: запись нельзя добавить.", file=sys.stderr)
            print(f"Причина: {exc}", file=sys.stderr)
            return 2
        print("DRY-RUN: файл не изменён.")
        print(f"Реестр: {registry_path}")
        print("Будет добавлена запись:")
        _print_record(len(updated.entries), record)
        print("Фрагмент записи (JSON):")
        print(json.dumps(record.model_dump(mode="json"), ensure_ascii=False, indent=2))
        return 0

    try:
        updated = register_edition(
            record,
            registry_path=registry_path,
            registry=registry,
            save=True,
        )
    except Exception as exc:  # noqa: BLE001
        print("ОШИБКА: запись не добавлена.", file=sys.stderr)
        print(f"Причина: {exc}", file=sys.stderr)
        return 2

    print(f"OK: запись добавлена в {registry_path}")
    print(f"Записей в реестре: {len(updated.entries)}")
    _print_record(len(updated.entries), record)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.command == "check":
        return _cmd_check(args.registry)
    if args.command == "list":
        return _cmd_list(args.registry)
    if args.command == "add":
        return _cmd_add(args)
    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
