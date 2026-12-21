#!/usr/bin/env python3
"""CLI-проверка экспортированного артефакта проекта судебного акта.

Запускает детерминированные проверки (cross-section, source integrity,
claim support, метрики генерации) и формирует отчёт без вывода текстов
документов и цитат.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

# Импорт backend-модулей работает при запуске из корня репозитория.
_REPO_ROOT = Path(__file__).resolve().parents[1]
_BACKEND_ROOT = _REPO_ROOT / "backend"
for _candidate in (_REPO_ROOT, _BACKEND_ROOT):
    candidate_str = str(_candidate)
    if candidate_str not in sys.path:
        sys.path.insert(0, candidate_str)

from app.draft_orchestrator.cross_section import (  # type: ignore[import-not-found]
    CrossSectionReport,
    SectionText,
    validate_document,
)
from app.llm.generation_metrics import (  # type: ignore[import-not-found]
    DraftRun,
    SectionOutcome,
    compute_metrics,
    format_metrics,
)
from app.verification.source_integrity import (  # type: ignore[import-not-found]
    ClaimSupportResult,
    ClaimSupportStatus,
    SourceIntegrityResult,
    SourceIntegrityStatus,
    SourceRef,
    check_claim_support,
    check_source_integrity,
)

_TEMPLATE_PATH = _REPO_ROOT / "data" / "templates" / "civil_judgment.json"
_ALLOWED_PREFLIGHT = {"READY", "READY_WITH_GAPS", "BLOCKED"}


class ArtifactError(ValueError):
    """Некорректный входной артефакт."""


def _load_template_order(path: Path) -> list[str]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ArtifactError(f"шаблон не найден: {path.name}") from exc
    except (OSError, json.JSONDecodeError) as exc:
        raise ArtifactError(f"не удалось прочитать шаблон: {path.name}") from exc
    sections = raw.get("sections")
    if not isinstance(sections, list):
        raise ArtifactError("шаблон civil_judgment: поле sections отсутствует")
    order: list[str] = []
    for item in sections:
        if not isinstance(item, dict) or not isinstance(item.get("key"), str):
            raise ArtifactError("шаблон civil_judgment: некорректная секция")
        key = item["key"].strip()
        if key:
            order.append(key)
    if not order:
        raise ArtifactError("шаблон civil_judgment: порядок секций пуст")
    return order


def _expect_dict(value: Any, name: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ArtifactError(f"поле '{name}' должно быть объектом")
    return value


def _expect_list(value: Any, name: str) -> list[Any]:
    if not isinstance(value, list):
        raise ArtifactError(f"поле '{name}' должно быть списком")
    return value


def _expect_str(value: Any, name: str) -> str:
    if not isinstance(value, str):
        raise ArtifactError(f"поле '{name}' должно быть строкой")
    return value


def _expect_bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ArtifactError(f"поле '{name}' должно быть boolean")
    return value


def _parse_sections(raw: Any) -> list[SectionText]:
    items = _expect_list(raw, "sections")
    sections: list[SectionText] = []
    for index, item in enumerate(items):
        obj = _expect_dict(item, f"sections[{index}]")
        key = _expect_str(obj.get("key"), f"sections[{index}].key").strip()
        title = _expect_str(obj.get("title"), f"sections[{index}].title").strip()
        text = _expect_str(obj.get("text"), f"sections[{index}].text")
        status = _expect_str(obj.get("status", "READY"), f"sections[{index}].status").strip()
        if not key:
            raise ArtifactError(f"sections[{index}].key пуст")
        if not title:
            raise ArtifactError(f"sections[{index}].title пуст")
        if not status:
            raise ArtifactError(f"sections[{index}].status пуст")
        sections.append(SectionText(key=key, title=title, text=text, status=status))
    return sections


def _parse_sources(raw: Any) -> dict[str, str]:
    if raw is None:
        return {}
    obj = _expect_dict(raw, "sources")
    sources: dict[str, str] = {}
    for key, value in obj.items():
        if not isinstance(key, str) or not isinstance(value, str):
            raise ArtifactError("поле 'sources' должно быть словарём строка->строка")
        sources[key] = value
    return sources


def _parse_citations(raw: Any) -> list[SourceRef]:
    if raw is None:
        return []
    items = _expect_list(raw, "citations")
    citations: list[SourceRef] = []
    for index, item in enumerate(items):
        obj = _expect_dict(item, f"citations[{index}]")
        document = _expect_str(obj.get("document"), f"citations[{index}].document").strip()
        quote = _expect_str(obj.get("quote"), f"citations[{index}].quote")
        page_raw = obj.get("page")
        page: int | None = None
        if page_raw is not None:
            if isinstance(page_raw, bool) or not isinstance(page_raw, int):
                raise ArtifactError(f"citations[{index}].page должно быть целым числом")
            page = page_raw
        if not document:
            raise ArtifactError(f"citations[{index}].document пуст")
        citations.append(SourceRef(document=document, quote=quote, page=page))
    return citations


def _parse_claims(raw: Any) -> list[tuple[str, list[SourceRef]]]:
    if raw is None:
        return []
    items = _expect_list(raw, "claims")
    claims: list[tuple[str, list[SourceRef]]] = []
    for index, item in enumerate(items):
        obj = _expect_dict(item, f"claims[{index}]")
        claim = _expect_str(obj.get("claim"), f"claims[{index}].claim").strip()
        refs_raw = _expect_list(obj.get("refs"), f"claims[{index}].refs")
        refs: list[SourceRef] = []
        for ref_index, ref_item in enumerate(refs_raw):
            ref_obj = _expect_dict(ref_item, f"claims[{index}].refs[{ref_index}]")
            document = _expect_str(
                ref_obj.get("document"),
                f"claims[{index}].refs[{ref_index}].document",
            ).strip()
            quote = _expect_str(
                ref_obj.get("quote"),
                f"claims[{index}].refs[{ref_index}].quote",
            )
            page_raw = ref_obj.get("page")
            page: int | None = None
            if page_raw is not None:
                if isinstance(page_raw, bool) or not isinstance(page_raw, int):
                    raise ArtifactError(
                        f"claims[{index}].refs[{ref_index}].page должно быть целым числом"
                    )
                page = page_raw
            if not document:
                raise ArtifactError(
                    f"claims[{index}].refs[{ref_index}].document пуст"
                )
            refs.append(SourceRef(document=document, quote=quote, page=page))
        if not claim:
            raise ArtifactError(f"claims[{index}].claim пуст")
        claims.append((claim, refs))
    return claims


def parse_artifact(data: Any) -> dict[str, Any]:
    """Провалидировать артефакт и вернуть нормализованную структуру."""
    obj = _expect_dict(data, "artifact")
    case_id = _expect_str(obj.get("case_id"), "case_id").strip()
    if not case_id:
        raise ArtifactError("поле 'case_id' пусто")
    preflight = _expect_str(obj.get("preflight_decision"), "preflight_decision").strip()
    if preflight not in _ALLOWED_PREFLIGHT:
        allowed = ", ".join(sorted(_ALLOWED_PREFLIGHT))
        raise ArtifactError(f"поле 'preflight_decision' должно быть одним из: {allowed}")
    document_completed = _expect_bool(obj.get("document_completed"), "document_completed")
    sections = _parse_sections(obj.get("sections"))
    sources = _parse_sources(obj.get("sources"))
    citations = _parse_citations(obj.get("citations"))
    claims = _parse_claims(obj.get("claims"))
    return {
        "case_id": case_id,
        "preflight_decision": preflight,
        "document_completed": document_completed,
        "sections": sections,
        "sources": sources,
        "citations": citations,
        "claims": claims,
    }

def _build_draft_run(artifact: dict[str, Any], source_valid: int, source_checked: int,
                     claims_supported: int, claims_checked: int) -> DraftRun:
    sections: list[SectionText] = artifact["sections"]
    outcomes = [
        SectionOutcome(
            section_key=section.key,
            status=section.status,
            chars=len(section.text),
            # В артефакте нет привязки цитат к секции; не приписываем цитаты.
            has_citations=False,
        )
        for section in sections
    ]
    return DraftRun(
        case_id=artifact["case_id"],
        preflight_decision=artifact["preflight_decision"],
        sections=outcomes,
        document_completed=artifact["document_completed"],
        source_integrity_checked=source_checked,
        source_integrity_valid=source_valid,
        claims_checked=claims_checked,
        claims_supported=claims_supported,
    )


def _format_cross_section(report: CrossSectionReport) -> list[str]:
    lines = ["## Cross-section", ""]
    if not report.issues:
        lines.append("Проблем не найдено.")
        lines.append("")
        return lines
    lines.append("| Код | Блокирует | Секции | Сообщение |")
    lines.append("|---|---|---|---|")
    for issue in report.issues:
        sections = ", ".join(issue.sections) if issue.sections else "-"
        blocking = "да" if issue.blocking else "нет"
        message = issue.message.replace("|", "\\|").replace("\n", " ")
        lines.append(
            f"| {issue.code.value} | {blocking} | {sections.replace('|', '\\|')} | {message} |"
        )
    lines.append("")
    return lines


def _source_id(result: SourceIntegrityResult, index: int) -> str:
    doc = result.document.strip() or "<без имени>"
    # Не печатаем цитату; только идентификатор документа и порядковый номер.
    safe_doc = doc.replace("|", "\\|").replace("\n", " ")
    return f"citation#{index + 1} ({safe_doc})"


def _format_source_results(results: list[SourceIntegrityResult]) -> list[str]:
    lines = ["## Source integrity", ""]
    if not results:
        lines.append("Цитаты для проверки не переданы.")
        lines.append("")
        return lines
    lines.append("| Цитата | Статус | Причина |")
    lines.append("|---|---|---|")
    for index, result in enumerate(results):
        reason = result.reason.replace("|", "\\|").replace("\n", " ")
        lines.append(
            f"| {_source_id(result, index)} | {result.status.value} | {reason} |"
        )
    lines.append("")
    return lines


def _format_claim_results(results: list[ClaimSupportResult]) -> list[str]:
    lines = ["## Claim support", ""]
    if not results:
        lines.append("Утверждения для проверки не переданы.")
        lines.append("")
        return lines
    lines.append("| Утверждение | Статус | Причина |")
    lines.append("|---|---|---|")
    for index, result in enumerate(results):
        reason = result.reason.replace("|", "\\|").replace("\n", " ")
        # Не печатаем текст утверждения (может содержать PII).
        lines.append(f"| claim#{index + 1} | {result.status.value} | {reason} |")
    lines.append("")
    return lines


def _blocking_reasons(
    cross_section: CrossSectionReport,
    source_results: list[SourceIntegrityResult],
    claim_results: list[ClaimSupportResult],
) -> list[str]:
    reasons: list[str] = []
    for issue in cross_section.issues:
        if issue.blocking:
            reasons.append(f"[cross-section:{issue.code.value}] {issue.message}")
    for index, result in enumerate(source_results):
        if result.status is not SourceIntegrityStatus.VALID:
            reasons.append(
                f"[source:{result.status.value}] citation#{index + 1}: {result.reason}"
            )
    for index, result in enumerate(claim_results):
        if result.status is not ClaimSupportStatus.SUPPORTED:
            reasons.append(
                f"[claim:{result.status.value}] claim#{index + 1}: {result.reason}"
            )
    return reasons


def build_report(artifact: dict[str, Any], expected_order: list[str]) -> tuple[str, dict[str, Any], bool]:
    """Построить markdown-отчёт и машиночитаемый итог.

    Возвращает (markdown, summary_json, review_required).
    """
    sections: list[SectionText] = artifact["sections"]
    sources: dict[str, str] = artifact["sources"]
    citations: list[SourceRef] = artifact["citations"]
    claims: list[tuple[str, list[SourceRef]]] = artifact["claims"]

    cross_section = validate_document(sections, expected_order=expected_order)

    source_results = [check_source_integrity(ref, sources) for ref in citations]
    claim_results = [
        check_claim_support(claim, refs, sources) for claim, refs in claims
    ]

    source_checked = len(source_results)
    source_valid = sum(1 for r in source_results if r.status is SourceIntegrityStatus.VALID)
    claims_checked = len(claim_results)
    claims_supported = sum(1 for r in claim_results if r.status is ClaimSupportStatus.SUPPORTED)

    run = _build_draft_run(
        artifact,
        source_valid=source_valid,
        source_checked=source_checked,
        claims_supported=claims_supported,
        claims_checked=claims_checked,
    )
    metrics = compute_metrics([run])

    reasons = _blocking_reasons(cross_section, source_results, claim_results)
    has_invalid_sources = source_valid != source_checked
    has_unsupported_claims = claims_supported != claims_checked
    review_required = cross_section.review_required or has_invalid_sources or has_unsupported_claims
    verdict = "REVIEW REQUIRED" if review_required else "OK"

    lines: list[str] = [
        "# Проверка артефакта проекта документа",
        "",
        f"- case_id: {artifact['case_id']}",
        f"- preflight_decision: {artifact['preflight_decision']}",
        f"- document_completed: {'yes' if artifact['document_completed'] else 'no'}",
        f"- Итог: **{verdict}**",
        "",
    ]
    lines.extend(_format_cross_section(cross_section))
    lines.extend(_format_source_results(source_results))
    lines.extend(_format_claim_results(claim_results))

    lines.extend(["## Метрики (§11.2)", ""])
    lines.append(format_metrics(metrics))
    lines.append("")

    lines.extend(["## Блокирующие/требующие проверки причины", ""])
    if not reasons:
        lines.append("Блокирующих причин нет.")
    else:
        for reason in reasons:
            lines.append(f"- {reason}")
    lines.append("")

    summary: dict[str, Any] = {
        "case_id": artifact["case_id"],
        "preflight_decision": artifact["preflight_decision"],
        "document_completed": artifact["document_completed"],
        "verdict": verdict,
        "review_required": review_required,
        "cross_section": {
            "issue_count": len(cross_section.issues),
            "blocking_count": cross_section.blocking_count,
            "review_required": cross_section.review_required,
            "issues": [
                {
                    "code": issue.code.value,
                    "blocking": issue.blocking,
                    "sections": list(issue.sections),
                }
                for issue in cross_section.issues
            ],
        },
        "source_integrity": {
            "checked": source_checked,
            "valid": source_valid,
            "invalid": source_checked - source_valid,
            "results": [
                {
                    "citation_index": index + 1,
                    "document": result.document,
                    "status": result.status.value,
                }
                for index, result in enumerate(source_results)
            ],
        },
        "claim_support": {
            "checked": claims_checked,
            "supported": claims_supported,
            "unsupported": claims_checked - claims_supported,
            "results": [
                {"claim_index": index + 1, "status": result.status.value}
                for index, result in enumerate(claim_results)
            ],
        },
        "metrics": {
            "preflight_ready_rate": metrics.preflight_ready_rate.value,
            "generation_start_rate": metrics.generation_start_rate.value,
            "section_completion_rate": metrics.section_completion_rate.value,
            "draft_completion_rate": metrics.draft_completion_rate.value,
            "truncation_rate": metrics.truncation_rate.value,
            "empty_output_rate": metrics.empty_output_rate.value,
            "citation_coverage": metrics.citation_coverage.value,
            "source_integrity_rate": metrics.source_integrity_rate.value,
            "claim_support_rate": metrics.claim_support_rate.value,
        },
    }

    return "\n".join(lines).rstrip() + "\n", summary, review_required

def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="verify_draft_artifact.py",
        description=(
            "Проверка экспортированного артефакта проекта документа "
            "(cross-section, source/claim integrity, метрики)."
        ),
    )
    parser.add_argument("artifact", help="Путь к JSON-артефакту")
    parser.add_argument("--out", help="Путь для сохранения markdown-отчёта")
    parser.add_argument(
        "--json",
        action="store_true",
        dest="json_output",
        help="Печатать машиночитаемый JSON-итог (без текстов документов)",
    )
    return parser.parse_args(argv)


def _load_artifact(path: Path) -> dict[str, Any]:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise ArtifactError(f"файл не найден: {path}") from exc
    except OSError as exc:
        raise ArtifactError(f"не удалось прочитать файл: {path.name}") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ArtifactError(f"некорректный JSON: {exc.msg} (строка {exc.lineno})") from exc
    return parse_artifact(data)


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    args = _parse_args(argv)
    artifact_path = Path(args.artifact)
    try:
        artifact = _load_artifact(artifact_path)
        expected_order = _load_template_order(_TEMPLATE_PATH)
        report_md, summary, review_required = build_report(artifact, expected_order)
    except ArtifactError as exc:
        print(f"Ошибка входных данных: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 - CLI должен вернуть код, а не traceback
        # Не печатаем traceback/внутренности; только тип и короткое сообщение.
        print(f"Ошибка проверки: {type(exc).__name__}", file=sys.stderr)
        return 2

    if args.out:
        try:
            out_path = Path(args.out)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(report_md, encoding="utf-8")
        except OSError as exc:
            print(f"Ошибка записи отчёта: {exc.strerror or 'не удалось записать файл'}", file=sys.stderr)
            return 2

    if args.json_output:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print(report_md, end="")

    return 1 if review_required else 0


if __name__ == "__main__":
    raise SystemExit(main())
