"""Deny-by-default access policy for Case Knowledge Base (CKB).

This module is intentionally standalone (no router wiring, no DB calls) so it can be
plugged into endpoints/CLI/jobs later via an adapter dependency.

Security invariants (D-011 prep, GATE 3 BUILD_ONLY):
- deny-by-default;
- case-scope first: access is evaluated for a concrete case;
- no silent fallback on missing auth/scope;
- AUTH_MODE=off is allowed only for local single-user context (no shared/LAN bypass);
- structured denial reasons contain no PII/document text.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol
from uuid import UUID

from app.config import AuthMode, Settings
from app.models.entities import Case


class CkbAction(StrEnum):
    """Supported CKB actions for access checks."""

    BUILD = "build"
    QUERY = "query"
    PREVIEW = "preview"
    CANDIDATE = "candidate"


class CkbDenyReason(StrEnum):
    """Machine-readable denial reasons (no PII)."""

    AUTH_REQUIRED = "auth_required"
    SHARED_EXPOSURE_FORBIDDEN = "shared_exposure_forbidden"
    PRINCIPAL_INVALID = "principal_invalid"
    ROLE_FORBIDDEN = "role_forbidden"
    ACTION_FORBIDDEN = "action_forbidden"
    CASE_ACCESS_DENIED = "case_access_denied"
    UNKNOWN_ACTION = "unknown_action"


class CkbPrincipalLike(Protocol):
    """Minimal principal shape accepted by the CKB policy."""

    @property
    def user_id(self) -> UUID: ...

    @property
    def role(self) -> str: ...

    @property
    def student_code(self) -> str | None: ...


@dataclass(frozen=True)
class CkbPrincipal:
    """Principal for CKB access decisions."""

    user_id: UUID
    role: str
    student_code: str | None = None

    @classmethod
    def from_auth_principal(cls, principal: object) -> CkbPrincipal:
        """Adapter for app.auth.rbac.Principal-like objects.

        The source principal is not imported here to keep the module lightweight and
        avoid router/auth coupling.
        """

        user_id = getattr(principal, "user_id", None)
        role = getattr(principal, "role", None)
        student_code = getattr(principal, "student_code", None)
        if not isinstance(user_id, UUID) or not isinstance(role, str) or not role:
            raise CkbAccessDeniedError(
                reason=CkbDenyReason.PRINCIPAL_INVALID,
                status_code=401,
                detail="Invalid principal",
            )
        if student_code is not None and not isinstance(student_code, str):
            student_code = None
        return cls(user_id=user_id, role=role, student_code=student_code)


@dataclass(frozen=True)
class CkbAccessDecision:
    """Structured access decision (safe to log/audit)."""

    allowed: bool
    action: CkbAction
    status_code: int
    reason: CkbDenyReason | None = None
    detail: str = ""

    def raise_if_denied(self) -> None:
        if not self.allowed:
            raise CkbAccessDeniedError(
                reason=self.reason or CkbDenyReason.CASE_ACCESS_DENIED,
                status_code=self.status_code,
                detail=self.detail or "CKB access denied",
            )


class CkbAccessDeniedError(PermissionError):
    """Structured denial for CKB access checks (no PII)."""

    def __init__(self, *, reason: CkbDenyReason, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.reason = reason
        self.status_code = status_code
        self.detail = detail

    def to_dict(self) -> dict[str, object]:
        return {
            "allowed": False,
            "reason": self.reason.value,
            "status_code": self.status_code,
            "detail": self.detail,
        }


_ALLOWED_ROLES: frozenset[str] = frozenset({"admin", "lawyer", "viewer"})
_READ_ACTIONS: frozenset[CkbAction] = frozenset({CkbAction.QUERY, CkbAction.PREVIEW})
_WRITE_ACTIONS: frozenset[CkbAction] = frozenset({CkbAction.BUILD, CkbAction.CANDIDATE})
_KNOWN_ACTIONS: frozenset[CkbAction] = frozenset({*_READ_ACTIONS, *_WRITE_ACTIONS})


def _deny(
    *,
    action: CkbAction,
    reason: CkbDenyReason,
    status_code: int,
    detail: str,
) -> CkbAccessDecision:
    return CkbAccessDecision(
        allowed=False,
        action=action,
        reason=reason,
        status_code=status_code,
        detail=detail,
    )


def _allow(action: CkbAction) -> CkbAccessDecision:
    return CkbAccessDecision(allowed=True, action=action, status_code=200, reason=None, detail="")


def _normalize_action(action: CkbAction | str) -> CkbAction:
    if isinstance(action, CkbAction):
        return action
    try:
        return CkbAction(str(action))
    except ValueError as exc:
        raise CkbAccessDeniedError(
            reason=CkbDenyReason.UNKNOWN_ACTION,
            status_code=403,
            detail="Unknown CKB action",
        ) from exc


def _auth_enabled(settings: Settings) -> bool:
    return getattr(settings, "auth_mode", AuthMode.OFF) == AuthMode.LOCAL


def _role_allows_action(role: str, action: CkbAction) -> bool:
    if role == "admin":
        return action in _KNOWN_ACTIONS
    if role == "lawyer":
        return action in _KNOWN_ACTIONS
    if role == "viewer":
        return action in _READ_ACTIONS
    return False


def _is_case_owner(*, case: Case, principal: CkbPrincipalLike) -> bool:
    owner_id = getattr(case, "owner_id", None)
    if isinstance(owner_id, UUID) and owner_id == principal.user_id:
        return True

    case_student_code = getattr(case, "student_code", None)
    principal_student_code = getattr(principal, "student_code", None)
    return (
        isinstance(case_student_code, str)
        and bool(case_student_code)
        and isinstance(principal_student_code, str)
        and bool(principal_student_code)
        and case_student_code == principal_student_code
    )


def evaluate_case_access(
    principal: CkbPrincipalLike | None,
    case: Case,
    action: CkbAction | str,
    *,
    settings: Settings,
    shared_exposure: bool = False,
) -> CkbAccessDecision:
    """Evaluate CKB case access without side effects.

    Deny-by-default. The function never logs and never includes PII in decisions.

    Semantics:
    - AUTH_MODE=off: allowed only for local single-user context; shared/LAN exposure denied.
    - AUTH_MODE=local: authenticated principal required.
    - role must be admin/lawyer/viewer.
    - admin/lawyer/viewer permissions are action-scoped.
    - non-admin access requires case ownership evidence (owner_id or matching student_code).
    - legacy owner_id=None is denied for non-admins.
    - case access denials use 404 to avoid case existence disclosure.
    """

    normalized_action = _normalize_action(action)
    if normalized_action not in _KNOWN_ACTIONS:
        return _deny(
            action=normalized_action,
            reason=CkbDenyReason.UNKNOWN_ACTION,
            status_code=403,
            detail="Unknown CKB action",
        )

    if not _auth_enabled(settings):
        if shared_exposure:
            return _deny(
                action=normalized_action,
                reason=CkbDenyReason.SHARED_EXPOSURE_FORBIDDEN,
                status_code=403,
                detail="CKB access is disabled for shared exposure in AUTH_MODE=off",
            )
        # Local single-user mode: no principal required.
        return _allow(normalized_action)

    if principal is None:
        return _deny(
            action=normalized_action,
            reason=CkbDenyReason.AUTH_REQUIRED,
            status_code=401,
            detail="Authentication required",
        )

    role = getattr(principal, "role", "")
    if not isinstance(role, str) or role not in _ALLOWED_ROLES:
        return _deny(
            action=normalized_action,
            reason=CkbDenyReason.ROLE_FORBIDDEN,
            status_code=403,
            detail="Role is not allowed for CKB access",
        )

    if not _role_allows_action(role, normalized_action):
        return _deny(
            action=normalized_action,
            reason=CkbDenyReason.ACTION_FORBIDDEN,
            status_code=403,
            detail="Action is not allowed for role",
        )

    user_id = getattr(principal, "user_id", None)
    if not isinstance(user_id, UUID):
        return _deny(
            action=normalized_action,
            reason=CkbDenyReason.PRINCIPAL_INVALID,
            status_code=401,
            detail="Invalid principal",
        )

    # Case-scope check (deny-by-default). Admin is allowed within the local
    # authenticated model, but only for an explicit case loaded by caller.
    if role == "admin":
        return _allow(normalized_action)

    if _is_case_owner(case=case, principal=principal):
        return _allow(normalized_action)

    return _deny(
        action=normalized_action,
        reason=CkbDenyReason.CASE_ACCESS_DENIED,
        status_code=404,
        detail="Case not found",
    )


def require_case_access(
    principal: CkbPrincipalLike | None,
    case: Case,
    action: CkbAction | str,
    *,
    settings: Settings,
    shared_exposure: bool = False,
) -> CkbAccessDecision:
    """Deny-by-default guard; raises CkbAccessDeniedError on denial."""

    decision = evaluate_case_access(
        principal,
        case,
        action,
        settings=settings,
        shared_exposure=shared_exposure,
    )
    decision.raise_if_denied()
    return decision


def make_ckb_case_access_guard(
    *,
    action: CkbAction | str,
    settings: Settings,
    shared_exposure: bool = False,
) -> Callable[[CkbPrincipalLike | None, Case], CkbAccessDecision]:
    """Adapter factory for future router integration (no router edits required).

    Usage in a router (future, when D-011 allows mounting):

        guard = make_ckb_case_access_guard(action=CkbAction.QUERY, settings=settings)
        ...
        guard(principal, case)

    The returned callable is framework-agnostic; routers can wrap it into Depends().
    """

    normalized_action = _normalize_action(action)

    def _guard(principal: CkbPrincipalLike | None, case: Case) -> CkbAccessDecision:
        return require_case_access(
            principal,
            case,
            normalized_action,
            settings=settings,
            shared_exposure=shared_exposure,
        )

    return _guard
