from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest

from app.agents.draft_agent import DraftResult, SectionDraft
from app.services.draft_service import DraftService


class _FakeAudit:
    def __init__(self) -> None:
        self.events: list[dict[str, object]] = []

    async def log(self, action: str, **payload: object) -> object:
        self.events.append({"action": action, **payload})
        return SimpleNamespace(action=action, **payload)


class _FakeSession:
    async def commit(self) -> None:
        return None

    async def flush(self) -> None:
        return None


class _FakeCasesRepo:
    def __init__(self, case: Any) -> None:
        self._case = case

    async def get(self, case_id: UUID) -> Any:
        return self._case


def _settings(*, enabled: bool, storage_dir: Path) -> SimpleNamespace:
    return SimpleNamespace(
        draft_structured_output_enabled=enabled,
        storage_dir=storage_dir,
        multi_agent_enabled=False,
        answer_contract_enabled=False,
        event_registry_enabled=False,
        model_harness_enabled=False,
        rag_laws_enabled=False,
        rag_laws_context_chars=1200,
    )


def _make_pack() -> SimpleNamespace:
    # Minimal EvidencePack-like object for generate() + structured validation.
    return SimpleNamespace(
        case_number="2-100/2026",
        court_name="Районный суд",
        category="civil",
        case_type="civil",
        filing_date=None,
        items=[],
        gaps=[],
        law_context=[],
        documents={"claim.pdf": "Истец просил взыскать 150000 руб. по договору."},
    )


def _fake_report() -> SimpleNamespace:
    return SimpleNamespace(
        status=SimpleNamespace(value="PASS"),
        issues=[],
        claims_checked=0,
        unsupported_claims=0,
        sections_checked=1,
        legal_audit=None,
        claim_proofs=None,
        claim_proof_summary=None,
    )


def _valid_payload() -> dict[str, Any]:
    return {
        "answer": "Суд установил факты по материалам дела.",
        "sections": [
            {
                "section_id": "facts",
                "title": "Факты",
                "text": "Суд установил факты по материалам дела.",
                "citations": [{"document_id": "claim.pdf", "quote": "взыскать 150000 руб."}],
                "claims": [],
            }
        ],
        "citations": [{"document_id": "claim.pdf", "quote": "взыскать 150000 руб."}],
        "citations_status": "complete",
    }


def _invalid_payload() -> dict[str, Any]:
    return {
        "answer": "Суд установил факты.",
        "sections": [
            {
                "section_id": "facts",
                "title": "Факты",
                "text": "Суд установил факты.",
                "citations": [{"document_id": "missing.pdf", "quote": "выдуманная цитата"}],
                "claims": [],
            }
        ],
        "citations": [{"document_id": "missing.pdf", "quote": "выдуманная цитата"}],
        "citations_status": "complete",
    }


def _build_service(case: Any) -> tuple[DraftService, _FakeAudit]:
    svc = DraftService(_FakeSession())  # type: ignore[arg-type]
    svc.cases = _FakeCasesRepo(case)  # type: ignore[assignment]
    audit = _FakeAudit()
    svc.audit = audit  # type: ignore[assignment]
    return svc, audit


def _patch_generate_dependencies(
    monkeypatch: pytest.MonkeyPatch,
    *,
    svc: DraftService,
    pack: Any,
    draft_result: DraftResult,
) -> None:
    async def _build_pack(_case_id: UUID) -> Any:
        return pack

    async def _apply_law_context(_pack: Any) -> None:
        return None

    async def _save_pack(_case_id: UUID, _pack: Any) -> int:
        return len(getattr(_pack, "items", []))

    async def _judge_answers(_case_id: UUID, *, kind: str | None = None) -> dict[str, str]:
        return {}

    async def _load_claim_passport(
        _case_id: UUID, _pack: Any, *, persist_discovered: bool = False
    ) -> Any:
        return None

    async def _generate_draft(*_args: Any, **_kwargs: Any) -> DraftResult:
        return draft_result

    def _verify_draft(*_args: Any, **_kwargs: Any) -> SimpleNamespace:
        return _fake_report()

    async def _persist(*_args: Any, **_kwargs: Any) -> tuple[SimpleNamespace, SimpleNamespace]:
        return SimpleNamespace(id=uuid4()), SimpleNamespace(version=1)

    monkeypatch.setattr(svc, "build_pack", _build_pack)
    monkeypatch.setattr(svc, "apply_law_context", _apply_law_context)
    monkeypatch.setattr(svc, "save_pack", _save_pack)
    monkeypatch.setattr(svc, "_judge_answers", _judge_answers)
    monkeypatch.setattr(svc, "_load_claim_passport", _load_claim_passport)
    monkeypatch.setattr(svc, "_persist", _persist)
    monkeypatch.setattr(svc, "_record_run_audit_and_metrics", lambda **_kw: None)
    monkeypatch.setattr(svc, "_record_event_shadow", lambda **_kw: None)

    monkeypatch.setattr("app.services.draft_service.generate_draft", _generate_draft)
    monkeypatch.setattr("app.services.draft_service.verify_draft", _verify_draft)
    monkeypatch.setattr(
        "app.services.draft_service.load_template",
        lambda name=None: {
            "name": name or "civil_judgment",
            "sections": [
                {"key": "facts", "name": "Факты", "evidence_categories": [], "purpose": "", "prompt_hint": ""}
            ],
        },
    )


@pytest.mark.asyncio
async def test_generate_flag_off_keeps_legacy_structured_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    case = SimpleNamespace(id=uuid4(), case_type="civil", case_number="A-1")
    svc, audit = _build_service(case)
    pack = _make_pack()
    original_text = "Обычный текст секции без structured JSON."
    section = SectionDraft(key="facts", name="Факты", text=original_text, raw_response=original_text)
    draft_result = DraftResult(
        case_number=case.case_number,
        sections=[section],
        provider="mock",
        model="m1",
        total_latency_ms=1,
    )

    _patch_generate_dependencies(monkeypatch, svc=svc, pack=pack, draft_result=draft_result)
    monkeypatch.setattr(
        "app.services.draft_service.get_settings",
        lambda: _settings(enabled=False, storage_dir=tmp_path),
    )

    _draft, _version, _report, returned_pack = await svc.generate(case.id)

    assert returned_pack is pack  # type: ignore[comparison-overlap]
    assert section.text == original_text
    assert section.needs_review is False
    assert section.gaps == []
    assert not any(g.startswith("STRUCTURED_OUTPUT") for g in section.gaps)
    assert not any(e["action"] == "draft.structured_validation" for e in audit.events)
    assert not list((tmp_path / "run_metrics").glob("structured_validation_*.json"))  # noqa: ASYNC240


@pytest.mark.asyncio
async def test_generate_flag_on_valid_structured_answer_passes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    case = SimpleNamespace(id=uuid4(), case_type="civil", case_number="A-2")
    svc, audit = _build_service(case)
    pack = _make_pack()
    raw = "<answer>" + json.dumps(_valid_payload(), ensure_ascii=False) + "</answer>"
    section = SectionDraft(key="facts", name="Факты", text=raw, raw_response=raw, needs_review=False)
    draft_result = DraftResult(
        case_number=case.case_number,
        sections=[section],
        provider="mock",
        model="m1",
        total_latency_ms=1,
    )

    _patch_generate_dependencies(monkeypatch, svc=svc, pack=pack, draft_result=draft_result)
    monkeypatch.setattr(
        "app.services.draft_service.get_settings",
        lambda: _settings(enabled=True, storage_dir=tmp_path),
    )

    await svc.generate(case.id)

    assert section.needs_review is False
    assert not any("STRUCTURED_OUTPUT_INVALID" in gap for gap in section.gaps)
    assert not any("STRUCTURED_OUTPUT:" in gap for gap in section.gaps)
    validation_events = [e for e in audit.events if e["action"] == "draft.structured_validation"]
    assert len(validation_events) == 1
    assert validation_events[0]["status"] == "VALID"
    metrics_files = list((tmp_path / "run_metrics").glob("structured_validation_*.json"))  # noqa: ASYNC240
    assert len(metrics_files) == 1
    saved = json.loads(metrics_files[0].read_text(encoding="utf-8"))
    assert saved["structured_validation"]["status"] == "VALID"


@pytest.mark.asyncio
async def test_generate_flag_on_invalid_citation_marks_review_without_rewriting_text(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    case = SimpleNamespace(id=uuid4(), case_type="civil", case_number="A-3")
    svc, audit = _build_service(case)
    pack = _make_pack()
    raw = "<answer>" + json.dumps(_invalid_payload(), ensure_ascii=False) + "</answer>"
    original_text = "Исходный текст секции, который нельзя переписывать."
    section = SectionDraft(
        key="facts",
        name="Факты",
        text=original_text,
        raw_response=raw,
        needs_review=False,
    )
    draft_result = DraftResult(
        case_number=case.case_number,
        sections=[section],
        provider="mock",
        model="m1",
        total_latency_ms=1,
    )

    _patch_generate_dependencies(monkeypatch, svc=svc, pack=pack, draft_result=draft_result)
    monkeypatch.setattr(
        "app.services.draft_service.get_settings",
        lambda: _settings(enabled=True, storage_dir=tmp_path),
    )

    await svc.generate(case.id)

    assert section.needs_review is True
    assert "STRUCTURED_OUTPUT_INVALID" in section.gaps
    assert any("STRUCTURED_OUTPUT:" in gap for gap in section.gaps)
    # Текст не переписывается выдумкой/структурным JSON.
    assert section.text == original_text
    assert "missing.pdf" not in section.text
    assert "выдуманная цитата" not in section.text

    validation_events = [e for e in audit.events if e["action"] == "draft.structured_validation"]
    assert len(validation_events) == 1
    assert validation_events[0]["status"] == "INVALID"
    metrics_files = list((tmp_path / "run_metrics").glob("structured_validation_*.json"))  # noqa: ASYNC240
    assert len(metrics_files) == 1
    saved = json.loads(metrics_files[0].read_text(encoding="utf-8"))
    assert saved["structured_validation"]["status"] == "INVALID"
