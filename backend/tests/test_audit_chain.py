"""Append-only аудит: хэш-цепочка и обнаружение подмены."""

from __future__ import annotations

import json
from pathlib import Path

from app.audit.chain import append, read_all, verify


class TestAuditChain:
    def test_three_records_form_valid_chain(self, tmp_path: Path) -> None:
        path = tmp_path / "audit.jsonl"
        for index in range(3):
            record = append(
                path,
                actor="судья",
                role="lawyer",
                action="agents.run",
                status=201,
                case_id=f"case-{index}",
            )
            assert len(record["hash"]) == 64
        result = verify(path)
        assert result == {"ok": True, "checked": 3, "broken_at": None}
        assert [item["seq"] for item in read_all(path)] == [1, 2, 3]

    def test_middle_line_tamper_detected(self, tmp_path: Path) -> None:
        path = tmp_path / "audit.jsonl"
        for _ in range(3):
            append(path, actor="a", role="admin", action="x", status=200)

        lines = path.read_text(encoding="utf-8").splitlines()
        altered = json.loads(lines[1])
        altered["status"] = 999
        lines[1] = json.dumps(altered, sort_keys=True)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")

        result = verify(path)
        assert result["ok"] is False
        assert result["broken_at"] == 1

    def test_no_document_text_in_audit(self, tmp_path: Path) -> None:
        path = tmp_path / "audit.jsonl"
        append(
            path,
            actor="a",
            role="viewer",
            action="search",
            status=200,
            case_id="2-1/2026",
        )
        assert "Истец просит" not in path.read_text(encoding="utf-8")
