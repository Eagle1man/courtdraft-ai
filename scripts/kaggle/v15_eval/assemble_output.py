"""Собрать v15_summary.json и недостающие results_details.jsonl из results.json.

Зачем: `kaggle kernels output` может оборваться на середине (нестабильный
kaggleusercontent), оставив часть вариантов без `results_details.jsonl` и без
итогового `v15_summary.json`. Но каждый `results.json` содержит и `arms`
(агрегаты), и `details` (все записи). Поэтому вывод ядра восстанавливается
локально без повторного скачивания и без потери данных.

Формат входа:
    <root>/v15_<variant>/results.json

Формат выхода:
    <root>/v15_summary.json                    {"runs": {variant: {"arms": ...}}}
    <root>/v15_<variant>/results_details.jsonl (если файла нет или --force)
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


class AssembleError(ValueError):
    """Некорректный или неполный вывод ядра."""


def load_results(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise AssembleError(f"нет файла результатов: {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        raise AssembleError(f"битый JSON в {path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise AssembleError(f"{path}: ожидался JSON-объект")
    if not isinstance(payload.get("arms"), dict) or not payload["arms"]:
        raise AssembleError(f"{path}: отсутствует непустой 'arms'")
    if not isinstance(payload.get("details"), list) or not payload["details"]:
        raise AssembleError(f"{path}: отсутствует непустой 'details'")
    return payload


def variant_from_dir(path: Path) -> str:
    name = path.name
    if not name.startswith("v15_") or len(name) <= len("v15_"):
        raise AssembleError(f"каталог варианта должен называться v15_<variant>: {path}")
    return name[len("v15_") :]


def assemble(root: Path, *, force: bool = False) -> dict[str, Any]:
    variant_dirs = sorted(
        path for path in root.iterdir() if path.is_dir() and path.name.startswith("v15_")
    )
    if not variant_dirs:
        raise AssembleError(f"в {root} нет каталогов v15_<variant>")

    runs: dict[str, Any] = {}
    written_details: list[str] = []
    for variant_dir in variant_dirs:
        variant = variant_from_dir(variant_dir)
        results_path = variant_dir / "results.json"
        payload = load_results(results_path)
        runs[variant] = {"arms": payload["arms"], "details_path": str(results_path)}

        details_path = variant_dir / "results_details.jsonl"
        if force or not details_path.exists():
            with details_path.open("w", encoding="utf-8", newline="\n") as handle:
                for record in payload["details"]:
                    handle.write(json.dumps(record, ensure_ascii=False) + "\n")
            written_details.append(str(details_path))

    summary_path = root / "v15_summary.json"
    summary = {"runs": runs, "assembled_from": "results.json"}
    summary_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return {
        "summary": str(summary_path),
        "variants": sorted(runs),
        "written_details": written_details,
    }


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Собрать вывод v15 из results.json")
    parser.add_argument("--root", required=True, help="Каталог с v15_<variant>/results.json")
    parser.add_argument("--force", action="store_true", help="Перезаписать results_details.jsonl")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    try:
        report = assemble(Path(args.root), force=args.force)
    except (AssembleError, OSError) as exc:
        print(f"error: {exc}")
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
