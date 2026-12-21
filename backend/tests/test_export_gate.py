"""Гейт экспорта: DOCX нельзя выгрузить при P0 или устаревшем отчёте."""
from __future__ import annotations

import pytest


def test_blocked_on_p0() -> None:
    from app.services.export_gate import ExportBlockedError, assert_export_allowed

    with pytest.raises(ExportBlockedError):
        assert_export_allowed(p0_count=1, is_stale=False, mode="final")


def test_blocked_on_stale() -> None:
    from app.services.export_gate import ExportBlockedError, assert_export_allowed

    with pytest.raises(ExportBlockedError):
        assert_export_allowed(p0_count=0, is_stale=True, mode="final")


def test_draft_mode_allowed_with_p0() -> None:
    from app.services.export_gate import assert_export_allowed

    assert_export_allowed(p0_count=3, is_stale=True, mode="draft")


def test_final_blocked_until_verification_passes() -> None:
    """REVIEW_REQUIRED и HIGH — это не «почти готово», а отказ."""
    from app.services.export_gate import ExportBlockedError, assert_export_allowed

    with pytest.raises(ExportBlockedError) as exc:
        assert_export_allowed(
            p0_count=0,
            is_stale=False,
            mode="final",
            verification_status="REVIEW_REQUIRED",
            high_issues=3,
        )
    assert exc.value.code == "final_export_blocked"
    assert any("Проверка" in reason for reason in exc.value.reasons)
    assert any("HIGH" in reason for reason in exc.value.reasons)


def test_final_blocked_without_verification() -> None:
    """Отсутствие проверки — не «всё хорошо», а запрет финальной выгрузки."""
    from app.services.export_gate import ExportBlockedError, assert_export_allowed

    with pytest.raises(ExportBlockedError):
        assert_export_allowed(p0_count=0, is_stale=False, mode="final")


def test_final_blocked_on_open_claims_and_gaps() -> None:
    from app.services.export_gate import ExportBlockedError, assert_export_allowed

    with pytest.raises(ExportBlockedError) as exc:
        assert_export_allowed(
            p0_count=0,
            is_stale=False,
            mode="final",
            verification_status="PASS",
            open_claims=2,
            gaps_blocked=True,
        )
    joined = " ".join(exc.value.reasons)
    assert "Утверждений без подтверждения" in joined
    assert "пробелы" in joined


def test_final_allowed_on_clean_report() -> None:
    from app.services.export_gate import assert_export_allowed

    assert_export_allowed(
        p0_count=0,
        is_stale=False,
        mode="final",
        verification_status="PASS",
        draft_status="ACCEPTED",
    )


def test_final_blocked_when_project_not_accepted() -> None:
    """Чистый отчёт не заменяет принятие: финал — действие человека."""
    from app.services.export_gate import ExportBlockedError, assert_export_allowed

    with pytest.raises(ExportBlockedError) as exc:
        assert_export_allowed(
            p0_count=0,
            is_stale=False,
            mode="final",
            verification_status="PASS",
            draft_status="VERIFIED",
        )
    joined = " ".join(exc.value.reasons)
    assert "не принят человеком" in joined
    assert "VERIFIED" in joined


def test_draft_allowed_without_acceptance() -> None:
    """Черновик скачивается в любом статусе, включая непринятый проект."""
    from app.services.export_gate import assert_export_allowed

    assert_export_allowed(
        p0_count=0,
        is_stale=False,
        mode="draft",
        verification_status="PASS",
        draft_status="DRAFT",
    )


def test_reasons_capped_for_user() -> None:
    from app.services.export_gate import ExportBlockedError, assert_export_allowed

    with pytest.raises(ExportBlockedError) as exc:
        assert_export_allowed(
            p0_count=1,
            is_stale=True,
            mode="final",
            verification_status="BLOCKED",
            high_issues=2,
            open_claims=3,
            gaps_blocked=True,
            draft_status="DRAFT",
        )
    assert len(exc.value.reasons) == 5


def test_draft_allowed_even_with_every_blocker() -> None:
    from app.services.export_gate import assert_export_allowed

    assert_export_allowed(
        p0_count=5,
        is_stale=True,
        mode="draft",
        verification_status="BLOCKED",
        high_issues=9,
        open_claims=9,
        gaps_blocked=True,
    )


def test_court_attribute_fixed() -> None:
    """В export-роуте не должно быть getattr(case, 'court', '')."""
    from pathlib import Path

    source = (
        Path(__file__).resolve().parents[1] / "app" / "api" / "routes" / "drafts.py"
    ).read_text(encoding="utf-8")
    assert 'getattr(case, "court", "")' not in source
