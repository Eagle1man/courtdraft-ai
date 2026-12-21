"""Расчёт метрик генерации проекта судебного акта.

Модуль считает только фактические метрики по переданным данным прогона.
Если данных для метрики нет (знаменатель равен нулю), значение равно None,
а не 0.0: отсутствие данных не означает нулевой результат.
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = [
    "DraftRun",
    "GenerationMetrics",
    "MetricValue",
    "SectionOutcome",
    "compute_metrics",
    "format_metrics",
]


# Статусы секции прогона генерации.
GENERATED = "GENERATED"
OUTPUT_TRUNCATED = "OUTPUT_TRUNCATED"
EMPTY_OUTPUT = "EMPTY_OUTPUT"
GENERATION_ERROR = "GENERATION_ERROR"
PREFLIGHT_BLOCKED = "PREFLIGHT_BLOCKED"
READY = "READY"

# Статусы preflight-решения.
PREFLIGHT_READY = "READY"
PREFLIGHT_READY_WITH_GAPS = "READY_WITH_GAPS"
PREFLIGHT_BLOCKED_DECISION = "BLOCKED"

# Секции, по которым была попытка генерации моделью.
_ATTEMPTED_STATUSES = frozenset(
    {GENERATED, OUTPUT_TRUNCATED, EMPTY_OUTPUT, GENERATION_ERROR}
)
# Секции, считающиеся началом реальной генерации.
_STARTED_STATUSES = frozenset({GENERATED, OUTPUT_TRUNCATED})


@dataclass(frozen=True, slots=True)
class SectionOutcome:
    """Фактический исход генерации одной секции."""

    section_key: str
    status: str
    chars: int = 0
    has_citations: bool = False


@dataclass(frozen=True, slots=True)
class DraftRun:
    """Фактические данные одного прогона генерации проекта."""

    case_id: str
    preflight_decision: str
    sections: list[SectionOutcome]
    document_completed: bool
    source_integrity_checked: int = 0
    source_integrity_valid: int = 0
    claims_checked: int = 0
    claims_supported: int = 0


@dataclass(frozen=True, slots=True)
class MetricValue:
    """Значение метрики с числителем и знаменателем.

    При нулевом знаменателе ``value`` равен ``None``, а ``note`` объясняет,
    почему метрика не рассчитана. Это предотвращает подмену «нет данных» нулём.
    """

    value: float | None
    numerator: int
    denominator: int
    note: str


@dataclass(frozen=True, slots=True)
class GenerationMetrics:
    """Набор метрик генерации по слоям preflight/generation/trust."""

    preflight_ready_rate: MetricValue
    generation_start_rate: MetricValue
    section_completion_rate: MetricValue
    draft_completion_rate: MetricValue
    truncation_rate: MetricValue
    empty_output_rate: MetricValue
    citation_coverage: MetricValue
    source_integrity_rate: MetricValue
    claim_support_rate: MetricValue


def _metric(
    numerator: int,
    denominator: int,
    *,
    note: str = "",
    zero_note: str = "нет данных",
) -> MetricValue:
    """Собрать метрику с безопасной обработкой нулевого знаменателя."""
    if denominator == 0:
        return MetricValue(
            value=None,
            numerator=numerator,
            denominator=denominator,
            note=zero_note,
        )
    return MetricValue(
        value=numerator / denominator,
        numerator=numerator,
        denominator=denominator,
        note=note,
    )


def compute_metrics(runs: list[DraftRun]) -> GenerationMetrics:
    """Рассчитать метрики генерации по списку прогонов.

    Формулы считаются только по фактическим данным ``runs``. Метрики с
    нулевым знаменателем возвращаются как ``None``.
    """
    total_runs = len(runs)

    preflight_ready = sum(1 for run in runs if run.preflight_decision == PREFLIGHT_READY)
    generation_started = sum(
        1
        for run in runs
        if any(section.status in _STARTED_STATUSES for section in run.sections)
    )
    draft_completed = sum(1 for run in runs if run.document_completed)

    sections = [section for run in runs for section in run.sections]
    generated_sections = [section for section in sections if section.status == GENERATED]
    attempted_sections = [
        section for section in sections if section.status in _ATTEMPTED_STATUSES
    ]
    non_blocked_sections = [
        section for section in sections if section.status != PREFLIGHT_BLOCKED
    ]

    truncated_sections = [
        section for section in sections if section.status == OUTPUT_TRUNCATED
    ]
    empty_sections = [section for section in sections if section.status == EMPTY_OUTPUT]
    cited_generated_sections = [
        section for section in generated_sections if section.has_citations
    ]

    source_integrity_checked = sum(run.source_integrity_checked for run in runs)
    source_integrity_valid = sum(run.source_integrity_valid for run in runs)
    claims_checked = sum(run.claims_checked for run in runs)
    claims_supported = sum(run.claims_supported for run in runs)

    return GenerationMetrics(
        preflight_ready_rate=_metric(preflight_ready, total_runs),
        generation_start_rate=_metric(generation_started, total_runs),
        section_completion_rate=_metric(len(generated_sections), len(non_blocked_sections)),
        draft_completion_rate=_metric(draft_completed, total_runs),
        truncation_rate=_metric(len(truncated_sections), len(attempted_sections)),
        empty_output_rate=_metric(len(empty_sections), len(attempted_sections)),
        citation_coverage=_metric(len(cited_generated_sections), len(generated_sections)),
        source_integrity_rate=_metric(source_integrity_valid, source_integrity_checked),
        claim_support_rate=_metric(claims_supported, claims_checked),
    )


def _format_value(metric: MetricValue) -> str:
    """Отформатировать значение метрики для markdown-таблицы."""
    if metric.value is None:
        return "n/a"
    return f"{metric.value:.2%}"


def _format_fraction(metric: MetricValue) -> str:
    """Отформатировать числитель/знаменатель метрики."""
    return f"{metric.numerator}/{metric.denominator}"


def format_metrics(metrics: GenerationMetrics) -> str:
    """Сформировать markdown-таблицу метрик с n/d и n/a."""
    rows: list[tuple[str, MetricValue]] = [
        ("Preflight ready rate", metrics.preflight_ready_rate),
        ("Generation start rate", metrics.generation_start_rate),
        ("Section completion rate", metrics.section_completion_rate),
        ("Draft completion rate", metrics.draft_completion_rate),
        ("Truncation rate", metrics.truncation_rate),
        ("Empty output rate", metrics.empty_output_rate),
        ("Citation coverage", metrics.citation_coverage),
        ("Source integrity rate", metrics.source_integrity_rate),
        ("Claim support rate", metrics.claim_support_rate),
    ]

    lines = [
        "| Метрика | Значение | n/d | Примечание |",
        "|---|---:|---:|---|",
    ]
    for name, metric in rows:
        note = metric.note or "-"
        lines.append(
            f"| {name} | {_format_value(metric)} | {_format_fraction(metric)} | {note} |"
        )
    return "\n".join(lines)
