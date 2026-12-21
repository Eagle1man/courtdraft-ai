"""Паспорт без претензионного блока не должен ронять разбор."""

from __future__ import annotations

from typing import Any

from app.drafting.claim_model import ClaimModel


def _passport(*, with_pretrial: bool) -> dict[str, Any]:
    data: dict[str, Any] = {
        "schema": "case-passport/3.1",
        "mode": "ETALON",
        "case": {"number": "2-1/2026", "court_for_header": "Районный суд"},
        "parties": {
            "plaintiff": {"full": "Истцов Иван Иванович"},
            "defendant": {"full": "Ответчиков Пётр Петрович"},
        },
        "money_kopecks": {
            "loan": 12000000,
            "repaid": 0,
            "principal": 12000000,
            "interest": 0,
            "fee_paid": 0,
            "price": 12000000,
            "total": 12000000,
        },
        "interest": {"from": "11.08.2024", "to": "05.03.2025", "days": 207},
        "claims": [
            {
                "n": 1,
                "kind": "principal",
                "amount_kopecks": 12000000,
                "text": "задолженность по договору займа",
            }
        ],
        "contract": {
            "number": "б/н",
            "date": "12.03.2025",
            "due_date": "12.04.2025",
        },
        "documents": [
            {
                "file": "payment.pdf",
                "title": "Платёжное поручение № 45 от 01.08.2024",
                "appendix": True,
            }
        ],
        "suit_date": "15.03.2025",
    }
    if with_pretrial:
        data["pretrial"] = {
            "letter_id": "L-1",
            "letter_date": "01.07.2025",
            "rpo": "123",
            "sent_date": "01.07.2025",
            "received_date": "05.07.2025",
            "term_days": 5,
            "term_end": "10.07.2025",
        }
    return data


class TestClaimModelPretrial:
    def test_missing_pretrial_is_not_a_crash(self) -> None:
        model = ClaimModel.from_passport(_passport(with_pretrial=False))
        assert model.pretrial_letter_id == ""
        assert model.pretrial_term_days == 0

    def test_present_pretrial_is_kept(self) -> None:
        model = ClaimModel.from_passport(_passport(with_pretrial=True))
        assert model.pretrial_letter_id == "L-1"
