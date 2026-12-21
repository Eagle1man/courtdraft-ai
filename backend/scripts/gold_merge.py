"""Слияние экспортов одной разметки.

Зачем. Разметка идёт частями: основное дело, потом добор карточек без типа,
потом переразметка испорченных. Каждый такой проход даёт свой экспорт, и
собирать их руками в редакторе — верный способ потерять ответы.

Правило простое: **более поздний файл побеждает** по номеру карточки.
Карточки, которых нет во входе дела, отбрасываются: после пересборки
материала номера могли сдвинуться, и такой ответ уже относится не туда.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ID_KEYS = ("item_id", "pair_id")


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


def _id_key(payload: dict[str, object]) -> str:
    answers = payload.get("answers")
    first = answers[0] if isinstance(answers, list) and answers else None
    if isinstance(first, dict):
        for key in ID_KEYS:
            if key in first:
                return key
    return "item_id"


def _answers(payload: dict[str, object], label: str) -> list[dict[str, object]]:
    answers = payload.get("answers")
    if not isinstance(answers, list):
        raise ValueError(f"{label}: нет списка answers")
    result: list[dict[str, object]] = []
    for index, answer in enumerate(answers):
        if not isinstance(answer, dict):
            raise ValueError(f"{label}: ответ {index} — не объект")
        result.append(answer)
    return result


def merge_exports(
    base: dict[str, object],
    additions: list[dict[str, object]],
    known_ids: set[str] | None = None,
) -> tuple[dict[str, object], dict[str, object]]:
    """Склеить экспорты: поздние ответы заменяют ранние по номеру карточки."""
    key = _id_key(base)
    merged: dict[str, dict[str, object]] = {}
    order: list[str] = []

    def take(payload: dict[str, object], label: str) -> set[str]:
        seen: set[str] = set()
        for answer in _answers(payload, label):
            answer_id = str(answer.get(key) or "").strip()
            if not answer_id:
                raise ValueError(f"{label}: ответ без {key}")
            if answer_id not in merged:
                order.append(answer_id)
            merged[answer_id] = answer
            seen.add(answer_id)
        return seen

    replaced = take(base, "base")
    overwritten: set[str] = set()
    for index, payload in enumerate(additions, 1):
        incoming = take(payload, f"add-{index}")
        overwritten |= incoming & replaced
        replaced |= incoming

    dropped: list[str] = []
    if known_ids is not None:
        for answer_id in list(merged):
            if answer_id not in known_ids:
                dropped.append(answer_id)
                del merged[answer_id]
                order.remove(answer_id)

    result = {
        "schema": base.get("schema", "gold-v1"),
        "task": base.get("task", "facts"),
        "annotator": base.get("annotator", ""),
        "exported_at": max(
            str(payload.get("exported_at", "")) for payload in [base, *additions]
        ),
        "answers": [merged[answer_id] for answer_id in order],
    }
    report = {
        "key": key,
        "total": len(result["answers"]),
        "base": len(_answers(base, "base")),
        "replaced": sorted(overwritten),
        "dropped": dropped,
    }
    return result, report


def _known_ids(input_path: Path) -> set[str]:
    source = load_json(input_path)
    items = source.get("items")
    if not isinstance(items, list):
        raise ValueError(f"во входе нет списка items: {input_path}")
    key = "item_id" if items and "item_id" in items[0] else "pair_id"
    return {str(item.get(key)) for item in items if isinstance(item, dict) and item.get(key)}


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    parser = argparse.ArgumentParser(description="Слить экспорты разметки в один")
    parser.add_argument("--base", required=True, type=Path, help="Основной экспорт")
    parser.add_argument(
        "--add", action="append", default=[], type=Path, help="Дополнительный экспорт"
    )
    parser.add_argument("--input", type=Path, default=None, help="input-facts.json дела")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)

    try:
        base = load_json(args.base)
        additions = [load_json(path) for path in args.add]
        known = _known_ids(args.input) if args.input else None
        merged, report = merge_exports(base, additions, known)
    except ValueError as error:
        print(f"не слито: {error}")
        return 1

    for answer in merged["answers"]:
        if answer.get("decision") == "FACT" and not str(answer.get("fact_type") or "").strip():
            print(f"внимание: {answer.get(report['key'])} — «Да» без типа")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"ответов: {report['total']} (в основном: {report['base']})")
    print(f"перезаписано карточек: {len(report['replaced'])}")
    if report["dropped"]:
        print(f"отброшено (нет во входе дела): {', '.join(report['dropped'][:10])}")
    print(f"записано: {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
