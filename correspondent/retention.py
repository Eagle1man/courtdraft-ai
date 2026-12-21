"""Ротация exchange-каталога: удаление старых терминальных записей.

Удаляет только терминальные задачи (done/failed/expired) старше порога.
Незавершённые и свежие записи не трогает. Отчёт не содержит ПДн/текстов.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import exchange
from exchange import RECEIPTS_DIR, RESULTS_DIR, TASKS_DIR
from models import TASK_ID_RE, Receipt

TERMINAL_STATES = frozenset({"done", "failed", "expired"})
ACTIVE_STATES = frozenset({"accepted", "running"})
KNOWN_TOP_LEVEL = frozenset({TASKS_DIR, RESULTS_DIR, RECEIPTS_DIR, "reports"})
COOLDOWNS_NAME = "cooldowns.json"


class RetentionError(RuntimeError):
    """Ошибка ротации exchange."""


@dataclass(slots=True)
class RetentionConfig:
    exchange: Path
    keep_days: int = 30
    keep_terminal: int | None = None
    dry_run: bool = False
    now: datetime | None = None
    include_reports: bool = False


@dataclass(slots=True)
class PlannedItem:
    task_id: str
    state: str
    reason: str
    reference_time: datetime
    age_days: int
    files: list[Path] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)


@dataclass(slots=True)
class RetentionPlan:
    exchange: Path
    keep_days: int
    now: datetime
    dry_run: bool
    include_reports: bool
    candidates: list[PlannedItem] = field(default_factory=list)
    skipped: list[dict[str, Any]] = field(default_factory=list)
    report_files: list[Path] = field(default_factory=list)

    @property
    def delete_count(self) -> int:
        return len(self.candidates)


@dataclass(slots=True)
class RetentionReport:
    exchange: str
    keep_days: int
    dry_run: bool
    now: str
    deleted_tasks: int = 0
    deleted_results: int = 0
    deleted_receipts: int = 0
    deleted_bundles: int = 0
    deleted_reports: int = 0
    deleted_bytes: int = 0
    skipped: list[dict[str, Any]] = field(default_factory=list)
    items: list[dict[str, Any]] = field(default_factory=list)
    errors: list[dict[str, str]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "exchange": self.exchange,
            "keep_days": self.keep_days,
            "dry_run": self.dry_run,
            "now": self.now,
            "counts": {
                "tasks": self.deleted_tasks,
                "results": self.deleted_results,
                "receipts": self.deleted_receipts,
                "bundles": self.deleted_bundles,
                "reports": self.deleted_reports,
                "bytes": self.deleted_bytes,
                "deleted_items": len(self.items),
                "skipped": len(self.skipped),
                "errors": len(self.errors),
            },
            "items": list(self.items),
            "skipped": list(self.skipped),
            "errors": list(self.errors),
        }


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _normalize_now(value: datetime | None) -> datetime:
    moment = value or _utc_now()
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise RetentionError("now must be timezone-aware")
    return moment.astimezone(UTC)


def _file_mtime_utc(path: Path) -> datetime:
    return datetime.fromtimestamp(path.stat().st_mtime, tz=UTC)


def _reference_time(receipt: Receipt, receipt_path: Path) -> datetime:
    # Время квитанции — основной источник; mtime файла как запасной.
    ts = receipt.ts
    if ts.tzinfo is None or ts.utcoffset() is None:
        return _file_mtime_utc(receipt_path)
    return ts.astimezone(UTC)


def _age_days(reference: datetime, now: datetime) -> int:
    delta = now - reference
    if delta.total_seconds() < 0:
        return 0
    return int(delta.total_seconds() // 86400)


def _is_older_than_keep(reference: datetime, now: datetime, keep_days: int) -> bool:
    # Граница "ровно keep_days" не удаляется: удаляем только строго старше.
    return (now - reference) > timedelta(days=keep_days)


def _validate_exchange(folder: Path) -> Path:
    path = Path(folder)
    if not path.exists():
        raise RetentionError(f"exchange directory does not exist: {path}")
    if not path.is_dir():
        raise RetentionError(f"exchange path is not a directory: {path}")
    return path


def _safe_task_id(task_id: str) -> str:
    if TASK_ID_RE.match(task_id) is None:
        raise RetentionError(f"invalid task_id in receipt filename/content: {task_id!r}")
    return task_id


def _task_files(folder: Path, task_id: str) -> list[Path]:
    base = folder / TASKS_DIR / f"{task_id}.json"
    return [base, base.with_name(base.name + exchange.SIGNATURE_SUFFIX)]


def _receipt_files(folder: Path, task_id: str) -> list[Path]:
    return [exchange.receipt_path(folder, task_id)]


def _result_files_for_task(folder: Path, task_id: str) -> list[Path]:
    results_dir = folder / RESULTS_DIR
    if not results_dir.is_dir():
        return []
    # Только известные имена по task_id внутри results/. Никаких путей вне каталога.
    names = [
        f"{task_id}.result.json",
        f"{task_id}.result.json{exchange.SIGNATURE_SUFFIX}",
        f"{task_id}.knowledge.json",
        f"{task_id}.knowledge.json{exchange.SIGNATURE_SUFFIX}",
    ]
    found: list[Path] = []
    seen: set[str] = set()
    for name in names:
        path = results_dir / name
        if path.name in seen:
            continue
        seen.add(path.name)
        if path.exists():
            found.append(path)
    # Детерминированные имена, начинающиеся с task_id.<...>.json(.sig)
    prefix = f"{task_id}."
    for path in sorted(results_dir.iterdir()):
        if not path.is_file():
            continue
        name = path.name
        if name in seen:
            continue
        if not name.startswith(prefix):
            continue
        if not (name.endswith(".json") or name.endswith(exchange.SIGNATURE_SUFFIX)):
            continue
        try:
            path.resolve().relative_to(results_dir.resolve())
        except ValueError:
            continue
        found.append(path)
        seen.add(name)
    return found


def _collect_related_files(folder: Path, task_id: str) -> tuple[list[Path], list[str]]:
    existing: list[Path] = []
    missing: list[str] = []
    for path in [
        *_task_files(folder, task_id),
        *_receipt_files(folder, task_id),
        *_result_files_for_task(folder, task_id),
    ]:
        if path.exists():
            existing.append(path)
        else:
            missing.append(str(path.relative_to(folder)).replace("\\", "/"))
    uniq: list[Path] = []
    seen: set[Path] = set()
    for path in existing:
        if path in seen:
            continue
        seen.add(path)
        uniq.append(path)
    return uniq, missing


def _is_known_top_level_entry(path: Path) -> bool:
    name = path.name
    if name == COOLDOWNS_NAME:
        return True
    return name in KNOWN_TOP_LEVEL


def plan_retention(config: RetentionConfig) -> RetentionPlan:
    folder = _validate_exchange(Path(config.exchange))
    now = _normalize_now(config.now)
    keep_days = int(config.keep_days)
    if keep_days < 0:
        raise RetentionError("keep_days must be >= 0")

    plan = RetentionPlan(
        exchange=folder,
        keep_days=keep_days,
        now=now,
        dry_run=bool(config.dry_run),
        include_reports=bool(config.include_reports),
    )

    # Неизвестные верхнеуровневые записи не удаляем.
    for entry in sorted(folder.iterdir()):
        if _is_known_top_level_entry(entry):
            continue
        plan.skipped.append(
            {"kind": "unknown_top_level", "name": entry.name, "reason": "outside_known_scope"}
        )

    receipts = exchange.load_receipts(folder)
    for task_id in sorted(receipts):
        _safe_task_id(task_id)
        receipt = receipts[task_id]
        state = receipt.state
        receipt_file = exchange.receipt_path(folder, task_id)
        ref_time = _reference_time(receipt, receipt_file)
        age = _age_days(ref_time, now)

        if state in ACTIVE_STATES:
            plan.skipped.append({"task_id": task_id, "state": state, "reason": "active"})
            continue
        if state not in TERMINAL_STATES:
            plan.skipped.append({"task_id": task_id, "state": state, "reason": "unknown_state"})
            continue
        if not _is_older_than_keep(ref_time, now, keep_days):
            plan.skipped.append(
                {"task_id": task_id, "state": state, "reason": "fresh", "age_days": age}
            )
            continue

        files, missing = _collect_related_files(folder, task_id)
        plan.candidates.append(
            PlannedItem(
                task_id=task_id,
                state=state,
                reason="terminal_expired_by_age",
                reference_time=ref_time,
                age_days=age,
                files=files,
                missing=missing,
            )
        )

    if config.keep_terminal is not None:
        keep_n = int(config.keep_terminal)
        if keep_n < 0:
            raise RetentionError("keep_terminal must be >= 0")
        # Оставляем N самых свежих терминальных кандидатов.
        ordered = sorted(
            plan.candidates,
            key=lambda item: (item.reference_time, item.task_id),
            reverse=True,
        )
        keep_set = {item.task_id for item in ordered[:keep_n]}
        kept: list[PlannedItem] = []
        new_candidates: list[PlannedItem] = []
        for item in plan.candidates:
            if item.task_id in keep_set:
                kept.append(item)
            else:
                new_candidates.append(item)
        for item in kept:
            plan.skipped.append(
                {
                    "task_id": item.task_id,
                    "state": item.state,
                    "reason": "keep_terminal",
                    "age_days": item.age_days,
                }
            )
        plan.candidates = new_candidates

    if config.include_reports:
        reports_dir = folder / "reports"
        if reports_dir.is_dir():
            for path in sorted(reports_dir.iterdir()):
                if not path.is_file():
                    plan.skipped.append(
                        {"kind": "report", "name": path.name, "reason": "not_a_file"}
                    )
                    continue
                try:
                    path.resolve().relative_to(reports_dir.resolve())
                except ValueError:
                    plan.skipped.append(
                        {"kind": "report", "name": path.name, "reason": "outside_reports"}
                    )
                    continue
                mtime = _file_mtime_utc(path)
                if not _is_older_than_keep(mtime, now, keep_days):
                    plan.skipped.append(
                        {
                            "kind": "report",
                            "name": path.name,
                            "reason": "fresh",
                            "age_days": _age_days(mtime, now),
                        }
                    )
                    continue
                plan.report_files.append(path)

    return plan


def _classify_result(path: Path) -> str:
    name = path.name
    if name.endswith(".knowledge.json") or name.endswith(".knowledge.json.sig"):
        return "bundle"
    return "result"


def _delete_file(path: Path) -> int:
    size = path.stat().st_size if path.exists() else 0
    path.unlink()
    return size


def _apply_item(plan: RetentionPlan, item: PlannedItem, report: RetentionReport) -> None:
    # Проверка перед удалением: все пути внутри exchange и в известных каталогах.
    folder = plan.exchange.resolve()
    resolved_files: list[tuple[Path, Path]] = []
    for path in item.files:
        resolved = path.resolve()
        rel = resolved.relative_to(folder)
        parts = rel.parts
        if not parts or parts[0] not in {TASKS_DIR, RECEIPTS_DIR, RESULTS_DIR}:
            raise RetentionError(f"refusing to delete outside known subdir: {rel.as_posix()}")
        resolved_files.append((path, resolved))

    # Порядок удаления: results -> task -> receipt. Ошибка прерывает item.
    def sort_key(pair: tuple[Path, Path]) -> tuple[int, str]:
        original = pair[0]
        rel = original.resolve().relative_to(folder)
        top = rel.parts[0]
        if top == RESULTS_DIR:
            rank = 0
        elif top == TASKS_DIR:
            rank = 1
        else:
            rank = 2
        return (rank, original.name)

    ordered = sorted(resolved_files, key=sort_key)

    # Preflight: убеждаемся, что все выбранные существующие файлы доступны.
    preflight: list[tuple[Path, Path, int]] = []
    for original, resolved in ordered:
        if not original.exists():
            # Отсутствующий файл не блокирует удаление оставшейся связки.
            continue
        if not original.is_file():
            raise RetentionError(f"refusing to delete non-file: {original.name}")
        size = original.stat().st_size
        preflight.append((original, resolved, size))

    deleted: list[dict[str, Any]] = []
    deleted_bytes = 0
    for original, _resolved, size in preflight:
        if not original.exists():
            continue
        _delete_file(original)
        deleted_bytes += size
        rel = original.resolve().relative_to(folder)
        top = rel.parts[0]
        kind = (
            "receipt"
            if top == RECEIPTS_DIR
            else "task"
            if top == TASKS_DIR
            else _classify_result(original)
        )
        deleted.append({"path": rel.as_posix(), "kind": kind, "bytes": size})
        if kind == "receipt":
            report.deleted_receipts += 1
        elif kind == "task":
            report.deleted_tasks += 1
        elif kind == "bundle":
            report.deleted_bundles += 1
        else:
            report.deleted_results += 1

    report.deleted_bytes += deleted_bytes
    report.items.append(
        {
            "task_id": item.task_id,
            "state": item.state,
            "age_days": item.age_days,
            "deleted_files": deleted,
        }
    )


def apply_retention(config: RetentionConfig) -> RetentionReport:
    plan = plan_retention(config)
    report = RetentionReport(
        exchange=str(plan.exchange),
        keep_days=plan.keep_days,
        dry_run=plan.dry_run,
        now=plan.now.isoformat(),
        skipped=list(plan.skipped),
    )

    for item in plan.candidates:
        if plan.dry_run:
            report.items.append(
                {
                    "task_id": item.task_id,
                    "state": item.state,
                    "age_days": item.age_days,
                    "would_delete": [
                        p.resolve().relative_to(plan.exchange.resolve()).as_posix()
                        for p in item.files
                    ],
                }
            )
            continue
        try:
            _apply_item(plan, item, report)
        except Exception as error:  # noqa: BLE001 - фиксируем ошибку item и останавливаемся
            report.errors.append(
                {"task_id": item.task_id, "error": f"{type(error).__name__}: {error}"}
            )
            break

    if plan.dry_run:
        for path in plan.report_files:
            report.items.append(
                {
                    "kind": "report",
                    "name": path.name,
                    "would_delete": path.resolve().relative_to(plan.exchange.resolve()).as_posix(),
                }
            )
        return report

    if report.errors:
        # При ошибке не удаляем reports/ и не продолжаем.
        return report

    for path in plan.report_files:
        folder = plan.exchange.resolve()
        resolved = path.resolve()
        try:
            rel = resolved.relative_to(folder / "reports")
        except ValueError:
            report.errors.append(
                {
                    "task_id": "",
                    "error": f"RetentionError: refusing to delete outside reports: {path.name}",
                }
            )
            break
        if not resolved.exists() or not resolved.is_file():
            continue
        try:
            size = _delete_file(resolved)
        except Exception as error:  # noqa: BLE001
            report.errors.append({"task_id": "", "error": f"{type(error).__name__}: {error}"})
            break
        report.deleted_reports += 1
        report.deleted_bytes += size
        report.items.append({"kind": "report", "name": rel.name, "deleted_bytes": size})

    return report
