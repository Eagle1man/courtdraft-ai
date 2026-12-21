"""Тесты фильтра исковых документов: возражения/жалобы не считаются исками."""

from __future__ import annotations

import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from scripts.claim_quality import is_claim_document  # noqa: E402


def test_objection_to_claim_is_not_claim() -> None:
    assert is_claim_document("02-возражение-на-исковое-заявление.txt") is False


def test_review_to_claim_is_not_claim() -> None:
    assert is_claim_document("отзыв-на-исковое-заявление.txt") is False


def test_appeal_complaint_is_not_claim() -> None:
    assert is_claim_document("апелляционная-жалоба.txt") is False


def test_motion_is_not_claim() -> None:
    assert is_claim_document("ходатайство-об-отложении.txt") is False


def test_plain_claim_is_claim() -> None:
    assert is_claim_document("01-иск.txt") is True


def test_claim_statement_is_claim() -> None:
    assert is_claim_document("01_исковое-заявление.txt") is True


def test_numbered_claim_is_claim() -> None:
    assert is_claim_document("06-иск.txt") is True


def test_attachment_to_claim_is_claim() -> None:
    assert is_claim_document("приложение-к-иску-01.pdf") is True
