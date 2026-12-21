"""Kaggle entrypoint: обучить LoRA на текущей версии датасета."""

from __future__ import annotations

import importlib.metadata
import os
import subprocess
import sys
from pathlib import Path

MIN_BITSANDBYTES = (0, 46, 1)
SEQ_LEN = "2048"


def _version_tuple(value: str) -> tuple[int, ...]:
    parts: list[int] = []
    for chunk in value.split(".")[:3]:
        digits = "".join(ch for ch in chunk if ch.isdigit())
        parts.append(int(digits or 0))
    return tuple(parts)


def ensure_bitsandbytes() -> None:
    """Образ Kaggle иногда приходит со старым bitsandbytes.

    Квантизация 4-bit требует >=0.46.1; без проверки обучение падает
    ещё до загрузки весов.
    """
    try:
        current = importlib.metadata.version("bitsandbytes")
    except importlib.metadata.PackageNotFoundError:
        current = "0"
    if _version_tuple(current) >= MIN_BITSANDBYTES:
        print(f"bitsandbytes: {current}", flush=True)
        return
    print(f"bitsandbytes {current} too old, installing >=0.46.1", flush=True)
    subprocess.run(
        [sys.executable, "-m", "pip", "install", "-q", "-U", "bitsandbytes>=0.46.1"],
        check=True,
    )



def dataset_root() -> Path:
    script = next(Path("/kaggle/input").rglob("train_qlora.py"), None)
    if script is None:
        raise FileNotFoundError("train_qlora.py not found in /kaggle/input")
    return script.parent


def main() -> int:
    ensure_bitsandbytes()
    root = dataset_root()
    config = root / "qlora_config.json"
    command = [
        sys.executable,
        str(root / "train_qlora.py"),
        "--train",
        str(root / "train.jsonl"),
        "--val",
        str(root / "val.jsonl"),
        "--output",
        "/kaggle/working/adapter",
        "--seq-len",
        SEQ_LEN,
    ]
    if config.exists():
        command.extend(["--config", str(config)])
    print("running:", " ".join(command), flush=True)
    # Kaggle иногда выдаёт GPU 16 ГБ: без этого CUDA-аллокатор
    # фрагментируется и падает на первом же шаге.
    env = os.environ.copy()
    env["PYTORCH_CUDA_ALLOC_CONF"] = "expandable_segments:True"
    return subprocess.run(command, check=False, env=env).returncode


if __name__ == "__main__":
    raise SystemExit(main())
