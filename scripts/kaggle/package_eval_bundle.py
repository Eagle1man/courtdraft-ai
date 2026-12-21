"""Заменить адаптер внутри eval-бандла, сохранив остальные файлы.

Бандл — zip с каталогами adapter/, eval/, pilot/, pilot_drtulu/.
Скрипт переписывает только adapter/* и проверяет обязательные записи.

Запуск:
    python scripts/kaggle/package_eval_bundle.py \
        --bundle artifacts/eval_bundle/eval_bundle.zip \
        --adapter artifacts/v6/adapter \
        --out artifacts/eval_upload/eval_bundle.zip
"""

from __future__ import annotations

import argparse
import sys
import zipfile
from pathlib import Path

REQUIRED = (
    "adapter/adapter_config.json",
    "adapter/adapter_model.safetensors",
    "eval/real_generator.py",
    "pilot/norms/norms.jsonl",
    "pilot_drtulu/eval.jsonl",
)
ADAPTER_PREFIX = "adapter/"
SKIP_NAMES = ("optimizer.pt", "trainer_state.json", "training_args.bin", "rng_state.pth")


def replace_adapter(bundle: Path, adapter: Path, out: Path) -> int:
    """Переписать zip: старые adapter/* выбросить, новые добавить."""
    if not bundle.exists():
        raise FileNotFoundError(bundle)
    if not (adapter / "adapter_model.safetensors").exists():
        raise FileNotFoundError(adapter / "adapter_model.safetensors")

    out.parent.mkdir(parents=True, exist_ok=True)
    written = 0
    with zipfile.ZipFile(bundle) as src, zipfile.ZipFile(
        out, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6
    ) as dst:
        for info in src.infolist():
            if info.filename.startswith(ADAPTER_PREFIX):
                continue
            dst.writestr(info, src.read(info.filename))
        for path in sorted(adapter.rglob("*")):
            if not path.is_file() or path.name in SKIP_NAMES:
                continue
            arcname = ADAPTER_PREFIX + path.relative_to(adapter).as_posix()
            dst.write(path, arcname)
            written += 1

    with zipfile.ZipFile(out) as check:
        names = set(check.namelist())
        absent = [rel for rel in REQUIRED if rel not in names]
        if absent:
            raise ValueError("missing in bundle: " + ", ".join(absent))
        if any("\\" in name for name in names):
            raise ValueError("backslashes in archive paths")
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Replace adapter in eval bundle")
    parser.add_argument("--bundle", required=True)
    parser.add_argument("--adapter", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)

    try:
        written = replace_adapter(Path(args.bundle), Path(args.adapter), Path(args.out))
    except (FileNotFoundError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    size_mb = round(Path(args.out).stat().st_size / 1_048_576, 1)
    print(f"ok: {args.out} ({size_mb} MB, adapter files: {written})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
