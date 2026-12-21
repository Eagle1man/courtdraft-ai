"""Ночной планировщик/runner «Корреспондент» (контур Б, без сети).

Один проход: взять задания из exchange, пропустить те, чьи нормы уже
обрабатывались в пределах cooldown, обработать остальные штатным run-once,
записать отчёт. Сеть не вызывается: обработчик по умолчанию — стаб из cli.py.
"""

from __future__ import annotations

import json
import secrets
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import cli
import exchange
from cli import TaskHandler, stub_handler
from exchange import _write_atomic
from manifest import build_manifest, make_stats
from models import NORM_REF_RE, PROTOCOL_VERSION, KnowledgeBundle, TaskV2

COOLDOWNS_NAME = "cooldowns.json"
REPORTS_DIR = "reports"


def _utc_now() -> datetime:
    return datetime.now(UTC)


def norm_cooldown_key(ref: str) -> str:
    """Нормализованный ключ нормы для cooldown (без ФИО/дел)."""
    match = NORM_REF_RE.match(ref)
    if match is None:
        return " ".join(ref.lower().split())
    article = match.group("article")
    part = match.group("part")
    point = match.group("point")
    code = match.group("code")
    pieces = [f"ст.{article}"]
    if part:
        pieces.append(f"ч.{part}")
    if point:
        pieces.append(f"п.{point.lower()}")
    code_text = (code or "unknown").lower()
    return "|".join([*pieces, code_text])


def _task_refs(task: TaskV2) -> list[str]:
    return [norm.ref for norm in task.norms]


def cooldown_path(folder: Path) -> Path:
    return Path(folder) / COOLDOWNS_NAME


def _read_cooldowns(path: Path) -> tuple[dict[str, datetime], str | None]:
    """Прочитать cooldown-метки. Битый/неожиданный файл -> fail-open + recovered."""
    if not path.is_file():
        return {}, None
    try:
        raw = json.loads(path.read_bytes())
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}, "recovered"
    if not isinstance(raw, dict):
        return {}, "recovered"

    result: dict[str, datetime] = {}
    for key, value in raw.items():
        if not isinstance(key, str) or not isinstance(value, str):
            return {}, "recovered"
        try:
            moment = datetime.fromisoformat(value)
        except ValueError:
            return {}, "recovered"
        if moment.tzinfo is None or moment.utcoffset() is None:
            return {}, "recovered"
        result[key] = moment
    return result, None


def _write_cooldowns(path: Path, data: dict[str, datetime]) -> None:
    payload = {
        key: data[key].astimezone(UTC).isoformat()
        for key in sorted(data)
    }
    text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    _write_atomic(path, text.encode("utf-8"))


def _is_task_on_cooldown(
    task: TaskV2,
    cooldowns: dict[str, datetime],
    *,
    now: datetime,
    cooldown_hours: int,
) -> bool:
    if cooldown_hours <= 0:
        return False
    window = timedelta(hours=cooldown_hours)
    for norm in task.norms:
        key = norm_cooldown_key(norm.ref)
        stamp = cooldowns.get(key)
        if stamp is None:
            continue
        if now - stamp.astimezone(UTC) < window:
            return True
    return False


def _mark_task_cooldown(task: TaskV2, cooldowns: dict[str, datetime], *, now: datetime) -> None:
    stamp = now.astimezone(UTC)
    for norm in task.norms:
        cooldowns[norm_cooldown_key(norm.ref)] = stamp


def _manifest_totals(folder: Path) -> dict[str, int]:
    results_dir = Path(folder) / exchange.RESULTS_DIR
    manifests = 0
    bundles = 0
    if results_dir.is_dir():
        for path in results_dir.glob("*.json"):
            if path.name.endswith(exchange.SIGNATURE_SUFFIX):
                continue
            if path.name.endswith(".knowledge.json"):
                bundles += 1
            else:
                manifests += 1
    return {"manifests": manifests, "bundles": bundles}


def _report_name(moment: datetime) -> str:
    stamp = moment.astimezone(UTC).strftime("%Y%m%d-%H%M%S")
    return f"nightly-{stamp}.json"


def _write_report(report_dir: Path, name: str, payload: dict[str, Any]) -> Path:
    target = Path(report_dir) / name
    text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    # Атомарная запись отчёта: без временных хвостов.
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.tmp-{secrets.token_hex(4)}")
    try:
        temporary.write_text(text, encoding="utf-8", newline="\n")
        temporary.replace(target)
    finally:
        if temporary.exists():
            temporary.unlink()
    return target


@dataclass
class NightlyConfig:
    exchange: Path
    limit: int = 20
    cooldown_hours: int = 24
    handler: TaskHandler | None = None
    now: Callable[[], datetime] | None = None
    report_dir: Path | None = None
    retention_days: int | None = None
    retention_dry_run: bool = False


@dataclass
class NightlyReport:
    started_at: datetime
    finished_at: datetime
    processed: int
    skipped_cooldown: int
    failed: int
    expired: int
    results: list[dict[str, Any]] = field(default_factory=list)
    manifest_totals: dict[str, int] = field(default_factory=dict)
    cooldown_store: str = "ok"
    report_path: str | None = None
    retention: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "protocol": PROTOCOL_VERSION,
            "started_at": self.started_at.astimezone(UTC).isoformat(),
            "finished_at": self.finished_at.astimezone(UTC).isoformat(),
            "counts": {
                "processed": self.processed,
                "skipped_cooldown": self.skipped_cooldown,
                "failed": self.failed,
                "expired": self.expired,
            },
            "cooldown_store": self.cooldown_store,
            "manifest_totals": dict(self.manifest_totals),
            "report_path": self.report_path,
            "results": list(self.results),
        }
        if self.retention is not None:
            payload["retention"] = self.retention
        return payload

    def summary(self) -> dict[str, Any]:
        # Краткая сводка для CLI: те же поля, компактный JSON.
        return self.to_dict()


class NightlyRunner:
    """Один ночной проход по exchange-папке."""

    def __init__(self, config: NightlyConfig, *, key: bytes) -> None:
        self.config = config
        self.key = key

    def _now(self) -> datetime:
        if self.config.now is None:
            return _utc_now()
        moment = self.config.now()
        if moment.tzinfo is None or moment.utcoffset() is None:
            raise ValueError("now() должен возвращать datetime с часовым поясом")
        return moment.astimezone(UTC)

    def _run_retention(self, folder: Path, moment: datetime) -> dict[str, Any] | None:
        if self.config.retention_days is None:
            return None
        from retention import RetentionConfig, apply_retention

        try:
            report = apply_retention(
                RetentionConfig(
                    exchange=folder,
                    keep_days=self.config.retention_days,
                    dry_run=self.config.retention_dry_run,
                    now=moment,
                )
            )
        except Exception as error:
            return {
                "status": "error",
                "keep_days": self.config.retention_days,
                "dry_run": self.config.retention_dry_run,
                "error": f"{type(error).__name__}: {error}"[:1000],
            }

        status = "error" if report.errors else "ok"
        block: dict[str, Any] = {
            "status": status,
            "keep_days": report.keep_days,
            "dry_run": report.dry_run,
            "counts": dict(report.to_dict()["counts"]),
            "items": list(report.to_dict()["items"]),
        }
        if report.errors:
            block["errors"] = [
                {"task_id": item.get("task_id", ""), "error": str(item.get("error", ""))[:1000]}
                for item in report.errors
            ]
        return block

    def run_once(self) -> NightlyReport:
        started_at = self._now()
        folder = Path(self.config.exchange)
        report_dir = (
            Path(self.config.report_dir)
            if self.config.report_dir is not None
            else folder / REPORTS_DIR
        )
        handler = self.config.handler or stub_handler

        cooldowns, cooldown_issue = _read_cooldowns(cooldown_path(folder))
        cooldown_store = "recovered" if cooldown_issue == "recovered" else "ok"

        claimed, expired = cli.collect_claimable(
            folder,
            self.key,
            limit=self.config.limit,
            now=started_at,
        )

        results: list[dict[str, Any]] = []
        processed = 0
        failed = 0

        for task_id in expired:
            # Просроченные уже помечены collect_claimable(); фиксируем в отчёте.
            refs: list[str] = []
            task_path = folder / exchange.TASKS_DIR / f"{task_id}.json"
            if task_path.is_file():
                task = exchange.read_task(task_path, self.key)
                refs = _task_refs(task)
            results.append(
                {"task_id": task_id, "refs": refs, "state": "expired", "reason": "expired"}
            )

        for task in claimed:
            refs = _task_refs(task)
            if _is_task_on_cooldown(
                task,
                cooldowns,
                now=started_at,
                cooldown_hours=self.config.cooldown_hours,
            ):
                results.append(
                    {
                        "task_id": task.task_id,
                        "refs": refs,
                        "state": "skipped",
                        "reason": "cooldown",
                    }
                )
                continue

            outcome = _process_claimed_with_bundle(
                folder,
                self.key,
                [task],
                handler,
                now=started_at,
            )
            processed += 1
            if task.task_id in set(outcome["done"]):
                _mark_task_cooldown(task, cooldowns, now=started_at)
                results.append(
                    {"task_id": task.task_id, "refs": refs, "state": "done", "reason": "processed"}
                )
            elif task.task_id in set(outcome["already_done"]):
                results.append(
                    {
                        "task_id": task.task_id,
                        "refs": refs,
                        "state": "already_done",
                        "reason": "already_done",
                    }
                )
            elif task.task_id in set(outcome["failed"]):
                failed += 1
                results.append(
                    {"task_id": task.task_id, "refs": refs, "state": "failed", "reason": "failed"}
                )
            else:
                failed += 1
                results.append(
                    {"task_id": task.task_id, "refs": refs, "state": "failed", "reason": "unknown"}
                )

        # При recovered перезаписываем нормализованное хранилище, чтобы не залипать на битом файле.
        if any(item["state"] == "done" for item in results) or cooldown_issue == "recovered":
            _write_cooldowns(cooldown_path(folder), cooldowns)

        retention_block = self._run_retention(folder, started_at)

        finished_at = self._now()
        report = NightlyReport(
            started_at=started_at,
            finished_at=finished_at,
            processed=processed,
            skipped_cooldown=sum(1 for item in results if item["state"] == "skipped"),
            failed=failed,
            expired=len(expired),
            results=results,
            manifest_totals=_manifest_totals(folder),
            cooldown_store=cooldown_store,
            retention=retention_block,
        )

        report_path = _write_report(report_dir, _report_name(started_at), report.to_dict())
        report.report_path = str(report_path)
        # Перезаписываем тем же именем, но с report_path внутри — атомарно.
        _write_report(report_dir, report_path.name, report.to_dict())
        return report




def _result_bundle(handler: TaskHandler, task_id: str, result: Any) -> KnowledgeBundle | None:
    bundle = getattr(result, "knowledge_bundle", None)
    if isinstance(bundle, KnowledgeBundle):
        return bundle
    getter = getattr(handler, "get_last_bundle", None)
    if callable(getter):
        try:
            candidate = getter()
        except Exception:
            candidate = None
        if isinstance(candidate, KnowledgeBundle):
            return candidate
    state = getattr(handler, "last_report", None)
    if isinstance(state, dict):
        candidate = state.get("last_bundle")
        if isinstance(candidate, KnowledgeBundle):
            return candidate
    return None


def _process_claimed_with_bundle(
    folder: Path,
    key: bytes,
    claimed: list[TaskV2],
    handler: TaskHandler,
    *,
    now: datetime,
) -> dict[str, list[str]]:
    """Like cli.process_claimed, but publishes KnowledgeBundle when handler provides it."""
    from models import Receipt, ResultItem

    done: list[str] = []
    failed: list[str] = []
    already_done: list[str] = []

    for task in claimed:
        exchange.write_receipt(
            folder,
            Receipt(task_id=task.task_id, state="running", ts=now),
        )
        try:
            result = handler(task)
            if not isinstance(result, ResultItem):
                raise TypeError("handler must return ResultItem")
            if result.task_id != task.task_id:
                raise ValueError(
                    f"handler returned result for {result.task_id}, expected {task.task_id}"
                )
            stats = make_stats(
                fetched=len(result.norms) + len(result.practice),
                new=len(result.practice),
                duplicates=0,
                rejected=len(result.misses),
            )
            bundle = _result_bundle(handler, task.task_id, result)
            manifest_name = f"{task.task_id}.result.json"
            bundle_name = f"{task.task_id}.knowledge.json"
            manifest = build_manifest(
                package_id=task.package_id or f"pkg_task_{task.task_id}",
                generated_at=now,
                results=[result],
                stats=stats,
                content_ref=bundle_name if bundle is not None else None,
            )
            receipt = exchange.read_receipt(folder, task.task_id)
            if receipt is not None and receipt.state == "done":
                already_done.append(task.task_id)
                continue
            if receipt is not None and receipt.state in {"failed", "expired"}:
                raise RuntimeError(f"task {task.task_id} is in terminal state {receipt.state}")
            if bundle is not None:
                exchange.write_bundle(folder, bundle, key, name=bundle_name)
            exchange.write_manifest(folder, manifest, key, name=manifest_name)
            exchange.write_receipt(folder, Receipt(task_id=task.task_id, state="done", ts=now))
            done.append(task.task_id)
        except Exception as error:
            text = f"{type(error).__name__}: {error}"[:1000]
            exchange.write_receipt(
                folder,
                Receipt(task_id=task.task_id, state="failed", ts=now, error=text),
            )
            failed.append(task.task_id)

    return {"done": done, "failed": failed, "already_done": already_done}

def run_nightly(config: NightlyConfig, *, key: bytes) -> NightlyReport:
    """Обёртка: один ночной прогон."""
    return NightlyRunner(config, key=key).run_once()


def practice_nightly_config(
    exchange_dir: str | Path,
    *,
    handler: TaskHandler | None = None,
    limit: int = 20,
    cooldown_hours: int = 24,
    report_dir: str | Path | None = None,
    now: Callable[[], datetime] | None = None,
) -> NightlyConfig:
    """Config for nightly practice run. Defaults to disabled adapters (no network)."""
    selected = handler
    if selected is None:
        from practice_handler import build_practice_handler

        selected = build_practice_handler()
    return NightlyConfig(
        exchange=Path(exchange_dir),
        limit=limit,
        cooldown_hours=cooldown_hours,
        handler=selected,
        now=now,
        report_dir=Path(report_dir) if report_dir is not None else None,
    )
