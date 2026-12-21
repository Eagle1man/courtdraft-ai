"""Парсер XML-вызовов DR Tulu 2.

Формат tool-call:
  <tool_call><function=NAME><parameter=KEY>VALUE</parameter></function></tool_call>

Финальный ответ:
  <answer>{...json...}</answer>
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any


_TOOL_CALL_RE = re.compile(
    r"<tool_call>\s*<function=(?P<name>[^>]+)>(?P<body>.*?)</function>\s*</tool_call>",
    re.DOTALL,
)
_PARAM_RE = re.compile(
    r"<parameter=(?P<key>[^>]+)>(?P<value>.*?)</parameter>",
    re.DOTALL,
)
_ANSWER_RE = re.compile(r"<answer>(?P<body>.*?)</answer>", re.DOTALL)


@dataclass
class ToolCall:
    name: str
    parameters: dict[str, str] = field(default_factory=dict)
    raw: str = ""


@dataclass
class ParsedResponse:
    tool_calls: list[ToolCall] = field(default_factory=list)
    answer_text: str | None = None
    answer_json: dict[str, Any] | None = None
    answer_parse_error: str | None = None


def parse_tool_calls(text: str) -> list[ToolCall]:
    """Извлекает все tool_call из текста в порядке появления."""
    calls: list[ToolCall] = []
    for match in _TOOL_CALL_RE.finditer(text or ""):
        name = match.group("name").strip()
        body = match.group("body") or ""
        params: dict[str, str] = {}
        for p in _PARAM_RE.finditer(body):
            key = p.group("key").strip()
            value = p.group("value")
            if value.startswith("\n"):
                value = value[1:]
            if value.endswith("\n"):
                value = value[:-1]
            params[key] = value
        calls.append(ToolCall(name=name, parameters=params, raw=match.group(0)))
    return calls


def extract_answer(text: str) -> tuple[str | None, dict[str, Any] | None, str | None]:
    """Возвращает (raw_answer_text, parsed_json_or_none, error_or_none)."""
    matches = list(_ANSWER_RE.finditer(text or ""))
    if not matches:
        return None, None, None
    raw = matches[-1].group("body").strip()
    if not raw:
        return "", None, "empty_answer"
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", raw, re.DOTALL)
        candidate = fenced.group(1) if fenced else raw
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError as exc:
            return raw, None, f"json_decode_error: {exc}"
    if not isinstance(parsed, dict):
        return raw, None, "answer_not_object"
    return raw, parsed, None


def parse_response(text: str) -> ParsedResponse:
    """Парсит ответ модели DR Tulu: tool-calls и/или финальный <answer>."""
    answer_text, answer_json, answer_error = extract_answer(text)
    return ParsedResponse(
        tool_calls=parse_tool_calls(text),
        answer_text=answer_text,
        answer_json=answer_json,
        answer_parse_error=answer_error,
    )


def validate_tool_call(call: ToolCall, allowed_tools: set[str] | None = None) -> list[str]:
    """Простая структурная валидация tool-call."""
    errors: list[str] = []
    if not call.name:
        errors.append("empty_name")
    if allowed_tools is not None and call.name not in allowed_tools:
        errors.append("unknown_tool")
    for key, value in call.parameters.items():
        if not key:
            errors.append("empty_param_key")
        if value is None:
            errors.append(f"null_param:{key}")
    return errors
