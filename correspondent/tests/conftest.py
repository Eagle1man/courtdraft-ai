"""Фикстуры тестов: временная база с созданной схемой."""

from __future__ import annotations

from pathlib import Path

import pytest

from db import init_db


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    """Файл SQLite со схемой из раздела 8 (в памяти нельзя: пул даёт отдельные базы)."""
    path = tmp_path / "correspondent.sqlite3"
    init_db(path)
    return path
