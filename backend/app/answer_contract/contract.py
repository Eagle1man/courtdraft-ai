"""Типизированный контракт утверждения.

Разделяем юридический источник (норму) и оперативный факт (из материалов
дела). Утверждение без цитаты или без явного abstain — дефект контракта,
а не стилистическая проблема.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class AssertionKind(StrEnum):
    LEGAL_SOURCE = "legal_source"
    OPERATIVE_FACT = "operative_fact"
    DERIVED = "derived"
    PROCEDURAL = "procedural"
    HUMAN_INPUT = "human_input"


class AbstainReason(StrEnum):
    NO_CITATION = "NO_CITATION"
    QUOTE_ABSENT = "QUOTE_ABSENT"
    AMOUNT_INVALID = "AMOUNT_INVALID"
    DATE_INVALID = "DATE_INVALID"
    LAW_NOT_FOUND = "LAW_NOT_FOUND"
    CHECKPOINT_PENDING = "CHECKPOINT_PENDING"


class ContractStatus(StrEnum):
    PENDING = "pending"
    PASSED = "passed"
    FAILED = "failed"
    ABSTAINED = "abstained"


class AnswerContract(BaseModel):
    model_config = ConfigDict(frozen=True)

    answer_id: str
    profile: Literal["civil", "criminal"]
    assertion: str
    kind: AssertionKind
    #: Уже готовые строки вида "[Файл: ..., стр. N]" или "[Норма: ст. 395 ГК РФ]".
    citations: tuple[str, ...] = ()
    abstain: bool = False
    abstain_reasons: tuple[AbstainReason, ...] = ()
    status: ContractStatus = ContractStatus.PENDING
    checkpoint_id: str = ""

    @model_validator(mode="after")
    def _citation_or_abstain(self) -> AnswerContract:
        if self.abstain and not self.abstain_reasons:
            raise ValueError("при abstain нужна причина")
        if not self.abstain and not self.citations and self.kind is not AssertionKind.DERIVED:
            raise ValueError("утверждение без источника")
        if self.kind is AssertionKind.HUMAN_INPUT and not self.checkpoint_id:
            raise ValueError("решение человека без чекпоинта")
        return self

    @property
    def generatable(self) -> bool:
        return self.status is ContractStatus.PASSED and not self.abstain


class AnswerContractSet(BaseModel):
    """Узкий интерфейс отдачи фактов в генератор."""

    run_id: str
    case_id: str
    profile: Literal["civil", "criminal"]
    contracts: list[AnswerContract] = Field(default_factory=list)

    @property
    def blocking(self) -> list[AnswerContract]:
        return [
            item for item in self.contracts
            if item.status is not ContractStatus.PASSED or item.abstain
        ]

    @property
    def ready_to_generate(self) -> bool:
        return not self.blocking

    def prompt_context(self) -> str:
        """Только прошедшие проверку утверждения."""
        lines: list[str] = []
        for item in self.contracts:
            if not item.generatable:
                continue
            source = " ".join(item.citations) or "[проверено кодом]"
            lines.append(f"- {item.assertion} {source}")
        return "\n".join(lines)
