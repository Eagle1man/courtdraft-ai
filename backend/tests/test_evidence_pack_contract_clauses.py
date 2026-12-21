"""Существенные пункты договора не теряются при сборке пакета.

Дефект (дело 2-115/2026): договор займа содержал пункт 1 с суммой
займа 500 000 руб. В пакет попали преамбула и пункты 2–4, а пункт 1 —
нет. Пункт стоял в числе первых шести строк файла, был короче
TITLE_MAX и не опознавался как сумма: между числом и «рублей» стоит
пояснение прописью «(пятьсот тысяч)». Поэтому строка считалась
заголовком документа и отбрасывалась целиком. Следствие: суммы займа
в пакете не было, и подтверждение расчёта опиралось на текст иска.
"""

from __future__ import annotations

import hashlib
import uuid

from app.agents.evidence_pack import (
    PER_DOCUMENT_LIMIT,
    build_evidence_pack,
    extract_money,
)
from app.models.entities import CaseDocument


def make_document(filename: str, text: str, doc_type: str = "CONTRACT") -> CaseDocument:
    return CaseDocument(
        id=uuid.uuid4(),
        case_id=uuid.uuid4(),
        filename=filename,
        document_type=doc_type,
        mime_type="text/plain",
        page_count=1,
        text=text,
        metadata_json={},
        sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
    )


def build(documents: list[CaseDocument]):
    return build_evidence_pack("2-115/2026", "Тестовый суд", "займ", documents)


LONG_PREAMBLE = (
    "Договор займа заключён в городе Саратов между гражданином "
    "Ивановым Иваном Ивановичем, именуемым в дальнейшем «Займодавец», "
    "с одной стороны, и гражданином Петровым Петром Петровичем, "
    "именуемым в дальнейшем «Заемщик», с другой стороны, о нижеследующем."
)


class TestFirstClauseWithPrincipal:
    def test_amount_in_words_is_extracted(self) -> None:
        # «(пятьсот тысяч)» — пояснение суммы, а не множитель: 500000, не 500 млн.
        assert extract_money("500 000 (пятьсот тысяч) рублей") == ["500000"]

    def test_first_clause_survives_long_preamble(self) -> None:
        text = "\n".join(
            [
                "Договор займа",
                "",
                LONG_PREAMBLE,
                "1. Займодавец передает Заемщику денежные средства в размере "
                "500 000 (пятьсот тысяч) рублей.",
                "2. Заемщик обязуется возвратить сумму займа в срок до "
                "12 июля 2025 года.",
                "3. За пользование займом проценты не начисляются.",
                "4. Подтверждением передачи денежных средств является расписка.",
                "Подписи сторон: Иванов И.И., Петров П.П.",
            ]
        )
        pack = build([make_document("02-договор-займа.txt", text)])
        texts = [item.text for item in pack.items]
        assert any("500 000" in text for text in texts), texts
        assert "500000" in pack.amounts


class TestEssentialClausesNotEvicted:
    def test_amount_and_term_survive_many_clauses(self) -> None:
        clauses = [f"{number}. Иное условие договора номер {number}." for number in range(1, 8)]
        text = "\n".join(
            [
                "Договор займа",
                "",
                LONG_PREAMBLE,
                *clauses,
                "8. Займодавец передает Заемщику денежные средства в размере "
                "500 000 (пятьсот тысяч) рублей.",
                "9. Заемщик обязуется возвратить сумму займа в срок до "
                "12 июля 2025 года.",
                "10. За пользование займом проценты не начисляются.",
                "11. Подтверждением передачи денежных средств является расписка.",
            ]
        )
        pack = build([make_document("02-договор-займа.txt", text)])
        texts = [item.text for item in pack.items]
        assert any("500 000" in text for text in texts), texts
        assert any("возвратить сумму займа" in text for text in texts), texts
        assert any("проценты не начисляются" in text for text in texts), texts

    def test_pack_is_still_capped(self) -> None:
        clauses = [f"{number}. Иное условие договора номер {number}." for number in range(1, 15)]
        text = "\n".join(
            [
                "Договор займа",
                "",
                LONG_PREAMBLE,
                *clauses,
                "15. Займодавец передает Заемщику денежные средства в размере "
                "500 000 (пятьсот тысяч) рублей.",
            ]
        )
        pack = build([make_document("02-договор-займа.txt", text)])
        from_document = [item for item in pack.items if item.source_document == "02-договор-займа.txt"]
        assert len(from_document) == PER_DOCUMENT_LIMIT
