"""Multi-agent pipeline: research → verify → synthesize → generate → review.

Это не автономные агенты с собственным планированием, а явные стадии с
проверяемыми входами/выходами. Так проще тестировать и нельзя «потерять»
результат одной стадии.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from app.agents.draft_agent import DraftResult, generate_draft
from app.agents.evidence_pack import EvidencePack
from app.civil.pageindex import search_civil
from app.civil.sgr import (
    StepName,
    StepRecord,
    make_step,
    validate_sequence,
)
from app.config import Settings, get_settings
from app.graphrag import KnowledgeGraph
from app.harnesses.integration import run_harness_capabilities as _run_harness_capabilities
from app.llm.base import LLMProvider
from app.verification.engine import VerificationReport, verify_draft

logger = logging.getLogger(__name__)


@dataclass
class PipelineResult:
    draft: DraftResult
    verification: VerificationReport
    graph: KnowledgeGraph
    stages: list[str] = field(default_factory=list)
    sgr_steps: list[StepRecord] = field(default_factory=list)
    pageindex_hits: list[Any] = field(default_factory=list)
    harness: dict[str, Any] = field(default_factory=dict)





async def run_pipeline(
    pack: EvidencePack,
    template: dict[str, Any],
    *,
    provider: LLMProvider | None = None,
    settings: Settings | None = None,
    trace_context: dict[str, Any] | None = None,
) -> PipelineResult:
    cfg = settings or get_settings()
    stages: list[str] = []
    sgr: list[StepRecord] = []
    pageindex_hits: list[Any] = []

    def step(name: StepName, *, tools: tuple[str, ...] = ()) -> None:
        stages.append(name.value)
        sgr.append(make_step(name, tools=tools))

    step(StepName.RESEARCH, tools=("graphrag.from_pack", "pageindex.search"))
    query = " ".join(
        str(value)
        for value in (pack.case_number, pack.category, *pack.amounts[:3])
        if value
    )
    if query:
        pageindex_hits, _nav = search_civil(query, pack, top_k=5)
    graph = KnowledgeGraph.from_pack(pack)

    step(StepName.VERIFY_MATERIALS)
    # Материалы уже проверены guardrails внутри verify_draft после
    # генерации; здесь фиксируем, что граф построен из проверяемых узлов.

    step(StepName.SYNTHESIZE, tools=("agents.generate_draft", "graphrag.context_for"))
    # Для генерации включаем graph-контекст, даже если глобальный флаг
    # выключен: это и есть смысл pipeline.
    pipeline_settings = cfg.model_copy(update={"graphrag_enabled": True})
    draft = await generate_draft(
        pack,
        template,
        provider=provider,
        settings=pipeline_settings,
    )

    step(StepName.GENERATE, tools=("verification.verify_draft",))
    report = verify_draft(draft, pack, pipeline_settings, trace_context=trace_context)

    step(StepName.REVIEW)

    harness: dict[str, Any] = {"enabled": False}
    if getattr(cfg, "model_harness_enabled", False):
        step(StepName.HARNESS_CAPABILITIES, tools=("harness.run_capabilities",))
        try:
            harness = await _run_harness_capabilities(
                pack=pack,
                template=template,
                draft=draft,
                report=report,
                settings=pipeline_settings,
                trace_context=trace_context,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Harness integration failed: %s", exc)
            harness = {
                "enabled": True,
                "error": str(exc),
                "capabilities": {},
                "warnings": [str(exc)],
            }

    problems = validate_sequence(sgr)
    if problems:
        raise RuntimeError("SGR-контракт гражданского контура нарушен: " + "; ".join(problems))
    return PipelineResult(
        draft=draft,
        verification=report,
        graph=graph,
        stages=stages,
        sgr_steps=sgr,
        pageindex_hits=pageindex_hits,
        harness=harness,
    )
