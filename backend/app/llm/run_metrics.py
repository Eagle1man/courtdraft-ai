"""Сбор метрик прогона генерации и безопасная запись артефакта.

Модуль держит только маппинг и запись: без сетевых вызовов, без тяжёлых
зависимостей и без доступа к содержимому документов в артефакте.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

from app.llm.generation_metrics import (
    DraftRun,
    SectionOutcome,
    compute_metrics,
    format_metrics,
)

logger = logging.getLogger(__name__)

_SAFE_RUN_ID_RE = re.compile(r"[^A-Za-z0-9_-]+")
_MAX_RUN_ID_LEN = 128


def _sanitize_run_id(run_id: str) -> str:
    """Оставляет в run_id только безопасные символы имени файла."""
    cleaned = _SAFE_RUN_ID_RE.sub("_", str(run_id or "")).strip("._-")
    if not cleaned:
        cleaned = "run"
    return cleaned[:_MAX_RUN_ID_LEN]


def _coerce_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    try:
        return str(value)
    except Exception:  # noqa: BLE001
        return ""


def _coerce_status(section: Any) -> str:
    """Нормализует статус секции в строку, не падая на неожиданных типах."""
    raw = getattr(section, "generation_status", "")
    status = _coerce_text(raw).strip()
    if status:
        return status
    # Fallback: если статус не выставлен, но текст есть — считаем секцию готовой.
    text = _coerce_text(getattr(section, "text", ""))
    error = _coerce_text(getattr(section, "error", ""))
    if text.strip():
        return "GENERATED"
    if error.strip():
        return "GENERATION_ERROR"
    return "EMPTY_OUTPUT"


def _section_outcome(section: Any) -> SectionOutcome:
    key = _coerce_text(getattr(section, "key", "")).strip() or "unknown"
    text = _coerce_text(getattr(section, "text", ""))
    citations = getattr(section, "citations", None)
    has_citations = isinstance(citations, list) and any(
        isinstance(item, str) and item.strip() for item in citations
    )
    return SectionOutcome(
        section_key=key,
        status=_coerce_status(section),
        chars=len(text),
        has_citations=has_citations,
    )


def build_draft_run(
    case_id: str,
    preflight_decision: str,
    result: Any,
    document_completed: bool,
    *,
    source_checked: int = 0,
    source_valid: int = 0,
    claims_checked: int = 0,
    claims_supported: int = 0,
) -> DraftRun:
    """Маппит результат генерации в DraftRun для compute_metrics.

    Не импортирует тяжёлые зависимости и терпимо относится к неожиданным типам.
    """
    sections_raw = getattr(result, "sections", None)
    outcomes: list[SectionOutcome] = []
    if isinstance(sections_raw, list):
        for section in sections_raw:
            try:
                outcomes.append(_section_outcome(section))
            except Exception:  # noqa: BLE001
                # Повреждённая секция не должна ломать метрики всего прогона.
                outcomes.append(
                    SectionOutcome(
                        section_key="unknown",
                        status="GENERATION_ERROR",
                        chars=0,
                        has_citations=False,
                    )
                )

    return DraftRun(
        case_id=_coerce_text(case_id),
        preflight_decision=_coerce_text(preflight_decision) or "UNKNOWN",
        sections=outcomes,
        document_completed=bool(document_completed),
        source_integrity_checked=max(0, int(source_checked or 0)),
        source_integrity_valid=max(0, int(source_valid or 0)),
        claims_checked=max(0, int(claims_checked or 0)),
        claims_supported=max(0, int(claims_supported or 0)),
    )


def _metrics_payload(run: DraftRun) -> dict[str, Any]:
    metrics = compute_metrics([run])
    return {
        "case_id": run.case_id,
        "preflight_decision": run.preflight_decision,
        "document_completed": run.document_completed,
        "sections_total": len(run.sections),
        "sections": [
            {
                "section_key": section.section_key,
                "status": section.status,
                "chars": section.chars,
                "has_citations": section.has_citations,
            }
            for section in run.sections
        ],
        "source_integrity_checked": run.source_integrity_checked,
        "source_integrity_valid": run.source_integrity_valid,
        "claims_checked": run.claims_checked,
        "claims_supported": run.claims_supported,
        "metrics": {
            "preflight_ready_rate": _metric_value(metrics.preflight_ready_rate),
            "generation_start_rate": _metric_value(metrics.generation_start_rate),
            "section_completion_rate": _metric_value(metrics.section_completion_rate),
            "draft_completion_rate": _metric_value(metrics.draft_completion_rate),
            "truncation_rate": _metric_value(metrics.truncation_rate),
            "empty_output_rate": _metric_value(metrics.empty_output_rate),
            "citation_coverage": _metric_value(metrics.citation_coverage),
            "source_integrity_rate": _metric_value(metrics.source_integrity_rate),
            "claim_support_rate": _metric_value(metrics.claim_support_rate),
        },
        "metrics_markdown": format_metrics(metrics),
    }


def _metric_value(metric: Any) -> dict[str, Any]:
    return {
        "value": metric.value,
        "numerator": metric.numerator,
        "denominator": metric.denominator,
        "note": metric.note,
    }


def write_run_metrics(run: DraftRun, out_dir: Path, run_id: str) -> Path:
    """Пишет JSON с метриками прогона атомарно, без текстов документов."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    safe_id = _sanitize_run_id(run_id)
    target = (out_dir / f"{safe_id}.json").resolve()
    out_root = out_dir.resolve()
    if out_root not in target.parents and target != out_root:
        # Защита от выхода за пределы out_dir при странных путях.
        raise ValueError("run_id выходит за пределы каталога метрик")

    payload = _metrics_payload(run)
    tmp = target.with_suffix(".json.tmp")
    data = json.dumps(payload, ensure_ascii=False, indent=2)
    tmp.write_text(data, encoding="utf-8")
    tmp.replace(target)
    return target
