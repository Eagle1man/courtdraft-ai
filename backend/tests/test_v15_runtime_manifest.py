"""Fail-closed проверки runtime-копии v15 eval-кода и её MANIFEST.json.

Runtime-каталог `scripts/kaggle/v15_eval/runtime` фиксирует в git исполняемый
v15-код. Любой дрейф байтов, лишний файл, потерянная копия или локальный путь
в манифесте должны ронять тест, а не проходить молча. Замороженный бандл в
`artifacts/` вне git: если его нет, сверка с ним помечается skip с причиной.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
RUNTIME_DIR = REPO_ROOT / "scripts" / "kaggle" / "v15_eval" / "runtime"
MANIFEST_PATH = RUNTIME_DIR / "MANIFEST.json"
FROZEN_BUNDLE_DIR = REPO_ROOT / "artifacts" / "kaggle" / "v15_bundle" / "eval"

# Локальные абсолютные пути и маркеры секретов, которых не должно быть в манифесте.
_FORBIDDEN_MANIFEST_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"[A-Za-z]:[\\/]"),
    re.compile(r"file://", re.IGNORECASE),
    re.compile(r"/(?:home|Users)/", re.IGNORECASE),
    re.compile(r"(?i)(api[_-]?key|secret|password|passwd|token)\s*[=:]"),
)
_SHA256_RE = re.compile(r"[0-9a-f]{64}")


def _load_manifest() -> dict[str, Any]:
    assert MANIFEST_PATH.is_file(), f"MANIFEST.json отсутствует: {MANIFEST_PATH}"
    raw = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    assert isinstance(raw, dict), "MANIFEST.json должен быть JSON-объектом"
    return raw


def _manifest_entries() -> list[dict[str, Any]]:
    files = _load_manifest().get("files")
    assert isinstance(files, list) and files, "MANIFEST.json: непустой список 'files' обязателен"
    entries: list[dict[str, Any]] = []
    for item in files:
        assert isinstance(item, dict), f"запись манифеста должна быть объектом: {item!r}"
        missing = {"name", "size", "sha256", "role"} - set(item)
        assert not missing, f"в записи манифеста нет полей {sorted(missing)}: {item!r}"
        name = item["name"]
        assert isinstance(name, str), f"name должен быть строкой: {item!r}"
        assert name.endswith(".py") and Path(name).name == name, (
            f"name должен быть плоским именем .py-файла: {name!r}"
        )
        assert isinstance(item["size"], int) and item["size"] >= 0, f"size: {item!r}"
        assert isinstance(item["sha256"], str) and _SHA256_RE.fullmatch(item["sha256"]), (
            f"sha256 должен быть 64 hex-символа: {item!r}"
        )
        assert isinstance(item["role"], str) and item["role"], f"role: {item!r}"
        entries.append(item)
    return entries


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _iter_strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield str(key)
            yield from _iter_strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _iter_strings(item)


def test_manifest_files_exist_with_expected_size_and_sha256() -> None:
    problems: list[str] = []
    for entry in _manifest_entries():
        path = RUNTIME_DIR / entry["name"]
        if not path.is_file():
            problems.append(f"{entry['name']}: файл отсутствует ({path})")
            continue
        data = path.read_bytes()
        actual_size = len(data)
        actual_sha = hashlib.sha256(data).hexdigest()
        if actual_size != entry["size"] or actual_sha != entry["sha256"]:
            problems.append(
                f"{entry['name']}: ожидалось size={entry['size']} sha256={entry['sha256']}, "
                f"получено size={actual_size} sha256={actual_sha}"
            )
    assert not problems, "runtime разошёлся с MANIFEST.json:\n" + "\n".join(problems)


def test_runtime_has_no_python_files_beyond_manifest() -> None:
    expected = {entry["name"] for entry in _manifest_entries()}
    actual = {path.name for path in RUNTIME_DIR.glob("*.py")}
    assert actual == expected, (
        f"состав runtime не совпадает с манифестом: лишние={sorted(actual - expected)}, "
        f"отсутствующие={sorted(expected - actual)}"
    )
    pycache = RUNTIME_DIR / "__pycache__"
    assert not pycache.exists(), f"в runtime не должно быть __pycache__: {pycache}"


def test_runtime_copies_match_frozen_v6_bundle() -> None:
    if not FROZEN_BUNDLE_DIR.is_dir():
        pytest.skip(
            f"замороженный бандл недоступен: {FROZEN_BUNDLE_DIR} "
            "(artifacts/ вне git и на чистом клоне отсутствует)"
        )
    problems: list[str] = []
    for entry in _manifest_entries():
        runtime_path = RUNTIME_DIR / entry["name"]
        bundle_path = FROZEN_BUNDLE_DIR / entry["name"]
        if not runtime_path.is_file():
            problems.append(f"{entry['name']}: нет runtime-копии ({runtime_path})")
            continue
        if not bundle_path.is_file():
            problems.append(f"{entry['name']}: нет в замороженном бандле ({bundle_path})")
            continue
        if runtime_path.read_bytes() != bundle_path.read_bytes():
            problems.append(
                f"{entry['name']}: sha256 runtime={_sha256(runtime_path)} "
                f"бандл={_sha256(bundle_path)}"
            )
    assert not problems, "runtime не совпадает с замороженным v6-бандлом:\n" + "\n".join(problems)


def test_manifest_has_no_secrets_or_absolute_paths() -> None:
    hits: list[str] = []
    for text in _iter_strings(_load_manifest()):
        for pattern in _FORBIDDEN_MANIFEST_PATTERNS:
            if pattern.search(text):
                hits.append(f"{pattern.pattern} -> {text!r}")
    assert not hits, "в MANIFEST.json найдены секреты или абсолютные пути:\n" + "\n".join(hits)


def test_manifest_metadata_is_consistent() -> None:
    manifest = _load_manifest()
    entries = _manifest_entries()
    assert manifest.get("manifest_version") == 1, "ожидается manifest_version=1"
    assert manifest.get("runtime_dir") == "scripts/kaggle/v15_eval/runtime"
    source = manifest.get("source")
    assert isinstance(source, dict), "MANIFEST.json: 'source' должен быть объектом"
    assert source.get("path") == "artifacts/kaggle/v15_bundle/eval"
    git_head = source.get("git_head")
    assert isinstance(git_head, str) and re.fullmatch(r"[0-9a-f]{40}", git_head), (
        f"git_head должен быть 40 hex-символов: {git_head!r}"
    )
    assert manifest.get("file_count") == len(entries), "file_count не совпадает с 'files'"
    assert manifest.get("total_size_bytes") == sum(entry["size"] for entry in entries), (
        "total_size_bytes не совпадает с суммой размеров 'files'"
    )


def test_known_v15_variants_drift_is_explicit() -> None:
    drift = _load_manifest().get("known_drift")
    assert isinstance(drift, list) and drift, "известный дрейф v15_variants должен быть зафиксирован"
    records = [
        item for item in drift if isinstance(item, dict) and item.get("name") == "v15_variants.py"
    ]
    assert records, "в known_drift нет записи для v15_variants.py"
    record = records[0]
    runtime_sha = _sha256(RUNTIME_DIR / "v15_variants.py")
    stale_path = REPO_ROOT / str(record.get("stale_path"))
    if not stale_path.is_file():
        pytest.skip(f"архивная копия недоступна: {stale_path}")
    stale_sha = _sha256(stale_path)
    assert stale_sha in {record.get("stale_sha256"), runtime_sha}, (
        "v15_variants.py разошёлся с обеими зафиксированными версиями: "
        f"архив={stale_sha}, runtime={runtime_sha}, манифест={record.get('stale_sha256')}"
    )
    overlay_path = REPO_ROOT / str(record.get("effective_path"))
    if overlay_path.is_file():
        assert _sha256(overlay_path) == record.get("effective_sha256"), (
            "overlay-копия v15_variants.py разошлась с зафиксированным effective_sha256"
        )
