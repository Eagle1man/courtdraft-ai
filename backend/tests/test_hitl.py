"""HITL: проект не создаётся без подтверждения человека."""

from __future__ import annotations

from typing import Any

import pytest

from app.hitl.graph import HitlService

CASE_ID = "12345678-1234-5678-1234-567812345678"


def _service(calls: list[dict[str, Any]], *, fail: bool = False) -> HitlService:
    async def generate(case_id: Any, **kwargs: Any) -> dict[str, Any]:
        calls.append({"case_id": case_id, **kwargs})
        if fail:
            raise RuntimeError("секретные данные дела")
        return {"draft_id": "draft-1", "text": "Проект решения"}

    return HitlService(generate)


class TestPause:
    async def test_start_does_not_generate(self) -> None:
        calls: list[dict[str, Any]] = []
        run = await _service(calls).start(case_id=CASE_ID)
        assert calls == []
        assert run["stage"] == "awaiting_approval"
        assert run["checkpoint_id"] == run["run_id"]
        assert "Дело" in run["summary"]

    async def test_status_matches_start(self) -> None:
        service = _service([])
        run = await service.start(case_id=CASE_ID, actor="Иванов")
        status = await service.status(run["run_id"])
        assert status["stage"] == "awaiting_approval"
        assert status["actor"] == "Иванов"


class TestDecision:
    async def test_approve_runs_generation_once(self) -> None:
        calls: list[dict[str, Any]] = []
        service = _service(calls)
        run = await service.start(case_id=CASE_ID)
        done = await service.approve(run["run_id"], actor="Петров")

        assert len(calls) == 1
        assert str(calls[0]["case_id"]) == CASE_ID
        assert calls[0]["actor"] == "Петров"
        assert done["stage"] == "completed"
        assert done["result"]["draft_id"] == "draft-1"
        assert done["approved"] is True

    async def test_reject_never_generates(self) -> None:
        calls: list[dict[str, Any]] = []
        service = _service(calls)
        run = await service.start(case_id=CASE_ID)
        done = await service.reject(run["run_id"])

        assert calls == []
        assert done["stage"] == "rejected"
        assert done["approved"] is False
        assert "подтверждение" in done["error"]

    async def test_second_decision_is_refused(self) -> None:
        service = _service([])
        run = await service.start(case_id=CASE_ID)
        await service.reject(run["run_id"])
        with pytest.raises(ValueError, match="уже завершён"):
            await service.approve(run["run_id"])

    async def test_unknown_run_is_refused(self) -> None:
        with pytest.raises(LookupError):
            await _service([]).status("нет-такого")

    async def test_generation_error_does_not_leak_text(self) -> None:
        service = _service([], fail=True)
        run = await service.start(case_id=CASE_ID)
        done = await service.approve(run["run_id"])
        assert done["stage"] == "failed"
        assert "секретные данные" not in str(done["error"])
        assert "generation_failed" in done["error"]
