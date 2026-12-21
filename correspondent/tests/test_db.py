"""Схема SQLite: полнота, идемпотентность, внешние ключи."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from db import TABLES, connect, init_db, list_tables


def test_init_db_creates_all_tables(tmp_path: Path) -> None:
    path = init_db(tmp_path / "nested" / "correspondent.sqlite3")
    assert path.is_file()
    with connect(path) as connection:
        assert list_tables(connection) == set(TABLES)


def test_init_db_is_idempotent(tmp_path: Path) -> None:
    path = tmp_path / "correspondent.sqlite3"
    init_db(path)
    init_db(path)
    with connect(path) as connection:
        assert len(list_tables(connection)) == len(TABLES)


def test_foreign_keys_are_enforced(tmp_path: Path) -> None:
    path = init_db(tmp_path / "correspondent.sqlite3")
    with pytest.raises(sqlite3.IntegrityError), connect(path) as connection:
        connection.execute(
            "INSERT INTO norm_editions (norm_id, anchor_hash) VALUES (999, 'deadbeef')"
        )


def test_unique_content_hash_in_docs(tmp_path: Path) -> None:
    path = init_db(tmp_path / "correspondent.sqlite3")
    with pytest.raises(sqlite3.IntegrityError), connect(path) as connection:
        connection.execute(
            "INSERT INTO docs (source_url, content_hash) VALUES ('https://a', 'hash')"
        )
        connection.execute(
            "INSERT INTO docs (source_url, content_hash) VALUES ('https://b', 'hash')"
        )
