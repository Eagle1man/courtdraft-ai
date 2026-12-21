"""Тесты патчера промптов draft-задач в eval JSONL."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = ROOT / "scripts" / "kaggle" / "patch_draft_prompts.py"


def _load_module() -> Any:
    spec = importlib.util.spec_from_file_location("patch_draft_prompts", SCRIPT_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Не удалось загрузить {SCRIPT_PATH}")
    module = importlib.util.module_from_spec(spec)
    sys.modules["patch_draft_prompts"] = module
    spec.loader.exec_module(module)
    return module


patcher = _load_module()


def _record(
    record_id: str,
    task: str,
    system_text: str = "Системная инструкция.",
    user_text: str = "Сформируй ответ по делу.",
) -> dict[str, Any]:
    return {
        "id": record_id,
        "task": task,
        "messages": [
            {"role": "system", "content": system_text},
            {"role": "user", "content": user_text},
            {"role": "assistant", "content": "черновик"},
        ],
        "expected": {"kind": task},
        "meta": {"source": "test"},
    }


def _write_jsonl(path: Path, records: list[dict[str, Any]]) -> None:
    path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n",
        encoding="utf-8",
    )


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def _read_lines(path: Path) -> list[str]:
    return [line for line in path.read_text(encoding="utf-8").splitlines() if line]


def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT_PATH), *args],
        capture_output=True,
        text=True,
        check=False,
    )


class TestPatchDraftPrompts:
    def test_patches_only_draft_records(self, tmp_path: Path) -> None:
        src = tmp_path / "eval.jsonl"
        out = tmp_path / "out.jsonl"
        records = [
            _record("d1", "draft"),
            _record("f1", "fact"),
            _record("d2", "draft"),
            _record("f2", "fact"),
        ]
        _write_jsonl(src, records)
        original_lines = _read_lines(src)

        stats = patcher.process_jsonl(src, out, dry_run=False)

        assert stats == {"total": 4, "draft": 2, "patched": 2, "unchanged": 2}
        out_records = _read_jsonl(out)
        out_lines = _read_lines(out)

        assert len(out_records) == 4
        # Fact records unchanged byte-for-byte by line.
        assert out_lines[1] == original_lines[1]
        assert out_lines[3] == original_lines[3]
        assert out_records[1] == records[1]
        assert out_records[3] == records[3]

        # Draft records changed and contain both markers.
        for idx in (0, 2):
            assert out_records[idx]["id"] == records[idx]["id"]
            assert out_records[idx]["task"] == "draft"
            system = out_records[idx]["messages"][0]["content"]
            user = out_records[idx]["messages"][1]["content"]
            assert patcher.SYSTEM_ADDENDUM in system
            assert patcher.USER_ADDENDUM in user
            # Original content preserved as prefix.
            assert system.startswith("Системная инструкция.")
            assert user.startswith("Сформируй ответ по делу.")
            # Non-message fields preserved.
            assert out_records[idx]["expected"] == records[idx]["expected"]
            assert out_records[idx]["meta"] == records[idx]["meta"]

    def test_idempotent_second_run(self, tmp_path: Path) -> None:
        src = tmp_path / "eval.jsonl"
        out1 = tmp_path / "out1.jsonl"
        out2 = tmp_path / "out2.jsonl"
        records = [
            _record("d1", "draft"),
            _record("f1", "fact"),
            _record("d2", "draft"),
            _record("f2", "fact"),
        ]
        _write_jsonl(src, records)

        first = patcher.process_jsonl(src, out1, dry_run=False)
        second = patcher.process_jsonl(out1, out2, dry_run=False)

        assert first["patched"] == 2
        assert second["patched"] == 0
        assert _read_lines(out1) == _read_lines(out2)

        out_records = _read_jsonl(out2)
        for idx in (0, 2):
            system = out_records[idx]["messages"][0]["content"]
            user = out_records[idx]["messages"][1]["content"]
            assert system.count(patcher.SYSTEM_ADDENDUM) == 1
            assert user.count(patcher.USER_ADDENDUM) == 1

    def test_dry_run_does_not_write_file(self, tmp_path: Path) -> None:
        src = tmp_path / "eval.jsonl"
        out = tmp_path / "out.jsonl"
        records = [
            _record("d1", "draft"),
            _record("f1", "fact"),
        ]
        _write_jsonl(src, records)

        stats = patcher.process_jsonl(src, out, dry_run=True)

        assert stats["patched"] == 1
        assert not out.exists()

    def test_broken_jsonl_cli_returns_error(self, tmp_path: Path) -> None:
        src = tmp_path / "broken.jsonl"
        out = tmp_path / "out.jsonl"
        src.write_text('{"id":"ok","task":"fact","messages":[]}\n{broken\n', encoding="utf-8")

        result = _run_cli("--src", str(src), "--out", str(out))

        assert result.returncode != 0
        assert "invalid JSONL" in (result.stdout + result.stderr)
        assert not out.exists()

    def test_missing_file_cli_returns_error(self, tmp_path: Path) -> None:
        out = tmp_path / "out.jsonl"
        result = _run_cli("--src", str(tmp_path / "nope.jsonl"), "--out", str(out))

        assert result.returncode != 0
        assert "error:" in (result.stdout + result.stderr).lower()


class TestPatchDraftPromptsValidation:
    def test_duplicate_id_raises(self, tmp_path: Path) -> None:
        src = tmp_path / "eval.jsonl"
        out = tmp_path / "out.jsonl"
        records = [_record("d1", "draft"), _record("d1", "fact")]
        _write_jsonl(src, records)

        try:
            patcher.process_jsonl(src, out, dry_run=False)
        except patcher.PatchError as exc:
            assert "duplicate id" in str(exc)
        else:
            raise AssertionError("Expected PatchError for duplicate id")

    def test_cli_success(self, tmp_path: Path) -> None:
        src = tmp_path / "eval.jsonl"
        out = tmp_path / "out.jsonl"
        records = [
            _record("d1", "draft"),
            _record("f1", "fact"),
            _record("d2", "draft"),
            _record("f2", "fact"),
        ]
        _write_jsonl(src, records)

        result = _run_cli("--src", str(src), "--out", str(out))

        assert result.returncode == 0, result.stdout + result.stderr
        assert "patched=2" in result.stdout
        assert out.exists()
