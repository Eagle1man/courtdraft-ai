"""Контрольные суммы ИНН, СНИЛС и карт в детекторе PII.

Неверная контрольная сумма не должна превращать кандидата в «ПДн с
уверенностью 0.98», но и не должна молча выбрасывать совпадение: человек
увидит его в предпросмотре с низкой уверенностью и решит сам.
"""

from __future__ import annotations

import pytest

from app.masking import mask_text
from app.masking.checksums import inn_is_valid, luhn_is_valid, snils_is_valid
from app.masking.detector import detect


def _confidence(text: str, category: str) -> float:
    detections = [item for item in detect(text, secret="test-secret") if item.category == category]
    assert detections, f"категория {category} не найдена в {text!r}"
    return max(item.confidence for item in detections)


@pytest.mark.parametrize(
    "value",
    [
        "7707083893",  # ИНН организации, 10 знаков
        "500100732259",  # ИНН физического лица, 12 знаков
    ],
)
def test_valid_inn_is_detected_with_high_confidence(value: str) -> None:
    assert inn_is_valid(value)
    assert _confidence(f"ИНН {value}", "inn") >= 0.95


@pytest.mark.parametrize(
    "value",
    [
        "7707083894",  # испорчен последний знак ИНН из 10
        "500100732250",  # испорчен последний знак ИНН из 12
    ],
)
def test_invalid_inn_stays_a_low_confidence_candidate(value: str) -> None:
    assert not inn_is_valid(value)
    confidence = _confidence(f"ИНН {value}", "inn")
    assert confidence < 0.95
    # Кандидат не исчезает: в предпросмотре человек должен его увидеть.
    assert _confidence(f"ИНН {value}", "inn") == pytest.approx(0.45)


def test_valid_card_passes_luhn_and_is_detected() -> None:
    assert luhn_is_valid("4111 1111 1111 1111")
    assert _confidence("Карта 4111 1111 1111 1111", "card") >= 0.9


def test_sixteen_digits_failing_luhn_are_not_a_confident_card() -> None:
    assert not luhn_is_valid("4111 1111 1111 1112")
    confidence = _confidence("Заказ 4111 1111 1111 1112", "card")
    assert confidence < 0.95


@pytest.mark.parametrize(
    ("value", "valid"),
    [
        ("112-233-445 95", True),
        ("123-456-789 64", True),
        ("112-233-445 96", False),
    ],
)
def test_snils_control_number(value: str, valid: bool) -> None:
    assert snils_is_valid(value) is valid
    confidence = _confidence(f"СНИЛС {value}", "snils")
    assert (confidence >= 0.95) is valid


def test_old_snils_is_not_judged_by_checksum() -> None:
    """Номера не больше 001-001-998 проверять нельзя — уверенность прежняя."""
    assert snils_is_valid("001-001-998 00") is None
    assert _confidence("СНИЛС 001-001-998 00", "snils") >= 0.95


def test_passport_without_checksum_keeps_previous_confidence() -> None:
    assert _confidence("паспорт 4510 123456", "passport") >= 0.95


def test_masking_still_replaces_valid_identifiers_and_hides_values() -> None:
    source = (
        "ИНН 7707083893, СНИЛС 112-233-445 95, "
        "карта 4111 1111 1111 1111."
    )
    result = mask_text(source, secret="test-secret")

    assert result.safe
    for raw in ("7707083893", "112-233-445 95", "4111 1111 1111 1111"):
        assert raw not in result.text
        assert raw not in str(result.as_dict())
    tokens = {finding.token for finding in result.findings}
    assert {"<ИНН1>", "<СНИЛС1>", "<КАРТА1>"} <= tokens
    assert all(finding.confidence >= 0.9 for finding in result.findings)


def test_invalid_identifier_is_visible_in_preview_but_requires_review() -> None:
    result = mask_text("ИНН 7707083894", secret="test-secret")
    inn_findings = [item for item in result.findings if item.category == "inn"]
    assert inn_findings
    assert all(item.confidence < 0.95 for item in inn_findings)
    assert all(item.requires_review for item in inn_findings)


def test_token_for_same_identifier_is_stable() -> None:
    first = mask_text("ИНН 7707083893", secret="test-secret")
    second = mask_text("повторно ИНН 7707083893", secret="test-secret")
    assert first.findings[0].token == second.findings[0].token
