"""Проверки шаблонов процессуальных документов уголовного домена."""

from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from app.agents.evidence_pack import load_template
from app.config import Settings

ROOT = Path(__file__).resolve().parents[2]
TEMPLATES_DIR = ROOT / "data" / "templates"
REGISTRY_DIR = ROOT / "artifacts" / "corpus" / "official-unverified" / "registry"

TEMPLATE_NAMES = (
    "criminal_motion_exclude_evidence",
    "criminal_motion_detention",
    "criminal_complaint_125",
)

SECTION_KEYS = [
    "introductory",
    "jurisdiction",
    "motivating",
    "petition",
    "attachments",
    "signature",
]

PLACEHOLDER_RE = re.compile(r"<<([A-Z0-9_]+)>>")


def _load(name: str) -> dict[str, Any]:
    path = TEMPLATES_DIR / f"{name}.json"
    payload: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return payload


@pytest.fixture(params=TEMPLATE_NAMES)
def loaded(request: pytest.FixtureRequest) -> tuple[str, dict[str, Any]]:
    name = request.param
    return name, _load(name)


def test_required_top_level_fields(loaded: tuple[str, dict[str, Any]]) -> None:
    name, template = loaded
    required = {
        "id",
        "name",
        "domain",
        "stage",
        "stage_label",
        "document_type",
        "description",
        "legal_basis",
        "language",
        "notes",
        "norm_basis",
        "sections",
        "placeholders",
        "watermark",
        "needs_check",
        "schema",
        "version",
        "updated",
        "evidence_categories",
    }
    assert required <= set(template)
    assert template["id"] == name
    assert template["domain"] == "criminal"
    assert template["language"] == "ru"
    assert template["stage"]
    assert template["stage_label"]
    assert re.fullmatch(r"\d+\.\d+\.\d+", template["version"])
    assert date.fromisoformat(template["updated"]).isoformat() == template["updated"]


def test_sections_shape_and_order(loaded: tuple[str, dict[str, Any]]) -> None:
    _, template = loaded
    sections = template["sections"]
    assert isinstance(sections, list)
    assert len(sections) == 6
    assert [section["key"] for section in sections] == SECTION_KEYS
    for section in sections:
        for field in (
            "key",
            "name",
            "purpose",
            "required_fields",
            "prompt_hint",
            "evidence_categories",
            "skeleton",
        ):
            assert field in section
        assert isinstance(section["required_fields"], list)
        assert section["required_fields"]
        assert isinstance(section["skeleton"], str)
        assert "<<" in section["skeleton"]


def test_placeholders_declared_and_used(loaded: tuple[str, dict[str, Any]]) -> None:
    _, template = loaded
    placeholders = template["placeholders"]
    assert isinstance(placeholders, list)
    assert placeholders

    keys = [item["key"] for item in placeholders]
    assert len(keys) == len(set(keys))
    declared = set(keys)

    used: set[str] = set()
    for section in template["sections"]:
        used.update(f"<<{match}>>" for match in PLACEHOLDER_RE.findall(section["skeleton"]))

    assert used == declared
    for item in placeholders:
        assert item["key"].startswith("<<")
        assert item["key"].endswith(">>")
        assert item["field"]
        assert item["description"]
        assert isinstance(item["required"], bool)


def test_placeholders_match_schema(loaded: tuple[str, dict[str, Any]]) -> None:
    _, template = loaded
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


def test_norm_basis_matches_registry(loaded: tuple[str, dict[str, Any]]) -> None:
    _, template = loaded
    norm_basis = template["norm_basis"]
    assert isinstance(norm_basis, list)
    assert norm_basis

    registry_path = REGISTRY_DIR / "upk.json"
    if not registry_path.exists():
        pytest.skip("реестр норм УПК отсутствует в artifacts")

    registry: dict[str, Any] = json.loads(registry_path.read_text(encoding="utf-8"))
    by_article = {str(item["article"]): item for item in registry.get("articles", [])}

    for norm in norm_basis:
        assert norm["code"] == "УПК"
        assert norm["article"]
        assert norm["title"]
        assert norm["role"]
        assert norm["effective_from"]
        assert date.fromisoformat(norm["effective_from"])
        if norm["effective_to"] is not None:
            assert date.fromisoformat(norm["effective_to"])

        assert norm["article"] in by_article, f"нормы {norm['article']} нет в реестре"
        record = by_article[norm["article"]]
        assert record["title"] == norm["title"]
        assert record["valid_from"] == norm["effective_from"]
        assert record["valid_to"] == norm["effective_to"]


def test_watermark_and_needs_check(loaded: tuple[str, dict[str, Any]]) -> None:
    _, template = loaded
    watermark = template["watermark"]
    assert watermark["text"] == "ЧЕРНОВИК"
    assert watermark["placement"] == "every_page"

    needs_check = template["needs_check"]
    assert needs_check["title"] == "НЕОБХОДИМО ПРОВЕРИТЬ"
    assert needs_check["required"] is True
    assert isinstance(needs_check["items"], list)
    assert len(needs_check["items"]) >= 3
    assert all(isinstance(item, str) and item.strip() for item in needs_check["items"])


def test_prompt_contract(loaded: tuple[str, dict[str, Any]]) -> None:
    name, template = loaded
    prompt_path = TEMPLATES_DIR / f"{name}.prompt.md"
    assert prompt_path.is_file()
    text = prompt_path.read_text(encoding="utf-8")

    for marker in (
        "## System",
        "## User",
        "ЧЕРНОВИК",
        "НЕОБХОДИМО ПРОВЕРИТЬ",
        "ТРЕБУЕТ ПРОВЕРКИ СПЕЦИАЛИСТОМ",
        "case_graph",
        "norm_basis",
        "source_refs",
        "effective_from",
        "effective_to",
        "<<...>>",
    ):
        assert marker in text, f"в промпте {name} нет маркера {marker!r}"

    assert template["legal_basis"].split(" РФ")[0] in text


def test_encoding_is_clean(loaded: tuple[str, dict[str, Any]]) -> None:
    name, _ = loaded
    for suffix in (".json", ".prompt.md"):
        path = TEMPLATES_DIR / f"{name}{suffix}"
        raw = path.read_bytes()
        assert not raw.startswith(b"\xef\xbb\xbf"), f"BOM в {path.name}"
        assert b"\r\n" not in raw, f"CRLF в {path.name}"
        text = raw.decode("utf-8")
        assert "\ufffd" not in text, f"U+FFFD в {path.name}"
        assert not re.search(r"\?{5,}", text), f"серия '?' в {path.name}"


def test_existing_templates_still_valid() -> None:
    for name in ("civil_judgment", "world_judgment", "arbitration_judgment"):
        path = TEMPLATES_DIR / f"{name}.json"
        payload: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        assert payload["name"] == name
        assert payload["sections"]


def test_loader_accepts_new_templates() -> None:
    settings = Settings(templates_dir=TEMPLATES_DIR)
    for name in TEMPLATE_NAMES:
        template = load_template(settings, name=name)
        assert template["id"] == name
        assert len(template["sections"]) == 6

NEW_TEMPLATE_NAMES = (
    "criminal_judgment",
    "criminal_appeal",
)

NEW_SECTION_KEYS = {
    "criminal_judgment": ["introductory", "descriptive_motivating", "operative", "signature"],
    "criminal_appeal": ["introductory", "challenged_decision", "arguments", "petition", "attachments", "signature"],
}


@pytest.fixture(params=NEW_TEMPLATE_NAMES)
def loaded_new(request: pytest.FixtureRequest) -> tuple[str, dict[str, Any]]:
    name = request.param
    return name, _load(name)


def test_new_templates_required_top_level_fields(loaded_new: tuple[str, dict[str, Any]]) -> None:
    name, template = loaded_new
    required = {
        "id", "name", "domain", "stage", "stage_label", "document_type", "description",
        "legal_basis", "language", "notes", "norm_basis", "sections", "placeholders",
        "watermark", "needs_check", "schema", "version", "updated", "evidence_categories",
        "required_elements",
    }
    assert required <= set(template)
    assert template["id"] == name
    assert template["domain"] == "criminal"
    assert template["language"] == "ru"
    assert template["stage"]
    assert template["stage_label"]
    assert re.fullmatch(r"\d+\.\d+\.\d+", template["version"])
    assert date.fromisoformat(template["updated"]).isoformat() == template["updated"]
    assert isinstance(template["required_elements"], list)
    assert template["required_elements"]
    assert all(isinstance(item, str) and item.strip() for item in template["required_elements"])


def test_new_templates_sections_shape_and_unique_keys(loaded_new: tuple[str, dict[str, Any]]) -> None:
    name, template = loaded_new
    sections = template["sections"]
    assert isinstance(sections, list)
    assert sections
    keys = [section["key"] for section in sections]
    assert keys == NEW_SECTION_KEYS[name]
    assert len(keys) == len(set(keys))
    for section in sections:
        for field in ("key", "name", "purpose", "required_fields", "prompt_hint", "evidence_categories", "skeleton"):
            assert field in section
        assert isinstance(section["name"], str) and section["name"].strip()
        assert isinstance(section["purpose"], str) and section["purpose"].strip()
        assert isinstance(section["required_fields"], list)
        assert section["required_fields"]
        assert isinstance(section["skeleton"], str)
        assert "<<" in section["skeleton"]


def test_new_templates_placeholders_declared_and_used(loaded_new: tuple[str, dict[str, Any]]) -> None:
    _, template = loaded_new
    placeholders = template["placeholders"]
    assert isinstance(placeholders, list)
    assert placeholders
    keys = [item["key"] for item in placeholders]
    assert len(keys) == len(set(keys))
    declared = set(keys)
    used: set[str] = set()
    for section in template["sections"]:
        used.update(f"<<{match}>>" for match in PLACEHOLDER_RE.findall(section["skeleton"]))
    assert used == declared
    for item in placeholders:
        assert item["key"].startswith("<<")
        assert item["key"].endswith(">>")
        assert item["field"]
        assert item["description"]
        assert isinstance(item["required"], bool)


def test_new_templates_placeholders_match_schema(loaded_new: tuple[str, dict[str, Any]]) -> None:
    _, template = loaded_new
    schema = template["schema"]
    properties = set(schema["properties"])
    required = set(schema["required"])
    for item in template["placeholders"]:
        assert item["field"] in properties
        if item["required"]:
            assert item["field"] in required
    section_fields = {field for section in template["sections"] for field in section["required_fields"]}
    assert "needs_check" in properties
    assert required - {"needs_check"} <= section_fields
    assert section_fields <= properties


def test_new_templates_norm_basis_matches_registry(loaded_new: tuple[str, dict[str, Any]]) -> None:
    _, template = loaded_new
    norm_basis = template["norm_basis"]
    assert isinstance(norm_basis, list)
    assert norm_basis
    registry_path = REGISTRY_DIR / "upk.json"
    if not registry_path.exists():
        pytest.skip("Реестр УПК РФ отсутствует в artifacts")
    registry: dict[str, Any] = json.loads(registry_path.read_text(encoding="utf-8"))
    by_article = {str(item["article"]): item for item in registry.get("articles", [])}
    for norm in norm_basis:
        assert norm["code"] == "УПК"
        assert norm["article"]
        assert norm["title"]
        assert norm["role"]
        assert norm["effective_from"]
        assert date.fromisoformat(norm["effective_from"])
        if norm["effective_to"] is not None:
            assert date.fromisoformat(norm["effective_to"])
        assert norm["article"] in by_article, f"Нормы {norm['article']} нет в реестре"
        record = by_article[norm["article"]]
        assert record["title"] == norm["title"]
        assert record["valid_from"] == norm["effective_from"]
        assert record["valid_to"] == norm["effective_to"]


def test_new_templates_watermark_and_needs_check(loaded_new: tuple[str, dict[str, Any]]) -> None:
    _, template = loaded_new
    watermark = template["watermark"]
    assert watermark["text"] == "ЧЕРНОВИК"
    assert watermark["placement"] == "every_page"
    needs_check = template["needs_check"]
    assert needs_check["title"] == "ЧТО НУЖНО ПРОВЕРИТЬ"
    assert needs_check["required"] is True
    assert isinstance(needs_check["items"], list)
    assert len(needs_check["items"]) >= 5
    assert all(isinstance(item, str) and item.strip() for item in needs_check["items"])


def test_new_templates_prompt_contract(loaded_new: tuple[str, dict[str, Any]]) -> None:
    name, _ = loaded_new
    prompt_path = TEMPLATES_DIR / f"{name}.prompt.md"
    assert prompt_path.is_file()
    text = prompt_path.read_text(encoding="utf-8")
    for marker in ("## System", "## User", "ЧЕРНОВИК", "ЧТО НУЖНО ПРОВЕРИТЬ", "ТРЕБУЕТ ПРОВЕРКИ СПЕЦИАЛИСТОМ", "case_graph", "norm_basis", "source_refs", "<<...>>"):
        assert marker in text, f"В промпте {name} нет маркера {marker!r}"


def test_new_templates_encoding_is_clean(loaded_new: tuple[str, dict[str, Any]]) -> None:
    name, _ = loaded_new
    for suffix in (".json", ".prompt.md"):
        path = TEMPLATES_DIR / f"{name}{suffix}"
        raw = path.read_bytes()
        assert not raw.startswith(b"\xef\xbb\xbf"), f"BOM в {path.name}"
        assert b"\r\n" not in raw, f"CRLF в {path.name}"
        text = raw.decode("utf-8")
        assert "\ufffd" not in text, f"U+FFFD в {path.name}"
        assert not re.search(r"\?{5,}", text), f"Много '?' в {path.name}"


def test_new_templates_have_no_invented_case_identifiers(loaded_new: tuple[str, dict[str, Any]]) -> None:
    name, template = loaded_new
    blob = json.dumps(template, ensure_ascii=False)
    prompt = (TEMPLATES_DIR / f"{name}.prompt.md").read_text(encoding="utf-8")
    text = blob + "\n" + prompt
    assert not re.search(r"\b\d+-\d+/\d{4}\b", text), f"Найден номер дела-пример в {name}"
    assert not re.search(r"\b\d[\d\s]*\d\s*(?:руб\.|рублей|₽)\b", text, re.IGNORECASE), f"Найдена сумма-пример в {name}"
    assert not re.search(r"\b(Иванов|Петров|Сидоров|Петрова|Иванова)\b", text), f"Найдено ФИО-пример в {name}"


def test_loader_accepts_new_criminal_templates() -> None:
    settings = Settings(templates_dir=TEMPLATES_DIR)
    for name in NEW_TEMPLATE_NAMES:
        template = load_template(settings, name=name)
        assert template["id"] == name
        assert template["sections"]


POSTANOVLENIE_TEMPLATE_NAMES = (
    "criminal_hearing_scheduling",
    "criminal_detention_extension",
)

POSTANOVLENIE_SECTION_KEYS = {
    "criminal_hearing_scheduling": ["introductory", "circumstances", "operative", "signature"],
    "criminal_detention_extension": ["introductory", "motivating", "operative", "signature"],
}

POSTANOVLENIE_PROMPT_MARKERS = (
    "## System",
    "## User",
    "ЧЕРНОВИК",
    "ЧТО НУЖНО ПРОВЕРИТЬ",
    "ТРЕБУЕТ ПРОВЕРКИ СПЕЦИАЛИСТОМ",
    "case_graph",
    "norm_basis",
    "source_refs",
    "<<...>>",
)


@pytest.fixture(params=POSTANOVLENIE_TEMPLATE_NAMES)
def loaded_postanovlenie(request: pytest.FixtureRequest) -> tuple[str, dict[str, Any]]:
    name = request.param
    return name, _load(name)


def test_postanovlenie_templates_required_top_level_fields(
    loaded_postanovlenie: tuple[str, dict[str, Any]],
) -> None:
    name, template = loaded_postanovlenie
    required = {
        "id",
        "name",
        "domain",
        "stage",
        "stage_label",
        "document_type",
        "description",
        "legal_basis",
        "language",
        "notes",
        "norm_basis",
        "sections",
        "placeholders",
        "watermark",
        "needs_check",
        "schema",
        "version",
        "updated",
        "evidence_categories",
        "required_elements",
    }
    assert required <= set(template)
    assert template["id"] == name
    assert template["domain"] == "criminal"
    assert template["language"] == "ru"
    assert template["document_type"] == "resolution"
    assert template["stage"]
    assert template["stage_label"]
    assert re.fullmatch(r"\d+\.\d+\.\d+", template["version"])
    assert date.fromisoformat(template["updated"]).isoformat() == template["updated"]
    assert isinstance(template["required_elements"], list)
    assert len(template["required_elements"]) >= 5
    assert all(isinstance(item, str) and item.strip() for item in template["required_elements"])


def test_postanovlenie_sections_shape_and_unique_keys(
    loaded_postanovlenie: tuple[str, dict[str, Any]],
) -> None:
    name, template = loaded_postanovlenie
    sections = template["sections"]
    assert isinstance(sections, list)
    assert sections
    keys = [section["key"] for section in sections]
    assert keys == POSTANOVLENIE_SECTION_KEYS[name]
    assert len(keys) == len(set(keys))
    for section in sections:
        for field in (
            "key",
            "name",
            "purpose",
            "required_fields",
            "prompt_hint",
            "evidence_categories",
            "skeleton",
        ):
            assert field in section
        assert isinstance(section["name"], str) and section["name"].strip()
        assert isinstance(section["purpose"], str) and section["purpose"].strip()
        assert isinstance(section["required_fields"], list)
        assert section["required_fields"]
        assert isinstance(section["skeleton"], str)
        assert "<<" in section["skeleton"]


def test_postanovlenie_placeholders_declared_and_used(
    loaded_postanovlenie: tuple[str, dict[str, Any]],
) -> None:
    _, template = loaded_postanovlenie
    placeholders = template["placeholders"]
    assert isinstance(placeholders, list)
    assert placeholders
    keys = [item["key"] for item in placeholders]
    assert len(keys) == len(set(keys))
    declared = set(keys)
    used: set[str] = set()
    for section in template["sections"]:
        used.update(f"<<{match}>>" for match in PLACEHOLDER_RE.findall(section["skeleton"]))
    assert used == declared
    for item in placeholders:
        assert item["key"].startswith("<<")
        assert item["key"].endswith(">>")
        assert item["field"]
        assert item["description"]
        assert isinstance(item["required"], bool)


def test_postanovlenie_placeholders_match_schema(
    loaded_postanovlenie: tuple[str, dict[str, Any]],
) -> None:
    _, template = loaded_postanovlenie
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


def test_postanovlenie_norm_basis_matches_registry(
    loaded_postanovlenie: tuple[str, dict[str, Any]],
) -> None:
    _, template = loaded_postanovlenie
    norm_basis = template["norm_basis"]
    assert isinstance(norm_basis, list)
    assert norm_basis
    registry_path = REGISTRY_DIR / "upk.json"
    if not registry_path.exists():
        pytest.skip("реестр норм УПК отсутствует в artifacts")
    registry: dict[str, Any] = json.loads(registry_path.read_text(encoding="utf-8"))
    by_article = {str(item["article"]): item for item in registry.get("articles", [])}
    for norm in norm_basis:
        assert norm["code"] == "УПК"
        assert norm["article"]
        assert norm["title"]
        assert norm["role"]
        assert norm["source"] == "registry/upk.json"
        assert norm["effective_from"]
        assert date.fromisoformat(norm["effective_from"])
        if norm["effective_to"] is not None:
            assert date.fromisoformat(norm["effective_to"])
        assert norm["article"] in by_article, f"нормы {norm['article']} нет в реестре"
        record = by_article[norm["article"]]
        assert record["title"] == norm["title"]
        assert record["valid_from"] == norm["effective_from"]
        assert record["valid_to"] == norm["effective_to"]


def test_postanovlenie_watermark_and_needs_check(
    loaded_postanovlenie: tuple[str, dict[str, Any]],
) -> None:
    _, template = loaded_postanovlenie
    watermark = template["watermark"]
    assert watermark["text"] == "ЧЕРНОВИК"
    assert watermark["placement"] == "every_page"
    needs_check = template["needs_check"]
    assert needs_check["title"] == "ЧТО НУЖНО ПРОВЕРИТЬ"
    assert needs_check["required"] is True
    assert isinstance(needs_check["items"], list)
    assert len(needs_check["items"]) >= 5
    assert all(isinstance(item, str) and item.strip() for item in needs_check["items"])


def test_postanovlenie_prompt_contract(loaded_postanovlenie: tuple[str, dict[str, Any]]) -> None:
    name, _ = loaded_postanovlenie
    prompt_path = TEMPLATES_DIR / f"{name}.prompt.md"
    assert prompt_path.is_file()
    text = prompt_path.read_text(encoding="utf-8")
    for marker in POSTANOVLENIE_PROMPT_MARKERS:
        assert marker in text, f"в промпте {name} нет маркера {marker!r}"


def test_postanovlenie_encoding_is_clean(
    loaded_postanovlenie: tuple[str, dict[str, Any]],
) -> None:
    name, _ = loaded_postanovlenie
    for suffix in (".json", ".prompt.md"):
        path = TEMPLATES_DIR / f"{name}{suffix}"
        raw = path.read_bytes()
        assert not raw.startswith(b"\xef\xbb\xbf"), f"BOM в {path.name}"
        assert b"\r\n" not in raw, f"CRLF в {path.name}"
        text = raw.decode("utf-8")
        assert "\ufffd" not in text, f"U+FFFD в {path.name}"
        assert not re.search(r"\?{5,}", text), f"серия '?' в {path.name}"


def test_postanovlenie_have_no_invented_case_identifiers(
    loaded_postanovlenie: tuple[str, dict[str, Any]],
) -> None:
    name, template = loaded_postanovlenie
    blob = json.dumps(template, ensure_ascii=False)
    prompt = (TEMPLATES_DIR / f"{name}.prompt.md").read_text(encoding="utf-8")
    text = blob + "\n" + prompt
    assert not re.search(r"\b\d+-\d+/\d{4}\b", text), f"Найден номер дела-пример в {name}"
    assert not re.search(
        r"\b\d[\d\s]*\d\s*(?:руб\.|рублей|₽)\b", text, re.IGNORECASE
    ), f"Найдена сумма-пример в {name}"
    assert not re.search(
        r"\b(Иванов|Петров|Сидоров|Петрова|Иванова)\b", text
    ), f"Найдено ФИО-пример в {name}"


def test_loader_accepts_postanovlenie_templates() -> None:
    settings = Settings(templates_dir=TEMPLATES_DIR)
    for name in POSTANOVLENIE_TEMPLATE_NAMES:
        template = load_template(settings, name=name)
        assert template["id"] == name
        assert template["sections"]
        assert template["required_elements"]

