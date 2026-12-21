"""DurableStore: только SQLite-файл, DSN PostgreSQL отклоняется явно."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.harnesses.durable import DurableStore


def test_durable_store_rejects_postgres_dsn(tmp_path: Path) -> None:
    for dsn in (
        "postgresql://user:pass@localhost:5432/courtdraft",
        "postgres://user:pass@localhost:5432/courtdraft",
    ):
        with pytest.raises(ValueError, match="SQLite"):
            DurableStore(dsn)
    # Файл с именем DSN не должен создаваться.
    assert not (tmp_path / "postgresql:").exists()


def test_durable_store_initializes_sqlite_file(tmp_path: Path) -> None:
    db_path = tmp_path / "state.sqlite3"
    store = DurableStore(db_path)
    assert store.db_path == db_path
    assert db_path.is_file()
