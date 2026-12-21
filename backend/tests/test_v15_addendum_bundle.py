"""Интеграционный контракт: якоря draft-addendum доходят до модели и проверяются fail-closed.

Покрывает связку patch_draft_prompts.patch_record -> package.verify_draft_prompt_markers.
Не дублирует unit-проверку самой константы USER_ADDENDUM.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest


def _load_package_module():
    root = Path(__file__).resolve().parents[2]
    module_path = root / "scripts" / "kaggle" / "v15_eval" / "package.py"
    if not module_path.exists():
        pytest.skip(f"package.py отсутствует: {module_path}", allow_module_level=True)
    spec = importlib.util.spec_from_file_location("v15_package_under_test", module_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


package = _load_package_module()
patch = package._load_draft_patch_module()
evidence = package._load_evidence_module()


# Якоря контракта из задачи: должны быть дословно в итоговом user-сообщении draft.
REQUIRED_USER_ANCHORS = [
    "что именно просит истец",
    "предмет и сумму требования",
    "позиции сторон из протокола",
    "отказ от иска",
    "признание",
    "неявку",
]


def _draft_record() -> dict[str, object]:
    return {
        "id": "draft-1",
        "task": "draft",
        "messages": [
            {"role": "system", "content": "Системный промпт."},
            {"role": "user", "content": "Составь проект судебного акта."},
        ],
    }


def _user_content(record: dict[str, object]) -> str:
    messages = record.get("messages")
    assert isinstance(messages, list)
    for message in messages:
        if isinstance(message, dict) and message.get("role") == "user":
            content = message.get("content")
            assert isinstance(content, str)
            return content
    raise AssertionError("user-сообщение не найдено")


def _write_eval_jsonl(staging: Path, records: list[dict[str, object]]) -> Path:
    eval_path = staging / "pilot_drtulu" / "eval.jsonl"
    eval_path.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps(record, ensure_ascii=False) for record in records]
    eval_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return eval_path


def test_patch_record_user_message_contains_all_contract_anchors() -> None:
    """После patch_record итоговый user-сообщение содержит все якоря контракта."""
    patched, changed = patch.patch_record(_draft_record())

    assert changed is True
    content = _user_content(patched)
    missing = [anchor for anchor in REQUIRED_USER_ANCHORS if anchor not in content]
    assert not missing, "В user-сообщении после patch_record нет якорей: " + ", ".join(missing)


def test_verify_draft_prompt_markers_accepts_patched_staging(tmp_path: Path) -> None:
    """Корректно пропатченная draft-запись проходит verify_draft_prompt_markers."""
    patched, changed = patch.patch_record(_draft_record())
    assert changed is True

    staging = tmp_path / "bundle"
    _write_eval_jsonl(staging, [patched])

    result = package.verify_draft_prompt_markers(staging)

    assert result == 1


def test_verify_draft_prompt_markers_fails_closed_when_user_addendum_removed(tmp_path: Path) -> None:
    """Удаление USER_ADDENDUM из уже записанного staging ломает проверку fail-closed."""
    patched, changed = patch.patch_record(_draft_record())
    assert changed is True

    # Имитируем повреждение/откат патча в staging: маркер system оставляем, user убираем.
    messages = patched["messages"]
    assert isinstance(messages, list)
    broken_messages: list[dict[str, object]] = []
    for message in messages:
        assert isinstance(message, dict)
        if message.get("role") == "user":
            content = message.get("content")
            assert isinstance(content, str)
            assert patch.USER_ADDENDUM in content
            broken = dict(message)
            broken["content"] = content.replace(patch.USER_ADDENDUM, "")
            broken_messages.append(broken)
        else:
            broken_messages.append(dict(message))
    broken_record = dict(patched)
    broken_record["messages"] = broken_messages

    staging = tmp_path / "bundle"
    _write_eval_jsonl(staging, [broken_record])

    # package.verify_draft_prompt_markers бросает SystemExit (fail-closed).
    with pytest.raises(SystemExit, match="draft-1"):
        package.verify_draft_prompt_markers(staging)


def test_patch_record_keeps_non_draft_unchanged() -> None:
    """Не-draft запись не получает addendum и не меняется по содержимому."""
    record = {
        "id": "fact-1",
        "task": "fact",
        "messages": [
            {"role": "system", "content": "Системный промпт."},
            {"role": "user", "content": "Вопрос по фактам."},
        ],
    }
    original = json.loads(json.dumps(record, ensure_ascii=False))

    result, changed = patch.patch_record(record)

    assert changed is False
    assert result == original
    assert patch.USER_ADDENDUM not in _user_content(result)
    assert patch.SYSTEM_ADDENDUM not in result["messages"][0]["content"]  # type: ignore[index]


def test_patch_then_evidence_injection_keeps_both_markers_in_order() -> None:
    """После patch -> inject evidence оба маркера есть; USER_ADDENDUM раньше EVIDENCE_MARKER.

    Порядок важен: patch добавляет USER_ADDENDUM, inject дописывает evidence в конец
    того же user-сообщения. Тест фиксирует это наблюдаемое поведение текущего кода.
    """
    record = {
        "id": "draft-2",
        "task": "draft",
        "messages": [
            {"role": "system", "content": "Системный промпт."},
            {"role": "user", "content": "Составь проект судебного акта."},
            {"role": "tool", "content": "Документ 1: сумма 9 918 руб. 68 коп."},
        ],
    }

    patched, patch_changed = patch.patch_record(record)
    assert patch_changed is True
    injected, inject_changed = evidence.inject_evidence(patched)
    assert inject_changed is True

    content = _user_content(injected)
    assert patch.USER_ADDENDUM in content
    assert evidence.EVIDENCE_MARKER in content
    assert content.index(patch.USER_ADDENDUM) < content.index(evidence.EVIDENCE_MARKER)
