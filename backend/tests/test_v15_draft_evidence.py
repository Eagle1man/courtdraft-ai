"""Тесты переноса материалов дела в draft-промпт v15."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest


def _load_module():
    root = Path(__file__).resolve().parents[2]
    module_path = root / "scripts" / "kaggle" / "v15_eval" / "draft_evidence.py"
    if not module_path.exists():
        pytest.skip(f"draft_evidence.py отсутствует: {module_path}", allow_module_level=True)
    spec = importlib.util.spec_from_file_location("draft_evidence_under_test", module_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


d = _load_module()


def _draft_record(*, tool_contents: list[str] | None = None, user_text: str = "Составь проект.") -> dict:
    messages: list[dict] = [
        {"role": "system", "content": "Ты судья."},
        {"role": "user", "content": "Найди материалы."},
        {"role": "assistant", "content": "Ищу.", "tool_calls": [{"id": "c1"}]},
    ]
    for content in tool_contents or []:
        messages.append({"role": "tool", "name": "search", "content": content})
    messages.append({"role": "user", "content": user_text})
    return {"id": "case-1", "task": "draft", "messages": messages}


def test_injects_evidence_into_last_user_message() -> None:
    record = _draft_record(tool_contents=["Факт: долг 9 918 руб. 68 коп."])

    result, changed = d.inject_evidence(record)

    assert changed is True
    assert result is not record
    assert result["messages"] is not record["messages"]
    assert record["messages"][-1]["content"] == "Составь проект."  # исходник не мутирован
    content = result["messages"][-1]["content"]
    assert content.startswith("Составь проект.")
    assert d.EVIDENCE_MARKER in content
    assert "Факт: долг 9 918 руб. 68 коп." in content
    # Предыдущие сообщения не тронуты.
    assert result["messages"][0] == record["messages"][0]


def test_non_draft_record_is_not_changed() -> None:
    record = {
        "id": "case-2",
        "task": "fact",
        "messages": [
            {"role": "user", "content": "Вопрос"},
            {"role": "tool", "content": "Материал"},
        ],
    }

    result, changed = d.inject_evidence(record)

    assert changed is False
    assert result is record


def test_idempotent_second_call_does_not_duplicate() -> None:
    record = _draft_record(tool_contents=["Материал дела"])

    once, changed_once = d.inject_evidence(record)
    twice, changed_twice = d.inject_evidence(once)

    assert changed_once is True
    assert changed_twice is False
    assert twice is once
    assert once["messages"][-1]["content"].count(d.EVIDENCE_MARKER) == 1
    assert once["messages"][-1]["content"].count("Материал дела") == 1


def test_no_tool_messages_returns_unchanged() -> None:
    record = {
        "id": "case-3",
        "task": "draft",
        "messages": [
            {"role": "system", "content": "Ты судья."},
            {"role": "user", "content": "Составь проект."},
        ],
    }

    result, changed = d.inject_evidence(record)

    assert changed is False
    assert result is record


def test_deduplicates_identical_tool_messages() -> None:
    record = _draft_record(tool_contents=["Один и тот же текст", "Один и тот же текст", "Другой текст"])

    result, changed = d.inject_evidence(record)

    assert changed is True
    content = result["messages"][-1]["content"]
    assert content.count("Один и тот же текст") == 1
    assert "Другой текст" in content


def test_ignores_empty_and_non_string_tool_content() -> None:
    messages = [
        {"role": "user", "content": "Составь проект."},
        {"role": "tool", "content": "   "},
        {"role": "tool", "content": None},
        {"role": "tool", "content": 123},
        {"role": "tool", "content": "Реальный материал"},
    ]
    record = {"id": "case-4", "task": "draft", "messages": messages}

    result, changed = d.inject_evidence(record)

    assert changed is True
    content = result["messages"][-1]["content"]
    assert "Реальный материал" in content
    assert "None" not in content


def test_truncates_by_limit() -> None:
    big_block = "A" * (d.MAX_EVIDENCE_CHARS + 500)
    record = _draft_record(tool_contents=[big_block])

    result, changed = d.inject_evidence(record)

    assert changed is True
    content = result["messages"][-1]["content"]
    marker_pos = content.index(d.EVIDENCE_MARKER)
    evidence = content[marker_pos:]
    assert len(evidence) <= d.MAX_EVIDENCE_CHARS + len("\n[...обрезано по лимиту контекста]")
    assert evidence.endswith("[...обрезано по лимиту контекста]")


def test_inject_all_returns_stats() -> None:
    records = [
        _draft_record(tool_contents=["Материал"]),
        {"id": "case-2", "task": "fact", "messages": [{"role": "user", "content": "x"}]},
        {"id": "case-3", "task": "draft", "messages": [{"role": "user", "content": "без тулов"}]},
    ]

    result, stats = d.inject_all(records)

    assert stats == {"total": 3, "draft": 2, "injected": 1}
    assert len(result) == 3
    assert result[0] is not records[0]
    assert result[1] is records[1]
    assert result[2] is records[2]
    # Исходный список не мутирован.
    assert records[0]["messages"][-1]["content"] == "Составь проект."


def test_process_jsonl_writes_injected_records(tmp_path: Path) -> None:
    src = tmp_path / "eval.jsonl"
    out = tmp_path / "out" / "eval.jsonl"
    records = [
        _draft_record(tool_contents=["Доказательство по делу"]),
        {"id": "case-2", "task": "fact", "messages": [{"role": "user", "content": "вопрос"}]},
    ]
    src.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n",
        encoding="utf-8",
    )

    stats = d.process_jsonl(src, out)

    assert stats == {"total": 2, "draft": 1, "injected": 1}
    assert out.exists()
    written = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(written) == 2
    assert d.EVIDENCE_MARKER in written[0]["messages"][-1]["content"]
    assert "Доказательство по делу" in written[0]["messages"][-1]["content"]
    assert written[1] == records[1]


def test_process_jsonl_raises_on_broken_jsonl(tmp_path: Path) -> None:
    src = tmp_path / "broken.jsonl"
    src.write_text('{"ok": 1}\n{not json}\n', encoding="utf-8")

    with pytest.raises(d.EvidenceError, match="invalid JSONL at line 2"):
        d.process_jsonl(src, tmp_path / "out.jsonl")


def test_process_jsonl_raises_on_non_object_record(tmp_path: Path) -> None:
    src = tmp_path / "bad.jsonl"
    src.write_text('["not", "an", "object"]\n', encoding="utf-8")

    with pytest.raises(d.EvidenceError, match="must be an object"):
        d.process_jsonl(src, tmp_path / "out.jsonl")


def test_inject_evidence_rejects_non_dict_record() -> None:
    with pytest.raises(d.EvidenceError, match="record must be an object"):
        d.inject_evidence(["not", "a", "dict"])  # type: ignore[arg-type]


def test_inject_evidence_rejects_draft_without_messages() -> None:
    with pytest.raises(d.EvidenceError, match="has no messages"):
        d.inject_evidence({"id": "x", "task": "draft"})


def test_no_user_message_returns_unchanged() -> None:
    record = {
        "id": "case-5",
        "task": "draft",
        "messages": [
            {"role": "system", "content": "Ты судья."},
            {"role": "tool", "content": "Материал"},
        ],
    }

    result, changed = d.inject_evidence(record)

    assert changed is False
    assert result is record
