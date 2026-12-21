"""Общие контракты Data Factory: валидатор и его результат.

Валидатор — чистая функция над примером. Он не ходит в сеть, не читает
файлы и не меняет пример: иначе проверку нельзя воспроизвести, а
«прошло» перестаёт что-либо значить.
"""

from __future__ import annotations

from enum import StrEnum, unique
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field

from app.distillation.schema import TrainingExample


class FactoryModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


@unique
class Severity(StrEnum):
    """Тяжесть замечания.

    ERROR блокирует пример, WARNING сохраняется в отчёте и не блокирует:
    смешивать их нельзя, иначе спорное замечание остановит весь датасет.
    """

    ERROR = "ERROR"
    WARNING = "WARNING"


class ValidationIssue(FactoryModel):
    """Одно замечание валидатора."""

    code: str = Field(min_length=1)
    message: str = Field(min_length=1)
    severity: Severity = Severity.ERROR
    field: str = ""


class ValidationResult(FactoryModel):
    """Результат проверки. ``passed`` выводится из замечаний, а не задаётся."""

    validator: str = Field(min_length=1)
    issues: list[ValidationIssue] = Field(default_factory=list)

    @property
    def passed(self) -> bool:
        """Прошёл ли пример: ни одного ERROR."""
        return all(issue.severity is not Severity.ERROR for issue in self.issues)

    def errors(self) -> list[ValidationIssue]:
        return [issue for issue in self.issues if issue.severity is Severity.ERROR]


class Validator(Protocol):
    """Интерфейс детерминированного валидатора."""

    name: str

    def validate(self, example: TrainingExample) -> ValidationResult: ...
