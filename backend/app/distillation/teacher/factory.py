"""Сборка учителя по настройкам.

Отдельной фабрики провайдеров здесь нет намеренно: ``app.llm`` уже
выбирает реализацию (mock / ollama / OpenAI-совместимый) и сам запрещает
облако без явного флага. Учитель — это обёртка над готовым провайдером,
а не второй способ ходить в сеть.

Из этого следует важное: «API-учитель» не отдельный класс. Это тот же
``LocalTeacher`` поверх облачного провайдера, когда он разрешён
конфигурацией. Дублировать клиент означало бы обойти проверки ``app.llm``.
"""

from __future__ import annotations

from app.config import Settings
from app.distillation.config import DistillationSettings
from app.distillation.teacher.base import TeacherError, TeacherProvider
from app.distillation.teacher.local import LocalTeacher
from app.distillation.teacher.mock import MockTeacher
from app.llm import build_llm_provider

MOCK = "mock"


def build_teacher(
    settings: DistillationSettings,
    *,
    llm_settings: Settings | None = None,
) -> TeacherProvider:
    """Создать учителя: mock или обёртку над выбранным LLM-провайдером."""
    if settings.teacher_provider == MOCK:
        return MockTeacher()
    provider = build_llm_provider(llm_settings)
    if provider is None:
        msg = f"провайдер для учителя не создан: {settings.teacher_provider}"
        raise TeacherError(msg)
    return LocalTeacher(provider)
