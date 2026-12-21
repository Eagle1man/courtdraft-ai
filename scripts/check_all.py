"""Чанкованный раннер Definition of Done для машины с 8 ГБ RAM.

Запускает проверки по шагам (каждый — отдельный процесс с таймаутом),
складывает логи в artifacts/checks/<timestamp>/ и пишет summary.json.
Полный прогон pytest одним процессом на этой машине может дать MemoryError,
поэтому pytest разбивается на чанки по одному тест-файлу.

Запуск:
    python scripts/check_all.py --list
    python scripts/check_all.py
    python scripts/check_all.py --only backend-ruff,backend-mypy
    python scripts/check_all.py --skip docker-compose-config
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_TIMEOUT = 300
DEFAULT_PYTEST_TIMEOUT = 300
DEFAULT_MAXFAIL = 5
SUMMARY_SCHEMA = 1


@dataclass(frozen=True)
class Step:
    """Один проверочный шаг."""

    id: str
    group: str
    cmd: list[str]
    cwd: Path
    timeout_s: int
    kind: str = "command"  # command | pytest-chunk


@dataclass
class StepResult:
    """Результат выполнения шага."""

    id: str
    group: str
    status: str  # passed | failed | timeout | skipped
    exit_code: int | None
    duration_s: float
    log_file: str
    cmd: list[str]
    cwd: str
    reason: str = ""
    kind: str = "command"


def _now_stamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%d-%H%M%S")


def _sanitize_name(step_id: str) -> str:
    safe: list[str] = []
    for ch in step_id:
        if ch.isalnum() or ch in {"-", "_", "."}:
            safe.append(ch)
        else:
            safe.append("_")
    return "".join(safe).strip("_") or "step"


def _python_cmd(*args: str) -> list[str]:
    return [sys.executable, "-m", *args]


def _discover_backend_pytest_files(backend_dir: Path) -> list[Path]:
    tests_dir = backend_dir / "tests"
    if not tests_dir.is_dir():
        return []
    return sorted(p for p in tests_dir.glob("test_*.py") if p.is_file())


def _discover_correspondent_pytest_files(correspondent_dir: Path) -> list[Path]:
    tests_dir = correspondent_dir / "tests"
    if not tests_dir.is_dir():
        return []
    return sorted(p for p in tests_dir.glob("test_*.py") if p.is_file())


def _discover_frontend_js_files(frontend_dir: Path) -> list[Path]:
    if not frontend_dir.is_dir():
        return []
    return sorted(p for p in frontend_dir.glob("*.js") if p.is_file())


def _compose_files(root: Path) -> list[Path]:
    names = [
        "docker-compose.yml",
        "docker-compose.yaml",
        "compose.yml",
        "compose.yaml",
    ]
    return [root / name for name in names if (root / name).is_file()]


def build_steps(
    root: Path,
    *,
    pytest_timeout_s: int = DEFAULT_PYTEST_TIMEOUT,
    step_timeout_s: int = DEFAULT_TIMEOUT,
    maxfail: int = DEFAULT_MAXFAIL,
) -> list[Step]:
    """Строит полный план проверки.

    Порядок: быстрые линтеры/типы сначала, потом pytest чанками, потом node/docker.
    """
    backend = root / "backend"
    correspondent = root / "correspondent"
    frontend = root / "frontend"
    steps: list[Step] = []

    steps.append(
        Step(
            id="backend-ruff",
            group="backend-ruff",
            cmd=_python_cmd("ruff", "check", "app", "tests", "scripts"),
            cwd=backend,
            timeout_s=step_timeout_s,
        )
    )
    steps.append(
        Step(
            id="backend-mypy",
            group="backend-mypy",
            cmd=_python_cmd("mypy", "app", "--strict"),
            cwd=backend,
            timeout_s=step_timeout_s,
        )
    )

    for test_file in _discover_backend_pytest_files(backend):
        rel = test_file.relative_to(backend).as_posix()
        steps.append(
            Step(
                id=f"backend-pytest:{test_file.stem}",
                group="backend-pytest",
                cmd=_python_cmd(
                    "pytest",
                    rel,
                    "-q",
                    "--strict-markers",
                    f"--maxfail={maxfail}",
                    "--tb=no",
                ),
                cwd=backend,
                timeout_s=pytest_timeout_s,
                kind="pytest-chunk",
            )
        )

    steps.append(
        Step(
            id="correspondent-ruff",
            group="correspondent-ruff",
            cmd=_python_cmd("ruff", "check", "."),
            cwd=correspondent,
            timeout_s=step_timeout_s,
        )
    )
    steps.append(
        Step(
            id="correspondent-mypy",
            group="correspondent-mypy",
            cmd=_python_cmd("mypy", "."),
            cwd=correspondent,
            timeout_s=step_timeout_s,
        )
    )

    for test_file in _discover_correspondent_pytest_files(correspondent):
        rel = test_file.relative_to(correspondent).as_posix()
        steps.append(
            Step(
                id=f"correspondent-pytest:{test_file.stem}",
                group="correspondent-pytest",
                cmd=_python_cmd("pytest", rel, "-q", f"--maxfail={maxfail}", "--tb=no"),
                cwd=correspondent,
                timeout_s=pytest_timeout_s,
                kind="pytest-chunk",
            )
        )

    for js_file in _discover_frontend_js_files(frontend):
        steps.append(
            Step(
                id=f"frontend-node-check:{js_file.name}",
                group="frontend-node-check",
                cmd=["node", "--check", str(js_file)],
                cwd=root,
                timeout_s=step_timeout_s,
            )
        )

    compose_files = _compose_files(root)
    if compose_files:
        steps.append(
            Step(
                id="docker-compose-config",
                group="docker-compose-config",
                cmd=["docker", "compose", "config", "-q"],
                cwd=root,
                timeout_s=step_timeout_s,
            )
        )

    return steps


def _normalize_selector(value: str) -> list[str]:
    parts = [part.strip() for part in value.split(",")]
    return [part for part in parts if part]


def _matches_selector(step: Step, selectors: set[str]) -> bool:
    if step.id in selectors or step.group in selectors:
        return True
    # Позволяет выбрать `backend-pytest` и матчить `backend-pytest:test_x`.
    return any(step.id.startswith(selector + ":") for selector in selectors)


def select_steps(
    steps: Sequence[Step],
    *,
    only: Sequence[str] = (),
    skip: Sequence[str] = (),
) -> list[Step]:
    """Фильтрует шаги по --only/--skip.

    Селектор матчится по точному id, по группе или по префиксу `<selector>:`.
    """
    selected = list(steps)
    if only:
        only_set = set(only)
        selected = [step for step in selected if _matches_selector(step, only_set)]
    if skip:
        skip_set = set(skip)
        selected = [step for step in selected if not _matches_selector(step, skip_set)]
    return selected


def _is_tool_missing(cmd: list[str]) -> str | None:
    if not cmd:
        return "empty command"
    exe = cmd[0]
    if exe == sys.executable:
        return None
    if Path(exe).is_absolute():
        if not Path(exe).exists():
            return f"executable not found: {exe}"
        return None
    if shutil.which(exe) is None:
        return f"executable not found: {exe}"
    return None


def _tail(text: str, limit: int = 4000) -> str:
    if len(text) <= limit:
        return text
    return text[-limit:]


def _docker_compose_available() -> tuple[bool, str]:
    """Проверить, что установлен именно `docker compose` (v2), а не старый CLI.

    Docker Toolbox (v1) не знает подкоманды `compose`: запуск `docker compose
    config -q` даёт код 125. Без плагина шаг честно пропускается, а не
    считается проваленной проверкой конфигурации.
    """
    try:
        completed = subprocess.run(
            ["docker", "compose", "version"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"docker compose недоступен: {exc}"
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip().splitlines()
        reason = detail[0][:200] if detail else f"exit {completed.returncode}"
        return False, f"docker compose v2 недоступен: {reason}"
    return True, ""


def run_step(step: Step, logs_dir: Path) -> StepResult:
    """Запускает один шаг, пишет лог и возвращает результат."""
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_path = logs_dir / f"{_sanitize_name(step.id)}.log"
    started = time.monotonic()

    missing = _is_tool_missing(step.cmd)
    if missing is None and step.cmd[:2] == ["docker", "compose"]:
        available, reason = _docker_compose_available()
        if not available:
            missing = reason
    if missing is not None:
        duration = time.monotonic() - started
        log_path.write_text(
            f"SKIPPED: {missing}\ncommand: {' '.join(step.cmd)}\n",
            encoding="utf-8",
            newline="\n",
        )
        return StepResult(
            id=step.id,
            group=step.group,
            status="skipped",
            exit_code=None,
            duration_s=round(duration, 3),
            log_file=log_path.name,
            cmd=list(step.cmd),
            cwd=str(step.cwd),
            reason=missing,
            kind=step.kind,
        )

    header = [
        f"step: {step.id}",
        f"group: {step.group}",
        f"cwd: {step.cwd}",
        f"timeout_s: {step.timeout_s}",
        f"command: {' '.join(step.cmd)}",
        "",
    ]
    output_parts: list[str] = ["\n".join(header)]

    try:
        completed = subprocess.run(  # noqa: S603 - команды собираются из плана, не из ввода

            step.cmd,
            cwd=step.cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=step.timeout_s,
            check=False,
        )
        duration = time.monotonic() - started
        if completed.stdout:
            output_parts.append("=== STDOUT ===\n" + completed.stdout)
        if completed.stderr:
            output_parts.append("=== STDERR ===\n" + completed.stderr)
        output_parts.append(f"=== EXIT CODE: {completed.returncode} ===\n")
        log_path.write_text("\n".join(output_parts), encoding="utf-8", newline="\n")
        status = "passed" if completed.returncode == 0 else "failed"
        return StepResult(
            id=step.id,
            group=step.group,
            status=status,
            exit_code=completed.returncode,
            duration_s=round(duration, 3),
            log_file=log_path.name,
            cmd=list(step.cmd),
            cwd=str(step.cwd),
            reason="" if status == "passed" else f"exit code {completed.returncode}",
            kind=step.kind,
        )
    except subprocess.TimeoutExpired as exc:
        duration = time.monotonic() - started
        stdout = exc.stdout or ""
        stderr = exc.stderr or ""
        if isinstance(stdout, bytes):
            stdout = stdout.decode("utf-8", errors="replace")
        if isinstance(stderr, bytes):
            stderr = stderr.decode("utf-8", errors="replace")
        if stdout:
            output_parts.append("=== STDOUT (partial) ===\n" + _tail(stdout))
        if stderr:
            output_parts.append("=== STDERR (partial) ===\n" + _tail(stderr))
        output_parts.append(f"=== TIMEOUT AFTER {step.timeout_s}s ===\n")
        log_path.write_text("\n".join(output_parts), encoding="utf-8", newline="\n")
        return StepResult(
            id=step.id,
            group=step.group,
            status="timeout",
            exit_code=None,
            duration_s=round(duration, 3),
            log_file=log_path.name,
            cmd=list(step.cmd),
            cwd=str(step.cwd),
            reason=f"timeout after {step.timeout_s}s",
            kind=step.kind,
        )
    except OSError as exc:
        duration = time.monotonic() - started
        output_parts.append(f"=== OS ERROR ===\n{exc}\n")
        log_path.write_text("\n".join(output_parts), encoding="utf-8", newline="\n")
        return StepResult(
            id=step.id,
            group=step.group,
            status="failed",
            exit_code=None,
            duration_s=round(duration, 3),
            log_file=log_path.name,
            cmd=list(step.cmd),
            cwd=str(step.cwd),
            reason=f"os error: {exc}",
            kind=step.kind,
        )


def build_summary(
    *,
    root: Path,
    logs_dir: Path,
    results: Sequence[StepResult],
    started_at: str,
    finished_at: str,
    selected_only: Sequence[str],
    selected_skip: Sequence[str],
) -> dict[str, object]:
    """Формирует summary.json (без содержимого исходников)."""
    counts = {"passed": 0, "failed": 0, "timeout": 0, "skipped": 0}
    for result in results:
        counts[result.status] = counts.get(result.status, 0) + 1
    overall = "passed" if counts["failed"] == 0 and counts["timeout"] == 0 else "failed"
    return {
        "schema_version": SUMMARY_SCHEMA,
        "overall": overall,
        "started_at": started_at,
        "finished_at": finished_at,
        "root": str(root),
        "logs_dir": str(logs_dir),
        "selection": {
            "only": list(selected_only),
            "skip": list(selected_skip),
        },
        "counts": counts,
        "steps": [asdict(result) for result in results],
    }


def _print_summary(results: Sequence[StepResult], *, logs_dir: Path) -> None:
    counts = {"passed": 0, "failed": 0, "timeout": 0, "skipped": 0}
    for result in results:
        counts[result.status] = counts.get(result.status, 0) + 1

    print()
    print("=== CHECK SUMMARY ===")
    for result in results:
        mark = {
            "passed": "PASS",
            "failed": "FAIL",
            "timeout": "TIME",
            "skipped": "SKIP",
        }.get(result.status, "????")
        reason = f"  ({result.reason})" if result.reason else ""
        print(f"[{mark}] {result.id}  {result.duration_s:.1f}s{reason}")
    print("---------------------")
    print(
        f"passed={counts['passed']} failed={counts['failed']} "
        f"timeout={counts['timeout']} skipped={counts['skipped']}"
    )
    print(f"logs: {logs_dir}")


def _validate_selection(selectors: Sequence[str], steps: Sequence[Step]) -> list[str]:
    unknown: list[str] = []
    for selector in selectors:
        if any(_matches_selector(step, {selector}) for step in steps):
            continue
        unknown.append(selector)
    return unknown


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Чанкованный раннер Definition of Done.")
    parser.add_argument("--list", action="store_true", help="Показать план шагов и выйти.")
    parser.add_argument(
        "--only",
        default="",
        help="Список шагов/групп через запятую (например backend-ruff,backend-pytest).",
    )
    parser.add_argument(
        "--skip",
        default="",
        help="Список шагов/групп через запятую для пропуска.",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=DEFAULT_TIMEOUT,
        help=f"Таймаут обычного шага в секундах (по умолчанию {DEFAULT_TIMEOUT}).",
    )
    parser.add_argument(
        "--pytest-timeout",
        type=int,
        default=DEFAULT_PYTEST_TIMEOUT,
        help=f"Таймаут pytest-чанка в секундах (по умолчанию {DEFAULT_PYTEST_TIMEOUT}).",
    )
    parser.add_argument(
        "--maxfail",
        type=int,
        default=DEFAULT_MAXFAIL,
        help=f"maxfail для pytest-чанка (по умолчанию {DEFAULT_MAXFAIL}).",
    )
    parser.add_argument(
        "--jobs",
        type=int,
        default=1,
        help="Число параллельных шагов (по умолчанию 1; значения >1 не поддерживаются).",
    )
    parser.add_argument(
        "--logs-dir",
        default="",
        help="Каталог для логов/summary (по умолчанию artifacts/checks/<timestamp>).",
    )
    parser.add_argument(
        "--root",
        default=str(ROOT),
        help="Корень репозитория (по умолчанию каталог над scripts/).",
    )
    return parser.parse_args(argv)


def _print_plan(steps: Sequence[Step]) -> None:
    print("Planned steps:")
    for step in steps:
        cmd = " ".join(step.cmd)
        print(f"- {step.id} [{step.group}] timeout={step.timeout_s}s :: {cmd}")
    print(f"Total: {len(steps)}")


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    root = Path(args.root).resolve()

    if args.jobs != 1:
        print("error: only --jobs 1 is supported (memory-safe mode)", file=sys.stderr)
        return 2
    if args.timeout <= 0 or args.pytest_timeout <= 0:
        print("error: timeouts must be positive integers", file=sys.stderr)
        return 2
    if args.maxfail <= 0:
        print("error: --maxfail must be a positive integer", file=sys.stderr)
        return 2

    only = _normalize_selector(args.only)
    skip = _normalize_selector(args.skip)

    steps = build_steps(
        root,
        pytest_timeout_s=args.pytest_timeout,
        step_timeout_s=args.timeout,
        maxfail=args.maxfail,
    )

    unknown = _validate_selection([*only, *skip], steps)
    if unknown:
        print(f"error: unknown step selector(s): {', '.join(unknown)}", file=sys.stderr)
        print("hint: use --list to see available step ids and groups", file=sys.stderr)
        return 2

    selected = select_steps(steps, only=only, skip=skip)

    if args.list:
        _print_plan(selected)
        return 0

    stamp = _now_stamp()
    logs_dir = (
        Path(args.logs_dir).resolve()
        if args.logs_dir
        else root / "artifacts" / "checks" / stamp
    )
    logs_dir.mkdir(parents=True, exist_ok=True)

    started_at = datetime.now(UTC).isoformat()
    results: list[StepResult] = []

    print(f"Running {len(selected)} step(s) (jobs=1). Logs: {logs_dir}")
    for index, step in enumerate(selected, start=1):
        print(f"[{index}/{len(selected)}] {step.id} ...", end=" ", flush=True)
        result = run_step(step, logs_dir)
        results.append(result)
        print(f"{result.status.upper()} ({result.duration_s:.1f}s)")

    finished_at = datetime.now(UTC).isoformat()
    summary = build_summary(
        root=root,
        logs_dir=logs_dir,
        results=results,
        started_at=started_at,
        finished_at=finished_at,
        selected_only=only,
        selected_skip=skip,
    )
    summary_path = logs_dir / "summary.json"
    summary_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )

    _print_summary(results, logs_dir=logs_dir)
    print(f"summary: {summary_path}")

    has_failures = any(result.status in {"failed", "timeout"} for result in results)
    return 2 if has_failures else 0


if __name__ == "__main__":
    sys.exit(main())
