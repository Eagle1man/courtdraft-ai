"""Тесты backfill_evidence_links: dry-run/apply/идемпотентность/ambiguous."""

from __future__ import annotations

import importlib.util
import sys
import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import func, select

from app.config import Settings
from app.db.session import create_all, create_engine_and_session
from app.models.entities import (
    Case,
    CaseAmountEvidenceLink,
    CaseAmountItem,
    CaseEvidenceSpan,
    CaseFact,
    CaseFactEvidenceLink,
)


def _load_backfill_module():
    root = Path(__file__).resolve().parents[2]
    script_path = root / "scripts" / "backfill_evidence_links.py"
    spec = importlib.util.spec_from_file_location("backfill_evidence_links", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


backfill = _load_backfill_module()


def _settings_for(url: str) -> Settings:
    return Settings(database_url=url)


@pytest_asyncio.fixture
async def db_url(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[str]:
    db_file = tmp_path / "backfill_links.db"
    url = f"sqlite+aiosqlite:///{db_file.as_posix()}"
    manager = create_engine_and_session(_settings_for(url))
    eng, _ = await manager.__aenter__()
    try:
        await create_all(eng)
    finally:
        await manager.__aexit__(None, None, None)

    # Скрипт читает настройки через Settings()/.env; указываем тестовую БД.
    monkeypatch.setenv("DATABASE_URL", url)
    yield url




async def _count_links(url: str) -> int:
    manager = create_engine_and_session(_settings_for(url))
    _, factory = await manager.__aenter__()
    try:
        async with factory() as session:
            count = await session.execute(select(func.count()).select_from(CaseFactEvidenceLink))
            return int(count.scalar_one())
    finally:
        await manager.__aexit__(None, None, None)


async def _count_amount_links(url: str) -> int:
    manager = create_engine_and_session(_settings_for(url))
    _, factory = await manager.__aenter__()
    try:
        async with factory() as session:
            count = await session.execute(
                select(func.count()).select_from(CaseAmountEvidenceLink)
            )
            return int(count.scalar_one())
    finally:
        await manager.__aexit__(None, None, None)


async def _seed_case_with_id_fact(url: str) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    manager = create_engine_and_session(_settings_for(url))
    _, factory = await manager.__aenter__()
    try:
        async with factory() as session:
            case = Case(case_number="A-1", court_name="Суд", case_type="civil")
            session.add(case)
            await session.flush()
            span = CaseEvidenceSpan(case_id=case.id, quote="Договор подписан 01.02.2024", source_ref="doc1")
            session.add(span)
            await session.flush()
            fact = CaseFact(
                case_id=case.id,
                fact_type="contract_date",
                normalized_value={"date": "2024-02-01"},
                source="fact_registry",
                evidence_span_ids=[str(span.id)],
                legacy_source={"quote": "Договор подписан 01.02.2024"},
            )
            session.add(fact)
            await session.commit()
            return case.id, fact.id, span.id
    finally:
        await manager.__aexit__(None, None, None)


async def _seed_case_with_ambiguous_quote(url: str) -> uuid.UUID:
    manager = create_engine_and_session(_settings_for(url))
    _, factory = await manager.__aenter__()
    try:
        async with factory() as session:
            case = Case(case_number="A-2", court_name="Суд", case_type="civil")
            session.add(case)
            await session.flush()
            span1 = CaseEvidenceSpan(case_id=case.id, quote="Оплата произведена", source_ref="d1")
            span2 = CaseEvidenceSpan(case_id=case.id, quote="Оплата произведена", source_ref="d2")
            session.add_all([span1, span2])
            await session.flush()
            fact = CaseFact(
                case_id=case.id,
                fact_type="payment",
                normalized_value={"text": "paid"},
                source="fact_registry",
                evidence_span_ids=[],
                legacy_source={"quote": "Оплата произведена"},
            )
            session.add(fact)
            await session.commit()
            return case.id
    finally:
        await manager.__aexit__(None, None, None)


async def _seed_case_with_amount_id(
    url: str, *, legal_basis: dict | None = None, metadata: dict | None = None
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    manager = create_engine_and_session(_settings_for(url))
    _, factory = await manager.__aenter__()
    try:
        async with factory() as session:
            case = Case(case_number="A-10", court_name="Суд", case_type="civil")
            session.add(case)
            await session.flush()
            span = CaseEvidenceSpan(
                case_id=case.id, quote="Сумма задолженности 10000 руб.", source_ref="doc-amt"
            )
            session.add(span)
            await session.flush()
            amount = CaseAmountItem(
                case_id=case.id,
                value_minor_units=1_000_000,
                currency="RUB",
                amount_type="debt",
                evidence_span_ids=[str(span.id)],
                legal_basis=legal_basis or {},
                metadata_json=metadata or {},
            )
            session.add(amount)
            await session.commit()
            return case.id, amount.id, span.id
    finally:
        await manager.__aexit__(None, None, None)


async def _seed_case_with_ambiguous_amount_quote(url: str) -> uuid.UUID:
    manager = create_engine_and_session(_settings_for(url))
    _, factory = await manager.__aenter__()
    try:
        async with factory() as session:
            case = Case(case_number="A-11", court_name="Суд", case_type="civil")
            session.add(case)
            await session.flush()
            span1 = CaseEvidenceSpan(case_id=case.id, quote="Сумма 5000 рублей", source_ref="d1")
            span2 = CaseEvidenceSpan(case_id=case.id, quote="Сумма 5000 рублей", source_ref="d2")
            session.add_all([span1, span2])
            await session.flush()
            amount = CaseAmountItem(
                case_id=case.id,
                value_minor_units=500_000,
                currency="RUB",
                amount_type="penalty",
                evidence_span_ids=[],
                legal_basis={"quote": "Сумма 5000 рублей"},
                metadata_json={},
            )
            session.add(amount)
            await session.commit()
            return case.id
    finally:
        await manager.__aexit__(None, None, None)


async def _seed_case_with_amount_legal_basis_quote(url: str) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    manager = create_engine_and_session(_settings_for(url))
    _, factory = await manager.__aenter__()
    try:
        async with factory() as session:
            case = Case(case_number="A-12", court_name="Суд", case_type="civil")
            session.add(case)
            await session.flush()
            span = CaseEvidenceSpan(
                case_id=case.id,
                quote="Пени рассчитаны в размере 2500 рублей",
                source_ref="doc-amt2",
            )
            session.add(span)
            await session.flush()
            amount = CaseAmountItem(
                case_id=case.id,
                value_minor_units=250_000,
                currency="RUB",
                amount_type="penalty",
                evidence_span_ids=[],
                legal_basis={"quote": "Пени рассчитаны в размере 2500 рублей"},
                metadata_json={},
            )
            session.add(amount)
            await session.commit()
            return case.id, amount.id, span.id
    finally:
        await manager.__aexit__(None, None, None)


class TestBackfillEvidenceLinks:
    async def test_dry_run_does_not_write(self, db_url: str) -> None:
        case_id, _fact_id, _span_id = await _seed_case_with_id_fact(db_url)

        code = await backfill.main_async(["--dry-run", "--case-id", str(case_id), "--limit", "10"])

        assert code == 0
        assert await _count_links(db_url) == 0

    async def test_apply_writes_links(self, db_url: str) -> None:
        case_id, fact_id, span_id = await _seed_case_with_id_fact(db_url)

        code = await backfill.main_async(["--apply", "--case-id", str(case_id), "--limit", "10"])

        assert code == 0
        assert await _count_links(db_url) == 1

        manager = create_engine_and_session(_settings_for(db_url))
        _, factory = await manager.__aenter__()
        try:
            async with factory() as session:
                links = list(
                    (
                        await session.execute(
                            select(CaseFactEvidenceLink).where(CaseFactEvidenceLink.case_id == case_id)
                        )
                    )
                    .scalars()
                    .all()
                )
                assert len(links) == 1
                link = links[0]
                assert link.fact_id == fact_id
                assert link.evidence_span_id == span_id
                assert link.link_role == "supports"
                assert link.quote_match_status == "id_match"
        finally:
            await manager.__aexit__(None, None, None)

    async def test_apply_is_idempotent(self, db_url: str) -> None:
        case_id, _fact_id, _span_id = await _seed_case_with_id_fact(db_url)

        code1 = await backfill.main_async(["--apply", "--case-id", str(case_id), "--limit", "10"])
        code2 = await backfill.main_async(["--apply", "--case-id", str(case_id), "--limit", "10"])

        assert code1 == 0
        assert code2 == 0
        assert await _count_links(db_url) == 1

    async def test_ambiguous_quote_is_skipped(self, db_url: str) -> None:
        case_id = await _seed_case_with_ambiguous_quote(db_url)

        code = await backfill.main_async(["--apply", "--case-id", str(case_id), "--limit", "10"])

        assert code == 0
        assert await _count_links(db_url) == 0


class TestBackfillAmountEvidenceLinks:
    async def test_amount_dry_run_does_not_write(self, db_url: str) -> None:
        case_id, _amount_id, _span_id = await _seed_case_with_amount_id(db_url)

        code = await backfill.main_async(
            ["--dry-run", "--include-amounts", "--case-id", str(case_id), "--limit", "10"]
        )

        assert code == 0
        assert await _count_amount_links(db_url) == 0

    async def test_amount_apply_writes_links(self, db_url: str) -> None:
        case_id, amount_id, span_id = await _seed_case_with_amount_id(db_url)

        code = await backfill.main_async(
            ["--apply", "--include-amounts", "--case-id", str(case_id), "--limit", "10"]
        )

        assert code == 0
        assert await _count_amount_links(db_url) == 1

        manager = create_engine_and_session(_settings_for(db_url))
        _, factory = await manager.__aenter__()
        try:
            async with factory() as session:
                links = list(
                    (
                        await session.execute(
                            select(CaseAmountEvidenceLink).where(
                                CaseAmountEvidenceLink.case_id == case_id
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                assert len(links) == 1
                link = links[0]
                assert link.amount_item_id == amount_id
                assert link.evidence_span_id == span_id
                assert link.link_role == "supports"
                assert link.quote_match_status == "id_match"
        finally:
            await manager.__aexit__(None, None, None)

    async def test_amount_apply_is_idempotent(self, db_url: str) -> None:
        case_id, _amount_id, _span_id = await _seed_case_with_amount_id(db_url)

        code1 = await backfill.main_async(
            ["--apply", "--include-amounts", "--case-id", str(case_id), "--limit", "10"]
        )
        code2 = await backfill.main_async(
            ["--apply", "--include-amounts", "--case-id", str(case_id), "--limit", "10"]
        )

        assert code1 == 0
        assert code2 == 0
        assert await _count_amount_links(db_url) == 1

    async def test_amount_ambiguous_quote_is_skipped(self, db_url: str) -> None:
        case_id = await _seed_case_with_ambiguous_amount_quote(db_url)

        code = await backfill.main_async(
            ["--apply", "--include-amounts", "--case-id", str(case_id), "--limit", "10"]
        )

        assert code == 0
        assert await _count_amount_links(db_url) == 0

    async def test_amount_legal_basis_quote_fallback_applies(self, db_url: str) -> None:
        case_id, amount_id, span_id = await _seed_case_with_amount_legal_basis_quote(db_url)

        code = await backfill.main_async(
            ["--apply", "--include-amounts", "--case-id", str(case_id), "--limit", "10"]
        )

        assert code == 0
        assert await _count_amount_links(db_url) == 1

        manager = create_engine_and_session(_settings_for(db_url))
        _, factory = await manager.__aenter__()
        try:
            async with factory() as session:
                link = (
                    await session.execute(
                        select(CaseAmountEvidenceLink).where(
                            CaseAmountEvidenceLink.case_id == case_id
                        )
                    )
                ).scalar_one()
                assert link.amount_item_id == amount_id
                assert link.evidence_span_id == span_id
                assert link.quote_match_status in {"exact", "normalized"}
        finally:
            await manager.__aexit__(None, None, None)

    async def test_amounts_not_processed_without_flag(self, db_url: str) -> None:
        case_id, _amount_id, _span_id = await _seed_case_with_amount_id(db_url)

        code = await backfill.main_async(["--apply", "--case-id", str(case_id), "--limit", "10"])

        assert code == 0
        assert await _count_amount_links(db_url) == 0
