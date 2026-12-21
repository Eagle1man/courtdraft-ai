"""Переписывает промпты draft-задач в eval JSONL, чтобы модель не отказывалась целиком.

Добавляет в draft-записи явную рамку «частичный проект» в system и user сообщения.
Остальные записи не меняются. Повторный запуск не дублирует вставки.

Пример:
    python scripts/kaggle/patch_draft_prompts.py --src eval.jsonl --out eval_patched.jsonl
    python scripts/kaggle/patch_draft_prompts.py --src eval.jsonl --out eval_patched.jsonl --dry-run
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

SYSTEM_ADDENDUM = (
    "Ты готовишь ПРОЕКТ судебного решения. Это не проверка утверждения и не "
    "готовый судебный акт. Не выдумывай факты, доказательства, нормы права, "
    "судебную практику, номера, даты, ID или страницы. Используй только то, что "
    "подтверждено материалами дела. Каждый существенный факт или вывод — с "
    "источником (doc_id) и дословной цитатой из документа; те же дословные "
    "предложения помещай в citations.quote. Числа и даты не пересказывай. Если "
    "подтверждения нет, не утверждай как факт: напиши «ТРЕБУЕТ ПРОВЕРКИ "
    "СПЕЦИАЛИСТОМ», укажи gap и поставь needs_review=true. При нехватке данных "
    "верни частичный проект, но не заполняй пробелы догадками."
)

USER_ADDENDUM = (
    "Верни частичный проект даже при неполных материалах. В установительной части "
    "отрази, что именно просит истец: предмет и сумму требования, а также позиции "
    "сторон из протокола, в том числе отказ от иска, признание, неявку. Используй "
    "дословные предложения из материалов дела: скопируй подтверждённое "
    "предложение-факт в answer и в citations.quote, добавив doc_id. Не "
    "отказывайся от всей задачи целиком и не заменяй проект общей фразой об "
    "отсутствии подтверждений. Если для конкретного пункта нет подтверждения в "
    "материалах, не подбирай похожую цитату и не делай вывод: укажи пункт в gaps, "
    "поставь needs_review=true и напиши «ТРЕБУЕТ ПРОВЕРКИ СПЕЦИАЛИСТОМ»."
)

DRAFT_TASK = "draft"


class PatchError(ValueError):
    """Ошибка формата или валидации eval JSONL."""


def _append_if_missing(content: str, addendum: str) -> tuple[str, bool]:
    if addendum in content:
        return content, False
    separator = "" if not content or content.endswith("\n") else "\n"
    return content + separator + addendum, True


def patch_messages(messages: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], bool]:
    """Добавляет рамку в первое system и первое user сообщение.

    Возвращает (messages, changed). Исходный список не мутируется.
    """
    if not isinstance(messages, list):
        raise PatchError("messages must be a list")

    patched: list[dict[str, Any]] = []
    changed = False
    system_patched = False
    user_patched = False

    for message in messages:
        if not isinstance(message, dict):
            raise PatchError("each message must be an object")
        role = message.get("role")
        content = message.get("content")

        if role == "system" and not system_patched and isinstance(content, str):
            new_content, did_change = _append_if_missing(content, SYSTEM_ADDENDUM)
            if did_change:
                new_message = dict(message)
                new_message["content"] = new_content
                patched.append(new_message)
                changed = True
            else:
                patched.append(message)
            system_patched = True
            continue

        if role == "user" and not user_patched and isinstance(content, str):
            new_content, did_change = _append_if_missing(content, USER_ADDENDUM)
            if did_change:
                new_message = dict(message)
                new_message["content"] = new_content
                patched.append(new_message)
                changed = True
            else:
                patched.append(message)
            user_patched = True
            continue

        patched.append(message)

    return patched, changed


def patch_record(record: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """Патчит draft-запись. Не-draft возвращает как есть."""
    if not isinstance(record, dict):
        raise PatchError("record must be an object")
    if record.get("task") != DRAFT_TASK:
        return record, False

    messages = record.get("messages")
    if messages is None:
        raise PatchError(f"draft record {record.get('id')!r} has no messages")

    new_messages, changed = patch_messages(messages)
    if not changed:
        return record, False

    new_record = dict(record)
    new_record["messages"] = new_messages
    return new_record, True


def _load_jsonl_lines(src: Path) -> list[str]:
    try:
        # utf-8-sig: tolerate BOM from Windows tools.
        text = src.read_text(encoding="utf-8-sig")
    except FileNotFoundError as exc:
        raise PatchError(f"input file not found: {src}") from exc
    except OSError as exc:
        raise PatchError(f"cannot read input file: {src}: {exc}") from exc

    # Keep non-empty logical lines; preserve content without trailing line endings.
    lines = text.splitlines()
    # Drop a single trailing empty line produced by final newline.
    if lines and lines[-1] == "":
        lines = lines[:-1]
    return lines


def _parse_record(line: str, line_no: int) -> dict[str, Any]:
    try:
        obj = json.loads(line)
    except json.JSONDecodeError as exc:
        raise PatchError(f"invalid JSONL at line {line_no}: {exc.msg}") from exc
    if not isinstance(obj, dict):
        raise PatchError(f"JSONL record at line {line_no} must be an object")
    return obj


def process_jsonl(src: Path, out: Path, *, dry_run: bool = False) -> dict[str, int]:
    """Читает JSONL, патчит draft-записи, записывает результат.

    Возвращает статистику: total, draft, patched, unchanged.
    """
    lines = _load_jsonl_lines(src)
    total = len(lines)
    draft_count = 0
    patched_count = 0
    output_lines: list[str] = []
    seen_ids: set[str] = set()

    for line_no, line in enumerate(lines, start=1):
        record = _parse_record(line, line_no)

        record_id = record.get("id")
        if not isinstance(record_id, str) or not record_id:
            raise PatchError(f"record at line {line_no} has missing/invalid id")
        if record_id in seen_ids:
            raise PatchError(f"duplicate id at line {line_no}: {record_id}")
        seen_ids.add(record_id)

        if record.get("task") == DRAFT_TASK:
            draft_count += 1
            new_record, changed = patch_record(record)
            if changed:
                patched_count += 1
                output_lines.append(json.dumps(new_record, ensure_ascii=False))
            else:
                # Уже пропатчено: сохраняем исходную строку, чтобы не менять
                # порядок ключей и не создавать лишний diff.
                output_lines.append(line)
        else:
            output_lines.append(line)

    # Validation on the would-be output.
    _validate_output(output_lines, expected_total=total, expected_draft=draft_count)

    if not dry_run:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("\n".join(output_lines) + "\n", encoding="utf-8")
        # Post-write verification.
        written_lines = _load_jsonl_lines(out)
        _validate_output(written_lines, expected_total=total, expected_draft=draft_count)

    return {
        "total": total,
        "draft": draft_count,
        "patched": patched_count,
        "unchanged": total - patched_count,
    }


def _validate_output(lines: list[str], *, expected_total: int, expected_draft: int) -> None:
    if len(lines) != expected_total:
        raise PatchError(
            f"line count mismatch: expected {expected_total}, got {len(lines)}"
        )

    seen_ids: set[str] = set()
    draft_seen = 0
    for line_no, line in enumerate(lines, start=1):
        record = _parse_record(line, line_no)
        record_id = record.get("id")
        if not isinstance(record_id, str) or not record_id:
            raise PatchError(f"output record at line {line_no} has missing/invalid id")
        if record_id in seen_ids:
            raise PatchError(f"duplicate id in output at line {line_no}: {record_id}")
        seen_ids.add(record_id)

        if record.get("task") == DRAFT_TASK:
            draft_seen += 1
            _assert_draft_has_markers(record, line_no)

    if draft_seen != expected_draft:
        raise PatchError(
            f"draft count mismatch: expected {expected_draft}, got {draft_seen}"
        )


def _assert_draft_has_markers(record: dict[str, Any], line_no: int) -> None:
    messages = record.get("messages")
    if not isinstance(messages, list):
        raise PatchError(f"draft record at line {line_no} has invalid messages")

    system_ok = False
    user_ok = False
    for message in messages:
        if not isinstance(message, dict):
            continue
        role = message.get("role")
        content = message.get("content")
        if not isinstance(content, str):
            continue
        if role == "system" and SYSTEM_ADDENDUM in content:
            system_ok = True
        if role == "user" and USER_ADDENDUM in content:
            user_ok = True

    if not system_ok:
        raise PatchError(f"draft record at line {line_no} missing system addendum")
    if not user_ok:
        raise PatchError(f"draft record at line {line_no} missing user addendum")


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Patch draft prompts in eval JSONL to request partial project output."
    )
    parser.add_argument("--src", required=True, help="Source eval JSONL path")
    parser.add_argument("--out", required=True, help="Output JSONL path")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate and report changes without writing output file",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    src = Path(args.src)
    out = Path(args.out)

    try:
        stats = process_jsonl(src, out, dry_run=args.dry_run)
    except PatchError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    mode = "dry-run" if args.dry_run else "written"
    print(
        f"ok: {mode} total={stats['total']} draft={stats['draft']} "
        f"patched={stats['patched']} unchanged={stats['unchanged']} out={out}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
