"""Починка траекторий: заглушка поиска не должна попадать в обучение."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "kaggle"))

from repair_fact_trajectories import (  # noqa: E402
    PLACEHOLDER_QUERY,
    repair_messages,
    repair_row,
    validate_row,
)


def _tool_call(query: str) -> dict:
    return {
        "type": "function",
        "function": {"name": "search", "arguments": {"query": query}},
    }


def _row(query: str) -> dict:
    return {
        "id": "case-fact-01",
        "meta": {"tool_calls": 2},
        "messages": [
            {"role": "system", "content": "system"},
            {"role": "user", "content": "Вопрос про документ"},
            {"role": "assistant", "content": "", "tool_calls": [_tool_call(query)]},
            {
                "role": "tool",
                "content": json.dumps({"tool": "search", "query": query}),
            },
            {"role": "assistant", "content": "", "tool_calls": [
                {"type": "function", "function": {"name": "webterminal",
                 "arguments": {"command": "browse doc"}}}
            ]},
            {"role": "tool", "content": '{"tool": "webterminal", "output": "текст"}'},
            {"role": "assistant", "content": '{"answer": "ok"}'},
        ],
    }


def test_placeholder_search_step_is_removed() -> None:
    row = _row(PLACEHOLDER_QUERY)
    removed = repair_row(row)
    assert removed == 1
    assert PLACEHOLDER_QUERY not in str(row)
    assert [m["role"] for m in row["messages"]] == [
        "system",
        "user",
        "assistant",
        "tool",
        "assistant",
    ]
    assert row["meta"]["tool_calls"] == 1


def test_meaningful_query_is_kept() -> None:
    row = _row("задолженность по кредиту")
    assert repair_row(row) == 0
    assert len(row["messages"]) == 7


def test_validation_accepts_repaired_row() -> None:
    row = _row(PLACEHOLDER_QUERY)
    repair_row(row)
    assert validate_row(row) == []


def test_validation_rejects_placeholder() -> None:
    row = _row(PLACEHOLDER_QUERY)
    assert "placeholder still present" in validate_row(row)


def test_messages_only_returns_copy() -> None:
    messages = _row(PLACEHOLDER_QUERY)["messages"]
    repaired, removed = repair_messages(messages)
    assert removed == 1
    assert len(repaired) == 5
    assert len(messages) == 7
