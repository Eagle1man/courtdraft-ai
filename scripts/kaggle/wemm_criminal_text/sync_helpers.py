"""Синхронизирует вшитые helper-файлы внутри ``kaggle_kernel/run_kernel.py``.

Kaggle принимает один файл кода, поэтому ``build_pairs.py``, ``eval_retrieval.py``
и ``train_lora.py`` лежат внутри ``run_kernel.py`` в словаре ``_HELPERS``.
Держать их копии вручную — источник расхождений (так и случилось: в ядро
уехала устаревшая версия eval-скрипта). Скрипт перегенерирует блок из
исходников и не трогает остальной код.

Запуск::

    python scripts/kaggle/wemm_criminal_text/sync_helpers.py
    python scripts/kaggle/wemm_criminal_text/sync_helpers.py --check
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
KERNEL = HERE / "kaggle_kernel" / "run_kernel.py"
HELPERS = ("build_pairs.py", "eval_retrieval.py", "train_lora.py")
BLOCK_RE = re.compile(
    r"^_HELPERS = \{.*?(?=\n\n\ndef _materialize_helpers)", re.DOTALL | re.MULTILINE
)


def _render() -> str:
    parts = ["_HELPERS = {\n"]
    for name in HELPERS:
        content = (HERE / name).read_text(encoding="utf-8")
        # Синтаксис проверяется до вшивания: в Kernel уезжает текст, а не файл,
        # и ошибка отступа всплывает уже в чужом окружении (так и случилось).
        ast.parse(content, filename=name)
        parts.append(f"    {json.dumps(name)}: {json.dumps(content, ensure_ascii=False)},\n")
    parts.append("}\n")
    return "".join(parts)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="только проверить расхождение")
    args = parser.parse_args()

    text = KERNEL.read_text(encoding="utf-8")
    match = BLOCK_RE.search(text)
    if match is None:
        print("не найден блок _HELPERS в run_kernel.py")
        return 2

    fresh = _render()
    if match.group(0) == fresh:
        print("helper-файлы совпадают с исходниками")
        return 0
    if args.check:
        print("расхождение: run_kernel.py содержит устаревшие копии helper-файлов")
        return 1

    KERNEL.write_text(text[: match.start()] + fresh + text[match.end() :], encoding="utf-8", newline="\n")
    print(f"обновлены helper-файлы в {KERNEL.name}: {', '.join(HELPERS)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
