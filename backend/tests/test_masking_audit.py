"""Аудит PII включает файловые хранилища дела и не выдаёт сырые значения."""

from __future__ import annotations

import json
from pathlib import Path
from uuid import uuid4

import pytest_asyncio
from docx import Document
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.db.session import create_all, create_engine_and_session, drop_all
from app.masking.audit import audit_case

RAW_NAME = "Воронцова Мария Андреевна"
RAW_RPO = "10900000001234"


@pytest_asyncio.fixture
async def session(tmp_path: Path):
    settings = Settings(database_url=f"sqlite+aiosqlite:///{(tmp_path / 'audit.db').as_posix()}")
    manager = create_engine_and_session(settings)
    engine, _ = await manager.__aenter__()
    await create_all(engine)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as db_session:
        yield db_session
    await drop_all(engine)
    await manager.__aexit__(None, None, None)


def _write_docx(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    document = Document()
    document.add_paragraph(text)
    document.save(path)


async def test_audit_checks_originals_without_exposing_raw_values(
    session: AsyncSession, tmp_path: Path
) -> None:
    case_id = uuid4()
    original = tmp_path / "originals" / str(case_id) / "card.docx"
    _write_docx(original, f"{RAW_NAME}, РПО {RAW_RPO}")

    report = await audit_case(
        session,
        case_id,
        secret="audit-secret",
        storage_dir=tmp_path,
        settings=Settings(_env_file=None, storage_dir=str(tmp_path)),
    )
    payload = json.dumps(report.as_dict(), ensure_ascii=False)

    assert report.clean is False
    assert report.checked_fields >= 2
    assert {item.category for item in report.findings} >= {"person", "rpo"}
    assert all(
        item.location["entity"] == "original_file"
        and item.location["storage"] == "originals"
        for item in report.findings
    )
    assert RAW_NAME not in payload
    assert RAW_RPO not in payload
    assert original.name not in payload


async def test_unreadable_original_is_not_reported_as_clean(
    session: AsyncSession, tmp_path: Path
) -> None:
    case_id = uuid4()
    empty = tmp_path / "documents" / str(case_id) / "empty.txt"
    empty.parent.mkdir(parents=True, exist_ok=True)
    empty.write_bytes(b"")

    report = await audit_case(
        session,
        case_id,
        secret="audit-secret",
        storage_dir=tmp_path,
        settings=Settings(_env_file=None, storage_dir=str(tmp_path)),
    )

    assert report.clean is False
    assert any(item.category == "unaudited_file" for item in report.findings)


async def test_masked_original_with_placeholders_can_be_clean(
    session: AsyncSession, tmp_path: Path
) -> None:
    case_id = uuid4()
    original = tmp_path / "originals" / str(case_id) / "masked.docx"
    _write_docx(original, "<ФИО1>, РПО <РПО1>")

    report = await audit_case(
        session,
        case_id,
        secret="audit-secret",
        storage_dir=tmp_path,
        settings=Settings(_env_file=None, storage_dir=str(tmp_path)),
    )

    assert report.clean is True
    assert report.findings == ()
