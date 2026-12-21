"""Утверждения проекта: подтверждение по документам и полнота.

Этап 4 ТЗ. Проверяется не «текст похож на правду», а конкретная связь
«утверждение → документ → цитата». Утверждение без источника получает
явный статус, а не молчаливое подтверждение.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.verification.claims import (
    ChunkProvenance,
    DocumentSource,
    build_claims,
    check_completeness,
    split_claims,
)
from app.verification.contracts import ClaimStatus, ClaimType

DOCUMENTS: dict[str, DocumentSource] = {
    "иск.docx": DocumentSource(
        filename="иск.docx",
        text=(
            "Истец просит взыскать долг 80 000 руб. и проценты 9 122,19 руб. "
            "Договор займа заключён 10.02.2024."
        ),
        document_id="doc-claim",
    ),
    "возражение.docx": DocumentSource(
        filename="возражение.docx",
        text="Ответчик передал 8 000 руб. платёжным поручением.",
        document_id="doc-objection",
    ),
}


class TestSplit:
    def test_short_fragments_are_not_claims(self) -> None:
        assert split_claims("Итого. 1. РЕШИЛ.") == []

    def test_factual_sentence_is_claim(self) -> None:
        claims = split_claims("Договор займа заключён 10 февраля 2024 года.")
        assert len(claims) == 1


class TestBuildClaims:
    def test_claim_with_number_from_document_is_supported(self) -> None:
        claims = build_claims(
            "Судом установлено, что истец просит взыскать долг 80 000 руб.",
            DOCUMENTS,
        )
        assert claims
        claim = claims[0]
        assert claim.claim_type is ClaimType.AMOUNT
        assert claim.support_status is ClaimStatus.SUPPORTED
        assert claim.evidence[0].document == "иск.docx"
        assert claim.evidence[0].document_id == "doc-claim"
        assert claim.evidence[0].provenance_complete is True
        assert "80 000" in claim.evidence[0].quote

    def test_citation_from_page_gets_document_id_and_page_number(self) -> None:
        """Цитата со страницы несёт и документ, и номер страницы."""
        documents = {
            "дело.pdf": DocumentSource(
                filename="дело.pdf",
                text="Первая страница. Оплата 80 000 руб. прошла 10.02.2024.",
                document_id="doc-pdf",
                pages=(
                    (1, "Первая страница. Общие обстоятельства."),
                    (2, "Оплата 80 000 руб. прошла 10.02.2024."),
                ),
            )
        }
        claims = build_claims(
            "Судом установлено, что истец просит взыскать долг 80 000 руб.",
            documents,
        )

        claim = claims[0]
        assert claim.support_status is ClaimStatus.SUPPORTED
        assert claim.review_required is False
        ref = claim.evidence[0]
        assert ref.document_id == "doc-pdf"
        assert ref.page_number == 2
        assert ref.provenance_complete is True

    def test_citation_without_document_id_is_not_supported(self) -> None:
        """Без document_id цитату нельзя проверить — это не подтверждение."""
        documents = {"иск.docx": "Истец просит взыскать долг 80 000 руб."}
        claims = build_claims(
            "Судом установлено, что истец просит взыскать долг 80 000 руб.",
            documents,
        )

        claim = claims[0]
        assert claim.evidence, "цитата найдена, но без провенанса"
        assert claim.evidence[0].document_id is None
        assert claim.evidence[0].provenance_complete is False
        assert claim.support_status is ClaimStatus.INSUFFICIENT_EVIDENCE
        assert claim.review_required is True
        assert "document_id" in claim.review_reason

    def test_txt_without_pages_keeps_document_id_and_null_page(self) -> None:
        """У txt страницы не выдумываются: document_id есть, page_number нет."""
        documents = {
            "заявление.txt": DocumentSource(
                filename="заявление.txt",
                text="Истец просит взыскать долг 80 000 руб.",
                document_id="doc-txt",
            )
        }
        claims = build_claims(
            "Судом установлено, что истец просит взыскать долг 80 000 руб.",
            documents,
        )

        claim = claims[0]
        assert claim.support_status is ClaimStatus.SUPPORTED
        ref = claim.evidence[0]
        assert ref.document_id == "doc-txt"
        assert ref.page_number is None
        assert ref.provenance_complete is True

    def test_invented_amount_is_not_supported(self) -> None:
        claims = build_claims(
            "Взыскать расходы на представителя 6 470 руб. с ответчика.",
            DOCUMENTS,
        )
        claim = claims[0]
        assert claim.support_status is ClaimStatus.INSUFFICIENT_EVIDENCE
        assert claim.review_required is True
        assert "6 470" in claim.review_reason

    def test_invented_date_is_not_supported(self) -> None:
        claims = build_claims(
            "Договор займа заключён между сторонами 15.07.2025 в городе.",
            DOCUMENTS,
        )
        assert claims[0].support_status is ClaimStatus.INSUFFICIENT_EVIDENCE

    def test_claim_without_numbers_is_not_auto_confirmed(self) -> None:
        claims = build_claims(
            "Суд оценил представленные сторонами доказательства в совокупности.",
            DOCUMENTS,
        )
        assert claims[0].support_status is ClaimStatus.NOT_APPLICABLE


def _document_with(text: str) -> dict[str, DocumentSource]:
    return {
        "иск.docx": DocumentSource(
            filename="иск.docx",
            text=text,
            document_id="doc-claim",
        )
    }


class TestDateNormalization:
    """Даты сравниваются по значению, а не по написанию."""

    def test_word_date_in_material_matches_numeric_claim_date(self) -> None:
        claims = build_claims(
            "Судом установлено, что заём предоставлен со сроком возврата "
            "до 12.07.2025.",
            _document_with("Договор займа заключён на срок до 12 июля 2025 года."),
        )
        claim = claims[0]
        assert claim.support_status is ClaimStatus.SUPPORTED
        assert "нет в материалах" not in claim.review_reason
        assert claim.evidence[0].match_method == "normalized_date"
        assert "12 июля 2025 года" in claim.evidence[0].quote

    def test_numeric_date_in_material_matches_word_claim_date(self) -> None:
        claims = build_claims(
            "Судом установлено, что заём предоставлен со сроком возврата "
            "до 12 июля 2025 года.",
            _document_with("Договор займа заключён на срок до 12.07.2025."),
        )
        claim = claims[0]
        assert claim.support_status is ClaimStatus.SUPPORTED
        assert "нет в материалах" not in claim.review_reason

    @pytest.mark.parametrize(
        "material_date",
        ["12/07/2025", "12-07-2025", "12 июл. 2025"],
    )
    def test_supported_date_formats_are_matched(
        self, material_date: str
    ) -> None:
        claims = build_claims(
            "Судом установлено, что заём предоставлен со сроком возврата "
            "до 12.07.2025.",
            _document_with(f"Договор займа заключён на срок до {material_date}."),
        )
        claim = claims[0]
        assert claim.support_status is ClaimStatus.SUPPORTED
        assert "нет в материалах" not in claim.review_reason

    def test_absent_date_is_still_insufficient(self) -> None:
        claims = build_claims(
            "Судом установлено, что заём должен быть возвращён 01.02.2030.",
            _document_with("Договор займа заключён на срок до 12 июля 2025 года."),
        )
        claim = claims[0]
        assert claim.support_status is ClaimStatus.INSUFFICIENT_EVIDENCE
        assert "01.02.2030" in claim.review_reason

    def test_date_of_normative_act_is_not_checked_against_materials(self) -> None:
        claims = build_claims(
            "Разрешая спор, суд руководствуется Постановлением Пленума "
            "Верховного Суда РФ от 24.03.2016 № 7 о применении норм.",
            _document_with("Договор займа заключён на срок до 12 июля 2025 года."),
        )
        claim = claims[0]
        assert claim.support_status is not ClaimStatus.INSUFFICIENT_EVIDENCE
        assert "нет в материалах" not in claim.review_reason

    def test_same_month_but_other_day_is_not_a_match(self) -> None:
        claims = build_claims(
            "Судом установлено, что заём предоставлен со сроком возврата "
            "до 12.07.2025.",
            _document_with("Договор займа заключён на срок до 21 июля 2025 года."),
        )
        claim = claims[0]
        assert claim.support_status is ClaimStatus.INSUFFICIENT_EVIDENCE
        assert "12.07.2025" in claim.review_reason


class TestCitationParagraph:
    """Абзац цитаты: место в документе, а не поиск по всему тексту."""

    def test_citation_from_chunk_uses_chunk_paragraph(self) -> None:
        documents = {
            "иск.docx": DocumentSource(
                filename="иск.docx",
                text="Общие обстоятельства.\n\nИстец просит взыскать долг 80 000 руб.",
                document_id="doc-claim",
                chunks=(
                    ChunkProvenance(
                        text="Истец просит взыскать долг 80 000 руб.", paragraph=2
                    ),
                ),
            )
        }
        claims = build_claims(
            "Судом установлено, что истец просит взыскать долг 80 000 руб.",
            documents,
        )

        ref = claims[0].evidence[0]
        assert ref.paragraph == 2
        assert ref.document_id == "doc-claim"
        assert ref.provenance_complete is True

    def test_paragraph_without_chunks_is_counted_by_newline(self) -> None:
        """Без чанков абзац считается по однозначному смещению цитаты."""
        documents = {
            "иск.txt": DocumentSource(
                filename="иск.txt",
                text="Общие обстоятельства.\nИстец просит взыскать долг 80 000 руб.",
                document_id="doc-txt",
            )
        }
        claims = build_claims(
            "Судом установлено, что истец просит взыскать долг 80 000 руб.",
            documents,
        )

        ref = claims[0].evidence[0]
        assert ref.paragraph == 2
        assert ref.paragraph != 0

    def test_ambiguous_paragraph_is_none(self) -> None:
        """Цитата в нескольких абзацах — номер не выдумывается."""
        documents = {
            "иск.txt": DocumentSource(
                filename="иск.txt",
                text="Долг 80 000 руб.\nДолг 80 000 руб.",
                document_id="doc-txt",
            )
        }
        claims = build_claims(
            "Судом установлено, что истец просит взыскать долг 80 000 руб.",
            documents,
        )

        ref = claims[0].evidence[0]
        assert ref.paragraph is None
        assert ref.page_number is None
        assert ref.provenance_complete is True

    def test_paragraph_serializes_and_allows_null(self) -> None:
        """Поле присутствует в JSON и допускает null (совместимость)."""
        documents = {
            "иск.txt": DocumentSource(
                filename="иск.txt",
                text="Долг 80 000 руб.\nДолг 80 000 руб.",
                document_id="doc-txt",
            )
        }
        claims = build_claims(
            "Судом установлено, что истец просит взыскать долг 80 000 руб.",
            documents,
        )

        dumped = claims[0].evidence[0].model_dump(mode="json")
        assert "paragraph" in dumped
        assert dumped["paragraph"] is None


class TestCompleteness:
    def test_missing_requirement_is_reported(self) -> None:
        draft = "Взыскать долг 80 000 руб."
        missing = check_completeness(draft, [Decimal("80000"), Decimal("9122.19")])
        assert len(missing) == 1
        assert "9 122" in missing[0].text
        assert missing[0].review_required is True

    def test_all_requirements_present(self) -> None:
        draft = "Взыскать 80 000 руб. и 9 122,19 руб."
        assert check_completeness(draft, [Decimal("80000"), Decimal("9122.19")]) == []
