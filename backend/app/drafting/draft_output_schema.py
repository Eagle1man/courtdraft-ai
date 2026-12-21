"""Контракт структурированного ответа генерации проекта судебного акта.

Схема фиксирует формат, который модель должна вернуть, а парсер/валидатор
проверить до попадания в evaluation и в оценку покрытия. Это граница
контракта, а не место для "додумывания" фактов или идентификаторов.

Важные ограничения:
- только структурная валидация (наличие полей, типы, пустые обязательные);
- никаких выдуманных ID и никаких обращений к БД/источникам доказательств;
- строковые литералы вместо native Enum, чтобы схема была стабильна и
  прозрачно сериализовалась в JSON Schema.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator, model_validator

CitationStatus = Literal["SUPPORTED", "UNSUPPORTED", "CONTRADICTED", "UNVERIFIABLE"]
DraftCitationsStatus = Literal["complete", "partial", "missing", "invalid"]


def _clean_text(value: str) -> str:
    """Нормализует строку для проверки "не пусто"."""
    return " ".join(value.split())


def _require_non_empty(value: str, field_name: str) -> str:
    cleaned = _clean_text(value)
    if not cleaned:
        raise ValueError(f"Поле '{field_name}' не может быть пустым")
    return cleaned


def _require_non_empty_items(values: list[str], field_name: str) -> list[str]:
    cleaned: list[str] = []
    for index, item in enumerate(values):
        text = _clean_text(item)
        if not text:
            raise ValueError(f"Элемент {index} в '{field_name}' не может быть пустым")
        cleaned.append(text)
    return cleaned


class DraftCitation(BaseModel):
    """Ссылка на источник в материалах дела.

    Принимает `document_id` или alias `doc_id` на входе; в объекте хранится
    каноническое поле `document_id`.
    """

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    document_id: str = Field(
        min_length=1,
        validation_alias=AliasChoices("document_id", "doc_id"),
        description="Идентификатор документа-источника (doc_id/document_id).",
    )
    page: int | None = Field(default=None, ge=1, description="Номер страницы источника.")
    paragraph: int | None = Field(
        default=None,
        ge=0,
        description="Номер абзаца/якоря источника, если он известен.",
    )
    quote: str = Field(min_length=1, description="Короткая цитата/фрагмент из источника.")
    start: int | None = Field(default=None, ge=0, description="Начальная позиция фрагмента.")
    end: int | None = Field(default=None, ge=0, description="Конечная позиция фрагмента.")
    evidence_id: str | None = Field(
        default=None,
        description="Идентификатор evidence-элемента, если он уже известен.",
    )

    @field_validator("document_id", "quote")
    @classmethod
    def _strip_required(cls, value: str, info: Any) -> str:
        return _require_non_empty(value, str(info.field_name))

    @field_validator("evidence_id")
    @classmethod
    def _strip_optional_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = _clean_text(value)
        return cleaned or None

    @model_validator(mode="after")
    def _check_span(self) -> DraftCitation:
        if self.start is not None and self.end is not None and self.start > self.end:
            raise ValueError("Поле 'start' не может быть больше 'end'")
        return self


class DraftClaim(BaseModel):
    """Проверяемое утверждение в проекте.

    Связи с фактами/доказательствами передаются как идентификаторы, но этот
    валидатор проверяет только их структурную форму, а не существование.
    """

    model_config = ConfigDict(extra="forbid")

    claim_id: str = Field(min_length=1, description="Идентификатор утверждения.")
    text: str = Field(min_length=1, description="Текст утверждения.")
    fact_ids: list[str] = Field(
        default_factory=list,
        description="ID фактов, на которые опирается утверждение.",
    )
    evidence_ids: list[str] = Field(
        default_factory=list,
        description="ID evidence-элементов, на которые опирается утверждение.",
    )
    evidence: list[dict[str, Any]] = Field(
        default_factory=list,
        description="Доказательства с провенансом (опционально, для переноса в citations).",
    )
    citation_status: CitationStatus = Field(
        description="Статус подтверждения: SUPPORTED/UNSUPPORTED/CONTRADICTED/UNVERIFIABLE.",
    )
    needs_review: bool = Field(
        default=False,
        description="Требует ли утверждение ручной проверки.",
    )

    @field_validator("claim_id", "text")
    @classmethod
    def _strip_required(cls, value: str, info: Any) -> str:
        return _require_non_empty(value, str(info.field_name))

    @field_validator("fact_ids", "evidence_ids")
    @classmethod
    def _clean_ids(cls, value: list[str], info: Any) -> list[str]:
        return _require_non_empty_items(value, str(info.field_name))


class DraftSection(BaseModel):
    """Раздел проекта судебного акта."""

    model_config = ConfigDict(extra="forbid")

    section_id: str = Field(min_length=1, description="Идентификатор раздела.")
    title: str = Field(min_length=1, description="Название раздела.")
    text: str = Field(min_length=1, description="Текст раздела.")
    citations: list[DraftCitation] = Field(
        default_factory=list,
        description="Цитаты раздела.",
    )
    claims: list[DraftClaim] = Field(
        default_factory=list,
        description="Утверждения раздела.",
    )

    @field_validator("section_id", "title", "text")
    @classmethod
    def _strip_required(cls, value: str, info: Any) -> str:
        return _require_non_empty(value, str(info.field_name))


class DraftNormRef(BaseModel):
    """Структурная ссылка на норму/материал, упомянутый в ответе."""

    model_config = ConfigDict(extra="forbid")

    norm_id: str | None = Field(default=None, description="Внутренний ID нормы, если есть.")
    title: str = Field(min_length=1, description="Название/обозначение нормы.")
    citation: str | None = Field(default=None, description="Текстовая ссылка/цитата на норму.")

    @field_validator("title")
    @classmethod
    def _strip_title(cls, value: str) -> str:
        return _require_non_empty(value, "title")

    @field_validator("norm_id", "citation")
    @classmethod
    def _strip_optional(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = _clean_text(value)
        return cleaned or None


class DraftFactRef(BaseModel):
    """Структурная ссылка на факт, упомянутый в ответе."""

    model_config = ConfigDict(extra="forbid")

    fact_id: str = Field(min_length=1, description="Идентификатор факта.")
    text: str | None = Field(default=None, description="Краткий текст факта.")
    source_ids: list[str] = Field(default_factory=list, description="ID источников факта.")

    @field_validator("fact_id")
    @classmethod
    def _strip_fact_id(cls, value: str) -> str:
        return _require_non_empty(value, "fact_id")

    @field_validator("text")
    @classmethod
    def _strip_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = _clean_text(value)
        return cleaned or None

    @field_validator("source_ids")
    @classmethod
    def _clean_source_ids(cls, value: list[str]) -> list[str]:
        return _require_non_empty_items(value, "source_ids")


class DraftAnswer(BaseModel):
    """Полный структурированный ответ draft-агента."""

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    answer: str = Field(min_length=1, description="Краткий ответ/итог генерации.")
    summary: str | None = Field(default=None, description="Опциональное краткое резюме.")
    sections: list[DraftSection] = Field(min_length=1, description="Разделы проекта.")
    citations: list[DraftCitation] = Field(
        default_factory=list,
        description="Цитаты верхнего уровня.",
    )
    facts: list[DraftFactRef] = Field(
        default_factory=list,
        description="Факты, использованные в ответе.",
    )
    norms: list[DraftNormRef] = Field(
        default_factory=list,
        description="Нормы, упомянутые в ответе.",
    )
    needs_review: list[str] = Field(
        default_factory=list,
        description="Пункты, требующие проверки человеком.",
    )
    gaps: list[str] = Field(
        default_factory=list,
        description="Пробелы/недостающие данные.",
    )
    citations_status: DraftCitationsStatus | None = Field(
        default=None,
        description="Сводный статус цитирования: complete/partial/missing/invalid.",
    )

    @field_validator("answer")
    @classmethod
    def _strip_answer(cls, value: str) -> str:
        return _require_non_empty(value, "answer")

    @field_validator("summary")
    @classmethod
    def _strip_summary(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = _clean_text(value)
        return cleaned or None

    @field_validator("needs_review", "gaps")
    @classmethod
    def _clean_markers(cls, value: list[str], info: Any) -> list[str]:
        return _require_non_empty_items(value, str(info.field_name))


@dataclass(slots=True)
class ValidationResult:
    """Результат структурной валидации ответа."""

    ok: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "errors": list(self.errors), "warnings": list(self.warnings)}


def answer_json_schema() -> dict[str, Any]:
    """JSON Schema для ответа draft-агента (контракт structured output)."""
    return DraftAnswer.model_json_schema()


def _format_loc(loc: tuple[object, ...]) -> str:
    if not loc:
        return "$"
    parts: list[str] = []
    for item in loc:
        if isinstance(item, int):
            parts.append(f"[{item}]")
        elif parts:
            parts.append(f".{item}")
        else:
            parts.append(str(item))
    return "".join(parts)


def validate_draft_answer(data: object) -> ValidationResult:
    """Валидирует структурированный ответ и возвращает ok/errors/warnings.

    Ошибки — структурные нарушения контракта. Предупреждения — подозрительные,
    но формально допустимые ситуации, которые полезно показать оператору/QA.
    """
    errors: list[str] = []
    warnings: list[str] = []

    if not isinstance(data, dict):
        return ValidationResult(
            ok=False,
            errors=["Ожидался JSON-объект с полями ответа draft-агента"],
            warnings=[],
        )

    try:
        answer = DraftAnswer.model_validate(data)
    except Exception as exc:  # noqa: BLE001 - превращаем ошибки схемы в отчёт
        from pydantic import ValidationError

        if isinstance(exc, ValidationError):
            for err in exc.errors():
                loc = _format_loc(tuple(err.get("loc", ())))
                msg = err.get("msg", "Ошибка валидации")
                errors.append(f"{loc}: {msg}")
        else:
            errors.append(str(exc))
        return ValidationResult(ok=False, errors=errors, warnings=warnings)

    # Структурные предупреждения: не выдумываем данные, но подсвечиваем риск.
    if not answer.citations and not any(section.citations for section in answer.sections):
        warnings.append("Нет ни одной цитаты: ответ будет сложно проверить по источникам")
    has_unlinked_claim = any(
        not claim.fact_ids and not claim.evidence_ids
        for section in answer.sections
        for claim in section.claims
    )
    if has_unlinked_claim:
        warnings.append("Есть утверждения без fact_ids и evidence_ids")
    has_any_citation = bool(answer.citations or any(s.citations for s in answer.sections))
    if answer.citations_status == "missing" and has_any_citation:
        warnings.append("citations_status='missing' при наличии citations")
    if answer.citations_status == "complete" and not has_any_citation:
        warnings.append("citations_status='complete' при отсутствии citations")

    return ValidationResult(ok=True, errors=[], warnings=warnings)


__all__ = [
    "CitationStatus",
    "DraftAnswer",
    "DraftCitation",
    "DraftCitationsStatus",
    "DraftClaim",
    "DraftFactRef",
    "DraftNormRef",
    "DraftSection",
    "ValidationResult",
    "answer_json_schema",
    "validate_draft_answer",
]
