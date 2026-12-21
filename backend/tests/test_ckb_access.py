from __future__ import annotations

import uuid

import pytest

from app.config import AuthMode, Settings
from app.models.entities import Case
from app.services.ckb.access import (
    CkbAccessDeniedError,
    CkbAction,
    CkbDenyReason,
    CkbPrincipal,
    evaluate_case_access,
    make_ckb_case_access_guard,
    require_case_access,
)


def _settings(*, auth_mode: AuthMode = AuthMode.LOCAL) -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        auth_mode=auth_mode,
    )


def _case(*, owner_id: uuid.UUID | None = None, student_code: str = "") -> Case:
    return Case(
        case_number="CKB-001",
        court_name="Test Court",
        case_type="civil",
        category="test",
        owner_id=owner_id,
        student_code=student_code,
    )


def _principal(
    *,
    role: str,
    user_id: uuid.UUID | None = None,
    student_code: str | None = None,
) -> CkbPrincipal:
    return CkbPrincipal(
        user_id=user_id or uuid.uuid4(),
        role=role,
        student_code=student_code,
    )


@pytest.mark.parametrize("action", [CkbAction.BUILD, CkbAction.QUERY, CkbAction.PREVIEW, CkbAction.CANDIDATE])
def test_deny_by_default_missing_principal_in_active_mode(action: CkbAction) -> None:
    settings = _settings(auth_mode=AuthMode.LOCAL)
    case = _case(owner_id=uuid.uuid4())

    decision = evaluate_case_access(None, case, action, settings=settings)

    assert decision.allowed is False
    assert decision.reason == CkbDenyReason.AUTH_REQUIRED
    assert decision.status_code == 401


def test_missing_principal_raises_structured_error() -> None:
    settings = _settings(auth_mode=AuthMode.LOCAL)
    case = _case(owner_id=uuid.uuid4())

    with pytest.raises(CkbAccessDeniedError) as exc:
        require_case_access(None, case, CkbAction.QUERY, settings=settings)

    err = exc.value
    assert err.reason == CkbDenyReason.AUTH_REQUIRED
    assert err.status_code == 401
    assert err.to_dict() == {
        "allowed": False,
        "reason": "auth_required",
        "status_code": 401,
        "detail": "Authentication required",
    }
    # No PII fields.
    assert "username" not in str(err.to_dict()).lower()
    assert "student_code" not in str(err.to_dict()).lower()


def test_owner_lawyer_can_access_own_case_all_actions() -> None:
    settings = _settings(auth_mode=AuthMode.LOCAL)
    owner_id = uuid.uuid4()
    case = _case(owner_id=owner_id)
    principal = _principal(role="lawyer", user_id=owner_id)

    for action in [CkbAction.BUILD, CkbAction.QUERY, CkbAction.PREVIEW, CkbAction.CANDIDATE]:
        decision = evaluate_case_access(principal, case, action, settings=settings)
        assert decision.allowed is True
        assert decision.status_code == 200
        assert decision.reason is None


def test_non_owner_lawyer_denied_with_404_semantics() -> None:
    settings = _settings(auth_mode=AuthMode.LOCAL)
    case = _case(owner_id=uuid.uuid4())
    principal = _principal(role="lawyer", user_id=uuid.uuid4())

    decision = evaluate_case_access(principal, case, CkbAction.QUERY, settings=settings)

    assert decision.allowed is False
    assert decision.reason == CkbDenyReason.CASE_ACCESS_DENIED
    assert decision.status_code == 404
    assert decision.detail == "Case not found"


def test_admin_can_access_case_in_active_mode() -> None:
    settings = _settings(auth_mode=AuthMode.LOCAL)
    case = _case(owner_id=uuid.uuid4())
    principal = _principal(role="admin", user_id=uuid.uuid4())

    for action in [CkbAction.BUILD, CkbAction.QUERY, CkbAction.PREVIEW, CkbAction.CANDIDATE]:
        decision = evaluate_case_access(principal, case, action, settings=settings)
        assert decision.allowed is True


def test_viewer_read_only_permissions() -> None:
    settings = _settings(auth_mode=AuthMode.LOCAL)
    owner_id = uuid.uuid4()
    case = _case(owner_id=owner_id)
    principal = _principal(role="viewer", user_id=owner_id)

    assert evaluate_case_access(principal, case, CkbAction.QUERY, settings=settings).allowed is True
    assert evaluate_case_access(principal, case, CkbAction.PREVIEW, settings=settings).allowed is True

    build_denied = evaluate_case_access(principal, case, CkbAction.BUILD, settings=settings)
    candidate_denied = evaluate_case_access(principal, case, CkbAction.CANDIDATE, settings=settings)

    assert build_denied.allowed is False
    assert build_denied.reason == CkbDenyReason.ACTION_FORBIDDEN
    assert build_denied.status_code == 403
    assert candidate_denied.reason == CkbDenyReason.ACTION_FORBIDDEN


def test_legacy_owner_id_none_denied_for_non_admin() -> None:
    settings = _settings(auth_mode=AuthMode.LOCAL)
    case = _case(owner_id=None)
    lawyer = _principal(role="lawyer")
    viewer = _principal(role="viewer")

    lawyer_decision = evaluate_case_access(lawyer, case, CkbAction.QUERY, settings=settings)
    viewer_decision = evaluate_case_access(viewer, case, CkbAction.PREVIEW, settings=settings)

    assert lawyer_decision.allowed is False
    assert lawyer_decision.reason == CkbDenyReason.CASE_ACCESS_DENIED
    assert lawyer_decision.status_code == 404
    assert viewer_decision.allowed is False
    assert viewer_decision.status_code == 404


def test_legacy_owner_id_none_admin_still_allowed() -> None:
    settings = _settings(auth_mode=AuthMode.LOCAL)
    case = _case(owner_id=None)
    admin = _principal(role="admin")

    decision = evaluate_case_access(admin, case, CkbAction.BUILD, settings=settings)
    assert decision.allowed is True


def test_cross_case_access_denied() -> None:
    settings = _settings(auth_mode=AuthMode.LOCAL)
    owner_id = uuid.uuid4()
    case_a = _case(owner_id=owner_id)
    case_b = _case(owner_id=uuid.uuid4())  # different owner
    principal = _principal(role="lawyer", user_id=owner_id)

    assert evaluate_case_access(principal, case_a, CkbAction.QUERY, settings=settings).allowed is True
    denied = evaluate_case_access(principal, case_b, CkbAction.QUERY, settings=settings)
    assert denied.allowed is False
    assert denied.reason == CkbDenyReason.CASE_ACCESS_DENIED


def test_student_code_match_allows_access_without_owner_id() -> None:
    settings = _settings(auth_mode=AuthMode.LOCAL)
    case = _case(owner_id=None, student_code="STU-42")
    principal = _principal(role="lawyer", student_code="STU-42")

    decision = evaluate_case_access(principal, case, CkbAction.PREVIEW, settings=settings)
    assert decision.allowed is True


def test_student_code_mismatch_denied() -> None:
    settings = _settings(auth_mode=AuthMode.LOCAL)
    case = _case(owner_id=None, student_code="STU-42")
    principal = _principal(role="lawyer", student_code="STU-99")

    decision = evaluate_case_access(principal, case, CkbAction.PREVIEW, settings=settings)
    assert decision.allowed is False
    assert decision.reason == CkbDenyReason.CASE_ACCESS_DENIED


def test_auth_mode_off_allows_only_local_single_user() -> None:
    settings = _settings(auth_mode=AuthMode.OFF)
    case = _case(owner_id=uuid.uuid4())

    # No principal in off-mode is allowed for local single-user context.
    decision = evaluate_case_access(None, case, CkbAction.QUERY, settings=settings, shared_exposure=False)
    assert decision.allowed is True


def test_auth_mode_off_denies_shared_or_lan_exposure() -> None:
    settings = _settings(auth_mode=AuthMode.OFF)
    case = _case(owner_id=uuid.uuid4())

    decision = evaluate_case_access(None, case, CkbAction.QUERY, settings=settings, shared_exposure=True)

    assert decision.allowed is False
    assert decision.reason == CkbDenyReason.SHARED_EXPOSURE_FORBIDDEN
    assert decision.status_code == 403


def test_unknown_role_denied() -> None:
    settings = _settings(auth_mode=AuthMode.LOCAL)
    case = _case(owner_id=uuid.uuid4())
    principal = _principal(role="auditor", user_id=case.owner_id)

    decision = evaluate_case_access(principal, case, CkbAction.QUERY, settings=settings)

    assert decision.allowed is False
    assert decision.reason == CkbDenyReason.ROLE_FORBIDDEN
    assert decision.status_code == 403


def test_unknown_action_denied() -> None:
    settings = _settings(auth_mode=AuthMode.LOCAL)
    case = _case(owner_id=uuid.uuid4())
    principal = _principal(role="admin")

    with pytest.raises(CkbAccessDeniedError) as exc:
        evaluate_case_access(principal, case, "delete", settings=settings)

    assert exc.value.reason == CkbDenyReason.UNKNOWN_ACTION
    assert exc.value.status_code == 403


def test_principal_from_auth_like_object() -> None:
    class AuthPrincipal:
        user_id = uuid.uuid4()
        role = "lawyer"
        username = "alice"  # PII field should not be copied into decision

    principal = CkbPrincipal.from_auth_principal(AuthPrincipal())
    assert principal.user_id == AuthPrincipal.user_id
    assert principal.role == "lawyer"
    assert principal.student_code is None


def test_adapter_factory_returns_guard_callable() -> None:
    settings = _settings(auth_mode=AuthMode.LOCAL)
    owner_id = uuid.uuid4()
    case = _case(owner_id=owner_id)
    principal = _principal(role="lawyer", user_id=owner_id)
    guard = make_ckb_case_access_guard(action=CkbAction.QUERY, settings=settings)

    decision = guard(principal, case)

    assert decision.allowed is True
    assert decision.action == CkbAction.QUERY

    with pytest.raises(CkbAccessDeniedError):
        guard(_principal(role="lawyer", user_id=uuid.uuid4()), case)


def test_decision_has_no_pii_fields() -> None:
    settings = _settings(auth_mode=AuthMode.LOCAL)
    case = _case(owner_id=uuid.uuid4(), student_code="SECRET-CODE")
    principal = _principal(role="lawyer", user_id=uuid.uuid4(), student_code="OTHER")

    decision = evaluate_case_access(principal, case, CkbAction.QUERY, settings=settings)
    payload = {
        "allowed": decision.allowed,
        "reason": decision.reason.value if decision.reason else None,
        "status_code": decision.status_code,
        "detail": decision.detail,
    }

    serialized = str(payload)
    assert "SECRET-CODE" not in serialized
    assert "OTHER" not in serialized
    assert case.case_number not in serialized
