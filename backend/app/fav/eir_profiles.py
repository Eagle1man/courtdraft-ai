"""Профили событий FAV: обязательные поля и политика сравнения.

Профиль задаёт, какие поля обязательны для линковки и как сравнивать даты
и суммы. Без профиля линковка сравнивает «что попало с чем попало», поэтому
неизвестный тип события намеренно сводится к безопасному UNKNOWN_EVENT_TYPE.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

DatePolicy = Literal["EXACT", "TOLERANCE_DAYS", "NONE"]
AmountPolicy = Literal["EXACT", "ROUNDED", "NONE"]
RequiredField = Literal["amount", "date", "participants", "subject"]

ALLOWED_REQUIRED_FIELDS: frozenset[str] = frozenset(
    {"amount", "date", "participants", "subject"}
)

DEFAULT_PROFILES_PATH: Path = (
    Path(__file__).resolve().parents[2] / "config" / "eir_profiles.v1.json"
)


class EirProfile(BaseModel):
    """Профиль типа события: что обязательно и как сравнивать."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    event_type: str
    required_fields: list[str]
    date_policy: DatePolicy
    tolerance_days: int
    amount_policy: AmountPolicy
    composite_allowed: bool


_PROFILES_CACHE: dict[Path, dict[str, EirProfile]] = {}


def validate_profiles(profiles: dict[str, EirProfile]) -> None:
    """Проверить внутреннюю согласованность профилей.

    Нарушения означают ошибку конфигурации, а не пользовательский ввод:
    линковка на некорректном профиле дала бы тихо неверный результат.
    """
    for name, profile in profiles.items():
        if profile.tolerance_days < 0:
            msg = f"{name}: tolerance_days не может быть отрицательным"
            raise ValueError(msg)
        if profile.tolerance_days > 0 and profile.date_policy != "TOLERANCE_DAYS":
            msg = (
                f"{name}: tolerance_days > 0 допустим только при "
                "date_policy=TOLERANCE_DAYS"
            )
            raise ValueError(msg)
        unknown_fields = [
            field for field in profile.required_fields if field not in ALLOWED_REQUIRED_FIELDS
        ]
        if unknown_fields:
            msg = f"{name}: неизвестные поля в required_fields: {unknown_fields}"
            raise ValueError(msg)


def load_profiles(path: Path | None = None) -> dict[str, EirProfile]:
    """Загрузить профили из JSON и проверить их целостность."""
    resolved = (path or DEFAULT_PROFILES_PATH).resolve()
    cached = _PROFILES_CACHE.get(resolved)
    if cached is not None:
        return cached

    raw = json.loads(resolved.read_text(encoding="utf-8"))
    profiles_data = raw.get("profiles")
    if not isinstance(profiles_data, dict):
        msg = "корневой ключ 'profiles' должен быть объектом"
        raise ValueError(msg)

    profiles: dict[str, EirProfile] = {}
    for name, payload in profiles_data.items():
        profiles[name] = EirProfile.model_validate(payload)

    validate_profiles(profiles)
    _PROFILES_CACHE[resolved] = profiles
    return profiles


def get_profile(name: str) -> EirProfile:
    """Вернуть профиль по имени; неизвестное имя — безопасный UNKNOWN_EVENT_TYPE."""
    profiles = load_profiles()
    profile = profiles.get(name)
    if profile is not None:
        return profile
    return profiles["UNKNOWN_EVENT_TYPE"]
