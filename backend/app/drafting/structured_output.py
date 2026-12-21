"""Structured-output parser for draft agent responses.

This module enforces the answer contract for model outputs:
- the answer must be wrapped in <answer>...</answer>
- the wrapper payload must be valid JSON
- the JSON must satisfy the draft output schema

Repairs are limited to format/wrapper/JSON-envelope normalization
(code fences, whitespace, missing wrapper extraction). Facts, dates,
amounts and citations are never modified.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

__all__ = [
    "ParseStatus",
    "StructuredParseResult",
    "parse_structured_answer",
]

_ANSWER_RE = re.compile(r"<answer\s*>(?P<body>.*?)</answer\s*>", re.DOTALL | re.IGNORECASE)
_ANSWER_OPEN_RE = re.compile(r"<answer\s*>", re.IGNORECASE)
_ANSWER_CLOSE_RE = re.compile(r"</answer\s*>", re.IGNORECASE)
_CODE_FENCE_RE = re.compile(
    r"```(?:json|JSON)?\s*(?P<body>.*?)\s*```",
    re.DOTALL,
)


class ParseStatus(StrEnum):
    """Machine-readable outcome of structured answer parsing."""

    VALID = "VALID"
    INVALID_JSON = "INVALID_JSON"
    INVALID_SCHEMA = "INVALID_SCHEMA"
    MISSING_WRAPPER = "MISSING_WRAPPER"
    EMPTY_RESPONSE = "EMPTY_RESPONSE"
    TRUNCATED = "TRUNCATED"
    FORMAT_REPAIRED = "FORMAT_REPAIRED"


@dataclass(slots=True)
class StructuredParseResult:
    """Result of parsing a model answer into structured draft JSON."""

    status: ParseStatus
    raw: str
    answer_text: str | None = None
    data: dict[str, Any] | None = None
    errors: list[str] = field(default_factory=list)
    repairs: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        """Whether the answer is usable as structured output."""
        return self.status in {ParseStatus.VALID, ParseStatus.FORMAT_REPAIRED}

    @property
    def is_repaired(self) -> bool:
        """Whether format-level repair was applied."""
        return self.status is ParseStatus.FORMAT_REPAIRED or bool(self.repairs)


def parse_structured_answer(raw: str) -> StructuredParseResult:
    """Parse a raw LLM response into validated structured draft output.

    The raw response is always preserved in the result. Only format-level
    extraction is performed (wrapper/fence/whitespace); semantic content is
    never rewritten.
    """
    raw_text = "" if raw is None else str(raw)
    if not raw_text.strip():
        return StructuredParseResult(
            status=ParseStatus.EMPTY_RESPONSE,
            raw=raw_text,
            errors=["empty_response"],
        )

    answer_text, wrapper_status, wrapper_repairs, wrapper_errors = _extract_answer_text(raw_text)
    if wrapper_status is ParseStatus.TRUNCATED:
        return StructuredParseResult(
            status=ParseStatus.TRUNCATED,
            raw=raw_text,
            answer_text=answer_text,
            errors=wrapper_errors,
            repairs=wrapper_repairs,
        )

    if answer_text is None:
        return StructuredParseResult(
            status=ParseStatus.MISSING_WRAPPER,
            raw=raw_text,
            errors=wrapper_errors or ["missing_wrapper"],
            repairs=wrapper_repairs,
        )

    candidate, json_repairs = _extract_json_candidate(answer_text)
    repairs = [*wrapper_repairs, *json_repairs]

    if not candidate.strip():
        # Empty answer block is treated as missing usable payload.
        if wrapper_status is ParseStatus.MISSING_WRAPPER:
            status = ParseStatus.MISSING_WRAPPER
            errors = ["missing_wrapper"]
        else:
            status = ParseStatus.INVALID_JSON
            errors = ["empty_answer"]
        return StructuredParseResult(
            status=status,
            raw=raw_text,
            answer_text=answer_text,
            errors=errors,
            repairs=repairs,
        )

    try:
        parsed = json.loads(candidate)
    except json.JSONDecodeError as exc:
        status = _classify_json_error(candidate, exc, wrapper_status=wrapper_status)
        errors = [f"json_decode_error:{exc.msg}"]
        if status is ParseStatus.MISSING_WRAPPER:
            errors = ["missing_wrapper", *errors]
        return StructuredParseResult(
            status=status,
            raw=raw_text,
            answer_text=answer_text,
            errors=errors,
            repairs=repairs,
        )

    if not isinstance(parsed, dict):
        return StructuredParseResult(
            status=ParseStatus.INVALID_SCHEMA,
            raw=raw_text,
            answer_text=answer_text,
            data=None,
            errors=["schema_error:root_must_be_object"],
            repairs=repairs,
        )

    schema_errors = _validate_schema(parsed)
    if schema_errors:
        return StructuredParseResult(
            status=ParseStatus.INVALID_SCHEMA,
            raw=raw_text,
            answer_text=answer_text,
            data=parsed,
            errors=schema_errors,
            repairs=repairs,
        )

    final_status = ParseStatus.FORMAT_REPAIRED if repairs else ParseStatus.VALID
    # Missing wrapper but successfully extracted/validated JSON is an explicit
    # repaired-format success per contract.
    if wrapper_status is ParseStatus.MISSING_WRAPPER:
        final_status = ParseStatus.FORMAT_REPAIRED
        if "missing_wrapper" not in repairs:
            repairs = ["missing_wrapper", *repairs]

    return StructuredParseResult(
        status=final_status,
        raw=raw_text,
        answer_text=answer_text,
        data=parsed,
        errors=[],
        repairs=repairs,
    )


def _extract_answer_text(raw: str) -> tuple[str | None, ParseStatus | None, list[str], list[str]]:
    """Extract answer payload.

    Returns (answer_text, wrapper_status, repairs, errors).
    wrapper_status is None for a normal present wrapper, MISSING_WRAPPER when
    no wrapper was found, or TRUNCATED when an opening tag has no closing tag.
    """
    matches = list(_ANSWER_RE.finditer(raw))
    if matches:
        last = matches[-1]
        answer_text = last.group("body").strip()
        repairs: list[str] = []
        # Multiple answer blocks: use last (matches reference parser behavior).
        # Outside text is ignored during extraction; this is not a content repair.
        return answer_text, None, repairs, []

    opens = list(_ANSWER_OPEN_RE.finditer(raw))
    closes = list(_ANSWER_CLOSE_RE.finditer(raw))
    if opens and not closes:
        # Wrapper started but never closed: treat as truncated.
        tail = raw[opens[-1].end() :].strip()
        return tail, ParseStatus.TRUNCATED, [], ["truncated_answer_wrapper"]

    # No wrapper. Try to recover JSON from the whole response as a format repair.
    recovered = _recover_json_text(raw)
    if recovered is not None:
        return recovered, ParseStatus.MISSING_WRAPPER, ["missing_wrapper"], []

    return None, ParseStatus.MISSING_WRAPPER, [], ["missing_wrapper"]


def _recover_json_text(raw: str) -> str | None:
    """Recover a JSON candidate from a wrapper-less response.

    This only extracts/normalizes format. It does not alter JSON semantics.
    """
    text = raw.strip()
    if not text:
        return None

    # Prefer fenced JSON if present.
    fences = list(_CODE_FENCE_RE.finditer(text))
    if fences:
        return fences[-1].group("body").strip()

    # Try raw text as JSON object/array candidate.
    candidate = _slice_json_envelope(text)
    if candidate is not None:
        return candidate.strip()

    # As a last resort, if it looks like JSON, return as-is for json.loads to decide.
    if text.startswith("{") or text.startswith("["):
        return text
    return None


def _extract_json_candidate(answer_text: str) -> tuple[str, list[str]]:
    """Normalize answer payload to a JSON candidate string."""
    text = answer_text.strip()
    repairs: list[str] = []

    fences = list(_CODE_FENCE_RE.finditer(text))
    if fences:
        # Use the last fenced block inside the answer.
        fenced = fences[-1].group("body").strip()
        if fenced != text:
            repairs.append("removed_code_fence")
        text = fenced

    # If model wrapped JSON in extra prose but included one JSON object, extract it.
    sliced = _slice_json_envelope(text)
    if sliced is not None and sliced.strip() != text.strip():
        # Only treat as repair when there is surrounding noise.
        prefix = text[: text.find(sliced)].strip()
        suffix = text[text.find(sliced) + len(sliced) :].strip()
        if prefix or suffix:
            repairs.append("extracted_json_envelope")
            text = sliced.strip()

    return text.strip(), repairs


def _slice_json_envelope(text: str) -> str | None:
    """Return the outermost JSON object/array slice if present."""
    starts: list[tuple[int, str]] = []
    for idx, ch in enumerate(text):
        if ch in "{[":
            starts.append((idx, ch))
    if not starts:
        return None

    # Prefer the first complete top-level envelope. This keeps the outer object
    # intact (instead of accidentally picking an inner array/object).
    for start, opener in starts:
        closer = "}" if opener == "{" else "]"
        end = _find_matching_bracket(text, start, opener, closer)
        if end is not None:
            return text[start : end + 1]
    return None


def _find_matching_bracket(text: str, start: int, opener: str, closer: str) -> int | None:
    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue

        if char == '"':
            in_string = True
        elif char == opener:
            depth += 1
        elif char == closer:
            depth -= 1
            if depth == 0:
                return index
    return None


def _classify_json_error(
    candidate: str,
    exc: json.JSONDecodeError,
    *,
    wrapper_status: ParseStatus | None,
) -> ParseStatus:
    """Classify JSON decode failures, distinguishing truncation when evident."""
    msg = (exc.msg or "").lower()
    truncated_markers = (
        "unterminated string",
        "unexpected end of json input",
        "expecting value",
        "expecting ',' delimiter",
        "expecting ':' delimiter",
        "expecting property name enclosed in double quotes",
    )
    looks_truncated = any(marker in msg for marker in truncated_markers)
    if looks_truncated and _looks_truncated_json(candidate):
        return ParseStatus.TRUNCATED
    # A wrapper-less broken payload is still primarily a missing/invalid format.
    if wrapper_status is ParseStatus.MISSING_WRAPPER:
        # Keep INVALID_JSON to signal payload was not parseable; caller adds context.
        return ParseStatus.INVALID_JSON
    return ParseStatus.INVALID_JSON


def _looks_truncated_json(text: str) -> bool:
    stripped = text.rstrip()
    if not stripped:
        return False
    # Obvious truncation: ends mid-token / mid-structure.
    if stripped.endswith((",", ":", "{", "[", "\"")):
        return True
    # Unbalanced brackets are a strong truncation signal.
    stack: list[str] = []
    in_string = False
    escaped = False
    for char in stripped:
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char in "{[":
            stack.append(char)
        elif (
            char == "}" and stack and stack[-1] == "{"
        ) or (char == "]" and stack and stack[-1] == "["):
            stack.pop()
    return in_string or bool(stack)


def _validate_schema(data: dict[str, Any]) -> list[str]:
    """Validate parsed JSON against draft_output_schema.

    Resolve the module through importlib so tests and future lazy imports can
    substitute it in ``sys.modules``; ``from package import name`` would keep
    returning the already-bound package attribute instead of the replacement.
    """
    try:
        import importlib

        schema_module = importlib.import_module("app.drafting.draft_output_schema")
    except Exception:
        # Schema module not available yet; accept structurally valid JSON object.
        # This keeps the parser usable in parallel development.
        return []

    # 1) explicit function returning errors; validate_draft_answer is the
    # canonical API of draft_output_schema and returns ValidationResult.
    for fn_name in (
        "validate_draft_answer",
        "validate_draft_output",
        "validate_structured_output",
        "validate",
    ):
        fn = getattr(schema_module, fn_name, None)
        if callable(fn):
            return _normalize_validation_result(fn(data))

    # 2) Pydantic model
    for attr in ("DraftOutputSchema", "DraftOutput", "StructuredDraftOutput"):
        model = getattr(schema_module, attr, None)
        if model is None:
            continue
        model_validate = getattr(model, "model_validate", None)
        if callable(model_validate):
            try:
                model_validate(data)
            except Exception as exc:  # noqa: BLE001 - validation errors are surfaced as strings
                return _errors_from_exception(exc)
            return []

    # 3) JSON schema dict + optional jsonschema validator
    for attr in ("DRAFT_OUTPUT_JSON_SCHEMA", "DRAFT_OUTPUT_SCHEMA", "JSON_SCHEMA"):
        schema = getattr(schema_module, attr, None)
        if isinstance(schema, dict):
            return _validate_json_schema_dict(data, schema)

    # 4) Fallback: module exists but unknown API - do a minimal sanity check.
    if not isinstance(data, dict):
        return ["schema_error:root_must_be_object"]
    return []


def _normalize_validation_result(result: Any) -> list[str]:
    if result is None:
        return []
    if result is True:
        return []
    if result is False:
        return ["schema_error:invalid"]
    if isinstance(result, list):
        return [str(item) for item in result if str(item)]
    if isinstance(result, tuple):
        return [str(item) for item in result if str(item)]
    if isinstance(result, str):
        return [result] if result else []
    # Support objects like ValidationResult(ok=False, errors=[...])
    ok = getattr(result, "ok", None)
    errors = getattr(result, "errors", None)
    if ok is True:
        return []
    if errors is not None:
        if isinstance(errors, (list, tuple)):
            return [str(item) for item in errors if str(item)]
        return [str(errors)]
    return [str(result)]


def _errors_from_exception(exc: Exception) -> list[str]:
    # Pydantic v2 ValidationError has .errors()
    errors_fn = getattr(exc, "errors", None)
    if callable(errors_fn):
        try:
            items = errors_fn()
        except Exception:  # noqa: BLE001
            items = None
        if isinstance(items, list):
            out: list[str] = []
            for item in items:
                if isinstance(item, dict):
                    loc = item.get("loc")
                    msg = item.get("msg") or str(item)
                    if isinstance(loc, (list, tuple)) and loc:
                        loc_text = ".".join(str(part) for part in loc)
                        out.append(f"{loc_text}: {msg}")
                    else:
                        out.append(str(msg))
                else:
                    out.append(str(item))
            return out or [str(exc)]
    return [str(exc)]


def _validate_json_schema_dict(data: dict[str, Any], schema: dict[str, Any]) -> list[str]:
    try:
        jsonschema = __import__("jsonschema")
    except Exception:
        # jsonschema not installed; do minimal required/type checks from schema.
        return _minimal_schema_check(data, schema)

    validator_cls = getattr(jsonschema, "Draft7Validator", None)
    if validator_cls is None:
        return _minimal_schema_check(data, schema)
    validator = validator_cls(schema)
    errors: list[str] = []
    for err in validator.iter_errors(data):
        path = ".".join(str(part) for part in err.path)
        errors.append(f"{path}: {err.message}" if path else str(err.message))
    return errors


def _minimal_schema_check(data: dict[str, Any], schema: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    required = schema.get("required")
    if isinstance(required, list):
        for key in required:
            if isinstance(key, str) and key not in data:
                errors.append(f"{key}: required")
    properties = schema.get("properties")
    if isinstance(properties, dict):
        for key, prop in properties.items():
            if key not in data or not isinstance(prop, dict):
                continue
            expected = prop.get("type")
            if isinstance(expected, str) and not _matches_json_type(data[key], expected):
                errors.append(f"{key}: expected {expected}")
    return errors


def _matches_json_type(value: Any, expected: str) -> bool:
    mapping: dict[str, tuple[type, ...] | type] = {
        "object": dict,
        "array": list,
        "string": str,
        "integer": int,
        "number": (int, float),
        "boolean": bool,
        "null": type(None),
    }
    py_type = mapping.get(expected)
    if py_type is None:
        return True
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    return isinstance(value, py_type)


