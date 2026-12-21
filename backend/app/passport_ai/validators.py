"""Адаптер к существующему валидатору паспорта.

Не дублирует правила: вызывает `CasePassport.model_validate` и
`validate_invariants()` из `app.ingestion.passport`.
"""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from app.ingestion.passport import CasePassport


def claim_model_findings(draft: dict[str, Any]) -> list[dict[str, str]]:
    """Совместимость черновика с генератором иска (ClaimModel).

    Схема и инварианты могут сойтись, но генератор иска ждёт другой набор
    полей. Проверяем это до сохранения, чтобы конфликт не всплыл позже.
    """
    try:
        from app.drafting.claim_model import ClaimModel

        ClaimModel.from_passport(draft)
    except Exception as exc:  # noqa: BLE001 - любая ошибка = блокирующая
        return [
            {
                "level": "error",
                "code": "CLAIM_MODEL",
                "field": "",
                "message": f"{type(exc).__name__}: {exc}"[:300],
            }
        ]
    return []


def validate_existing(draft: dict[str, Any]) -> list[dict[str, str]]:
    try:
        passport = CasePassport.model_validate(draft)
    except ValidationError as exc:
        output: list[dict[str, str]] = []
        for error in exc.errors():
            location = ".".join(str(part) for part in error.get("loc", []))
            output.append(
                {
                    "level": "error",
                    "code": "SCHEMA",
                    "field": location,
                    "message": str(error.get("msg", "ошибка схемы")),
                }
            )
        return output
    return [
        {
            "level": "error" if issue.severity == "P0" else "warning",
            "code": issue.code,
            "field": "",
            "message": issue.reason,
        }
        for issue in passport.validate_invariants()
    ] + claim_model_findings(draft)
