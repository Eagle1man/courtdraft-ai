"""Phase 2B enablement preflight/checklist runner (local, no project DB writes).

Проверяет готовность включать Phase 2B на тестовом стенде:
- 4 feature-флага Phase 2B выключены по умолчанию;
- Alembic имеет ровно один head;
- upgrade head + alembic check проходят на временной SQLite-БД;
- link-таблицы Phase 2B существуют после upgrade;
- dry-run backfill на временном стенде не пишет в БД.

Проектную БД не трогает: все проверки идут на временных файлах в tempdir.
Если внешняя DSN/среда не задана, соответствующий пункт помечается SKIP.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

EXPECTED_CHECK_MESSAGE = "No new upgrade operations detected"
# Phase 2B migration that introduced link tables; head may be later (single-head rule).
PHASE2B_REVISION = "b2d4e6f8a1c3"
LINK_TABLES = ("case_fact_evidence_links", "case_amount_evidence_links")
PHASE2B_FLAGS = (
    "case_fact_evidence_linking_enabled",
    "case_evidence_integrity_enabled",
    "case_evidence_backfill_enabled",
    "case_evidence_versioning_enabled",
)


@dataclass
class CommandResult:
    name: str
    args: list[str]
    returncode: int
    stdout: str
    stderr: str
    env_note: str = ""

    @property
    def output(self) -> str:
        parts = [self.stdout.rstrip(), self.stderr.rstrip()]
        return "\n".join(part for part in parts if part)

    @property
    def ok(self) -> bool:
        return self.returncode == 0


@dataclass
class CheckResult:
    name: str
    status: str  # PASS|FAIL|SKIP
    detail: str


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Phase 2B enablement checklist/preflight (temp SQLite stand)."
    )
    parser.add_argument(
        "--keep",
        action="store_true",
        help="Не удалять временную директорию (для отладки).",
    )
    parser.add_argument(
        "--dsn",
        default="",
        help=(
            "Опциональный PostgreSQL DSN для отдельного smoke-пункта. "
            "Если не задан, пункт будет SKIP (проектную БД не используем)."
        ),
    )
    return parser.parse_args(argv)


def _configure_console() -> None:
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")


def run_cmd(
    *,
    name: str,
    args: list[str],
    cwd: Path,
    env: dict[str, str] | None = None,
) -> CommandResult:
    completed = subprocess.run(
        args,
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    return CommandResult(
        name=name,
        args=args,
        returncode=completed.returncode,
        stdout=completed.stdout or "",
        stderr=completed.stderr or "",
    )


def extract_revision_tokens(text: str) -> list[str]:
    tokens: list[str] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.lower().startswith(("info", "warn", "error")):
            continue
        first = line.split()[0]
        if first and all(ch in "0123456789abcdef_" for ch in first.lower()):
            tokens.append(first)
    return list(dict.fromkeys(tokens))


def sqlite_tables(db_path: Path) -> list[str]:
    with sqlite3.connect(str(db_path)) as conn:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
        ).fetchall()
    return [str(r[0]) for r in rows]


def sqlite_count(db_path: Path, table: str) -> int:
    with sqlite3.connect(str(db_path)) as conn:
        row = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
    return int(row[0]) if row else 0


def build_database_url(db_path: Path) -> str:
    return f"sqlite+aiosqlite:///{db_path.as_posix()}"


def print_check(result: CheckResult) -> None:
    print(f"[{result.status}] {result.name}")
    for line in result.detail.splitlines():
        if line.strip():
            print(f"  - {line}")


def extract_backfill_summary(output: str) -> dict[str, Any] | None:
    marker = "BACKFILL_SUMMARY "
    for line in reversed(output.splitlines()):
        if marker in line:
            payload = line.split(marker, 1)[1].strip()
            try:
                parsed = json.loads(payload)
            except (json.JSONDecodeError, TypeError, ValueError):
                try:
                    parsed = ast.literal_eval(payload)
                except (ValueError, SyntaxError, TypeError):
                    return None
            if isinstance(parsed, dict):
                return parsed
    return None


def check_flags_default_off(repo_root: Path) -> CheckResult:
    # Import Settings with an isolated cwd/env overlay that does NOT read project .env
    # for these specific flags: we instantiate Settings with _env_file=None by using a
    # subprocess to avoid poisoning current process with project env.
    backend = str(repo_root / "backend")
    flags = list(PHASE2B_FLAGS)
    code = (
        "import json,sys;"
        f"sys.path.insert(0, {backend!r});"
        "from app.config import Settings;"
        "s=Settings(_env_file=None);"
        f"flags={{k:getattr(s,k) for k in {flags!r}}};"
        "print(json.dumps(flags, ensure_ascii=False))"
    )
    res = run_cmd(
        name="check-flags",
        args=[sys.executable, "-c", code],
        cwd=repo_root,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )
    if not res.ok:
        return CheckResult(
            "Phase 2B flags default off",
            "FAIL",
            f"Не удалось импортировать Settings: {res.output.strip()}",
        )
    # last non-empty line should be JSON
    payload = None
    for line in reversed(res.output.splitlines()):
        line = line.strip()
        if not line:
            continue
        try:
            payload = json.loads(line)
            break
        except (json.JSONDecodeError, TypeError, ValueError):
            continue
    if not isinstance(payload, dict):
        return CheckResult(
            "Phase 2B flags default off",
            "FAIL",
            f"Не удалось разобрать вывод проверки флагов: {res.output.strip()}",
        )
    bad = {k: v for k, v in payload.items() if v is not False}
    if bad:
        return CheckResult(
            "Phase 2B flags default off",
            "FAIL",
            "Ожидались default=False, получено: " + json.dumps(bad, ensure_ascii=False),
        )
    return CheckResult(
        "Phase 2B flags default off",
        "PASS",
        "Все 4 флага Phase 2B имеют default=False (проверено без .env).",
    )


def check_single_head(backend_dir: Path, database_url: str, env: dict[str, str]) -> tuple[CheckResult, list[str]]:
    res = run_cmd(
        name="alembic heads",
        args=[sys.executable, "-m", "alembic", "heads"],
        cwd=backend_dir,
        env=env,
    )
    if not res.ok:
        return CheckResult("Single Alembic head", "FAIL", res.output.strip() or "alembic heads failed"), []
    heads = extract_revision_tokens(res.output)
    if len(heads) != 1:
        return (
            CheckResult(
                "Single Alembic head",
                "FAIL",
                f"Ожидался ровно 1 head, найдено {len(heads)}: {heads}\n{res.output.strip()}",
            ),
            heads,
        )
    # Head may legitimately move forward after Phase 2B; the gate is "exactly one head".
    note = f"head={heads[0]}"
    if heads[0] != PHASE2B_REVISION:
        note += f" (Phase 2B revision {PHASE2B_REVISION} is in history; current head is later)"
    return CheckResult("Single Alembic head", "PASS", note), heads


def check_upgrade_head(backend_dir: Path, database_url: str, env: dict[str, str]) -> CheckResult:
    res = run_cmd(
        name="alembic upgrade head",
        args=[sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=backend_dir,
        env=env,
    )
    if not res.ok:
        return CheckResult("alembic upgrade head (temp DB)", "FAIL", res.output.strip())
    return CheckResult("alembic upgrade head (temp DB)", "PASS", "upgrade head выполнен на временной SQLite БД.")


def check_current_head(backend_dir: Path, env: dict[str, str], expected_head: str) -> CheckResult:
    res = run_cmd(
        name="alembic current",
        args=[sys.executable, "-m", "alembic", "current"],
        cwd=backend_dir,
        env=env,
    )
    if not res.ok:
        return CheckResult("alembic current == head", "FAIL", res.output.strip())
    tokens = extract_revision_tokens(res.output)
    if tokens != [expected_head]:
        return CheckResult(
            "alembic current == head",
            "FAIL",
            f"current={tokens or ['<empty>']}, expected={[expected_head]}\n{res.output.strip()}",
        )
    return CheckResult("alembic current == head", "PASS", f"current={expected_head}")


def check_alembic_check(backend_dir: Path, env: dict[str, str]) -> CheckResult:
    res = run_cmd(
        name="alembic check",
        args=[sys.executable, "-m", "alembic", "check"],
        cwd=backend_dir,
        env=env,
    )
    if not res.ok:
        return CheckResult("alembic check (no drift)", "FAIL", res.output.strip())
    if EXPECTED_CHECK_MESSAGE not in res.output:
        return CheckResult(
            "alembic check (no drift)",
            "FAIL",
            f"Ожидалось сообщение {EXPECTED_CHECK_MESSAGE!r}.\n{res.output.strip()}",
        )
    return CheckResult("alembic check (no drift)", "PASS", EXPECTED_CHECK_MESSAGE)


def check_link_tables(db_path: Path) -> CheckResult:
    tables = set(sqlite_tables(db_path))
    missing = [t for t in LINK_TABLES if t not in tables]
    if missing:
        return CheckResult(
            "Phase 2B link tables exist",
            "FAIL",
            f"Отсутствуют таблицы: {missing}",
        )
    return CheckResult(
        "Phase 2B link tables exist",
        "PASS",
        "Найдены таблицы: " + ", ".join(LINK_TABLES),
    )

def check_dry_run_no_writes(repo_root: Path, temp_dir: Path) -> CheckResult:
    stand_db = temp_dir / "phase2b_stand.db"
    seed_script = repo_root / "scripts" / "seed_phase2b_stand.py"
    backfill_script = repo_root / "scripts" / "backfill_evidence_links.py"

    seed = run_cmd(
        name="seed phase2b stand",
        args=[sys.executable, str(seed_script), "--db-path", str(stand_db), "--force"],
        cwd=repo_root,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )
    if not seed.ok:
        return CheckResult(
            "Dry-run on temp stand (no DB writes)",
            "FAIL",
            f"Не удалось подготовить стенд:\n{seed.output.strip()}",
        )

    try:
        before = {t: sqlite_count(stand_db, t) for t in LINK_TABLES}
    except (sqlite3.Error, OSError) as exc:
        return CheckResult(
            "Dry-run on temp stand (no DB writes)",
            "FAIL",
            f"Не удалось прочитать link-таблицы до dry-run: {exc}",
        )

    # Parse case_id from seed summary for a scoped backfill.
    case_id = None
    for line in reversed(seed.output.splitlines()):
        line = line.strip()
        if not line:
            continue
        try:
            payload = json.loads(line)
        except (json.JSONDecodeError, TypeError, ValueError):
            continue
        if isinstance(payload, dict) and isinstance(payload.get("case_id"), str):
            case_id = payload["case_id"]
            break
    if not case_id:
        # fallback: try to parse whole output
        try:
            payload = json.loads(seed.output)
            if isinstance(payload, dict):
                case_id = payload.get("case_id")
        except (json.JSONDecodeError, TypeError, ValueError):
            case_id = None
    if not case_id:
        return CheckResult(
            "Dry-run on temp stand (no DB writes)",
            "FAIL",
            f"Seed не вернул case_id. Вывод:\n{seed.output.strip()}",
        )

    env = {
        **os.environ,
        "PYTHONIOENCODING": "utf-8",
        "DATABASE_URL": build_database_url(stand_db),
    }
    dry_run = run_cmd(
        name="backfill dry-run",
        args=[
            sys.executable,
            str(backfill_script),
            "--dry-run",
            "--case-id",
            case_id,
            "--limit",
            "100",
        ],
        cwd=repo_root,
        env=env,
    )
    if not dry_run.ok:
        return CheckResult(
            "Dry-run on temp stand (no DB writes)",
            "FAIL",
            f"backfill --dry-run завершился ошибкой:\n{dry_run.output.strip()}",
        )

    try:
        after = {t: sqlite_count(stand_db, t) for t in LINK_TABLES}
    except (sqlite3.Error, OSError) as exc:
        return CheckResult(
            "Dry-run on temp stand (no DB writes)",
            "FAIL",
            f"Не удалось прочитать link-таблицы после dry-run: {exc}",
        )

    summary = extract_backfill_summary(dry_run.output)
    problems: list[str] = []
    if before != after:
        problems.append(f"link-таблицы изменились: before={before} after={after}")
    if any(v != 0 for v in before.values()):
        problems.append(f"ожидались пустые link-таблицы до dry-run, получено {before}")
    if summary is None:
        problems.append("не найден BACKFILL_SUMMARY в выводе dry-run")
    else:
        # Dry-run should not report applied writes; linked_new may be >0 as "would link" in this script's semantics?
        # In existing script semantics linked_new counts candidates that would be linked (and are linked only in apply).
        # The key invariant: no DB rows created.
        if summary.get("errors", 1) != 0:
            problems.append(f"dry-run summary содержит errors={summary.get('errors')}")
        if summary.get("scanned_facts", 0) <= 0:
            problems.append(f"dry-run не просканировал факты: scanned_facts={summary.get('scanned_facts')}")
        # Sanity: the seeded stand is expected to produce link candidates.
        if summary.get("linked_new", 0) <= 0:
            problems.append(f"dry-run не нашёл кандидатов на линковку: linked_new={summary.get('linked_new')}")

    if problems:
        detail = "Проблемы:\n- " + "\n- ".join(problems)
        detail += f"\nstdout/stderr:\n{dry_run.output.strip()}"
        return CheckResult("Dry-run on temp stand (no DB writes)", "FAIL", detail)

    return CheckResult(
        "Dry-run on temp stand (no DB writes)",
        "PASS",
        (
            f"case_id={case_id}; rows before={before}; rows after={after}; "
            f"scanned={summary.get('scanned_facts')} linked_new={summary.get('linked_new')} "
            f"ambiguous={summary.get('ambiguous')} unresolved={summary.get('unresolved')} errors={summary.get('errors')}"
        ),
    )


def check_postgres_dsn(dsn: str) -> CheckResult:
    if not dsn.strip():
        return CheckResult(
            "Postgres DSN smoke (external stand)",
            "SKIP",
            "DSN не задан (--dsn). Проектную БД не используем. "
            "Для enablement на Postgres укажи DSN тестового стенда и выполни postgres_smoke/migration smoke по политике.",
        )
    # Safety: do not use a DSN that looks like the default project config by accident? We can't know for sure.
    # But we only report what was provided and run a minimal read-only/connectivity smoke via migration smoke? 
    # Migration smoke uses sqlite temp DB by design; for postgres we'd need upgrade/check on that DSN which is invasive.
    # So we only do a safe connectivity probe.
    code = r'''
import asyncio, json, sys
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
dsn = sys.argv[1]
async def main():
    engine = create_async_engine(dsn, pool_pre_ping=True)
    try:
        async with engine.connect() as conn:
            v = (await conn.execute(text("select 1"))).scalar_one()
            print(json.dumps({"ok": True, "select1": int(v)}))
    finally:
        await engine.dispose()
asyncio.run(main())
'''
    res = run_cmd(
        name="postgres dsn probe",
        args=[sys.executable, "-c", code, dsn],
        cwd=Path.cwd(),
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )
    if not res.ok:
        return CheckResult(
            "Postgres DSN smoke (external stand)",
            "FAIL",
            "DSN задан, но подключение не удалось (пароли не печатаем):\n"
            + res.output.strip(),
        )
    return CheckResult(
        "Postgres DSN smoke (external stand)",
        "PASS",
        "Подключение к заданному DSN успешно (select 1). Полный upgrade/check на Postgres выполните отдельно по policy.",
    )


def main(argv: list[str]) -> int:
    _configure_console()
    args = parse_args(argv)

    script_path = Path(__file__).resolve()
    repo_root = script_path.parents[1]
    backend_dir = repo_root / "backend"

    if not backend_dir.is_dir():
        print(f"FAIL: не найдена директория backend: {backend_dir}", file=sys.stderr)
        return 2

    temp_dir: Path | None = None
    keep = bool(args.keep)
    results: list[CheckResult] = []
    had_fatal = False

    print("CourtDraft Phase 2B enablement check")
    print(f"Python: {sys.executable}")
    print(f"Repo: {repo_root}")
    print("Policy: project DB is NOT touched; checks use temp SQLite files.")
    print()

    try:
        temp_dir = Path(tempfile.mkdtemp(prefix="courtdraft-phase2b-enable-"))
        db_path = temp_dir / "alembic_check.db"
        database_url = build_database_url(db_path)
        env = {
            **os.environ,
            "PYTHONIOENCODING": "utf-8",
            "DATABASE_URL": database_url,
        }
        print(f"Temp dir: {temp_dir}")
        print(f"Temp Alembic DB: {db_path}")
        print()

        # 1) flags default off
        results.append(check_flags_default_off(repo_root))

        # 2) single head
        head_result, heads = check_single_head(backend_dir, database_url, env)
        results.append(head_result)
        expected_head = heads[0] if len(heads) == 1 else PHASE2B_REVISION

        # 3) upgrade head on temp DB
        up = check_upgrade_head(backend_dir, database_url, env)
        results.append(up)

        # 4) current == head (only meaningful if upgrade passed)
        if up.status == "PASS":
            results.append(check_current_head(backend_dir, env, expected_head))
            # 5) alembic check
            results.append(check_alembic_check(backend_dir, env))
            # 6) link tables exist
            results.append(check_link_tables(db_path))
        else:
            results.append(CheckResult("alembic current == head", "SKIP", "Пропущено: upgrade head не прошёл."))
            results.append(CheckResult("alembic check (no drift)", "SKIP", "Пропущено: upgrade head не прошёл."))
            results.append(CheckResult("Phase 2B link tables exist", "SKIP", "Пропущено: upgrade head не прошёл."))

        # 7) dry-run on temp stand + no DB writes
        results.append(check_dry_run_no_writes(repo_root, temp_dir))

        # 8) optional postgres DSN
        results.append(check_postgres_dsn(args.dsn))

    except Exception as exc:  # noqa: BLE001 - CLI boundary: return exit code 2
        had_fatal = True
        results.append(CheckResult("enablement check runtime", "FAIL", f"Неожиданная ошибка: {exc}"))
    finally:
        print("Checklist:")
        for r in results:
            print_check(r)

        passed = sum(1 for r in results if r.status == "PASS")
        failed = sum(1 for r in results if r.status == "FAIL")
        skipped = sum(1 for r in results if r.status == "SKIP")
        print()
        print(f"Summary: PASS={passed} FAIL={failed} SKIP={skipped}")
        if temp_dir is not None:
            if keep:
                print(f"Temp dir kept: {temp_dir}")
            else:
                shutil.rmtree(temp_dir, ignore_errors=True)
                print("Temp dir cleaned up.")

    if had_fatal:
        return 2
    if any(r.status == "FAIL" for r in results):
        return 1
    # All pass or only skips besides passes.
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))




