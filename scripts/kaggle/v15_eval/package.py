"""Собрать Kaggle-датасет из текущего eval bundle для прогона вариантов A-E.

Скрипт не меняет исходный `artifacts/eval_bundle`: он копирует только нужные
каталоги в чистую staging-папку, выбрасывает кэши и старые отчёты, проверяет
обязательные файлы и пишет `dataset-metadata.json`.

Исполняемый eval-код берётся из `scripts/kaggle/v15_eval/runtime/` (source of
truth под git), а не из `artifacts/eval_bundle/eval/`. Перед копированием и
после сборки runtime сверяется с `runtime/MANIFEST.json` по size+sha256.

Запуск:
    python scripts/kaggle/v15_eval/package.py
    kaggle datasets version -p artifacts/kaggle/v15_bundle --dir-mode zip \
        -m "v15: structured output contract + raw telemetry"
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import shutil
import sys
import zipfile
from pathlib import Path
from types import ModuleType
from typing import Any

DEFAULT_DATASET_ID = "orel1986/courtdraft-drtulu-eval-bundle"
DEFAULT_TITLE = "courtdraft drtulu eval bundle"
# Данные копируются из source; eval-код — только из RUNTIME_EVAL_DIR.
COPY_DATA_DIRS = ("adapter", "pilot", "pilot_drtulu")
EVAL_JSONL_REL = "pilot_drtulu/eval.jsonl"
DRAFT_TASK = "draft"
V15_VARIANTS_REL = "eval/v15_variants.py"
OVERLAY_MARKER = "Не переноси их в ответ"
RUNTIME_EVAL_DIR = Path(__file__).resolve().parent / "runtime"
RUNTIME_MANIFEST_NAME = "MANIFEST.json"
REQUIRED = (
    "adapter/adapter_config.json",
    "adapter/adapter_model.safetensors",
    "eval/kaggle_eval.py",
    "eval/eval_drtulu.py",
    "eval/real_generator.py",
    "eval/metrics_v15.py",
    "eval/v15_variants.py",
    "pilot_drtulu/eval.jsonl",
)
SKIP_DIRS = {"__pycache__", ".ipynb_checkpoints", ".pytest_cache"}
SKIP_SUFFIXES = {".pyc", ".pyo"}
# Старые отчёты не должны уехать в датасет: иначе можно случайно принять
# прошлый results.json за результат нового прогона.
SKIP_NAMES = {"results.json", "results.md", "results_details.jsonl", "v15_summary.json"}


def _iter_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.suffix in SKIP_SUFFIXES:
            continue
        if path.name in SKIP_NAMES:
            continue
        files.append(path)
    return files


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _load_runtime_manifest(runtime_dir: Path) -> list[dict[str, Any]]:
    manifest_path = runtime_dir / RUNTIME_MANIFEST_NAME
    if not manifest_path.is_file():
        raise SystemExit(f"Runtime MANIFEST отсутствует: {manifest_path}")
    raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise SystemExit(f"Runtime MANIFEST должен быть JSON-объектом: {manifest_path}")
    files = raw.get("files")
    if not isinstance(files, list) or not files:
        raise SystemExit(f"Runtime MANIFEST: поле 'files' пустое или отсутствует: {manifest_path}")
    entries: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in files:
        if not isinstance(item, dict):
            raise SystemExit(f"Runtime MANIFEST: запись должна быть объектом: {item!r}")
        missing = {"name", "size", "sha256"} - set(item)
        if missing:
            raise SystemExit(
                f"Runtime MANIFEST: у записи нет полей {sorted(missing)}: {item!r}"
            )
        name = item["name"]
        size = item["size"]
        sha = item["sha256"]
        if not isinstance(name, str) or not name.endswith(".py") or Path(name).name != name:
            raise SystemExit(f"Runtime MANIFEST: недопустимое имя файла: {name!r}")
        if not isinstance(size, int) or size < 0:
            raise SystemExit(f"Runtime MANIFEST: недопустимый size для {name}: {size!r}")
        if not isinstance(sha, str) or len(sha) != 64:
            raise SystemExit(f"Runtime MANIFEST: недопустимый sha256 для {name}: {sha!r}")
        if name in seen:
            raise SystemExit(f"Runtime MANIFEST: дублирующееся имя файла: {name}")
        seen.add(name)
        entries.append({"name": name, "size": size, "sha256": sha})
    return entries


def verify_runtime_dir(runtime_dir: Path) -> list[dict[str, Any]]:
    """Fail-closed проверка runtime перед сборкой."""
    if not runtime_dir.is_dir():
        raise SystemExit(f"Runtime-каталог eval-кода не найден: {runtime_dir}")
    entries = _load_runtime_manifest(runtime_dir)
    expected = {entry["name"] for entry in entries}
    actual = {path.name for path in runtime_dir.glob("*.py")}
    extra = sorted(actual - expected)
    missing = sorted(expected - actual)
    if extra or missing:
        problems: list[str] = []
        if extra:
            problems.append("лишние: " + ", ".join(extra))
        if missing:
            problems.append("отсутствуют: " + ", ".join(missing))
        raise SystemExit(
            "Runtime eval-код не совпадает с MANIFEST.json "
            f"({runtime_dir}): {'; '.join(problems)}"
        )
    for entry in entries:
        path = runtime_dir / entry["name"]
        actual_size = path.stat().st_size
        actual_sha = _sha256(path)
        if actual_size != entry["size"] or actual_sha != entry["sha256"]:
            raise SystemExit(
                "Runtime eval-код дрейфует относительно MANIFEST.json: "
                f"{path} expected(size={entry['size']}, sha256={entry['sha256']}) "
                f"actual(size={actual_size}, sha256={actual_sha})"
            )
    return entries


def verify_staged_eval_matches_runtime(staging: Path, runtime_dir: Path) -> None:
    """Fail-closed: staging/eval/*.py должен побайтово совпасть с runtime."""
    entries = verify_runtime_dir(runtime_dir)
    eval_dir = staging / "eval"
    if not eval_dir.is_dir():
        raise SystemExit(f"В staging отсутствует каталог eval: {eval_dir}")
    staged = {path.name for path in eval_dir.glob("*.py")}
    expected = {entry["name"] for entry in entries}
    extra = sorted(staged - expected)
    missing = sorted(expected - staged)
    if extra or missing:
        problems: list[str] = []
        if extra:
            problems.append("лишние: " + ", ".join(extra))
        if missing:
            problems.append("отсутствуют: " + ", ".join(missing))
        raise SystemExit(
            "Staging eval-код не совпадает с runtime/MANIFEST.json "
            f"({eval_dir}): {'; '.join(problems)}"
        )
    for entry in entries:
        staged_path = eval_dir / entry["name"]
        runtime_path = runtime_dir / entry["name"]
        staged_bytes = staged_path.read_bytes()
        runtime_bytes = runtime_path.read_bytes()
        if staged_bytes != runtime_bytes:
            raise SystemExit(
                "Staging eval-код расходится с runtime (побайтово): "
                f"{staged_path} expected_sha256={entry['sha256']} "
                f"actual_sha256={hashlib.sha256(staged_bytes).hexdigest()} "
                f"runtime_path={runtime_path}"
            )


_PATCH_MODULE: ModuleType | None = None
_EVIDENCE_MODULE: ModuleType | None = None


def _load_sibling(name: str, label: str) -> ModuleType:
    """Загружает модуль из scripts/kaggle/v15_eval без зависимости от пакета."""
    module_path = Path(__file__).resolve().parent / f"{name}.py"
    if not module_path.exists():
        raise SystemExit(f"Не найден модуль {label}: {module_path}")
    spec_name = f"v15_{name}"
    spec = importlib.util.spec_from_file_location(spec_name, module_path)
    if spec is None or spec.loader is None:
        raise SystemExit(f"Не удалось загрузить модуль {label}: {module_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec_name] = module
    spec.loader.exec_module(module)
    return module


def _load_draft_patch_module() -> ModuleType:
    """Загружает scripts/kaggle/patch_draft_prompts.py без зависимости от пакета.

    Пакет для Kaggle обязан собираться с патчем draft-промптов. Раньше патч
    существовал отдельным файлом и в бандл не попадал: v15 прогонялся на
    исходных QA-промптах, и модель отказывалась вместо проекта.
    """
    global _PATCH_MODULE
    if _PATCH_MODULE is not None:
        return _PATCH_MODULE
    patch_path = Path(__file__).resolve().parents[1] / "patch_draft_prompts.py"
    if not patch_path.exists():
        raise SystemExit(f"Не найден модуль патча draft-промптов: {patch_path}")
    spec = importlib.util.spec_from_file_location("v15_draft_prompt_patch", patch_path)
    if spec is None or spec.loader is None:
        raise SystemExit(f"Не удалось загрузить модуль патча: {patch_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    _PATCH_MODULE = module
    return module


def _load_evidence_module() -> ModuleType:
    global _EVIDENCE_MODULE
    if _EVIDENCE_MODULE is not None:
        return _EVIDENCE_MODULE
    _EVIDENCE_MODULE = _load_sibling("draft_evidence", "инъекции материалов дела")
    return _EVIDENCE_MODULE


def inject_draft_evidence(staging: Path) -> dict[str, int]:
    """Переносит полученные инструментами материалы в draft-промпт.

    Генератор выбрасывает готовую агентную траекторию из eval-записи и просит
    модель искать всё заново. На 4B это даёт отказ вместо проекта, хотя
    нужные предложения уже есть в записи. Инъекция делает draft-кейс проверкой
    «проект по найденным материалам», а не повторного поиска.
    """
    eval_path = staging / EVAL_JSONL_REL
    if not eval_path.exists():
        return {"total": 0, "draft": 0, "injected": 0}
    module = _load_evidence_module()
    try:
        stats: dict[str, int] = module.process_jsonl(eval_path, eval_path)
    except module.EvidenceError as exc:
        raise SystemExit(f"Не удалось подставить материалы дела: {exc}") from exc
    return stats


def patch_draft_prompts_in_bundle(staging: Path) -> dict[str, int]:
    """Патчит draft-записи в staging. Исходный bundle не меняется."""
    eval_path = staging / EVAL_JSONL_REL
    if not eval_path.exists():
        return {"total": 0, "draft": 0, "patched": 0}
    module = _load_draft_patch_module()
    try:
        stats: dict[str, int] = module.process_jsonl(eval_path, eval_path)
    except module.PatchError as exc:
        raise SystemExit(f"Не удалось пропатчить draft-промпты: {exc}") from exc
    return stats


def verify_draft_prompt_markers(staging: Path) -> int:
    """Fail-closed: в бандле не должно быть непропатченных draft-записей."""
    eval_path = staging / EVAL_JSONL_REL
    if not eval_path.exists():
        raise SystemExit(f"В staging отсутствует {EVAL_JSONL_REL}")
    patch_module = _load_draft_patch_module()
    evidence_module = _load_evidence_module()
    draft_count = 0
    for line_no, line in enumerate(eval_path.read_text(encoding="utf-8-sig").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError as exc:
            raise SystemExit(f"Некорректный JSONL в {EVAL_JSONL_REL}:{line_no}: {exc}") from exc
        if not isinstance(record, dict) or record.get("task") != DRAFT_TASK:
            continue
        draft_count += 1
        messages = record.get("messages")
        if not isinstance(messages, list):
            raise SystemExit(f"draft-запись {record.get('id')!r} без messages")
        system_ok = any(
            isinstance(message, dict)
            and message.get("role") == "system"
            and isinstance(message.get("content"), str)
            and patch_module.SYSTEM_ADDENDUM in message["content"]
            for message in messages
        )
        user_ok = any(
            isinstance(message, dict)
            and message.get("role") == "user"
            and isinstance(message.get("content"), str)
            and patch_module.USER_ADDENDUM in message["content"]
            for message in messages
        )
        if not (system_ok and user_ok):
            raise SystemExit(
                f"draft-запись {record.get('id')!r} без патча промпта; "
                "сборка без патча даёт draft_coverage=0 по причине отказа модели."
            )
        has_tool = any(
            isinstance(message, dict) and message.get("role") == "tool"
            for message in messages
        )
        if has_tool:
            evidence_ok = any(
                isinstance(message, dict)
                and message.get("role") == "user"
                and isinstance(message.get("content"), str)
                and evidence_module.EVIDENCE_MARKER in message["content"]
                for message in messages
            )
            if not evidence_ok:
                raise SystemExit(
                    f"draft-запись {record.get('id')!r}: материалы дела не подставлены. "
                    "Генератор выбрасывает агентную траекторию, поэтому без инъекции "
                    "модель снова отвечает отказом."
                )
    if draft_count == 0:
        raise SystemExit(f"В {EVAL_JSONL_REL} нет draft-записей: eval не измерит draft.")
    return draft_count


def verify_overlay(staging: Path) -> None:
    """Fail-closed: overlay обязан примениться, иначе уедет stale eval-модуль."""
    variants_path = staging / V15_VARIANTS_REL
    if not variants_path.exists():
        raise SystemExit(f"В staging отсутствует {V15_VARIANTS_REL}")
    text = variants_path.read_text(encoding="utf-8-sig")
    if "V15Variant" not in text or OVERLAY_MARKER not in text:
        raise SystemExit(
            f"{V15_VARIANTS_REL} не из overlay: few-shot пример с готовыми фразами "
            "заставляет модель копировать его вместо ответа."
        )


def merge_extra_draft_eval(staging: Path, extra_path: Path) -> dict[str, int]:
    """Добавить курированные draft-кейсы к staging eval.jsonl.

    Кейсы собираются отдельно (`build_draft_cases.py --curated`) и попадают в
    бандл только явным флагом. Дубли id и повтор case_id среди draft — ошибка:
    иначе метрика посчитает один кейс дважды.
    """
    eval_path = staging / EVAL_JSONL_REL
    if not eval_path.exists():
        raise SystemExit(f"В staging отсутствует {EVAL_JSONL_REL}")
    if not extra_path.exists():
        raise SystemExit(f"Не найден файл дополнительных draft-кейсов: {extra_path}")

    records = [
        json.loads(line)
        for line in eval_path.read_text(encoding="utf-8-sig").splitlines()
        if line.strip()
    ]
    existing_ids = {record.get("id") for record in records if isinstance(record, dict)}
    draft_case_ids = {
        record.get("case_id")
        for record in records
        if isinstance(record, dict) and record.get("task") == DRAFT_TASK
    }

    added = 0
    for line_no, line in enumerate(
        extra_path.read_text(encoding="utf-8-sig").splitlines(), start=1
    ):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError as exc:
            raise SystemExit(f"Некорректный JSONL в {extra_path}:{line_no}: {exc}") from exc
        if not isinstance(record, dict):
            raise SystemExit(f"{extra_path}:{line_no}: запись должна быть объектом")
        if record.get("task") != DRAFT_TASK:
            raise SystemExit(f"{extra_path}:{line_no}: ожидался task=draft")
        record_id = record.get("id")
        if not isinstance(record_id, str) or not record_id:
            raise SystemExit(f"{extra_path}:{line_no}: отсутствует id")
        if record_id in existing_ids:
            raise SystemExit(f"Дублирующийся id draft-кейса: {record_id}")
        case_id = record.get("case_id")
        if case_id in draft_case_ids:
            raise SystemExit(f"Для дела {case_id!r} уже есть draft-кейс")
        existing_ids.add(record_id)
        draft_case_ids.add(case_id)
        records.append(record)
        added += 1

    if added == 0:
        raise SystemExit(f"В {extra_path} нет draft-записей")
    eval_path.write_text(
        "\n".join(json.dumps(record, ensure_ascii=False) for record in records) + "\n",
        encoding="utf-8",
    )
    return {"added": added, "total": len(records)}


def stage_bundle(
    source: Path,
    out: Path,
    *,
    runtime_eval_dir: Path | None = None,
) -> int:
    """Скопировать данные из source и eval-код из runtime. Вернуть число файлов."""
    if not source.exists():
        raise FileNotFoundError(f"eval bundle не найден: {source}")
    if source.resolve() == out.resolve():
        # Иначе rmtree(out) удалит исходный bundle и сборка молча даст 0 файлов.
        raise SystemExit("--source и --out совпадают: staging удалил бы исходный bundle")
    runtime_dir = (runtime_eval_dir or RUNTIME_EVAL_DIR).resolve()
    verify_runtime_dir(runtime_dir)

    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True, exist_ok=True)

    copied = 0
    for name in COPY_DATA_DIRS:
        root = source / name
        if not root.exists():
            continue
        for path in _iter_files(root):
            target = out / path.relative_to(source)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
            copied += 1

    # Eval-код берётся из runtime (source of truth), а не из artifacts.
    for path in sorted(runtime_dir.glob("*.py")):
        target = out / "eval" / path.name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
        copied += 1
    return copied


OVERLAY_DIR = Path(__file__).resolve().parent / "bundle_overlay"


def apply_overlay(staging: Path, *, runtime_eval_dir: Path | None = None) -> list[str]:
    """Кладёт tracked overlay поверх staging, но не даёт ему расходиться с runtime.

    Overlay сохраняем для обратной совместимости, однако любой overlay-файл для
    eval/*.py обязан побайтово совпадать с runtime-версией (проверка по MANIFEST).
    Это ловит случайный stale overlay, который раньше мог молча уехать в датасет.
    """
    if not OVERLAY_DIR.exists():
        raise SystemExit(f"Не найден каталог overlay: {OVERLAY_DIR}")
    runtime_dir = (runtime_eval_dir or RUNTIME_EVAL_DIR).resolve()
    runtime_entries = {entry["name"]: entry for entry in verify_runtime_dir(runtime_dir)}

    applied: list[str] = []
    for path in _iter_files(OVERLAY_DIR):
        rel = path.relative_to(OVERLAY_DIR)
        rel_posix = rel.as_posix()
        # Overlay для eval-кода допустим только как точная плоская копия runtime.
        if rel_posix.startswith("eval/") and path.suffix == ".py":
            if rel.parent != Path("eval"):
                raise SystemExit(
                    "Overlay eval-файл должен лежать плоско в eval/: "
                    f"{rel_posix} (вложенные пути запрещены)"
                )
            entry = runtime_entries.get(path.name)
            if entry is None:
                raise SystemExit(
                    "Overlay содержит eval-файл, отсутствующий в runtime/MANIFEST.json: "
                    f"{rel_posix} (runtime={runtime_dir})"
                )
            actual_sha = _sha256(path)
            if actual_sha != entry["sha256"]:
                raise SystemExit(
                    "Overlay eval-файл расходится с runtime (stale overlay запрещён): "
                    f"{path} expected_sha256={entry['sha256']} actual_sha256={actual_sha} "
                    f"runtime={runtime_dir / path.name}"
                )
        target = staging / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
        applied.append(rel_posix)
    if not applied:
        raise SystemExit(f"Overlay пуст: {OVERLAY_DIR}")
    return applied


def verify_bundle(staging: Path, *, runtime_eval_dir: Path | None = None) -> int:
    missing = [rel for rel in REQUIRED if not (staging / rel).exists()]
    if missing:
        raise SystemExit("В staging отсутствуют обязательные файлы:\n- " + "\n- ".join(missing))
    runtime_dir = (runtime_eval_dir or RUNTIME_EVAL_DIR).resolve()
    verify_staged_eval_matches_runtime(staging, runtime_dir)
    return verify_draft_prompt_markers(staging)


def write_metadata(staging: Path, dataset_id: str, title: str) -> None:
    # isPrivate обязателен: в бандле лежат синтетические материалы дел и
    # адаптер, публичный датасет недопустим.
    payload = {
        "title": title,
        "id": dataset_id,
        "isPrivate": True,
        "licenses": [{"name": "CC0-1.0"}],
    }
    (staging / "dataset-metadata.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def write_zip(staging: Path, target: Path) -> int:
    target.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(staging.rglob("*")):
            if path.is_file():
                archive.write(path, path.relative_to(staging).as_posix())
                count += 1
    return count


def main(argv: list[str] | None = None) -> int:
    repo = Path(__file__).resolve().parents[3]
    parser = argparse.ArgumentParser(description="Собрать v15 eval dataset для Kaggle")
    parser.add_argument("--source", default=str(repo / "artifacts" / "eval_bundle"))
    parser.add_argument("--out", default=str(repo / "artifacts" / "kaggle" / "v15_bundle"))
    parser.add_argument("--dataset-id", default=DEFAULT_DATASET_ID)
    parser.add_argument("--title", default=DEFAULT_TITLE)
    parser.add_argument("--zip", default=None, help="Дополнительно собрать zip по этому пути")
    parser.add_argument(
        "--extra-draft-eval",
        default=None,
        help="JSONL с курированными draft-кейсами (build_draft_cases.py --curated)",
    )
    args = parser.parse_args(argv)

    source = Path(args.source).resolve()
    staging = Path(args.out).resolve()
    runtime_dir = RUNTIME_EVAL_DIR.resolve()
    copied = stage_bundle(source, staging, runtime_eval_dir=runtime_dir)
    overlay_files = apply_overlay(staging, runtime_eval_dir=runtime_dir)
    merged: dict[str, int] | None = None
    if args.extra_draft_eval:
        merged = merge_extra_draft_eval(staging, Path(args.extra_draft_eval).resolve())
    patch_stats = patch_draft_prompts_in_bundle(staging)
    evidence_stats = inject_draft_evidence(staging)
    draft_verified = verify_bundle(staging, runtime_eval_dir=runtime_dir)
    write_metadata(staging, args.dataset_id, args.title)

    summary = {
        "source": str(source),
        "staging": str(staging),
        "runtime_eval_dir": str(runtime_dir),
        "files": copied,
        "dataset_id": args.dataset_id,
        "required_ok": True,
        "overlay_files": overlay_files,
        "extra_draft_eval": merged,
        "draft_prompts": patch_stats,
        "draft_evidence": evidence_stats,
        "draft_records_verified": draft_verified,
    }
    if args.zip:
        target = Path(args.zip).resolve()
        summary["zip"] = str(target)
        summary["zip_files"] = write_zip(staging, target)
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
