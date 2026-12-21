"""Собирает «добор»: карточки, по которым юрист ответил «Да», но не выбрал тип.

Зачем. Решение FACT без типа не импортируется в Gold: тип — обязательное
поле эталона, и угадывать его за юриста нельзя. Вместо того чтобы
перечитывать всё дело, страница открывает только недоделанные карточки:
`?case=<дело>#need-type`.

Скрипт берёт экспорт разметки и исходный вход дела, поэтому карточки
остаются с теми же `item_id`, цитатами и смещениями — ответы в браузере
подхватятся, и юристу останется выбрать тип.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

FACT = "FACT"


def load_json(path: Path) -> dict[str, object]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ValueError(f"файл не найден: {path}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"битый JSON в {path}: {exc.msg}") from exc


def items_needing_type(answers: list[dict[str, object]]) -> list[str]:
    """id карточек, где юрист сказал «Да», но тип не выбран."""
    result: list[str] = []
    for answer in answers:
        if answer.get("decision") != FACT:
            continue
        if str(answer.get("fact_type") or "").strip():
            continue
        item_id = str(answer.get("item_id") or "").strip()
        if item_id:
            result.append(item_id)
    return result


def build_followup(
    export_path: Path, input_path: Path, out_path: Path | None = None
) -> tuple[Path, list[str]]:
    payload = load_json(export_path)
    answers = payload.get("answers")
    if not isinstance(answers, list):
        raise ValueError("в экспорте нет списка answers")

    source = load_json(input_path)
    items = source.get("items")
    if not isinstance(items, list):
        raise ValueError(f"во входе нет списка items: {input_path}")

    wanted = items_needing_type(answers)
    if not wanted:
        raise ValueError("недоделанных карточек нет: тип выбран везде")

    by_id = {
        str(item.get("item_id")): item
        for item in items
        if isinstance(item, dict) and item.get("item_id")
    }
    missing = [item_id for item_id in wanted if item_id not in by_id]
    if missing:
        raise ValueError(
            "карточки из экспорта не найдены во входе: " + ", ".join(missing[:10])
        )

    followup = {
        "task": source.get("task", "facts"),
        "items": [by_id[item_id] for item_id in wanted],
    }
    target = out_path or input_path.with_name("input-facts-need-type.json")
    target.write_text(
        json.dumps(followup, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return target, wanted


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Собрать добор карточек без типа")
    parser.add_argument("--export", required=True, type=Path, help="Экспорт разметки")
    parser.add_argument("--input", required=True, type=Path, help="input-facts.json дела")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)

    try:
        target, wanted = build_followup(args.export, args.input, args.out)
    except ValueError as error:
        print(f"не собрано: {error}")
        return 1
    print(f"карточек без типа: {len(wanted)}")
    print(" ".join(wanted))
    print(f"записано: {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
