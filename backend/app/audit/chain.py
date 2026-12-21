"""Append-only аудит: кто, что, когда.

Файл открывается только на добавление; каждая запись содержит хеш
предыдущей. Подмена или удаление строки ломает цепочку и обнаруживается
`verify()`. В файл пишутся только идентификаторы и статусы — никогда
текст документа.
"""

from __future__ import annotations

import hashlib
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

GENESIS = "0" * 64


def _canonical(record: dict[str, Any]) -> bytes:
    return json.dumps(
        record,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")


def _last(path: Path) -> tuple[int, str]:
    if not path.exists():
        return 0, GENESIS
    last: dict[str, Any] | None = None
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                last = json.loads(line)
    if last is None:
        return 0, GENESIS
    return int(last.get("seq", 0)), str(last.get("hash", GENESIS))


def append(
    path: Path,
    *,
    actor: str,
    role: str,
    action: str,
    status: int,
    case_id: str = "",
    run_id: str = "",
) -> dict[str, Any]:
    """Добавить запись и вернуть её же (для тестов и ответа API)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    seq, previous = _last(path)
    record: dict[str, Any] = {
        "seq": seq + 1,
        "ts": datetime.now(UTC).isoformat(timespec="seconds"),
        "actor": str(actor)[:150],
        "role": str(role)[:40],
        "action": str(action)[:80],
        "case_id": str(case_id)[:100],
        "run_id": str(run_id)[:80],
        "status": int(status),
        "prev_hash": previous,
    }
    record["hash"] = hashlib.sha256(_canonical(record)).hexdigest()
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    return record


def read_all(path: Path, *, limit: int = 200) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                rows.append(json.loads(line))
    return rows[-limit:]


def verify(path: Path) -> dict[str, Any]:
    """Проверить целостность цепочки, не останавливая чтение при разрыве."""
    rows = read_all(path, limit=100000)
    previous = GENESIS
    expected_seq = 1
    for index, row in enumerate(rows):
        body = {key: value for key, value in row.items() if key != "hash"}
        calc = hashlib.sha256(_canonical(body)).hexdigest()
        if (
            row.get("prev_hash") != previous
            or row.get("hash") != calc
            or row.get("seq") != expected_seq
        ):
            return {"ok": False, "checked": index, "broken_at": index}
        previous = str(row["hash"])
        expected_seq += 1
    return {"ok": True, "checked": len(rows), "broken_at": None}
