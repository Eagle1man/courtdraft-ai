"""Заменить ответы-эхо на цитату из документа.

В наборе v5 у 178 записей финальный ``answer`` дословно повторял вопрос
(«Какова цена иска по исковому заявлению?»), хотя citations уже указывали
на нужный документ. Обучение на таких целях учит модель переспрашивать
вместо извлечения факта.

Правим минимально: ответ становится первой цитатой, citations не меняются.
Если цитат нет — строку удаляем: восстановить ответ без источника нельзя.

Запуск:
    python scripts/kaggle/repair_echo_answers.py \
        --src artifacts/v5/dataset_repaired \
        --out artifacts/v5/dataset_final \
        --cases artifacts/eval_bundle/pilot/cases
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from pathlib import Path
from typing import Any

SPLITS = ("train.jsonl", "val.jsonl", "eval.jsonl")
ANSWER_RE = re.compile(r"<answer>\s*(\{.*\})\s*</answer>", re.DOTALL)


def normalize(text: str) -> str:
    """Нормализация для сравнения «ответ == вопрос» и поиска цитаты."""
    value = (text or "").lower().replace("ё", "е")
    value = re.sub(r"[^0-9a-zа-я ]", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def parse_answer(final: str) -> dict[str, Any] | None:
    match = ANSWER_RE.search(final or "")
    if not match:
        return None
    try:
        data = json.loads(match.group(1))
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def render_answer(data: dict[str, Any]) -> str:
    return "<answer>" + json.dumps(data, ensure_ascii=False) + "</answer>"


def load_documents(cases_dir: Path) -> dict[str, dict[str, str]]:
    """case_id -> doc_id -> текст документа."""
    result: dict[str, dict[str, str]] = {}
    if not cases_dir.is_dir():
        return result
    for path in cases_dir.glob("*.json"):
        try:
            case = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        case_id = str(case.get("case_id") or path.stem)
        docs = {
            str(doc.get("doc_id") or ""): str(doc.get("text") or "")
            for doc in case.get("docs") or []
        }
        result[case_id] = docs
    return result


def _quote_present(quote: str, text: str) -> bool:
    needle = normalize(quote)
    return bool(needle) and needle in normalize(text)


def repair_row(
    row: dict[str, Any], documents: dict[str, dict[str, str]]
) -> tuple[str, str]:
    """Вернуть (статус, причина): replaced / dropped / ok / invalid."""
    messages = row.get("messages") or []
    user = next((str(m.get("content") or "") for m in messages if m.get("role") == "user"), "")
    final_index = next(
        (i for i in range(len(messages) - 1, -1, -1) if messages[i].get("role") == "assistant"),
        None,
    )
    if final_index is None:
        return "invalid", "no assistant message"
    final = str(messages[final_index].get("content") or "")
    data = parse_answer(final)
    if data is None:
        return "invalid", "answer is not JSON"
    answer = str(data.get("answer") or "")
    if not normalize(answer) or normalize(answer) != normalize(user):
        return "ok", ""

    citations = data.get("citations") or []
    first = citations[0] if citations and isinstance(citations[0], dict) else None
    quote = str((first or {}).get("quote") or "").strip()
    if not quote:
        return "dropped", "echo without citation"

    docs = documents.get(str(row.get("case_id") or ""), {})
    doc_id = str((first or {}).get("doc_id") or "")
    text = docs.get(doc_id, "")
    if text and not _quote_present(quote, text):
        return "invalid", f"quote not found in {doc_id}"

    data["answer"] = quote
    messages[final_index]["content"] = render_answer(data)
    row["messages"] = messages
    return "replaced", ""


def repair_split(
    src: Path, dst: Path, name: str, documents: dict[str, dict[str, str]]
) -> dict[str, Any]:
    rows = [
        json.loads(line)
        for line in (src / name).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    kept: list[dict[str, Any]] = []
    stats = {"rows": len(rows), "replaced": 0, "dropped": 0, "invalid": 0}
    tasks: dict[str, int] = {}
    for row in rows:
        status, reason = repair_row(row, documents)
        if status == "invalid":
            raise ValueError(f"{name}:{row.get('id')}: {reason}")
        if status == "dropped":
            stats["dropped"] += 1
            continue
        if status == "replaced":
            stats["replaced"] += 1
            task = str(row.get("task") or "")
            tasks[task] = tasks.get(task, 0) + 1
        kept.append(row)
    lines = "\n".join(json.dumps(row, ensure_ascii=False) for row in kept) + "\n"
    (dst / name).write_text(lines, encoding="utf-8")
    stats["kept"] = len(kept)
    stats["by_task"] = tasks
    return stats


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Replace echo answers with quotes")
    parser.add_argument("--src", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--cases", default="", help="directory with case JSON files")
    args = parser.parse_args(argv)

    src = Path(args.src)
    dst = Path(args.out)
    if not src.is_dir():
        print(f"no such directory: {src}", file=sys.stderr)
        return 1
    dst.mkdir(parents=True, exist_ok=True)
    documents = load_documents(Path(args.cases)) if args.cases else {}

    for name in SPLITS:
        if not (src / name).exists():
            continue
        stats = repair_split(src, dst, name, documents)
        print(
            f"{name}: rows={stats['rows']} replaced={stats['replaced']} "
            f"dropped={stats['dropped']} kept={stats['kept']} "
            f"by_task={stats['by_task']}"
        )
    for leftover in sorted(src.iterdir()):
        if leftover.is_file() and leftover.name not in SPLITS:
            shutil.copy2(leftover, dst / leftover.name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
