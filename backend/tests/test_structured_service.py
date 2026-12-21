from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from app.services.draft_service import DraftService


class _FakeAudit:
    def __init__(self) -> None:
        self.events: list[dict[str, object]] = []

    async def log(self, action: str, **payload: object) -> object:
        self.events.append({"action": action, **payload})
        return SimpleNamespace(action=action, **payload)


class _FakeSection:
    def __init__(
        self,
        key: str,
        text: str,
        *,
        needs_review: bool = False,
        raw_response: str | None = None,
    ) -> None:
        self.key = key
        self.name = key
        self.text = text
        self.raw_response = text if raw_response is None else raw_response
        self.needs_review = needs_review
        self.gaps: list[str] = []
        self.citations: list[str] = []


class _FakeDraftResult:
    def __init__(self, sections: list[_FakeSection], *, model: str = "m1") -> None:
        self.sections = sections
        self.model = model
        self.provider = "mock"
        self.total_latency_ms = 1

    @property
    def text(self) -> str:
        return "\n\n".join(s.text for s in self.sections)


def _settings(*, enabled: bool, storage_dir: Path) -> SimpleNamespace:
    return SimpleNamespace(draft_structured_output_enabled=enabled, storage_dir=storage_dir)


@pytest.mark.asyncio
async def test_structured_validation_flag_off_no_behavior_change(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    svc = DraftService(object())  # type: ignore[arg-type]
    audit = _FakeAudit()
    svc.audit = audit  # type: ignore[assignment]
    monkeypatch.setattr(
        "app.services.draft_service.get_settings",
        lambda: _settings(enabled=False, storage_dir=tmp_path),
    )
    section = _FakeSection("intro", "Plain text draft", needs_review=False)
    result = _FakeDraftResult([section])

    summary = await svc._apply_structured_validation(result, case_id=uuid4())

    assert summary["enabled"] is False
    assert summary["status"] == "SKIPPED"
    assert section.needs_review is False
    assert section.gaps == []
    assert audit.events == []
    assert not list(tmp_path.rglob("structured_validation_*.json"))  # noqa: ASYNC240


@pytest.mark.asyncio
async def test_structured_validation_valid_answer(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    svc = DraftService(object())  # type: ignore[arg-type]
    audit = _FakeAudit()
    svc.audit = audit  # type: ignore[assignment]
    monkeypatch.setattr(
        "app.services.draft_service.get_settings",
        lambda: _settings(enabled=True, storage_dir=tmp_path),
    )
    payload = {
        "answer": "Готовый проект",
        "sections": [
            {
                "section_id": "intro",
                "title": "Вводная",
                "text": "Текст секции",
                "citations": [{"document_id": "doc1", "quote": "фрагмент"}],
                "claims": [],
            }
        ],
        "citations": [{"document_id": "doc1", "quote": "фрагмент"}],
        "citations_status": "complete",
    }
    section = _FakeSection("intro", "<answer>" + json.dumps(payload, ensure_ascii=False) + "</answer>")
    result = _FakeDraftResult([section])
    pack = SimpleNamespace(documents={"doc1": "фрагмент текста документа"})

    summary = await svc._apply_structured_validation(result, case_id=uuid4(), pack=pack)

    assert summary["enabled"] is True
    assert summary["status"] == "VALID"
    assert summary["errors"] == []
    assert section.needs_review is False
    assert not any("STRUCTURED_OUTPUT" in gap for gap in section.gaps)
    assert any(e["action"] == "draft.structured_validation" for e in audit.events)
    metrics_files = list((tmp_path / "run_metrics").glob("structured_validation_*.json"))
    assert len(metrics_files) == 1
    saved = json.loads(metrics_files[0].read_text(encoding="utf-8"))
    assert saved["structured_validation"]["status"] == "VALID"


@pytest.mark.asyncio
async def test_structured_validation_invalid_json_marks_needs_review(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    svc = DraftService(object())  # type: ignore[arg-type]
    audit = _FakeAudit()
    svc.audit = audit  # type: ignore[assignment]
    monkeypatch.setattr(
        "app.services.draft_service.get_settings",
        lambda: _settings(enabled=True, storage_dir=tmp_path),
    )
    original_text = "<answer>{broken</answer>"
    section = _FakeSection("facts", original_text, needs_review=False)
    result = _FakeDraftResult([section])

    summary = await svc._apply_structured_validation(result, case_id=uuid4())

    assert summary["status"] == "INVALID"
    assert section.needs_review is True
    assert "STRUCTURED_OUTPUT_INVALID" in section.gaps
    assert any("STRUCTURED_OUTPUT:" in gap for gap in section.gaps)
    # must not change draft text / export content
    assert section.text == original_text
    assert result.text == original_text
    assert any(
        e["action"] == "draft.structured_validation" and e["status"] == "INVALID"
        for e in audit.events
    )


@pytest.mark.asyncio
async def test_structured_validation_schema_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    svc = DraftService(object())  # type: ignore[arg-type]
    audit = _FakeAudit()
    svc.audit = audit  # type: ignore[assignment]
    monkeypatch.setattr(
        "app.services.draft_service.get_settings",
        lambda: _settings(enabled=True, storage_dir=tmp_path),
    )
    # Missing required "sections" -> schema error
    payload = {"answer": "ok"}
    section = _FakeSection("reasoning", "<answer>" + json.dumps(payload) + "</answer>")
    result = _FakeDraftResult([section])

    summary = await svc._apply_structured_validation(result, case_id=uuid4())

    assert summary["status"] == "INVALID"
    assert section.needs_review is True
    assert any("STRUCTURED_OUTPUT" in g for g in section.gaps)
    assert summary["errors"]


@pytest.mark.asyncio
async def test_structured_validation_missing_citations_marks_needs_review(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    svc = DraftService(object())  # type: ignore[arg-type]
    audit = _FakeAudit()
    svc.audit = audit  # type: ignore[assignment]
    monkeypatch.setattr(
        "app.services.draft_service.get_settings",
        lambda: _settings(enabled=True, storage_dir=tmp_path),
    )
    payload = {
        "answer": "ok",
        "sections": [
            {
                "section_id": "s1",
                "title": "T",
                "text": "Body",
                "citations": [],
                "claims": [],
            }
        ],
        "citations": [],
        "citations_status": "missing",
    }
    section = _FakeSection("intro", "<answer>" + json.dumps(payload, ensure_ascii=False) + "</answer>")
    result = _FakeDraftResult([section])

    summary = await svc._apply_structured_validation(result, case_id=uuid4())

    assert summary["status"] == "INVALID"
    assert section.needs_review is True
    assert "STRUCTURED_OUTPUT_MISSING_CITATIONS" in section.gaps
    assert any("missing_citations" in err for err in summary["errors"])


@pytest.mark.asyncio
async def test_structured_validation_error_is_isolated(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    svc = DraftService(object())  # type: ignore[arg-type]
    audit = _FakeAudit()
    svc.audit = audit  # type: ignore[assignment]
    monkeypatch.setattr(
        "app.services.draft_service.get_settings",
        lambda: _settings(enabled=True, storage_dir=tmp_path),
    )

    def _boom(_raw: str) -> Any:
        raise RuntimeError("boom")

    monkeypatch.setattr("app.drafting.structured_output.parse_structured_answer", _boom)
    section = _FakeSection("intro", "anything")
    result = _FakeDraftResult([section])

    summary = await svc._apply_structured_validation(result, case_id=uuid4())

    assert summary["status"] == "ERROR"
    assert summary["errors"] == ["structured_validation_error:RuntimeError"]
    # generation result not broken/mutated by exception
    assert section.needs_review is False
    assert section.gaps == []
