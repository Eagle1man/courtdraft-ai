"""Тонкий LangGraph-граф: подготовка → подтверждение → генерация.

Граф не дублирует бизнес-логику `DraftService`: он только держит паузу
перед узлом `generate` и не даёт проекту появиться без решения человека.
Вызов генерации передаётся фабрике — граф тестируем без БД и модели.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Awaitable, Callable
from typing import Any, TypedDict

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

logger = logging.getLogger(__name__)

GenerateFn = Callable[..., Awaitable[dict[str, Any]]]


class RunState(TypedDict, total=False):
    """Состояние прогона; `run_id` одновременно thread_id чекпоинта."""

    run_id: str
    case_id: str
    actor: str
    template_name: str | None
    document_kind: str | None
    approved: bool
    stage: str
    summary: str
    result: dict[str, Any] | None
    error: str
    # `checkpoint_id` зарезервирован LangGraph — не использовать это имя.
    decision_checkpoint: str


async def prepare(state: RunState) -> dict[str, Any]:
    """Зафиксировать, что дальше будет генерация, и ждать решения."""
    return {
        "stage": "awaiting_approval",
        "decision_checkpoint": state.get("run_id", ""),
        "summary": (
            f"Дело {state.get('case_id', '')}. Будет подготовлен проект "
            "судебного акта; решение остаётся за судьёй."
        ),
    }


def _make_generate(
    generate_fn: GenerateFn,
) -> Callable[[RunState], Awaitable[dict[str, Any]]]:
    async def generate(state: RunState) -> dict[str, Any]:
        # Узел достижим только после явного approve: на старте граф встал
        # перед ним; при reject состояние приходит сюда же, но без флага.
        if not state.get("approved"):
            return {
                "result": None,
                "stage": "rejected",
                "error": "Проект не создан: подтверждение судьи не получено.",
            }
        try:
            result = await generate_fn(
                uuid.UUID(str(state["case_id"])),
                template_name=state.get("template_name"),
                actor=state.get("actor", "судья"),
                document_kind=state.get("document_kind"),
            )
            return {"result": result, "stage": "completed", "error": ""}
        except Exception as exc:  # noqa: BLE001
            # Текст исключения наружу не отдаём: в нём могут быть данные дела.
            logger.warning(
                "HITL-генерация %s не удалась: %s",
                state.get("run_id"),
                type(exc).__name__,
            )
            return {
                "result": None,
                "stage": "failed",
                "error": f"generation_failed:{type(exc).__name__}",
            }

    return generate


def _as_node(fn: Callable[[RunState], Awaitable[dict[str, Any]]]) -> Any:
    """Типовая подсказка для add_node.

    langgraph 1.2 выводит NodeInputT только для `def` на месте вызова;
    для переменной-callable mypy подставляет Never и ругается. Объект
    остаётся обычной функцией — на рантайме меняется ничего.
    """
    return fn


def build_draft_graph(generate_fn: GenerateFn) -> Any:
    """Собрать граф с паузой перед генерацией."""
    builder = StateGraph(RunState)
    builder.add_node("prepare", _as_node(prepare))
    builder.add_node("generate", _as_node(_make_generate(generate_fn)))
    builder.add_edge(START, "prepare")
    builder.add_edge("prepare", "generate")
    builder.add_edge("generate", END)
    # interrupt_before — единственная точка, где человек может остановить
    # создание проекта. Обойти её можно только явным approve с тем же
    # thread_id, поэтому чекпоинт живёт в одном графе на процесс.
    return builder.compile(
        checkpointer=MemorySaver(),
        interrupt_before=["generate"],
    )


class HitlService:
    """Прогон с паузой: start → status → approve/reject."""

    def __init__(self, generate_fn: GenerateFn) -> None:
        self._graph = build_draft_graph(generate_fn)

    @staticmethod
    def _config(run_id: str) -> dict[str, Any]:
        return {"configurable": {"thread_id": run_id}}

    @staticmethod
    def _public(run_id: str, state: dict[str, Any]) -> dict[str, Any]:
        return {
            "run_id": run_id,
            "case_id": state.get("case_id", ""),
            "stage": state.get("stage", ""),
            "summary": state.get("summary", ""),
            "checkpoint_id": state.get("decision_checkpoint", ""),
            "approved": bool(state.get("approved", False)),
            "actor": state.get("actor", ""),
            "result": state.get("result"),
            "error": state.get("error", ""),
        }

    async def start(
        self,
        *,
        case_id: str,
        actor: str = "судья",
        template_name: str | None = None,
        document_kind: str | None = None,
        run_id: str = "",
    ) -> dict[str, Any]:
        """Остановиться перед генерацией и вернуть данные для подтверждения."""
        effective_id = run_id or f"hitl-{uuid.uuid4().hex[:12]}"
        initial: RunState = {
            "run_id": effective_id,
            "case_id": case_id,
            "actor": actor,
            "template_name": template_name,
            "document_kind": document_kind,
            "approved": False,
        }
        # ainvoke возвращает состояние, а не StateSnapshot (у последнего
        # поле values; у первого — сам словарь).
        state = await self._graph.ainvoke(initial, self._config(effective_id))
        return self._public(effective_id, state)

    async def status(self, run_id: str) -> dict[str, Any]:
        snapshot = await self._graph.aget_state(self._config(run_id))
        if not snapshot.values:
            raise LookupError(f"Прогон {run_id} не найден")
        return self._public(run_id, snapshot.values)

    async def _resume(
        self, run_id: str, *, approved: bool, actor: str
    ) -> dict[str, Any]:
        config = self._config(run_id)
        snapshot = await self._graph.aget_state(config)
        if not snapshot.values:
            raise LookupError(f"Прогон {run_id} не найден")
        current = self._public(run_id, snapshot.values)
        if current["stage"] != "awaiting_approval":
            raise ValueError(f"Прогон {run_id} уже завершён: {current['stage']}")
        await self._graph.aupdate_state(config, {"approved": approved, "actor": actor})
        resumed = await self._graph.ainvoke(None, config)
        return self._public(run_id, resumed)

    async def approve(self, run_id: str, *, actor: str = "судья") -> dict[str, Any]:
        return await self._resume(run_id, approved=True, actor=actor)

    async def reject(self, run_id: str, *, actor: str = "судья") -> dict[str, Any]:
        return await self._resume(run_id, approved=False, actor=actor)
