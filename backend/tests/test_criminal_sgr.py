"""SGR-контракты уголовного оркестратора."""

from __future__ import annotations

import asyncio

import pytest

from app.config import Settings
from app.criminal.agent import run_analysis
from app.criminal.sgr import (
    ORDER,
    StepName,
    StepRecord,
    make_step,
    validate_sequence,
)
from app.criminal.vault import CaseVault
from app.verification.laws import LawRegistry


class TestStepContracts:
    def test_allowed_tools(self) -> None:
        step = make_step(StepName.MASK, tools=("vault.mask",))
        assert step.order == 5
        assert step.source_verified is False

    def test_unknown_tool_rejected(self) -> None:
        with pytest.raises(ValueError, match="не может вызвать"):
            make_step(StepName.MASK, tools=("cloud.call",))

    def test_valid_sequence(self) -> None:
        steps = [make_step(name) for name in ORDER]
        assert validate_sequence(steps) == []

    def test_wrong_order_rejected(self) -> None:
        steps = [make_step(name) for name in (StepName.MASK, StepName.INVENTORY)]
        assert any("порядок" in item for item in validate_sequence(steps))

    def test_step_limit(self) -> None:
        steps = [make_step(name) for name in ORDER] + [
            StepRecord(name=StepName.CLOUD_OPTIONAL, order=6)
        ]
        assert any("лимит шагов" in item for item in validate_sequence(steps))


class TestOrchestrator:
    def test_run_analysis_logs_sgr_steps(self) -> None:
        async def run() -> list[str]:
            source = "Материалы от 15.03.2024. Указано ст. 75 УПК РФ. Защитник не участвовал."
            result = await run_analysis(
                case_id="case-1",
                texts={"doc-1": source},
                vault=CaseVault.build("case-1", [source]),
                settings=Settings(),
                registry=LawRegistry(),
            )
            steps = list(result.sgr_steps_view())
            assert validate_sequence(steps) == []
            return [item.name.value for item in steps]

        assert asyncio.run(run()) == [name.value for name in ORDER]
