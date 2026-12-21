"""Схемы для конструктора искового заявления (без генерации моделью)."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ClaimPartyIn(BaseModel):
    role: str = Field(
        default="",
        max_length=40,
        description="plaintiff|defendant|third_party|representative",
    )
    kind: str = Field(default="person", max_length=20, description="person|org")
    name: str = Field(default="", max_length=500)
    address: str = Field(default="", max_length=1000)
    identifiers: str = Field(default="", max_length=500)
    representative: str = Field(default="", max_length=500)

    model_config = ConfigDict(extra="allow")


class ClaimDemandIn(BaseModel):
    kind: str = Field(default="other", max_length=40)
    amount: Any = None
    currency: str = Field(default="RUB", max_length=10)
    description: str = Field(default="", max_length=2000)
    period_from: str | None = Field(default=None, max_length=32)
    period_to: str | None = Field(default=None, max_length=32)
    basis: str = Field(default="", max_length=1000)

    model_config = ConfigDict(extra="allow")


class ClaimFactIn(BaseModel):
    date: str | None = Field(default=None, max_length=32)
    text: str = Field(default="", max_length=5000)
    source_document: str | None = Field(default=None, max_length=500)

    model_config = ConfigDict(extra="allow")


class ClaimContractIn(BaseModel):
    number: str = Field(default="", max_length=200)
    date: str | None = Field(default=None, max_length=32)
    subject: str = Field(default="", max_length=1000)
    amount: Any = None

    model_config = ConfigDict(extra="allow")


class ClaimPretrialIn(BaseModel):
    required: bool | None = None
    sent: bool | None = None
    date: str | None = Field(default=None, max_length=32)
    response: str = Field(default="", max_length=2000)
    document: str = Field(default="", max_length=500)

    model_config = ConfigDict(extra="allow")


class ClaimAttachmentIn(BaseModel):
    name: str = Field(default="", max_length=500)
    document_id: str | None = Field(default=None, max_length=100)
    copies: int | None = Field(default=None, ge=0, le=1000)

    model_config = ConfigDict(extra="allow")


class ClaimBuildIn(BaseModel):
    """Вход для конструктора иска (ст. 131/132 ГПК РФ)."""

    court_level: str = Field(default="", max_length=40, description="magistrate|district|unknown")
    court_name: str = Field(default="", max_length=300)
    court_address: str = Field(default="", max_length=500)
    category: str = Field(
        default="",
        max_length=60,
        description="loan|housing|contract_work|consumer|other",
    )

    plaintiff: ClaimPartyIn = Field(default_factory=ClaimPartyIn)
    defendant: ClaimPartyIn = Field(default_factory=ClaimPartyIn)
    third_parties: list[ClaimPartyIn] = Field(default_factory=list)

    demands: list[ClaimDemandIn] = Field(default_factory=list)
    facts: list[ClaimFactIn] = Field(default_factory=list)
    contract: ClaimContractIn = Field(default_factory=ClaimContractIn)
    pretrial: ClaimPretrialIn = Field(default_factory=ClaimPretrialIn)
    attachments: list[ClaimAttachmentIn] = Field(default_factory=list)

    limitation_start_date: str | None = Field(default=None, max_length=32)
    filing_date: str | None = Field(default=None, max_length=32)
    notes: str = Field(default="", max_length=4000)

    model_config = ConfigDict(extra="allow")


class ClaimBuildOut(BaseModel):
    """Результат конструктора: скелет, расчёты и проверки."""

    document_kind: str = "claim"
    template_name: str = "civil_claim"
    disclaimer: str
    skeleton: str
    claim_price: str | None = None
    state_fee: dict[str, Any] | None = None
    jurisdiction: dict[str, Any] = Field(default_factory=dict)
    limitation: dict[str, Any] | None = None
    pretrial: dict[str, Any] = Field(default_factory=dict)
    attachments: dict[str, Any] = Field(default_factory=dict)
    gaps: list[str] = Field(default_factory=list)
    checks: dict[str, Any] = Field(default_factory=dict)

    model_config = ConfigDict(extra="allow")


class ClaimSuggestOut(BaseModel):
    """Автозаполнение формы иска из материалов дела."""

    claim_data: ClaimBuildIn
    filled_fields: list[str] = Field(default_factory=list)
    missing_fields: list[str] = Field(default_factory=list)
    sources: list[dict[str, Any]] = Field(default_factory=list)
    message: str = ""

    model_config = ConfigDict(extra="allow")
