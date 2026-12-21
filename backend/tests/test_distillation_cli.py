from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.distillation.schema import (
    Difficulty,
    ExampleStatus,
    SourceMode,
    TaskType,
    TrainingExample,
)
from scripts.distillation import main


def _run(argv: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str, str]:
    code = main(argv)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def _make_example(*, example_id: str = "ex-1", task_id: str = "task-1") -> TrainingExample:
    return TrainingExample(
        example_id=example_id,
        task_id=task_id,
        task_type=TaskType.FACT_EXTRACTION,
        source_mode=SourceMode.SYNTHETIC,
        input={"text": "пример"},
        output={"facts": []},
        teacher_provider="mock",
        teacher_model="mock-model",
        validators_passed=["schema"],
        status=ExampleStatus.APPROVED,
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
    )


def _write_jsonl(path: Path, examples: list[TrainingExample]) -> None:
    with path.open("w", encoding="utf-8") as handle:
        for example in examples:
            handle.write(example.model_dump_json())
            handle.write("\n")


def test_config_check_ok(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    config_path = tmp_path / "config.json"
    config_path.write_text(
        json.dumps(
            {
                "enabled": True,
                "base_model": "Qwen/Qwen3-4B",
                "dataset_id": "ds-1",
                "output_dir": "out/models/qwen3",
                "max_seq_length": 1024,
            }
        ),
        encoding="utf-8",
    )

    code, out, err = _run(
        ["config-check", "--config", str(config_path), "--context-limit", "4096"],
        capsys,
    )

    assert code == 0
    assert err == ""


def test_config_check_seq_too_large(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config_path = tmp_path / "config.json"
    config_path.write_text(
        json.dumps({"enabled": False, "max_seq_length": 4096}),
        encoding="utf-8",
    )

    code, out, err = _run(
        ["config-check", "--config", str(config_path), "--context-limit", "1024"],
        capsys,
    )

    assert code == 2
    assert "max_seq_length" in out or "max_seq_length" in err


def test_preflight_no_torch(capsys: pytest.CaptureFixture[str]) -> None:
    code, out, err = _run(["preflight"], capsys)
    combined = out + err

    assert code == 2
    assert "torch" in combined


def test_make_task_creates_record(capsys: pytest.CaptureFixture[str]) -> None:
    code, out, err = _run(
        [
            "make-task",
            "--type",
            TaskType.FACT_EXTRACTION.value,
            "--task-id",
            "t-1",
            "--difficulty",
            Difficulty.EASY.value,
            "--source-mode",
            SourceMode.SYNTHETIC.value,
            "--input",
            json.dumps({"text": "hello"}),
        ],
        capsys,
    )

    assert code == 0
    assert err == ""
    payload = json.loads(out)
    assert payload["task_type"] == TaskType.FACT_EXTRACTION.value
    assert payload["task_id"] == "t-1"


def test_make_task_invalid_type_no_traceback(
    capsys: pytest.CaptureFixture[str],
) -> None:
    code, out, err = _run(
        [
            "make-task",
            "--type",
            "NOT_A_REAL_TASK",
            "--task-id",
            "t-1",
            "--input",
            json.dumps({"text": "hello"}),
        ],
        capsys,
    )

    assert code == 2
    assert "Traceback" not in out
    assert "Traceback" not in err


def test_dataset_ok(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    examples_path = tmp_path / "examples.jsonl"
    out_dir = tmp_path / "out"
    _write_jsonl(examples_path, [_make_example(example_id="ex-1"), _make_example(example_id="ex-2", task_id="task-2")])

    code, out, err = _run(
        [
            "dataset",
            "--examples",
            str(examples_path),
            "--dataset-id",
            "ds-1",
            "--version",
            "v1",
            "--out",
            str(out_dir),
        ],
        capsys,
    )

    assert code == 0
    assert err == ""
    manifest = json.loads(out)
    assert manifest["dataset_id"] == "ds-1"
    manifest_file = out_dir / "ds-1" / "v1.manifest.json"
    assert manifest_file.exists()


def test_dataset_empty_jsonl(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    examples_path = tmp_path / "examples.jsonl"
    examples_path.write_text("", encoding="utf-8")
    out_dir = tmp_path / "out"

    code, out, err = _run(
        [
            "dataset",
            "--examples",
            str(examples_path),
            "--dataset-id",
            "ds-empty",
            "--version",
            "v1",
            "--out",
            str(out_dir),
        ],
        capsys,
    )

    assert code == 2


def test_evaluate_writes_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    baseline_path = tmp_path / "baseline.json"
    student_path = tmp_path / "student.json"
    out_path = tmp_path / "report.json"
    baseline_path.write_text(
        json.dumps({TaskType.FACT_EXTRACTION.value: [0.8, 0.7, 0.9]}),
        encoding="utf-8",
    )
    student_path.write_text(
        json.dumps({TaskType.FACT_EXTRACTION.value: [0.75, 0.7, 0.85]}),
        encoding="utf-8",
    )

    code, out, err = _run(
        [
            "evaluate",
            "--baseline",
            str(baseline_path),
            "--student",
            str(student_path),
            "--out",
            str(out_path),
        ],
        capsys,
    )

    assert code == 0
    assert err == ""
    assert out_path.exists()
    report = json.loads(out_path.read_text(encoding="utf-8"))
    assert "scores" in report


def test_models_empty_registry(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    registry_dir = tmp_path / "registry"
    registry_dir.mkdir()

    code, out, err = _run(["models", "--registry", str(registry_dir)], capsys)

    assert code == 0
    assert err == ""
    payload = json.loads(out)
    assert payload == []


def test_unknown_command(capsys: pytest.CaptureFixture[str]) -> None:
    code, _out, _err = _run(["unknown-command"], capsys)
    assert code == 2
