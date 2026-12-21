"""Детерминированный маршрутизатор разделов проекта судебного акта.

Решает для каждого раздела шаблона: собирать его правилами, отдавать
генеративной модели или пропустить из-за блокировки preflight. Маршрут
строится только по правилам и входным данным, без обращений к LLM/сети.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any

# Разделы с жёсткой грамматикой/арифметикой: модель их не собирает.
_RULES_KEYS: frozenset[str] = frozenset(
    {"introductory", "descriptive", "objections", "operative"}
)
# Разделы, которые по умолчанию может писать модель (если профиль разрешает).
_MODEL_KEYS: frozenset[str] = frozenset({"established", "motivating"})


class RouteKind(StrEnum):
    """Способ формирования раздела."""

    RULES = "RULES"
    MODEL = "MODEL"
    SKIP = "SKIP"


@dataclass(frozen=True, slots=True)
class SectionRoute:
    """Маршрут одного раздела проекта."""

    key: str
    title: str
    kind: RouteKind
    reason: str


def _section_key(section: dict[str, Any]) -> str:
    """Извлечь ключ раздела из словаря шаблона."""
    raw = section.get("key", "")
    return str(raw).strip()


def _section_title(section: dict[str, Any]) -> str:
    """Извлечь человекочитаемое название раздела."""
    for field in ("title", "name"):
        value = section.get(field)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return _section_key(section)


def _is_model_allowed(
    key: str,
    allowed_model_sections: list[str] | None,
) -> bool:
    """Проверить, разрешена ли модель для раздела."""
    if key not in _MODEL_KEYS:
        return False
    # None = продуктовый дефолт: оба модельных раздела разрешены.
    if allowed_model_sections is None:
        return True
    return key in allowed_model_sections


def route_sections(
    template_sections: list[dict[str, Any]],
    *,
    allowed_model_sections: list[str] | None = None,
    blocked_sections: dict[str, str] | None = None,
    only_sections: list[str] | None = None,
) -> list[SectionRoute]:
    """Построить детерминированный маршрут по разделам шаблона.

    Args:
        template_sections: Разделы шаблона в исходном порядке.
        allowed_model_sections: Белый список разделов, которые можно отдавать
            модели. ``None`` означает «разрешены оба модельных раздела».
        blocked_sections: Карта ``ключ -> причина`` из draft preflight.
        only_sections: Если задано, в результат попадают только эти ключи.

    Returns:
        Список маршрутов в порядке исходного шаблона.
    """
    blocked = blocked_sections or {}
    only = set(only_sections) if only_sections is not None else None
    seen_keys: set[str] = set()
    routes: list[SectionRoute] = []

    for section in template_sections:
        key = _section_key(section)
        if only is not None and key not in only:
            continue

        title = _section_title(section)
        is_duplicate = key in seen_keys
        seen_keys.add(key)

        if key in blocked:
            kind = RouteKind.SKIP
            reason = blocked[key] or f"Раздел «{key}» заблокирован preflight"
        elif key in _RULES_KEYS:
            kind = RouteKind.RULES
            if key == "operative":
                reason = "жёсткая грамматика: резолютивная часть не отдаётся модели"
            else:
                reason = "жёсткая грамматика: раздел собирается правилами"
        elif key in _MODEL_KEYS:
            if _is_model_allowed(key, allowed_model_sections):
                kind = RouteKind.MODEL
                reason = "раздел генерируется моделью по секционному контексту"
            else:
                kind = RouteKind.RULES
                reason = "профиль запрещает модель"
        else:
            # Неизвестный ключ не маршрутизируем в модель: безопасный дефолт.
            kind = RouteKind.RULES
            reason = "неизвестный ключ: безопасный дефолт, модель не используется"

        if is_duplicate:
            reason = "дубликат ключа"

        routes.append(SectionRoute(key=key, title=title, kind=kind, reason=reason))

    return routes


def describe_routes(routes: list[SectionRoute]) -> str:
    """Сформировать markdown-таблицу маршрутов для отчёта."""
    lines = [
        "| Ключ | Раздел | Маршрут | Причина |",
        "|---|---|---|---|",
    ]
    for route in routes:
        title = route.title.replace("|", "\\|")
        reason = route.reason.replace("|", "\\|")
        lines.append(f"| {route.key} | {title} | {route.kind.value} | {reason} |")
    if len(routes) == 0:
        lines.append("| — | — | — | Разделы отсутствуют |")
    return "\n".join(lines)
