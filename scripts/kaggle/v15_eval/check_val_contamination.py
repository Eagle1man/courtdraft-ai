"""Fail-closed check: val contamination evidence for v15 LoRA training.

Reads a training manifest and an eval.jsonl and reports whether val/eval cases
or documents overlap with the training set. If evidence is missing or invalid,
the status is UNVERIFIED (exit 2) and the script never prints "clean".

No network, no cloud, stdlib only.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

STATUS_CLEAN = "CLEAN"
STATUS_CONTAMINATED = "CONTAMINATED"
STATUS_UNVERIFIED = "UNVERIFIED"


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line_no, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), start=1):
        text = line.strip()
        if not text:
            continue
        value = json.loads(text)
        if not isinstance(value, dict):
            raise TypeError(f"{path}:{line_no}: expected JSON object")
        rows.append(value)
    return rows


def _as_str_list(value: Any) -> list[str] | None:
    if not isinstance(value, list):
        return None
    out: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            return None
        out.append(item.strip())
    return out


def _extract_manifest_sets(manifest: Any) -> tuple[set[str] | None, set[str] | None, list[str]]:
    missing: list[str] = []
    if not isinstance(manifest, dict):
        return None, None, ["manifest_root_object"]

    case_ids = _as_str_list(manifest.get("case_ids"))
    if case_ids is None:
        missing.append("case_ids")

    doc_ids = _as_str_list(manifest.get("doc_ids"))
    # doc_ids may be absent in some manifests; treat as missing evidence, not empty proof.
    if doc_ids is None:
        missing.append("doc_ids")

    return (set(case_ids) if case_ids is not None else None), (
        set(doc_ids) if doc_ids is not None else None
    ), missing


def _extract_eval_sets(eval_rows: list[dict[str, Any]], split: str) -> tuple[set[str], set[str]]:
    case_ids: set[str] = set()
    doc_ids: set[str] = set()
    for row in eval_rows:
        if row.get("split") != split:
            continue
        case_id = row.get("case_id")
        if isinstance(case_id, str) and case_id.strip():
            case_ids.add(case_id.strip())
        # Optional doc-level evidence. We only count explicit doc ids if present.
        for key in ("doc_id", "gold_doc"):
            value = row.get(key)
            if isinstance(value, str) and value.strip():
                doc_ids.add(value.strip())
        expected = row.get("expected")
        if isinstance(expected, dict):
            for key in ("gold_doc", "doc_id"):
                value = expected.get(key)
                if isinstance(value, str) and value.strip():
                    doc_ids.add(value.strip())
    return case_ids, doc_ids


def _sorted_overlap(values: set[str], train_values: set[str] | None) -> list[str]:
    if train_values is None:
        return []
    return sorted(values & train_values)


def evaluate(
    *,
    manifest: Any | None,
    manifest_error: str | None,
    eval_rows: list[dict[str, Any]] | None,
    eval_error: str | None,
) -> dict[str, Any]:
    report: dict[str, Any] = {
        "status": STATUS_UNVERIFIED,
        "val_overlap": {"case_ids": [], "doc_ids": []},
        "eval_overlap": {"case_ids": [], "doc_ids": []},
        "missing_fields": [],
        "errors": [],
    }

    if eval_error is not None:
        report["errors"].append(f"eval: {eval_error}")
        return report
    if eval_rows is None:
        report["errors"].append("eval: missing")
        return report

    if manifest_error is not None:
        report["errors"].append(f"manifest: {manifest_error}")
        return report
    if manifest is None:
        report["errors"].append("manifest: missing")
        return report

    train_case_ids, train_doc_ids, missing_fields = _extract_manifest_sets(manifest)
    report["missing_fields"] = missing_fields

    val_case_ids, val_doc_ids = _extract_eval_sets(eval_rows, "val")
    eval_case_ids, eval_doc_ids = _extract_eval_sets(eval_rows, "eval")

    val_case_overlap = _sorted_overlap(val_case_ids, train_case_ids)
    eval_case_overlap = _sorted_overlap(eval_case_ids, train_case_ids)
    val_doc_overlap = _sorted_overlap(val_doc_ids, train_doc_ids)
    eval_doc_overlap = _sorted_overlap(eval_doc_ids, train_doc_ids)

    report["val_overlap"] = {"case_ids": val_case_overlap, "doc_ids": val_doc_overlap}
    report["eval_overlap"] = {"case_ids": eval_case_overlap, "doc_ids": eval_doc_overlap}
    report["counts"] = {
        "val_case_ids": len(val_case_ids),
        "eval_case_ids": len(eval_case_ids),
        "val_doc_ids": len(val_doc_ids),
        "eval_doc_ids": len(eval_doc_ids),
        "train_case_ids": len(train_case_ids) if train_case_ids is not None else None,
        "train_doc_ids": len(train_doc_ids) if train_doc_ids is not None else None,
    }

    # Fail-closed: without case_ids we cannot prove absence of contamination.
    if train_case_ids is None:
        report["errors"].append("manifest: case_ids missing or invalid; cannot prove clean")
        report["status"] = STATUS_UNVERIFIED
        return report

    contaminated = bool(val_case_overlap or val_doc_overlap)
    eval_contaminated = bool(eval_case_overlap or eval_doc_overlap)

    if contaminated:
        report["status"] = STATUS_CONTAMINATED
        return report

    # If doc_ids evidence is missing, we can only prove case-id cleanliness.
    if train_doc_ids is None:
        report["status"] = STATUS_UNVERIFIED
        report["errors"].append(
            "manifest: doc_ids missing or invalid; case_id overlap is clean but doc-level proof is absent"
        )
        # Keep eval overlap visible; it does not make val clean/dirty by itself.
        report["eval_only_overlap"] = eval_contaminated and not contaminated
        return report

    if eval_contaminated:
        # Eval overlap is reported, but the requested val status is clean.
        report["status"] = STATUS_CLEAN
        report["eval_only_overlap"] = True
        report["notes"] = [
            "No val overlap found. Eval overlap exists; eval is not a contamination-proof holdout."
        ]
        return report

    report["status"] = STATUS_CLEAN
    report["eval_only_overlap"] = False
    return report


def _read_manifest(path: Path | None) -> tuple[Any | None, str | None]:
    if path is None:
        return None, "manifest path not provided"
    if not path.is_file():
        return None, f"file not found: {path}"
    try:
        return _load_json(path), None
    except Exception as exc:  # noqa: BLE001 - CLI reports error as evidence absence
        return None, f"invalid JSON: {exc}"


def _read_eval(path: Path) -> tuple[list[dict[str, Any]] | None, str | None]:
    if not path.is_file():
        return None, f"file not found: {path}"
    try:
        return _load_jsonl(path), None
    except Exception as exc:  # noqa: BLE001 - CLI reports error
        return None, f"invalid JSONL: {exc}"


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Fail-closed val contamination check for v15 LoRA. "
            "Missing/invalid manifest => UNVERIFIED (exit 2), never 'clean'."
        )
    )
    parser.add_argument("--manifest", default=None, help="Path to training manifest JSON")
    parser.add_argument("--eval", required=True, help="Path to eval.jsonl")
    parser.add_argument("--json", action="store_true", help="Print JSON report (default)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    manifest_path = Path(args.manifest) if args.manifest else None
    eval_path = Path(args.eval)

    manifest, manifest_error = _read_manifest(manifest_path)
    eval_rows, eval_error = _read_eval(eval_path)
    report = evaluate(
        manifest=manifest,
        manifest_error=manifest_error,
        eval_rows=eval_rows,
        eval_error=eval_error,
    )
    report["manifest_path"] = str(manifest_path) if manifest_path is not None else None
    report["eval_path"] = str(eval_path)

    sys.stdout.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")

    if report["status"] == STATUS_UNVERIFIED:
        # Explicit message for humans/logs; JSON already carries status.
        sys.stderr.write("val contamination UNVERIFIED: insufficient or invalid evidence\n")
        return 2
    if report["status"] == STATUS_CONTAMINATED:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
