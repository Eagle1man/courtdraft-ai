from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "kaggle" / "v15_eval" / "check_val_contamination.py"


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def _write_json(path: Path, data: object) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def _write_jsonl(path: Path, rows: list[dict[str, object]]) -> None:
    path.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n",
        encoding="utf-8",
    )


def _eval_rows() -> list[dict[str, object]]:
    return [
        {"id": "case-a-draft-01", "case_id": "case-a", "split": "val", "task": "draft"},
        {"id": "case-b-draft-01", "case_id": "case-b", "split": "eval", "task": "draft"},
        {"id": "case-a-parties-01", "case_id": "case-a", "split": "val", "task": "parties"},
    ]


def test_missing_manifest_is_unverified_exit_2(tmp_path: Path) -> None:
    eval_path = tmp_path / "eval.jsonl"
    _write_jsonl(eval_path, _eval_rows())

    proc = _run("--eval", str(eval_path))

    assert proc.returncode == 2
    report = json.loads(proc.stdout)
    assert report["status"] == "UNVERIFIED"
    assert "manifest" in " ".join(report["errors"]).lower()
    assert "clean" not in proc.stdout.lower()
    assert "UNVERIFIED" in proc.stderr


def test_invalid_manifest_is_unverified(tmp_path: Path) -> None:
    eval_path = tmp_path / "eval.jsonl"
    manifest_path = tmp_path / "manifest.json"
    _write_jsonl(eval_path, _eval_rows())
    manifest_path.write_text("{not-json", encoding="utf-8")

    proc = _run("--manifest", str(manifest_path), "--eval", str(eval_path))

    assert proc.returncode == 2
    report = json.loads(proc.stdout)
    assert report["status"] == "UNVERIFIED"
    assert any("manifest" in err.lower() for err in report["errors"])


def test_empty_manifest_missing_case_ids_is_unverified(tmp_path: Path) -> None:
    eval_path = tmp_path / "eval.jsonl"
    manifest_path = tmp_path / "manifest.json"
    _write_jsonl(eval_path, _eval_rows())
    _write_json(manifest_path, {})

    proc = _run("--manifest", str(manifest_path), "--eval", str(eval_path))

    assert proc.returncode == 2
    report = json.loads(proc.stdout)
    assert report["status"] == "UNVERIFIED"
    assert "case_ids" in report["missing_fields"]
    assert "doc_ids" in report["missing_fields"]


def test_case_id_overlap_is_contaminated(tmp_path: Path) -> None:
    eval_path = tmp_path / "eval.jsonl"
    manifest_path = tmp_path / "manifest.json"
    _write_jsonl(eval_path, _eval_rows())
    _write_json(
        manifest_path,
        {"case_ids": ["case-a", "case-x"], "doc_ids": ["doc-x"]},
    )

    proc = _run("--manifest", str(manifest_path), "--eval", str(eval_path))

    assert proc.returncode == 1
    report = json.loads(proc.stdout)
    assert report["status"] == "CONTAMINATED"
    assert report["val_overlap"]["case_ids"] == ["case-a"]
    assert report["eval_overlap"]["case_ids"] == []


def test_eval_only_overlap_is_reported_but_val_clean(tmp_path: Path) -> None:
    eval_path = tmp_path / "eval.jsonl"
    manifest_path = tmp_path / "manifest.json"
    _write_jsonl(eval_path, _eval_rows())
    _write_json(
        manifest_path,
        {"case_ids": ["case-b", "case-x"], "doc_ids": ["doc-x"]},
    )

    proc = _run("--manifest", str(manifest_path), "--eval", str(eval_path))

    assert proc.returncode == 0
    report = json.loads(proc.stdout)
    assert report["status"] == "CLEAN"
    assert report["val_overlap"]["case_ids"] == []
    assert report["eval_overlap"]["case_ids"] == ["case-b"]
    assert report["eval_only_overlap"] is True


def test_clean_data_is_clean(tmp_path: Path) -> None:
    eval_path = tmp_path / "eval.jsonl"
    manifest_path = tmp_path / "manifest.json"
    _write_jsonl(eval_path, _eval_rows())
    _write_json(
        manifest_path,
        {"case_ids": ["train-1", "train-2"], "doc_ids": ["doc-1"]},
    )

    proc = _run("--manifest", str(manifest_path), "--eval", str(eval_path))

    assert proc.returncode == 0
    report = json.loads(proc.stdout)
    assert report["status"] == "CLEAN"
    assert report["val_overlap"] == {"case_ids": [], "doc_ids": []}
    assert report["eval_overlap"] == {"case_ids": [], "doc_ids": []}
    assert report["eval_only_overlap"] is False


def test_missing_doc_ids_makes_result_unverified_even_without_case_overlap(tmp_path: Path) -> None:
    eval_path = tmp_path / "eval.jsonl"
    manifest_path = tmp_path / "manifest.json"
    _write_jsonl(eval_path, _eval_rows())
    _write_json(manifest_path, {"case_ids": ["train-1"]})

    proc = _run("--manifest", str(manifest_path), "--eval", str(eval_path))

    assert proc.returncode == 2
    report = json.loads(proc.stdout)
    assert report["status"] == "UNVERIFIED"
    assert "doc_ids" in report["missing_fields"]
    assert report["val_overlap"]["case_ids"] == []
