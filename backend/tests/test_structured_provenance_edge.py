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
        name: str | None = None,
        citations: list[Any] | None = None,
        raw_response: str | None = None,
    ) -> None:
        self.key = key
        self.name = key if name is None else name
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
async def test_match_by_title_when_key_differs(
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
                "section_id": "other_key",
                "title": "Факты дела",
                "text": "Истец направил претензию 01.02.2026.",
                "citations": [
                    {
                        "document_id": "claim.pdf",
                        "page": 4,
                        "paragraph": 2,
                        "evidence_id": "ev-title-match",
                        "quote": "претензия направлена 01.02.2026",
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
        name="Факты дела",
        citations=["claim.pdf"],
    )
    result = _FakeDraftResult([section])
    pack = SimpleNamespace(
        documents={"claim.pdf": "В тексте претензия направлена 01.02.2026 истцом."}
    )

    summary = await svc._apply_structured_validation(result, case_id=uuid4(), pack=pack)

    assert summary["status"] == "VALID"
    assert section.citations == [
        {
            "document_id": "claim.pdf",
            "page": 4,
            "paragraph": 2,
            "evidence_id": "ev-title-match",
            "quote": "претензия направлена 01.02.2026",
        }
    ]


@pytest.mark.asyncio
async def test_ambiguous_multiple_sections_without_match_does_not_guess(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    svc = DraftService(object())  # type: ignore[arg-type]
    svc.audit = _FakeAudit()  # type: ignore[assignment]
    monkeypatch.setattr(
        "app.services.draft_service.get_settings",
        lambda: _settings(enabled=True, storage_dir=tmp_path),
    )

    payload = {
        "answer": "Ответ.",
        "sections": [
            {
                "section_id": "intro",
                "title": "Вводная",
                "text": "A",
                "citations": [
                    {
                        "document_id": "claim.pdf",
                        "page": 10,
                        "paragraph": 1,
                        "quote": "претензия направлена 01.02.2026",
                    }
                ],
            },
            {
                "section_id": "reasoning",
                "title": "Мотивировка",
                "text": "B",
                "citations": [
                    {
                        "document_id": "claim.pdf",
                        "page": 20,
                        "paragraph": 2,
                        "quote": "претензия направлена 01.02.2026",
                    }
                ],
            },
        ],
        # Top-level citations не должны переноситься в неоднозначный раздел.
        "citations": [
            {
                "document_id": "claim.pdf",
                "page": 30,
                "paragraph": 3,
                "quote": "претензия направлена 01.02.2026",
            }
        ],
        "citations_status": "complete",
    }
    section = _FakeSection("facts", _wrap(payload), name="Факты", citations=["claim.pdf"])
    result = _FakeDraftResult([section])
    pack = SimpleNamespace(
        documents={"claim.pdf": "В тексте претензия направлена 01.02.2026 истцом."}
    )

    await svc._apply_structured_validation(result, case_id=uuid4(), pack=pack)

    assert section.citations == ["claim.pdf"]


@pytest.mark.asyncio
async def test_ambiguous_two_locations_for_same_document_do_not_apply(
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
                "text": "Текст.",
                "citations": [],
                "claims": [
                    {
                        "claim_id": "c1",
                        "text": "Претензия направлена.",
                        "fact_ids": [],
                        "evidence_ids": [],
                        "citation_status": "UNVERIFIABLE",
                        "needs_review": True,
                        "evidence": [
                            {
                                "evidence_id": "ev-1",
                                "document_id": "claim.pdf",
                                "page": 1,
                                "paragraph": 1,
                                "quote": "претензия направлена 01.02.2026",
                            },
                            {
                                "evidence_id": "ev-2",
                                "document_id": "claim.pdf",
                                "page": 2,
                                "paragraph": 5,
                                "quote": "претензия направлена 01.02.2026",
                            },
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
    pack = SimpleNamespace(
        documents={"claim.pdf": "В тексте претензия направлена 01.02.2026 истцом."}
    )

    await svc._apply_structured_validation(result, case_id=uuid4(), pack=pack)

    # Два разных места в одном документе — не угадываем.
    assert section.citations == ["claim.pdf"]


@pytest.mark.asyncio
async def test_existing_dict_citation_fields_preserved_and_idempotent(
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
                "text": "Текст.",
                "citations": [
                    {
                        "document_id": "claim.pdf",
                        "page": 7,
                        "paragraph": 3,
                        "evidence_id": "ev-new",
                        "quote": "претензия направлена 01.02.2026",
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
        citations=[
            {
                "document_id": "claim.pdf",
                "page": 3,
                "quote": "претензия направлена 01.02.2026",
                "extra": "keep-me",
            }
        ],
    )
    result = _FakeDraftResult([section])
    pack = SimpleNamespace(
        documents={"claim.pdf": "В тексте претензия направлена 01.02.2026 истцом."}
    )

    await svc._apply_structured_validation(result, case_id=uuid4(), pack=pack)
    first = json.loads(json.dumps(section.citations, ensure_ascii=False))
    await svc._apply_structured_validation(result, case_id=uuid4(), pack=pack)

    assert section.citations == first
    citation = section.citations[0]
    assert isinstance(citation, dict)
    # Существующие непустые поля не перезаписываются.
    assert citation["page"] == 3
    assert citation["quote"] == "претензия направлена 01.02.2026"
    assert citation["extra"] == "keep-me"
    # Недостающие поля дозаполняются из однозначного кандидата.
    assert citation["paragraph"] == 3
    assert citation["evidence_id"] == "ev-new"


@pytest.mark.asyncio
async def test_single_section_fallback_matches_and_supports_alias_fields(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    svc = DraftService(object())  # type: ignore[arg-type]
    svc.audit = _FakeAudit()  # type: ignore[assignment]
    monkeypatch.setattr(
        "app.services.draft_service.get_settings",
        lambda: _settings(enabled=True, storage_dir=tmp_path),
    )

    # Один раздел в ответе: безопасный fallback, даже если ключ/имя не совпали.
    # Поля-алиасы (doc_id/page_start/paragraph_no/id/source_quote) должны переноситься.
    payload = {
        "answer": "Суд установил факты.",
        "sections": [
            {
                "section_id": "completely_other",
                "title": "Другое название",
                "text": "Текст.",
                "citations": [
                    {
                        "doc_id": "claim.pdf",
                        "page_start": 5,
                        "paragraph_no": 1,
                        "id": "ev-alias",
                        "source_quote": "претензия направлена 01.02.2026",
                    }
                ],
            }
        ],
        "citations": [],
        "citations_status": "complete",
    }
    section = _FakeSection("facts", _wrap(payload), name="Факты", citations=["claim.pdf"])
    result = _FakeDraftResult([section])
    pack = SimpleNamespace(
        documents={"claim.pdf": "В тексте претензия направлена 01.02.2026 истцом."}
    )

    summary = await svc._apply_structured_validation(result, case_id=uuid4(), pack=pack)

    # Перенос провенанса происходит до schema/citation-валидации, поэтому сам
    # structured-ответ может быть помечен INVALID из-за alias-полей в сыром JSON.
    assert isinstance(summary, dict)
    citation = section.citations[0]
    assert isinstance(citation, dict)
    assert citation["document_id"] == "claim.pdf"
    assert citation["page"] == 5
    assert citation["paragraph"] == 1
    assert citation["evidence_id"] == "ev-alias"
    assert citation["quote"] == "претензия направлена 01.02.2026"


@pytest.mark.asyncio
async def test_malformed_structured_shapes_do_not_break_or_corrupt(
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
                "text": "Текст.",
                # Некорректная форма citations не должна ломать обработку.
                "citations": "not-a-list",
                "claims": [
                    "bad-claim",
                    {
                        "claim_id": "c1",
                        "text": "Текст.",
                        "fact_ids": [],
                        "evidence_ids": [],
                        "citation_status": "UNVERIFIABLE",
                        "needs_review": True,
                        "evidence": ["bad", {"document_id": "claim.pdf"}],
                    },
                ],
            },
            "not-a-dict",
        ],
        "citations": ["bad", 123, {"document_id": "claim.pdf"}],
        "citations_status": "complete",
    }
    original = [{"document_id": "claim.pdf", "quote": "претензия направлена 01.02.2026"}]
    section = _FakeSection("facts", _wrap(payload), citations=list(original))
    result = _FakeDraftResult([section])
    pack = SimpleNamespace(
        documents={"claim.pdf": "В тексте претензия направлена 01.02.2026 истцом."}
    )

    summary = await svc._apply_structured_validation(result, case_id=uuid4(), pack=pack)

    # Не должно быть исключения; существующая citation не должна обогащаться мусором.
    assert isinstance(summary, dict)
    assert section.citations == original


