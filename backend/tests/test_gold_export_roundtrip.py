"""Roundtrip: gold-site adjudication export -> gold_adjudicate.py import.

The export format is produced by docs/gold-site/app.js (buildDefectsAdjudicationExport).
These tests lock the contract so the site export is accepted without manual edits.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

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


def _read(path: Path) -> dict[str, object]:
    return json.loads(path.read_text(encoding="utf-8"))


def _site_export(
    *,
    verdict: str = "DEFECT",
    reviewer: str | None = "lawyer-1",
    complete: bool = True,
    answers: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    if answers is None:
        answers = []
        for i in range(1, 11):
            answers.append(
                {
                    "defect_id": f"d-{i:02d}",
                    "item_id": f"f-{i:05d}",
                    "verdict": verdict,
                    "comment": "",
                }
            )
    payload: dict[str, object] = {
        "schema": "gold-v1",
        "task": "defects",
        "case_id": "case-1-247-2026",
        "exported_at": "2026-12-11T10:00:00Z",
        "complete": complete,
        "answers": answers,
    }
    if reviewer is not None:
        payload["reviewer"] = reviewer
    return payload


def _run_node_export(items: list[dict[str, object]], verdicts: dict[str, str]) -> dict[str, object]:
    """Smoke-check the pure JS export function via Node (no DOM)."""
    repo = Path(__file__).resolve().parents[2]
    script = repo / "docs" / "gold-site" / "app.js"
    payload = {
        "caseId": "case-1-247-2026",
        "reviewer": "lawyer-1",
        "exportedAt": "2026-12-11T10:00:00Z",
        "items": items,
        "answers": {k: {"verdict": v, "comment": ""} for k, v in verdicts.items()},
    }
    code = (
        "const m=require(process.argv[1]);"
        "const p=JSON.parse(process.argv[2]);"
        "process.stdout.write(JSON.stringify(m.buildDefectsAdjudicationExport(p)));"
    )
    proc = subprocess.run(
        ["node", "-e", code, str(script), json.dumps(payload)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout
    return json.loads(proc.stdout)


def test_full_export_accepted_and_coverage_10_of_10(tmp_path: Path) -> None:
    expected = _expected(tmp_path)
    export = _write_json(tmp_path / "export.json", _site_export())
    out = tmp_path / "human-gold.json"

    code = main(
        [
            "import",
            "--export", str(export),
            "--expected", str(expected),
            "--out", str(out),
            "--confirm",
        ]
    )

    assert code == 0
    data = _read(out)
    assert data["coverage"] == {"marked": 10, "total": 10}
    assert data["status"] == "complete"
    assert data["claims_allowed"] is True
    assert data["case_id"] == "case-1-247-2026"
    assert len(data["verdicts"]) == 10


def test_incomplete_export_not_accepted_for_claims(tmp_path: Path) -> None:
    expected = _expected(tmp_path)
    answers = []
    for i in range(1, 11):
        answers.append(
            {
                "defect_id": f"d-{i:02d}",
                "item_id": f"f-{i:05d}",
                "verdict": "DEFECT" if i <= 8 else "",
                "comment": "",
            }
        )
    export = _write_json(tmp_path / "export.json", _site_export(complete=False, answers=answers))
    out = tmp_path / "human-gold.json"

    code = main(
        [
            "import",
            "--export", str(export),
            "--expected", str(expected),
            "--out", str(out),
            "--confirm",
        ]
    )

    # Incomplete export must not pass adjudication.
    assert code != 0
    if out.exists():
        data = _read(out)
        assert data["claims_allowed"] is False
        assert data["status"] == "incomplete"


def test_invalid_verdict_rejected_with_clear_error(tmp_path: Path, capsys) -> None:
    expected = _expected(tmp_path)
    answers = _site_export()["answers"]
    assert isinstance(answers, list)
    answers[2]["verdict"] = "MAYBE"  # type: ignore[index]
    export = _write_json(tmp_path / "export.json", _site_export(answers=answers))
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
    assert "verdict" in (captured.err + captured.out).lower()
    assert "MAYBE" in (captured.err + captured.out)
    assert not out.exists()


def test_extra_unknown_item_id_rejected(tmp_path: Path, capsys) -> None:
    expected = _expected(tmp_path)
    answers = _site_export()["answers"]
    assert isinstance(answers, list)
    answers.append({"defect_id": "d-99", "item_id": "f-99999", "verdict": "DEFECT", "comment": ""})
    export = _write_json(tmp_path / "export.json", _site_export(answers=answers))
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
    assert "d-99" in (captured.err + captured.out)
    assert not out.exists()


def test_empty_export_rejected(tmp_path: Path, capsys) -> None:
    expected = _expected(tmp_path)
    export = _write_json(
        tmp_path / "export.json",
        {"schema": "gold-v1", "task": "defects", "case_id": "case-1-247-2026", "exported_at": "2026-12-11T10:00:00Z", "complete": False, "answers": []},
    )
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
    assert not out.exists()
    combined = (captured.err + captured.out).lower()
    assert ("пуст" in combined) or ("ответ" in combined) or ("нет" in combined) or ("answers" in combined) or ("verdicts" in combined)


def test_missing_reviewer_rejected(tmp_path: Path, capsys) -> None:
    expected = _expected(tmp_path)
    export = _write_json(tmp_path / "export.json", _site_export(reviewer=None))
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
    export = _write_json(tmp_path / "export.json", _site_export())
    out = tmp_path / "human-gold.json"
    args = [
        "import",
        "--export", str(export),
        "--expected", str(expected),
        "--out", str(out),
        "--reviewed-at", "2026-12-11T10:00:00Z",
        "--confirm",
    ]

    assert main(args) == 0
    first = out.read_text(encoding="utf-8")
    assert main(args) == 0
    second = out.read_text(encoding="utf-8")

    assert first == second


def test_artifact_has_no_pii_or_document_text(tmp_path: Path) -> None:
    expected = _expected(tmp_path)
    # Simulate a hostile/legacy payload that carries PII-like fields; artifact must not copy them.
    payload = _site_export()
    answers = payload["answers"]
    assert isinstance(answers, list)
    for ans in answers:
        assert isinstance(ans, dict)
        ans["quote"] = "Иванов Иван Иванович паспорт 1234 567890"
        ans["note"] = "секретная заметка адвоката"
        ans["source_id"] = "doc-secret"
    export = _write_json(tmp_path / "export.json", payload)
    out = tmp_path / "human-gold.json"

    assert main([
        "import", "--export", str(export), "--expected", str(expected),
        "--out", str(out), "--confirm",
    ]) == 0

    raw = out.read_text(encoding="utf-8")
    data = _read(out)
    assert "Иванов" not in raw
    assert "паспорт" not in raw
    assert "1234 567890" not in raw
    assert "секретная" not in raw
    assert "quote" not in raw.lower()
    assert "source_id" not in raw.lower()
    for verdict in data["verdicts"]:  # type: ignore[index]
        assert set(verdict.keys()) == {"defect_id", "verdict", "comment"}


def test_node_pure_export_builds_canonical_payload() -> None:
    items = [{"item_id": f"f-{i:05d}"} for i in range(1, 11)]
    verdicts = {f"f-{i:05d}": "DEFECT" for i in range(1, 11)}
    payload = _run_node_export(items, verdicts)

    assert payload["schema"] == "gold-v1"
    assert payload["task"] == "defects"
    assert payload["case_id"] == "case-1-247-2026"
    assert payload["reviewer"] == "lawyer-1"
    assert payload["exported_at"] == "2026-12-11T10:00:00Z"
    assert payload["complete"] is True
    answers = payload["answers"]
    assert isinstance(answers, list)
    assert len(answers) == 10
    assert answers[0]["defect_id"] == "d-01"
    assert answers[0]["item_id"] == "f-00001"
    assert answers[0]["verdict"] == "DEFECT"
    assert answers[9]["defect_id"] == "d-10"
    # No document text fields.
    for ans in answers:
        assert set(ans.keys()) == {"defect_id", "item_id", "verdict", "comment"}


def test_node_pure_export_marks_incomplete_when_missing_verdict() -> None:
    items = [{"item_id": f"f-{i:05d}"} for i in range(1, 11)]
    verdicts = {f"f-{i:05d}": ("DEFECT" if i < 10 else "") for i in range(1, 11)}
    payload = _run_node_export(items, verdicts)

    assert payload["complete"] is False
    answers = payload["answers"]
    assert isinstance(answers, list)
    assert answers[9]["verdict"] == ""
