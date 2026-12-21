"""API-схемы локального обезличивания."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

PiiCategory = Literal[
    "person",
    "phone",
    "email",
    "address",
    "birth_date",
    "passport",
    "snils",
    "inn",
    "bank_account",
    "card",
    "case_number",
    "rpo",
]
_DEFAULT_CATEGORIES: list[PiiCategory] = [
    "person",
    "phone",
    "email",
    "address",
    "birth_date",
    "passport",
    "snils",
    "inn",
    "bank_account",
    "card",
    "case_number",
    "rpo",
]


class MaskingPolicyIn(BaseModel):
    categories: list[PiiCategory] = Field(default_factory=lambda: list(_DEFAULT_CATEGORIES))
    require_confirmation: bool = True
    mask_known_names: bool = True

    model_config = ConfigDict(extra="forbid")


class MaskingPreviewIn(BaseModel):
    target_type: Literal["document", "draft"]
    target_id: uuid.UUID
    policy: MaskingPolicyIn = Field(default_factory=MaskingPolicyIn)

    model_config = ConfigDict(extra="forbid")


class MaskingApplyIn(MaskingPreviewIn):
    approved_finding_ids: list[str] = Field(default_factory=list, max_length=10000)
    preview_token: str = Field(default="", max_length=64)
    confirmed: bool = False

    model_config = ConfigDict(extra="forbid")


class MaskingFindingOut(BaseModel):
    id: str
    category: str
    token: str
    fingerprint: str
    confidence: float
    start: int
    end: int
    location: dict[str, Any] = Field(default_factory=dict)
    context: str = ""
    requires_review: bool = True


class MaskingRunOut(BaseModel):
    run_id: str | None = None
    preview_token: str = ""
    target_type: str
    target_id: uuid.UUID
    status: str
    safe: bool
    findings: list[MaskingFindingOut]
    masked_text: str = ""
    filename: str = ""
    mime_type: str = ""
    download_url: str | None = None
    created_at: datetime | None = None
    message: str = ""
