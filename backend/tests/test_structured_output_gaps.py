from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from app.config import Settings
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


def _answer_payload(*, citations: list[dict[str, Any]], claims: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "answer": "Суд установил факты по материалам дела.",
        "sections": [
            {
                "section_id": "facts",
                "title": "Факты",
                "text": "Суд установил факты по материалам дела.",
                "citations": citations,
                "claims": claims,
            }
        ],
        "citations": citations,
        "facts": [],
        "norms": [],
        "needs_review": [],
        "gaps": [],
        "citations_status": "complete",
    }


@pytest.mark.asyncio
async def test_structured_validation_marks_invented_ids_and_missing_document_as_needs_review(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Вымышленные fact/evidence/document IDs не должны проходить тихо."""
    svc = DraftService(object())  # type: ignore[arg-type]
    audit = _FakeAudit()
    svc.audit = audit  # type: ignore[assignment]
    monkeypatch.setattr(
        "app.services.draft_service.get_settings",
        lambda: _settings(enabled=True, storage_dir=tmp_path),
    )

    payload = _answer_payload(
        citations=[
            {
                "document_id": "nonexistent.pdf",
                "page": 1,
                "quote": "договор был подписан сторонами",
            }
        ],
        claims=[
            {
                "claim_id": "c1",
                "text": "Истец передал товар ответчику.",
                "fact_ids": ["fact-invented-1"],
                "evidence_ids": ["ev-invented-1"],
                "citation_status": "SUPPORTED",
                "needs_review": False,
            }
        ],
    )
    raw = "<answer>" + json.dumps(payload, ensure_ascii=False) + "</answer>"
    original_text = "Исходный текст драфта, который нельзя переписывать."
    section = _FakeSection("facts", original_text, needs_review=False, raw_response=raw)
    result = _FakeDraftResult([section])
    pack = SimpleNamespace(documents={"real.pdf": "В деле есть только этот текст."})

    summary = await svc._apply_structured_validation(result, case_id=uuid4(), pack=pack)

    assert summary["status"] == "INVALID"
    assert section.needs_review is True
    assert "STRUCTURED_OUTPUT_INVALID" in section.gaps
    assert any("STRUCTURED_OUTPUT:" in gap for gap in section.gaps)
    # Текст не переписывается валидацией (даже при невалидных ID/цитатах).
    assert section.text == original_text
    assert result.text == original_text
    # Ошибки должны указывать на неизвестные/отсутствующие ссылки.
    joined_errors = " ".join(summary["errors"])
    assert "nonexistent.pdf" in joined_errors or "document_id" in joined_errors
    assert "fact-invented-1" in joined_errors or "evidence-invented-1" in joined_errors


@pytest.mark.asyncio
async def test_structured_validation_no_raw_response_section_is_not_fatal(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Служебная/rules секция без raw_response не должна ломать весь прогон."""
    svc = DraftService(object())  # type: ignore[arg-type]
    audit = _FakeAudit()
    svc.audit = audit  # type: ignore[assignment]
    monkeypatch.setattr(
        "app.services.draft_service.get_settings",
        lambda: _settings(enabled=True, storage_dir=tmp_path),
    )

    rules_section = _FakeSection("rules", "Служебный текст rules.", raw_response="")
    valid_payload = _answer_payload(
        citations=[{"document_id": "claim.pdf", "quote": "Истец просит взыскать долг."}],
        claims=[],
    )
    valid_raw = "<answer>" + json.dumps(valid_payload, ensure_ascii=False) + "</answer>"
    content_section = _FakeSection(
        "facts",
        valid_raw,
        raw_response=valid_raw,
    )
    pack = SimpleNamespace(documents={"claim.pdf": "Истец просит взыскать долг. Сумма 100 рублей."})
    result = _FakeDraftResult([rules_section, content_section])

    summary = await svc._apply_structured_validation(result, case_id=uuid4(), pack=pack)

    assert summary["status"] == "VALID"
    per = {item["section"]: item for item in summary["sections"]}
    assert per["rules"]["status"] == "NO_RAW_RESPONSE"
    assert per["rules"]["ok"] is True
    assert per["rules"]["errors"] == []
    assert "structured answer отсутствует" in " ".join(per["rules"]["warnings"])
    assert rules_section.needs_review is False
    assert "STRUCTURED_OUTPUT_INVALID" not in rules_section.gaps


def test_structured_output_config_defaults_and_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Флаги structured output читаются из env и имеют ожидаемые дефолты."""
    monkeypatch.delenv("DRAFT_STRUCTURED_OUTPUT_ENABLED", raising=False)
    monkeypatch.delenv("DRAFT_STRUCTURED_OUTPUT_SCHEMA_VERSION", raising=False)
    monkeypatch.delenv("DRAFT_STRUCTURED_MAX_REPAIRS", raising=False)

    defaults = Settings(_env_file=None)  # type: ignore[call-arg]
    assert defaults.draft_structured_output_enabled is False
    assert defaults.draft_structured_output_schema_version == "v1"
    assert defaults.draft_structured_max_repairs == 1

    monkeypatch.setenv("DRAFT_STRUCTURED_OUTPUT_ENABLED", "true")
    monkeypatch.setenv("DRAFT_STRUCTURED_OUTPUT_SCHEMA_VERSION", "v1")
    monkeypatch.setenv("DRAFT_STRUCTURED_MAX_REPAIRS", "2")

    configured = Settings(_env_file=None)  # type: ignore[call-arg]
    assert configured.draft_structured_output_enabled is True
    assert configured.draft_structured_output_schema_version == "v1"
    assert configured.draft_structured_max_repairs == 2
