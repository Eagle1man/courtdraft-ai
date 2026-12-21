"""Контракт флагов Case Knowledge Wiki (P0-F): default OFF, без ACTIVE."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.config import CaseKnowledgeWikiMode, Settings


def test_ckb_defaults_are_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CASE_KNOWLEDGE_WIKI_ENABLED", raising=False)
    monkeypatch.delenv("CASE_KNOWLEDGE_WIKI_MODE", raising=False)
    settings = Settings(_env_file=None)
    assert settings.case_knowledge_wiki_enabled is False
    assert settings.case_knowledge_wiki_mode is CaseKnowledgeWikiMode.OFF


def test_ckb_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CASE_KNOWLEDGE_WIKI_ENABLED", "true")
    monkeypatch.setenv("CASE_KNOWLEDGE_WIKI_MODE", "build_only")
    settings = Settings(_env_file=None)
    assert settings.case_knowledge_wiki_enabled is True
    assert settings.case_knowledge_wiki_mode is CaseKnowledgeWikiMode.BUILD_ONLY


def test_ckb_active_mode_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CASE_KNOWLEDGE_WIKI_MODE", "active")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_ckb_mode_enum_has_no_active() -> None:
    assert [mode.value for mode in CaseKnowledgeWikiMode] == [
        "off",
        "build_only",
        "shadow",
        "manual_preview",
    ]
