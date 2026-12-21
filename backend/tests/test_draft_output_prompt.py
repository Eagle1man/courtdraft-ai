"""Тесты контракта структурированного вывода проекта судебного акта."""

from __future__ import annotations

import json
import re

import pytest

from app.drafting.draft_output_prompt import (
    ANSWER_WRAPPER_CLOSE,
    ANSWER_WRAPPER_OPEN,
    DRAFT_OUTPUT_KEYS,
    DRAFT_OUTPUT_SCHEMA_VERSION,
    build_draft_output_instruction,
    draft_output_system_addendum,
    draft_output_user_addendum,
)
from app.drafting.draft_output_schema import validate_draft_answer


def _extract_answer_json(text: str) -> dict[str, object]:
    """Достаёт JSON из <answer>...</answer> (контракт v1)."""
    assert ANSWER_WRAPPER_OPEN in text
    assert ANSWER_WRAPPER_CLOSE in text
    # В промпте может встречаться упоминание обёртки как плейсхолдера;
    # берём тот блок, который реально парсится как JSON-объект.
    start = 0
    found: dict[str, object] | None = None
    while True:
        open_idx = text.find(ANSWER_WRAPPER_OPEN, start)
        if open_idx == -1:
            break
        close_idx = text.find(ANSWER_WRAPPER_CLOSE, open_idx + len(ANSWER_WRAPPER_OPEN))
        if close_idx == -1:
            break
        payload = text[open_idx + len(ANSWER_WRAPPER_OPEN) : close_idx].strip()
        start = open_idx + len(ANSWER_WRAPPER_OPEN)
        try:
            parsed = json.loads(payload)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            found = parsed
            break
    assert found is not None, "No parseable JSON object found inside <answer>...</answer>"
    return found


class TestDraftOutputPromptContract:
    def test_system_addendum_contains_wrapper_and_keys(self) -> None:
        text = draft_output_system_addendum()
        assert ANSWER_WRAPPER_OPEN in text
        assert ANSWER_WRAPPER_CLOSE in text
        for key in DRAFT_OUTPUT_KEYS:
            assert key in text
        # Явные поля из контракта задачи.
        for required in ("answer", "sections", "citations", "needs_review", "gaps"):
            assert required in text

    def test_user_addendum_contains_wrapper_and_keys(self) -> None:
        text = draft_output_user_addendum()
        assert f"{ANSWER_WRAPPER_OPEN}{{...JSON...}}{ANSWER_WRAPPER_CLOSE}" in text
        for required in ("answer", "sections", "citations", "needs_review", "gaps"):
            assert required in text

    def test_build_instruction_contains_both_parts_and_version(self) -> None:
        text = build_draft_output_instruction(schema_version=DRAFT_OUTPUT_SCHEMA_VERSION)
        assert f"[draft-output-contract:{DRAFT_OUTPUT_SCHEMA_VERSION}]" in text
        assert ANSWER_WRAPPER_OPEN in text
        assert "ИНСТРУКЦИЯ ДЛЯ ЗАПРОСА" in text
        # Инструкция включает системную и пользовательскую части.
        assert draft_output_system_addendum() in text
        assert draft_output_user_addendum() in text

    def test_deterministic(self) -> None:
        assert draft_output_system_addendum() == draft_output_system_addendum()
        assert draft_output_user_addendum() == draft_output_user_addendum()
        assert build_draft_output_instruction() == build_draft_output_instruction()
        assert build_draft_output_instruction("v1") == build_draft_output_instruction(schema_version="v1")

    def test_unknown_schema_version_rejected(self) -> None:
        with pytest.raises(ValueError, match="Unsupported draft output schema version"):
            draft_output_system_addendum(schema_version="v2")
        with pytest.raises(ValueError):
            draft_output_user_addendum(schema_version="v0")
        with pytest.raises(ValueError):
            build_draft_output_instruction(schema_version="draft")

    def test_no_refusal_instruction_and_has_anti_refusal(self) -> None:
        text = build_draft_output_instruction().lower()
        # Должен явно запрещать отказ от подготовки проекта.
        assert "не отказывайся от подготовки проекта" in text
        assert "запрещено отказываться от подготовки проекта" in text
        # Не должно быть формулировок-отказов/самоотвода.
        forbidden = [
            "я не могу",
            "не могу подготовить",
            "невозможно подготовить",
            "отказываюсь подготовить",
            "не буду готовить",
            "cannot prepare",
            "i cannot",
        ]
        for phrase in forbidden:
            assert phrase not in text

    def test_no_pii_in_prompts_and_example(self) -> None:
        text = build_draft_output_instruction()
        # Email / phone / common PII markers.
        assert "@" not in text
        assert not re.search(r"\+?\d[\d\s().-]{8,}\d", text)
        forbidden_markers = [
            "иванов",
            "петров",
            "сидоров",
            "ул. ",
            "г. москва, ул",
            "паспорт",
            "снилс",
            "инн ",
        ]
        lowered = text.lower()
        for marker in forbidden_markers:
            assert marker not in lowered

    def test_example_parses_as_json_with_required_keys(self) -> None:
        parsed = _extract_answer_json(draft_output_system_addendum())
        assert set(DRAFT_OUTPUT_KEYS) == set(parsed.keys())
        assert isinstance(parsed["answer"], str)
        assert isinstance(parsed["sections"], list)
        assert isinstance(parsed["citations"], list)
        assert isinstance(parsed["facts"], list)
        assert isinstance(parsed["norms"], list)
        assert isinstance(parsed["needs_review"], list)
        assert isinstance(parsed["gaps"], list)
        # Пример обязан проходить ровно тот же валидатор, что и ответ модели.
        result = validate_draft_answer(parsed)
        assert result.ok, result.errors

    def test_example_citations_and_claims_are_grounded(self) -> None:
        parsed = _extract_answer_json(draft_output_system_addendum())
        citations_raw = parsed["citations"]
        assert isinstance(citations_raw, list) and citations_raw

        citations: list[dict[str, object]] = []
        for item in citations_raw:
            assert isinstance(item, dict)
            citations.append(item)

        document_ids = {str(c["document_id"]) for c in citations}
        assert document_ids == {"doc-1"}
        for citation in citations:
            assert {"document_id", "page", "quote"} <= set(citation.keys())
            assert citation["document_id"]
            assert citation["quote"]

        sections = parsed["sections"]
        assert isinstance(sections, list) and sections
        for section in sections:
            assert isinstance(section, dict)
            assert {"section_id", "title", "text", "citations", "claims"} <= set(
                section.keys()
            )
            claims = section["claims"]
            assert isinstance(claims, list) and claims
            for claim in claims:
                assert isinstance(claim, dict)
                assert {"claim_id", "text", "fact_ids", "evidence_ids", "citation_status"} <= set(
                    claim.keys()
                )
                assert claim["citation_status"] in {
                    "SUPPORTED",
                    "UNSUPPORTED",
                    "CONTRADICTED",
                    "UNVERIFIABLE",
                }

    def test_example_has_no_invented_fact_markers_and_keeps_gaps(self) -> None:
        parsed = _extract_answer_json(draft_output_system_addendum())
        # Пробел в данных отражён в gaps, а не замаскирован выдумкой.
        gaps_raw = parsed["gaps"]
        assert isinstance(gaps_raw, list)
        assert gaps_raw
        assert all(isinstance(gap, str) and gap.strip() for gap in gaps_raw)
        # В примере нет дат/сумм/номеров дел, которые можно принять за выдуманные факты.
        text = json.dumps(parsed, ensure_ascii=False)
        assert not re.search(r"\b\d{2}\.\d{2}\.\d{4}\b", text)
        assert not re.search(r"\b\d+\s?(руб|₽)\b", text.lower())
        assert not re.search(r"№\s*\d", text)

    def test_prompt_mentions_source_only_citations_and_needs_review(self) -> None:
        text = build_draft_output_instruction()
        lower = text.lower()
        assert "только из переданных источников" in lower
        assert "citation_status" in text
        assert "needs_review" in text
        assert "gaps" in text
        assert "не выдумывай" in lower
