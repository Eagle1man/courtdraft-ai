#!/usr/bin/env python3
"""Создать временную SQLite БД для dry-run стенда Phase 2B (evidence links).

Скрипт НЕ трогает data/cases/courtdraft.db. По умолчанию создаёт временный файл
в системном temp и печатает путь/summary. Можно указать --db-path.

PII-safe: только синтетические строки, без реальных персональных данных.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import tempfile
import uuid
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.config import Settings
from app.db.session import create_all, create_engine_and_session
from app.models.entities import (
    Case,
    CaseEvidenceSpan,
    CaseFact,
)


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Seed temporary SQLite DB for Phase 2B backfill dry-run stand."
    )
    parser.add_argument(
        "--db-path",
        type=Path,
        default=None,
        help="Путь к SQLite-файлу. Если не задан, создаётся temp-файл.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Перезаписать существующий файл по --db-path.",
    )
    return parser.parse_args(argv)


def _settings_for_db_path(db_path: Path) -> Settings:
    url = f"sqlite+aiosqlite:///{db_path.as_posix()}"
    return Settings(database_url=url)


async def seed_phase2b_stand(db_path: Path, *, force: bool = False) -> dict[str, Any]:
    """Создать и наполнить временную БД стенда. Возвращает machine-readable summary."""
    db_path = db_path.resolve()
    if db_path.exists():
        if not force:
            raise FileExistsError(
                f"DB already exists: {db_path}. Use --force to overwrite."
            )
        db_path.unlink()

    db_path.parent.mkdir(parents=True, exist_ok=True)
    settings = _settings_for_db_path(db_path)

    manager = create_engine_and_session(settings)
    engine, session_factory = await manager.__aenter__()
    try:
        await create_all(engine)
        async with session_factory() as session:
            case = Case(
                case_number="STAND-2B-001",
                court_name="Synthetic Court",
                case_type="civil",
                category="contract",
            )
            session.add(case)
            await session.flush()

            span_a = CaseEvidenceSpan(
                case_id=case.id,
                quote="Договор займа от 01.02.2024 подписан сторонами.",
                source_ref="stand://doc/a#p1",
                page_number=1,
            )
            span_b = CaseEvidenceSpan(
                case_id=case.id,
                quote="Оплата в размере 50000 рублей произведена 15.03.2024.",
                source_ref="stand://doc/a#p2",
                page_number=2,
            )
            span_c = CaseEvidenceSpan(
                case_id=case.id,
                quote="Акт приема-передачи подписан 20.03.2024.",
                source_ref="stand://doc/b#p1",
                page_number=1,
            )
            # Дубликат quote для контролируемого ambiguous-case.
            span_d = CaseEvidenceSpan(
                case_id=case.id,
                quote="Акт приема-передачи подписан 20.03.2024.",
                source_ref="stand://doc/b#p2",
                page_number=2,
            )
            session.add_all([span_a, span_b, span_c, span_d])
            await session.flush()

            missing_span_id = uuid.uuid4()

            fact_id_match = CaseFact(
                case_id=case.id,
                fact_type="contract_date",
                normalized_value={"date": "2024-02-01"},
                source="fact_registry",
                evidence_span_ids=[str(span_a.id)],
                legacy_source={
                    "quote": "Договор займа от 01.02.2024 подписан сторонами.",
                    "page": 1,
                    "source_ref": "stand://doc/a#p1",
                },
            )
            fact_quote_exact = CaseFact(
                case_id=case.id,
                fact_type="payment",
                normalized_value={"amount": 50000, "currency": "RUB"},
                source="fact_registry",
                evidence_span_ids=[],
                legacy_source={
                    "quote": "Оплата в размере 50000 рублей произведена 15.03.2024.",
                    "page": 2,
                    "source_ref": "stand://doc/a#p2",
                },
            )
            fact_quote_ambiguous = CaseFact(
                case_id=case.id,
                fact_type="acceptance_act",
                normalized_value={"signed": True},
                source="fact_registry",
                evidence_span_ids=[],
                legacy_source={
                    "quote": "Акт приема-передачи подписан 20.03.2024.",
                },
            )
            fact_missing_id = CaseFact(
                case_id=case.id,
                fact_type="missing_evidence",
                normalized_value={"note": "span id not present"},
                source="fact_registry",
                evidence_span_ids=[str(missing_span_id)],
                legacy_source={},
            )
            session.add_all(
                [fact_id_match, fact_quote_exact, fact_quote_ambiguous, fact_missing_id]
            )
            await session.commit()

            summary: dict[str, Any] = {
                "db_path": str(db_path),
                "case_id": str(case.id),
                "case_number": case.case_number,
                "counts": {
                    "cases": 1,
                    "spans": 4,
                    "facts": 4,
                    "facts_with_evidence_span_ids": 2,
                    "facts_with_quote_only": 2,
                },
                "facts": {
                    "id_match": {
                        "fact_id": str(fact_id_match.id),
                        "expected_backfill": "linked_id_match",
                        "span_id": str(span_a.id),
                    },
                    "quote_exact": {
                        "fact_id": str(fact_quote_exact.id),
                        "expected_backfill": "linked_exact",
                        "span_id": str(span_b.id),
                    },
                    "quote_ambiguous": {
                        "fact_id": str(fact_quote_ambiguous.id),
                        "expected_backfill": "ambiguous_quote_match",
                        "candidate_span_ids": [str(span_c.id), str(span_d.id)],
                    },
                    "missing_span_id": {
                        "fact_id": str(fact_missing_id.id),
                        "expected_backfill": "unresolved_span_ids",
                        "missing_span_id": str(missing_span_id),
                    },
                },
            }
        return summary
    finally:
        await manager.__aexit__(None, None, None)


def main(argv: list[str]) -> int:
    args = _parse_args(argv)
    if args.db_path is None:
        fd, name = tempfile.mkstemp(prefix="phase2b_stand_", suffix=".db")
        # Закрываем дескриптор; файл будет перезаписан seed_phase2b_stand.
        Path(name).unlink(missing_ok=True)
        try:
            import os

            os.close(fd)
        except OSError:
            pass
        db_path = Path(name)
        force = True
    else:
        db_path = args.db_path
        force = bool(args.force)

    summary = asyncio.run(seed_phase2b_stand(db_path, force=force))
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
