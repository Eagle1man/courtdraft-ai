"""Тесты структурного контракта draft-ответа (V15 structured output)."""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from app.drafting.draft_output_schema import (
    DraftAnswer,
    answer_json_schema,
    validate_draft_answer,
)


def _valid_payload() -> dict[str, object]:
    return {
        "answer": "Проект подготовлен по доступным материалам.",
        "summary": "Краткий итог.",
        "sections": [
            {
                "section_id": "intro",
                "title": "Вводная часть",
                "text": "Суд установил обстоятельства по материалам дела.",
                "citations": [
                    {
                        "document_id": "doc-1",
                        "page": 2,
                        "quote": "Истец обратился в суд 01.02.2024.",
                        "start": 10,
                        "end": 48,
                        "evidence_id": "ev-1",
                    }
                ],
                "claims": [
                    {
                        "claim_id": "C-001",
                        "text": "Истец обратился в суд.",
                        "fact_ids": ["F-001"],
                        "evidence_ids": ["E-001"],
                        "citation_status": "SUPPORTED",
                    }
                ],
            }
        ],
        "citations": [
            {
                "doc_id": "doc-1",
                "page": 2,
                "quote": "Истец обратился в суд 01.02.2024.",
            }
        ],
        "facts": [{"fact_id": "F-001", "text": "Дата обращения", "source_ids": ["doc-1"]}],
        "norms": [{"norm_id": "N-1", "title": "ГПК РФ ст. 131", "citation": "ч. 1"}],
        "needs_review": ["Проверить дату направления претензии."],
        "gaps": ["Нет подтверждения вручения ответа."],
        "citations_status": "complete",
    }


def test_valid_payload_passes_model_and_validator() -> None:
    answer = DraftAnswer.model_validate(_valid_payload())

    assert answer.sections[0].claims[0].citation_status == "SUPPORTED"
    # alias doc_id нормализуется в document_id
    assert answer.citations[0].document_id == "doc-1"

    result = validate_draft_answer(_valid_payload())
    assert result.ok is True
    assert result.errors == []
    assert result.warnings == []


def test_missing_sections_is_rejected() -> None:
    payload = _valid_payload()
    payload.pop("sections")

    with pytest.raises(ValidationError) as exc:
        DraftAnswer.model_validate(payload)

    errors = exc.value.errors()
    assert any(err["loc"] == ("sections",) for err in errors)

    result = validate_draft_answer(payload)
    assert result.ok is False
    assert any("sections" in msg for msg in result.errors)


def test_empty_answer_is_rejected() -> None:
    payload = _valid_payload()
    payload["answer"] = "   "

    with pytest.raises(ValidationError):
        DraftAnswer.model_validate(payload)

    result = validate_draft_answer(payload)
    assert result.ok is False
    assert any("answer" in msg for msg in result.errors)


def test_bad_citation_is_rejected() -> None:
    payload = _valid_payload()
    payload["sections"][0]["citations"][0] = {  # type: ignore[index]
        "page": 1,
        "quote": "Есть цитата, но нет ссылки на документ.",
    }

    with pytest.raises(ValidationError) as exc:
        DraftAnswer.model_validate(payload)

    locs = {tuple(err["loc"]) for err in exc.value.errors()}
    assert ("sections", 0, "citations", 0, "document_id") in locs

    result = validate_draft_answer(payload)
    assert result.ok is False
    assert any("document_id" in msg for msg in result.errors)


def test_bad_claim_status_is_rejected() -> None:
    payload = _valid_payload()
    payload["sections"][0]["claims"][0]["citation_status"] = "MAYBE"  # type: ignore[index]

    with pytest.raises(ValidationError) as exc:
        DraftAnswer.model_validate(payload)

    assert any(err["loc"][-1] == "citation_status" for err in exc.value.errors())

    result = validate_draft_answer(payload)
    assert result.ok is False
    assert any("citation_status" in msg for msg in result.errors)


def test_citation_span_validation() -> None:
    payload = _valid_payload()
    payload["sections"][0]["citations"][0]["start"] = 10  # type: ignore[index]
    payload["sections"][0]["citations"][0]["end"] = 2  # type: ignore[index]

    result = validate_draft_answer(payload)
    assert result.ok is False
    assert any("start" in msg or "end" in msg for msg in result.errors)


def test_json_schema_is_serializable_and_has_required_contract() -> None:
    schema = answer_json_schema()

    dumped = json.dumps(schema, ensure_ascii=False)
    assert "DraftAnswer" in dumped

    assert schema["type"] == "object"
    assert "answer" in schema["required"]
    assert "sections" in schema["required"]

    section_schema = schema["$defs"]["DraftSection"]
    assert "section_id" in section_schema["required"]
    assert "title" in section_schema["required"]
    assert "text" in section_schema["required"]

    claim_schema = schema["$defs"]["DraftClaim"]
    citation_status = claim_schema["properties"]["citation_status"]
    assert citation_status["enum"] == [
        "SUPPORTED",
        "UNSUPPORTED",
        "CONTRADICTED",
        "UNVERIFIABLE",
    ]


def test_validate_draft_answer_reports_non_object() -> None:
    result = validate_draft_answer(["not", "an", "object"])

    assert result.ok is False
    assert result.errors == ["Ожидался JSON-объект с полями ответа draft-агента"]


def test_validator_warns_about_missing_citations() -> None:
    payload = _valid_payload()
    payload["citations"] = []
    payload["sections"][0]["citations"] = []  # type: ignore[index]
    payload["citations_status"] = "missing"

    result = validate_draft_answer(payload)

    assert result.ok is True
    assert any("Нет ни одной цитаты" in warning for warning in result.warnings)
