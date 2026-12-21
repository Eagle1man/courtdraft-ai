"""Покрытие fail-closed веток scripts/kaggle/v15_eval/package.py."""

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
    spec = importlib.util.spec_from_file_location("v15_package_verify_under_test", module_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


package = _load_package_module()


def _write(path: Path, text: str = "{}") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _make_required_files(root: Path) -> None:
    for rel in package.REQUIRED:
        _write(root / rel)


def _draft_record(*, with_system_marker: bool = True, with_user_marker: bool = True, with_tool: bool = False, with_evidence: bool = False) -> dict[str, object]:
    patch = package._load_draft_patch_module()
    evidence = package._load_evidence_module()
    system = "Системный промпт."
    user = "Вопрос пользователя."
    if with_system_marker:
        system = system + "\n" + patch.SYSTEM_ADDENDUM
    if with_user_marker:
        user = user + "\n" + patch.USER_ADDENDUM
    if with_evidence:
        user = user + "\n" + evidence.EVIDENCE_MARKER + "\nфакт"
    messages: list[dict[str, str]] = [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]
    if with_tool:
        messages.append({"role": "tool", "content": "Документ 1: сумма 9 918 руб. 68 коп."})
    return {"id": "draft-1", "task": "draft", "messages": messages}


def _write_eval_jsonl(root: Path, records: list[object]) -> Path:
    path = root / "pilot_drtulu" / "eval.jsonl"
    lines: list[str] = []
    for record in records:
        if isinstance(record, str):
            lines.append(record)
        else:
            lines.append(json.dumps(record, ensure_ascii=False))
    _write(path, "\n".join(lines) + "\n")
    return path


def _make_min_bundle(root: Path, records: list[object]) -> Path:
    _make_required_files(root)
    _write_eval_jsonl(root, records)
    return root


# 1. verify_draft_prompt_markers: нет pilot_drtulu/eval.jsonl -> SystemExit.
def test_verify_draft_prompt_markers_missing_eval_jsonl(tmp_path: Path) -> None:
    staging = tmp_path / "bundle"
    staging.mkdir()
    with pytest.raises(SystemExit, match="eval.jsonl"):
        package.verify_draft_prompt_markers(staging)


# 2. битый JSONL (невалидный JSON) -> SystemExit с номером строки.
def test_verify_draft_prompt_markers_invalid_json_reports_line(tmp_path: Path) -> None:
    staging = _make_min_bundle(tmp_path / "bundle", ["{not-json"])
    with pytest.raises(SystemExit, match=r"eval\.jsonl:1"):
        package.verify_draft_prompt_markers(staging)


# 3. запись не-dict (например []) -> SystemExit.
def test_patch_draft_prompts_in_bundle_non_dict_record_fails_closed(tmp_path: Path) -> None:
    staging = _make_min_bundle(tmp_path / "bundle", ["[]"])
    with pytest.raises(SystemExit, match="must be an object"):
        package.patch_draft_prompts_in_bundle(staging)


def test_inject_draft_evidence_non_dict_record_fails_closed(tmp_path: Path) -> None:
    staging = _make_min_bundle(tmp_path / "bundle", ["[]"])
    with pytest.raises(SystemExit, match="must be an object"):
        package.inject_draft_evidence(staging)


# 4. draft без поля messages -> SystemExit.
def test_verify_draft_prompt_markers_missing_messages(tmp_path: Path) -> None:
    staging = _make_min_bundle(tmp_path / "bundle", [{"id": "d1", "task": "draft"}])
    with pytest.raises(SystemExit, match="messages"):
        package.verify_draft_prompt_markers(staging)


# 5. ноль draft-записей -> SystemExit.
def test_verify_draft_prompt_markers_no_draft_records(tmp_path: Path) -> None:
    staging = _make_min_bundle(
        tmp_path / "bundle",
        [{"id": "f1", "task": "fact", "messages": []}],
    )
    with pytest.raises(SystemExit, match="draft"):
        package.verify_draft_prompt_markers(staging)


# 6. draft с системным маркером, но без user-маркера -> SystemExit.
def test_verify_draft_prompt_markers_missing_user_marker(tmp_path: Path) -> None:
    record = _draft_record(with_system_marker=True, with_user_marker=False)
    staging = _make_min_bundle(tmp_path / "bundle", [record])
    with pytest.raises(SystemExit, match="draft-1"):
        package.verify_draft_prompt_markers(staging)


# 7. draft с патчем, но с tool-сообщением и без EVIDENCE_MARKER -> SystemExit.
def test_verify_draft_prompt_markers_missing_evidence_when_tool_present(tmp_path: Path) -> None:
    record = _draft_record(with_system_marker=True, with_user_marker=True, with_tool=True, with_evidence=False)
    staging = _make_min_bundle(tmp_path / "bundle", [record])
    with pytest.raises(SystemExit, match="draft-1"):
        package.verify_draft_prompt_markers(staging)


# 8. verify_overlay: нет eval/v15_variants.py -> SystemExit; файл есть, но без маркера -> SystemExit; с маркером -> проходит.
def test_verify_overlay_missing_file(tmp_path: Path) -> None:
    staging = tmp_path / "bundle"
    staging.mkdir()
    with pytest.raises(SystemExit, match="v15_variants.py"):
        package.verify_overlay(staging)


def test_verify_overlay_without_marker_fails(tmp_path: Path) -> None:
    staging = tmp_path / "bundle"
    _write(staging / "eval" / "v15_variants.py", "V15Variant = object()\n")
    with pytest.raises(SystemExit, match="overlay"):
        package.verify_overlay(staging)


def test_verify_overlay_with_marker_passes(tmp_path: Path) -> None:
    staging = tmp_path / "bundle"
    content = f"V15Variant = object()\n# {package.OVERLAY_MARKER}\n"
    _write(staging / "eval" / "v15_variants.py", content)
    package.verify_overlay(staging)  # не должен бросать


# 9. apply_overlay: пустой/отсутствующий каталог overlay -> SystemExit.
def test_apply_overlay_missing_dir_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    staging = tmp_path / "bundle"
    staging.mkdir()
    monkeypatch.setattr(package, "OVERLAY_DIR", tmp_path / "no-such-overlay")
    with pytest.raises(SystemExit, match="overlay"):
        package.apply_overlay(staging)


def test_apply_overlay_empty_dir_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    staging = tmp_path / "bundle"
    staging.mkdir()
    empty_overlay = tmp_path / "overlay"
    empty_overlay.mkdir()
    monkeypatch.setattr(package, "OVERLAY_DIR", empty_overlay)
    with pytest.raises(SystemExit, match="Overlay"):
        package.apply_overlay(staging)


# 10. process_jsonl/patch при пустой строке внутри JSONL — фактическое поведение.
def test_patch_process_jsonl_empty_line_inside_fails(tmp_path: Path) -> None:
    """patch_draft_prompts.process_jsonl не пропускает пустые строки внутри файла."""
    patch = package._load_draft_patch_module()
    src = tmp_path / "in.jsonl"
    # Пустая строка между двумя валидными записями.
    src.write_text(
        json.dumps({"id": "a", "task": "fact"}, ensure_ascii=False)
        + "\n\n"
        + json.dumps({"id": "b", "task": "fact"}, ensure_ascii=False)
        + "\n",
        encoding="utf-8",
    )
    with pytest.raises(patch.PatchError, match="invalid JSONL at line 2"):
        patch.process_jsonl(src, tmp_path / "out.jsonl")


def test_evidence_process_jsonl_empty_line_inside_is_skipped(tmp_path: Path) -> None:
    """draft_evidence.process_jsonl пропускает пустые строки внутри файла."""
    evidence = package._load_evidence_module()
    src = tmp_path / "in.jsonl"
    src.write_text(
        json.dumps({"id": "a", "task": "fact"}, ensure_ascii=False)
        + "\n\n"
        + json.dumps({"id": "b", "task": "fact"}, ensure_ascii=False)
        + "\n",
        encoding="utf-8",
    )
    stats = evidence.process_jsonl(src, tmp_path / "out.jsonl")
    assert stats == {"total": 2, "draft": 0, "injected": 0}
    out_lines = (tmp_path / "out.jsonl").read_text(encoding="utf-8").strip().splitlines()
    assert len(out_lines) == 2
