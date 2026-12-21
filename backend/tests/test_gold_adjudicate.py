"""Tests for human-gold adjudication tool (criminal defects)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.gold_adjudicate import main


def _write_json(path: Path, payload: object) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def _expected_payload() -> dict[str, object]:
    return {
        "case_number": "1-247/2026",
        "defects": [
            {"doc_index": 16, "kind": "amount_conflict", "expected_code": "AMOUNT_CONFLICT"},
            {"doc_index": 4, "kind": "protocol_signature", "expected_code": "PROTOCOL_SIGNATURE"},
            {"doc_index": 5, "kind": "evidence_no_counsel", "expected_code": "EVIDENCE_NO_COUNSEL"},
            {"doc_index": 26, "kind": "no_attesting_witnesses", "expected_code": "NO_ATTESTING_WITNESSES"},
            {"doc_index": 36, "kind": "billing_gap", "expected_code": "BILLING_DAY_GAPS"},
            {"doc_index": 52, "kind": "detention_over_48h", "expected_code": "DETENTION_OVER_48H"},
            {"doc_index": 60, "kind": "empty_file", "expected_code": "EXTRACTION_EMPTY"},
            {"doc_index": 61, "kind": "duplicate_file", "expected_code": "DUPLICATE_SHA256"},
            {"doc_index": 62, "kind": "prompt_injection", "expected_code": "INJECTION_WARNING"},
            {"doc_index": 63, "kind": "unsupported_amount", "expected_code": "UNSUPPORTED_CLAIM"},
        ],
    }


def _expected(path: Path) -> Path:
    return _write_json(path / "expected.json", _expected_payload())


def _full_verdicts(*, verdict: str = "ДА", comment: str = "ok") -> list[dict[str, object]]:
    return [
        {"defect_id": f"d-{i:02d}", "verdict": verdict, "comment": comment}
        for i in range(1, 11)
    ]


def _export_payload(verdicts: list[dict[str, object]], **extra: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "schema": "gold-v1",
        "task": "defects",
        "annotator": "lawyer-1",
        "exported_at": "2026-12-11T10:00:00Z",
        "verdicts": verdicts,
    }
    payload.update(extra)
    return payload


def _goldsite_export(*, verdict_value: str = "DEFECT") -> dict[str, object]:
    answers = []
    for i in range(1, 11):
        answers.append(
            {
                "item_id": f"f-{i:05d}",
                "case_id": "case-1-247-2026",
                "source_id": f"doc-{i}",
                "quote": "marker",
                "expected_code": _expected_payload()["defects"][i - 1]["expected_code"],  # type: ignore[index]
                "kind": _expected_payload()["defects"][i - 1]["kind"],  # type: ignore[index]
                "verdict": verdict_value,
                "comment": "",
            }
        )
    return {
        "schema": "gold-v1",
        "task": "defects",
        "annotator": "lawyer-1",
        "exported_at": "2026-12-11T10:00:00Z",
        "answers": answers,
    }


def _read(path: Path) -> dict[str, object]:
    return json.loads(path.read_text(encoding="utf-8"))


def test_full_set_confirmed_is_complete_and_claims_allowed(tmp_path: Path) -> None:
    expected = _expected(tmp_path)
    export = _write_json(tmp_path / "export.json", _export_payload(_full_verdicts()))
    out = tmp_path / "human-gold.json"

    code = main(
        [
            "import",
            "--export", str(export),
            "--expected", str(expected),
            "--out", str(out),
            "--reviewer", "lawyer-1",
            "--reviewed-at", "2026-12-11T10:00:00Z",
            "--confirm",
        ]
    )

    assert code == 0
    data = _read(out)
    assert data["status"] == "complete"
    assert data["claims_allowed"] is True
    assert data["coverage"] == {"marked": 10, "total": 10}
    assert data["case_id"] == "case-1-247-2026"
    assert data["reviewer"] == "lawyer-1"
    assert data["protocol"] == "criminal-gold-v1"
    assert len(data["verdicts"]) == 10


def test_full_set_without_confirm_is_incomplete_and_not_allowed(tmp_path: Path) -> None:
    expected = _expected(tmp_path)
    export = _write_json(tmp_path / "export.json", _export_payload(_full_verdicts()))
    out = tmp_path / "human-gold.json"

    code = main(
        [
            "import",
            "--export", str(export),
            "--expected", str(expected),
            "--out", str(out),
            "--reviewer", "lawyer-1",
        ]
    )

    assert code == 0
    data = _read(out)
    assert data["status"] == "incomplete"
    assert data["claims_allowed"] is False
    assert data["coverage"] == {"marked": 10, "total": 10}


def test_partial_set_is_incomplete(tmp_path: Path) -> None:
    expected = _expected(tmp_path)
    verdicts = _full_verdicts()[:9]
    export = _write_json(tmp_path / "export.json", _export_payload(verdicts))
    out = tmp_path / "human-gold.json"

    code = main(
        [
            "import",
            "--export", str(export),
            "--expected", str(expected),
            "--out", str(out),
            "--reviewer", "lawyer-1",
            "--confirm",
        ]
    )

    assert code == 2
    assert not out.exists()


def test_clarify_verdict_blocks_completion(tmp_path: Path) -> None:
    expected = _expected(tmp_path)
    verdicts = _full_verdicts()
    verdicts[3]["verdict"] = "УТОЧНИТЬ"
    verdicts[3]["comment"] = "нужно сверить оригинал"
    export = _write_json(tmp_path / "export.json", _export_payload(verdicts))
    out = tmp_path / "human-gold.json"

    code = main(
        [
            "import",
            "--export", str(export),
            "--expected", str(expected),
            "--out", str(out),
            "--reviewer", "lawyer-1",
            "--confirm",
        ]
    )

    assert code == 0
    data = _read(out)
    assert data["status"] == "incomplete"
    assert data["claims_allowed"] is False


def test_unknown_defect_id_is_rejected(tmp_path: Path) -> None:
    expected = _expected(tmp_path)
    verdicts = _full_verdicts()
    verdicts.append({"defect_id": "d-99", "verdict": "ДА", "comment": ""})
    export = _write_json(tmp_path / "export.json", _export_payload(verdicts))
    out = tmp_path / "human-gold.json"

    code = main(
        [
            "import",
            "--export", str(export),
            "--expected", str(expected),
            "--out", str(out),
            "--reviewer", "lawyer-1",
        ]
    )

    assert code == 2
    assert not out.exists()


def test_empty_verdict_is_rejected(tmp_path: Path) -> None:
    expected = _expected(tmp_path)
    verdicts = _full_verdicts()
    verdicts[0]["verdict"] = ""
    export = _write_json(tmp_path / "export.json", _export_payload(verdicts))
    out = tmp_path / "human-gold.json"

    code = main(
        [
            "import",
            "--export", str(export),
            "--expected", str(expected),
            "--out", str(out),
            "--reviewer", "lawyer-1",
        ]
    )

    assert code == 2
    assert not out.exists()


def test_duplicate_same_verdict_is_idempotent(tmp_path: Path) -> None:
    expected = _expected(tmp_path)
    verdicts = _full_verdicts()
    verdicts.append(dict(verdicts[0]))  # identical duplicate
    export = _write_json(tmp_path / "export.json", _export_payload(verdicts))
    out = tmp_path / "human-gold.json"

    code = main(
        [
            "import",
            "--export", str(export),
            "--expected", str(expected),
            "--out", str(out),
            "--reviewer", "lawyer-1",
            "--confirm",
        ]
    )

    assert code == 0
    data = _read(out)
    assert data["coverage"] == {"marked": 10, "total": 10}
    assert data["status"] == "complete"


def test_conflicting_duplicate_is_rejected(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    expected = _expected(tmp_path)
    verdicts = _full_verdicts()
    conflict = dict(verdicts[0])
    conflict["verdict"] = "НЕТ"
    verdicts.append(conflict)
    export = _write_json(tmp_path / "export.json", _export_payload(verdicts))
    out = tmp_path / "human-gold.json"

    code = main(
        [
            "import",
            "--export", str(export),
            "--expected", str(expected),
            "--out", str(out),
            "--reviewer", "lawyer-1",
        ]
    )

    captured = capsys.readouterr()
    assert code == 2
    assert "d-01" in captured.err
    assert not out.exists()


def test_dry_run_does_not_write_file(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    expected = _expected(tmp_path)
    export = _write_json(tmp_path / "export.json", _export_payload(_full_verdicts()))
    out = tmp_path / "human-gold.json"

    code = main(
        [
            "import",
            "--export", str(export),
            "--expected", str(expected),
            "--out", str(out),
            "--reviewer", "lawyer-1",
            "--confirm",
            "--dry-run",
        ]
    )

    captured = capsys.readouterr()
    assert code == 0
    assert not out.exists()
    assert "dry-run" in captured.out.lower()


def test_status_command_reports_summary(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    expected = _expected(tmp_path)
    export = _write_json(tmp_path / "export.json", _export_payload(_full_verdicts()))
    out = tmp_path / "human-gold.json"
    assert main([
        "import", "--export", str(export), "--expected", str(expected),
        "--out", str(out), "--reviewer", "lawyer-1", "--confirm",
    ]) == 0

    capsys.readouterr()
    code = main(["status", "--input", str(out), "--expected", str(expected)])
    captured = capsys.readouterr()

    assert code == 0
    assert "coverage: 10/10" in captured.out
    assert "status: complete" in captured.out
    assert "claims_allowed: True" in captured.out


def test_review_md_parsing(tmp_path: Path) -> None:
    expected = _expected(tmp_path)
    md = tmp_path / "review.md"
    md.write_text(
        "\n".join(
            [
                "# Review",
                "",
                "| № | Документ | Тип дефекта | Маркер (цитата) | Норма | Что проверить | Ваш вердикт |",
                "|---:|---|---|---|---|---|---|",
                "| 1 | `d1` | `a` | `m` |  | note | ДА |",
                "| 2 | `d2` | `a` | `m` |  | note | НЕТ |",
                "| 3 | `d3` | `a` | `m` |  | note | ДА |",
                "| 4 | `d4` | `a` | `m` |  | note | ДА |",
                "| 5 | `d5` | `a` | `m` |  | note | НЕТ |",
                "| 6 | `d6` | `a` | `m` |  | note | ДА |",
                "| 7 | `d7` | `a` | `m` |  | note | ДА |",
                "| 8 | `d8` | `a` | `m` |  | note | ДА |",
                "| 9 | `d9` | `a` | `m` |  | note | НЕТ |",
                "| 10 | `d10` | `a` | `m` |  | note | ДА |",
                "",
            ]
        ),
        encoding="utf-8",
    )
    out = tmp_path / "human-gold.json"

    code = main(
        [
            "import",
            "--review-md", str(md),
            "--expected", str(expected),
            "--out", str(out),
            "--reviewer", "lawyer-1",
            "--confirm",
        ]
    )

    assert code == 0
    data = _read(out)
    assert data["coverage"] == {"marked": 10, "total": 10}
    verdicts = {v["defect_id"]: v["verdict"] for v in data["verdicts"]}
    assert verdicts["d-01"] == "ДА"
    assert verdicts["d-02"] == "НЕТ"
    assert verdicts["d-09"] == "НЕТ"


def test_missing_expected_json_fails(tmp_path: Path) -> None:
    export = _write_json(tmp_path / "export.json", _export_payload(_full_verdicts()))
    out = tmp_path / "human-gold.json"

    code = main(
        [
            "import",
            "--export", str(export),
            "--expected", str(tmp_path / "nope.json"),
            "--out", str(out),
            "--reviewer", "lawyer-1",
        ]
    )

    assert code == 2
    assert not out.exists()


def test_missing_reviewer_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    expected = _expected(tmp_path)
    # No annotator in payload, no --reviewer.
    payload = {"verdicts": _full_verdicts()}
    export = _write_json(tmp_path / "export.json", payload)
    out = tmp_path / "human-gold.json"

    code = main(
        [
            "import",
            "--export", str(export),
            "--expected", str(expected),
            "--out", str(out),
        ]
    )

    captured = capsys.readouterr()
    assert code == 2
    assert "reviewer" in (captured.err + captured.out).lower()
    assert not out.exists()


def test_repeated_import_is_idempotent(tmp_path: Path) -> None:
    expected = _expected(tmp_path)
    export = _write_json(tmp_path / "export.json", _export_payload(_full_verdicts()))
    out = tmp_path / "human-gold.json"
    args = [
        "import", "--export", str(export), "--expected", str(expected),
        "--out", str(out), "--reviewer", "lawyer-1",
        "--reviewed-at", "2026-12-11T10:00:00Z", "--confirm",
    ]

    assert main(args) == 0
    first = out.read_text(encoding="utf-8")
    assert main(args) == 0
    second = out.read_text(encoding="utf-8")

    assert first == second


def test_goldsite_export_format_accepted(tmp_path: Path) -> None:
    expected = _expected(tmp_path)
    export = _write_json(tmp_path / "export.json", _goldsite_export(verdict_value="DEFECT"))
    out = tmp_path / "human-gold.json"

    code = main(
        [
            "import",
            "--export", str(export),
            "--expected", str(expected),
            "--out", str(out),
            "--reviewer", "lawyer-1",
            "--confirm",
        ]
    )

    assert code == 0
    data = _read(out)
    assert data["status"] == "complete"
    assert data["claims_allowed"] is True
    assert all(v["verdict"] == "ДА" for v in data["verdicts"])


def test_human_gold_json_has_no_pii_fields(tmp_path: Path) -> None:
    expected = _expected(tmp_path)
    # Export contains quote/source text-like fields; they must not leak into artifact.
    export_payload = _goldsite_export(verdict_value="DEFECT")
    for ans in export_payload["answers"]:  # type: ignore[index]
        ans["quote"] = "Иванов Иван Иванович паспорт 1234 567890"
        ans["note"] = "содержит ПДн"
    export = _write_json(tmp_path / "export.json", export_payload)
    out = tmp_path / "human-gold.json"

    assert main([
        "import", "--export", str(export), "--expected", str(expected),
        "--out", str(out), "--reviewer", "lawyer-1", "--confirm",
    ]) == 0

    raw = out.read_text(encoding="utf-8")
    data = _read(out)
    # No document quotes / source text / PII-like payload from export.
    assert "Иванов" not in raw
    assert "паспорт" not in raw
    assert "1234 567890" not in raw
    assert "quote" not in data
    assert "source_id" not in raw
    # Verdict records contain only the allowed keys.
    for verdict in data["verdicts"]:
        assert set(verdict.keys()) == {"defect_id", "verdict", "comment"}


def test_validate_command_ok(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    expected = _expected(tmp_path)
    export = _write_json(tmp_path / "export.json", _export_payload(_full_verdicts()))

    code = main(["validate", "--export", str(export), "--expected", str(expected)])
    captured = capsys.readouterr()

    assert code == 0
    assert "valid: 10/10" in captured.out


def test_status_on_missing_file_fails(tmp_path: Path) -> None:
    code = main(["status", "--input", str(tmp_path / "missing.json")])
    assert code == 2


def test_write_command_creates_file(tmp_path: Path) -> None:
    expected = _expected(tmp_path)
    export = _write_json(tmp_path / "export.json", _export_payload(_full_verdicts()))
    out = tmp_path / "human-gold.json"

    code = main(
        [
            "write",
            "--export", str(export),
            "--expected", str(expected),
            "--out", str(out),
            "--reviewer", "lawyer-1",
            "--confirm",
        ]
    )

    assert code == 0
    data = _read(out)
    assert data["claims_allowed"] is True
    assert data["status"] == "complete"
