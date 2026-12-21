"""Сборка учителя: mock по умолчанию, провайдер — через app.llm.

Проверяется главное: платформа не создаёт второй клиент к модели и не
обходит запрет облака, который уже реализован в app.llm.
"""

from __future__ import annotations

import pytest

from app.distillation.config import DistillationSettings
from app.distillation.teacher.base import TeacherError
from app.distillation.teacher.factory import build_teacher
from app.distillation.teacher.local import LocalTeacher
from app.distillation.teacher.mock import MockTeacher


class _FakeProvider:
    name = "fake"

    async def health(self) -> bool:
        return True

    async def generate(self, request: object) -> object:  # pragma: no cover - не вызывается
        raise AssertionError("не должен вызываться в этом тесте")


def test_mock_is_default() -> None:
    teacher = build_teacher(DistillationSettings())
    assert isinstance(teacher, MockTeacher)


def test_non_mock_wraps_real_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    provider = _FakeProvider()
    monkeypatch.setattr(
        "app.distillation.teacher.factory.build_llm_provider",
        lambda settings=None: provider,
    )
    teacher = build_teacher(DistillationSettings(teacher_provider="ollama"))
    assert isinstance(teacher, LocalTeacher)


def test_missing_provider_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "app.distillation.teacher.factory.build_llm_provider",
        lambda settings=None: None,
    )
    with pytest.raises(TeacherError, match="провайдер"):
        build_teacher(DistillationSettings(teacher_provider="ollama"))
