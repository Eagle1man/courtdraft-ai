"""Список карточек на переразметку.

Зачем. Ответы хранились без привязки к делу, и при открытии следующего дела
браузер показывал ответы предыдущего: идентификаторы карточек у всех дел
одинаковые (f-00001, f-00002…). Такие ответы нужно собрать заново, но
перечитывать всё дело нельзя — юрист должен увидеть только испорченные
карточки.

Скрипт берёт исходный вход дела и пишет `input-facts-redo.json` с указанными
карточками. Страница открывает их по адресу `?case=<дело>#redo` и стирает
прежние ответы именно этих карточек.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def _configure_stdio() -> None:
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


def split_ids(raw: str) -> list[str]:
    result: list[str] = []
    for part in raw.replace(";", ",").split(","):
        item_id = part.strip()
        if item_id and item_id not in result:
            result.append(item_id)
    return result


def build_redo(
    input_path: Path, ids: list[str], out_path: Path | None = None
) -> tuple[Path, int]:
    if not ids:
        raise ValueError("список карточек пуст")
    source = load_json(input_path)
    # Во входе связей список называется pairs, а номера — pair_id. Иначе
    # добор пар собирать было бы нечем.
    is_linking = "pairs" in source and "items" not in source
    if is_linking:
        records_key, id_key = "pairs", "pair_id"
        default_name, task = "input-linking-redo.json", "linking"
    else:
        records_key, id_key = "items", "item_id"
        default_name, task = "input-facts-redo.json", "facts"

    records = source.get(records_key)
    if not isinstance(records, list):
        raise ValueError(f"во входе нет списка {records_key}: {input_path}")

    by_id = {
        str(record.get(id_key)): record
        for record in records
        if isinstance(record, dict) and record.get(id_key)
    }
    missing = [item_id for item_id in ids if item_id not in by_id]
    if missing:
        raise ValueError("карточек нет во входе: " + ", ".join(missing[:10]))

    payload = {
        "task": source.get("task", task),
        records_key: [by_id[item_id] for item_id in ids],
    }
    target = out_path or input_path.with_name(default_name)
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return target, len(ids)


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    parser = argparse.ArgumentParser(description="Собрать список карточек на переразметку")
    parser.add_argument("--input", required=True, type=Path, help="input-facts.json дела")
    parser.add_argument("--ids", required=True, help="Идентификаторы через запятую")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)

    try:
        target, count = build_redo(args.input, split_ids(args.ids), args.out)
    except ValueError as error:
        print(f"не собрано: {error}")
        return 1
    print(f"карточек на переразметку: {count}")
    print(f"записано: {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
