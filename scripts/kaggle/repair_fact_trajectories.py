"""Починить траектории fact-вопросов, где осталась заглушка поиска.

При переформулировке вопросов v5 в tool-call попал плейсхолдер
``search("обстоятельство делу")``. Модель выучила его как обязательное
действие и на eval цитировала саму фразу вместо факта из документа.
Вопросы этих записей уже называют конкретный документ, поэтому шаг
бессмысленного поиска удаляется: остаётся ``browse`` нужного документа
и прежний финальный ответ с цитатой.

Запуск:
    python scripts/kaggle/repair_fact_trajectories.py \
        --src artifacts/v5/dataset \
        --out artifacts/v5/dataset_repaired
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path
from typing import Any

PLACEHOLDER_QUERY = "обстоятельство делу"
SPLITS = ("train.jsonl", "val.jsonl", "eval.jsonl")


def _call_query(call: dict[str, Any]) -> str:
    """Достать query из tool_call в формате OpenAI или плоском."""
    function = call.get("function") or {}
    arguments = function.get("arguments")
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except json.JSONDecodeError:
            return ""
    if not isinstance(arguments, dict):
        arguments = call.get("arguments")
    if isinstance(arguments, dict):
        return str(arguments.get("query") or "")
    return ""


def _is_placeholder_call(call: dict[str, Any]) -> bool:
    return PLACEHOLDER_QUERY in _call_query(call).lower()


def repair_messages(messages: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """Убрать шаги поиска с заглушкой вместе с их результатами."""
    result: list[dict[str, Any]] = []
    removed = 0
    index = 0
    while index < len(messages):
        message = messages[index]
        calls = message.get("tool_calls") or []
        if message.get("role") == "assistant" and calls and all(
            _is_placeholder_call(call) for call in calls
        ):
            index += 1
            while index < len(messages) and messages[index].get("role") == "tool":
                index += 1
            removed += 1
            continue
        result.append(message)
        index += 1
    return result, removed


def repair_row(row: dict[str, Any]) -> int:
    messages, removed = repair_messages(list(row.get("messages") or []))
    if not removed:
        return 0
    row["messages"] = messages
    meta = row.get("meta")
    if isinstance(meta, dict):
        steps = meta.get("tool_calls")
        if isinstance(steps, int) and steps > 0:
            meta["tool_calls"] = max(1, steps - removed)
    return removed


def validate_row(row: dict[str, Any]) -> list[str]:
    """Проверить, что траектория осталась целой и без заглушки."""
    problems: list[str] = []
    blob = json.dumps(row, ensure_ascii=False).lower()
    if PLACEHOLDER_QUERY in blob:
        problems.append("placeholder still present")
    messages = row.get("messages") or []
    roles = [message.get("role") for message in messages]
    if not roles or roles[0] != "system":
        problems.append("missing system message")
    if "user" not in roles:
        problems.append("missing user message")
    if roles[-1] != "assistant":
        problems.append("last message is not assistant")
    if "tool" not in roles:
        problems.append("no tool result left")
    return problems


def repair_split(src: Path, dst: Path, name: str) -> dict[str, int]:
    rows = [
        json.loads(line)
        for line in (src / name).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    repaired = removed_total = 0
    for row in rows:
        removed = repair_row(row)
        if removed:
            repaired += 1
            removed_total += removed
        problems = validate_row(row)
        if problems:
            raise ValueError(f"{name}:{row.get('id')}: {', '.join(problems)}")
    lines = "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n"
    (dst / name).write_text(lines, encoding="utf-8")
    return {"rows": len(rows), "repaired": repaired, "removed_steps": removed_total}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Repair placeholder search calls")
    parser.add_argument("--src", required=True, help="source dataset directory")
    parser.add_argument("--out", required=True, help="output dataset directory")
    args = parser.parse_args(argv)

    src = Path(args.src)
    dst = Path(args.out)
    if not src.is_dir():
        print(f"no such directory: {src}", file=sys.stderr)
        return 1
    dst.mkdir(parents=True, exist_ok=True)

    for name in SPLITS:
        path = src / name
        if not path.exists():
            continue
        stats = repair_split(src, dst, name)
        print(f"{name}: rows={stats['rows']} repaired={stats['repaired']} "
              f"removed_steps={stats['removed_steps']}")

    for leftover in sorted(src.iterdir()):
        if leftover.is_file() and leftover.name not in SPLITS:
            shutil.copy2(leftover, dst / leftover.name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
