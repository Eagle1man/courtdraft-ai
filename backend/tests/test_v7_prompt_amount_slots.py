from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
V7_SCRIPT = ROOT / "scripts" / "kaggle" / "v15_eval" / "v7" / "prompt_amount_slots.py"
V6_PATCH = ROOT / "scripts" / "kaggle" / "patch_draft_prompts.py"


def _load_module(name: str, path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load module {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


v7 = _load_module("v7_prompt_amount_slots_testmod", V7_SCRIPT)
v6 = _load_module("patch_draft_prompts_v6_ref", V6_PATCH)


def _draft_messages(*, with_tool: bool = False) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": "Системная инструкция."},
        {"role": "user", "content": "Сформируй проект судебного акта."},
    ]
    if with_tool:
        messages.append(
            {
                "role": "tool",
                "name": "get_case_bundle",
                "content": "Документ 1: исковое заявление. Сумма 100 рублей.",
            }
        )
    messages.append({"role": "assistant", "content": "Черновик"})
    return messages


def _first_system(messages: list[dict[str, Any]]) -> str:
    for message in messages:
        if isinstance(message, dict) and message.get("role") == "system":
            content = message.get("content")
            if isinstance(content, str):
                return content
    raise AssertionError("no system message")


class TestV7PromptAmountSlots:
    def test_describe_has_version_and_marker(self) -> None:
        meta = v7.describe()
        assert meta["version"] == v7.V7_ADDENDUM_VERSION
        assert meta["marker"] == v7.V7_ADDENDUM_MARKER
        assert isinstance(meta["chars"], int)
        assert meta["chars"] <= meta["max_chars"]

    def test_addendum_contains_required_markers_and_rules(self) -> None:
        text = v7.V7_AMOUNT_SLOTS_ADDENDUM
        lower = text.lower()
        assert text.startswith(v7.V7_ADDENDUM_MARKER)
        # B: итоговая сумма / просительная часть / арифметика
        for anchor in [
            "итогов",
            "просительн",
            "прошу взыскать",
            "итого",
            "основной долг",
            "проценты/неустойка",
            "госпошлина",
            "не выбирай число молча",
            "добавь gap",
        ]:
            assert anchor.lower() in lower, anchor
        # A: чек-лист слотов и формат подтверждения/gap
        for anchor in [
            "чек-лист слотов",
            "предмет/итоговая сумма",
            "позиция по протоколу",
            "период/основание долга",
            "процессуальные действия",
            "отказ от иска",
            "признание иска",
            "неявка",
            "мировое соглашение",
            "(doc_id, дословная цитата)",
            "требует проверки специалистом:",
            "пустой слот без gap",
        ]:
            assert anchor.lower() in lower, anchor
        # grounding / safety
        for anchor in [
            "дословно присутствовать",
            "00_case_info",
            "нельзя создавать процессуальное событие",
            "нельзя выдумывать факты",
            "только проект судебного акта",
        ]:
            assert anchor.lower() in lower, anchor

    def test_apply_is_idempotent_and_keeps_single_marker(self) -> None:
        messages = _draft_messages(with_tool=True)
        once, changed_once = v7.apply_amount_slots_addendum(messages)
        twice, changed_twice = v7.apply_amount_slots_addendum(once)

        assert changed_once is True
        assert changed_twice is False
        system = _first_system(twice)
        assert system.count(v7.V7_ADDENDUM_MARKER) == 1
        assert system.startswith("Системная инструкция.")

    def test_does_not_touch_v6_addendum_and_preserves_message_order(self) -> None:
        messages = _draft_messages(with_tool=True)
        # Simulate v6 already applied.
        v6_patched, v6_changed = v6.patch_record(
            {
                "id": "d1",
                "task": "draft",
                "messages": messages,
                "expected": {"kind": "draft"},
                "meta": {},
            }
        )
        assert v6_changed is True
        v6_messages = v6_patched["messages"]

        patched, changed = v7.apply_amount_slots_addendum(v6_messages)

        assert changed is True
        roles = [m.get("role") for m in patched]
        assert roles == [m.get("role") for m in v6_messages]
        # v6 markers remain exactly once.
        system = _first_system(patched)
        user = [m["content"] for m in patched if m.get("role") == "user"][0]
        assert system.count(v6.SYSTEM_ADDENDUM) == 1
        assert user.count(v6.USER_ADDENDUM) == 1
        assert system.count(v7.V7_ADDENDUM_MARKER) == 1
        # v7 is after v6 system addendum (separate block, not replacing).
        assert system.index(v6.SYSTEM_ADDENDUM) < system.index(v7.V7_ADDENDUM_MARKER)

    def test_empty_messages_and_no_system(self) -> None:
        empty: list[dict[str, Any]] = []
        patched_empty, changed_empty = v7.apply_amount_slots_addendum(empty)
        assert changed_empty is True
        assert patched_empty[0]["role"] == "system"
        assert v7.V7_ADDENDUM_MARKER in patched_empty[0]["content"]

        no_system = [{"role": "user", "content": "Вопрос"}]
        patched, changed = v7.apply_amount_slots_addendum(no_system)
        assert changed is True
        assert patched[0]["role"] == "system"
        assert patched[1]["role"] == "user"
        assert patched[1]["content"] == "Вопрос"

    def test_original_messages_not_mutated(self) -> None:
        messages = _draft_messages()
        original = [dict(m) for m in messages]
        patched, changed = v7.apply_amount_slots_addendum(messages)
        assert changed is True
        assert messages == original
        assert patched is not messages

    def test_no_case_identifiers_or_case_numbers(self) -> None:
        text = v7.V7_AMOUNT_SLOTS_ADDENDUM.lower()
        forbidden = [
            "lora-case",
            "gold-case",
            "draft-01",
            "draft-06",
            "case-044",
            "case-033",
            "case-045",
            "9819",
            "9918",
            "4471",
            "33561",
            "1206",
            "5341",
            "3096",
        ]
        for token in forbidden:
            assert token.lower() not in text, token

    def test_length_budget(self) -> None:
        assert len(v7.V7_AMOUNT_SLOTS_ADDENDUM) <= v7.V7_MAX_CHARS
        assert len(v7.V7_AMOUNT_SLOTS_ADDENDUM) < 4000
