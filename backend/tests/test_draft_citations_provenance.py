from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from app.drafting.citation_contract import enrich_section_citations_from_claims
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


def test_enrich_section_citations_copies_provenance_from_claim_evidence() -> None:
    data = {
        "answer": "Проект",
        "sections": [
            {
                "section_id": "legal_basis",
                "title": "Правовое обоснование",
                "text": "Суд руководствуется ст. 309 ГК РФ.",
                "citations": [
                    {
                        "document_id": "gk_rf.txt",
                        "quote": "ст. 309 ГК РФ",
                    }
                ],
                "claims": [
                    {
                        "claim_id": "c1",
                        "text": "Обязательства должны исполняться надлежащим образом (ст. 309 ГК РФ).",
                        "fact_ids": [],
                        "evidence_ids": [],
                        "citation_status": "UNVERIFIABLE",
                        "needs_review": True,
                        "evidence": [
                            {
                                "evidence_id": "e1",
                                "document_id": "gk_rf.txt",
                                "page": 12,
                                "paragraph": 3,
                                "quote": "ст. 309 ГК РФ Обязательства должны исполняться надлежащим образом",
                            }
                        ],
                    }
                ],
            }
        ],
    }

    enriched = enrich_section_citations_from_claims(data)

    citation = enriched["sections"][0]["citations"][0]
    assert citation["document_id"] == "gk_rf.txt"
    assert citation["page"] == 12
    assert citation["paragraph"] == 3
    assert citation["evidence_id"] == "e1"
    # Исходные данные не мутируются.
    original = data["sections"][0]["citations"][0]
    assert "page" not in original
    assert "paragraph" not in original


def test_enrich_section_citations_does_not_guess_when_match_is_ambiguous() -> None:
    data = {
        "answer": "Проект",
        "sections": [
            {
                "section_id": "legal_basis",
                "title": "Правовое обоснование",
                "text": "Суд руководствуется нормой.",
                "citations": [{"document_id": "law.txt", "quote": "норма права"}],
                "claims": [
                    {
                        "claim_id": "c1",
                        "text": "Первая норма права.",
                        "fact_ids": [],
                        "evidence_ids": [],
                        "citation_status": "UNSUPPORTED",
                        "needs_review": True,
                        "evidence": [
                            {
                                "document_id": "law.txt",
                                "page": 1,
                                "paragraph": 1,
                                "quote": "норма права вариант 1",
                            }
                        ],
                    },
                    {
                        "claim_id": "c2",
                        "text": "Вторая норма права.",
                        "fact_ids": [],
                        "evidence_ids": [],
                        "citation_status": "UNSUPPORTED",
                        "needs_review": True,
                        "evidence": [
                            {
                                "document_id": "law.txt",
                                "page": 2,
                                "paragraph": 5,
                                "quote": "норма права вариант 2",
                            }
                        ],
                    },
                ],
            }
        ],
    }

    enriched = enrich_section_citations_from_claims(data)

    citation = enriched["sections"][0]["citations"][0]
    assert citation.get("page") is None
    assert citation.get("paragraph") is None


@pytest.mark.asyncio
async def test_structured_validation_propagates_provenance_to_section_citations(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    svc = DraftService(object())  # type: ignore[arg-type]
    svc.audit = _FakeAudit()  # type: ignore[assignment]
    monkeypatch.setattr(
        "app.services.draft_service.get_settings",
        lambda: _settings(enabled=True, storage_dir=tmp_path),
    )

    payload = {
        "answer": "Готовый проект",
        "sections": [
            {
                "section_id": "legal_basis",
                "title": "Правовое обоснование",
                "text": "Суд применяет ст. 309 ГК РФ.",
                "citations": [
                    {"document_id": "gk_rf.txt", "quote": "ст. 309 ГК РФ"}
                ],
                "claims": [
                    {
                        "claim_id": "c1",
                        "text": "Статья 309 ГК РФ: обязательства исполняются надлежащим образом.",
                        "fact_ids": [],
                        "evidence_ids": [],
                        "citation_status": "UNVERIFIABLE",
                        "needs_review": True,
                        "evidence": [
                            {
                                "evidence_id": "e1",
                                "document_id": "gk_rf.txt",
                                "page": 7,
                                "paragraph": 2,
                                "quote": "ст. 309 ГК РФ",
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
        "legal_basis",
        "<answer>" + json.dumps(payload, ensure_ascii=False) + "</answer>",
        citations=["gk_rf.txt"],
    )
    result = _FakeDraftResult([section])
    pack = SimpleNamespace(documents={"gk_rf.txt": "ст. 309 ГК РФ обязательства"})

    summary = await svc._apply_structured_validation(result, case_id=uuid4(), pack=pack)

    assert summary["status"] == "VALID"
    assert section.citations
    citation = section.citations[0]
    assert isinstance(citation, dict)
    assert citation["document_id"] == "gk_rf.txt"
    assert citation["page"] == 7
    assert citation["paragraph"] == 2
    assert citation["evidence_id"] == "e1"
