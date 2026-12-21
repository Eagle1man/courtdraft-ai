"""Трасса запуска: data/runs/<run_id>.json.

В файле только идентификаторы, статусы и хеши — ни одного фрагмента
материалов дела. Запись инкрементальная, каждый inflow сохраняется
атомарно (временный файл + os.replace), поэтому при падении процесса
остаётся последняя полная версия.
"""

from __future__ import annotations

import hashlib
import os
import re
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .state import AgentBudget, AgentRole, AgentStage, RunStatus

_RUN_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}\Z")


def new_run_id() -> str:
    return f"agents-{uuid.uuid4().hex[:12]}"


def digest(value: str) -> str:
    """Хешируем текст для трассы: сам текст туда попадать не должен."""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class TokenUsage(BaseModel):
    prompt: int = 0
    completion: int = 0

    @property
    def total(self) -> int:
        return self.prompt + self.completion


class ToolCall(BaseModel):
    name: str
    args_sha256: str = ""
    result_summary: str = ""
    injection_findings: int = 0


class StageRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    index: int
    stage: AgentStage
    role: AgentRole
    started_at: str = Field(default_factory=_now)
    finished_at: str = ""
    latency_ms: int = 0
    model: str = ""
    provider: str = ""
    is_mock: bool = False
    tokens: TokenUsage = Field(default_factory=TokenUsage)
    tools: tuple[ToolCall, ...] = ()
    citations: tuple[str, ...] = ()
    output_sha256: str = ""
    status: str = "ok"


class CitationRecord(BaseModel):
    citation: str
    document_id: str = ""
    quote_sha256: str = ""
    status: str = "absent"
    in_final: bool = False


class InjectionWarning(BaseModel):
    stage: AgentStage
    kind: str
    line: int = 0


class ErrorRecord(BaseModel):
    stage: AgentStage
    error_type: str
    # Сообщение не локализовано: текст исключения может содержать ПДн.
    message: str = ""


class BudgetRecord(BaseModel):
    max_steps: int
    steps_used: int = 0
    max_tokens: int
    tokens_used: int = 0
    max_fix_rounds: int
    fix_rounds_used: int = 0


class FinalRecord(BaseModel):
    text_sha256: str = ""
    verification_status: str = ""
    valid_citations: int = 0
    invalid_citations_excluded: int = 0
    #: Ссылок, вычеркнутых из финального текста как неподтверждённые.
    invalid_citations_removed: int = 0
    #: Типы blocking-замечаний верификатора — без текста дела.
    blocking_issue_types: tuple[str, ...] = ()
    docx_sha256: str = ""


class RunTrace(BaseModel):
    schema_version: int = 1
    run_id: str
    case_id: str
    profile: str = "civil"
    status: RunStatus = RunStatus.RUNNING
    started_at: str = Field(default_factory=_now)
    finished_at: str = ""
    budget: BudgetRecord
    stages: list[StageRecord] = Field(default_factory=list)
    citations: list[CitationRecord] = Field(default_factory=list)
    injection_warnings: list[InjectionWarning] = Field(default_factory=list)
    final: FinalRecord | None = None
    errors: list[ErrorRecord] = Field(default_factory=list)

    @field_validator("run_id")
    @classmethod
    def _safe_run_id(cls, value: str) -> str:
        if not _RUN_ID_RE.fullmatch(value):
            raise ValueError("run_id может содержать только буквы, цифры, - и _")
        return value


class RunTraceWriter:
    """Один writer на запуск; потокобезопасен для фоновых заданий."""

    def __init__(
        self,
        *,
        run_id: str,
        case_id: str,
        runs_dir: Path,
        profile: str = "civil",
        budget: AgentBudget | None = None,
    ) -> None:
        effective = budget or AgentBudget()
        self._trace = RunTrace(
            run_id=run_id,
            case_id=case_id,
            profile=profile,
            budget=BudgetRecord(
                max_steps=effective.max_steps,
                max_tokens=effective.max_tokens,
                max_fix_rounds=effective.max_fix_rounds,
            ),
        )
        self._path = Path(runs_dir) / f"{run_id}.json"
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._flush()

    @property
    def path(self) -> Path:
        return self._path

    @property
    def trace(self) -> RunTrace:
        return self._trace

    def append_step(self, record: StageRecord) -> None:
        with self._lock:
            self._trace.stages.append(record)
            self._trace.budget.steps_used = len(self._trace.stages)
            self._trace.budget.tokens_used += record.tokens.total
            self._flush()

    def add_citation(self, record: CitationRecord) -> None:
        with self._lock:
            self._trace.citations.append(record)
            self._flush()

    def add_injection_warning(self, record: InjectionWarning) -> None:
        with self._lock:
            self._trace.injection_warnings.append(record)
            self._flush()

    def set_error(self, *, stage: AgentStage, error_type: str) -> None:
        with self._lock:
            self._trace.errors.append(ErrorRecord(stage=stage, error_type=error_type))
            self._flush()

    def finalize(
        self,
        status: RunStatus,
        *,
        final: FinalRecord | None = None,
        fix_rounds: int = 0,
    ) -> None:
        with self._lock:
            self._trace.status = status
            self._trace.finished_at = _now()
            self._trace.budget.fix_rounds_used = fix_rounds
            if final is not None:
                self._trace.final = final
            self._flush()

    def _flush(self) -> None:
        """Полная перезапись через temporary + atomic replace."""
        temporary = self._path.with_name(f"{self._path.stem}.{os.getpid()}.tmp")
        temporary.write_text(
            self._trace.model_dump_json(indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        os.replace(temporary, self._path)
