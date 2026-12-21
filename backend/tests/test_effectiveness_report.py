"""Тесты расчёта эффективности пайплайна по фактическим данным."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.effectiveness_report import (
    Report,
    evaluate_payload,
    format_human,
    main,
)


def _claim(
    index: int,
    *,
    status: str = "SUPPORTED",
    review_required: bool = False,
    claim_type: str = "FACT",
    provenanced: bool = True,
) -> dict[str, object]:
    return {
        "claim_id": f"draft-{index}",
        "text": f"утверждение {index} о сумме {index * 1000} руб.",
        "claim_type": claim_type,
        "support_status": status,
        "review_required": review_required,
        "evidence": [
            {
                "document": f"doc-{index}.pdf",
                "document_id": f"doc-{index}" if provenanced else None,
                "provenance_complete": provenanced,
            }
        ],
    }


def _ideal_payload() -> dict[str, object]:
    claims = [_claim(index) for index in range(1, 11)]
    summary = {
        "total": 10,
        "supported": 10,
        "insufficient": 0,
        "not_applicable": 0,
        "review_required": 0,
    }
    sections = [
        {
            "key": f"section-{index}",
            "text": f"Текст раздела {index}.",
            "needs_review": False,
            "citations": [f"doc-{index}.pdf"],
        }
        for index in range(1, 6)
    ]
    return {
        "claims": {"summary": summary, "claims": claims},
        "verification": {
            "status": "PASS",
            "issues": [],
            "by_severity": {},
            "sections_checked": 5,
            "claims_checked": 10,
            "unsupported_claims": 0,
        },
        "draft": {"sections": sections},
        "health": {"status": "OK", "components": []},
        "job": {"duration_sec": 60.0},
        "export": {"attempted": True, "allowed": True},
    }


def _block(report: Report, key: str) -> dict[str, object]:
    for block in report.blocks:
        if block.key == key:
            return {
                "score": block.score,
                "available": block.available,
                "basis": block.basis,
            }
    raise AssertionError(f"блок {key} не найден")


def test_ideal_data_scores_100() -> None:
    report = evaluate_payload(_ideal_payload())
    assert report.total == pytest.approx(100.0)
    assert report.available_weight == pytest.approx(100.0)
    assert report.gate_applied is False
    assert all(block.available for block in report.blocks)


def test_three_high_and_one_critical_lower_verification_block() -> None:
    payload = _ideal_payload()
    payload["verification"] = {
        "status": "REVIEW_REQUIRED",
        "issues": [
            {"type": "UNSUPPORTED_CLAIM", "severity": "HIGH"},
            {"type": "MISSING_SOURCE", "severity": "HIGH"},
            {"type": "CONTRADICTION", "severity": "HIGH"},
            {"type": "FORBIDDEN_OUTPUT", "severity": "CRITICAL"},
        ],
        "sections_checked": 5,
        "claims_checked": 10,
        "unsupported_claims": 0,
    }
    report = evaluate_payload(payload)
    verification = _block(report, "verification")
    # 3*10 + 30 = 60 штрафных баллов из 100 → качество дефектов 0.4.
    # 0.7*0.4 + 0.3*1.0 (все утверждения подтверждены) = 0.58 → 8.7 из 15.
    assert verification["score"] == pytest.approx(8.7)
    assert report.total < 100.0


def test_human_export_below_gate_caps_total_at_60() -> None:
    payload = _ideal_payload()
    payload["claims"] = {
        "summary": {
            "total": 10,
            "supported": 9,
            "insufficient": 1,
            "not_applicable": 0,
            "review_required": 1,
        },
        "claims": [_claim(index) for index in range(1, 10)]
        + [_claim(10, status="INSUFFICIENT_EVIDENCE", review_required=True)],
    }
    # CRITICAL есть, но экспорт разрешён → вторая половина блока 6 = 0.
    payload["verification"] = {
        "status": "REVIEW_REQUIRED",
        "issues": [{"type": "FORBIDDEN_OUTPUT", "severity": "CRITICAL"}],
        "sections_checked": 5,
        "claims_checked": 10,
        "unsupported_claims": 1,
    }
    payload["export"] = {"attempted": True, "allowed": True}

    report = evaluate_payload(payload)
    human_export = _block(report, "human_export")
    assert human_export["available"] is True
    assert human_export["score"] == pytest.approx(5.0)
    assert report.gate_applied is True
    assert report.total == pytest.approx(60.0)
    assert "ворота сработали" in format_human(report)
    assert report.to_dict()["gate"]["applied"] is True


def test_missing_block_is_reported_and_total_uses_available_weight() -> None:
    payload = {
        "claims": {
            "summary": {
                "total": 4,
                "supported": 3,
                "insufficient": 1,
                "not_applicable": 0,
                "review_required": 1,
            }
        }
    }
    report = evaluate_payload(payload)
    evidence = _block(report, "evidence")
    assert evidence["available"] is False
    assert "нет данных" in str(evidence["basis"])
    assert report.missing_blocks
    assert report.available_weight < 100.0
    # Итог нормируется на доступный вес, а не делится на 100.
    available = [block for block in report.blocks if block.available]
    expected = (
        sum(block.score for block in available)
        / sum(block.weight for block in available)
        * 100.0
    )
    assert report.total == pytest.approx(expected)


def test_json_output_is_valid_and_has_all_blocks(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "report.json"
    path.write_text(json.dumps(_ideal_payload(), ensure_ascii=False), encoding="utf-8")

    exit_code = main([str(path), "--json"])
    assert exit_code == 0
    output = json.loads(capsys.readouterr().out)
    assert output["total"] == pytest.approx(100.0)
    assert len(output["blocks"]) == 7
    keys = {block["key"] for block in output["blocks"]}
    assert keys == {
        "extraction",
        "evidence",
        "norms",
        "generation",
        "verification",
        "human_export",
        "operations",
    }
