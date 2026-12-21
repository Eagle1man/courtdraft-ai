"""Драфтер оркестратора идёт через DraftService.generate."""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from app.agents.evidence_pack import EvidencePack
from app.config import Settings
from app.orchestrator import service
from app.verification.engine import VerificationReport, VerificationStatus

CASE_ID = uuid.UUID("12345678-1234-5678-1234-567812345678")


@dataclass
class _Version:
    text: str


class TestDraftServiceWiring:
    async def test_generate_is_called_with_skip_preflight_and_hints(
        self, monkeypatch: Any
    ) -> None:
        captured: dict[str, Any] = {}
        report = VerificationReport(status=VerificationStatus.PASS)

        class FakeDraftService:
            def __init__(self, session: Any) -> None:
                self.session = session

            async def generate(self, case_id: uuid.UUID, **kwargs: Any) -> tuple[Any, ...]:
                captured.update(kwargs)
                captured["case_id"] = case_id
                return (
                    object(),
                    _Version(text="Проект решения"),
                    report,
                    EvidencePack(),
                )

        @asynccontextmanager
        async def fake_scope(factory: Any) -> Any:
            yield object()

        async def fake_pack_fn(case_id: uuid.UUID) -> EvidencePack:
            return EvidencePack(case_number="2-1/2026")

        monkeypatch.setattr(service, "DraftService", FakeDraftService)
        monkeypatch.setattr(service, "db", SimpleNamespace(factory=object()))
        monkeypatch.setattr(service, "session_scope", fake_scope)
        monkeypatch.setattr(
            service, "load_template", lambda cfg: {"name": "civil_judgment"}
        )

        deps = service.build_deps(
            CASE_ID,
            settings=Settings(_env_file=None, runs_dir=Path("/tmp/runs")),
            pack_fn=fake_pack_fn,
            actor="судья",
            document_kind="claim",
        )
        result = await deps.draft_fn(
            EvidencePack(), {"name": "civil_judgment"}, ["сумма не найдена"], "анализ"
        )

        assert result.text == "Проект решения"
        assert captured["skip_answer_contract"] is True
        assert captured["review_hints"] == ["сумма не найдена"]
        assert captured["actor"] == "судья"
        assert captured["template_name"] == "civil_judgment"
        assert captured["document_kind"] == "claim"
        assert deps.last_verification is report
        assert deps.verify_fn(result, EvidencePack()) is report
