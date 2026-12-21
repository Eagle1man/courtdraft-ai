"""Сервис проекта судебного акта (Фаза 11, п.26–п.32).

Связывает три ранее независимые части: пакет доказательств, генератор
проекта и проверку. Раньше они существовали только внутри демонстрационного
скрипта, поэтому результат нигде не сохранялся и был недоступен по HTTP.

Порядок записи важен: сначала пакет доказательств, потом проект со ссылкой
на него, потом результат проверки. Если генерация не удалась, пакет всё
равно остаётся — он полезен сам по себе и объясняет, что было в материалах.
"""

from __future__ import annotations

import contextlib
import logging
import re
import uuid
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.draft_agent import generate_draft
from app.agents.draft_progress import (
    DraftProgress,
    ProgressCallback,
    notify_progress,
)
from app.agents.evidence_pack import (
    EvidencePack,
    build_evidence_pack,
    load_template,
    template_name_for_case,
)

if TYPE_CHECKING:
    from app.agents.draft_agent import DraftResult
from app.config import get_settings
from app.db.repositories import (
    AuditRepository,
    CaseRepository,
    DocumentRepository,
    DraftRepository,
    EvidenceRepository,
)
from app.drafting.sections import resplit_sections
from app.ingestion.passport import CasePassport, find_passport_in_pack
from app.llm.base import LLMProvider
from app.models.entities import (
    Draft,
    DraftGapAnswer,
    DraftStatus,
    DraftVersion,
    EvidenceItem,
    Verification,
)
from app.rag.laws import law_context_for_case, materials_law_context
from app.rag.store import SearchFilters
from app.verification.engine import VerificationReport, verify_draft
from app.verification.recheck import recheck_version

logger = logging.getLogger(__name__)


class CaseNotReadyError(ValueError):
    """В деле нет материалов, из которых можно собрать пакет."""


class DraftService:
    """Формирование, сохранение и проверка проекта акта."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self.cases = CaseRepository(session)
        self.documents = DocumentRepository(session)
        self.drafts = DraftRepository(session)
        self.evidence = EvidenceRepository(session)
        self.audit = AuditRepository(session)

    # ── Пакет доказательств ───────────────────────────────────

    async def build_pack(self, case_id: uuid.UUID) -> EvidencePack:
        """Собрать пакет доказательств по делу.

        Нормы из базы знаний здесь **не** подмешиваются: поиск норм — это
        сетевой вызов эмбеддингов, а пакет собирается внутри транзакции
        SQLite. `BEGIN IMMEDIATE` берёт блокировку записи на любой запрос,
        включая чтение, поэтому вызов модели внутри транзакции держал её
        десятки секунд, и остальные запросы падали с «database is locked».
        Нормы добавляет `apply_law_context` — после закрытия транзакции.
        """
        case = await self.cases.get(case_id)
        if case is None:
            raise LookupError(f"Дело {case_id} не найдено")

        documents = await self.documents.list_for_case(case.id)
        if not documents:
            raise CaseNotReadyError(
                "В деле нет документов. Проект нельзя составить по пустому делу."
            )

        cfg = get_settings()
        return build_evidence_pack(
            case.case_number,
            case.court_name,
            case.category,
            documents,
            case_type=case.case_type,
            filing_date=getattr(case, "filing_date", None),
            settings=cfg,
        )

    async def apply_law_context(self, pack: EvidencePack) -> None:
        """Подмешать нормы к пакету — только вне транзакции базы.

        При включённом RAG берём нормы из базы знаний (по запросу дела).
        Всегда добавляем детерминированный контекст норм, реально
        упомянутых в материалах (без rag_laws_enabled вслепую): он
        подсказывает модели профиль дела и не зависит от эмбеддингов.
        """
        cfg = get_settings()
        rag_blocks: list[str] = []
        if cfg.rag_laws_enabled:
            query = " ".join(
                item.text
                for item in pack.items
                if item.category in {"claims", "objections", "evidence", "established_facts"}
            )[:1500]
            # Редакция нормы ищется на дату обращения в суд. Дата из дела —
            # единственный надёжный якорь: «сегодня» подсунул бы норму,
            # которая ещё не действовала, когда возник спор.
            # court/category не применяем к федеральным кодексам: у них
            # этих полей нет, и фильтр вернул бы пустоту.
            filters = SearchFilters(effective_on=pack.filing_date)
            rag_blocks = await law_context_for_case(query, cfg, filters=filters)
        material_blocks = materials_law_context(pack, max_chars=cfg.rag_laws_context_chars)
        # RAG (если есть) даёт тексты норм, материалы — перечень упомянутых;
        # сохраняем оба, избегая точных дублей блоков.
        blocks: list[str] = []
        for block in [*rag_blocks, *material_blocks]:
            if block and block not in blocks:
                blocks.append(block)
        pack.law_context = blocks

    async def _load_claim_passport(
        self,
        case_id: uuid.UUID,
        pack: EvidencePack,
        *,
        persist_discovered: bool = False,
    ) -> CasePassport | None:
        """Прочитать паспорт из БД или материалов для профильной проверки иска."""
        from app.db.repositories import CasePassportRepository

        repo = CasePassportRepository(self._session)
        record = await repo.get_for_case(case_id)
        if record is not None:
            try:
                return CasePassport.model_validate(record.payload)
            except Exception as exc:  # noqa: BLE001
                # Повреждённая запись не должна скрывать корректный паспорт
                # из загруженных материалов. Содержимое паспорта не логируем.
                logger.warning(
                    "Паспорт дела %s в БД повреждён: %s", case_id, type(exc).__name__
                )

        passport = find_passport_in_pack(pack)
        if passport is not None and persist_discovered:
            issues = passport.validate_invariants()
            await repo.upsert(
                case_id,
                schema_id=passport.schema_id,
                mode=passport.mode,
                status=passport.status,
                payload=passport.as_dict(),
                issues=[issue.model_dump() for issue in issues],
                source="upload",
            )
        return passport

    async def save_pack(self, case_id: uuid.UUID, pack: EvidencePack) -> int:
        """Сохранить пакет доказательств в базу."""
        rows = [
            EvidenceItem(
                case_id=case_id,
                category=item.category,
                content=item.text,
                source={
                    "document": item.source_document,
                    "document_type": item.source_type,
                    "page": item.page,
                    "chunk": item.chunk_anchor,
                    "citation": item.citation,
                    "amounts": item.amounts,
                },
                # Факт из материалов дела проверки не требует: проверяется
                # не он, а то, что из него сложено в проект акта.
                requires_review=False,
            )
            for item in pack.items
        ]

        saved = await self.evidence.replace_for_case(case_id, rows)

        # Stage 1.2 dual-write: traceable evidence spans/amount candidates (additive, behind flags).
        trace: dict[str, Any] = {"enabled": 0}
        try:
            from app.services.case_evidence_trace import dual_write_evidence_pack

            docs = await self.documents.list_for_case(case_id)
            by_name = {d.filename: d.id for d in docs}
            trace = await dual_write_evidence_pack(
                self._session,
                case_id,
                pack,
                document_ids_by_filename=by_name,
                settings=get_settings(),
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Dual-write evidence trace skipped: %s", exc)
            trace = {"enabled": 0, "error": str(exc)[:200]}

        await self.audit.log(
            "evidence.saved",
            case_id=case_id,
            actor="system",
            facts=saved,
            gaps=len(pack.gaps),
            trace=trace,
        )
        return saved

    async def list_evidence(
        self, case_id: uuid.UUID, *, category: str | None = None, limit: int = 200
    ) -> list[EvidenceItem]:
        return await self.evidence.list_for_case(case_id, category=category, limit=limit)

    async def _judge_answers(
        self, case_id: uuid.UUID, *, kind: str | None = None
    ) -> dict[str, str]:
        """Сохранённые ответы судьи по текущему проекту дела.

        Вид документа учитывается, чтобы ответы по иску не попали в проект
        решения. У старых записей вид мог быть пустым — тогда берём
        последний проект дела.
        """
        draft = await self.get_draft_for_case(case_id, kind=kind)
        if draft is None and kind:
            draft = await self.get_draft_for_case(case_id)
        if draft is None:
            return {}
        rows = (
            await self._session.execute(
                select(DraftGapAnswer).where(DraftGapAnswer.draft_id == draft.id)
            )
        ).scalars().all()
        return {row.gap_id: row.answer for row in rows if row.answer}

    # ── Проект акта ───────────────────────────────────────────

    async def generate(
        self,
        case_id: uuid.UUID,
        *,
        provider: LLMProvider | None = None,
        template_name: str | None = None,
        actor: str = "system",
        document_kind: str | None = None,
        claim_data: dict[str, Any] | None = None,
        skip_answer_contract: bool = False,
        review_hints: list[str] | None = None,
        progress: ProgressCallback | None = None,
    ) -> tuple[Draft, DraftVersion, VerificationReport, EvidencePack]:
        """Сформировать проект, сохранить его и результат проверки.

        Шаблон выбирается по виду судопроизводства дела (``case_type``),
        если он не задан явно. Для искового заявления (``document_kind='claim'``
        или шаблон ``civil_claim``) используется отдельный профиль генерации
        и проверки; функционал судьи (решение) не меняется.
        """
        case = await self.cases.get(case_id)
        if case is None:
            raise LookupError(f"Дело {case_id} не найдено")
        await notify_progress(progress, DraftProgress(stage="preparing_pack"))
        # Вид судопроизводства проверяется до сборки пакета и до вызова
        # модели: для уголовного дела шаблона проекта акта нет, и раньше
        # оно молча получало `civil_judgment`. Проверка безусловна — иначе
        # явно переданный гражданский шаблон снова обошёл бы запрет.
        default_template_name = template_name_for_case(case.case_type)
        pack = await self.build_pack(case_id)
        # Ответы судьи на вопросы по пробелам — такие же факты пакета, как
        # цитаты из документов, только с источником «ввод судьи». Без этого
        # заполненная анкета оставалась в базе и не влияла на проект.
        answer_kind = (document_kind or "").strip().lower()
        if not answer_kind:
            answer_kind = (
                "claim"
                if (template_name == "civil_claim" or claim_data is not None)
                else "judgment"
            )
        judge_answers = await self._judge_answers(case_id, kind=answer_kind)
        if judge_answers:
            from app.drafting.judge_inputs import apply_answers_to_pack

            applied = apply_answers_to_pack(pack, judge_answers)
            logger.info("Ответы судьи в пакете: %d", applied)
        if review_hints:
            # Замечания оркестратора идут через уже существующий канал
            # «пробелы»: суммы и реквизиты по-прежнему считаются правилами.
            notes = [f"замечание проверки: {hint}" for hint in review_hints]
            pack = replace(pack, gaps=[*list(pack.gaps), *notes])
        # Транзакция закрывается ДО сетевого вызова: поиск норм занимает
        # секунды, и всё это время блокировка записи SQLite держалась бы,
        # останавливая список дел, загрузку документов и создание новых.
        await self._session.commit()
        await self.apply_law_context(pack)

        saved = await self.save_pack(case_id, pack)
        # Коммит до вызова модели обязателен. Иначе транзакция записи
        # (пакет доказательств) остаётся открытой на все 3–4 минуты
        # генерации и блокирует создание дел, загрузку и отзывы —
        # SQLite держит блокировку записи до конца транзакции.
        await self._session.commit()
        logger.info("Пакет доказательств: %d фактов", saved)

        effective_document_kind = (document_kind or "").strip().lower()
        effective_template_name = template_name
        if not effective_document_kind:
            if effective_template_name == "civil_claim" or claim_data is not None:
                effective_document_kind = "claim"
            else:
                effective_document_kind = "judgment"
        if effective_document_kind == "claim" and not effective_template_name:
            effective_template_name = "civil_claim"
        if not effective_template_name:
            effective_template_name = default_template_name

        try:
            template = load_template(name=effective_template_name)
        except FileNotFoundError:
            # Профиль иска детерминирован и не требует шаблона судебного акта.
            # В репозитории может не быть отдельного civil_claim.json, но это
            # не должно отключать сценарий claim_data без паспорта.
            if effective_document_kind != "claim" or effective_template_name != "civil_claim":
                raise
            template = {"name": effective_template_name, "sections": []}
        # Общее число разделов известно до первого вызова модели: оно из
        # шаблона, а не из ответа, поэтому клиент сразу видит масштаб работы.
        await notify_progress(
            progress,
            DraftProgress(
                stage="generating",
                sections_total=len(template.get("sections") or []),
            ),
        )
        cfg = get_settings()
        blocked_sections: dict[str, str] = {}
        draft_preflight_decision = "SKIPPED"
        if getattr(cfg, "answer_contract_enabled", False) and not skip_answer_contract:
            # Для проекта судебного акта применяется DRAFT_PREFLIGHT: он
            # различает готовность документа и пробелы отдельных разделов.
            # ANSWER_PREFLIGHT остаётся для юридического QA и здесь не
            # используется, иначе отсутствие одной суммы/даты блокирует
            # весь проект (причина 0% генерации).
            from app.answer_contract.draft_preflight import (
                assert_draft_can_generate,
                draft_preflight,
                template_blockers,
            )

            draft_preflight_report = draft_preflight(
                pack,
                case_id=str(case_id),
                document_kind=effective_document_kind,
            )
            blocked_sections = template_blockers(draft_preflight_report)
            logger.info(
                "Draft preflight: decision=%s, доступно разделов=%d, "
                "заблокировано разделов=%d, предупреждений=%d",
                draft_preflight_report.decision,
                len(draft_preflight_report.available_sections),
                len(draft_preflight_report.blocked_sections),
                len(draft_preflight_report.warnings),
            )
            draft_preflight_decision = str(draft_preflight_report.decision)
            assert_draft_can_generate(draft_preflight_report)
        trace_context = None
        try:
            from app.services.case_trace_context import load_case_trace_context

            trace_context = await load_case_trace_context(self._session, case_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Trace context unavailable: %s", exc)
        # Компактная сводка доказательств для генерации, без полного промпта.
        if isinstance(trace_context, dict):
            with contextlib.suppress(Exception):
                pack.trace_context = trace_context
            lines = ["[TRACE_LEDGER_SUMMARY]"]
            prov = trace_context.get("provenance") or {}
            lines.append(
                f"spans={prov.get('spans_count', 0)} "
                f"facts={prov.get('facts_count', 0)} "
                f"amount_items={prov.get('amount_items_count', 0)} "
                f"untraced_amounts={prov.get('has_untraced_amounts')}"
            )
            ac = trace_context.get("amount_conflicts") or {}
            if ac.get("has_conflicts"):
                lines.append(
                    "AMOUNT_CONFLICTS=TRUE (требуется проверка сумм/итогов по первоисточникам)"
                )
            items = ((trace_context.get("amount_ledger") or {}).get("items") or [])[:20]
            for it in items:
                money = (it.get("money") or {}).get("value")
                lines.append(
                    f"- amount[{it.get('amount_type')}]={money} "
                    f"{it.get('currency')} status={it.get('status')} "
                    f"trace={'yes' if it.get('has_trace') else 'no'} "
                    f"conflict={'yes' if it.get('conflict') else 'no'} "
                    f"spans={len(it.get('evidence_span_ids') or [])} "
                    f"id={str(it.get('amount_item_id'))[:8]}"
                )
            # include a few evidence span refs (provenance anchors)
            for sp in (trace_context.get("evidence_spans") or [])[:8]:
                ref = (
                    f"doc={sp.get('document_id')} page={sp.get('page_number')} "
                    f"span={sp.get('span_id') or sp.get('evidence_span_id')}"
                )
                quote = (sp.get("quote") or "").replace("\n", " ")[:120]
                lines.append(f"- evidence_ref {ref}: {quote}")
            block = "\n".join(lines)
            with contextlib.suppress(Exception):
                pack.law_context = [b for b in (getattr(pack, "law_context", None) or []) if b] + [
                    block
                ]
        harness: dict[str, Any] | None = None
        # Чтение trace-контекста выше снова открыло транзакцию (BEGIN
        # IMMEDIATE берёт блокировку записи сразу, даже на чтение). Если её
        # не закрыть, блокировка держится всё время генерации — минуты, —
        # и остальные запросы получают «database is locked» по busy_timeout.
        # Коммит здесь ничего не меняет в данных: пакет уже сохранён.
        await self._session.commit()
        if effective_document_kind == "claim":
            from app.db.repositories import DeviationRepository
            from app.drafting.claim_draft import generate_claim_draft, verify_claim_draft

            passport_record = await self._load_claim_passport(
                case_id, pack, persist_discovered=True
            )
            await self._session.commit()

            draft_result = await generate_claim_draft(
                pack,
                template,
                provider=provider,
                settings=cfg,
                case=case,
                claim_data=claim_data,
                passport=passport_record.as_dict() if passport_record is not None else None,
            )
            await notify_progress(progress, DraftProgress(stage="verifying"))
            report = verify_claim_draft(
                draft_result, pack, claim_data=claim_data, passport=passport_record
            )
            auto_passport_report = getattr(draft_result, "auto_passport_report", None)
            if auto_passport_report is not None:
                # Для ответа API: сохраняем отчёт, не меняя контракт.
                report.auto_passport = auto_passport_report  # type: ignore[attr-defined]
            if passport_record is not None:
                from app.drafting.claim_model import ClaimModel
                from app.verification.deviations import build_deviations

                try:
                    model = ClaimModel.from_passport(passport_record.as_dict())
                except Exception as exc:
                    logger.warning(
                        "Passport deviations skipped (non-etalon passport): %s",
                        type(exc).__name__,
                    )
                else:
                    rows = build_deviations(model, passport_record)
                    await DeviationRepository(self._session).replace_for_case(case_id, rows)
        elif cfg.multi_agent_enabled:
            from app.agents.pipeline import run_pipeline

            pipeline = await run_pipeline(
                pack,
                template,
                provider=provider,
                settings=cfg,
                trace_context=trace_context,
            )
            draft_result = pipeline.draft
            report = pipeline.verification
            harness = getattr(pipeline, "harness", None)
        else:
            draft_result = await generate_draft(
                pack,
                template,
                provider=provider,
                blocked_sections=blocked_sections,
                progress=progress,
            )
            await notify_progress(progress, DraftProgress(stage="verifying"))
            report = verify_draft(draft_result, pack, trace_context=trace_context)
            if getattr(cfg, "model_harness_enabled", False):
                try:
                    from app.harnesses.integration import run_harness_capabilities

                    harness = await run_harness_capabilities(
                        pack=pack,
                        template=template,
                        draft=draft_result,
                        report=report,
                        settings=cfg,
                        trace_context=trace_context if isinstance(trace_context, dict) else None,
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Harness integration (non-pipeline) failed: %s", exc)
                    harness = {
                        "enabled": True,
                        "error": str(exc),
                        "capabilities": {},
                        "warnings": [str(exc)],
                    }

        await notify_progress(progress, DraftProgress(stage="saving"))
        await self._apply_structured_validation(
            draft_result,
            case_id=case_id,
            actor=actor,
            pack=pack,
        )

        self._record_run_audit_and_metrics(
            case_id=case_id,
            pack=pack,
            draft_result=draft_result,
            preflight_decision=draft_preflight_decision,
            document_completed=True,
        )

        if getattr(cfg, "event_registry_enabled", False):
            try:
                self._record_event_shadow(
                    case_id=case_id,
                    trace_context=trace_context if isinstance(trace_context, dict) else None,
                    pack=pack,
                    draft_result=draft_result,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("Event shadow analysis skipped: %s", exc)

        draft, version = await self._persist(
            case_id,
            draft_result,
            report,
            template_name=str(template.get("name") or ""),
            document_kind=effective_document_kind,
            actor=actor,
            harness=harness if harness and harness.get("enabled") else None,
        )

        await self.audit.log(
            "draft.generated",
            case_id=case_id,
            actor=actor,
            draft_id=str(draft.id),
            version=version.version,
            provider=draft_result.provider,
            model=draft_result.model,
            mock=any(s.is_mock for s in draft_result.sections),
            verification=report.status.value,
            unsupported=report.unsupported_claims,
            latency_ms=draft_result.total_latency_ms,
            document_kind=effective_document_kind,
        )

        return draft, version, report, pack

    async def _apply_structured_validation(
        self,
        draft_result: Any,
        *,
        case_id: uuid.UUID,
        actor: str = "system",
        pack: Any | None = None,
    ) -> dict[str, Any]:
        """Validate structured answer/claims/citations (additive, flag-gated).

        When disabled, this is a no-op with no behavior changes. When enabled,
        it records validation status/errors to audit and run-metrics sidecar and
        marks sections as needs_review/gaps on invalid structure. It never raises
        and never changes verification/export artifacts.
        """
        cfg = get_settings()
        enabled = bool(getattr(cfg, "draft_structured_output_enabled", False))
        summary: dict[str, Any] = {
            "enabled": enabled,
            "status": "SKIPPED",
            "errors": [],
            "warnings": [],
            "sections": [],
        }
        if not enabled:
            return summary

        try:
            from pathlib import Path as _Path

            from app.drafting.citation_contract import (
                enrich_section_citations_from_claims,
                validate_claim_citations,
            )
            from app.drafting.draft_output_schema import validate_draft_answer
            from app.drafting.structured_output import parse_structured_answer

            sections = list(getattr(draft_result, "sections", []) or [])
            overall_errors: list[str] = []
            overall_warnings: list[str] = []
            per_section: list[dict[str, Any]] = []
            any_invalid = False

            def _append_gap(section: Any, message: str) -> None:
                gaps = getattr(section, "gaps", None)
                if not isinstance(gaps, list):
                    return
                if message not in gaps:
                    gaps.append(message)

            def _mark_needs_review(section: Any, message: str) -> None:
                try:
                    section.needs_review = True
                except Exception:  # noqa: BLE001
                    return
                _append_gap(section, message)

            # Whole-draft text is a concatenation of section texts, not a JSON
            # answer. Validate per-section raw responses instead; otherwise the
            # structured flag would report every valid run as invalid.
            full_status = "NOT_APPLICABLE"

            documents = getattr(pack, "documents", None) or {}
            documents_map = {
                str(name): str(text)
                for name, text in dict(documents).items()
                if str(name).strip()
            }

            def _norm_citation_text(value: str) -> str:
                return re.sub(r"\s+", " ", value.casefold().replace("ё", "е")).strip()

            def _citation_errors_for(
                data: dict[str, Any],
            ) -> tuple[list[str], list[str]]:
                """Проверить citations по реально переданным документам.

                Модель не получает fact/evidence IDs, поэтому проверяем то,
                что действительно есть в контексте: имя документа, страницу
                и цитату. Придуманный документ или цитата — ошибка.
                """
                errors: list[str] = []
                warnings: list[str] = []
                citations: list[dict[str, Any]] = []
                top = data.get("citations")
                if isinstance(top, list):
                    citations.extend(c for c in top if isinstance(c, dict))
                for item in data.get("sections") or []:
                    if isinstance(item, dict) and isinstance(item.get("citations"), list):
                        citations.extend(
                            c for c in item["citations"] if isinstance(c, dict)
                        )
                for index, citation in enumerate(citations):
                    doc_id = str(citation.get("document_id") or "").strip()
                    quote = str(citation.get("quote") or "").strip()
                    label = f"citation[{index}]"
                    if not doc_id:
                        errors.append(f"{label}: document_id отсутствует")
                        continue
                    if doc_id not in documents_map:
                        errors.append(f"{label}: document_id не передан в контекст: {doc_id}")
                        continue
                    if quote:
                        if _norm_citation_text(quote) not in _norm_citation_text(
                            documents_map[doc_id]
                        ):
                            errors.append(f"{label}: quote не найдена в документе {doc_id}")
                    else:
                        warnings.append(f"{label}: quote пустая")
                return errors, warnings

            for section in sections:
                section_key = str(getattr(section, "key", "") or "")
                section_name = str(getattr(section, "name", "") or section_key)
                # Runtime strips JSON into section.text; the structured answer
                # is preserved in raw_response. Rules sections have neither.
                raw_text = str(getattr(section, "raw_response", "") or "")
                if not raw_text.strip():
                    per_section.append(
                        {
                            "section": section_key or section_name,
                            "status": "NO_RAW_RESPONSE",
                            "ok": True,
                            "errors": [],
                            "warnings": ["structured answer отсутствует"],
                            "repaired": False,
                        }
                    )
                    continue
                parsed = parse_structured_answer(raw_text)
                status = str(getattr(parsed.status, "value", parsed.status))
                errors = [str(e) for e in (getattr(parsed, "errors", []) or [])]
                warnings: list[str] = []
                schema_errors: list[str] = []
                citation_errors: list[str] = []
                citation_warnings: list[str] = []

                data = parsed.data if isinstance(getattr(parsed, "data", None), dict) else None
                if data is not None:
                    try:
                        data = enrich_section_citations_from_claims(data)
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("Citation provenance enrichment skipped: %s", exc)
                    # Переносим провенанс в citations секции, когда он однозначно найден.
                    # Не трогаем существующие citations, если данных для сопоставления нет.
                    try:
                        structured_sections = data.get("sections")

                        def _norm_match(value: Any) -> str:
                            return str(value or "").strip().casefold()

                        def _matching_structured_sections(
                            *,
                            sections_data: Any = structured_sections,
                            key: str = section_key,
                            name: str = section_name,
                            current_section: Any = section,
                        ) -> list[dict[str, Any]]:
                            if not isinstance(sections_data, list):
                                return []
                            dict_sections = [s for s in sections_data if isinstance(s, dict)]
                            if not dict_sections:
                                return []
                            section_keys = {
                                _norm_match(key),
                                _norm_match(getattr(current_section, "key", None)),
                            }
                            section_names = {
                                _norm_match(name),
                                _norm_match(getattr(current_section, "name", None)),
                            }
                            section_keys.discard("")
                            section_names.discard("")
                            matched: list[dict[str, Any]] = []
                            for raw_sec in dict_sections:
                                raw_id = _norm_match(raw_sec.get("section_id"))
                                raw_title = _norm_match(raw_sec.get("title"))
                                if (raw_id and raw_id in section_keys) or (
                                    raw_title and raw_title in section_names
                                ):
                                    matched.append(raw_sec)
                            if matched:
                                return matched
                            # Ответ секции обычно содержит одну секцию; при неоднозначности
                            # не угадываем, чтобы не перенести чужую страницу.
                            if len(dict_sections) == 1:
                                return dict_sections
                            return []

                        def _citation_location(raw_citation: dict[str, Any]) -> dict[str, Any]:
                            page = raw_citation.get("page")
                            if page is None:
                                page = raw_citation.get("page_start")
                            paragraph = raw_citation.get("paragraph")
                            if paragraph is None:
                                paragraph = raw_citation.get("paragraph_no")
                            evidence_id = raw_citation.get("evidence_id") or raw_citation.get("id")
                            quote = raw_citation.get("quote") or raw_citation.get("source_quote")
                            doc_id = str(
                                raw_citation.get("document_id")
                                or raw_citation.get("doc_id")
                                or ""
                            ).strip()
                            return {
                                "document_id": doc_id,
                                "page": page,
                                "paragraph": paragraph,
                                "evidence_id": evidence_id,
                                "quote": quote,
                            }

                        matched_sections = _matching_structured_sections()
                        provenance_candidates: list[dict[str, Any]] = []
                        for raw_sec in matched_sections:
                            raw_citations = raw_sec.get("citations")
                            if isinstance(raw_citations, list):
                                provenance_candidates.extend(
                                    c for c in raw_citations if isinstance(c, dict)
                                )
                        # Top-level citations относятся к этому же ответу секции; используем
                        # их только как источник провенанса, без добавления новых ссылок.
                        # Если в ответе несколько секций и ни одна не сопоставлена,
                        # top-level цитаты не привязываем: иначе чужая страница
                        # утечёт в неоднозначный раздел.
                        top_citations = data.get("citations")
                        top_section_unambiguous = matched_sections or not (
                            isinstance(structured_sections, list) and structured_sections
                        )
                        if isinstance(top_citations, list) and top_section_unambiguous:
                            provenance_candidates.extend(
                                c for c in top_citations if isinstance(c, dict)
                            )

                        # Fallback: evidence внутри claims той же секции. Только однозначный
                        # документ+место; чужой документ/страница не подставляются.
                        claim_evidence_candidates: list[dict[str, Any]] = []

                        def _collect_claim_evidence(
                            raw_claims: Any,
                            *,
                            target: list[dict[str, Any]] = claim_evidence_candidates,
                        ) -> None:
                            if not isinstance(raw_claims, list):
                                return
                            for raw_claim in raw_claims:
                                if not isinstance(raw_claim, dict):
                                    continue
                                for key in (
                                    "evidence",
                                    "evidences",
                                    "evidence_items",
                                    "refs",
                                    "citations",
                                ):
                                    raw_items = raw_claim.get(key)
                                    if not isinstance(raw_items, list):
                                        continue
                                    for item in raw_items:
                                        if isinstance(item, dict):
                                            target.append(item)

                        for raw_sec in matched_sections:
                            _collect_claim_evidence(raw_sec.get("claims"))
                        # Если секция сопоставлена однозначно, top-level claims тоже её.
                        if matched_sections:
                            _collect_claim_evidence(data.get("claims"))

                        existing = getattr(section, "citations", None)
                        has_candidates = bool(provenance_candidates or claim_evidence_candidates)
                        if isinstance(existing, list) and has_candidates:
                            for idx, current in enumerate(existing):
                                current_doc = ""
                                current_quote = ""
                                if isinstance(current, str):
                                    current_doc = current.strip()
                                elif isinstance(current, dict):
                                    current_doc = str(
                                        current.get("document_id")
                                        or current.get("document")
                                        or current.get("doc_id")
                                        or ""
                                    ).strip()
                                    current_quote = str(current.get("quote") or "").strip()
                                if not current_doc:
                                    continue

                                def _matches_current(
                                    loc: dict[str, Any],
                                    *,
                                    allow_doc_only: bool,
                                    expected_doc: str = current_doc,
                                    expected_quote: str = current_quote,
                                ) -> bool:
                                    if loc["document_id"] != expected_doc:
                                        return False
                                    if (
                                        loc["page"] is None
                                        and loc["paragraph"] is None
                                        and not loc["evidence_id"]
                                    ):
                                        return False
                                    loc_quote = _norm_citation_text(str(loc.get("quote") or ""))
                                    cit_quote = _norm_citation_text(expected_quote)
                                    if cit_quote and loc_quote:
                                        return (
                                            cit_quote == loc_quote
                                            or cit_quote in loc_quote
                                            or loc_quote in cit_quote
                                        )
                                    if cit_quote and not loc_quote:
                                        # Цитата есть, но сопоставить не с чем — не угадываем.
                                        return False
                                    # Цитаты у ссылки нет (обычный случай: имя файла).
                                    return allow_doc_only

                                matches = []
                                for raw in provenance_candidates:
                                    loc = _citation_location(raw)
                                    if _matches_current(loc, allow_doc_only=True):
                                        matches.append(loc)
                                if not matches:
                                    # Fallback по evidence из claims: только когда для документа
                                    # есть единственное однозначное место.
                                    claim_locs = [
                                        _citation_location(raw)
                                        for raw in claim_evidence_candidates
                                    ]
                                    same_doc = [
                                        loc
                                        for loc in claim_locs
                                        if loc["document_id"] == current_doc
                                    ]
                                    same_doc_with_loc = [
                                        loc
                                        for loc in same_doc
                                        if loc["page"] is not None
                                        or loc["paragraph"] is not None
                                        or loc["evidence_id"]
                                    ]
                                    if current_quote:
                                        matches = [
                                            loc
                                            for loc in same_doc_with_loc
                                            if _matches_current(loc, allow_doc_only=False)
                                        ]
                                    else:
                                        matches = same_doc_with_loc
                                if not matches:
                                    continue

                                unique_locations = {
                                    (
                                        m["document_id"],
                                        m.get("page"),
                                        m.get("paragraph"),
                                        str(m.get("evidence_id") or "").strip(),
                                        _norm_citation_text(str(m.get("quote") or "")),
                                    )
                                    for m in matches
                                }
                                # Несколько разных мест для одного документа — не угадываем.
                                if len(unique_locations) != 1:
                                    continue
                                chosen = matches[0]

                                if isinstance(current, str):
                                    existing[idx] = {
                                        "document_id": current_doc,
                                        "page": chosen.get("page"),
                                        "paragraph": chosen.get("paragraph"),
                                        "evidence_id": chosen.get("evidence_id"),
                                        "quote": chosen.get("quote"),
                                    }
                                elif isinstance(current, dict):
                                    if (
                                        current.get("page") is None
                                        and chosen.get("page") is not None
                                    ):
                                        current["page"] = chosen["page"]
                                    if (
                                        current.get("paragraph") is None
                                        and chosen.get("paragraph") is not None
                                    ):
                                        current["paragraph"] = chosen["paragraph"]
                                    if not current.get("evidence_id") and chosen.get("evidence_id"):
                                        current["evidence_id"] = chosen["evidence_id"]
                                    if not current.get("quote") and chosen.get("quote"):
                                        current["quote"] = chosen["quote"]
                                    if not str(
                                        current.get("document_id") or current.get("doc_id") or ""
                                    ).strip():
                                        current["document_id"] = current_doc
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("Section citation provenance propagation skipped: %s", exc)
                    try:
                        schema_result = validate_draft_answer(data)
                        schema_errors = [
                            str(e) for e in (getattr(schema_result, "errors", []) or [])
                        ]
                        warnings.extend(
                            str(w) for w in (getattr(schema_result, "warnings", []) or [])
                        )
                    except Exception as exc:  # noqa: BLE001
                        schema_errors.append(
                            f"schema_validation_error:{type(exc).__name__}"
                        )

                    # Claims/citations validation (best-effort, no invented citations).
                    claims: list[Any] = []
                    top_claims = data.get("claims")
                    if isinstance(top_claims, list):
                        claims.extend(top_claims)
                    elif "claims" in data:
                        schema_errors.append("claims: must be a list")
                    for item in data.get("sections") or []:
                        if isinstance(item, dict) and isinstance(item.get("claims"), list):
                            claims.extend(item["claims"])
                    if claims:
                        try:
                            citation_report = validate_claim_citations(
                                claims,
                                facts_by_id={},
                                evidence_by_id={},
                                documents_by_id={},
                            )
                            citation_errors = [
                                str(e)
                                for e in (getattr(citation_report, "errors", []) or [])
                            ]
                            citation_warnings = [
                                str(w)
                                for w in (getattr(citation_report, "warnings", []) or [])
                            ]
                            warnings.extend(citation_warnings)
                        except Exception as exc:  # noqa: BLE001
                            citation_errors.append(
                                f"citation_validation_error:{type(exc).__name__}"
                            )
                    source_errors, source_warnings = _citation_errors_for(data)
                    citation_errors.extend(source_errors)
                    warnings.extend(source_warnings)

                ok = (
                    bool(getattr(parsed, "ok", False))
                    and not schema_errors
                    and not citation_errors
                )
                if not ok:
                    any_invalid = True
                    # Invalid structure -> needs_review/gaps only; do not touch text.
                    _mark_needs_review(section, "STRUCTURED_OUTPUT_INVALID")
                    for err in errors + schema_errors + citation_errors:
                        _append_gap(section, f"STRUCTURED_OUTPUT: {err}")
                # Missing citations in a structurally valid answer: review-worthy.
                if ok and data is not None:
                    has_citations = bool(data.get("citations")) or any(
                        bool((sec or {}).get("citations"))
                        for sec in (data.get("sections") or [])
                        if isinstance(sec, dict)
                    )
                    if not has_citations:
                        any_invalid = True
                        _mark_needs_review(section, "STRUCTURED_OUTPUT_MISSING_CITATIONS")
                        _append_gap(section, "STRUCTURED_OUTPUT: missing_citations")
                        citation_errors.append("missing_citations")
                        ok = False

                overall_errors.extend(
                    [f"{section_key}:{e}" for e in errors + schema_errors + citation_errors]
                )
                overall_warnings.extend([f"{section_key}:{w}" for w in warnings])
                per_section.append(
                    {
                        "section": section_key or section_name,
                        "status": status,
                        "ok": ok,
                        "errors": errors + schema_errors + citation_errors,
                        "warnings": warnings,
                        "repaired": bool(getattr(parsed, "is_repaired", False)),
                    }
                )

            # No whole-draft structured answer exists: a draft is a set of
            # sections. Nothing to add here; per-section validation above is
            # the authoritative signal.

            summary.update(
                {
                    "status": "INVALID" if any_invalid else "VALID",
                    "errors": overall_errors[:200],
                    "warnings": overall_warnings[:200],
                    "sections": per_section,
                    "full_text_status": full_status,
                    "full_text_errors": [],
                }
            )

            # Audit (additive). Must not affect generation result.
            try:
                await self.audit.log(
                    "draft.structured_validation",
                    case_id=case_id,
                    actor=actor,
                    status=summary["status"],
                    errors=summary["errors"][:20],
                    warnings=summary["warnings"][:20],
                    sections=len(per_section),
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("Structured validation audit skipped: %s", exc)

            # Run-metrics sidecar (additive). Do not touch run_metrics module.
            try:
                import json
                from datetime import UTC, datetime

                storage_dir = getattr(get_settings(), "storage_dir", None)
                if storage_dir:
                    out_dir = _Path(storage_dir) / "run_metrics"
                    out_dir.mkdir(parents=True, exist_ok=True)
                    model = str(getattr(draft_result, "model", "") or "run")
                    safe_model = "".join(
                        ch for ch in model if ch.isalnum() or ch in ("-", "_")
                    )[:40] or "run"
                    metrics_path = (
                        out_dir / f"structured_validation_{case_id}_{safe_model}.json"
                    )
                    payload = {
                        "case_id": str(case_id),
                        "created_at": datetime.now(UTC).isoformat(),
                        "structured_validation": summary,
                    }
                    metrics_path.write_text(
                        json.dumps(payload, ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )
                    logger.info("Structured validation metrics written: %s", metrics_path)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Structured validation metrics skipped: %s", exc)

        except Exception as exc:  # noqa: BLE001
            # Flag-on validation errors must never break generation.
            logger.warning("Structured validation failed (isolated): %s", exc)
            summary["status"] = "ERROR"
            summary["errors"] = [f"structured_validation_error:{type(exc).__name__}"]
            with contextlib.suppress(Exception):
                await self.audit.log(
                    "draft.structured_validation",
                    case_id=case_id,
                    actor=actor,
                    status=summary["status"],
                    errors=summary["errors"],
                )

        return summary

    def _record_run_audit_and_metrics(
        self,
        *,
        case_id: uuid.UUID,
        pack: Any,
        draft_result: Any,
        preflight_decision: str,
        document_completed: bool,
    ) -> None:
        """Audit document and record run metrics. Must never break generation."""
        try:
            from pathlib import Path as _Path

            from app.draft_orchestrator.cross_section import SectionText
            from app.draft_orchestrator.document_audit import (
                DocumentAuditRequest,
                audit_document,
            )
            from app.llm.run_metrics import build_draft_run, write_run_metrics
            from app.verification.source_integrity import (
                SourceIntegrityStatus,
                SourceRef,
                check_source_integrity,
            )

            sections = []
            referenced_docs: list[str] = []
            for section in list(getattr(draft_result, "sections", []) or []):
                key = str(getattr(section, "key", "") or "")
                name = str(getattr(section, "name", "") or key or "section")
                text = str(getattr(section, "text", "") or "")
                sections.append(SectionText(key=key or "section", title=name, text=text))
                raw_citations = getattr(section, "citations", None)
                if isinstance(raw_citations, list):
                    for doc_name in raw_citations:
                        if isinstance(doc_name, str) and doc_name.strip():
                            referenced_docs.append(doc_name.strip())

            sources = getattr(pack, "documents", None)
            sources_map: dict[str, str] = sources if isinstance(sources, dict) else {}

            claims: list[tuple[str, list[SourceRef]] | tuple[str, list[SourceRef], list[str]]] = []
            items = getattr(pack, "items", None)
            if isinstance(items, list):
                for item in items:
                    text = str(getattr(item, "text", "") or "").strip()
                    source_document = str(getattr(item, "source_document", "") or "").strip()
                    if not text:
                        continue
                    refs: list[SourceRef] = (
                        [SourceRef(document=source_document, quote=text)]
                        if source_document
                        else []
                    )
                    claims.append((text, refs))

            # В SectionDraft есть только имена документов, без цитат. Поэтому
            # для аудита проверяем существование документа, а не совпадение
            # цитаты: пустой quote — это не дефект, а отсутствие данных.
            source_checked = 0
            source_valid = 0
            missing_documents: list[str] = []
            for document in dict.fromkeys(referenced_docs):
                result = check_source_integrity(
                    SourceRef(document=document, quote=""),
                    sources_map,
                )
                source_checked += 1
                if result.status is SourceIntegrityStatus.DOCUMENT_NOT_FOUND:
                    missing_documents.append(document)
                else:
                    source_valid += 1
            if missing_documents:
                logger.warning(
                    "Draft citations reference missing documents (count=%d): %s",
                    len(missing_documents),
                    "; ".join(missing_documents[:10]),
                )

            audit_report = audit_document(
                DocumentAuditRequest(
                    sections=sections,
                    sources=sources_map,
                    citations=[],
                    claims=claims,
                )
            )
            logger.info(
                "Document audit: review_required=%s blocking_count=%d source=%d/%d claims=%d/%d",
                audit_report.review_required,
                len(audit_report.blocking_reasons),
                source_valid,
                source_checked,
                audit_report.claims_supported,
                audit_report.claims_checked,
            )
            if audit_report.blocking_reasons:
                logger.info(
                    "Document audit blocking reasons (count=%d): %s",
                    len(audit_report.blocking_reasons),
                    "; ".join(audit_report.blocking_reasons[:5]),
                )

            run = build_draft_run(
                str(case_id),
                preflight_decision,
                draft_result,
                document_completed,
                source_checked=source_checked,
                source_valid=source_valid,
                claims_checked=audit_report.claims_checked,
                claims_supported=audit_report.claims_supported,
            )
            storage_dir = getattr(get_settings(), "storage_dir", None)
            if storage_dir:
                out_dir = _Path(storage_dir) / "run_metrics"
                run_id = f"{case_id}-{getattr(draft_result, 'model', '') or 'run'}"
                metrics_path = write_run_metrics(run, out_dir, run_id)
                logger.info("Run metrics written: %s", metrics_path)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Document audit/metrics skipped: %s", exc)

    def _record_event_shadow(
        self,
        *,
        case_id: uuid.UUID,
        trace_context: dict[str, Any] | None,
        pack: Any,
        draft_result: Any,
    ) -> None:
        """Best-effort shadow event analysis. Must never affect generation result."""
        try:
            import json
            from datetime import UTC, datetime
            from pathlib import Path as _Path

            candidates: list[dict[str, Any]] = []
            builder_used = None

            # Optional external builder (may appear in parallel phases).
            for module_name, fn_name in (
                ("app.services.event_builder", "build_event_candidates"),
                ("app.services.event_builder", "collect_event_candidates"),
                ("app.services.event_builder", "build_candidates"),
            ):
                try:
                    module = __import__(module_name, fromlist=[fn_name])
                    fn = getattr(module, fn_name, None)
                    if callable(fn):
                        result = fn(
                            trace_context=trace_context,
                            pack=pack,
                            draft_result=draft_result,
                        )
                        if isinstance(result, list):
                            candidates = [c for c in result if isinstance(c, dict)]
                            builder_used = f"{module_name}.{fn_name}"
                            break
                except Exception as exc:
                    logger.debug("Event shadow builder unavailable (%s): %s", fn_name, exc)
                    continue

            if not candidates:
                trace = trace_context if isinstance(trace_context, dict) else {}
                facts = trace.get("facts")
                if isinstance(facts, list):
                    for fact in facts:
                        if not isinstance(fact, dict):
                            continue
                        evidence_ids = fact.get("evidence_span_ids")
                        evidence_count = len(evidence_ids) if isinstance(evidence_ids, list) else 0
                        evidence_ids_list = evidence_ids if isinstance(evidence_ids, list) else []
                        candidates.append(
                            {
                                "candidate_id": fact.get("fact_id"),
                                "kind": "fact",
                                "event_type": fact.get("fact_type"),
                                "status": fact.get("status"),
                                "source": fact.get("source"),
                                "evidence_span_ids": evidence_ids_list,
                                "evidence_count": evidence_count,
                                "has_evidence": evidence_count > 0,
                            }
                        )

                amount_conflicts = (trace.get("amount_conflicts") or {}).get("items") or []
                if isinstance(amount_conflicts, list):
                    for item in amount_conflicts:
                        if not isinstance(item, dict):
                            continue
                        evidence_ids = item.get("evidence_span_ids")
                        evidence_count = len(evidence_ids) if isinstance(evidence_ids, list) else 0
                        evidence_ids_list = evidence_ids if isinstance(evidence_ids, list) else []
                        candidates.append(
                            {
                                "candidate_id": item.get("amount_item_id"),
                                "kind": "amount_conflict",
                                "event_type": item.get("amount_type"),
                                "status": item.get("status"),
                                "source": "amount_ledger",
                                "evidence_span_ids": evidence_ids_list,
                                "evidence_count": evidence_count,
                                "has_evidence": evidence_count > 0,
                                "conflict": True,
                            }
                        )

            blockers: list[str] = []
            review_count = 0
            with_evidence_count = 0
            conflicted_count = 0
            missing_evidence_count = 0
            for candidate in candidates:
                has_evidence = bool(candidate.get("has_evidence"))
                if has_evidence:
                    with_evidence_count += 1
                else:
                    missing_evidence_count += 1

                status = str(candidate.get("status") or "").strip().lower()
                is_conflict = bool(candidate.get("conflict")) or status in {
                    "conflicted",
                    "conflict",
                }
                if is_conflict:
                    conflicted_count += 1

                needs_review = (not has_evidence) or is_conflict or status in {
                    "needs_review",
                    "unsupported",
                    "source_unavailable",
                    "unverified",
                }
                if needs_review:
                    review_count += 1

            if missing_evidence_count:
                blockers.append("missing_evidence")
            if conflicted_count:
                blockers.append("conflict")
            if not candidates:
                blockers.append("no_candidates")

            summary: dict[str, Any] = {
                "case_id": str(case_id),
                "generated_at": datetime.now(UTC).isoformat(),
                "builder": builder_used or "trace_facts_fallback",
                "candidates_total": len(candidates),
                "candidates_with_evidence": with_evidence_count,
                "candidates_missing_evidence": missing_evidence_count,
                "candidates_conflicted": conflicted_count,
                "candidates_needing_review": review_count,
                "blockers": blockers,
                "trace_available": isinstance(trace_context, dict),
            }

            logger.info(
                "Event shadow analysis: case=%s total=%d review=%d conflicts=%d blockers=%s",
                case_id,
                summary["candidates_total"],
                summary["candidates_needing_review"],
                summary["candidates_conflicted"],
                ",".join(blockers) or "none",
            )

            storage_dir = getattr(get_settings(), "storage_dir", None)
            if storage_dir:
                out_dir = _Path(storage_dir) / "run_metrics"
                out_dir.mkdir(parents=True, exist_ok=True)
                safe_model = str(getattr(draft_result, "model", "") or "run")
                metrics_path = out_dir / f"event_shadow_{case_id}_{safe_model}.json"
                metrics_path.write_text(
                    json.dumps(summary, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                logger.info("Event shadow metrics written: %s", metrics_path)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Event shadow analysis skipped: %s", exc)

    async def persist_result(
        self,
        case_id: uuid.UUID,
        result: DraftResult,
        report: VerificationReport,
        *,
        template_name: str = "civil_judgment",
        actor: str = "system",
        document_kind: str | None = None,
    ) -> tuple[Draft, DraftVersion]:
        """Сохранить уже готовый проект и результат его проверки.

        Нужно демонстрационному прогону: он формирует проект сам, чтобы
        показать в отчёте время по разделам, и затем обязан сохранить
        его в базе — иначе база демо остаётся пустой, а интерфейс на
        ней показывает «Проект не сформирован».

        Генерация при этом не повторяется: сохраняется ровно тот проект,
        который уже проверен, поэтому демо и интерфейс показывают один
        и тот же текст, а не результаты двух независимых прогонов.
        """
        kind = (
            document_kind or ("claim" if template_name == "civil_claim" else "judgment")
        ).strip().lower() or "judgment"
        draft, version = await self._persist(
            case_id,
            result,
            report,
            template_name=template_name,
            document_kind=kind,
            actor=actor,
        )
        await self.audit.log(
            "draft.generated",
            case_id=case_id,
            actor=actor,
            draft_id=str(draft.id),
            version=version.version,
            provider=result.provider,
            model=result.model,
            mock=any(s.is_mock for s in result.sections),
            verification=report.status.value,
            unsupported=report.unsupported_claims,
            latency_ms=result.total_latency_ms,
            document_kind=kind,
        )
        return draft, version

    async def _persist(
        self,
        case_id: uuid.UUID,
        result: DraftResult,
        report: VerificationReport,
        *,
        template_name: str,
        actor: str,
        document_kind: str = "judgment",
        harness: dict[str, Any] | None = None,
    ) -> tuple[Draft, DraftVersion]:
        """Сохранить проект, его версию и результат проверки.

        Отчёт передаётся готовым, а не вычисляется здесь повторно: проверка
        уже выполнена против настоящего пакета доказательств, и повторный
        прогон против урезанных данных дал бы другой, менее строгий ответ.
        """
        kind = (document_kind or "judgment").strip().lower() or "judgment"
        draft = await self.drafts.get_for_case(case_id, kind=kind)
        if draft is None:
            draft = await self.drafts.create(
                case_id,
                template_name=template_name,
                status=DraftStatus.DRAFT.value,
                document_kind=kind,
            )
        else:
            # Обновляем вид/шаблон, если дело переключилось между режимами.
            draft.template_name = template_name
            if hasattr(draft, "document_kind"):
                draft.document_kind = kind
            await self._session.flush()

        sections = [
            {
                "key": s.key,
                "name": s.name,
                "text": s.text,
                "is_mock": s.is_mock,
                "built_by": s.built_by,
                "needs_review": s.needs_review,
                "citations": s.citations,
                "latency_ms": s.latency_ms,
                "gaps": s.gaps,
            }
            for s in result.sections
        ]

        needs_review = sum(1 for s in result.sections if s.needs_review)
        version = await self.drafts.add_version(
            draft.id,
            text=result.text,
            author="ai",
            comment=(
                f"Сформировано моделью {result.provider}"
                f"{'/' + result.model if result.model else ''}; "
                f"разделов: {len(result.sections)}, "
                f"требуют проверки: {needs_review}"
            ),
            citations=sections,
        )

        report_status = report.status.value
        issues_payload: list[dict[str, Any]] = [i.to_dict() for i in report.issues]
        # Структурированный аудит хранится в issues без изменения схемы.
        legal_audit = getattr(report, "legal_audit", None)
        if legal_audit is not None:
            issues_payload.append(
                {"__meta__": "legal_audit", "type": "__legal_audit__", "data": legal_audit}
            )
        claim_proofs = getattr(report, "claim_proofs", None)
        if claim_proofs:
            issues_payload.append(
                {
                    "__meta__": "claim_proofs",
                    "type": "__claim_proofs__",
                    "data": claim_proofs,
                }
            )
        claim_proof_summary = getattr(report, "claim_proof_summary", None)
        if claim_proof_summary:
            issues_payload.append(
                {
                    "__meta__": "claim_proof_summary",
                    "type": "__claim_proof_summary__",
                    "data": claim_proof_summary,
                }
            )
        if harness:
            issues_payload.append(
                {
                    "__meta__": "harness_capabilities",
                    "type": "__harness_capabilities__",
                    "data": harness,
                }
            )
        await self.drafts.add_verification(
            draft.id,
            draft_version=version.version,
            status=report_status,
            issues=issues_payload,
            claims_checked=report.claims_checked,
            unsupported_claims=report.unsupported_claims,
            sections_checked=report.sections_checked,
        )

        return draft, version

    # ── Чтение ────────────────────────────────────────────────

    async def get_draft_for_case(self, case_id: uuid.UUID, kind: str | None = None) -> Draft | None:
        return await self.drafts.get_for_case(case_id, kind=kind)

    async def list_versions(self, draft_id: uuid.UUID) -> list[DraftVersion]:
        return await self.drafts.list_versions(draft_id)

    async def get_version(self, draft_id: uuid.UUID, number: int) -> DraftVersion | None:
        return await self.drafts.get_version(draft_id, number)

    async def add_manual_version(
        self,
        draft_id: uuid.UUID,
        *,
        text: str,
        author: str,
        comment: str = "",
        citations: list[Any] | None = None,
        actor: str = "human",
    ) -> DraftVersion:
        """Добавить правку человека.

        Правка сохраняется целиком, а не как разметка изменений: юридический
        акт нужно уметь показать в том виде, в каком он был принят.

        Разбивка на разделы и ссылки на источники переносятся на новый
        текст. Раньше они просто терялись: правка сохранялась с пустым
        списком разделов, и интерфейс показывал «разделов 0 ·
        источников 0» — то есть все ссылки на материалы дела исчезали
        именно тогда, когда судья брал проект в работу. Перенесённые
        разделы помечаются как требующие проверки, если их текст
        изменился: правка человека не проверялась автоматически.
        """
        if author not in {"secretary", "judge"}:
            raise ValueError(f"Неизвестный автор правки: {author}. Допустимы secretary и judge.")

        if citations is None:
            versions = await self.drafts.list_versions(draft_id)
            previous = versions[-1].citations if versions else None
            citations = resplit_sections(text, previous)

        version = await self.drafts.add_version(
            draft_id,
            text=text,
            author=author,
            comment=comment,
            citations=citations,
        )
        await self.audit.log(
            "draft.edited",
            actor=actor,
            draft_id=str(draft_id),
            version=version.version,
            author=author,
        )
        return version

    async def reverify(
        self, draft_id: uuid.UUID
    ) -> tuple[Draft, DraftVersion, Verification, VerificationReport]:
        """Проверить последнюю версию заново (Этап 8).

        Правило: исправление не повышает статус само по себе. Статус
        считается только из нового отчёта; старый отчёт остаётся
        привязанным к своей версии и помечается устаревшим.
        """
        draft = await self.drafts.get(draft_id)
        if draft is None:
            raise LookupError("Проект не найден")

        versions = await self.drafts.list_versions(draft_id)
        if not versions:
            raise ValueError("У проекта нет сохранённой версии")

        version = versions[-1]
        pack = await self.build_pack(draft.case_id)
        trace_context = None
        try:
            from app.services.case_trace_context import load_case_trace_context

            trace_context = await load_case_trace_context(self._session, draft.case_id)
        except Exception:
            trace_context = None
        if not isinstance(trace_context, dict):
            trace_context = {}
        try:
            from sqlalchemy import select

            from app.models.entities import DraftGapAnswer

            rows = (
                (
                    await self._session.execute(
                        select(DraftGapAnswer).where(DraftGapAnswer.draft_id == draft_id)
                    )
                )
                .scalars()
                .all()
            )
            trace_context["gap_answers"] = {row.gap_id: row.answer for row in rows}
        except Exception:
            trace_context["gap_answers"] = {}
        passport = None
        if draft.document_kind.strip().lower() == "claim":
            passport = await self._load_claim_passport(draft.case_id, pack)
        report = recheck_version(
            version,
            pack,
            trace_context=trace_context,
            document_kind=draft.document_kind,
            passport=passport,
        )

        issues_payload: list[dict[str, Any]] = [issue.to_dict() for issue in report.issues]
        legal_audit = getattr(report, "legal_audit", None)
        if legal_audit is not None:
            issues_payload.append(
                {"__meta__": "legal_audit", "type": "__legal_audit__", "data": legal_audit}
            )
        claim_proofs = getattr(report, "claim_proofs", None)
        if claim_proofs:
            issues_payload.append(
                {
                    "__meta__": "claim_proofs",
                    "type": "__claim_proofs__",
                    "data": claim_proofs,
                }
            )
        claim_proof_summary = getattr(report, "claim_proof_summary", None)
        if claim_proof_summary:
            issues_payload.append(
                {
                    "__meta__": "claim_proof_summary",
                    "type": "__claim_proof_summary__",
                    "data": claim_proof_summary,
                }
            )
        if getattr(get_settings(), "model_harness_enabled", False):
            try:
                from app.harnesses.integration import run_harness_capabilities

                harness = await run_harness_capabilities(
                    pack=pack,
                    template=None,
                    draft=None,
                    report=report,
                    settings=get_settings(),
                    trace_context=trace_context if isinstance(trace_context, dict) else None,
                )
                if harness and harness.get("enabled"):
                    issues_payload.append(
                        {
                            "__meta__": "harness_capabilities",
                            "type": "__harness_capabilities__",
                            "data": harness,
                        }
                    )
            except Exception as exc:  # noqa: BLE001
                logger.warning("Harness integration (reverify) failed: %s", exc)

        record = await self.drafts.add_verification(
            draft.id,
            draft_version=version.version,
            status=report.status.value,
            issues=issues_payload,
            claims_checked=report.claims_checked,
            unsupported_claims=report.unsupported_claims,
            sections_checked=report.sections_checked,
        )
        return draft, version, record, report

    async def set_status(
        self, draft_id: uuid.UUID, new_status: str, *, actor: str = "system"
    ) -> Draft | None:
        if new_status not in {s.value for s in DraftStatus}:
            raise ValueError(f"Неизвестный статус проекта: {new_status}")

        draft = await self.drafts.get(draft_id)
        if draft is None:
            return None
        draft.status = new_status
        await self._session.flush()
        await self.audit.log(
            "draft.status_changed",
            actor=actor,
            draft_id=str(draft_id),
            status=new_status,
        )
        return draft
