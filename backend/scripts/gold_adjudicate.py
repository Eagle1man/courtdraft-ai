"""Adjudication of human-gold verdicts for criminal case defects.

Accepts gold-site exports and/or the markdown review table, validates them
against the expected defect set, and writes a human-gold artifact with an
explicit claims_allowed gate.

No PII or document texts are logged. Files are written as UTF-8 with LF.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

PROTOCOL = "criminal-gold-v1"
VERDICT_YES = "ДА"
VERDICT_NO = "НЕТ"
VERDICT_CLARIFY = "УТОЧНИТЬ"
VALID_VERDICTS = {VERDICT_YES, VERDICT_NO, VERDICT_CLARIFY}

# Accepted input aliases -> canonical verdict.
VERDICT_ALIASES: dict[str, str] = {
    "ДА": VERDICT_YES,
    "YES": VERDICT_YES,
    "DEFECT": VERDICT_YES,
    "TRUE": VERDICT_YES,
    "НЕТ": VERDICT_NO,
    "NO": VERDICT_NO,
    "NO_DEFECT": VERDICT_NO,
    "FALSE": VERDICT_NO,
    "УТОЧНИТЬ": VERDICT_CLARIFY,
    "CLARIFY": VERDICT_CLARIFY,
    "UNSURE": VERDICT_CLARIFY,
    "UNKNOWN": VERDICT_CLARIFY,
}

DEFAULT_EXPECTED = Path("data/criminal_bench/case-1-247-2026/expected.json")
DEFAULT_OUT = Path("data/gold/case-1-247-2026/human-gold.json")
DEFAULT_REVIEW_MD = Path("analysis/CRIMINAL_GOLD_REVIEW.md")


class AdjudicationError(ValueError):
    """User-facing validation error. No traceback at CLI boundary."""


@dataclass(frozen=True)
class CanonicalDefect:
    defect_id: str
    index: int
    doc_index: int
    expected_code: str
    kind: str


@dataclass(frozen=True)
class VerdictRecord:
    defect_id: str
    verdict: str
    comment: str
    source: str


def _configure_stdio() -> None:
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name)
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _resolve(path: Path) -> Path:
    if path.is_absolute():
        return path
    cwd_path = Path.cwd() / path
    repo_path = _repo_root() / path
    if cwd_path.exists():
        return cwd_path
    if repo_path.exists():
        return repo_path
    # Default-style paths are repo-root relative; other new outputs follow cwd.
    parts = path.parts
    if parts and parts[0] in {"data", "analysis", "docs", "backend"}:
        return repo_path
    return cwd_path


def _load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError as exc:
        raise AdjudicationError(f"файл не найден: {path}") from exc
    except OSError as exc:
        raise AdjudicationError(f"не удалось прочитать {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise AdjudicationError(f"битый JSON в {path}: {exc.msg}") from exc


def load_expected(path: Path) -> list[CanonicalDefect]:
    payload = _load_json(path)
    if not isinstance(payload, dict):
        raise AdjudicationError("expected.json должен быть объектом")
    defects = payload.get("defects")
    if not isinstance(defects, list) or not defects:
        raise AdjudicationError("expected.json: отсутствует непустой список defects")
    result: list[CanonicalDefect] = []
    seen_codes: set[str] = set()
    for index, item in enumerate(defects, start=1):
        if not isinstance(item, dict):
            raise AdjudicationError(f"expected.json: defect #{index} не объект")
        expected_code = item.get("expected_code")
        kind = item.get("kind")
        doc_index = item.get("doc_index")
        if not isinstance(expected_code, str) or not expected_code.strip():
            raise AdjudicationError(f"expected.json: defect #{index} без expected_code")
        if not isinstance(kind, str) or not kind.strip():
            raise AdjudicationError(f"expected.json: defect #{index} без kind")
        if not isinstance(doc_index, int):
            raise AdjudicationError(f"expected.json: defect #{index} без doc_index")
        code = expected_code.strip()
        if code in seen_codes:
            raise AdjudicationError(f"expected.json: дублирующийся expected_code {code}")
        seen_codes.add(code)
        result.append(
            CanonicalDefect(
                defect_id=f"d-{index:02d}",
                index=index,
                doc_index=doc_index,
                expected_code=code,
                kind=kind.strip(),
            )
        )
    return result


def _canonical_verdict(value: object, *, where: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise AdjudicationError(f"{where}: пустой verdict")
    raw = value.strip()
    canonical = VERDICT_ALIASES.get(raw.upper())
    if canonical is None:
        raise AdjudicationError(
            f"{where}: недопустимый verdict {raw!r} (ожидается ДА/НЕТ/УТОЧНИТЬ)"
        )
    return canonical


def _normalize_comment(value: object) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise AdjudicationError("comment должен быть строкой")
    return value.strip()


def _id_aliases(defect: CanonicalDefect) -> set[str]:
    # NOTE: doc_index is intentionally not used as an alias because it can
    # collide with ordinal ids (e.g. doc_index 4 vs defect #4).
    return {
        defect.defect_id,
        f"d-{defect.index}",
        str(defect.index),
        f"{defect.index:02d}",
        f"f-{defect.index:05d}",
        defect.expected_code,
        defect.expected_code.lower(),
        defect.kind,
        defect.kind.lower(),
    }


def _build_id_map(defects: list[CanonicalDefect]) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for defect in defects:
        for alias in _id_aliases(defect):
            key = alias.strip().lower()
            if not key:
                continue
            existing = mapping.get(key)
            if existing is not None and existing != defect.defect_id:
                raise AdjudicationError(
                    f"внутренняя ошибка: неоднозначный идентификатор {alias!r}"
                )
            mapping[key] = defect.defect_id
    return mapping


def _resolve_defect_id(raw: object, *, where: str, id_map: dict[str, str]) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise AdjudicationError(f"{where}: отсутствует defect_id")
    key = raw.strip().lower()
    resolved = id_map.get(key)
    if resolved is None:
        raise AdjudicationError(f"{where}: неизвестный defect_id {raw.strip()!r}")
    return resolved


def _extract_verdict_items(payload: Any, *, source: str) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        items = payload
    elif isinstance(payload, dict):
        for key in ("verdicts", "answers", "items", "records"):
            value = payload.get(key)
            if isinstance(value, list):
                items = value
                break
        else:
            raise AdjudicationError(
                f"{source}: ожидается список вердиктов или объект с verdicts/answers/items"
            )
    else:
        raise AdjudicationError(f"{source}: ожидается JSON-объект или список")

    result: list[dict[str, Any]] = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            raise AdjudicationError(f"{source}: запись {index} должна быть объектом")
        result.append(item)
    return result


def load_export_verdicts(
    path: Path,
    *,
    defects: list[CanonicalDefect],
    id_map: dict[str, str],
) -> list[VerdictRecord]:
    payload = _load_json(path)
    source = f"export:{path.name}"
    items = _extract_verdict_items(payload, source=source)

    records: list[VerdictRecord] = []
    for index, item in enumerate(items):
        raw_id = item.get("defect_id")
        if raw_id is None:
            raw_id = item.get("item_id")
        if raw_id is None:
            raw_id = item.get("id")
        where = f"{source}#{index + 1}"
        defect_id = _resolve_defect_id(raw_id, where=where, id_map=id_map)

        verdict = _canonical_verdict(item.get("verdict"), where=f"{where} ({defect_id})")
        comment = _normalize_comment(item.get("comment"))
        records.append(
            VerdictRecord(
                defect_id=defect_id,
                verdict=verdict,
                comment=comment,
                source=source,
            )
        )
    return records


def _extract_reviewer(payload: Any) -> str | None:
    if not isinstance(payload, dict):
        return None
    for key in ("reviewer", "annotator", "author"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _extract_reviewed_at(payload: Any) -> str | None:
    if not isinstance(payload, dict):
        return None
    for key in ("reviewed_at", "exported_at", "created_at"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def parse_review_md(path: Path, *, defects: list[CanonicalDefect]) -> list[VerdictRecord]:
    try:
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError as exc:
        raise AdjudicationError(f"файл не найден: {path}") from exc
    except OSError as exc:
        raise AdjudicationError(f"не удалось прочитать {path}: {exc}") from exc

    records: list[VerdictRecord] = []
    source = f"review-md:{path.name}"

    # Table rows: | № | ... | Ваш вердикт |
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped.startswith("|"):
            continue
        if re.match(r"^\|[\s\-:|]+\|$", stripped):
            continue
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        if len(cells) < 7:
            continue
        index_cell = cells[0]
        if not index_cell.isdigit():
            continue
        index = int(index_cell)
        if index < 1 or index > len(defects):
            raise AdjudicationError(
                f"{source}: строка {index} вне диапазона 1..{len(defects)}"
            )
        verdict_cell = cells[-1].strip()
        comment = ""
        verdict_text = verdict_cell
        match = re.match(r"^(ДА|НЕТ|УТОЧНИТЬ)\b[\s:—\-]*(.*)$", verdict_cell, flags=re.IGNORECASE)
        if match:
            verdict_text = match.group(1).upper()
            comment = match.group(2).strip()
        if not verdict_text:
            # Empty verdict cell means not marked yet; coverage check will catch it.
            continue
        canonical = _canonical_verdict(verdict_text, where=f"{source}#row-{index}")
        defect = defects[index - 1]
        records.append(
            VerdictRecord(
                defect_id=defect.defect_id,
                verdict=canonical,
                comment=comment,
                source=source,
            )
        )

    # Checklist format: "- [x] 1. ДА comment"
    if not records:
        for line in text.splitlines():
            m = re.match(
                r"^\s*[-*]\s*\[[xX ]\]\s*(\d+)\s*[\.\):\-]\s*(ДА|НЕТ|УТОЧНИТЬ)\b[\s:—\-]*(.*)$",
                line,
            )
            if not m:
                continue
            index = int(m.group(1))
            if index < 1 or index > len(defects):
                raise AdjudicationError(
                    f"{source}: пункт {index} вне диапазона 1..{len(defects)}"
                )
            canonical = _canonical_verdict(m.group(2), where=f"{source}#item-{index}")
            records.append(
                VerdictRecord(
                    defect_id=defects[index - 1].defect_id,
                    verdict=canonical,
                    comment=m.group(3).strip(),
                    source=source,
                )
            )

    return records


def merge_verdicts(records: list[VerdictRecord]) -> list[VerdictRecord]:
    by_id: dict[str, VerdictRecord] = {}
    for record in records:
        existing = by_id.get(record.defect_id)
        if existing is None:
            by_id[record.defect_id] = record
            continue
        if existing.verdict == record.verdict and existing.comment == record.comment:
            # Idempotent: identical verdict is not a duplicate error.
            continue
        raise AdjudicationError(
            f"конфликтующие вердикты для {record.defect_id}: "
            f"{existing.source}={existing.verdict} vs {record.source}={record.verdict}"
        )
    return [by_id[key] for key in sorted(by_id)]


def validate_verdicts(
    verdicts: list[VerdictRecord],
    *,
    defects: list[CanonicalDefect],
) -> list[str]:
    problems: list[str] = []
    known = {defect.defect_id for defect in defects}
    seen: set[str] = set()
    for record in verdicts:
        if record.defect_id not in known:
            problems.append(f"лишний defect_id: {record.defect_id}")
            continue
        if record.defect_id in seen:
            problems.append(f"дублирующийся defect_id: {record.defect_id}")
            continue
        seen.add(record.defect_id)
        if record.verdict not in VALID_VERDICTS:
            problems.append(f"{record.defect_id}: недопустимый verdict")
        if not record.verdict.strip():
            problems.append(f"{record.defect_id}: пустой verdict")

    missing = [defect.defect_id for defect in defects if defect.defect_id not in seen]
    for defect_id in missing:
        problems.append(f"не размечен defect_id: {defect_id}")
    return problems


def build_human_gold(
    *,
    defects: list[CanonicalDefect],
    verdicts: list[VerdictRecord],
    case_id: str,
    reviewer: str,
    reviewed_at: str,
    confirm: bool,
) -> dict[str, Any]:
    by_id = {record.defect_id: record for record in verdicts}
    ordered: list[dict[str, str]] = []
    for defect in defects:
        record = by_id.get(defect.defect_id)
        if record is None:
            continue
        ordered.append(
            {
                "defect_id": defect.defect_id,
                "verdict": record.verdict,
                "comment": record.comment,
            }
        )

    total = len(defects)
    marked = len(ordered)
    all_marked = marked == total
    has_clarify = any(item["verdict"] == VERDICT_CLARIFY for item in ordered)
    has_open = any(item["verdict"] not in {VERDICT_YES, VERDICT_NO} for item in ordered)
    is_complete = all_marked and not has_clarify and not has_open
    # The task requires: without --confirm file is written with status=incomplete,
    # claims_allowed=false. With --confirm, it becomes complete+allowed only when
    # actually complete.
    if confirm and is_complete:
        status = "complete"
        claims_allowed = True
    else:
        status = "incomplete"
        claims_allowed = False

    return {
        "case_id": case_id,
        "reviewer": reviewer,
        "reviewed_at": reviewed_at,
        "protocol": PROTOCOL,
        "verdicts": ordered,
        "coverage": {"marked": marked, "total": total},
        "status": status,
        "claims_allowed": claims_allowed,
    }


def _collect_verdicts(
    *,
    export_path: Path | None,
    review_md_path: Path | None,
    defects: list[CanonicalDefect],
    id_map: dict[str, str],
) -> tuple[list[VerdictRecord], str | None, str | None]:
    records: list[VerdictRecord] = []
    reviewer: str | None = None
    reviewed_at: str | None = None

    if export_path is not None:
        payload = _load_json(export_path)
        reviewer = _extract_reviewer(payload) or reviewer
        reviewed_at = _extract_reviewed_at(payload) or reviewed_at
        records.extend(load_export_verdicts(export_path, defects=defects, id_map=id_map))

    if review_md_path is not None:
        records.extend(parse_review_md(review_md_path, defects=defects))

    if not records:
        if export_path is not None or review_md_path is not None:
            raise AdjudicationError(
                "Пустой экспорт: не найдено ни одной записи вердикта (answers/verdicts пуст)"
            )
        raise AdjudicationError("Не указан источник: передайте --export и/или --review-md")

    return merge_verdicts(records), reviewer, reviewed_at


def _require_reviewer(value: str | None) -> str:
    if value is None or not value.strip():
        raise AdjudicationError("не указан reviewer (используйте --reviewer)")
    return value.strip()


def _iso_now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _normalize_reviewed_at(value: str | None) -> str:
    if value is None or not value.strip():
        return _iso_now()
    text = value.strip()
    try:
        if text.endswith("Z"):
            datetime.fromisoformat(text[:-1] + "+00:00")
        else:
            datetime.fromisoformat(text)
    except ValueError as exc:
        raise AdjudicationError(f"некорректный reviewed_at: {text!r}") from exc
    return text


def _case_id_from_expected(payload: Any) -> str:
    if isinstance(payload, dict):
        value = payload.get("case_id")
        if isinstance(value, str) and value.strip():
            return value.strip()
        number = payload.get("case_number")
        if isinstance(number, str) and number.strip():
            normalized = number.strip().replace("/", "-")
            return f"case-{normalized}"
    return "case-unknown"


def _load_expected_case_id(path: Path) -> str:
    return _case_id_from_expected(_load_json(path))


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    path.write_text(text, encoding="utf-8", newline="\n")


def _print_status(payload: dict[str, Any]) -> None:
    coverage = payload.get("coverage", {})
    marked = coverage.get("marked", "?")
    total = coverage.get("total", "?")
    status = payload.get("status", "?")
    claims_allowed = payload.get("claims_allowed")
    case_id = payload.get("case_id", "?")
    reviewer = payload.get("reviewer", "?")
    print(f"case_id: {case_id}")
    print(f"reviewer: {reviewer}")
    print(f"coverage: {marked}/{total}")
    print(f"status: {status}")
    print(f"claims_allowed: {claims_allowed}")
    verdicts = payload.get("verdicts", [])
    if isinstance(verdicts, list):
        by_verdict: dict[str, int] = {}
        for item in verdicts:
            if isinstance(item, dict):
                verdict = str(item.get("verdict", ""))
                by_verdict[verdict] = by_verdict.get(verdict, 0) + 1
        for name in (VERDICT_YES, VERDICT_NO, VERDICT_CLARIFY):
            if name in by_verdict:
                print(f"  {name}: {by_verdict[name]}")


def _cmd_import(args: argparse.Namespace) -> int:
    expected_path = _resolve(Path(args.expected))
    defects = load_expected(expected_path)
    id_map = _build_id_map(defects)
    case_id = _load_expected_case_id(expected_path)

    export_path = _resolve(Path(args.export)) if args.export else None
    review_md_path = _resolve(Path(args.review_md)) if args.review_md else None
    if export_path is None and review_md_path is None:
        raise AdjudicationError("укажите --export и/или --review-md")

    verdicts, payload_reviewer, payload_reviewed_at = _collect_verdicts(
        export_path=export_path,
        review_md_path=review_md_path,
        defects=defects,
        id_map=id_map,
    )

    problems = validate_verdicts(verdicts, defects=defects)
    if problems:
        for problem in problems:
            print(f"- {problem}", file=sys.stderr)
        return 2

    reviewer = _require_reviewer(args.reviewer or payload_reviewer)
    reviewed_at = _normalize_reviewed_at(args.reviewed_at or payload_reviewed_at)
    result = build_human_gold(
        defects=defects,
        verdicts=verdicts,
        case_id=case_id,
        reviewer=reviewer,
        reviewed_at=reviewed_at,
        confirm=bool(args.confirm),
    )

    out_path = _resolve(Path(args.out))
    if args.dry_run:
        print(f"dry-run: запись не выполнена ({out_path})")
        _print_status(result)
        return 0

    _write_json(out_path, result)
    print(f"written: {out_path}")
    _print_status(result)
    return 0


def _cmd_validate(args: argparse.Namespace) -> int:
    expected_path = _resolve(Path(args.expected))
    defects = load_expected(expected_path)
    id_map = _build_id_map(defects)

    export_path = _resolve(Path(args.export)) if args.export else None
    review_md_path = _resolve(Path(args.review_md)) if args.review_md else None
    input_path = _resolve(Path(args.input)) if args.input else None

    records: list[VerdictRecord] = []
    if input_path is not None:
        payload = _load_json(input_path)
        if isinstance(payload, dict) and isinstance(payload.get("verdicts"), list):
            items = payload["verdicts"]
            for index, item in enumerate(items):
                if not isinstance(item, dict):
                    raise AdjudicationError(f"human-gold: verdict #{index + 1} не объект")
                where = f"human-gold#{index + 1}"
                defect_id = _resolve_defect_id(
                    item.get("defect_id"), where=where, id_map=id_map
                )
                verdict = _canonical_verdict(item.get("verdict"), where=f"{where} ({defect_id})")
                comment = _normalize_comment(item.get("comment"))
                records.append(
                    VerdictRecord(
                        defect_id=defect_id,
                        verdict=verdict,
                        comment=comment,
                        source="human-gold",
                    )
                )
        else:
            records.extend(load_export_verdicts(input_path, defects=defects, id_map=id_map))

    if export_path is not None:
        records.extend(load_export_verdicts(export_path, defects=defects, id_map=id_map))
    if review_md_path is not None:
        records.extend(parse_review_md(review_md_path, defects=defects))
    if not records:
        raise AdjudicationError("укажите --input и/или --export/--review-md")

    merged = merge_verdicts(records)
    problems = validate_verdicts(merged, defects=defects)
    if problems:
        print(f"invalid: {len(problems)} problem(s)")
        for problem in problems:
            print(f"- {problem}")
        return 2

    print(f"valid: {len(merged)}/{len(defects)} verdicts")
    has_clarify = any(r.verdict == VERDICT_CLARIFY for r in merged)
    if has_clarify:
        print("gate: incomplete (есть УТОЧНИТЬ)")
    else:
        print("gate: ready for confirm")
    return 0


def _cmd_write(args: argparse.Namespace) -> int:
    # write is an explicit alias of import with the same semantics.
    return _cmd_import(args)


def _cmd_status(args: argparse.Namespace) -> int:
    input_path = _resolve(Path(args.input))
    payload = _load_json(input_path)
    if not isinstance(payload, dict):
        raise AdjudicationError("human-gold должен быть JSON-объектом")

    if args.expected:
        expected_path = _resolve(Path(args.expected))
        defects = load_expected(expected_path)
        id_map = _build_id_map(defects)
        verdicts_raw = payload.get("verdicts")
        if not isinstance(verdicts_raw, list):
            raise AdjudicationError("human-gold: verdicts должен быть списком")
        records: list[VerdictRecord] = []
        for index, item in enumerate(verdicts_raw):
            if not isinstance(item, dict):
                raise AdjudicationError(f"human-gold: verdict #{index + 1} не объект")
            where = f"human-gold#{index + 1}"
            defect_id = _resolve_defect_id(item.get("defect_id"), where=where, id_map=id_map)
            verdict = _canonical_verdict(item.get("verdict"), where=f"{where} ({defect_id})")
            comment = _normalize_comment(item.get("comment"))
            records.append(
                VerdictRecord(
                    defect_id=defect_id,
                    verdict=verdict,
                    comment=comment,
                    source="human-gold",
                )
            )
        problems = validate_verdicts(merge_verdicts(records), defects=defects)
        if problems:
            print("status: invalid")
            for problem in problems:
                print(f"- {problem}")
            _print_status(payload)
            return 2

    _print_status(payload)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Адаптация human-gold вердиктов по уголовным дефектам."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    def add_common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--expected", default=str(DEFAULT_EXPECTED), help="Путь к expected.json")
        p.add_argument("--export", default=None, help="JSON экспорт gold-site / список вердиктов")
        p.add_argument("--review-md", default=None, help="Markdown с разметкой вердиктов")

    p_import = sub.add_parser("import", help="Импортировать вердикты и записать human-gold")
    add_common(p_import)
    p_import.add_argument("--out", default=str(DEFAULT_OUT), help="Путь к human-gold.json")
    p_import.add_argument("--reviewer", default=None, help="ФИО/ID проверяющего")
    p_import.add_argument("--reviewed-at", default=None, help="ISO-8601 время проверки")
    p_import.add_argument(
        "--confirm",
        action="store_true",
        help="Явно подтвердить complete+claims_allowed",
    )
    p_import.add_argument("--dry-run", action="store_true", help="Только валидация без записи")
    p_import.set_defaults(func=_cmd_import)

    p_validate = sub.add_parser("validate", help="Проверить вердикты без записи")
    add_common(p_validate)
    p_validate.add_argument(
        "--input",
        default=None,
        help="human-gold.json или экспорт для проверки",
    )
    p_validate.set_defaults(func=_cmd_validate)

    p_write = sub.add_parser("write", help="Записать human-gold.json")
    add_common(p_write)
    p_write.add_argument("--out", default=str(DEFAULT_OUT), help="Путь к human-gold.json")
    p_write.add_argument("--reviewer", default=None, help="ФИО/ID проверяющего")
    p_write.add_argument("--reviewed-at", default=None, help="ISO-8601 время проверки")
    p_write.add_argument(
        "--confirm",
        action="store_true",
        help="Явно подтвердить complete+claims_allowed",
    )
    p_write.add_argument("--dry-run", action="store_true", help="Только валидация без записи")
    p_write.set_defaults(func=_cmd_write)

    p_status = sub.add_parser("status", help="Показать сводку по human-gold.json")
    p_status.add_argument("--input", required=True, help="Путь к human-gold.json")
    p_status.add_argument("--expected", default=None, help="Сверить с expected.json")
    p_status.set_defaults(func=_cmd_status)

    return parser


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except AdjudicationError as exc:
        print(f"ошибка: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
