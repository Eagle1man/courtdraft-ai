from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_contamination.py"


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
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def _write_jsonl(path: Path, rows: list[dict[str, object]]) -> None:
    text = "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n"
    path.write_text(text, encoding="utf-8", newline="\n")


def _manifest(train_paths: list[Path]) -> dict[str, object]:
    return {
        "format": "courtdraft-training-manifest/v1",
        "train_files": [{"path": str(p), "sha256": "x", "records": 1, "purpose": "train"} for p in train_paths],
        "eval_sets": [],
        "gold_sets": [],
        "contamination_status": "UNVERIFIED",
        "checked_at": "2026-01-01T00:00:00+00:00",
        "tool_version": "test",
    }


def test_clean_when_no_overlap(tmp_path: Path) -> None:
    train = tmp_path / "train.jsonl"
    ev = tmp_path / "eval.jsonl"
    manifest = tmp_path / "manifest.json"
    _write_jsonl(train, [{"id": "t1", "text": "alpha beta", "source": {"file": "a.jsonl", "locator": "line:1"}}])
    _write_jsonl(ev, [{"id": "e1", "text": "gamma delta", "source": {"file": "b.jsonl", "locator": "line:1"}}])
    _write_json(manifest, _manifest([train]))

    proc = _run("--train", str(train), "--eval", str(ev), "--manifest", str(manifest))

    assert proc.returncode == 0, proc.stderr
    report = json.loads(proc.stdout)
    assert report["status"] == "CLEAN"
    assert report["overlaps"]["count"] == 0


def test_contaminated_by_text(tmp_path: Path) -> None:
    train = tmp_path / "train.jsonl"
    ev = tmp_path / "eval.jsonl"
    manifest = tmp_path / "manifest.json"
    _write_jsonl(train, [{"id": "t1", "text": "same text", "source": {"file": "a.jsonl", "locator": "line:1"}}])
    _write_jsonl(ev, [{"id": "e1", "text": "same text", "source": {"file": "other.jsonl", "locator": "line:9"}}])
    _write_json(manifest, _manifest([train]))

    proc = _run("--train", str(train), "--eval", str(ev), "--manifest", str(manifest))

    assert proc.returncode == 3
    report = json.loads(proc.stdout)
    assert report["status"] == "CONTAMINATED"
    assert report["overlaps"]["by_text"] >= 1


def test_contaminated_by_source_locator(tmp_path: Path) -> None:
    train = tmp_path / "train.jsonl"
    ev = tmp_path / "eval.jsonl"
    manifest = tmp_path / "manifest.json"
    _write_jsonl(train, [{"id": "t1", "text": "train text", "source": {"file": "uk.jsonl", "locator": "line:7"}, "source_url": "http://x/1"}])
    _write_jsonl(ev, [{"id": "e1", "text": "different eval text", "source": {"file": "uk.jsonl", "locator": "line:7"}, "source_url": "http://x/1"}])
    _write_json(manifest, _manifest([train]))

    proc = _run("--train", str(train), "--eval", str(ev), "--manifest", str(manifest))

    assert proc.returncode == 3
    report = json.loads(proc.stdout)
    assert report["status"] == "CONTAMINATED"
    assert report["overlaps"]["by_source"] >= 1


def test_same_source_url_different_locator_is_not_overlap(tmp_path: Path) -> None:
    # Same law URL (coarse container) but different article locators = different records.
    train = tmp_path / "train.jsonl"
    ev = tmp_path / "eval.jsonl"
    manifest = tmp_path / "manifest.json"
    _write_jsonl(train, [{"id": "t1", "text": "train article text", "source": {"file": "uk.jsonl", "locator": "line:1"}, "source_url": "http://law/uk"}])
    _write_jsonl(ev, [{"id": "e1", "text": "different eval article text", "source": {"file": "uk.jsonl", "locator": "line:2"}, "source_url": "http://law/uk"}])
    _write_json(manifest, _manifest([train]))

    proc = _run("--train", str(train), "--eval", str(ev), "--manifest", str(manifest))

    assert proc.returncode == 0, proc.stdout
    report = json.loads(proc.stdout)
    assert report["status"] == "CLEAN"
    assert report["overlaps"]["count"] == 0


def test_unverified_without_manifest(tmp_path: Path) -> None:
    train = tmp_path / "train.jsonl"
    ev = tmp_path / "eval.jsonl"
    _write_jsonl(train, [{"id": "t1", "text": "alpha"}])
    _write_jsonl(ev, [{"id": "e1", "text": "beta"}])

    proc = _run("--train", str(train), "--eval", str(ev))

    assert proc.returncode == 4
    report = json.loads(proc.stdout)
    assert report["status"] == "UNVERIFIED"
    assert report["manifest_evidence"]["ok"] is False


def test_unverified_when_eval_empty(tmp_path: Path) -> None:
    train = tmp_path / "train.jsonl"
    ev = tmp_path / "eval.jsonl"
    manifest = tmp_path / "manifest.json"
    _write_jsonl(train, [{"id": "t1", "text": "alpha"}])
    ev.write_text("", encoding="utf-8", newline="\n")
    _write_json(manifest, _manifest([train]))

    proc = _run("--train", str(train), "--eval", str(ev), "--manifest", str(manifest))

    assert proc.returncode == 4
    report = json.loads(proc.stdout)
    assert report["status"] == "UNVERIFIED"
    assert report["eval_records"] == 0


def test_unverified_when_train_empty(tmp_path: Path) -> None:
    train = tmp_path / "train.jsonl"
    ev = tmp_path / "eval.jsonl"
    manifest = tmp_path / "manifest.json"
    train.write_text("", encoding="utf-8", newline="\n")
    _write_jsonl(ev, [{"id": "e1", "text": "beta"}])
    _write_json(manifest, _manifest([train]))

    proc = _run("--train", str(train), "--eval", str(ev), "--manifest", str(manifest))

    assert proc.returncode == 4
    report = json.loads(proc.stdout)
    assert report["status"] == "UNVERIFIED"
    assert report["train_records"] == 0


def test_normalization_case_and_whitespace(tmp_path: Path) -> None:
    train = tmp_path / "train.jsonl"
    ev = tmp_path / "eval.jsonl"
    manifest = tmp_path / "manifest.json"
    _write_jsonl(train, [{"id": "t1", "text": "  Hello   WORLD\n\t"}])
    _write_jsonl(ev, [{"id": "e1", "text": "hello world"}])
    _write_json(manifest, _manifest([train]))

    proc = _run("--train", str(train), "--eval", str(ev), "--manifest", str(manifest))

    assert proc.returncode == 3
    report = json.loads(proc.stdout)
    assert report["status"] == "CONTAMINATED"
    assert report["overlaps"]["by_text"] == 1


def test_multiple_train_files(tmp_path: Path) -> None:
    train_a = tmp_path / "train_a.jsonl"
    train_b = tmp_path / "train_b.jsonl"
    ev = tmp_path / "eval.jsonl"
    manifest = tmp_path / "manifest.json"
    _write_jsonl(train_a, [{"id": "a1", "text": "alpha"}])
    _write_jsonl(train_b, [{"id": "b1", "text": "beta"}])
    _write_jsonl(ev, [{"id": "e1", "text": "beta"}])
    _write_json(manifest, _manifest([train_a, train_b]))

    proc = _run("--train", str(train_a), "--train", str(train_b), "--eval", str(ev), "--manifest", str(manifest))

    assert proc.returncode == 3
    report = json.loads(proc.stdout)
    assert report["status"] == "CONTAMINATED"
    assert report["train_records"] == 2
    assert report["overlaps"]["samples"][0]["train_id"] == "b1"


def test_broken_jsonl_line_is_input_error(tmp_path: Path) -> None:
    train = tmp_path / "train.jsonl"
    ev = tmp_path / "eval.jsonl"
    manifest = tmp_path / "manifest.json"
    train.write_text('{"id":"t1","text":"ok"}\n{broken\n', encoding="utf-8", newline="\n")
    _write_jsonl(ev, [{"id": "e1", "text": "x"}])
    _write_json(manifest, _manifest([train]))

    proc = _run("--train", str(train), "--eval", str(ev), "--manifest", str(manifest))

    assert proc.returncode == 2
    assert "input error" in proc.stderr.lower()


def test_missing_file_is_input_error(tmp_path: Path) -> None:
    ev = tmp_path / "eval.jsonl"
    manifest = tmp_path / "manifest.json"
    _write_jsonl(ev, [{"id": "e1", "text": "x"}])
    _write_json(manifest, {"format": "courtdraft-training-manifest/v1", "train_files": [{"path": "x", "sha256": "y", "records": 0, "purpose": "train"}], "eval_sets": [], "gold_sets": [], "contamination_status": "UNVERIFIED", "checked_at": "2026-01-01T00:00:00+00:00", "tool_version": "t"})

    proc = _run("--train", str(tmp_path / "nope.jsonl"), "--eval", str(ev), "--manifest", str(manifest))

    assert proc.returncode == 2
    assert "file not found" in proc.stderr.lower()


def test_manifest_contains_sha256_and_records(tmp_path: Path) -> None:
    train = tmp_path / "train.jsonl"
    ev = tmp_path / "eval.jsonl"
    out_manifest = tmp_path / "out_manifest.json"
    _write_jsonl(train, [{"id": "t1", "text": "alpha"}])
    _write_jsonl(ev, [{"id": "e1", "text": "beta"}])

    proc = _run("--train", str(train), "--eval", str(ev), "--write-manifest", str(out_manifest))

    # No prior manifest evidence -> UNVERIFIED is expected on first run.
    assert proc.returncode == 4
    payload = json.loads(out_manifest.read_text(encoding="utf-8"))
    assert payload["train_files"][0]["records"] == 1
    assert len(payload["train_files"][0]["sha256"]) == 64
    assert payload["eval_sets"][0]["sha256"] == payload["train_files"][0]["sha256"] or len(payload["eval_sets"][0]["sha256"]) == 64
    assert payload["contamination_status"] in {"CLEAN", "CONTAMINATED", "UNVERIFIED"}
    assert payload["tool_version"] == "contamination-check/1"


def test_write_manifest_is_idempotent(tmp_path: Path) -> None:
    train = tmp_path / "train.jsonl"
    ev = tmp_path / "eval.jsonl"
    out_manifest = tmp_path / "out_manifest.json"
    _write_jsonl(train, [{"id": "t1", "text": "alpha"}])
    _write_jsonl(ev, [{"id": "e1", "text": "beta"}])

    first = _run("--train", str(train), "--eval", str(ev), "--write-manifest", str(out_manifest))
    assert first.returncode in {0, 3, 4}
    content_1 = out_manifest.read_text(encoding="utf-8")
    second = _run("--train", str(train), "--eval", str(ev), "--write-manifest", str(out_manifest))
    assert second.returncode in {0, 3, 4}
    content_2 = out_manifest.read_text(encoding="utf-8")

    assert content_1 == content_2


def test_report_contains_no_texts(tmp_path: Path) -> None:
    secret = "SENSITIVE_TEXT_MUST_NOT_LEAK"
    train = tmp_path / "train.jsonl"
    ev = tmp_path / "eval.jsonl"
    manifest = tmp_path / "manifest.json"
    _write_jsonl(train, [{"id": "t1", "text": secret, "source": {"file": "a.jsonl", "locator": "line:1"}}])
    _write_jsonl(ev, [{"id": "e1", "text": secret, "source": {"file": "b.jsonl", "locator": "line:2"}}])
    _write_json(manifest, _manifest([train]))

    proc = _run("--train", str(train), "--eval", str(ev), "--manifest", str(manifest))

    assert proc.returncode == 3
    assert secret not in proc.stdout
    assert secret not in proc.stderr
    report = json.loads(proc.stdout)
    # Samples must contain only ids/hashes/match labels.
    sample = report["overlaps"]["samples"][0]
    assert set(sample.keys()) == {"eval_id", "train_id", "match", "match_key_sha256"}


def test_exit_code_clean_is_zero(tmp_path: Path) -> None:
    train = tmp_path / "train.jsonl"
    ev = tmp_path / "eval.jsonl"
    manifest = tmp_path / "manifest.json"
    _write_jsonl(train, [{"id": "t1", "text": "alpha"}])
    _write_jsonl(ev, [{"id": "e1", "text": "beta"}])
    _write_json(manifest, _manifest([train]))

    proc = _run("--train", str(train), "--eval", str(ev), "--manifest", str(manifest))

    assert proc.returncode == 0
    assert json.loads(proc.stdout)["status"] == "CLEAN"


def test_gold_path_is_supported(tmp_path: Path) -> None:
    train = tmp_path / "train.jsonl"
    gold = tmp_path / "gold.jsonl"
    manifest = tmp_path / "manifest.json"
    _write_jsonl(train, [{"id": "t1", "text": "alpha"}])
    _write_jsonl(gold, [{"gold_id": "g1", "span": {"quote": "alpha", "source_id": "doc1"}}])
    _write_json(manifest, _manifest([train]))

    proc = _run("--train", str(train), "--gold", str(gold), "--manifest", str(manifest))

    assert proc.returncode == 3
    report = json.loads(proc.stdout)
    assert report["status"] == "CONTAMINATED"
    assert report["gold_records"] == 1
    assert report["overlaps"]["gold"]["count"] == 1


def test_finetune_meta_shape_is_supported(tmp_path: Path) -> None:
    train = tmp_path / "train.jsonl"
    ev = tmp_path / "eval.jsonl"
    manifest = tmp_path / "manifest.json"
    _write_jsonl(
        train,
        [
            {
                "meta": {
                    "id": "law1",
                    "source": {"file": "uk.jsonl", "locator": "line:1"},
                    "source_url": "http://example/1",
                    "text": "meta text",
                },
                "text": "instruction text",
            }
        ],
    )
    _write_jsonl(ev, [{"id": "law1", "source": {"file": "uk.jsonl", "locator": "line:1"}, "source_url": "http://example/1", "text": "instruction text"}])
    _write_json(manifest, _manifest([train]))

    proc = _run("--train", str(train), "--eval", str(ev), "--manifest", str(manifest))

    assert proc.returncode == 3
    report = json.loads(proc.stdout)
    assert report["status"] == "CONTAMINATED"
    assert report["overlaps"]["by_source"] >= 1
