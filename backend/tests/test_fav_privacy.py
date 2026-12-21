"""Тесты обезличивания PII: Model View, восстановление и сохранение признаков."""

from __future__ import annotations

from app.fav.privacy import PiiKind, preservation_report, redact, restore


class TestRedact:
    def test_person_replaced_with_label(self) -> None:
        text = "Истец Иванов Иван Иванович обратился в суд."
        view = redact(text)

        assert "[PERSON_1]" in view.text
        assert "Иванов Иван Иванович" not in view.text
        person_hits = [h for h in view.hits if h.kind == PiiKind.PERSON]
        assert len(person_hits) == 1
        assert person_hits[0].replacement == "[PERSON_1]"
        assert person_hits[0].original == "Иванов Иван Иванович"

    def test_same_person_twice_gets_same_label(self) -> None:
        text = (
            "Иванов Иван Иванович подал иск. "
            "Позднее Иванов Иван Иванович уточнил требования."
        )
        view = redact(text)

        person_hits = [h for h in view.hits if h.kind == PiiKind.PERSON]
        assert len(person_hits) == 2
        assert person_hits[0].replacement == "[PERSON_1]"
        assert person_hits[1].replacement == "[PERSON_1]"
        assert view.text.count("[PERSON_1]") == 2
        assert "Иванов Иван Иванович" not in view.text

    def test_phone_replaced_amount_preserved(self) -> None:
        text = "Контакт: +7 (999) 123-45-67, сумма долга 150 000 руб."
        view = redact(text)

        assert "+7 (999) 123-45-67" not in view.text
        assert any(h.kind == PiiKind.PHONE for h in view.hits)
        assert "150 000 руб." in view.text

    def test_date_preserved(self) -> None:
        text = "Договор от 01.02.2020 был подписан Петровым Петром Петровичем."
        view = redact(text)

        assert "01.02.2020" in view.text

    def test_negation_preserved(self) -> None:
        text = "Ответчик не поставил товар в срок."
        view = redact(text)

        assert "не поставил" in view.text

    def test_roles_preserved(self) -> None:
        text = "Истец и ответчик явились в судебное заседание."
        view = redact(text)

        assert "истец" in view.text.lower()
        assert "ответчик" in view.text.lower()

    def test_restore_returns_original(self) -> None:
        text = (
            "Иванов Иван Иванович, телефон +7 921 000-00-00, "
            "email test@example.com, не поставил товар на 150 000 руб. 01.02.2020."
        )
        view = redact(text)

        assert restore(view) == text

    def test_preservation_report_all_true(self) -> None:
        text = (
            "Истец указал, что ответчик не поставил товар на сумму 150 000 руб. "
            "по договору от 01.02.2020."
        )
        view = redact(text)
        report = preservation_report(text, view)

        assert report == {
            "amounts": True,
            "dates": True,
            "negations": True,
            "roles": True,
        }

    def test_email_and_snils_replaced(self) -> None:
        text = "Email: user@example.com, СНИЛС 123-456-789 00."
        view = redact(text)

        assert "user@example.com" not in view.text
        assert "123-456-789 00" not in view.text
        kinds = {h.kind for h in view.hits}
        assert PiiKind.EMAIL in kinds
        assert PiiKind.SNILS in kinds

    def test_no_pii_text_unchanged(self) -> None:
        text = "Сумма задолженности составила 150 000 руб. по состоянию на 01.02.2020."
        view = redact(text)

        assert view.text == text
        assert view.hits == []

    def test_card_replaced_plain_number_preserved(self) -> None:
        text = "Карта 1234 5678 9012 3456, код 12345."
        view = redact(text)

        assert "1234 5678 9012 3456" not in view.text
        assert any(h.kind == PiiKind.CARD for h in view.hits)
        assert "12345" in view.text
