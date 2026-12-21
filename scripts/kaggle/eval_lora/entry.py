"""Kaggle entrypoint: оценить LoRA-адаптер из eval-бандла."""

from __future__ import annotations

import pathlib
import sys
import zipfile


def prepare_root() -> pathlib.Path:
    """Поддержать оба варианта датасета: распакованный и zip."""
    direct = next(pathlib.Path("/kaggle/input").rglob("eval/kaggle_eval.py"), None)
    if direct is not None:
        return direct.parents[1]
    bundle = next(pathlib.Path("/kaggle/input").rglob("eval_bundle.zip"), None)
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

raise SystemExit(
    main(
        [
            "--dataset-dir",
            str(root),
            "--adapter",
            str(root / "adapter"),
            "--arms",
            "drtulu_lora",
            "--max-new-tokens",
            "512",
            "--max-steps",
            "6",
            "--out-dir",
            "/kaggle/working",
        ]
    )
)
