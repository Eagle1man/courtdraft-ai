from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from app.services.draft_service import DraftService


def _settings(*, enabled: bool, storage_dir: Path) -> SimpleNamespace:
    return SimpleNamespace(draft_structured_output_enabled=enabled, storage_dir=storage_dir)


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
        citations: list[Any] | None = None,
        raw_response: str | None = None,
    ) -> None:
        self.key = key
        self.name = key
        self.text = text
        self.raw_response = text if raw_response is None else raw_response
        self.needs_review = False
        self.gaps: list[str] = []
        self.citations = [] if citations is None else list(citations)


class _FakeDraftResult:
    def __init__(self, sections: list[_FakeSection], *, model: str = "m1") -> None:
        self.sections = sections
        self.model = model
        self.provider = "mock"
        self.total_latency_ms = 1

    @property
    def text(self) -> str:
        return "\n\n".join(s.text for s in self.sections)


def _wrap(payload: dict[str, Any]) -> str:
    return "<answer>" + json.dumps(payload, ensure_ascii=False) + "</answer>"


@pytest.mark.asyncio
async def test_flag_on_propagates_provenance_from_matching_claim_evidence(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    svc = DraftService(object())  # type: ignore[arg-type]
    svc.audit = _FakeAudit()  # type: ignore[assignment]
    monkeypatch.setattr(
        "app.services.draft_service.get_settings",
        lambda: _settings(enabled=True, storage_dir=tmp_path),
    )

    payload = {
        "answer": "Суд установил факты.",
        "sections": [
            {
                "section_id": "facts",
                "title": "Факты",
                "text": "Истец направил претензию 01.02.2026.",
                "citations": [
                    {"document_id": "claim.pdf", "quote": "претензия направлена 01.02.2026"}
                ],
                "claims": [
                    {
                        "claim_id": "c1",
                        "text": "Претензия направлена 01.02.2026.",
                        "fact_ids": [],
                        "evidence_ids": [],
                        "citation_status": "UNVERIFIABLE",
                        "needs_review": True,
                        "evidence": [
                            {
                                "evidence_id": "ev-1",
                                "document_id": "claim.pdf",
                                "page": 3,
                                "paragraph": 2,
                                "quote": "претензия направлена 01.02.2026",
                            }
                        ],
                    }
                ],
            }
        ],
        "citations": [],
        "citations_status": "complete",
    }
    section = _FakeSection("facts", _wrap(payload), citations=["claim.pdf"])
    result = _FakeDraftResult([section])
    pack = SimpleNamespace(documents={"claim.pdf": "В тексте претензия направлена 01.02.2026 истцом."})

    summary = await svc._apply_structured_validation(result, case_id=uuid4(), pack=pack)

    assert summary["status"] == "VALID"
    assert len(section.citations) == 1
    citation = section.citations[0]
    assert isinstance(citation, dict)
    assert citation["document_id"] == "claim.pdf"
    assert citation["page"] == 3
    assert citation["paragraph"] == 2
    assert citation["evidence_id"] == "ev-1"


@pytest.mark.asyncio
async def test_flag_on_does_not_assign_provenance_for_mismatched_quote(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    svc = DraftService(object())  # type: ignore[arg-type]
    svc.audit = _FakeAudit()  # type: ignore[assignment]
    monkeypatch.setattr(
        "app.services.draft_service.get_settings",
        lambda: _settings(enabled=True, storage_dir=tmp_path),
    )

    payload = {
        "answer": "Суд установил факты.",
        "sections": [
            {
                "section_id": "facts",
                "title": "Факты",
                "text": "Истец направил претензию 01.02.2026.",
                "citations": [
                    {"document_id": "claim.pdf", "quote": "совсем другая цитата"}
                ],
                "claims": [
                    {
                        "claim_id": "c1",
                        "text": "Претензия направлена 01.02.2026.",
                        "fact_ids": [],
                        "evidence_ids": [],
                        "citation_status": "UNVERIFIABLE",
                        "needs_review": True,
                        "evidence": [
                            {
                                "evidence_id": "ev-1",
                                "document_id": "claim.pdf",
                                "page": 3,
                                "paragraph": 2,
                                "quote": "претензия направлена 01.02.2026",
                            }
                        ],
                    }
                ],
            }
        ],
        "citations": [],
        "citations_status": "complete",
    }
    section = _FakeSection(
        "facts",
        _wrap(payload),
        citations=[{"document_id": "claim.pdf", "quote": "совсем другая цитата"}],
    )
    result = _FakeDraftResult([section])
    pack = SimpleNamespace(
        documents={"claim.pdf": "В тексте претензия направлена 01.02.2026 истцом. Есть и другая цитата."}
    )

    await svc._apply_structured_validation(result, case_id=uuid4(), pack=pack)

    citation = section.citations[0]
    assert isinstance(citation, dict)
    assert citation["document_id"] == "claim.pdf"
    assert citation.get("page") is None
    assert citation.get("paragraph") is None
    assert citation.get("evidence_id") is None


@pytest.mark.asyncio
async def test_flag_on_does_not_pull_provenance_from_other_document(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    svc = DraftService(object())  # type: ignore[arg-type]
    svc.audit = _FakeAudit()  # type: ignore[assignment]
    monkeypatch.setattr(
        "app.services.draft_service.get_settings",
        lambda: _settings(enabled=True, storage_dir=tmp_path),
    )

    payload = {
        "answer": "Суд установил факты.",
        "sections": [
            {
                "section_id": "facts",
                "title": "Факты",
                "text": "Ответчик получил претензию.",
                "citations": [{"document_id": "response.pdf", "quote": "претензия получена"}],
                "claims": [
                    {
                        "claim_id": "c1",
                        "text": "Претензия получена.",
                        "fact_ids": [],
                        "evidence_ids": [],
                        "citation_status": "UNVERIFIABLE",
                        "needs_review": True,
                        "evidence": [
                            {
                                "evidence_id": "ev-other",
                                "document_id": "other.pdf",
                                "page": 99,
                                "paragraph": 9,
                                "quote": "претензия получена",
                            }
                        ],
                    }
                ],
            }
        ],
        "citations": [],
        "citations_status": "complete",
    }
    section = _FakeSection("facts", _wrap(payload), citations=["response.pdf"])
    result = _FakeDraftResult([section])
    pack = SimpleNamespace(
        documents={
            "response.pdf": "Ответчик подтвердил, что претензия получена.",
            "other.pdf": "претензия получена",
        }
    )

    await svc._apply_structured_validation(result, case_id=uuid4(), pack=pack)

    citation = section.citations[0]
    # Провенанс из чужого документа не подставляется; исходная ссылка не обогащается.
    if isinstance(citation, dict):
        assert citation.get("document_id") == "response.pdf"
        assert citation.get("page") is None
        assert citation.get("paragraph") is None
        assert citation.get("evidence_id") != "ev-other"
    else:
        assert citation == "response.pdf"


@pytest.mark.asyncio
async def test_flag_off_keeps_citations_unchanged(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    svc = DraftService(object())  # type: ignore[arg-type]
    svc.audit = _FakeAudit()  # type: ignore[assignment]
    monkeypatch.setattr(
        "app.services.draft_service.get_settings",
        lambda: _settings(enabled=False, storage_dir=tmp_path),
    )

    payload = {
        "answer": "Суд установил факты.",
        "sections": [
            {
                "section_id": "facts",
                "title": "Факты",
                "text": "Истец направил претензию 01.02.2026.",
                "citations": [{"document_id": "claim.pdf", "quote": "претензия направлена 01.02.2026"}],
                "claims": [
                    {
                        "claim_id": "c1",
                        "text": "Претензия направлена 01.02.2026.",
                        "fact_ids": [],
                        "evidence_ids": [],
                        "citation_status": "UNVERIFIABLE",
                        "needs_review": True,
                        "evidence": [
                            {
                                "evidence_id": "ev-1",
                                "document_id": "claim.pdf",
                                "page": 3,
                                "paragraph": 2,
                                "quote": "претензия направлена 01.02.2026",
                            }
                        ],
                    }
                ],
            }
        ],
        "citations": [],
        "citations_status": "complete",
    }
    section = _FakeSection("facts", _wrap(payload), citations=["claim.pdf"])
    result = _FakeDraftResult([section])

    summary = await svc._apply_structured_validation(result, case_id=uuid4())

    assert summary["status"] == "SKIPPED"
    assert section.citations == ["claim.pdf"]
    assert section.needs_review is False
