from __future__ import annotations

import argparse
import hashlib
import json
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

TOOL_VERSION = "contamination-check/1"
STATUS_CLEAN = "CLEAN"
STATUS_CONTAMINATED = "CONTAMINATED"
STATUS_UNVERIFIED = "UNVERIFIED"
EXIT_CLEAN = 0
EXIT_INPUT_ERROR = 2
EXIT_CONTAMINATED = 3
EXIT_UNVERIFIED = 4


class InputError(ValueError):
    """Invalid input for the contamination check."""


@dataclass(frozen=True)
class RecordFingerprint:
    record_id: str
    text_sha256: str | None
    source_keys: tuple[str, ...]
    origin: str
    line_no: int | None


def _normalize_text(text: str) -> str:
    # Case-insensitive and whitespace-insensitive, as required.
    return "".join(text.casefold().split())


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _fingerprint_text(text: str) -> str:
    return _sha256_hex(_normalize_text(text))


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _as_str(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value
    return None


def _extract_text(obj: dict[str, Any]) -> str | None:
    # Common shapes: finetune/rag laws have text; gold has span.quote; some have quote/content.
    for key in ("text", "quote", "content"):
        value = _as_str(obj.get(key))
        if value is not None:
            return value
    meta = obj.get("meta")
    if isinstance(meta, dict):
        for key in ("text", "quote", "content"):
            value = _as_str(meta.get(key))
            if value is not None:
                return value
    span = obj.get("span")
    if isinstance(span, dict):
        for key in ("quote", "text"):
            value = _as_str(span.get(key))
            if value is not None:
                return value
    return None


def _extract_source_keys(obj: dict[str, Any]) -> list[str]:
    keys: list[str] = []
    seen: set[str] = set()

    def add(prefix: str, value: str | None) -> None:
        if value is None:
            return
        item = f"{prefix}:{value.strip()}"
        if item not in seen:
            seen.add(item)
            keys.append(item)

    def add_source(source: Any, url: Any) -> None:
        has_specific_locator = False
        if isinstance(source, dict):
            file_name = _as_str(source.get("file"))
            locator = _as_str(source.get("locator"))
            if file_name is not None and locator is not None:
                add("source", f"{file_name}#{locator}")
                has_specific_locator = True
            elif file_name is not None:
                add("source_file", file_name)
        url_value = _as_str(url)
        # source_url is a coarse container (e.g. whole law page). When a
        # precise file+locator is present, using the URL as an independent
        # key would falsely mark different articles from the same law as
        # overlapping. Keep URL as fallback when no specific locator exists.
        if url_value is not None and not has_specific_locator:
            add("source_url", url_value)

    add_source(obj.get("source"), obj.get("source_url"))
    meta = obj.get("meta")
    if isinstance(meta, dict):
        add_source(meta.get("source"), meta.get("source_url"))
        add("id", _as_str(meta.get("id")))
    add("id", _as_str(obj.get("id")))
    add("gold_id", _as_str(obj.get("gold_id")))
    # Gold fact rows may carry a local source id for the case bundle.
    span = obj.get("span")
    if isinstance(span, dict):
        add("source_id", _as_str(span.get("source_id")))
    add("source_id", _as_str(obj.get("source_id")))
    return keys


def _extract_record_id(obj: dict[str, Any], *, fallback: str) -> str:
    for key in ("gold_id", "id", "record_id"):
        value = _as_str(obj.get(key))
        if value is not None:
            return value
    meta = obj.get("meta")
    if isinstance(meta, dict):
        value = _as_str(meta.get("id"))
        if value is not None:
            return value
    return fallback


def _iter_json_items(payload: Any, *, origin: str) -> list[tuple[dict[str, Any], int | None]]:
    if isinstance(payload, list):
        items: list[tuple[dict[str, Any], int | None]] = []
        for index, item in enumerate(payload):
            if not isinstance(item, dict):
                raise InputError(f"{origin}: item at index {index} is not a JSON object")
            items.append((item, index))
        return items
    if isinstance(payload, dict):
        for key in ("records", "items", "cases", "documents"):
            value = payload.get(key)
            if isinstance(value, list):
                return _iter_json_items(value, origin=f"{origin}:{key}")
        return [(payload, None)]
    raise InputError(f"{origin}: unsupported JSON payload type {type(payload).__name__}")


def _record_from_obj(obj: dict[str, Any], *, origin: str, line_no: int | None) -> RecordFingerprint:
    fallback = f"{origin}:{line_no}" if line_no is not None else origin
    record_id = _extract_record_id(obj, fallback=fallback)
    text = _extract_text(obj)
    text_sha256 = _fingerprint_text(text) if text is not None else None
    source_keys = tuple(_extract_source_keys(obj))
    return RecordFingerprint(
        record_id=record_id,
        text_sha256=text_sha256,
        source_keys=source_keys,
        origin=origin,
        line_no=line_no,
    )


def _load_records(path: Path, *, origin_label: str) -> list[RecordFingerprint]:
    if not path.is_file():
        raise InputError(f"file not found: {path}")
    text = path.read_text(encoding="utf-8-sig")
    records: list[RecordFingerprint] = []

    if path.suffix.lower() == ".jsonl":
        for line_no, line in enumerate(text.splitlines(), start=1):
            stripped = line.strip()
            if not stripped:
                continue
            try:
                obj = json.loads(stripped)
            except json.JSONDecodeError as exc:
                raise InputError(f"{origin_label}:{line_no}: invalid JSONL: {exc.msg}") from exc
            if not isinstance(obj, dict):
                raise InputError(f"{origin_label}:{line_no}: expected JSON object")
            records.append(_record_from_obj(obj, origin=origin_label, line_no=line_no))
        return records

    if path.suffix.lower() == ".json":
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            raise InputError(f"{origin_label}: invalid JSON: {exc.msg}") from exc
        for item, index in _iter_json_items(payload, origin=origin_label):
            item_line_no: int | None = None if index is None else index + 1
            records.append(_record_from_obj(item, origin=origin_label, line_no=item_line_no))
        return records

    # Fallback: try JSON then JSONL.
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        payload = None
    if payload is not None:
        for item, index in _iter_json_items(payload, origin=origin_label):
            item_line_no = None if index is None else index + 1
            records.append(_record_from_obj(item, origin=origin_label, line_no=item_line_no))
        return records

    for line_no, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped:
            continue
        try:
            obj = json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise InputError(f"{origin_label}:{line_no}: invalid JSONL: {exc.msg}") from exc
        if not isinstance(obj, dict):
            raise InputError(f"{origin_label}:{line_no}: expected JSON object")
        records.append(_record_from_obj(obj, origin=origin_label, line_no=line_no))
    return records


def _collect_records(paths: list[Path], *, kind: str) -> list[RecordFingerprint]:
    collected: list[RecordFingerprint] = []
    for path in paths:
        origin_label = f"{kind}:{path}"
        collected.extend(_load_records(path, origin_label=origin_label))
    return collected


def _index_by_text(records: list[RecordFingerprint]) -> dict[str, list[RecordFingerprint]]:
    index: dict[str, list[RecordFingerprint]] = {}
    for record in records:
        if record.text_sha256 is None:
            continue
        index.setdefault(record.text_sha256, []).append(record)
    return index


def _index_by_source(records: list[RecordFingerprint]) -> dict[str, list[RecordFingerprint]]:
    index: dict[str, list[RecordFingerprint]] = {}
    for record in records:
        for key in record.source_keys:
            index.setdefault(key, []).append(record)
    return index


def _overlap_samples(
    train_records: list[RecordFingerprint],
    eval_records: list[RecordFingerprint],
    *,
    limit: int = 20,
) -> dict[str, Any]:
    train_text = _index_by_text(train_records)
    train_source = _index_by_source(train_records)

    samples: list[dict[str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    by_text = 0
    by_source = 0
    matched_eval_ids: set[str] = set()

    for record in eval_records:
        text_match = record.text_sha256 is not None and record.text_sha256 in train_text
        source_match_keys = [key for key in record.source_keys if key in train_source]
        source_match = bool(source_match_keys)
        if not text_match and not source_match:
            continue
        matched_eval_ids.add(f"{record.origin}:{record.line_no}:{record.record_id}")
        if text_match:
            by_text += 1
        if source_match:
            by_source += 1
        match_kind = "both" if text_match and source_match else ("text" if text_match else "source")
        if text_match and record.text_sha256 is not None:
            train_match = train_text[record.text_sha256][0]
            match_key = record.text_sha256
        else:
            match_key = source_match_keys[0]
            train_match = train_source[match_key][0]
        sample_key = (record.record_id, train_match.record_id, match_kind)
        if sample_key in seen:
            continue
        seen.add(sample_key)
        if len(samples) < limit:
            samples.append(
                {
                    "eval_id": record.record_id,
                    "train_id": train_match.record_id,
                    "match": match_kind,
                    "match_key_sha256": _sha256_hex(match_key),
                }
            )

    return {
        "count": len(matched_eval_ids),
        "by_text": by_text,
        "by_source": by_source,
        "samples": samples,
    }


def _manifest_is_evidence(path: Path | None) -> tuple[bool, str | None]:
    if path is None:
        return False, "manifest path not provided"
    if not path.is_file():
        return False, f"file not found: {path}"
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception as exc:  # noqa: BLE001 - reported as evidence absence
        return False, f"invalid JSON: {exc}"
    if not isinstance(payload, dict) or not payload:
        return False, "manifest is empty or not a JSON object"
    # A real training manifest must declare train files.
    train_files = payload.get("train_files")
    if not isinstance(train_files, list) or len(train_files) == 0:
        return False, "manifest.train_files is missing or empty"
    return True, None


def _file_entry(path: Path, *, purpose: str) -> dict[str, Any]:
    if not path.is_file():
        raise InputError(f"file not found: {path}")
    records = _load_records(path, origin_label=str(path))
    return {
        "path": path.as_posix(),
        "sha256": _sha256_file(path),
        "records": len(records),
        "purpose": purpose,
    }


def _set_entry(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise InputError(f"file not found: {path}")
    records = _load_records(path, origin_label=str(path))
    return {
        "path": path.as_posix(),
        "sha256": _sha256_file(path),
        "records": len(records),
    }


def _purpose_for_train(path: Path) -> str:
    name = path.name.lower()
    if "law" in name:
        return "finetune_laws"
    if "practice" in name:
        return "finetune_practice"
    if "finetune" in str(path).lower():
        return "finetune"
    return "train"


def build_manifest(
    *,
    train_paths: list[Path],
    eval_paths: list[Path],
    gold_paths: list[Path],
    contamination_status: str,
) -> dict[str, Any]:
    train_files = [_file_entry(path, purpose=_purpose_for_train(path)) for path in train_paths]
    eval_sets = [_set_entry(path) for path in eval_paths]
    gold_sets = [_set_entry(path) for path in gold_paths]
    return {
        "format": "courtdraft-training-manifest/v1",
        "tool_version": TOOL_VERSION,
        "checked_at": datetime.now(UTC).replace(microsecond=0).isoformat(),
        "contamination_status": contamination_status,
        "train_files": train_files,
        "eval_sets": eval_sets,
        "gold_sets": gold_sets,
    }


def _read_manifest_payload(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return None
    if not isinstance(payload, dict):
        return None
    return payload


def write_manifest(path: Path, manifest: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = _read_manifest_payload(path)
    if existing is not None:
        # Preserve checked_at when the manifest content is otherwise identical.
        stable_existing = {k: v for k, v in existing.items() if k != "checked_at"}
        stable_new = {k: v for k, v in manifest.items() if k != "checked_at"}
        if stable_existing == stable_new and "checked_at" in existing:
            manifest = dict(manifest)
            manifest["checked_at"] = existing["checked_at"]
    path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def evaluate(
    *,
    train_paths: list[Path],
    eval_paths: list[Path],
    gold_paths: list[Path],
    manifest_path: Path | None,
) -> dict[str, Any]:
    train_records = _collect_records(train_paths, kind="train")
    eval_records = _collect_records(eval_paths, kind="eval")
    gold_records = _collect_records(gold_paths, kind="gold")

    overlap_eval = _overlap_samples(train_records, eval_records)
    overlap_gold = _overlap_samples(train_records, gold_records)

    total_overlap_count = overlap_eval["count"] + overlap_gold["count"]
    manifest_ok, manifest_issue = _manifest_is_evidence(manifest_path)

    eval_record_count = len(eval_records) + len(gold_records)
    train_record_count = len(train_records)

    if train_record_count == 0 or eval_record_count == 0:
        comparison_status = STATUS_UNVERIFIED
    elif total_overlap_count > 0:
        comparison_status = STATUS_CONTAMINATED
    else:
        comparison_status = STATUS_CLEAN

    status = STATUS_UNVERIFIED if not manifest_ok else comparison_status

    return {
        "tool_version": TOOL_VERSION,
        "status": status,
        "comparison_status": comparison_status,
        "manifest_evidence": {
            "path": manifest_path.as_posix() if manifest_path is not None else None,
            "ok": manifest_ok,
            "issue": manifest_issue,
        },
        "train_records": train_record_count,
        "eval_records": len(eval_records),
        "gold_records": len(gold_records),
        "overlaps": {
            "count": total_overlap_count,
            "by_text": overlap_eval["by_text"] + overlap_gold["by_text"],
            "by_source": overlap_eval["by_source"] + overlap_gold["by_source"],
            "eval": overlap_eval,
            "gold": overlap_gold,
            "samples": (overlap_eval["samples"] + overlap_gold["samples"])[:20],
        },
    }


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Fail-closed contamination check for training/eval/gold data. "
            "Compares normalized text fingerprints and source locators. "
            "Missing manifest evidence => UNVERIFIED."
        )
    )
    parser.add_argument(
        "--train",
        action="append",
        default=[],
        help="Path to a training JSON/JSONL file (repeatable).",
    )
    parser.add_argument(
        "--eval",
        action="append",
        default=[],
        help="Path to an eval JSON/JSONL file (repeatable).",
    )
    parser.add_argument(
        "--gold",
        action="append",
        default=[],
        help="Path to a gold JSON/JSONL file (repeatable).",
    )
    parser.add_argument(
        "--manifest",
        default=None,
        help="Training manifest path used as contamination evidence.",
    )
    parser.add_argument(
        "--write-manifest",
        default=None,
        help="Write/update training manifest to this path (sha256 computed from actual files).",
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON report (default behavior).")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_arg_parser()
    args = parser.parse_args(argv)

    train_paths = [Path(value) for value in args.train]
    eval_paths = [Path(value) for value in args.eval]
    gold_paths = [Path(value) for value in args.gold]
    manifest_path = Path(args.manifest) if args.manifest else None
    write_manifest_path = Path(args.write_manifest) if args.write_manifest else None

    # Only an explicit --manifest counts as evidence. --write-manifest is an output path.
    evidence_manifest_path = manifest_path

    try:
        report = evaluate(
            train_paths=train_paths,
            eval_paths=eval_paths,
            gold_paths=gold_paths,
            manifest_path=evidence_manifest_path,
        )
        if write_manifest_path is not None:
            manifest = build_manifest(
                train_paths=train_paths,
                eval_paths=eval_paths,
                gold_paths=gold_paths,
                contamination_status=report["comparison_status"],
            )
            write_manifest(write_manifest_path, manifest)
            report["manifest_written"] = write_manifest_path.as_posix()
    except InputError as exc:
        sys.stderr.write(f"input error: {exc}\n")
        return EXIT_INPUT_ERROR
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        sys.stderr.write(f"input error: {exc}\n")
        return EXIT_INPUT_ERROR

    sys.stdout.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")

    if report["status"] == STATUS_CONTAMINATED:
        return EXIT_CONTAMINATED
    if report["status"] == STATUS_UNVERIFIED:
        return EXIT_UNVERIFIED
    return EXIT_CLEAN


if __name__ == "__main__":
    raise SystemExit(main())
