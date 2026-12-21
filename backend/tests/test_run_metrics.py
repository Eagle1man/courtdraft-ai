from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.llm.run_metrics import build_draft_run, write_run_metrics


def _section(**kwargs):
    defaults = {
        "key": "intro",
        "name": "Intro",
        "text": "hello",
        "citations": ["doc1.pdf"],
        "needs_review": False,
        "generation_status": "GENERATED",
        "gaps": [],
        "error": "",
    }
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


def test_build_draft_run_maps_sections() -> None:
    result = SimpleNamespace(
        sections=[
            _section(key="a", name="A", text="abc", citations=["d1"], generation_status="GENERATED"),
            _section(key="b", name="B", text="", citations=[], generation_status="EMPTY_OUTPUT"),
        ]
    )

    run = build_draft_run("case-1", "READY", result, True, source_checked=2, source_valid=1, claims_checked=3, claims_supported=2)

    assert run.case_id == "case-1"
    assert run.preflight_decision == "READY"
    assert run.document_completed is True
    assert len(run.sections) == 2
    assert run.sections[0].section_key == "a"
    assert run.sections[0].status == "GENERATED"
    assert run.sections[0].chars == 3
    assert run.sections[0].has_citations is True
    assert run.sections[1].has_citations is False
    assert run.source_integrity_checked == 2
    assert run.source_integrity_valid == 1
    assert run.claims_checked == 3
    assert run.claims_supported == 2


def test_build_draft_run_empty_result() -> None:
    run = build_draft_run("case-2", "SKIPPED", SimpleNamespace(sections=[]), False)

    assert run.sections == []
    assert run.document_completed is False
    assert run.preflight_decision == "SKIPPED"


def test_build_draft_run_unknown_status_and_missing_fields() -> None:
    # No generation_status, but has text -> fallback GENERATED
    s1 = SimpleNamespace(key="x", text="some text", citations=None)
    # No status, no text, has error -> GENERATION_ERROR
    s2 = SimpleNamespace(key="y", text="", error="boom")
    # No status, no text, no error -> EMPTY_OUTPUT
    s3 = SimpleNamespace(key="z", text="")
    # Unexpected type in sections list
    result = SimpleNamespace(sections=[s1, s2, s3, object()])

    run = build_draft_run("case-3", "UNKNOWN", result, False)

    assert run.sections[0].status == "GENERATED"
    assert run.sections[1].status == "GENERATION_ERROR"
    assert run.sections[2].status == "EMPTY_OUTPUT"
    # object() has no attrs; should not crash and should produce a safe outcome
    assert run.sections[3].section_key == "unknown"
    assert run.sections[3].status in {"EMPTY_OUTPUT", "GENERATION_ERROR", "GENERATED"}


def test_build_draft_run_none_sections() -> None:
    run = build_draft_run("case-4", "READY", SimpleNamespace(sections=None), True)
    assert run.sections == []


def test_write_run_metrics_writes_json(tmp_path: Path) -> None:
    result = SimpleNamespace(sections=[_section(key="intro", text="text", citations=["a.pdf"])])
    run = build_draft_run("case-5", "READY", result, True, source_checked=1, source_valid=1)

    path = write_run_metrics(run, tmp_path, "run-1")

    assert path.exists()
    assert path.name == "run-1.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["case_id"] == "case-5"
    assert data["preflight_decision"] == "READY"
    assert data["document_completed"] is True
    assert data["sections_total"] == 1
    assert data["sections"][0]["section_key"] == "intro"
    assert "metrics" in data
    assert "metrics_markdown" in data


def test_write_run_metrics_sanitizes_run_id(tmp_path: Path) -> None:
    run = build_draft_run("case-6", "READY", SimpleNamespace(sections=[]), False)

    path = write_run_metrics(run, tmp_path, "../evil:/id with spaces")

    assert path.parent == tmp_path.resolve()
    assert path.exists()
    name = path.name
    assert name.endswith(".json")
    assert ".." not in name
    assert "/" not in name
    assert "\\" not in name
    assert ":" not in name
    assert " " not in name


def test_write_run_metrics_atomic_no_tmp_left(tmp_path: Path) -> None:
    run = build_draft_run("case-7", "READY", SimpleNamespace(sections=[]), False)

    write_run_metrics(run, tmp_path, "atomic")

    assert (tmp_path / "atomic.json").exists()
    assert not (tmp_path / "atomic.json.tmp").exists()
    assert list(tmp_path.glob("*.tmp")) == []


def test_write_run_metrics_overwrites_existing(tmp_path: Path) -> None:
    run1 = build_draft_run("case-8", "READY", SimpleNamespace(sections=[_section(text="a")]), False)
    run2 = build_draft_run("case-8", "READY_WITH_GAPS", SimpleNamespace(sections=[_section(text="ab"), _section(key="m", text="")]), True)

    write_run_metrics(run1, tmp_path, "same")
    path = write_run_metrics(run2, tmp_path, "same")

    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["preflight_decision"] == "READY_WITH_GAPS"
    assert data["document_completed"] is True
    assert data["sections_total"] == 2


def test_metrics_contain_na_when_no_data(tmp_path: Path) -> None:
    run = build_draft_run("case-9", "SKIPPED", SimpleNamespace(sections=[]), False)

    path = write_run_metrics(run, tmp_path, "na-case")
    data = json.loads(path.read_text(encoding="utf-8"))

    markdown = data["metrics_markdown"]
    assert "n/a" in markdown
    # rates with denominator 0 should be null (n/a in markdown)
    assert data["metrics"]["section_completion_rate"]["value"] is None
    assert data["metrics"]["citation_coverage"]["value"] is None
    # run-level rates have denominator 1 (one run) so they are numeric
    assert data["metrics"]["preflight_ready_rate"]["value"] == 0.0


def test_no_document_texts_in_json(tmp_path: Path) -> None:
    secret = "TOP_SECRET_DOCUMENT_TEXT_12345"
    result = SimpleNamespace(
        sections=[_section(key="facts", text=f"Contains {secret} inside", citations=["secret_doc.pdf"])]
    )
    run = build_draft_run("case-10", "READY", result, True)

    path = write_run_metrics(run, tmp_path, "no-text")
    raw = path.read_text(encoding="utf-8")
    data = json.loads(raw)

    assert secret not in raw
    assert "secret_doc.pdf" not in raw
    # only safe fields present
    assert data["sections"][0] == {
        "section_key": "facts",
        "status": "GENERATED",
        "chars": len(f"Contains {secret} inside"),
        "has_citations": True,
    }


def test_build_draft_run_sanitizes_bad_numbers() -> None:
    result = SimpleNamespace(sections=[_section()])
    run = build_draft_run("case-11", "READY", result, True, source_checked=-5, source_valid=None, claims_checked="2", claims_supported=1)  # type: ignore[arg-type]

    assert run.source_integrity_checked == 0
    assert run.source_integrity_valid == 0
    assert run.claims_checked == 2
    assert run.claims_supported == 1


def test_record_run_audit_and_metrics_does_not_propagate_write_error(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services.draft_service import DraftService

    class _Broken:
        def __getattr__(self, name):
            raise RuntimeError("boom")

    # Minimal service instance without touching DB.
    svc = DraftService.__new__(DraftService)

    def _boom(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr("app.llm.run_metrics.write_run_metrics", _boom)
    monkeypatch.setattr("app.services.draft_service.get_settings", lambda: SimpleNamespace(storage_dir="C:/tmp"))

    pack = SimpleNamespace(documents={"doc.txt": "SECRET"}, items=[])
    draft_result = SimpleNamespace(sections=[_section(text="SECRET TEXT")], model="m")

    # Should not raise
    svc._record_run_audit_and_metrics(
        case_id="case-err",
        pack=pack,
        draft_result=draft_result,
        preflight_decision="READY",
        document_completed=True,
    )
