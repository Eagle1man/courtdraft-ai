"""Drafting assist: compose a draft scaffold with legal-basis signals and court-practice context.

Combines:
- deterministic norm linter (citations, existence/edition/text-compare signals),
- court-practice retrieval (plenum/review passages with provenance),
- template skeleton + checklist check.

Output is a Markdown scaffold + structured signals. NOT a legal document; human review required.
"""

from __future__ import annotations

from typing import Any

from app.config import Settings, get_settings
from app.services.court_practice import search_court_practice
from app.services.draft_template import check_draft, draft_skeleton
from app.verification.norm_linter import build_norm_linter_report

_TEMPLATE_HINTS = {
    "claim_debt_receipt": "взыскание задолженности по расписке заем возврат долга",
    "claim_interest": "взыскание процентов пользование чужими денежными средствами неустойка",
    "motion_clarify": "уточнение исковых требований изменение размера требований",
    "claim": "исковое заявление взыскание",
    "motion": "заявление ходатайство",
}


def compose_draft(
    case_text: str,
    *,
    template_type: str = "claim",
    fields: dict[str, str] | None = None,
    include_practice: bool = True,
    settings: Settings | None = None,
    top_practice: int = 3,
    as_of: Any = None,
    trace_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cfg = settings or get_settings()
    report = build_norm_linter_report(
        case_text,
        as_of=as_of,
        settings=cfg,
        include_court_practice=False,
        trace_context=trace_context,
    )
    hints = _TEMPLATE_HINTS.get(template_type, "")
    practice = []
    if include_practice:
        practice = search_court_practice(
            f"{case_text} {hints}",
            doc_types=["plenum", "review"],
            top_k=top_practice,
            max_chars=700,
        )

    cit_lines = []
    for c in report.get("citations", []):
        cit = c.get("citation") or {}
        code = cit.get("code") or c.get("effective_code") or "?"
        art = cit.get("article") or "?"
        part = f" ч.{cit.get('part')}" if cit.get("part") else ""
        point = f" п.{cit.get('point')}" if cit.get("point") else ""
        bv = c.get("base_verdict") or {}
        tc = c.get("text_comparison") or {}
        cit_lines.append(
            f"- ст. {art}{part}{point} {code}: verdict={bv.get('verdict')}, "
            f"existence={bv.get('existence_status')}, edition={bv.get('edition_status')}, "
            f"text_compare={tc.get('status')} (lint={c.get('lint_hint')})"
        )
    if not cit_lines:
        cit_lines.append("- (нормативные ссылки не обнаружены в тексте)")

    prac_lines = []
    for p in practice:
        prac_lines.append(
            f"- [{p['doc_type']}] {p['title']} "
            f"(sha256:{str(p.get('sha256'))[:12]}, score={p['score']})\n"
            f"  > {p['passage'][:320]}"
        )
    if not prac_lines:
        prac_lines.append("- (релевантная практика не найдена)")

    skeleton = draft_skeleton(template_type, fields)
    tcheck = check_draft(skeleton, template_type=template_type)
    missing = tcheck.get("missing_required") or []

    md = [
        f"# Черновик ({template_type}) — скаффолд, требует проверки юристом",
        "",
        "> Это НЕ готовый правовой документ. Нормы/практика — сигналы, "
        "не `verified`. Нужна проверка человеком.",
        "",
        "## Скелет документа",
        "```text",
        skeleton.rstrip(),
        "```",
        "",
        "## Правовое обоснование (сигналы линтера)",
        *cit_lines,
        "",
        "## Судебная практика (контекст, secondary)",
        *prac_lines,
        "",
        "## Чек-лист по шаблону",
        f"- ok: {tcheck.get('ok')}",
        f"- отсутствуют обязательные: {', '.join(missing) if missing else '—'}",
        "",
        "## Ограничения",
        "- edition_unverified; практика/шаблоны secondary; semantic match "
        "не подтверждается автоматически.",
        "- Перед подачей обязательна проверка юристом и актуализация норм/практики.",
    ]
    return {
        "template_type": template_type,
        "draft_markdown": "\n".join(md),
        "template_check": tcheck,
        "citations": report.get("citations", []),
        "linter_summary": report.get("summary", {}),
        "court_practice": practice,
        "limitations": [
            "not a legal document",
            "edition_unverified norms",
            "secondary court practice",
            "no auto-verified semantic entailment",
        ],
    }
