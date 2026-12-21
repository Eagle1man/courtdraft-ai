from __future__ import annotations

import json

from app.agents.draft_agent import generate_draft
from app.agents.evidence_pack import EvidenceItem, EvidencePack
from app.config import Settings
from app.llm.base import LLMProvider, LLMRequest, LLMResponse


class _FakeProvider(LLMProvider):
    name = "fake"

    def __init__(self, responses: list[str]) -> None:
        self._responses = list(responses)
        self.requests: list[LLMRequest] = []

    async def generate(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        text = self._responses.pop(0) if self._responses else ""
        return LLMResponse(text=text, model="fake-model", provider=self.name, is_mock=True)

    async def generate_json(self, request: LLMRequest, *, default=None):  # type: ignore[override]
        return default or {}

    async def health(self) -> bool:
        return True


def _pack() -> EvidencePack:
    pack = EvidencePack(
        case_number="2-100/2026",
        court_name="Арбитражный суд г. Москвы",
        category="civil",
        amounts=["150000"],
        dates=["01.01.2025"],
        documents={"claim.pdf": "Истец просит взыскать 150000 руб. по договору от 01.01.2025."},
    )
    pack.items.append(
        EvidenceItem(
            category="claims",
            text="Истец просит взыскать 150000 руб. по договору от 01.01.2025.",
            source_document="claim.pdf",
            source_type="statement",
            amounts=["150000"],
        )
    )
    return pack


def _template() -> dict:
    return {
        "id": "civil_judgment",
        "sections": [
            {"key": "established", "name": "Установочная часть", "evidence_categories": [], "purpose": "", "prompt_hint": ""},
        ],
    }


def _settings(*, enabled: bool) -> Settings:
    settings = Settings()
    # Поле может отсутствовать в Settings-модели; флаг читается через getattr.
    object.__setattr__(settings, "draft_structured_output_enabled", enabled)
    return settings


def _valid_structured(
    answer_text: str = "Суд установил обстоятельства исполнения договора и оценил доказательства.",
) -> str:
    payload = {
        "answer": answer_text,
        "summary": None,
        "sections": [{"section_id": "s1", "title": "Установочная", "text": answer_text, "citations": [], "claims": []}],
        "citations": [{"document_id": "claim.pdf", "page": 1, "quote": "Истец просит взыскать 150000 руб."}],
        "facts": [],
        "norms": [],
        "needs_review": [],
        "gaps": [],
        "citations_status": "complete",
    }
    return "<answer>" + json.dumps(payload, ensure_ascii=False) + "</answer>"


class TestStructuredRuntimeFlagOff:
    async def test_flag_off_keeps_legacy_plain_text_behavior(self) -> None:
        legacy_text = (
            "Обычный текст установочной части без JSON, но с достаточной "
            "длиной для проверки legacy-пути."
        )
        provider = _FakeProvider([legacy_text])
        settings = _settings(enabled=False)

        result = await generate_draft(_pack(), _template(), provider=provider, settings=settings)

        assert len(result.sections) == 1
        section = result.sections[0]
        assert section.raw_response == legacy_text
        assert "Обычный текст установочной части" in section.text
        # legacy path: no structured instruction/schema
        req = provider.requests[0]
        assert req.json_schema is None
        assert "<answer>" not in req.messages[1].content
        assert not any(g.startswith("structured_output:") for g in section.gaps)


class TestStructuredRuntimeFlagOn:
    async def test_valid_structured_response_accepted(self) -> None:
        provider = _FakeProvider(
            [
                _valid_structured(
                    "Суд, рассмотрев представленные доказательства, установил обстоятельства "
                    "исполнения договора и пришёл к выводу о наличии задолженности."
                )
            ]
        )
        settings = _settings(enabled=True)

        result = await generate_draft(_pack(), _template(), provider=provider, settings=settings)

        section = result.sections[0]
        req = provider.requests[0]
        assert "<answer>" in req.messages[1].content
        assert isinstance(req.json_schema, dict)
        assert "Суд, рассмотрев представленные доказательства" in section.text
        assert section.needs_review is False
        assert not any("structured_output:" in g and "INVALID" in g for g in section.gaps)

    async def test_missing_wrapper_is_repaired(self) -> None:
        payload = {
            "answer": (
                "Суд установил обстоятельства дела и оценил представленные "
                "сторонами доказательства в их совокупности."
            ),
            "sections": [
                {
                    "section_id": "s1",
                    "title": "Установочная",
                    "text": (
                        "Суд установил обстоятельства дела и оценил представленные "
                        "сторонами доказательства в их совокупности."
                    ),
                    "citations": [],
                    "claims": [],
                }
            ],
            "citations": [{"document_id": "claim.pdf", "page": 1, "quote": "Истец просит взыскать 150000 руб."}],
            "facts": [],
            "norms": [],
            "needs_review": [],
            "gaps": [],
        }
        provider = _FakeProvider([json.dumps(payload, ensure_ascii=False)])
        settings = _settings(enabled=True)

        result = await generate_draft(_pack(), _template(), provider=provider, settings=settings)

        section = result.sections[0]
        assert "Суд установил обстоятельства дела" in section.text
        assert any("structured_output: format repaired" in g for g in section.gaps)

    async def test_invalid_json_triggers_format_repair_and_keeps_raw(self) -> None:
        bad = '<answer>{"answer": "Суд установил обстоятельства.", "sections": [</answer>'
        repaired = _valid_structured(
            "Суд установил обстоятельства дела после ремонта формата и оценил доказательства."
        )
        provider = _FakeProvider([bad, repaired])
        settings = _settings(enabled=True)

        result = await generate_draft(_pack(), _template(), provider=provider, settings=settings)

        section = result.sections[0]
        assert "после ремонта формата" in section.text
        assert section.raw_response == repaired
        assert len(provider.requests) >= 2
        # repair prompt should ask for JSON/wrapper only
        repair_prompt = provider.requests[1].messages[-1].content
        assert "Не меняй факты" in repair_prompt

    async def test_truncated_json_marks_needs_review_and_preserves_raw(self) -> None:
        truncated = '<answer>{"answer": "Суд установил", "sections": ['
        # second attempt also bad
        still_bad = '<answer>{"answer": "Суд установил", "sections": ['
        provider = _FakeProvider([truncated, still_bad, still_bad])
        settings = _settings(enabled=True)

        result = await generate_draft(_pack(), _template(), provider=provider, settings=settings)

        section = result.sections[0]
        assert section.needs_review is True
        assert section.raw_response
        assert any("structured_output:" in g for g in section.gaps)
        assert "TRUNCATED" in " ".join(section.gaps) or "INVALID_JSON" in " ".join(section.gaps)

    async def test_invalid_schema_marks_needs_review_no_fact_invention(self) -> None:
        # schema-invalid: missing required "sections"
        bad = (
            '<answer>{"answer": "Суд установил факт выплаты 999999 руб. '
            'по договору, однако это утверждение не подтверждено материалами."}</answer>'
        )
        repaired_same = bad
        provider = _FakeProvider([bad, repaired_same, repaired_same])
        settings = _settings(enabled=True)

        result = await generate_draft(_pack(), _template(), provider=provider, settings=settings)

        section = result.sections[0]
        assert section.needs_review is True
        assert "999999" not in section.text
        assert section.text == "" or "999999" not in section.text
        assert any("structured_output:" in g for g in section.gaps)
        assert section.raw_response

    async def test_no_fact_invention_on_empty_payload(self) -> None:
        # valid JSON but no usable text fields -> should not invent
        payload = {
            "answer": " ",
            "sections": [{"section_id": "s1", "title": "Вводная", "text": " ", "citations": [], "claims": []}],
            "citations": [],
            "facts": [],
            "norms": [],
            "needs_review": [],
            "gaps": [],
        }
        # This payload will fail schema validation (answer min_length) or be unusable.
        raw = "<answer>" + json.dumps(payload, ensure_ascii=False) + "</answer>"
        provider = _FakeProvider([raw, raw, raw])
        settings = _settings(enabled=True)

        result = await generate_draft(_pack(), _template(), provider=provider, settings=settings)

        section = result.sections[0]
        assert section.needs_review is True
        assert section.raw_response
        # no invented factual amount/date
        assert "999999" not in section.text
