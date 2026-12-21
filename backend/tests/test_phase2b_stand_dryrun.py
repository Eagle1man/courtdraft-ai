"""Dry-run стенд Phase 2B: seed -> backfill dry-run/apply -> idempotency.

Проверяет реальный CLI scripts/backfill_evidence_links.py на временной SQLite БД.
Не трогает data/cases/courtdraft.db, не использует сеть/LLM.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest_asyncio
from sqlalchemy import func, select

from app.config import Settings
from app.db.session import create_engine_and_session
from app.models.entities import CaseFactEvidenceLink

ROOT = Path(__file__).resolve().parents[2]
SEED_SCRIPT = ROOT / "scripts" / "seed_phase2b_stand.py"
BACKFILL_SCRIPT = ROOT / "scripts" / "backfill_evidence_links.py"
REAL_PROJECT_DB = (ROOT / "data" / "cases" / "courtdraft.db").resolve()


def _load_seed_module():
    spec = importlib.util.spec_from_file_location("seed_phase2b_stand", SEED_SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


seed_mod = _load_seed_module()


def _settings_for(url: str) -> Settings:
    return Settings(database_url=url)


def _sqlite_url(db_path: Path) -> str:
    return f"sqlite+aiosqlite:///{db_path.resolve().as_posix()}"


async def _count_links(url: str) -> int:
    manager = create_engine_and_session(_settings_for(url))
    _, factory = await manager.__aenter__()
    try:
        async with factory() as session:
            count = await session.execute(select(func.count()).select_from(CaseFactEvidenceLink))
            return int(count.scalar_one())
    finally:
        await manager.__aexit__(None, None, None)


async def _fetch_links(url: str) -> list[CaseFactEvidenceLink]:
    manager = create_engine_and_session(_settings_for(url))
    _, factory = await manager.__aenter__()
    try:
        async with factory() as session:
            rows = list(
                (
                    await session.execute(
                        select(CaseFactEvidenceLink).order_by(
                            CaseFactEvidenceLink.fact_id.asc(),
                            CaseFactEvidenceLink.evidence_span_id.asc(),
                        )
                    )
                )
                .scalars()
                .all()
            )
            # Эксплицитно выгружаем поля до закрытия сессии.
            return rows
    finally:
        await manager.__aexit__(None, None, None)


def _run_backfill(*, db_url: str, case_id: str, apply: bool) -> subprocess.CompletedProcess[str]:
    cmd = [
        sys.executable,
        str(BACKFILL_SCRIPT),
        "--case-id",
        case_id,
        "--limit",
        "100",
        "--batch-size",
        "10",
        "--apply" if apply else "--dry-run",
    ]
    env = os.environ.copy()
    env["DATABASE_URL"] = db_url
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return subprocess.run(
        cmd,
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def _extract_summary(stdout: str) -> dict[str, object]:
    for line in stdout.splitlines():
        if line.startswith("BACKFILL_SUMMARY "):
            payload = line.removeprefix("BACKFILL_SUMMARY ").strip()
            # Скрипт печатает Python-dict repr; парсим безопасно как literal.
            try:
                parsed: object = json.loads(payload)
            except json.JSONDecodeError:
                import ast

                parsed = ast.literal_eval(payload)
            if not isinstance(parsed, dict):
                raise AssertionError(f"Unexpected summary type: {type(parsed)}")
            return parsed
    raise AssertionError(f"BACKFILL_SUMMARY not found in stdout:\n{stdout}")


@pytest_asyncio.fixture
async def seeded_stand(tmp_path: Path) -> dict[str, object]:
    db_path = tmp_path / "phase2b_stand.db"
    summary = await seed_mod.seed_phase2b_stand(db_path, force=True)
    summary["db_path"] = str(db_path)
    summary["db_url"] = _sqlite_url(db_path)
    return summary


class TestPhase2BStandDryRun:
    async def test_seed_uses_temp_db_not_project_db(self, seeded_stand: dict[str, object]) -> None:
        db_path = Path(str(seeded_stand["db_path"]))
        assert await asyncio.to_thread(db_path.exists)
        assert db_path != REAL_PROJECT_DB
        assert REAL_PROJECT_DB not in db_path.parents

        counts = seeded_stand["counts"]
        assert isinstance(counts, dict)
        assert counts["facts"] == 4
        assert counts["spans"] == 4
        assert await _count_links(str(seeded_stand["db_url"])) == 0

    async def test_dry_run_reports_without_writing_links(
        self, seeded_stand: dict[str, object]
    ) -> None:
        db_url = str(seeded_stand["db_url"])
        case_id = str(seeded_stand["case_id"])

        proc = _run_backfill(db_url=db_url, case_id=case_id, apply=False)

        assert proc.returncode == 0, proc.stdout + "\n" + proc.stderr
        summary = _extract_summary(proc.stdout)
        assert summary["scanned_facts"] == 4
        assert summary["linked_new"] == 2
        assert summary["skipped_existing"] == 0
        assert summary["ambiguous"] == 1
        assert summary["missing_span_ids"] == 1
        assert summary["unresolved"] == 1
        assert summary["errors"] == 0

        reasons = summary["reasons"]
        assert isinstance(reasons, dict)
        assert reasons["linked_id_match"] == 1
        assert reasons["linked_exact"] == 1
        assert reasons["ambiguous_quote_match"] == 1
        assert reasons["unresolved_span_ids"] == 1

        # Главное свойство dry-run: в link-таблице ничего не появилось.
        assert await _count_links(db_url) == 0

    async def test_apply_then_repeat_is_idempotent(self, seeded_stand: dict[str, object]) -> None:
        db_url = str(seeded_stand["db_url"])
        case_id = str(seeded_stand["case_id"])
        facts = seeded_stand["facts"]
        assert isinstance(facts, dict)

        first = _run_backfill(db_url=db_url, case_id=case_id, apply=True)
        assert first.returncode == 0, first.stdout + "\n" + first.stderr
        first_summary = _extract_summary(first.stdout)
        assert first_summary["linked_new"] == 2
        assert first_summary["ambiguous"] == 1
        assert first_summary["unresolved"] == 1
        assert first_summary["errors"] == 0
        assert await _count_links(db_url) == 2

        links_after_first = await _fetch_links(db_url)
        assert len(links_after_first) == 2
        linked_pairs = {
            (str(link.fact_id), str(link.evidence_span_id), link.quote_match_status)
            for link in links_after_first
        }
        expected_pairs = {
            (
                str(facts["id_match"]["fact_id"]),
                str(facts["id_match"]["span_id"]),
                "id_match",
            ),
            (
                str(facts["quote_exact"]["fact_id"]),
                str(facts["quote_exact"]["span_id"]),
                "exact",
            ),
        }
        assert linked_pairs == expected_pairs

        second = _run_backfill(db_url=db_url, case_id=case_id, apply=True)
        assert second.returncode == 0, second.stdout + "\n" + second.stderr
        second_summary = _extract_summary(second.stdout)
        assert second_summary["linked_new"] == 0
        assert second_summary["skipped_existing"] == 2
        assert second_summary["ambiguous"] == 1
        assert second_summary["unresolved"] == 1
        assert second_summary["errors"] == 0
        assert await _count_links(db_url) == 2

        links_after_second = await _fetch_links(db_url)
        assert [
            (str(link.fact_id), str(link.evidence_span_id), link.quote_match_status)
            for link in links_after_second
        ] == [
            (str(link.fact_id), str(link.evidence_span_id), link.quote_match_status)
            for link in links_after_first
        ]
