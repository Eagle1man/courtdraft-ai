"""Собрать датасет с кодом для GPU-прогона оценки на Kaggle.

Кладёт в каталог сборки `courtdraft-backend.tar.gz` (только `backend/app` и
`backend/scripts`, без данных, `.env` и кэшей) и `dataset-metadata.json`.
Ядро (`run.py` + `kernel-metadata.json`) лежит рядом и пушится как есть.

Запуск:
    python scripts/kaggle/gpu_eval/package.py --out artifacts/kaggle
    kaggle datasets create -p artifacts/kaggle/code --dir-mode zip
    kaggle kernels push -p scripts/kaggle/gpu_eval
"""
from __future__ import annotations

import argparse
import json
import tarfile
from pathlib import Path

KERNEL = Path(__file__).resolve().parent
DEFAULT_REPO = KERNEL.parents[2]
CODE_DATASET_ID = "orel1986/courtdraft-eval-code"


def build_archive(repo: Path, target: Path) -> int:
    """Упаковать Python-исходники; возвращает число файлов."""
    files = 0
    with tarfile.open(target, "w:gz") as tar:
        for package in ("app", "scripts"):
            root = repo / "backend" / package
            for path in sorted(root.rglob("*.py")):
                if "__pycache__" in path.parts:
                    continue
                arcname = Path("backend") / path.relative_to(repo / "backend")
                tar.add(path, arcname=arcname.as_posix())
                files += 1
    return files


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=DEFAULT_REPO)
    parser.add_argument("--out", type=Path, default=Path("artifacts/kaggle"))
    args = parser.parse_args()

    code_dir = args.out / "code"
    code_dir.mkdir(parents=True, exist_ok=True)
    archive = code_dir / "courtdraft-backend.tar.gz"
    files = build_archive(args.repo, archive)

    metadata = {
        "title": "courtdraft eval code",
        "id": CODE_DATASET_ID,
        "licenses": [{"name": "other"}],
        "isPrivate": True,
    }
    (code_dir / "dataset-metadata.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    print(f"файлов: {files}, архив: {archive} ({archive.stat().st_size} байт)")
    print(f"датасет: {code_dir}")
    print()
    print("дальше:")
    print(f"  kaggle datasets create -p {code_dir} --dir-mode zip")
    print(f"  kaggle kernels push -p {KERNEL}")
    print("  kaggle kernels status orel1986/courtdraft-eval-gpu")
    print("  kaggle kernels output orel1986/courtdraft-eval-gpu -p artifacts/kaggle/out")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
