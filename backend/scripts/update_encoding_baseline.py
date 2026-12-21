"""Пересобрать baseline исторических повреждений кириллицы.

Запускать только после осознанной проверки, что новые повреждения исправлены:
baseline — список известного долга, а не разрешение писать с потерей текста.

    python scripts/update_encoding_baseline.py            # показать изменения
    python scripts/update_encoding_baseline.py --write    # записать baseline
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASELINE = ROOT / "backend" / "tests" / "data" / "encoding_debt.json"

SUFFIXES = {".py", ".md", ".json", ".jsonl", ".js", ".html", ".css", ".txt"}
EXCLUDED_PREFIXES = ("artifacts/", "data/cases/", "data/runs/", "exchange/")
EXCLUDED_FILES = {"docs/FULL_SOURCE_CODE.md"}
QUESTION_RUN = re.compile(r"\?{5,}")


def tracked_files() -> list[str]:
    result = subprocess.run(
        ["git", "ls-files"],  # noqa: S607 - git берётся из PATH, путь зависит от машины
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    if result.returncode != 0:
        raise SystemExit("git недоступен: не удалось получить список файлов")
    return result.stdout.splitlines()


def should_scan(rel: str) -> bool:
    if Path(rel).suffix not in SUFFIXES:
        return False
    if rel in EXCLUDED_FILES:
        return False
    return not rel.startswith(EXCLUDED_PREFIXES)


def scan() -> dict[str, dict[str, int]]:
    found: dict[str, dict[str, int]] = {}
    for rel in tracked_files():
        if not should_scan(rel):
            continue
        try:
            text = (ROOT / rel).read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        q3 = len(QUESTION_RUN.findall(text))
        fffd = text.count("\ufffd")
        if q3 or fffd:
            found[rel] = {"q3": q3, "fffd": fffd}
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description="Baseline повреждений кириллицы")
    parser.add_argument("--write", action="store_true", help="записать baseline")
    args = parser.parse_args()

    current = scan()
    previous: dict[str, dict[str, int]] = {}
    if BASELINE.is_file():
        previous = json.loads(BASELINE.read_text(encoding="utf-8")).get("files", {})

    added = sorted(set(current) - set(previous))
    removed = sorted(set(previous) - set(current))
    print(f"файлов с повреждениями: {len(current)} (было {len(previous)})")
    for rel in added:
        print(f"+ {rel}: {current[rel]}")
    for rel in removed:
        print(f"- {rel} (исправлен)")

    if not args.write:
        print("baseline не изменён. Для записи: --write")
        return 0 if not added else 3

    primary = {
        rel: counts
        for rel, counts in current.items()
        if not rel.startswith(("analysis/", "docs/evaluation/", "scripts/kaggle/"))
    }
    legacy = {rel: counts for rel, counts in current.items() if rel not in primary}
    payload = {
        "schema": "courtdraft-encoding-debt/v1",
        "note": (
            "Исторические файлы с потерей кириллицы. Список только сокращается: "
            "исправленный файл удаляется отсюда отдельным коммитом."
        ),
        "files": {**dict(sorted(primary.items())), **dict(sorted(legacy.items()))},
    }
    BASELINE.parent.mkdir(parents=True, exist_ok=True)
    BASELINE.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(f"записано: {BASELINE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
