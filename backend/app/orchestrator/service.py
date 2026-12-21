"""Прикладной слой оркестратора: реальные зависимости и запуск.

Драфтер вызывает `DraftService.generate`, а не голый `generate_draft`:
там резолютивная часть и суммы считаются детерминированными правилами,
проект сохраняется в БД и сразу проходит штатную проверку. Повторный
Answer Contract пропускается — он уже выполнен в узле `plan`.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, cast

from app.agents.evidence_pack import EvidencePack, load_template
from app.answer_contract.validation import preflight
from app.config import Settings, get_settings
from app.rag.store import SearchFilters
from app.services.case_service import db, session_scope
from app.services.draft_service import DraftService
from app.verification.engine import VerificationReport

from .graph import DraftLike, OrchestratorDeps, OrchestratorService
from .state import AgentBudget
from .tools import CorpusHit, search_corpus
from .trace import RunTraceWriter, new_run_id

PackFn = Callable[[uuid.UUID], Awaitable[EvidencePack]]


@dataclass(frozen=True)
class OrchestratorDraft:
    """Минимальный контракт узла `draft`: только готовый текст."""

    text: str


async def _default_pack_fn(case_id: uuid.UUID) -> EvidencePack:
    async with session_scope(db.factory) as session:
        return await DraftService(session).build_pack(case_id)


def build_deps(
    case_id: uuid.UUID,
    *,
    settings: Settings | None = None,
    budget: AgentBudget | None = None,
    pack_fn: PackFn | None = None,
    actor: str = "system",
    document_kind: str | None = None,
) -> OrchestratorDeps:
    """Собрать зависимости прогона; `pack_fn` подменяется в тестах."""
    cfg = settings or get_settings()
    effective_budget = budget or AgentBudget()
    trace = RunTraceWriter(
        run_id=new_run_id(),
        case_id=str(case_id),
        runs_dir=cfg.runs_dir,
        profile=cfg.product_profile.value,
        budget=effective_budget,
    )

    def preflight_fn(pack: EvidencePack) -> Any:
        return preflight(pack, case_id=str(case_id))

    async def retrieve_fn(
        query: str, filters: SearchFilters | None
    ) -> list[CorpusHit]:
        return await search_corpus(
            query,
            top_k=cfg.rag_laws_top_k,
            filters=filters,
            settings=cfg,
        )

    async def draft_fn(
        pack: EvidencePack,
        template: dict[str, Any],
        fix_hints: list[str],
        analysis: str,
    ) -> OrchestratorDraft:
        # `pack` из plan нужен только для трассы: DraftService сам строит
        # пакет из БД, чтобы суммы и реквизиты считались по правилам.
        del pack, analysis
        async with session_scope(db.factory) as session:
            _, version, verification, _ = await DraftService(session).generate(
                case_id,
                template_name=template.get("name"),
                actor=actor,
                document_kind=document_kind,
                review_hints=list(fix_hints),
                skip_answer_contract=True,
            )
        deps.last_verification = verification
        return OrchestratorDraft(text=version.text)

    def verify_fn(draft: DraftLike, pack: EvidencePack) -> VerificationReport:
        # VerificationReport уже получен внутри DraftService.generate —
        # перепроверять тот же текст вторым проходом не нужно.
        return cast(VerificationReport, deps.last_verification)

    deps = OrchestratorDeps(
        pack_fn=pack_fn or _default_pack_fn,
        template_fn=lambda: load_template(cfg),
        preflight_fn=preflight_fn,
        retrieve_fn=retrieve_fn,
        draft_fn=draft_fn,
        verify_fn=verify_fn,
        trace=trace,
        budget=effective_budget,
    )
    return deps


async def run_orchestrator(
    case_id: uuid.UUID,
    *,
    actor: str = "system",
    settings: Settings | None = None,
    budget: AgentBudget | None = None,
    pack_fn: PackFn | None = None,
    document_kind: str | None = None,
) -> dict[str, Any]:
    """Один прогон; трасса уже создана в `build_deps`."""
    deps = build_deps(
        case_id,
        settings=settings,
        budget=budget,
        pack_fn=pack_fn,
        actor=actor,
        document_kind=document_kind,
    )
    return await OrchestratorService(deps).run(case_id=case_id, actor=actor)
