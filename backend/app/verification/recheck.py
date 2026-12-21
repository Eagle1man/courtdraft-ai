"""Повторная проверка проекта из сохранённой версии (Этап 8).

Правило этапа: **исправление не повышает статус само по себе**. Статус
появляется только из проверки. Поэтому повторная проверка:

1. берёт текст последней версии — тот, что видит судья на экране;
2. собирает из него разделы (разбивка сохранена в `citations`);
3. считает отчёт заново, с нуля, и сохраняет его с номером версии.

Старый отчёт при этом остаётся привязанным к своей версии и помечается
устаревшим (`is_stale`), а не переписывается: история проверок — часть
аудита, и «переписать отчёт прошлой версии» значит потерять, что именно
проверяли.

Почему из `citations`, а не из полного текста: разбивка на разделы уже
сохранена вместе с версией, а `DraftResult.text` собирается по шаблону.
Если проверять пересобранный текст, можно проверить не то, что показано.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from app.agents.draft_agent import DraftResult, SectionDraft
from app.agents.evidence_pack import EvidencePack
from app.config import Settings
from app.ingestion.passport import CasePassport
from app.models.entities import DraftVersion
from app.verification.engine import IssueType, VerificationReport, verify_draft


def draft_from_version(version: DraftVersion) -> DraftResult:
    """Собрать проект из сохранённой версии для повторной проверки."""
    sections: list[SectionDraft] = []
    citations = version.citations if isinstance(version.citations, list) else []
    for raw in citations:
        if not isinstance(raw, dict):
            continue
        sections.append(_section_from(raw))
    if not sections:
        # Версия без разбивки (старые записи): проверяем весь текст одним
        # разделом — лучше проверить целиком, чем не проверить вовсе.
        sections = [
            SectionDraft(
                key="draft",
                name="Проект",
                text=version.text,
                is_mock=False,
                built_by="unknown",
            )
        ]
    result = DraftResult(case_number="", sections=sections)
    # Строгий claim-verifier проверяет именно сохранённый текст. Склейка имён
    # разделов добавила бы служебные заголовки и изменила шапку документа.
    result.text_override = version.text
    return result


def _section_from(raw: dict[str, Any]) -> SectionDraft:
    return SectionDraft(
        key=str(raw.get("key", "")),
        name=str(raw.get("name", "")),
        text=str(raw.get("text", "")),
        is_mock=bool(raw.get("is_mock", False)),
        built_by=str(raw.get("built_by") or "model"),
        citations=[str(c) for c in raw.get("citations", []) or []],
        needs_review=bool(raw.get("needs_review", False)),
        latency_ms=int(raw.get("latency_ms", 0)),
        error=str(raw.get("error", "")),
        gaps=[str(g) for g in raw.get("gaps", []) or []],
    )


def recheck_version(
    version: DraftVersion,
    pack: EvidencePack,
    settings: Settings | None = None,
    trace_context: dict[str, Any] | None = None,
    calc_expected: dict[str, Any] | None = None,
    *,
    document_kind: str = "judgment",
    claim_data: dict[str, Any] | None = None,
    passport: CasePassport | None = None,
    as_of: date | None = None,
) -> VerificationReport:
    """Посчитать отчёт заново по сохранённой версии.

    Иск использует тот же профильный verifier, что и генерация: общий
    движок не выполняет X01–X15 и не строит claim-specific proof summary.
    Из общего отчёта берём только LAW_NOT_FOUND: существование нормы должно
    проверяться и при повторной проверке, но замечания о резолютивной части
    и доказательствах не относятся к иску. Импорт локальный, чтобы
    verification не зависел от drafting при загрузке.
    """
    draft = draft_from_version(version)
    if document_kind.strip().lower() == "claim":
        from app.drafting.claim_draft import verify_claim_draft
        from app.verification.claim_model_checks import merge_law_not_found

        claim_report = verify_claim_draft(
            draft, pack, claim_data=claim_data, passport=passport
        )
        law_report = verify_draft(
            draft,
            pack,
            settings,
            trace_context=trace_context,
            calc_expected=calc_expected,
            as_of=as_of,
        )
        law_issues = [
            issue for issue in law_report.issues if issue.type is IssueType.LAW_NOT_FOUND
        ]
        return merge_law_not_found(claim_report, law_issues)
    return verify_draft(
        draft,
        pack,
        settings,
        trace_context=trace_context,
        calc_expected=calc_expected,
        as_of=as_of,
    )
