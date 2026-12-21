"""SQLite-хранилище контура Б: схема из раздела 8 спецификации.

Почему SQLite: контур Б — одна машина с ночным циклом, очередь и реестр
версий не требуют сервера. Схема намеренно совпадает с разделом 8: её
синхронизирует контур А, и расхождение имён колонок сломало бы импорт.

Типы ``DATE``/``TIMESTAMP`` в SQLite — только «аффинити»: даты и время
хранятся строками ISO 8601 в UTC. Порядок прогонов дифа определяется
``rowid``, а не ``started_at``: у SQLite точность времени — до секунды,
и два прогона в одну секунду иначе не упорядочить.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

SCHEMA_VERSION = 1

TABLES: tuple[str, ...] = (
    "norms",
    "norm_editions",
    "task_queue",
    "docs",
    "seen_urls",
    "events",
    "diff_log",
)

# Раздел 8. Индексы добавлены по фактическим запросам ночного цикла:
# выборка текущей редакции нормы, выборка заданий по состоянию, журнал по run_id.
_SCHEMA = """
CREATE TABLE IF NOT EXISTS norms (
  norm_id INTEGER PRIMARY KEY,
  ref TEXT NOT NULL UNIQUE,
  code TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'active'
);

CREATE TABLE IF NOT EXISTS norm_editions (
  edition_id INTEGER PRIMARY KEY,
  norm_id INTEGER NOT NULL REFERENCES norms(norm_id),
  in_force_from DATE,
  published_date DATE,
  anchor_hash TEXT NOT NULL,
  source_url TEXT,
  captured_at TIMESTAMP,
  status TEXT NOT NULL DEFAULT 'superseded'
);

CREATE INDEX IF NOT EXISTS idx_norm_editions_norm
  ON norm_editions (norm_id, status);

CREATE TABLE IF NOT EXISTS task_queue (
  task_id TEXT PRIMARY KEY,
  package_id TEXT,
  payload_json TEXT NOT NULL,
  state TEXT NOT NULL DEFAULT 'queued',
  attempts INTEGER DEFAULT 0,
  created_at TIMESTAMP,
  expires_at TIMESTAMP,
  finished_at TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_task_queue_state
  ON task_queue (state, expires_at, created_at);

CREATE TABLE IF NOT EXISTS docs (
  doc_id INTEGER PRIMARY KEY,
  task_id TEXT REFERENCES task_queue(task_id),
  source_domain TEXT,
  source_url TEXT UNIQUE,
  doc_kind TEXT,
  fetched_at TIMESTAMP,
  mime_type TEXT,
  size_bytes INTEGER,
  raw_path TEXT,
  norm_path TEXT,
  trust TEXT,
  requisites_json TEXT,
  content_hash TEXT UNIQUE,
  state TEXT NOT NULL DEFAULT 'new'
);

CREATE TABLE IF NOT EXISTS seen_urls (
  url_hash TEXT PRIMARY KEY,
  etag TEXT,
  last_modified TEXT,
  last_seen TIMESTAMP
);

CREATE TABLE IF NOT EXISTS events (
  event_id INTEGER PRIMARY KEY,
  run_id TEXT,
  ts TIMESTAMP,
  kind TEXT,
  detail_json TEXT
);

CREATE INDEX IF NOT EXISTS idx_events_run ON events (run_id, event_id);

CREATE TABLE IF NOT EXISTS diff_log (
  run_id TEXT PRIMARY KEY,
  prev_run_hash TEXT,
  run_hash TEXT,
  started_at TIMESTAMP,
  finished_at TIMESTAMP,
  changed_norms_json TEXT,
  errors_json TEXT
);
"""


def utc_now() -> datetime:
    """Текущий момент в UTC с часовым поясом."""
    return datetime.now(UTC)


def to_iso(moment: datetime) -> str:
    """Осознанное время → строка ISO 8601 в UTC (сравнима лексикографически)."""
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise ValueError("время должно содержать часовой пояс")
    return moment.astimezone(UTC).isoformat(timespec="seconds")


def from_iso(value: str) -> datetime:
    """Строка ISO 8601 → время с часовым поясом. Наивное считается UTC."""
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed


def init_db(path: str | Path) -> Path:
    """Создать схему, если её ещё нет. Идемпотентна."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(target)
    try:
        connection.executescript(_SCHEMA)
        connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        connection.commit()
    finally:
        connection.close()
    return target


@contextmanager
def connect(path: str | Path) -> Iterator[sqlite3.Connection]:
    """Соединение с включёнными внешними ключами; коммит при выходе без ошибки.

    ``PRAGMA foreign_keys`` действует на соединение, а не на базу, поэтому
    включается здесь: без него SQLite молча игнорирует ``REFERENCES``.
    """
    connection = sqlite3.connect(Path(path))
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        yield connection
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    finally:
        connection.close()


def list_tables(connection: sqlite3.Connection) -> set[str]:
    """Имена таблиц базы (для проверок целостности при старте)."""
    rows = connection.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    return {str(row["name"]) for row in rows}


def check_clock_drift(moment: datetime, *, tolerance: timedelta = timedelta(minutes=5)) -> bool:
    """Часы не сбиты? Раздел 18: диф с неверным временем опасен для реестра.

    Проверка локальная: сравниваем переданное «сетевое» время с системным.
    """
    if moment.tzinfo is None:
        raise ValueError("время должно содержать часовой пояс")
    return abs(utc_now() - moment.astimezone(UTC)) <= tolerance
