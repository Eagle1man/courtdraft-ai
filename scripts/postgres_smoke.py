r"""Read-only PostgreSQL smoke-check for CourtDraft AI (Phase 1A/2 hardening).

Purpose
-------
Safe preflight/smoke check for an *external/isolated* PostgreSQL database.
The script never touches the development SQLite DB and never prints row data.

Exit codes
----------
0  - all checks passed
1  - check failed / unsafe configuration
2  - skipped (no DSN provided, or optional dependency missing)

Usage (from repo root)
----------------------
PowerShell:
    $env:SMOKE_DATABASE_URL = "postgresql+asyncpg://user:pass@host:5432/courtdraft_smoke"
    .\backend\.venv\Scripts\python.exe .\scripts\postgres_smoke.py

If you intentionally want to use DATABASE_URL instead of SMOKE_DATABASE_URL:
    $env:DATABASE_URL = "postgresql+asyncpg://..."
    .\backend\.venv\Scripts\python.exe .\scripts\postgres_smoke.py --allow-database-url

Optional gated upgrade (NOT default, NOT read-only):
    .\backend\.venv\Scripts\python.exe .\scripts\postgres_smoke.py --upgrade --confirm-empty-db

The --upgrade path is allowed only when the target DB is empty (no user tables)
and explicit confirmation is passed. It is intended for a fresh isolated test DB.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

EXIT_OK = 0
EXIT_FAIL = 1
EXIT_SKIP = 2

# Trace/link tables that must have verifiable FK/index structure.
TRACE_LINK_TABLES = (
    "document_manifests",
    "document_ingestion_jobs",
    "document_processing_steps",
    "document_pages",
    "document_spans",
    "case_evidence_spans",
    "case_facts",
    "case_amount_items",
)


@dataclass
class CheckResult:
    name: str
    ok: bool
    detail: str = ""
    skipped: bool = False


def _configure_console() -> None:
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Read-only PostgreSQL smoke-check for CourtDraft AI.",
    )
    parser.add_argument(
        "--allow-database-url",
        action="store_true",
        help=(
            "Allow using DATABASE_URL when SMOKE_DATABASE_URL is not set. "
            "Refused for sqlite/dev URLs."
        ),
    )
    parser.add_argument(
        "--upgrade",
        action="store_true",
        help=(
            "DANGEROUS/opt-in: run 'alembic upgrade head' before checks. "
            "Requires --confirm-empty-db and an empty target DB."
        ),
    )
    parser.add_argument(
        "--confirm-empty-db",
        action="store_true",
        help=(
            "Explicit confirmation that the target DB is an empty isolated test DB. "
            "Required together with --upgrade."
        ),
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=30,
        help="DB connect/statement timeout in seconds (default: 30).",
    )
    return parser.parse_args(argv)


def mask_url(url: str) -> str:
    """Return URL without credentials/query/fragment (PII/secret safe)."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return "<invalid-url>"
    hostname = parts.hostname or ""
    port = f":{parts.port}" if parts.port else ""
    user = ""
    if parts.username:
        user = "***@"
    netloc = f"{user}{hostname}{port}" if hostname else ""
    path = parts.path or ""
    return urlunsplit((parts.scheme, netloc, path, "", ""))


def is_postgres_url(url: str) -> bool:
    scheme = urlsplit(url).scheme.lower()
    return scheme in {
        "postgres",
        "postgresql",
        "postgresql+asyncpg",
        "postgresql+psycopg",
        "postgresql+psycopg2",
    }


def is_sqlite_url(url: str) -> bool:
    scheme = urlsplit(url).scheme.lower()
    return scheme == "sqlite" or scheme.startswith("sqlite+")


def resolve_database_url(args: argparse.Namespace) -> tuple[str | None, str]:
    smoke = os.environ.get("SMOKE_DATABASE_URL", "").strip()
    if smoke:
        return smoke, "SMOKE_DATABASE_URL"

    if args.allow_database_url:
        database_url = os.environ.get("DATABASE_URL", "").strip()
        if database_url:
            return database_url, "DATABASE_URL (--allow-database-url)"
        return None, "DATABASE_URL is not set"

    database_url = os.environ.get("DATABASE_URL", "").strip()
    if database_url:
        return None, "DATABASE_URL is set but --allow-database-url was not provided"
    return None, "SMOKE_DATABASE_URL is not set"


def print_result(result: CheckResult) -> None:
    if result.skipped:
        status = "SKIP"
    elif result.ok:
        status = "OK"
    else:
        status = "FAIL"
    line = f"[{status}] {result.name}"
    if result.detail:
        line += f": {result.detail}"
    print(line)


def run_alembic(backend_dir: Path, database_url: str, *alembic_args: str) -> subprocess.CompletedProcess[str]:
    cmd = [sys.executable, "-m", "alembic", *alembic_args]
    env = os.environ.copy()
    env["DATABASE_URL"] = database_url
    # env.py reads DATABASE_URL via app.config/build_database_url; setting it isolates the command.
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return subprocess.run(
        cmd,
        cwd=str(backend_dir),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def summarize_output(completed: subprocess.CompletedProcess[str], limit: int = 400) -> str:
    parts = [(completed.stdout or "").strip(), (completed.stderr or "").strip()]
    text = "\n".join(part for part in parts if part).strip()
    if len(text) > limit:
        return text[:limit] + "...<truncated>"
    return text


def extract_revision_tokens(text: str) -> list[str]:
    tokens: list[str] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        low = line.lower()
        if low.startswith(("info", "warn", "error", "usage:")):
            continue
        first = line.split()[0]
        if first and all(ch in "0123456789abcdef_" for ch in first.lower()):
            tokens.append(first)
    return list(dict.fromkeys(tokens))


def load_backend_modules(backend_dir: Path) -> dict[str, Any]:
    """Import backend modules from the local checkout (no network, no pip)."""
    sys.path.insert(0, str(backend_dir))
    from app.models.entities import Base  # noqa: WPS433
    from sqlalchemy import inspect as sa_inspect  # noqa: WPS433
    from sqlalchemy.ext.asyncio import create_async_engine  # noqa: WPS433

    return {
        "inspect": sa_inspect,
        "create_async_engine": create_async_engine,
        "Base": Base,
    }

def check_alembic_heads(backend_dir: Path, database_url: str) -> CheckResult:
    proc = run_alembic(backend_dir, database_url, "heads")
    out = summarize_output(proc)
    if proc.returncode != 0:
        return CheckResult("alembic heads", False, out or "command failed")
    heads = extract_revision_tokens(out)
    if len(heads) != 1:
        return CheckResult("alembic heads", False, f"expected 1 head, got {len(heads)}: {heads}")
    return CheckResult("alembic heads", True, f"head={heads[0]}")


def check_alembic_current(backend_dir: Path, database_url: str, expected_head: str | None) -> CheckResult:
    proc = run_alembic(backend_dir, database_url, "current")
    out = summarize_output(proc)
    if proc.returncode != 0:
        return CheckResult("alembic current", False, out or "command failed")
    current = extract_revision_tokens(out)
    if not current:
        # Alembic prints nothing when no version is set.
        detail = "no current revision (alembic_version missing/empty)"
        if expected_head:
            detail += f"; expected head={expected_head}"
        return CheckResult("alembic current", False, detail)
    if expected_head and current != [expected_head]:
        return CheckResult("alembic current", False, f"current={current} expected_head={expected_head}")
    return CheckResult("alembic current", True, f"current={current[0]}")


def check_alembic_check(backend_dir: Path, database_url: str) -> CheckResult:
    proc = run_alembic(backend_dir, database_url, "check")
    out = summarize_output(proc)
    if proc.returncode != 0:
        return CheckResult("alembic check", False, out or "command failed")
    if "No new upgrade operations detected" not in (proc.stdout + "\n" + proc.stderr):
        return CheckResult("alembic check", False, out or "unexpected clean output")
    return CheckResult("alembic check", True, "No new upgrade operations detected")


async def fetch_db_info(database_url: str, timeout: int, modules: dict[str, Any]) -> dict[str, Any]:
    sa_inspect = modules["inspect"]
    create_async_engine = modules["create_async_engine"]
    engine = create_async_engine(
        database_url,
        future=True,
        pool_pre_ping=True,
        connect_args={"timeout": timeout} if database_url.startswith("sqlite") else {},
    )
    try:
        async with engine.connect() as conn:
            # server version / current DB name (read-only)
            version_row = await conn.exec_driver_sql("SELECT version()")
            version = str(version_row.scalar_one())
            db_row = await conn.exec_driver_sql("SELECT current_database()")
            db_name = str(db_row.scalar_one())

            def _collect(sync_conn: Any) -> dict[str, Any]:
                insp = sa_inspect(sync_conn)
                tables = sorted(insp.get_table_names())
                columns: dict[str, list[str]] = {}
                indexes: dict[str, list[dict[str, Any]]] = {}
                foreign_keys: dict[str, list[dict[str, Any]]] = {}
                for table in tables:
                    cols = insp.get_columns(table)
                    columns[table] = [str(c["name"]) for c in cols]
                    indexes[table] = [
                        {
                            "name": str(idx.get("name") or ""),
                            "columns": [str(c) for c in (idx.get("column_names") or []) if c],
                            "unique": bool(idx.get("unique")),
                        }
                        for idx in insp.get_indexes(table)
                    ]
                    foreign_keys[table] = [
                        {
                            "name": str(fk.get("name") or ""),
                            "constrained_columns": [str(c) for c in (fk.get("constrained_columns") or []) if c],
                            "referred_table": str(fk.get("referred_table") or ""),
                            "referred_columns": [str(c) for c in (fk.get("referred_columns") or []) if c],
                        }
                        for fk in insp.get_foreign_keys(table)
                    ]
                return {
                    "tables": tables,
                    "columns": columns,
                    "indexes": indexes,
                    "foreign_keys": foreign_keys,
                }

            payload = await conn.run_sync(_collect)
            payload["version"] = version
            payload["database"] = db_name
            return payload
    finally:
        await engine.dispose()

def check_postgres_version(info: dict[str, Any]) -> CheckResult:
    version = info.get("version", "")
    if not version.lower().startswith("postgresql"):
        return CheckResult("postgres version", False, f"unexpected version string: {version[:120]}")
    # include only version prefix, no host/user info
    short = version.split("(", 1)[0].strip()
    return CheckResult("postgres version", True, short)


def check_expected_schema(info: dict[str, Any], base: Any) -> list[CheckResult]:
    results: list[CheckResult] = []
    actual_tables = set(info["tables"])
    expected_tables = set(base.metadata.tables.keys())
    # alembic_version is expected in a migrated DB but is not an ORM table.
    expected_with_alembic = set(expected_tables) | {"alembic_version"}

    missing_tables = sorted(expected_tables - actual_tables)
    extra_tables = sorted(actual_tables - expected_with_alembic)
    if missing_tables:
        results.append(
            CheckResult(
                "orm tables present",
                False,
                f"missing_tables={missing_tables}",
            )
        )
    else:
        results.append(
            CheckResult(
                "orm tables present",
                True,
                f"tables={len(expected_tables)} (all ORM tables present)",
            )
        )

    if extra_tables:
        # Extra tables are a warning-level signal; fail to make drift visible.
        results.append(
            CheckResult(
                "unexpected tables",
                False,
                f"extra_tables={extra_tables}",
            )
        )
    else:
        results.append(CheckResult("unexpected tables", True, "no extra non-ORM tables"))

    missing_columns: list[str] = []
    for table_name in sorted(expected_tables & actual_tables):
        actual_cols = set(info["columns"].get(table_name, []))
        for col in base.metadata.tables[table_name].columns:
            if col.name not in actual_cols:
                missing_columns.append(f"{table_name}.{col.name}")
    if missing_columns:
        results.append(CheckResult("orm columns present", False, f"missing_columns={missing_columns}"))
    else:
        results.append(CheckResult("orm columns present", True, "all ORM columns present"))

    # Report expected table/column inventory (names only, PII-safe).
    inventory_lines: list[str] = []
    for table_name in sorted(expected_tables):
        cols = [c.name for c in base.metadata.tables[table_name].columns]
        inventory_lines.append(f"{table_name}({len(cols)} cols)")
    results.append(
        CheckResult(
            "orm inventory",
            True,
            "expected_tables=" + ", ".join(inventory_lines),
        )
    )
    return results


def check_trace_link_tables(info: dict[str, Any]) -> list[CheckResult]:
    results: list[CheckResult] = []
    actual_tables = set(info["tables"])
    for table in TRACE_LINK_TABLES:
        if table not in actual_tables:
            results.append(CheckResult(f"trace/link {table}", False, "table missing"))
            continue
        fks = info["foreign_keys"].get(table, [])
        idxs = info["indexes"].get(table, [])
        fk_desc = []
        for fk in fks:
            cols = ",".join(fk["constrained_columns"])
            ref_cols = ",".join(fk["referred_columns"])
            fk_desc.append(f"{fk['name']}({cols}->{fk['referred_table']}.{ref_cols})")
        idx_desc = []
        for idx in idxs:
            cols = ",".join(idx["columns"])
            uniq = " unique" if idx["unique"] else ""
            idx_desc.append(f"{idx['name']}({cols}){uniq}")
        # PII-safe: names only.
        detail = f"fk_count={len(fks)} index_count={len(idxs)}"
        results.append(CheckResult(f"trace/link {table}", True, detail))
        results.append(CheckResult(f"trace/link {table} fks", True, "; ".join(fk_desc) if fk_desc else "<none>"))
        results.append(CheckResult(f"trace/link {table} indexes", True, "; ".join(idx_desc) if idx_desc else "<none>"))
    return results


def db_is_empty_for_upgrade(info: dict[str, Any]) -> tuple[bool, str]:
    tables = set(info.get("tables", []))
    if not tables:
        return True, "no tables"
    if tables == {"alembic_version"}:
        # Treat as empty schema; alembic_version alone is acceptable for a fresh test DB.
        return True, "only alembic_version present"
    return False, f"found tables: {sorted(tables)}"

async def async_main(args: argparse.Namespace) -> int:
    script_path = Path(__file__).resolve()
    repo_root = script_path.parents[1]
    backend_dir = repo_root / "backend"

    print("CourtDraft postgres smoke (read-only by default)")
    print(f"Python: {sys.executable}")
    print(f"Backend: {backend_dir}")

    dsn, source = resolve_database_url(args)
    if not dsn:
        print(f"[SKIP] No safe DSN selected: {source}.")
        print("       Set SMOKE_DATABASE_URL to an external/isolated PostgreSQL DSN.")
        print("       Or pass --allow-database-url to use DATABASE_URL explicitly (non-sqlite only).")
        return EXIT_SKIP

    print(f"DSN source: {source}")
    print(f"Target: {mask_url(dsn)}")

    if is_sqlite_url(dsn):
        print("[FAIL] SQLite DSN is not allowed. This script never touches dev SQLite.")
        return EXIT_FAIL
    if not is_postgres_url(dsn):
        print(f"[FAIL] Unsupported DSN scheme. Expected PostgreSQL, got: {urlsplit(dsn).scheme or '<empty>'}")
        return EXIT_FAIL

    if not backend_dir.is_dir():
        print(f"[FAIL] Backend dir not found: {backend_dir}")
        return EXIT_FAIL
    if not (backend_dir / "alembic.ini").is_file():
        print(f"[FAIL] alembic.ini not found: {backend_dir / 'alembic.ini'}")
        return EXIT_FAIL

    if args.upgrade and not args.confirm_empty_db:
        print("[FAIL] --upgrade requires --confirm-empty-db (explicit confirmation for an empty isolated test DB).")
        return EXIT_FAIL
    if args.confirm_empty_db and not args.upgrade:
        print("[FAIL] --confirm-empty-db is only valid together with --upgrade.")
        return EXIT_FAIL

    try:
        modules = load_backend_modules(backend_dir)
    except Exception as exc:  # noqa: BLE001
        print(f"[SKIP] Cannot import backend/sqlalchemy dependencies: {exc}")
        print("       Run this script with the backend venv Python (backend/.venv).")
        return EXIT_SKIP

    results: list[CheckResult] = []

    # Connect and collect read-only DB info.
    try:
        info = await fetch_db_info(dsn, timeout=args.timeout, modules=modules)
    except Exception as exc:  # noqa: BLE001
        print(f"[FAIL] Cannot connect/read target PostgreSQL: {type(exc).__name__}: {exc}")
        return EXIT_FAIL

    results.append(check_postgres_version(info))
    print_result(results[-1])
    db_name = info.get("database", "")
    print(f"[OK] database name: {db_name}")

    # Gated upgrade (destructive by effect) - only for explicitly confirmed empty test DB.
    if args.upgrade:
        empty, empty_detail = db_is_empty_for_upgrade(info)
        if not empty:
            print(f"[FAIL] --upgrade refused: target DB is not empty ({empty_detail}).")
            print("       This guard prevents accidental migration of a non-empty DB.")
            return EXIT_FAIL
        print(f"[OK] empty-db guard: {empty_detail}")
        print("[WARN] Running gated upgrade: alembic upgrade head (explicitly confirmed empty test DB)")
        proc = run_alembic(backend_dir, dsn, "upgrade", "head")
        out = summarize_output(proc)
        print_result(CheckResult("alembic upgrade head", proc.returncode == 0, out or "ok"))
        if proc.returncode != 0:
            return EXIT_FAIL
        # Refresh DB info after upgrade.
        try:
            info = await fetch_db_info(dsn, timeout=args.timeout, modules=modules)
        except Exception as exc:  # noqa: BLE001
            print(f"[FAIL] Cannot re-read DB after upgrade: {type(exc).__name__}: {exc}")
            return EXIT_FAIL

    # Alembic checks (read-only).
    heads_result = check_alembic_heads(backend_dir, dsn)
    results.append(heads_result)
    print_result(heads_result)
    expected_head = None
    if heads_result.ok and heads_result.detail.startswith("head="):
        expected_head = heads_result.detail.removeprefix("head=").strip()

    current_result = check_alembic_current(backend_dir, dsn, expected_head)
    results.append(current_result)
    print_result(current_result)

    check_result = check_alembic_check(backend_dir, dsn)
    results.append(check_result)
    print_result(check_result)

    # ORM schema checks (read-only inspect).
    schema_results = check_expected_schema(info, modules["Base"])
    for r in schema_results:
        results.append(r)
        # Print inventory in a compact way to avoid huge noisy output.
        if r.name == "orm inventory":
            print(f"[OK] {r.name}: {len(modules['Base'].metadata.tables)} ORM tables checked")
        else:
            print_result(r)

    # Trace/link table FK/index checks.
    trace_results = check_trace_link_tables(info)
    for r in trace_results:
        results.append(r)
        print_result(r)

    # Summary.
    failures = [r for r in results if (not r.ok and not r.skipped)]
    skips = [r for r in results if r.skipped]
    print()
    print(f"Summary: checks={len(results)} failures={len(failures)} skips={len(skips)}")
    if failures:
        print("FAILED checks:")
        for r in failures:
            print(f" - {r.name}: {r.detail}")
        return EXIT_FAIL
    print("SMOKE OK: PostgreSQL schema is readable and matches Alembic/ORM expectations (names-only checks).")
    return EXIT_OK


def main(argv: list[str]) -> int:
    _configure_console()
    args = parse_args(argv)
    try:
        return asyncio.run(async_main(args))
    except KeyboardInterrupt:
        print("[FAIL] Interrupted")
        return EXIT_FAIL


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

