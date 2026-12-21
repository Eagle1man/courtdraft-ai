"""Анкета пробелов: тип поля, проверка ответа, перенос ответа в пакет.

Проверяется главное продуктовое требование: ответ человека — это факт с
источником «ввод судьи», а не подсказка модели. Если проверка формата
ослабнет, в проект попадёт «31.02.2024»; если ответ перестанет попадать в
пакет, анкета станет декоративной.
"""

from __future__ import annotations

from datetime import date

import pytest

from app.agents.evidence_pack import EvidencePack
from app.drafting.judge_inputs import JUDGE_SOURCE, apply_answers_to_pack
from app.verification.gaps import (
    INPUT_CHOICE,
    INPUT_DATE,
    INPUT_NUMBER,
    GapAnswerError,
    SemanticGap,
    find_gaps,
    validate_answer,
)


def _gap(input_type: str = INPUT_CHOICE, options: list[str] | None = None) -> SemanticGap:
    return SemanticGap(
        gap_id="test",
        kind="filing_date",
        question="Вопрос?",
        reason="Причина.",
        options=options or [],
        input_type=input_type,
    )


class TestFindGaps:
    def test_filing_date_is_date_input(self) -> None:
        gaps = find_gaps([{"reason": "невозможно проверить дату подачи иска"}])
        assert [gap.gap_id for gap in gaps] == ["filing_date"]
        assert gaps[0].input_type == INPUT_DATE
        assert gaps[0].placeholder == "ДД.ММ.ГГГГ"
        assert gaps[0].blocking is True

    def test_choice_gaps_keep_options(self) -> None:
        gaps = find_gaps([{"reason": "не определена квалификация спора"}])
        assert gaps[0].gap_id == "qualification"
        assert gaps[0].input_type == INPUT_CHOICE
        assert gaps[0].options

    def test_unknown_issue_gives_nothing(self) -> None:
        assert find_gaps([{"reason": "что-то другое"}]) == []


class TestValidateAnswer:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("15.10.2024", "15.10.2024"),
            ("5.3.2024", "05.03.2024"),
            ("2024-10-15", "15.10.2024"),
        ],
    )
    def test_date_normalized(self, raw: str, expected: str) -> None:
        assert validate_answer(_gap(INPUT_DATE), raw) == expected

    @pytest.mark.parametrize("raw", ["31.02.2024", "15/10/2024", "не знаю", "2024-13-01"])
    def test_bad_date_rejected(self, raw: str) -> None:
        with pytest.raises(GapAnswerError):
            validate_answer(_gap(INPUT_DATE), raw)

    def test_choice_must_be_from_options(self) -> None:
        gap = _gap(INPUT_CHOICE, options=["ЗПП", "ГК РФ"])
        assert validate_answer(gap, "ГК РФ") == "ГК РФ"
        with pytest.raises(GapAnswerError):
            validate_answer(gap, "что-то своё")

    def test_number_normalized(self) -> None:
        gap = _gap(INPUT_NUMBER)
        assert validate_answer(gap, "100 000") == "100000"
        assert validate_answer(gap, "100 000,50") == "100000,50"

    def test_empty_rejected(self) -> None:
        with pytest.raises(GapAnswerError):
            validate_answer(_gap(), "   ")


class TestJudgeFactsInPack:
    def test_filing_date_becomes_fact_and_date(self) -> None:
        pack = EvidencePack()
        applied = apply_answers_to_pack(pack, {"filing_date": "15.10.2024"})
        assert applied == 1
        assert pack.filing_date == date(2024, 10, 15)
        assert len(pack.items) == 1
        item = pack.items[0]
        assert item.source_document == JUDGE_SOURCE
        assert item.source_type == "JUDGE_INPUT"
        assert item.category == "established_facts"
        assert "15.10.2024" in item.text

    def test_qualification_goes_to_legal_position(self) -> None:
        pack = EvidencePack()
        apply_answers_to_pack(pack, {"qualification": "ГК РФ"})
        assert pack.items[0].category == "legal_position"

    def test_empty_answers_are_skipped(self) -> None:
        pack = EvidencePack()
        assert apply_answers_to_pack(pack, {"filing_date": "  "}) == 0
        assert pack.items == []
        assert pack.filing_date is None
