"""Гражданский контур: SGR-контракты и PageIndex по материалам дела."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.civil.pageindex import documents_from_pack, search_civil
from app.civil.sgr import ORDER, StepName, StepRecord, make_step, validate_sequence


class TestSgr:
    def test_valid_sequence(self) -> None:
        assert validate_sequence([make_step(name) for name in ORDER]) == []

    def test_optional_last_step(self) -> None:
        assert validate_sequence([make_step(name) for name in ORDER[:5]]) == []

    def test_unknown_tool_rejected(self) -> None:
        with pytest.raises(ValueError, match="не может вызвать"):
            make_step(StepName.REVIEW, tools=("llm.generate",))

    def test_wrong_order_rejected(self) -> None:
        steps = [make_step(StepName.REVIEW), make_step(StepName.RESEARCH)]
        assert any("порядок" in item for item in validate_sequence(steps))

    def test_too_many_steps_rejected(self) -> None:
        steps = [make_step(name) for name in ORDER] + [
            StepRecord(name=StepName.HARNESS_CAPABILITIES, order=6)
        ]
        assert any("лимит шагов" in item for item in validate_sequence(steps))


class TestPageIndex:
    def _pack(self) -> SimpleNamespace:
        return SimpleNamespace(
            case_number="2-456/2025",
            category="civil",
            documents={
                "claim.txt": (
                    "Истец просит взыскать с ответчика 150 000 рублей.\n\n"
                    "Статья 395. Проценты за пользование чужими денежными средствами.\n"
                    "За неисполнение денежного обязательства начисляются проценты."
                )
            },
        )

    def test_documents_from_pack(self) -> None:
        documents = documents_from_pack(self._pack())
        assert len(documents) == 1
        assert documents[0].document_id == "claim.txt"

    def test_search_returns_verbatim_quote(self) -> None:
        hits, steps = search_civil("проценты за пользование чужими средствами", self._pack())
        assert hits
        assert hits[0].quote in self._pack().documents["claim.txt"]
        assert steps[0].source == "lexical"
