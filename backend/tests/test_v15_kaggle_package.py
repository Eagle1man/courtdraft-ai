"""Тесты сборки Kaggle-датасета для прогонов v15 A-E."""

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


def _write(path: Path, text: str = "{}") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _draft_record(*, patched: bool) -> str:
    system = "Вы — помощник судьи. Ответь <answer>{json}</answer>."
    user = "Дело: demo. Вопрос: составить мотивировочную часть решения суда."
    if patched:
        system += "\n" + package._load_draft_patch_module().SYSTEM_ADDENDUM
        user += "\n" + package._load_draft_patch_module().USER_ADDENDUM
    record = {
        "id": "demo-draft-01",
        "task": "draft",
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
            {"role": "tool", "content": "Документ 01_claim: взыскать 9 918 руб. 68 коп."},
        ],
    }
    return json.dumps(record, ensure_ascii=False)


def _make_runtime(root: Path, *, variant_text: str | None = None) -> Path:
    """Создать temp runtime с MANIFEST, совместимый с verify_runtime_dir."""
    runtime = root / "runtime"
    runtime.mkdir(parents=True, exist_ok=True)
    real_overlay = (
        Path(__file__).resolve().parents[2]
        / "scripts"
        / "kaggle"
        / "v15_eval"
        / "bundle_overlay"
        / "eval"
        / "v15_variants.py"
    )
    variant_bytes = (
        real_overlay.read_bytes()
        if variant_text is None
        else variant_text.encode("utf-8")
    )
    files: dict[str, bytes] = {}
    for rel in package.REQUIRED:
        if not rel.startswith("eval/"):
            continue
        name = Path(rel).name
        if name == "v15_variants.py":
            files[name] = variant_bytes
        else:
            files[name] = f"# runtime stub {name}\n".encode()
    entries = []
    for name in sorted(files):
        payload = files[name]
        (runtime / name).write_bytes(payload)
        entries.append(
            {
                "name": name,
                "size": len(payload),
                "sha256": package._sha256(runtime / name),
                "role": "test",
            }
        )
    manifest = {
        "manifest_version": 1,
        "source": {"path": "test", "git_head": "0" * 40},
        "runtime_dir": "scripts/kaggle/v15_eval/runtime",
        "file_count": len(entries),
        "total_size_bytes": sum(e["size"] for e in entries),
        "files": entries,
    }
    (runtime / package.RUNTIME_MANIFEST_NAME).write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return runtime


def _make_overlay(root: Path, runtime: Path) -> Path:
    """Overlay с v15_variants.py, побайтово равным runtime-версии."""
    overlay = root / "bundle_overlay"
    eval_dir = overlay / "eval"
    eval_dir.mkdir(parents=True, exist_ok=True)
    (eval_dir / "v15_variants.py").write_bytes((runtime / "v15_variants.py").read_bytes())
    return overlay


def _make_source(root: Path, *, patched: bool = False) -> None:
    # Данные лежат в source; eval-код берётся из runtime.
    for rel in package.REQUIRED:
        if rel.startswith("eval/"):
            continue
        _write(root / rel)
    _write(
        root / "pilot_drtulu" / "eval.jsonl",
        _draft_record(patched=patched)
        + "\n"
        + json.dumps({"id": "demo-fact-01", "task": "fact"}, ensure_ascii=False)
        + "\n",
    )
    # Мусор в data-директориях не должен уехать в датасет.
    _write(root / "pilot_drtulu" / "__pycache__" / "x.pyc")
    _write(root / "pilot_drtulu" / "results.json")


def test_stage_bundle_copies_data_and_runtime_eval(tmp_path: Path) -> None:
    source = tmp_path / "source"
    out = tmp_path / "out"
    runtime = _make_runtime(tmp_path)
    overlay = _make_overlay(tmp_path, runtime)
    _make_source(source)

    copied = package.stage_bundle(source, out, runtime_eval_dir=runtime)
    old_overlay = package.OVERLAY_DIR
    package.OVERLAY_DIR = overlay
    try:
        applied = package.apply_overlay(out, runtime_eval_dir=runtime)
    finally:
        package.OVERLAY_DIR = old_overlay
    package.patch_draft_prompts_in_bundle(out)
    package.inject_draft_evidence(out)
    draft_verified = package.verify_bundle(out, runtime_eval_dir=runtime)

    assert copied >= len(package.REQUIRED)
    for rel in package.REQUIRED:
        assert (out / rel).exists(), rel
    assert "eval/v15_variants.py" in applied
    assert not (out / "pilot_drtulu" / "__pycache__").exists()
    assert not (out / "pilot_drtulu" / "results.json").exists()
    # staging eval должен совпасть с runtime побайтово.
    for path in runtime.glob("*.py"):
        assert (out / "eval" / path.name).read_bytes() == path.read_bytes()
    assert draft_verified == 1


def test_overlay_must_match_runtime_or_fail_closed(tmp_path: Path) -> None:
    source = tmp_path / "source"
    out = tmp_path / "out"
    runtime = _make_runtime(tmp_path)
    _make_source(source)
    package.stage_bundle(source, out, runtime_eval_dir=runtime)

    stale_overlay = tmp_path / "bundle_overlay"
    eval_dir = stale_overlay / "eval"
    eval_dir.mkdir(parents=True)
    # Содержимое отличается от runtime -> должно падать fail-closed.
    (eval_dir / "v15_variants.py").write_text(
        "# stale overlay\nV15Variant = None\n" + "Не переноси их в ответ\n",
        encoding="utf-8",
    )

    old_overlay = package.OVERLAY_DIR
    package.OVERLAY_DIR = stale_overlay
    try:
        with pytest.raises(SystemExit) as exc:
            package.apply_overlay(out, runtime_eval_dir=runtime)
    finally:
        package.OVERLAY_DIR = old_overlay
    assert "stale overlay" in str(exc.value).lower() or "расходится" in str(exc.value)


def test_draft_evidence_is_injected_once(tmp_path: Path) -> None:
    source = tmp_path / "source"
    out = tmp_path / "out"
    runtime = _make_runtime(tmp_path)
    _make_source(source)
    package.stage_bundle(source, out, runtime_eval_dir=runtime)
    package.patch_draft_prompts_in_bundle(out)

    first = package.inject_draft_evidence(out)
    assert first["draft"] == 1
    assert first["injected"] == 1

    second = package.inject_draft_evidence(out)
    assert second["injected"] == 0

    marker = package._load_evidence_module().EVIDENCE_MARKER
    text = (out / "pilot_drtulu" / "eval.jsonl").read_text(encoding="utf-8")
    assert text.count(marker) == 1
    assert "9 918 руб. 68 коп." in text


def test_runtime_tamper_fails_closed_on_stage(tmp_path: Path) -> None:
    source = tmp_path / "source"
    out = tmp_path / "out"
    runtime = _make_runtime(tmp_path)
    _make_source(source)
    # Подмена одного байта в runtime-копии (не в реальном runtime репозитория).
    target = runtime / "metrics_v15.py"
    data = bytearray(target.read_bytes())
    data[0] = (data[0] + 1) % 256
    target.write_bytes(bytes(data))

    with pytest.raises(SystemExit) as exc:
        package.stage_bundle(source, out, runtime_eval_dir=runtime)
    msg = str(exc.value)
    assert "metrics_v15.py" in msg
    assert "expected" in msg.lower()
    assert "actual" in msg.lower()


def test_runtime_tamper_fails_closed_on_verify(tmp_path: Path) -> None:
    source = tmp_path / "source"
    out = tmp_path / "out"
    runtime = _make_runtime(tmp_path)
    _make_source(source)
    package.stage_bundle(source, out, runtime_eval_dir=runtime)
    # Портим уже собранный staging после успешной сборки.
    staged = out / "eval" / "real_generator.py"
    data = bytearray(staged.read_bytes())
    data[10] = (data[10] + 1) % 256
    staged.write_bytes(bytes(data))

    with pytest.raises(SystemExit) as exc:
        package.verify_bundle(out, runtime_eval_dir=runtime)
    msg = str(exc.value)
    assert "real_generator.py" in msg
    assert "actual_sha256" in msg


def test_missing_evidence_fails_closed(tmp_path: Path) -> None:
    source = tmp_path / "source"
    out = tmp_path / "out"
    runtime = _make_runtime(tmp_path)
    overlay = _make_overlay(tmp_path, runtime)
    _make_source(source)
    package.stage_bundle(source, out, runtime_eval_dir=runtime)
    old_overlay = package.OVERLAY_DIR
    package.OVERLAY_DIR = overlay
    try:
        package.apply_overlay(out, runtime_eval_dir=runtime)
    finally:
        package.OVERLAY_DIR = old_overlay
    package.patch_draft_prompts_in_bundle(out)

    with pytest.raises(SystemExit):
        package.verify_bundle(out, runtime_eval_dir=runtime)


def test_patch_is_idempotent(tmp_path: Path) -> None:
    source = tmp_path / "source"
    out = tmp_path / "out"
    runtime = _make_runtime(tmp_path)
    _make_source(source)
    package.stage_bundle(source, out, runtime_eval_dir=runtime)

    first = package.patch_draft_prompts_in_bundle(out)
    second = package.patch_draft_prompts_in_bundle(out)
    assert first["patched"] == 1
    assert second["patched"] == 0
    package.inject_draft_evidence(out)
    assert package.verify_draft_prompt_markers(out) == 1


def _extra_draft_record(record_id: str = "demo-draft-02", case_id: str = "demo-2") -> str:
    record = {
        "id": record_id,
        "case_id": case_id,
        "split": "val",
        "task": "draft",
        "messages": [
            {"role": "system", "content": "Вы — помощник судьи."},
            {"role": "user", "content": f"Дело: {case_id}. Составить мотивировочную часть."},
            {"role": "tool", "content": "Документ: взыскать 3 096 руб. 32 коп."},
        ],
    }
    return json.dumps(record, ensure_ascii=False)


def test_merge_extra_draft_eval_adds_case(tmp_path: Path) -> None:
    source = tmp_path / "source"
    out = tmp_path / "out"
    runtime = _make_runtime(tmp_path)
    _make_source(source)
    extra = tmp_path / "extra.jsonl"
    extra.write_text(_extra_draft_record() + "\n", encoding="utf-8")

    package.stage_bundle(source, out, runtime_eval_dir=runtime)
    merged = package.merge_extra_draft_eval(out, extra)
    assert merged["added"] == 1
    assert merged["total"] == 3

    package.patch_draft_prompts_in_bundle(out)
    package.inject_draft_evidence(out)
    assert package.verify_bundle(out, runtime_eval_dir=runtime) == 2


def test_merge_extra_draft_eval_rejects_duplicate_id(tmp_path: Path) -> None:
    source = tmp_path / "source"
    out = tmp_path / "out"
    runtime = _make_runtime(tmp_path)
    _make_source(source)
    extra = tmp_path / "extra.jsonl"
    extra.write_text(_extra_draft_record(record_id="demo-draft-01") + "\n", encoding="utf-8")

    package.stage_bundle(source, out, runtime_eval_dir=runtime)
    with pytest.raises(SystemExit):
        package.merge_extra_draft_eval(out, extra)


def test_merge_extra_draft_eval_rejects_non_draft(tmp_path: Path) -> None:
    source = tmp_path / "source"
    out = tmp_path / "out"
    runtime = _make_runtime(tmp_path)
    _make_source(source)
    extra = tmp_path / "extra.jsonl"
    extra.write_text(
        json.dumps({"id": "x", "case_id": "c", "task": "fact"}, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    package.stage_bundle(source, out, runtime_eval_dir=runtime)
    with pytest.raises(SystemExit):
        package.merge_extra_draft_eval(out, extra)


def test_stage_bundle_refuses_same_source_and_out(tmp_path: Path) -> None:
    source = tmp_path / "source"
    runtime = _make_runtime(tmp_path)
    _make_source(source)
    with pytest.raises(SystemExit):
        package.stage_bundle(source, source, runtime_eval_dir=runtime)
    assert (source / "pilot_drtulu" / "eval.jsonl").exists()


def test_verify_bundle_fails_when_required_missing(tmp_path: Path) -> None:
    out = tmp_path / "out"
    out.mkdir()
    with pytest.raises(SystemExit):
        package.verify_bundle(out)


def test_metadata_and_zip_are_written(tmp_path: Path) -> None:
    source = tmp_path / "source"
    out = tmp_path / "out"
    runtime = _make_runtime(tmp_path)
    _make_source(source)
    package.stage_bundle(source, out, runtime_eval_dir=runtime)
    package.patch_draft_prompts_in_bundle(out)
    package.inject_draft_evidence(out)
    package.verify_bundle(out, runtime_eval_dir=runtime)
    package.write_metadata(out, "user/dataset", "Title")
    payload = json.loads((out / "dataset-metadata.json").read_text(encoding="utf-8"))
    assert payload["id"] == "user/dataset"
    assert payload["title"] == "Title"
    assert payload["isPrivate"] is True

    target = tmp_path / "bundle.zip"
    count = package.write_zip(out, target)
    assert target.exists()
    assert count >= len(package.REQUIRED)
