from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from typing import Any

from app.draft_orchestrator.router import (
    RouteKind,
    SectionRoute,
    describe_routes,
    route_sections,
)


def _civil_template_sections() -> list[dict[str, Any]]:
    """Загрузить реальные разделы гражданского шаблона."""
    root = Path(__file__).resolve().parents[2]
    template_path = root / "data" / "templates" / "civil_judgment.json"
    data = json.loads(template_path.read_text(encoding="utf-8"))
    sections = data["sections"]
    assert isinstance(sections, list)
    return sections


def _keys(routes: list[SectionRoute]) -> list[str]:
    return [route.key for route in routes]


def _by_key(routes: list[SectionRoute], key: str) -> SectionRoute:
    for route in routes:
        if route.key == key:
            return route
    raise AssertionError(f"ключ не найден: {key}")


def test_all_six_civil_template_sections_routed() -> None:
    sections = _civil_template_sections()
    routes = route_sections(sections)

    assert _keys(routes) == [
        "introductory",
        "descriptive",
        "objections",
        "established",
        "motivating",
        "operative",
    ]
    assert len(routes) == 6
    assert all(isinstance(route, SectionRoute) for route in routes)


def test_rules_only_sections_are_rules() -> None:
    sections = _civil_template_sections()
    routes = route_sections(sections)

    for key in ("introductory", "descriptive", "objections", "operative"):
        route = _by_key(routes, key)
        assert route.kind == RouteKind.RULES
        assert route.reason


def test_model_sections_allowed_when_none() -> None:
    sections = _civil_template_sections()
    routes = route_sections(sections, allowed_model_sections=None)

    assert _by_key(routes, "established").kind == RouteKind.MODEL
    assert _by_key(routes, "motivating").kind == RouteKind.MODEL


def test_allowed_model_sections_limits_model_routes() -> None:
    sections = _civil_template_sections()
    routes = route_sections(sections, allowed_model_sections=["motivating"])

    established = _by_key(routes, "established")
    motivating = _by_key(routes, "motivating")
    assert established.kind == RouteKind.RULES
    assert "профиль запрещает модель" in established.reason
    assert motivating.kind == RouteKind.MODEL


def test_blocked_section_becomes_skip_with_reason() -> None:
    sections = _civil_template_sections()
    blocked = {"operative": "Секция «operative» заблокирована: нет подтверждённой суммы"}
    routes = route_sections(sections, blocked_sections=blocked)

    operative = _by_key(routes, "operative")
    assert operative.kind == RouteKind.SKIP
    assert operative.reason == blocked["operative"]


def test_only_sections_filters_output() -> None:
    sections = _civil_template_sections()
    routes = route_sections(sections, only_sections=["descriptive", "operative"])

    assert _keys(routes) == ["descriptive", "operative"]
    assert all(route.key in {"descriptive", "operative"} for route in routes)


def test_unknown_key_defaults_to_rules() -> None:
    sections = [{"key": "custom_section", "name": "Нестандартный раздел"}]
    routes = route_sections(sections)

    assert len(routes) == 1
    route = routes[0]
    assert route.kind == RouteKind.RULES
    assert "неизвестный ключ" in route.reason
    assert "безопасный дефолт" in route.reason


def test_empty_template_returns_empty_list() -> None:
    assert route_sections([]) == []


def test_order_is_preserved() -> None:
    sections = [
        {"key": "motivating", "name": "Мотивация"},
        {"key": "introductory", "name": "Вводная"},
        {"key": "operative", "name": "Резолютивная"},
        {"key": "established", "name": "Установил"},
    ]
    routes = route_sections(sections, allowed_model_sections=None)

    assert _keys(routes) == ["motivating", "introductory", "operative", "established"]


def test_duplicate_key_is_not_lost_and_marked() -> None:
    sections = [
        {"key": "descriptive", "name": "Описательная"},
        {"key": "descriptive", "name": "Описательная (повтор)"},
        {"key": "operative", "name": "Резолютивная"},
    ]
    routes = route_sections(sections)

    assert len(routes) == 3
    assert _keys(routes) == ["descriptive", "descriptive", "operative"]
    assert routes[0].kind == RouteKind.RULES
    assert routes[1].reason == "дубликат ключа"
    # Дубликат не теряется и виден в результате.
    assert routes[1].key == "descriptive"


def test_describe_routes_contains_all_rows() -> None:
    sections = _civil_template_sections()
    routes = route_sections(sections)
    table = describe_routes(routes)

    assert "| Ключ | Раздел | Маршрут | Причина |" in table
    for route in routes:
        assert f"| {route.key} |" in table
        assert route.title in table
        assert route.kind.value in table
        assert route.reason in table


def test_route_serialization() -> None:
    route = SectionRoute(
        key="introductory",
        title="Вводная часть",
        kind=RouteKind.RULES,
        reason="жёсткая грамматика: раздел собирается правилами",
    )
    payload = asdict(route)

    assert payload == {
        "key": "introductory",
        "title": "Вводная часть",
        "kind": RouteKind.RULES,
        "reason": "жёсткая грамматика: раздел собирается правилами",
    }
    # Значение enum сериализуется в строку в JSON-контексте.
    assert json.loads(json.dumps(payload, default=str))["kind"] == "RULES"


def test_empty_allowed_model_sections_force_rules() -> None:
    sections = _civil_template_sections()
    routes = route_sections(sections, allowed_model_sections=[])

    established = _by_key(routes, "established")
    motivating = _by_key(routes, "motivating")
    assert established.kind == RouteKind.RULES
    assert motivating.kind == RouteKind.RULES
    assert "профиль запрещает модель" in established.reason
    assert "профиль запрещает модель" in motivating.reason


def test_blocked_and_only_sections_together() -> None:
    sections = _civil_template_sections()
    blocked = {"operative": "нет суммы для резолютивной части"}
    routes = route_sections(
        sections,
        blocked_sections=blocked,
        only_sections=["established", "operative", "motivating"],
    )

    # Порядок сохраняется как в шаблоне, only_sections только фильтрует.
    assert _keys(routes) == ["established", "motivating", "operative"]
    assert _by_key(routes, "operative").kind == RouteKind.SKIP
    assert _by_key(routes, "operative").reason == blocked["operative"]
    # Фильтр only_sections не снимает блокировку и не меняет маршруты остальных.
    assert _by_key(routes, "established").kind == RouteKind.MODEL
    assert _by_key(routes, "motivating").kind == RouteKind.MODEL
