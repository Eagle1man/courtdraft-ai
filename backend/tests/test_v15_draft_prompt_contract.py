"""Контракт промпта draft-задач: маркеры, порядок патча и инъекции доказательств."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
PATCH_SCRIPT = ROOT / "scripts" / "kaggle" / "patch_draft_prompts.py"
EVIDENCE_SCRIPT = ROOT / "scripts" / "kaggle" / "v15_eval" / "draft_evidence.py"


def _load_module(name: str, path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Не удалось загрузить модуль {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


patcher = _load_module("patch_draft_prompts_contract", PATCH_SCRIPT)
evidence = _load_module("draft_evidence_contract", EVIDENCE_SCRIPT)


def _draft_record(
    record_id: str = "d1",
    system_text: str = "Системная инструкция.",
    user_text: str = "Составь проект судебного акта.",
    *,
    with_tool: bool = True,
) -> dict[str, Any]:
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system_text},
        {"role": "user", "content": user_text},
    ]
    if with_tool:
        messages.append(
            {
                "role": "tool",
                "name": "get_case_bundle",
                "content": "Документ 1: Исковое заявление. Истец просит взыскать долг.",
            }
        )
    messages.append({"role": "assistant", "content": "Черновик"})
    return {
        "id": record_id,
        "task": "draft",
        "messages": messages,
        "expected": {"kind": "draft"},
        "meta": {"source": "test"},
    }


def _non_draft_record() -> dict[str, Any]:
    return {
        "id": "f1",
        "task": "fact",
        "messages": [
            {"role": "system", "content": "Системная инструкция."},
            {"role": "user", "content": "Вопрос по фактам."},
            {
                "role": "tool",
                "name": "lookup",
                "content": "Факт: сумма 100 руб.",
            },
            {"role": "assistant", "content": "Ответ"},
        ],
        "expected": {"kind": "fact"},
        "meta": {"source": "test"},
    }


def _user_content(record: dict[str, Any]) -> str:
    users = [
        m["content"]
        for m in record["messages"]
        if isinstance(m, dict) and m.get("role") == "user" and isinstance(m.get("content"), str)
    ]
    assert users, "в записи нет user-сообщения"
    return users[-1]


def _system_content(record: dict[str, Any]) -> str:
    systems = [
        m["content"]
        for m in record["messages"]
        if isinstance(m, dict) and m.get("role") == "system" and isinstance(m.get("content"), str)
    ]
    assert systems, "в записи нет system-сообщения"
    return systems[0]


class TestDraftPromptContract:
    def test_addendums_contain_required_constraints(self) -> None:
        # Контракт: модель должна опираться на дословные предложения/цитаты из дела.
        assert "дословные предложения" in patcher.SYSTEM_ADDENDUM
        assert "citations.quote" in patcher.SYSTEM_ADDENDUM
        # Контракт: явный запрет отказа/замены проекта общей фразой об отсутствии подтверждений.
        assert "Не отказывайся от всей задачи целиком" in patcher.USER_ADDENDUM
        assert "об отсутствии подтверждений" in patcher.USER_ADDENDUM

    def test_user_addendum_contains_all_required_anchors(self) -> None:
        # Контракт: маркеры, на которые завязаны выбор значимых фактов и машинные проверки.
        required_anchors = [
            "Верни частичный проект даже при неполных материалах.",
            "что именно просит истец",
            "предмет и сумму требования",
            "позиции сторон из протокола",
            "отказ от иска",
            "признание",
            "неявку",
            "citations.quote",
            "«ТРЕБУЕТ ПРОВЕРКИ СПЕЦИАЛИСТОМ»",
            "gaps",
            "needs_review=true",
            "Не отказывайся от всей задачи целиком",
        ]
        for anchor in required_anchors:
            assert anchor in patcher.USER_ADDENDUM, (
                f"В USER_ADDENDUM отсутствует обязательный якорь: {anchor!r}"
            )

    def test_patch_record_is_idempotent_for_draft(self) -> None:
        record = _draft_record()

        patched_once, changed_once = patcher.patch_record(record)
        patched_twice, changed_twice = patcher.patch_record(patched_once)

        assert changed_once is True
        assert changed_twice is False

        system = _system_content(patched_twice)
        user = _user_content(patched_twice)
        assert system.count(patcher.SYSTEM_ADDENDUM) == 1
        assert user.count(patcher.USER_ADDENDUM) == 1
        # Исходный текст сохранён как префикс.
        assert system.startswith("Системная инструкция.")
        assert user.startswith("Составь проект судебного акта.")

    def test_patch_then_inject_keeps_both_markers_and_original_text(self) -> None:
        original_question = "Составь проект судебного акта по материалам дела."
        record = _draft_record(user_text=original_question, with_tool=True)

        patched, patch_changed = patcher.patch_record(record)
        injected, inject_changed = evidence.inject_evidence(patched)

        assert patch_changed is True
        assert inject_changed is True

        user = _user_content(injected)
        assert patcher.USER_ADDENDUM in user
        assert evidence.EVIDENCE_MARKER in user
        assert original_question in user
        # Инъекция не должна затронуть system-маркер.
        system = _system_content(injected)
        assert system.count(patcher.SYSTEM_ADDENDUM) == 1

    def test_non_draft_record_unchanged_by_patch_and_injection(self) -> None:
        record = _non_draft_record()
        original = {
            "id": record["id"],
            "task": record["task"],
            "messages": [dict(m) for m in record["messages"]],
            "expected": dict(record["expected"]),
            "meta": dict(record["meta"]),
        }

        patched, patch_changed = patcher.patch_record(record)
        injected, inject_changed = evidence.inject_evidence(record)

        assert patch_changed is False
        assert inject_changed is False
        # Объект не должен меняться (функции возвращают исходную запись).
        assert patched is record
        assert injected is record
        assert record == original

    def test_patch_and_inject_order_both_markers_present(self) -> None:
        """Порядок не ломает маркеры для типовой записи с одним user-сообщением.

        В package.py используется порядок «патч -> инъекция». Обратный порядок
        тоже даёт оба маркера, потому что patch_record патчит первое user-сообщение
        по наличию USER_ADDENDUM, а inject_evidence дописывает evidence в последнее
        user-сообщение и не трогает системный addendum. Для записей с одним
        user-сообщением (штатный формат eval) оба порядка эквивалентны по маркерам.
        """
        original_question = "Составь проект судебного акта."

        # Порядок как в package.py: патч -> инъекция.
        rec_pi = _draft_record(record_id="pi", user_text=original_question, with_tool=True)
        patched_pi, _ = patcher.patch_record(rec_pi)
        injected_pi, inj_pi = evidence.inject_evidence(patched_pi)

        # Обратный порядок: инъекция -> патч.
        rec_ip = _draft_record(record_id="ip", user_text=original_question, with_tool=True)
        injected_ip, inj_ip_first = evidence.inject_evidence(rec_ip)
        patched_ip, patch_ip = patcher.patch_record(injected_ip)

        assert inj_pi is True
        assert inj_ip_first is True
        assert patch_ip is True

        for result in (injected_pi, patched_ip):
            user = _user_content(result)
            system = _system_content(result)
            assert patcher.USER_ADDENDUM in user
            assert evidence.EVIDENCE_MARKER in user
            assert original_question in user
            assert patcher.SYSTEM_ADDENDUM in system
            # Маркеры не дублируются.
            assert user.count(patcher.USER_ADDENDUM) == 1
            assert user.count(evidence.EVIDENCE_MARKER) == 1
            assert system.count(patcher.SYSTEM_ADDENDUM) == 1

    def test_injection_skips_when_no_tool_messages(self) -> None:
        record = _draft_record(with_tool=False)

        injected, changed = evidence.inject_evidence(record)

        assert changed is False
        assert injected is record
        user = _user_content(injected)
        assert evidence.EVIDENCE_MARKER not in user
        # Исходный вопрос не испорчен.
        assert user == "Составь проект судебного акта."
