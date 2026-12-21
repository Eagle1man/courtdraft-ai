"""Настройки CDTP. По умолчанию всё выключено.

Причина: платформа отправляет данные внешним моделям. Пока политика не
выбрана явно, любая отправка — ошибка. Выключенный по умолчанию модуль
нельзя «случайно включить» импортом.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from app.distillation.schema import SourceMode


class TeacherDataPolicy(BaseModel):
    """Что разрешено отправлять учителю (раздел 3.4 ТЗ).

    ``mode`` — потолок: если он SYNTHETIC, остальные режимы запрещены,
    даже когда их флаги включены. Два независимых переключателя нужны
    потому, что «данные публичные» и «данные обезличены» — разные
    правовые основания, и включать их одним флагом нельзя.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    mode: SourceMode = SourceMode.SYNTHETIC
    allow_public_data: bool = False
    allow_anonymized_case_data: bool = False
    allow_real_case_data: bool = Field(default=False, description="Всегда false в MVP")
    require_explicit_approval: bool = True

    def can_send(self, source_mode: SourceMode, *, has_approval: bool = False) -> bool:
        """Разрешена ли отправка данных этого типа учителю."""
        if source_mode is SourceMode.SYNTHETIC:
            return True
        if self.mode is SourceMode.SYNTHETIC:
            return False
        if source_mode is SourceMode.PUBLIC:
            return self.allow_public_data
        if source_mode is SourceMode.APPROVED_ANONYMIZED:
            if self.require_explicit_approval and not has_approval:
                return False
            return self.allow_anonymized_case_data
        return False


class DistillationSettings(BaseModel):
    """Настройки платформы. Секретов здесь нет: ключи живут в окружении."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    enabled: bool = False
    teacher_provider: str = "mock"
    max_parallel: int = Field(default=1, ge=1, le=16)
    budget_tokens: int = Field(default=0, ge=0, description="0 = без лимита")
    seed: int = 42
    policy: TeacherDataPolicy = Field(default_factory=TeacherDataPolicy)


DEFAULT_SETTINGS = DistillationSettings()
