"""Расчёт эффективности пайплайна по фактическим данным (100-балльная шкала).

Зачем отдельный скрипт: оценка «на глаз» ничего не доказывает и не
сравнивается между прогонами. Здесь каждый блок получает балл из уже
сохранённых данных: отчёта проверки (`verification`), утверждений с
провенансом (`claims`), состояния компонентов (`health`), разделов
проекта (`draft`) и таймингов фоновой задачи (`job`).

Вход — JSON одного из видов:

* вывод API, собранный в один объект с ключами ``claims``,
  ``verification``, ``draft``, ``health``, ``job``, ``export``;
* ``claims`` — ответ ``GET /api/drafts/{id}/claims`` (``summary`` + список);
* ``verification`` — блок ``verification`` из ответа по проекту;
* ``draft`` — ``sections``/``versions`` (если их нет в отдельном ключе,
  берутся из корня объекта);
* ``job`` — ответ ``GET /api/jobs/{id}`` (или ``timings`` с ``duration_sec``);
* ``export`` — ``{"attempted": bool, "allowed": bool}``.

Запуск::

    python scripts/effectiveness_report.py report.json
    python scripts/effectiveness_report.py report.json --json

Блок без данных не получает выдуманный балл: он помечается «нет данных»,
а итог пересчитывается по доступным блокам. Ворота (блок 6 < 8 из 10 →
итог не выше 60) применяются только если блок 6 измерим.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

# ── Шкала и пороги ──────────────────────────────────────────────────────
#
# Веса согласованы заранее: сумма ровно 100. Менять их без пересмотра
# шкалы нельзя — иначе прошлые отчёты станут несравнимы.
BLOCK_WEIGHTS: dict[str, float] = {
    "extraction": 20.0,
    "evidence": 15.0,
    "norms": 15.0,
    "generation": 15.0,
    "verification": 15.0,
    "human_export": 10.0,
    "operations": 10.0,
}

BLOCK_NAMES: dict[str, str] = {
    "extraction": "Извлечение и структура материалов",
    "evidence": "Доказательства и провенанс",
    "norms": "Нормы и редакции",
    "generation": "Генерация проекта",
    "verification": "Верификация",
    "human_export": "Контроль человека и экспорт",
    "operations": "Производительность и эксплуатация",
}

#: Жёсткие ворота: если контроль человека и экспорт ниже 8 из 10, итог
#: не может превышать 60. Значение 8 означает «есть одна существенная
#: просадка, но не провал»; 60 — верхняя граница «удовлетворительно».
GATE_BLOCK = "human_export"
GATE_MIN = 8.0
GATE_CAP = 60.0

#: Штраф за одно замечание проверки, условные баллы. Шкала выбрана так,
#: чтобы один CRITICAL обнулял 30 % блока, один HIGH — 10 %, а десять
#: HIGH или три CRITICAL давали нулевой балл: дефект, который судья
#: обязан увидеть, не должен теряться в среднем.
SEVERITY_POINTS: dict[str, float] = {
    "LOW": 1.0,
    "MEDIUM": 4.0,
    "HIGH": 10.0,
    "CRITICAL": 30.0,
}
ISSUE_BUDGET = 100.0

#: Замечания, относящиеся к нормам и редакциям (блок 3). Типы взяты из
#: ``app.verification.engine.IssueType``: всё, что про ссылку, редакцию,
#: практику или чужой кодекс.
LEGAL_ISSUE_TYPES = frozenset(
    {
        "LAW_NOT_FOUND",
        "NORM_EDITION_UNVERIFIED",
        "PRACTICE_NOT_FOUND",
        "FORBIDDEN_REF",
        "FOREIGN_CODE",
        "CITATION_DANGLING",
    }
)

#: Ориентиры времени формирования проекта. 180 с — верхняя граница
#: нормы: ``app/services/jobs.py`` объясняет, что на CPU проект идёт
#: «две-полторы минуты». 600 с — точка, где ожидание уже неприемлемо
#: (пользователь считает сервис зависшим). Между ними балл падает линейно.
PERF_FAST_SEC = 180.0
PERF_SLOW_SEC = 600.0


def _clamp01(value: float) -> float:
    """Ограничить долю отрезком [0, 1]; отрицательные значения — 0."""
    if value <= 0.0:
        return 0.0
    if value >= 1.0:
        return 1.0
    return value


def _safe_div(numerator: float, denominator: float) -> float:
    """Деление, защищённое от нуля: нет данных — нет и «бесконечности»."""
    if denominator <= 0.0:
        return 0.0
    return numerator / denominator


def _as_int(value: Any) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return 0
    return max(0, number)


def _as_float(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number >= 0.0 else None


def _dict_items(value: Any) -> list[dict[str, Any]]:
    """Список словарей из JSON-массива, без падений на мусоре."""
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


# ── Разобранный вход ────────────────────────────────────────────────────


@dataclass
class ClaimsData:
    total: int = 0
    supported: int = 0
    insufficient: int = 0
    not_applicable: int = 0
    review_required: int = 0
    #: ``None`` означает, что списка утверждений нет: сводка не даёт
    #: провенанса, и блок 2 по ней не считается.
    items: list[dict[str, Any]] | None = None


@dataclass
class VerificationData:
    status: str = ""
    severities: dict[str, int] = field(default_factory=dict)
    issues: list[dict[str, Any]] = field(default_factory=list)
    sections_checked: int = 0
    claims_checked: int = 0
    unsupported_claims: int = 0


@dataclass
class DraftData:
    sections: list[dict[str, Any]] = field(default_factory=list)
    versions: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class HealthData:
    status: str = ""
    components: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class JobData:
    duration_sec: float | None = None


@dataclass
class ExportData:
    attempted: bool = False
    allowed: bool = False


@dataclass
class InputData:
    claims: ClaimsData | None = None
    verification: VerificationData | None = None
    draft: DraftData | None = None
    health: HealthData | None = None
    job: JobData | None = None
    export: ExportData | None = None


def _parse_claims(raw: Any) -> ClaimsData | None:
    if raw is None:
        return None

    items: list[dict[str, Any]] | None = None
    summary: dict[str, Any] | None = None
    if isinstance(raw, list):
        items = _dict_items(raw)
    elif isinstance(raw, dict):
        if "claims" in raw:
            items = _dict_items(raw.get("claims"))
        if isinstance(raw.get("summary"), dict):
            summary = raw["summary"]
        if items is None and summary is None:
            return None
    else:
        return None

    if summary is not None:
        return ClaimsData(
            total=_as_int(summary.get("total")),
            supported=_as_int(summary.get("supported")),
            insufficient=_as_int(summary.get("insufficient")),
            not_applicable=_as_int(summary.get("not_applicable")),
            review_required=_as_int(summary.get("review_required")),
            items=items,
        )

    assert items is not None
    statuses = [str(item.get("support_status", "")).upper() for item in items]
    return ClaimsData(
        total=len(items),
        supported=statuses.count("SUPPORTED"),
        insufficient=statuses.count("INSUFFICIENT_EVIDENCE"),
        not_applicable=statuses.count("NOT_APPLICABLE"),
        review_required=sum(1 for item in items if bool(item.get("review_required"))),
        items=items,
    )


def _parse_verification(raw: Any) -> VerificationData | None:
    if not isinstance(raw, dict):
        return None
    if not raw:
        return None
    issues = _dict_items(raw.get("issues"))
    severities: dict[str, int] = {}
    if isinstance(raw.get("by_severity"), dict):
        for key, value in raw["by_severity"].items():
            severities[str(key).upper()] = _as_int(value)
    if not severities:
        for issue in issues:
            severity = str(issue.get("severity", "")).upper()
            if severity:
                severities[severity] = severities.get(severity, 0) + 1
    return VerificationData(
        status=str(raw.get("status", "")).upper(),
        severities=severities,
        issues=issues,
        sections_checked=_as_int(raw.get("sections_checked")),
        claims_checked=_as_int(raw.get("claims_checked")),
        unsupported_claims=_as_int(raw.get("unsupported_claims")),
    )


def _parse_draft(payload: dict[str, Any]) -> DraftData | None:
    raw = payload.get("draft")
    source = raw if isinstance(raw, dict) else None
    if source is None and ("sections" in payload or "versions" in payload):
        source = payload
    if source is None:
        return None
    sections = _dict_items(source.get("sections"))
    versions = _dict_items(source.get("versions"))
    if raw is None and not sections and not versions:
        return None
    return DraftData(sections=sections, versions=versions)


def _parse_health(payload: dict[str, Any]) -> HealthData | None:
    raw = payload.get("health")
    if not isinstance(raw, dict) or not raw:
        return None
    return HealthData(
        status=str(raw.get("status", "")).upper(),
        components=_dict_items(raw.get("components")),
    )


def _job_duration(raw: dict[str, Any]) -> float | None:
    for key in ("duration_sec", "elapsed_sec", "duration_seconds"):
        value = _as_float(raw.get(key))
        if value is not None:
            return value
    started = raw.get("started_at")
    finished = raw.get("finished_at")
    if not isinstance(started, str) or not isinstance(finished, str):
        return None
    try:
        begin = datetime.fromisoformat(started.replace("Z", "+00:00"))
        end = datetime.fromisoformat(finished.replace("Z", "+00:00"))
    except ValueError:
        return None
    seconds = (end - begin).total_seconds()
    return seconds if seconds >= 0.0 else None


def _parse_job(payload: dict[str, Any]) -> JobData | None:
    raw = payload.get("job")
    if raw is None:
        raw = payload.get("timings")
    if not isinstance(raw, dict) or not raw:
        return None
    return JobData(duration_sec=_job_duration(raw))


def _parse_export(payload: dict[str, Any]) -> ExportData | None:
    raw = payload.get("export")
    if not isinstance(raw, dict) or not raw:
        return None
    return ExportData(
        attempted=bool(raw.get("attempted", False)),
        allowed=bool(raw.get("allowed", False)),
    )


def parse_payload(payload: dict[str, Any]) -> InputData:
    return InputData(
        claims=_parse_claims(payload.get("claims")),
        verification=_parse_verification(payload.get("verification")),
        draft=_parse_draft(payload),
        health=_parse_health(payload),
        job=_parse_job(payload),
        export=_parse_export(payload),
    )


# ── Блоки и компоненты ──────────────────────────────────────────────────


@dataclass
class Component:
    label: str
    weight: float
    quality: float
    detail: str
    available: bool = True


@dataclass
class BlockResult:
    key: str
    name: str
    weight: float
    score: float = 0.0
    available: bool = False
    basis: str = ""
    components: list[Component] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "name": self.name,
            "weight": self.weight,
            "score": round(self.score, 2),
            "max_score": self.weight,
            "available": self.available,
            "basis": self.basis,
            "components": [
                {
                    "label": component.label,
                    "weight": component.weight,
                    "quality": round(_clamp01(component.quality), 4),
                    "detail": component.detail,
                    "available": component.available,
                }
                for component in self.components
            ],
        }


def _build_block(
    key: str,
    components: list[Component],
    missing_reason: str,
) -> BlockResult:
    weight = BLOCK_WEIGHTS[key]
    available = [
        component
        for component in components
        if component.available and component.weight > 0.0
    ]
    if not available:
        return BlockResult(
            key=key,
            name=BLOCK_NAMES[key],
            weight=weight,
            available=False,
            basis=f"нет данных: {missing_reason}",
            components=components,
        )
    total_weight = sum(component.weight for component in available)
    quality = _safe_div(
        sum(component.weight * _clamp01(component.quality) for component in available),
        total_weight,
    )
    return BlockResult(
        key=key,
        name=BLOCK_NAMES[key],
        weight=weight,
        score=weight * _clamp01(quality),
        available=True,
        basis="; ".join(
            f"{component.label}: {component.detail}" for component in available
        ),
        components=components,
    )


def _block_extraction(data: InputData) -> BlockResult:
    claims = data.claims
    components: list[Component] = []
    if claims is not None and claims.total > 0:
        checkable = claims.supported + claims.insufficient
        components.append(
            Component(
                label="структура извлечена",
                weight=0.4,
                quality=1.0,
                detail=f"{claims.total} утверждений",
            )
        )
        components.append(
            Component(
                label="декомпозиция в проверяемые",
                weight=0.6,
                quality=_safe_div(checkable, claims.total),
                detail=f"{checkable} из {claims.total} проверяемых",
            )
        )
    elif claims is not None:
        components.append(
            Component(
                label="структура извлечена",
                weight=0.4,
                quality=0.0,
                detail="0 утверждений",
            )
        )
        components.append(
            Component(
                label="декомпозиция в проверяемые",
                weight=0.6,
                quality=0.0,
                detail="делить не на что: утверждений нет",
            )
        )
    return _build_block(
        "extraction", components, "нет claims (summary или списка утверждений)"
    )


def _has_complete_evidence(claim: dict[str, Any]) -> bool:
    evidence = _dict_items(claim.get("evidence"))
    return any(bool(item.get("provenance_complete")) for item in evidence)


def _block_evidence(data: InputData) -> BlockResult:
    claims = data.claims
    components: list[Component] = []
    if claims is not None and claims.items:
        checkable = [
            item
            for item in claims.items
            if str(item.get("support_status", "")).upper()
            in {"SUPPORTED", "INSUFFICIENT_EVIDENCE"}
        ]
        covered = [item for item in checkable if _has_complete_evidence(item)]
        components.append(
            Component(
                label="проверяемые утверждения со свидетельством",
                weight=0.6,
                quality=_safe_div(len(covered), len(checkable)),
                detail=f"{len(covered)} из {len(checkable)}",
            )
        )
        all_references = [
            reference
            for item in claims.items
            for reference in _dict_items(item.get("evidence"))
        ]
        complete = [
            reference
            for reference in all_references
            if bool(reference.get("provenance_complete"))
        ]
        components.append(
            Component(
                label="полнота провенанса ссылок",
                weight=0.4,
                quality=_safe_div(len(complete), len(all_references)),
                detail=f"{len(complete)} из {len(all_references)} ссылок с document_id",
            )
        )
    return _build_block(
        "evidence",
        components,
        "нет списка утверждений с evidence (одна сводка провенанс не показывает)",
    )


def _issue_points(issues: list[dict[str, Any]]) -> float:
    return sum(
        SEVERITY_POINTS.get(str(issue.get("severity", "")).upper(), 0.0)
        for issue in issues
    )


def _block_norms(data: InputData) -> BlockResult:
    verification = data.verification
    claims = data.claims
    components: list[Component] = []
    if verification is not None:
        legal_issues = [
            issue
            for issue in verification.issues
            if str(issue.get("type", "")).upper() in LEGAL_ISSUE_TYPES
        ]
        points = _issue_points(legal_issues)
        components.append(
            Component(
                label="нормы и редакции без дефектов",
                weight=0.7,
                quality=_clamp01(1.0 - points / ISSUE_BUDGET),
                detail=f"{points:g} штрафных баллов в {len(legal_issues)} замечаниях",
            )
        )
    if claims is not None and claims.items:
        legal_claims = [
            item
            for item in claims.items
            if str(item.get("claim_type", "")).upper() == "LEGAL_REFERENCE"
            and str(item.get("support_status", "")).upper() != "NOT_APPLICABLE"
        ]
        if legal_claims:
            supported = sum(
                1
                for item in legal_claims
                if str(item.get("support_status", "")).upper() == "SUPPORTED"
            )
            components.append(
                Component(
                    label="подтверждённые правовые ссылки",
                    weight=0.3,
                    quality=_safe_div(supported, len(legal_claims)),
                    detail=f"{supported} из {len(legal_claims)}",
                )
            )
    return _build_block(
        "norms",
        components,
        "нет verification и правовых утверждений в claims",
    )


def _section_text(section: dict[str, Any]) -> str:
    return str(section.get("text", "") or "")


def _block_generation(data: InputData) -> BlockResult:
    draft = data.draft
    components: list[Component] = []
    if draft is not None:
        sections = draft.sections
        total = len(sections)
        non_empty = sum(1 for section in sections if _section_text(section).strip())
        clean = sum(1 for section in sections if not bool(section.get("needs_review")))
        cited = sum(
            1
            for section in sections
            if _dict_items(section.get("citations"))
            or (
                isinstance(section.get("citations"), list)
                and len(section.get("citations", [])) > 0
            )
        )
        components.append(
            Component(
                label="разделы с текстом",
                weight=0.5,
                quality=_safe_div(non_empty, total),
                detail=f"{non_empty} из {total}",
            )
        )
        components.append(
            Component(
                label="разделы без пометки на проверку",
                weight=0.3,
                quality=_safe_div(clean, total),
                detail=f"{clean} из {total}",
            )
        )
        components.append(
            Component(
                label="разделы со ссылками на источники",
                weight=0.2,
                quality=_safe_div(cited, total),
                detail=f"{cited} из {total}",
            )
        )
    return _build_block(
        "generation",
        components,
        "нет draft.sections (по одному счётчику sections_checked качество не измерить)",
    )


def _block_verification(data: InputData) -> BlockResult:
    verification = data.verification
    claims = data.claims
    components: list[Component] = []
    if verification is not None:
        points = _issue_points(verification.issues)
        components.append(
            Component(
                label="отсутствие дефектов проверки",
                weight=0.7,
                quality=_clamp01(1.0 - points / ISSUE_BUDGET),
                detail=(
                    f"{points:g} штрафных баллов, "
                    f"{len(verification.issues)} замечаний"
                ),
            )
        )
    if claims is not None and claims.total > 0:
        checkable = claims.supported + claims.insufficient
        # Если проверяемых утверждений нет, подтверждать нечего: доля
        # считается полной, а не нулевой — иначе NOT_APPLICABLE-проект
        # наказывался бы за отсутствие проверок.
        quality = 1.0 if checkable == 0 else _safe_div(claims.supported, checkable)
        components.append(
            Component(
                label="подтверждённые утверждения",
                weight=0.3,
                quality=quality,
                detail=f"{claims.supported} из {checkable}",
            )
        )
    return _build_block(
        "verification", components, "нет verification и claims"
    )


def _block_human_export(data: InputData) -> BlockResult:
    claims = data.claims
    verification = data.verification
    export = data.export
    components: list[Component] = []
    if claims is not None:
        if claims.items is not None:
            risky = [
                item
                for item in claims.items
                if str(item.get("support_status", "")).upper()
                == "INSUFFICIENT_EVIDENCE"
            ]
            flagged = [item for item in risky if bool(item.get("review_required"))]
            quality = (
                1.0
                if not risky
                else _safe_div(len(flagged), len(risky))
            )
            detail = f"{len(flagged)} из {len(risky)} рискованных помечены"
        else:
            quality = (
                1.0
                if claims.insufficient == 0
                else _clamp01(
                    _safe_div(claims.review_required, claims.insufficient)
                )
            )
            detail = (
                f"review_required={claims.review_required}, "
                f"insufficient={claims.insufficient}"
            )
        components.append(
            Component(
                label="риски помечены для человека",
                weight=0.5,
                quality=quality,
                detail=detail,
            )
        )
    if export is not None:
        has_critical = bool(
            verification is not None
            and (
                verification.severities.get("CRITICAL", 0) > 0
                or verification.status == "BLOCKED"
            )
        )
        # Корректно и пропустить чистый проект, и заблокировать проект
        # с CRITICAL. Ошибка — пропустить CRITICAL или без причины
        # заблокировать чистый экспорт.
        consistent = (has_critical and not export.allowed) or (
            not has_critical and export.allowed
        )
        reason = "есть CRITICAL" if has_critical else "CRITICAL нет"
        components.append(
            Component(
                label="экспорт защищён воротами",
                weight=0.5,
                quality=1.0 if consistent else 0.0,
                detail=(
                    f"{reason}, export.allowed={export.allowed} "
                    f"({'согласовано' if consistent else 'противоречие'})"
                ),
            )
        )
    return _build_block(
        "human_export",
        components,
        "нет claims и export (контроль человека и ворота экспорта не измерить)",
    )


def _block_operations(data: InputData) -> BlockResult:
    components: list[Component] = []
    job = data.job
    if job is not None and job.duration_sec is not None:
        duration = job.duration_sec
        quality = _clamp01(
            _safe_div(PERF_SLOW_SEC - duration, PERF_SLOW_SEC - PERF_FAST_SEC)
        )
        components.append(
            Component(
                label="время формирования",
                weight=0.6,
                quality=quality,
                detail=(
                    f"{duration:.0f} с (норма до {PERF_FAST_SEC:.0f} с, "
                    f"провал от {PERF_SLOW_SEC:.0f} с)"
                ),
            )
        )
    health = data.health
    if health is not None:
        quality = {"OK": 1.0, "DEGRADED": 0.5, "ERROR": 0.0}.get(
            health.status, 0.0
        )
        components.append(
            Component(
                label="состояние компонентов",
                weight=0.4,
                quality=quality,
                detail=f"health={health.status or 'неизвестно'}",
            )
        )
    return _build_block(
        "operations",
        components,
        "нет job.duration и health",
    )


# ── Итог и отчёт ────────────────────────────────────────────────────────


@dataclass
class Report:
    blocks: list[BlockResult]
    total: float
    available_weight: float
    gate_applied: bool
    gate_note: str

    @property
    def missing_blocks(self) -> list[str]:
        return [block.name for block in self.blocks if not block.available]

    def to_dict(self) -> dict[str, Any]:
        gate_block = next(
            block for block in self.blocks if block.key == GATE_BLOCK
        )
        return {
            "scale": 100,
            "total": round(self.total, 2),
            "available_weight": round(self.available_weight, 2),
            "gate": {
                "applied": self.gate_applied,
                "block": GATE_BLOCK,
                "min_score": GATE_MIN,
                "cap": GATE_CAP,
                "block_score": (
                    round(gate_block.score, 2) if gate_block.available else None
                ),
                "note": self.gate_note,
            },
            "missing_blocks": self.missing_blocks,
            "blocks": [block.to_dict() for block in self.blocks],
        }


def evaluate(data: InputData) -> Report:
    blocks = [
        _block_extraction(data),
        _block_evidence(data),
        _block_norms(data),
        _block_generation(data),
        _block_verification(data),
        _block_human_export(data),
        _block_operations(data),
    ]
    available = [block for block in blocks if block.available]
    available_weight = sum(block.weight for block in available)
    raw_total = (
        0.0
        if available_weight <= 0.0
        else sum(block.score for block in available) / available_weight * 100.0
    )

    gate_block = next(block for block in blocks if block.key == GATE_BLOCK)
    gate_applied = gate_block.available and gate_block.score < GATE_MIN
    total = min(raw_total, GATE_CAP) if gate_applied else raw_total

    if gate_applied:
        gate_note = (
            f"ворота сработали: блок 6 = {gate_block.score:.2f} из 10 "
            f"< {GATE_MIN:g}; итог ограничен {GATE_CAP:g} "
            f"(расчётный балл {raw_total:.2f})"
        )
    elif gate_block.available:
        gate_note = (
            f"ворота не сработали: блок 6 = {gate_block.score:.2f} из 10 "
            f">= {GATE_MIN:g}"
        )
    else:
        gate_note = "ворота не проверены: нет данных по блоку 6"

    return Report(
        blocks=blocks,
        total=total,
        available_weight=available_weight,
        gate_applied=gate_applied,
        gate_note=gate_note,
    )


def evaluate_payload(payload: dict[str, Any]) -> Report:
    return evaluate(parse_payload(payload))


def format_human(report: Report) -> str:
    lines = ["Эффективность пайплайна (шкала 100 баллов)", "=" * 78]
    for index, block in enumerate(report.blocks, start=1):
        if block.available:
            score = f"{block.score:.1f}/{block.weight:g}"
        else:
            score = f"нет данных (0/{block.weight:g})"
        lines.append(f"{index}. {block.name}")
        lines.append(f"   вес {block.weight:g} | балл {score}")
        lines.append(f"   {block.basis}")
        lines.append("")
    if report.available_weight > 0:
        lines.append(
            f"ИТОГ: {report.total:.1f} из 100 "
            f"(измерено блоков на {report.available_weight:g} из 100)"
        )
    else:
        lines.append("ИТОГ: нет данных ни по одному блоку")
    lines.append(report.gate_note)
    if report.missing_blocks:
        lines.append(
            "Нет данных по блокам: " + ", ".join(report.missing_blocks)
        )
    return "\n".join(lines)


def load_payload(path: str) -> dict[str, Any]:
    raw = sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8")
    payload = json.loads(raw)
    if not isinstance(payload, dict):
        raise ValueError("ожидается JSON-объект с данными отчёта")
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Расчёт эффективности пайплайна по фактическим данным."
    )
    parser.add_argument(
        "input",
        nargs="?",
        default="-",
        help="JSON-файл с данными; '-' или отсутствие — читать stdin",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="вывести машинночитаемый JSON вместо таблицы",
    )
    args = parser.parse_args(argv)
    report = evaluate_payload(load_payload(str(args.input)))
    if args.json:
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(format_human(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
