"""Доступность уголовных шаблонов в конвейере (не только наличие файлов).

Фиксирует фактическое поведение: шаблоны загружаются и валидируются,
выбор шаблона по уголовному делу даёт документированный отказ, а общий
контур (HITL/черновик) не падает 500 при выключенном уголовном контуре.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.agents.evidence_pack import (
    DraftTemplateUnsupportedError,
    load_template,
    template_name_for_case,
)
from app.api.routes import hitl as hitl_route
from app.config import Settings
from app.hitl.graph import HitlService

ROOT = Path(__file__).resolve().parents[2]
TEMPLATES_DIR = ROOT / "data" / "templates"

CRIMINAL_TEMPLATES = (
    "criminal_judgment",
    "criminal_appeal",
    "criminal_hearing_scheduling",
    "criminal_detention_extension",
    "criminal_motion_exclude_evidence",
    "criminal_motion_detention",
    "criminal_complaint_125",
)

PLACEHOLDER_RE = re.compile(r"<<([A-Z0-9_]+)>>")


def _load(name: str) -> dict[str, Any]:
    path = TEMPLATES_DIR / f"{name}.json"
    return cast(dict[str, Any], json.loads(path.read_text(encoding="utf-8")))


@pytest.fixture(params=CRIMINAL_TEMPLATES)
def template_name(request: pytest.FixtureRequest) -> str:
    return str(request.param)


@pytest.fixture()
def template(template_name: str) -> dict[str, Any]:
    return _load(template_name)


def test_load_template_returns_template_for_each_criminal_template(
    template_name: str,
) -> None:
    settings = Settings(templates_dir=TEMPLATES_DIR)
    loaded = load_template(settings, name=template_name)
    assert loaded["id"] == template_name
    assert loaded["domain"] == "criminal"
    assert isinstance(loaded.get("sections"), list)
    assert loaded["sections"]


def test_template_required_elements_present_and_non_empty_when_declared(
    template_name: str, template: dict[str, Any]
) -> None:
    """Фактическое поведение: у 4 новых шаблонов required_elements есть, у 3 старых — нет."""
    required_elements = template.get("required_elements")
    if template_name in {
        "criminal_judgment",
        "criminal_appeal",
        "criminal_hearing_scheduling",
        "criminal_detention_extension",
    }:
        assert isinstance(required_elements, list)
        assert required_elements
        assert all(isinstance(item, str) and item.strip() for item in required_elements)
    else:
        # Старые шаблоны (motion_exclude_evidence/motion_detention/complaint_125)
        # поля required_elements не содержат; обязательность задана через
        # required_fields секций и schema.required.
        assert required_elements is None


def test_template_sections_have_required_fields_and_skeleton(template: dict[str, Any]) -> None:
    sections = template["sections"]
    assert isinstance(sections, list)
    assert sections
    for section in sections:
        assert isinstance(section.get("key"), str) and section["key"].strip()
        assert isinstance(section.get("name"), str) and section["name"].strip()
        required_fields = section.get("required_fields")
        assert isinstance(required_fields, list)
        assert required_fields
        assert all(isinstance(field, str) and field.strip() for field in required_fields)
        skeleton = section.get("skeleton")
        assert isinstance(skeleton, str)
        assert "<<" in skeleton


def test_template_section_keys_are_unique(template: dict[str, Any]) -> None:
    keys = [section["key"] for section in template["sections"]]
    assert len(keys) == len(set(keys))


def test_template_starts_with_intro_and_ends_with_signature(template: dict[str, Any]) -> None:
    keys = [section["key"] for section in template["sections"]]
    assert keys[0] == "introductory"
    assert keys[-1] == "signature"


def test_template_placeholders_are_declared_and_used(template: dict[str, Any]) -> None:
    placeholders = template.get("placeholders")
    assert isinstance(placeholders, list)
    assert placeholders
    declared = {item["key"] for item in placeholders}
    used: set[str] = set()
    for section in template["sections"]:
        used.update(f"<<{m}>>" for m in PLACEHOLDER_RE.findall(section["skeleton"]))
    assert used == declared


def test_template_placeholders_match_schema(template: dict[str, Any]) -> None:
    schema = template["schema"]
    properties = set(schema["properties"])
    required = set(schema["required"])
    for item in template["placeholders"]:
        assert item["field"] in properties
        if item["required"]:
            assert item["field"] in required
    section_fields = {
        field for section in template["sections"] for field in section["required_fields"]
    }
    assert "needs_check" in properties
    assert required - {"needs_check"} <= section_fields
    assert section_fields <= properties


def test_template_section_required_fields_are_declared_in_schema(
    template: dict[str, Any],
) -> None:
    """Поля, которые секции требуют для заполнения, объявлены в schema.properties."""
    properties = set(template["schema"]["properties"])
    section_fields = {
        field for section in template["sections"] for field in section["required_fields"]
    }
    assert section_fields <= properties
    # required в schema не должен требовать неописанных полей, кроме needs_check.
    required = set(template["schema"].get("required", []))
    assert required - {"needs_check"} <= properties


def test_template_section_evidence_categories_are_non_empty_lists(
    template: dict[str, Any],
) -> None:
    for section in template["sections"]:
        categories = section.get("evidence_categories")
        assert isinstance(categories, list)
        assert categories
        assert all(isinstance(item, str) and item.strip() for item in categories)


def test_template_metadata_is_pipeline_compatible(template_name: str, template: dict[str, Any]) -> None:
    # Метаданные, которые читает конвейер/загрузчик.
    assert template["id"] == template_name
    assert isinstance(template["name"], str) and template["name"].strip()
    # name — человекочитаемое название, id — машинный идентификатор (имя файла).
    assert template["name"] != template_name
    assert template["domain"] == "criminal"
    assert isinstance(template.get("evidence_categories"), dict)
    assert template["evidence_categories"]


def test_template_name_for_case_criminal_is_documented_unsupported() -> None:
    with pytest.raises(DraftTemplateUnsupportedError) as exc_info:
        template_name_for_case("criminal")
    message = str(exc_info.value)
    assert "уголов" in message.lower()
    assert "/api/criminal" in message


def test_template_name_for_case_criminal_russian_aliases_are_unsupported() -> None:
    for case_type in ("уголовное", "уголовный", " Criminal "):
        with pytest.raises(DraftTemplateUnsupportedError) as exc_info:
            template_name_for_case(case_type)
        assert "не поддерж" in str(exc_info.value).lower()


def test_template_name_for_case_non_criminal_keeps_existing_behavior() -> None:
    assert template_name_for_case("civil") == "civil_judgment"
    assert template_name_for_case("arbitration") == "arbitration_judgment"
    assert template_name_for_case("unknown") == "civil_judgment"


def test_all_seven_criminal_templates_exist_on_disk() -> None:
    names = sorted(path.stem for path in TEMPLATES_DIR.glob("criminal_*.json"))
    assert names == sorted(CRIMINAL_TEMPLATES)


def test_hitl_start_with_criminal_template_name_is_not_500() -> None:
    """Выключенный уголовный контур: старт HITL не падает 500.

    Фактическое поведение: старт останавливается до генерации и возвращает
    awaiting_approval (шаблон/генерация ещё не выполнялись). Отказ/ошибка
    фиксируется на этапе approve, когда запускается генерация.
    """
    app = FastAPI()
    app.state.settings = Settings()
    app.include_router(hitl_route.router)

    async def _generate(case_id: Any, **kwargs: Any) -> dict[str, Any]:
        return {"ok": True, "case_id": str(case_id), **kwargs}

    service = HitlService(_generate)
    app.dependency_overrides[hitl_route.get_service] = lambda: service

    client = TestClient(app, raise_server_exceptions=False)
    response = client.post(
        "/api/hitl/runs",
        json={
            "case_id": "12345678-1234-5678-1234-567812345678",
            "actor": "тест",
            "template_name": "criminal_judgment",
        },
    )

    assert response.status_code != 500
    assert response.status_code == 201
    body = response.json()
    assert body["stage"] == "awaiting_approval"
    assert body["error"] == ""


def test_hitl_approve_when_generation_reports_unsupported_template_is_not_500() -> None:
    """При ошибке выбора уголовного шаблона HITL возвращает ошибку статуса, не 500."""
    app = FastAPI()
    app.state.settings = Settings()
    app.include_router(hitl_route.router)

    async def _generate(case_id: Any, **kwargs: Any) -> dict[str, Any]:
        raise DraftTemplateUnsupportedError(
            "Для уголовного дела шаблон проекта судебного акта не предусмотрен: "
            "формирование приговора не поддерживается. Уголовное дело "
            "анализируется в отдельном контуре /api/criminal."
        )

    service = HitlService(_generate)
    app.dependency_overrides[hitl_route.get_service] = lambda: service

    client = TestClient(app, raise_server_exceptions=False)
    started = client.post(
        "/api/hitl/runs",
        json={
            "case_id": "12345678-1234-5678-1234-567812345678",
            "actor": "тест",
            "template_name": "criminal_judgment",
        },
    )
    assert started.status_code == 201
    run_id = started.json()["run_id"]

    approved = client.post(f"/api/hitl/runs/{run_id}/approve", json={"actor": "тест"})

    # Документированный отказ без падения процесса: не 500.
    assert approved.status_code != 500
    assert approved.status_code == 200
    body = approved.json()
    assert body["stage"] == "failed"
    assert "DraftTemplateUnsupportedError" in body["error"]
