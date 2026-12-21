"""Разрешения владельца на отправку задач учителю.

Разрешение — запись с областью действия и лимитами, а не булев флаг:
по ней видно, кто, когда и на что дал согласие. Авторазрешение — тоже
запись (``AUTO-ALL``), а не отсутствие проверки: аудит обязан показать,
что гейт был пройден, а не обойдён.
"""

from __future__ import annotations

import json
import threading
from datetime import datetime
from pathlib import Path

from pydantic import Field

from app.distillation.schema import CdtpModel, Id, SourceMode

APPROVALS_FILE = "approvals.jsonl"

#: Идентификатор постоянного авторазрешения. Один на установку: разные
#: записи с одним id запрещены хранилищем.
AUTO_APPROVAL_ID = "AUTO-ALL"


class ApprovalRequiredError(PermissionError):
    """Отправка запрещена: нет разрешения или оно не покрывает батч."""


class TeacherApproval(CdtpModel):
    """Разрешение на отправку задач учителю."""

    approval_id: Id
    approved_by: str = Field(min_length=1)
    role: str = ""
    source_modes: list[SourceMode] = Field(min_length=1)
    max_tasks: int = Field(gt=0)
    max_tokens: int = Field(ge=0, description="0 = без ограничения по токенам")
    approved_at: datetime
    decision_reference: str = Field(min_length=1)
    note: str = ""
    expires_at: datetime | None = None

    def covers(self, source_mode: SourceMode, tasks: int, tokens: int) -> bool:
        """Покрывает ли разрешение указанный объём работ."""
        if source_mode not in self.source_modes:
            return False
        if tasks > self.max_tasks:
            return False
        return self.max_tokens == 0 or tokens <= self.max_tokens

    def is_active(self, now: datetime) -> bool:
        """Действует ли разрешение на момент ``now``."""
        return self.expires_at is None or self.expires_at > now


class ApprovalStore:
    """Append-only журнал разрешений в JSONL."""

    def __init__(self, root: Path) -> None:
        self._root = root
        self._lock = threading.Lock()

    @property
    def path(self) -> Path:
        return self._root / APPROVALS_FILE

    def append(self, approval: TeacherApproval) -> None:
        with self._lock:
            existing = {item.approval_id for item in self.all()}
            if approval.approval_id in existing:
                msg = f"разрешение с approval_id={approval.approval_id} уже записано"
                raise ValueError(msg)
            self._root.mkdir(parents=True, exist_ok=True)
            line = approval.model_dump_json()
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(line)
                handle.write("\n")

    def all(self) -> list[TeacherApproval]:
        if not self.path.exists():
            return []
        items: list[TeacherApproval] = []
        with self.path.open("r", encoding="utf-8") as handle:
            for line_no, raw in enumerate(handle, start=1):
                line = raw.strip()
                if not line:
                    continue
                try:
                    items.append(TeacherApproval.model_validate(json.loads(line)))
                except (json.JSONDecodeError, ValueError) as exc:
                    msg = f"{APPROVALS_FILE}: некорректная запись в строке {line_no}: {exc}"
                    raise ValueError(msg) from exc
        return items

    def find(self, approval_id: str) -> TeacherApproval | None:
        for item in self.all():
            if item.approval_id == approval_id:
                return item
        return None

    def active(self, now: datetime) -> list[TeacherApproval]:
        return [item for item in self.all() if item.is_active(now)]


def assert_approved(
    approval: TeacherApproval | None,
    *,
    source_mode: SourceMode,
    tasks: int,
    tokens: int,
) -> None:
    """Пропустить батч только при покрывающем разрешении."""
    if approval is None:
        msg = "нет разрешения владельца на отправку задач учителю"
        raise ApprovalRequiredError(msg)

    problems: list[str] = []
    if source_mode not in approval.source_modes:
        problems.append(f"режим {source_mode.value} не входит в разрешение")
    if tasks > approval.max_tasks:
        problems.append(f"задачи: {tasks} больше лимита {approval.max_tasks}")
    if approval.max_tokens != 0 and tokens > approval.max_tokens:
        problems.append(f"токены: {tokens} больше лимита {approval.max_tokens}")
    if problems:
        msg = "разрешение не покрывает батч: " + "; ".join(problems)
        raise ApprovalRequiredError(msg)


def auto_approval(
    *,
    approved_by: str,
    decision_reference: str,
    now: datetime,
    role: str = "LEGAL_RISK_OWNER",
    approval_id: str = AUTO_APPROVAL_ID,
    note: str = "Авторазрешение владельца на все батчи",
) -> TeacherApproval:
    """Постоянное разрешение на все режимы без лимитов.

    Реальные материалы дела оно не открывает: запрет на них живёт в
    ``policy.assert_sendable`` и не зависит от разрешения.
    """
    return TeacherApproval(
        approval_id=approval_id,
        approved_by=approved_by,
        role=role,
        source_modes=list(SourceMode),
        max_tasks=10**9,
        max_tokens=0,
        approved_at=now,
        decision_reference=decision_reference,
        note=note,
        expires_at=None,
    )


def load_or_create_auto(
    store: ApprovalStore,
    *,
    approved_by: str,
    decision_reference: str,
    now: datetime,
) -> TeacherApproval:
    """Вернуть авторазрешение, записав его в журнал при первом обращении."""
    existing = store.find(AUTO_APPROVAL_ID)
    if existing is not None:
        return existing
    approval = auto_approval(
        approved_by=approved_by,
        decision_reference=decision_reference,
        now=now,
    )
    store.append(approval)
    return approval
