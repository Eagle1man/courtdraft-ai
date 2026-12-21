"""DRAFT_PREFLIGHT — контракт готовности к подготовке проекта судебного решения.

Отдельный preflight для задачи генерации проекта документа. Не заменяет
ANSWER_PREFLIGHT: answer/preflight блокирует генерацию на уровне отдельных
фактов/цитат, а draft/preflight оценивает готовность секций проекта решения
и допускает частичную готовность (READY_WITH_GAPS).
"""

from __future__ import annotations

import re
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.agents.evidence_pack import EvidencePack

# Обязательные секции проекта судебного решения (фиксированный список из ТЗ).
JUDGMENT_SECTIONS: tuple[str, ...] = (
    "intro",
    "description",
    "facts",
    "evidence",
    "legal",
    "operative",
)

# Категории EvidencePack, которые считаются фактическим контекстом для секций
# «описание/факты». Используются только для детерминированной проверки наличия
# цитат/контекста, а не для извлечения новых фактов.
_FACTUAL_CATEGORIES: frozenset[str] = frozenset(
    {
        "claims",
        "objections",
        "established_facts",
        "disputed_facts",
        "protocol_findings",
    }
)
_EVIDENCE_CATEGORIES: frozenset[str] = frozenset({"evidence"})

_AMOUNT_DIGITS = re.compile(r"[^\d,]")


class DraftDecision(StrEnum):
    """Итоговое решение draft-preflight."""

    READY = "READY"
    READY_WITH_GAPS = "READY_WITH_GAPS"
    BLOCKED = "BLOCKED"


class DraftPreflightReport(BaseModel):
    """Отчёт о готовности к подготовке проекта судебного решения."""

    model_config = ConfigDict(frozen=True)

    task_type: Literal["DRAFT_DECISION"] = "DRAFT_DECISION"
    decision: DraftDecision
    requirements: list[str] = Field(default_factory=list)
    hard_blockers: list[str] = Field(default_factory=list)
    section_blockers: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    available_sections: list[str] = Field(default_factory=list)
    blocked_sections: list[str] = Field(default_factory=list)
    review_required: bool = False
    case_id: str
    run_id: str | None = None


class DraftGenerationBlocked(Exception):  # noqa: N818 - name fixed by spec
    """Генерация проекта решения заблокирована draft-preflight."""

    def __init__(self, report: DraftPreflightReport) -> None:
        reasons = "; ".join(report.hard_blockers) or "причина не указана"
        super().__init__(f"DRAFT_PREFLIGHT BLOCKED: {reasons}")
        self.report = report


def _normalize_amount(value: str) -> str:
    """Нормализует сумму для сравнения на конфликт.

    Возвращает строку вида "12345.67" или пустую строку, если число не читается.
    Нормализация нужна только для детерминированного сравнения значений, а не
    для вычислений в документе.
    """
    raw = _AMOUNT_DIGITS.sub("", value).replace(",", ".")
    if not raw:
        return ""
    try:
        number = float(raw)
    except ValueError:
        return ""
    if number <= 0:
        return ""
    # Отбрасываем незначащие хвосты, но сохраняем копейки при наличии.
    if number.is_integer():
        return str(int(number))
    return f"{number:.2f}".rstrip("0").rstrip(".")


def _distinct_amounts(pack: EvidencePack) -> list[str]:
    """Возвращает список различных нормализованных сумм из пакета."""
    seen: list[str] = []
    for amount in pack.amounts:
        normalized = _normalize_amount(amount)
        if not normalized:
            continue
        if normalized not in seen:
            seen.append(normalized)
    return seen


def _has_nonempty_context(pack: EvidencePack, categories: frozenset[str]) -> bool:
    """Проверяет, есть ли в указанных категориях хотя бы одна непустая цитата."""
    for item in pack.items:
        if item.category not in categories:
            continue
        if item.text.strip():
            return True
    return False


def _sections_for_kind(document_kind: str) -> list[str]:
    """Возвращает обязательные секции для типа документа.

    Для неизвестного типа возвращается базовый набор judgment, чтобы не
    выдумывать новые секции и сохранить предсказуемое поведение.
    """
    if document_kind == "judgment":
        return list(JUDGMENT_SECTIONS)
    return list(JUDGMENT_SECTIONS)


def _has_amount_conflict_gap(pack: EvidencePack) -> bool:
    """Ищет в gaps явную пометку о противоречии сумм.

    Разные суммы в деле — норма (долг, неустойка, пошлина). Противоречием
    считается только явная пометка конфликта, иначе расчётный раздел
    блокировался бы почти на каждом реальном деле.
    """
    for gap in pack.gaps:
        lowered = gap.lower()
        if "сумм" in lowered and ("противореч" in lowered or "конфликт" in lowered):
            return True
    return False


def draft_preflight(
    pack: EvidencePack,
    case_id: str,
    document_kind: str = "judgment",
    run_id: str | None = None,
    *,
    amount_conflicts: bool = False,
) -> DraftPreflightReport:
    """Оценивает готовность материалов дела к генерации проекта решения.

    Решение детерминировано и строится только по данным EvidencePack.
    Отсутствие отдельных данных не блокирует весь документ, если остальные
    секции можно подготовить с пометкой о проверке.

    ``amount_conflicts`` передаётся вызывающим кодом, если ledger/трассировка
    уже обнаружили противоречие сумм. Без этого сигнала разные суммы
    трактуются как разные показатели дела, а не как конфликт.
    """
    sections = _sections_for_kind(document_kind)
    requirements: list[str] = []
    hard_blockers: list[str] = []
    section_blockers: list[str] = []
    warnings: list[str] = []
    blocked_sections: list[str] = []

    def block_section(section: str, reason: str) -> None:
        if section not in sections:
            return
        if section not in blocked_sections:
            blocked_sections.append(section)
        if reason not in section_blockers:
            section_blockers.append(reason)

    # 1) Нет материалов вообще — это жёсткий блокер всей генерации.
    if not pack.items:
        hard_blockers.append(
            "Материалы дела отсутствуют: "
            "нет ни одного документа или извлечённого пункта доказательств"
        )
        requirements.append(
            "Загрузите материалы дела или обеспечьте извлечение пунктов доказательств "
            "перед генерацией проекта"
        )
        return DraftPreflightReport(
            decision=DraftDecision.BLOCKED,
            requirements=requirements,
            hard_blockers=hard_blockers,
            section_blockers=section_blockers,
            warnings=warnings,
            available_sections=[],
            blocked_sections=list(sections),
            review_required=True,
            case_id=case_id,
            run_id=run_id,
        )

    # 2) Проверка фактического контекста (цитаты/текст) для фактической секции.
    if not _has_nonempty_context(pack, _FACTUAL_CATEGORIES):
        block_section(
            "facts",
            "Секция «facts» заблокирована: отсутствуют цитаты/контекст фактических обстоятельств",
        )
        warnings.append(
            "Нет подтверждённого фактического контекста (цитаты/текст) "
            "для секции фактических обстоятельств"
        )
        requirements.append(
            "Добавьте материалы с фактическими обстоятельствами или проверьте извлечение цитат"
        )

    # 3) Проверка контекста для секции доказательств.
    if not _has_nonempty_context(pack, _EVIDENCE_CATEGORIES):
        block_section(
            "evidence",
            "Секция «evidence» заблокирована: отсутствуют цитаты/контекст по доказательствам",
        )
        warnings.append("Нет подтверждённого контекста для секции доказательств")
        requirements.append("Добавьте доказательства с извлечённым текстом/цитатами")

    # 4) Сумма: отсутствие не блокирует весь документ, но блокирует расчётный раздел.
    distinct_amounts = _distinct_amounts(pack)
    if not distinct_amounts:
        block_section(
            "operative",
            "Секция «operative» заблокирована для расчёта: "
            "не подтверждена сумма требований/расчёта",
        )
        warnings.append(
            "Сумма не подтверждена: расчётный раздел требует проверки специалистом"
        )
        requirements.append("Подтвердите сумму требований/взыскания источником в материалах дела")
    elif amount_conflicts or _has_amount_conflict_gap(pack):
        # Противоречие/неоднозначность: сумму не выбираем, расчёт блокируем.
        block_section(
            "operative",
            "Секция «operative» заблокирована для расчёта: обнаружены противоречащие суммы",
        )
        warnings.append(
            "Обнаружены противоречащие суммы в материалах; сумма не выбрана автоматически"
        )
        requirements.append(
            "Проверьте и подтвердите единственную корректную сумму перед расчётом"
        )

    # 5) Дата: отсутствие не блокирует документ, но требует проверки.
    if not pack.dates:
        warnings.append("Отдельная дата не подтверждена в материалах; требуется проверка")
        requirements.append("Подтвердите значимые даты источником в материалах дела")

    available_sections = [section for section in sections if section not in blocked_sections]

    # Итоговое решение.
    if hard_blockers:
        decision = DraftDecision.BLOCKED
    elif blocked_sections or warnings:
        decision = DraftDecision.READY_WITH_GAPS
    else:
        decision = DraftDecision.READY

    return DraftPreflightReport(
        decision=decision,
        requirements=requirements,
        hard_blockers=hard_blockers,
        section_blockers=section_blockers,
        warnings=warnings,
        available_sections=available_sections,
        blocked_sections=blocked_sections,
        review_required=decision != DraftDecision.READY,
        case_id=case_id,
        run_id=run_id,
    )


# Соответствие секций draft-preflight ключам шаблонов судебных актов.
# Шаблоны используют свои названия (introductory/descriptive/established/
# motivating), а preflight говорит о юридических частях документа.
PREFLIGHT_TO_TEMPLATE_KEYS: dict[str, tuple[str, ...]] = {
    "intro": ("introductory",),
    "description": ("descriptive",),
    "facts": ("established",),
    "evidence": ("established",),
    "legal": ("motivating",),
    "operative": ("operative",),
}


def template_blockers(report: DraftPreflightReport) -> dict[str, str]:
    """Перевести заблокированные секции отчёта в ключи шаблона документа.

    Возвращает соответствие «ключ секции шаблона → причина блокировки».
    Нужно, чтобы генератор не тратил вызов модели на раздел, который
    preflight признал неготовым, и сохранил причину в результате.
    """
    blocked: dict[str, str] = {}
    reasons = " ".join(report.section_blockers).strip()
    for section in report.blocked_sections:
        for template_key in PREFLIGHT_TO_TEMPLATE_KEYS.get(section, ()):
            if template_key in blocked:
                continue
            blocked[template_key] = reasons or f"Раздел «{section}» заблокирован preflight"
    return blocked


def assert_draft_can_generate(report: DraftPreflightReport) -> None:
    """Разрешает генерацию, если документ не заблокирован целиком.

    Исключение выбрасывается только при decision == BLOCKED.
    READY_WITH_GAPS не блокирует генерацию: проблемные секции должны
    обрабатываться отдельно по отчёту preflight.
    """
    if report.decision == DraftDecision.BLOCKED:
        raise DraftGenerationBlocked(report)

