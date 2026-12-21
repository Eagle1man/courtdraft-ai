from __future__ import annotations

import json
import uuid

import pytest

from app.config import Settings
from app.masking import MaskingError, MaskingPolicy
from app.masking.service import MaskingService
from app.schemas.masking import MaskingPolicyIn


def _service(tmp_path) -> MaskingService:
    return MaskingService(
        Settings(storage_dir=tmp_path, secret_key="test-secret", _env_file=None)
    )


def _preview(service: MaskingService, policy: MaskingPolicy):
    return service.preview_draft(
        title="Иск",
        text="Истец Смирнова Ольга Викторовна",
        case_number="А40-12345/2026",
        court="Суд",
        policy=policy,
        known_names=(),
    )


def _token(
    service: MaskingService,
    case_id: uuid.UUID,
    draft_id: uuid.UUID,
    policy: MaskingPolicy,
    result,
) -> str:
    return service.preview_token(
        case_id,
        target_type="draft",
        target_id=draft_id,
        policy=policy,
        finding_ids=[item.id for item in result.findings],
    )


def test_apply_requires_confirmation_approved_findings_and_preview(tmp_path) -> None:
    service = _service(tmp_path)
    policy = MaskingPolicy(require_confirmation=False)
    result = _preview(service, policy)
    case_id = uuid.uuid4()
    draft_id = uuid.uuid4()
    token = _token(service, case_id, draft_id, policy, result)
    approved = [item.id for item in result.findings]

    with pytest.raises(MaskingError, match="подтверждение"):
        service.apply(
            case_id,
            target_type="draft",
            target_id=draft_id,
            result=result,
            policy=policy,
            approved_finding_ids=approved,
            preview_token=token,
            confirmed=False,
        )
    with pytest.raises(MaskingError, match="проверены"):
        service.apply(
            case_id,
            target_type="draft",
            target_id=draft_id,
            result=result,
            policy=policy,
            approved_finding_ids=[],
            preview_token=token,
            confirmed=True,
        )
    with pytest.raises(MaskingError, match="[Пп]редпросмотр устарел"):
        service.apply(
            case_id,
            target_type="draft",
            target_id=draft_id,
            result=result,
            policy=MaskingPolicy(categories=frozenset({"phone"})),
            approved_finding_ids=approved,
            preview_token=token,
            confirmed=True,
        )

    run = service.apply(
        case_id,
        target_type="draft",
        target_id=draft_id,
        result=result,
        policy=policy,
        approved_finding_ids=approved,
        preview_token=token,
        confirmed=True,
    )
    report_text = (run.path.parent / "report.json").read_text("utf-8")
    assert "Смирнова" not in report_text
    assert "А40-12345" not in report_text
    assert "masked_document.docx" in report_text
    assert run.report["safe"] is True
    assert json.loads(report_text)["run_id"] == run.run_id


def test_policy_schema_defaults_match_runtime_policy() -> None:
    payload = MaskingPolicyIn()
    policy = MaskingService.policy(payload)
    assert "person" in policy.categories
    assert policy.require_confirmation is True
