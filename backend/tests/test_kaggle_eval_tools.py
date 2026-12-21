"""Инструменты Kaggle: сравнение eval и пересборка бандла."""

from __future__ import annotations

import json
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "kaggle"))

from compare_evals import compare  # noqa: E402
from package_eval_bundle import replace_adapter  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "kaggle" / "train_expanded"))

from entry import _version_tuple  # noqa: E402


def test_version_tuple_compares_bitsandbytes() -> None:
    assert _version_tuple("0.46.1") >= (0, 46, 1)
    assert _version_tuple("0.45.5") < (0, 46, 1)
    assert _version_tuple("0.48.0.dev0") >= (0, 46, 1)


def _zip(path: Path, entries: dict[str, str]) -> None:
    with zipfile.ZipFile(path, "w") as archive:
        for name, content in entries.items():
            archive.writestr(name, content)


def test_adapter_is_replaced_and_other_files_kept(tmp_path: Path) -> None:
    bundle = tmp_path / "bundle.zip"
    _zip(
        bundle,
        {
            "adapter/adapter_config.json": "old",
            "adapter/adapter_model.safetensors": "old",
            "eval/real_generator.py": "eval-src",
            "pilot/norms/norms.jsonl": "norms",
            "pilot_drtulu/eval.jsonl": "questions",
        },
    )
    adapter = tmp_path / "adapter"
    adapter.mkdir()
    (adapter / "adapter_config.json").write_text("new", encoding="utf-8")
    (adapter / "adapter_model.safetensors").write_text("weights", encoding="utf-8")
    (adapter / "optimizer.pt").write_text("skip", encoding="utf-8")

    out = tmp_path / "out.zip"
    written = replace_adapter(bundle, adapter, out)

    assert written == 2
    with zipfile.ZipFile(out) as archive:
        names = set(archive.namelist())
        assert archive.read("adapter/adapter_config.json") == b"new"
        assert archive.read("eval/real_generator.py") == b"eval-src"
        assert "adapter/optimizer.pt" not in names


def test_compare_builds_table(tmp_path: Path) -> None:
    for label, recall in (("v7", 0.5), ("v5", 0.25)):
        directory = tmp_path / label
        directory.mkdir()
        payload = {"arms": {"arm": {"fact_recall": recall, "citation_precision": None}}}
        (directory / "results.json").write_text(
            json.dumps(payload), encoding="utf-8"
        )

    text = compare([tmp_path / "v7", tmp_path / "v5"])

    assert "| v7 | v5 |" in text
    assert "0.5000" in text
    assert "n/a" in text
