"""Kaggle entrypoint: прогнать варианты A-E на одном eval-датасете.

Модель загружается один раз; каждый вариант меняет только output-контракт
промпта. Все сырые ответы, parse status, schema/citation validity и
finish reason сохраняются в results_details.jsonl для аудита.
"""

from __future__ import annotations

import os
import pathlib
import sys
import zipfile

DEFAULT_VARIANTS = "baseline,schema,schema_example,constrained,evidence_pack"


def prepare_root() -> pathlib.Path:
    """Поддержать оба варианта датасета: распакованный и zip."""
    direct = next(pathlib.Path("/kaggle/input").rglob("eval/kaggle_eval.py"), None)
    if direct is not None:
        return direct.parents[1]
    bundle = next(pathlib.Path("/kaggle/input").rglob("eval_bundle.zip"), None)
    if bundle is None:
        bundle = next(pathlib.Path("/kaggle/input").rglob("*.zip"), None)
    if bundle is None:
        raise FileNotFoundError("eval/kaggle_eval.py or eval_bundle.zip not found")
    root = pathlib.Path("/kaggle/working/eval_bundle")
    if not (root / "eval" / "kaggle_eval.py").exists():
        root.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(bundle) as archive:
            archive.extractall(root)
    return root


root = prepare_root()
sys.path.insert(0, str(root))
sys.path.insert(0, str(root / "eval"))

from kaggle_eval import main

out_dir = pathlib.Path(os.environ.get("V15_OUT_DIR", "/kaggle/working/v15"))
variants = os.environ.get("V15_VARIANTS", DEFAULT_VARIANTS)
arms = os.environ.get("V15_ARMS", "drtulu_lora")

raise SystemExit(
    main(
        [
            "--dataset-dir",
            str(root),
            "--out-dir",
            str(out_dir),
            "--variants",
            variants,
            "--arms",
            arms,
        ]
    )
)
