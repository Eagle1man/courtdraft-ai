"""Правки разметки по указанию разметчика.

Зачем отдельный шаг, а не правка экспорта руками. Экспорт — первоисточник
эталона: если менять его в редакторе, через месяц никто не скажет, какие
значения поставил юрист, а какие появились при переносе. Скрипт принимает
список правок с причиной и пишет новый файл плюс журнал «было → стало».

Правки применяются только к указанным полям: забытое поле остаётся как в
экспорте, а не превращается в пустое.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ALLOWED_FIELDS = {
    "decision",
    "fact_type",
    "amount",
    "date",
    "parties",
    "negation",
    "comment",
}


def _configure_stdio() -> None:
    """Консоль Windows по умолчанию cp1251 — стрелка «→» в журнале её ломает."""
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name)
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")


def load_json(path: Path) -> dict[str, object]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ValueError(f"файл не найден: {path}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"битый JSON в {path}: {exc.msg}") from exc


def apply_corrections(
    export: dict[str, object], corrections: list[dict[str, object]]
) -> tuple[dict[str, object], list[str]]:
    """Применить правки к копии экспорта. Возвращает экспорт и журнал."""
    answers = export.get("answers")
    if not isinstance(answers, list):
        raise ValueError("в экспорте нет списка answers")

    by_id: dict[str, dict[str, object]] = {}
    for answer in answers:
        if isinstance(answer, dict) and isinstance(answer.get("item_id"), str):
            by_id[answer["item_id"]] = answer

    journal: list[str] = []
    for correction in corrections:
        item_id = str(correction.get("item_id", "")).strip()
        if not item_id:
            raise ValueError("в правке нет item_id")
        if item_id not in by_id:
            raise ValueError(f"{item_id}: карточки нет в экспорте")
        fields = correction.get("set")
        if not isinstance(fields, dict) or not fields:
            raise ValueError(f"{item_id}: в правке нет set")
        if correction.get("_applied"):
            continue
        reason = str(correction.get("reason", "")).strip()
        for name, value in fields.items():
            if name not in ALLOWED_FIELDS:
                raise ValueError(f"{item_id}: поле {name!r} нельзя править")
            old = by_id[item_id].get(name)
            if old == value:
                continue
            by_id[item_id][name] = value
            line = f"{item_id}.{name}: {_show(old)} → {_show(value)}"
            if reason:
                line += f" ({reason})"
            journal.append(line)
    return export, journal


def _show(value: object) -> str:
    if value in (None, "", [], {}):
        return "пусто"
    return json.dumps(value, ensure_ascii=False)


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    parser = argparse.ArgumentParser(description="Применить правки к экспорту разметки")
    parser.add_argument("--export", required=True, type=Path, help="Исходный экспорт")
    parser.add_argument("--corrections", required=True, type=Path, help="Список правок")
    parser.add_argument("--out", required=True, type=Path, help="Куда записать результат")
    parser.add_argument(
        "--log", type=Path, default=None, help="Журнал правок (по умолчанию рядом с --out)"
    )
    args = parser.parse_args(argv)

    try:
        export = load_json(args.export)
        corrections = load_json(args.corrections)
    except ValueError as error:
        print(f"не применено: {error}")
        return 1
    if not isinstance(corrections, list):
        print("не применено: файл правок должен быть списком")
        return 1

    try:
        corrected, journal = apply_corrections(export, corrections)
    except ValueError as error:
        print(f"не применено: {error}")
        return 1

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(corrected, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    log_path = args.log or args.out.with_suffix(".log.md")
    header = [
        f"# Правки разметки: {args.out.name}",
        "",
        f"Источник: `{args.export.name}`",
        f"Правок в журнале: {len(journal)}",
        "",
    ]
    body = "\n".join(header + [f"- {line}" for line in journal]) + "\n"
    log_path.write_text(body, encoding="utf-8")

    print(f"правок: {len(journal)}")
    for line in journal:
        print(f"- {line}")
    print(f"записано: {args.out}")
    print(f"журнал: {log_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
