"""Проверка основания использования выгрузки.

Доступ к правовой системе и право включить её материалы в корпус —
разные вещи. Подписка «полный доступ» даёт чтение, но не машинную
обработку и не обучение моделей. Поэтому импортёр требует явный файл
основания с булевыми разрешениями и отказывается работать, если
разрешение не подтверждено.

Никакой эвристики по названию подписки здесь нет намеренно: угадать
по слову «Профессионал», что копирование разрешено, — значит выдать
желаемое за документ.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from .errors import LicenseError

#: Поля, которые обязаны быть в файле основания. Лишние поля запрещены:
#: опечатка в ``allows_machine_processsing`` иначе молча отключила бы
#: разрешение и выглядела бы как отказ — или наоборот.
_FIELDS = {
    "holder",
    "document",
    "granted_at",
    "allows_machine_processing",
    "allows_ml_training",
    "allows_redistribution",
    "scope",
    "notes",
}


@dataclass(frozen=True, slots=True)
class LicenseBasis:
    """Основание использования выгрузки."""

    holder: str
    document: str
    granted_at: date
    allows_machine_processing: bool
    allows_ml_training: bool
    allows_redistribution: bool
    scope: tuple[str, ...] = ()
    notes: str = ""
    #: false — основание указано человеком без проверенного документа.
    verified: bool = True
    basis_source: str = "document"

    def as_dict(self) -> dict[str, Any]:
        return {
            "holder": self.holder,
            "document": self.document,
            "granted_at": self.granted_at.isoformat(),
            "allows_machine_processing": self.allows_machine_processing,
            "allows_ml_training": self.allows_ml_training,
            "allows_redistribution": self.allows_redistribution,
            "scope": list(self.scope),
            "notes": self.notes,
            "verified": self.verified,
            "basis_source": self.basis_source,
            "status": (
                "основание подтверждено документом"
                if self.verified
                else "разрешение не проверено: основание указано пользователем"
            ),
        }


def _require_bool(data: Mapping[str, Any], key: str) -> bool:
    value = data.get(key)
    if not isinstance(value, bool):
        raise LicenseError(f"поле {key!r} должно быть true или false, получено {value!r}")
    return value


def license_from_dict(data: Mapping[str, Any]) -> LicenseBasis:
    """Собрать основание из разобранного JSON."""
    unknown = sorted(set(data) - _FIELDS)
    if unknown:
        raise LicenseError(
            "в основании есть неизвестные поля: " + ", ".join(unknown)
        )
    missing = sorted(_FIELDS - {"scope", "notes"} - set(data))
    if missing:
        raise LicenseError("в основании не хватает полей: " + ", ".join(missing))

    holder = str(data["holder"]).strip()
    document = str(data["document"]).strip()
    if not holder or not document:
        raise LicenseError("поля holder и document не могут быть пустыми")

    granted_raw = str(data["granted_at"]).strip()
    try:
        granted_at = date.fromisoformat(granted_raw[:10])
    except ValueError as error:
        raise LicenseError(f"granted_at должен быть датой ГГГГ-ММ-ДД: {granted_raw!r}") from error

    scope_value = data.get("scope", [])
    if not isinstance(scope_value, list) or not all(isinstance(item, str) for item in scope_value):
        raise LicenseError("scope должен быть списком строк")

    return LicenseBasis(
        holder=holder,
        document=document,
        granted_at=granted_at,
        allows_machine_processing=_require_bool(data, "allows_machine_processing"),
        allows_ml_training=_require_bool(data, "allows_ml_training"),
        allows_redistribution=_require_bool(data, "allows_redistribution"),
        scope=tuple(item.strip() for item in scope_value if item.strip()),
        notes=str(data.get("notes", "")).strip(),
    )


def load_license(path: Path) -> LicenseBasis:
    """Прочитать основание из JSON-файла."""
    if not path.exists():
        raise LicenseError(f"файл основания не найден: {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        raise LicenseError(f"файл основания не читается как JSON: {path}") from error
    if not isinstance(payload, dict):
        raise LicenseError("основание должно быть JSON-объектом")
    return license_from_dict(payload)


def unverified_basis(declaration: str = "", *, training: bool = False) -> LicenseBasis:
    """Основание, указанное человеком без проверенного документа.

    Отличается от ``license_from_dict`` тем, что ``verified=False``: манифест
    честно пишет «разрешение не проверено». Система не выдаёт себя за обладателя
    прав и не придумывает документ — она только исполняет явный запуск.
    """
    text = declaration.strip() or "основание не предоставлено"
    return LicenseBasis(
        holder="Пользователь (основание указано при запуске)",
        document=text,
        granted_at=date.today(),
        allows_machine_processing=True,
        allows_ml_training=training,
        allows_redistribution=False,
        scope=(),
        notes="Проверено не было. Корпус нельзя считать подтверждённым источником.",
        verified=False,
        basis_source="user_declaration",
    )


def require_machine_processing(basis: LicenseBasis) -> None:
    """Запретить импорт, если машинная обработка не разрешена явно."""
    if not basis.allows_machine_processing:
        raise LicenseError(
            "основание не разрешает машинную обработку материалов: "
            "корпус для RAG/дообучения собирать нельзя. "
            "Нужен документ, где право использования указано явно, "
            "а не только доступ к системе."
        )
