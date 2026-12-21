from __future__ import annotations

import json
import sys
import types
from typing import Any

import pytest

from app.drafting.structured_output import (
    ParseStatus,
    parse_structured_answer,
)


def _install_schema_module(monkeypatch: pytest.MonkeyPatch, **attrs: Any) -> types.ModuleType:
    module = types.ModuleType("app.drafting.draft_output_schema")
    for name, value in attrs.items():
        setattr(module, name, value)
    monkeypatch.setitem(sys.modules, "app.drafting.draft_output_schema", module)
    return module


def _install_permissive_schema(monkeypatch: pytest.MonkeyPatch) -> None:
    """Install a permissive schema stub so tests are stable even if a real schema module exists."""
    _install_schema_module(monkeypatch, validate_draft_output=lambda _data: [])


class TestValid:
    def test_valid_answer_with_wrapper(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _install_permissive_schema(monkeypatch)
        raw = '<answer>{"claims":[{"id":"C-1"}],"status":"ok"}</answer>'

        result = parse_structured_answer(raw)

        assert result.status is ParseStatus.VALID
        assert result.ok is True
        assert result.is_repaired is False
        assert result.errors == []
        assert result.data == {"claims": [{"id": "C-1"}], "status": "ok"}
        assert result.raw == raw
        assert result.answer_text == '{"claims":[{"id":"C-1"}],"status":"ok"}'

    def test_valid_answer_ignores_whitespace(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _install_permissive_schema(monkeypatch)
        raw = """
        <answer>
        {
          "a": 1,
          "b": "text"
        }
        </answer>
        """

        result = parse_structured_answer(raw)

        assert result.status is ParseStatus.VALID
        assert result.data == {"a": 1, "b": "text"}
        assert result.raw == raw

    def test_uses_last_answer_block(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _install_permissive_schema(monkeypatch)
        raw = '<answer>{"first":true}</answer>\n<answer>{"second":true}</answer>'

        result = parse_structured_answer(raw)

        assert result.ok is True
        assert result.data == {"second": True}
        assert result.raw == raw


class TestInvalidJson:
    def test_invalid_json_inside_wrapper(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _install_permissive_schema(monkeypatch)
        raw = '<answer>{"a": 1,}</answer>'

        result = parse_structured_answer(raw)

        assert result.status is ParseStatus.INVALID_JSON
        assert result.ok is False
        assert result.data is None
        assert result.raw == raw
        assert result.answer_text == '{"a": 1,}'
        assert any("json_decode_error" in err for err in result.errors)

    def test_invalid_json_preserves_raw(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _install_permissive_schema(monkeypatch)
        raw = '<answer>not json at all</answer>'

        result = parse_structured_answer(raw)

        assert result.status is ParseStatus.INVALID_JSON
        assert result.raw == raw
        assert result.answer_text == "not json at all"


class TestMissingWrapper:
    def test_missing_wrapper_without_recoverable_json(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _install_permissive_schema(monkeypatch)
        raw = "just some text without json"

        result = parse_structured_answer(raw)

        assert result.status is ParseStatus.MISSING_WRAPPER
        assert result.ok is False
        assert result.data is None
        assert result.raw == raw
        assert "missing_wrapper" in result.errors

    def test_missing_wrapper_with_broken_json(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _install_permissive_schema(monkeypatch)
        raw = '{"a": '

        result = parse_structured_answer(raw)

        # No wrapper; JSON is broken. Must not be reported as valid.
        assert result.status in {ParseStatus.MISSING_WRAPPER, ParseStatus.INVALID_JSON, ParseStatus.TRUNCATED}
        assert result.ok is False
        assert result.raw == raw


class TestEmpty:
    def test_empty_string(self) -> None:
        result = parse_structured_answer("")

        assert result.status is ParseStatus.EMPTY_RESPONSE
        assert result.data is None
        assert result.raw == ""
        assert result.errors == ["empty_response"]

    def test_whitespace_only(self) -> None:
        raw = " \n\t  "
        result = parse_structured_answer(raw)

        assert result.status is ParseStatus.EMPTY_RESPONSE
        assert result.raw == raw

    def test_empty_answer_block(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _install_permissive_schema(monkeypatch)
        raw = "<answer>   \n  </answer>"

        result = parse_structured_answer(raw)

        assert result.status in {ParseStatus.INVALID_JSON, ParseStatus.MISSING_WRAPPER}
        assert result.ok is False
        assert result.raw == raw


class TestTruncated:
    def test_truncated_missing_closing_tag(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _install_permissive_schema(monkeypatch)
        raw = '<answer>{"a": 1, "b": 2}'

        result = parse_structured_answer(raw)

        assert result.status is ParseStatus.TRUNCATED
        assert result.ok is False
        assert result.raw == raw
        assert result.answer_text == '{"a": 1, "b": 2}'

    def test_truncated_json_inside_wrapper(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _install_permissive_schema(monkeypatch)
        raw = '<answer>{"a": 1, "b": {"c": </answer>'

        result = parse_structured_answer(raw)

        # Wrapper is closed but JSON is truncated/broken.
        assert result.status in {ParseStatus.TRUNCATED, ParseStatus.INVALID_JSON}
        assert result.ok is False
        assert result.raw == raw

    def test_truncated_unterminated_string(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _install_permissive_schema(monkeypatch)
        raw = '<answer>{"a": "hello</answer>'

        result = parse_structured_answer(raw)

        assert result.status in {ParseStatus.TRUNCATED, ParseStatus.INVALID_JSON}
        assert result.ok is False
        assert result.raw == raw


class TestFormatRepaired:
    def test_missing_wrapper_but_valid_json_is_repaired(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _install_permissive_schema(monkeypatch)
        raw = '{"claims": [], "summary": "ok"}'

        result = parse_structured_answer(raw)

        assert result.status is ParseStatus.FORMAT_REPAIRED
        assert result.ok is True
        assert result.is_repaired is True
        assert result.data == {"claims": [], "summary": "ok"}
        assert result.raw == raw
        assert "missing_wrapper" in result.repairs

    def test_missing_wrapper_with_code_fence_is_repaired(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _install_permissive_schema(monkeypatch)
        raw = """Here is the answer:
```json
{"claims": [{"id": "C-1"}]}
```
"""

        result = parse_structured_answer(raw)

        assert result.status is ParseStatus.FORMAT_REPAIRED
        assert result.ok is True
        assert result.data == {"claims": [{"id": "C-1"}]}
        assert result.raw == raw
        assert "missing_wrapper" in result.repairs

    def test_wrapper_with_code_fence_is_repaired(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _install_permissive_schema(monkeypatch)
        raw = """<answer>
```json
{"a": 1}
```
</answer>"""

        result = parse_structured_answer(raw)

        assert result.status is ParseStatus.FORMAT_REPAIRED
        assert result.ok is True
        assert result.data == {"a": 1}
        assert "removed_code_fence" in result.repairs
        assert result.raw == raw

    def test_wrapper_with_surrounding_json_envelope_noise(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _install_permissive_schema(monkeypatch)
        raw = '<answer>Result: {"a": 1} thank you</answer>'

        result = parse_structured_answer(raw)

        assert result.status is ParseStatus.FORMAT_REPAIRED
        assert result.ok is True
        assert result.data == {"a": 1}
        assert "extracted_json_envelope" in result.repairs

    def test_repair_does_not_change_semantic_content(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _install_permissive_schema(monkeypatch)
        payload = {
            "date": "01.05.2026",
            "amount": "150000.50",
            "citation": "ст. 333 ГК РФ",
            "fact": "Оплата не произведена",
        }
        raw = f"```json\n{json.dumps(payload, ensure_ascii=False)}\n```"

        result = parse_structured_answer(raw)

        assert result.ok is True
        assert result.data == payload
        # Ensure values are preserved exactly as parsed JSON values.
        assert result.data["date"] == "01.05.2026"
        assert result.data["amount"] == "150000.50"
        assert result.data["citation"] == "ст. 333 ГК РФ"
        assert result.data["fact"] == "Оплата не произведена"


class TestSchemaValidation:
    def test_schema_errors_reported(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def validate(_data: dict[str, Any]) -> list[str]:
            return ["claims: required", "meta.case_id: required"]

        _install_schema_module(monkeypatch, validate_draft_output=validate)
        raw = '<answer>{"foo": "bar"}</answer>'

        result = parse_structured_answer(raw)

        assert result.status is ParseStatus.INVALID_SCHEMA
        assert result.ok is False
        assert result.data == {"foo": "bar"}
        assert result.errors == ["claims: required", "meta.case_id: required"]
        assert result.raw == raw

    def test_schema_validator_accepts_valid_payload(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def validate(data: dict[str, Any]) -> list[str]:
            if "claims" not in data:
                return ["claims: required"]
            return []

        _install_schema_module(monkeypatch, validate_draft_output=validate)
        raw = '<answer>{"claims": []}</answer>'

        result = parse_structured_answer(raw)

        assert result.status is ParseStatus.VALID
        assert result.data == {"claims": []}

    def test_pydantic_like_model_schema(self, monkeypatch: pytest.MonkeyPatch) -> None:
        class FakeModel:
            @staticmethod
            def model_validate(data: dict[str, Any]) -> dict[str, Any]:
                if "claims" not in data:
                    raise ValueError("claims missing")
                return data

        _install_schema_module(monkeypatch, DraftOutputSchema=FakeModel)

        ok = parse_structured_answer('<answer>{"claims": [1]}</answer>')
        bad = parse_structured_answer('<answer>{"x": 1}</answer>')

        assert ok.status is ParseStatus.VALID
        assert bad.status is ParseStatus.INVALID_SCHEMA
        assert bad.data == {"x": 1}
        assert bad.errors

    def test_non_dict_json_is_schema_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _install_permissive_schema(monkeypatch)
        raw = '<answer>[1, 2, 3]</answer>'

        result = parse_structured_answer(raw)

        assert result.status is ParseStatus.INVALID_SCHEMA
        assert result.data is None
        assert any("root_must_be_object" in err for err in result.errors)


class TestRawPreserved:
    def test_raw_preserved_on_every_status(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _install_permissive_schema(monkeypatch)
        cases = [
            "",
            "not json",
            '<answer>{"a":1}</answer>',
            '<answer>{"a":</answer>',
            '{"a":1}',
        ]
        for raw in cases:
            result = parse_structured_answer(raw)
            assert result.raw == raw

    def test_raw_preserved_when_schema_fails(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def validate(_data: dict[str, Any]) -> list[str]:
            return ["bad"]

        _install_schema_module(monkeypatch, validate_draft_output=validate)
        raw = '<answer>{"a": 1}</answer>'

        result = parse_structured_answer(raw)

        assert result.status is ParseStatus.INVALID_SCHEMA
        assert result.raw == raw

