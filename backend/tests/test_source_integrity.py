"""Тесты для source_integrity: целостность источника и поддержка утверждений."""

from __future__ import annotations

from dataclasses import asdict

from app.verification.source_integrity import (
    ClaimSupportResult,
    ClaimSupportStatus,
    SourceIntegrityResult,
    SourceIntegrityStatus,
    SourceRef,
    check_claim_support,
    check_source_integrity,
    evaluate_claims,
)


def test_valid_quote() -> None:
    """Валидная цитата находится в указанном документе."""
    sources = {"isk.pdf": "Истец просит взыскать долг в размере 10000 рублей."}
    ref = SourceRef(document="isk.pdf", quote="взыскать долг в размере 10000 рублей")

    result = check_source_integrity(ref, sources)

    assert result.status == SourceIntegrityStatus.VALID
    assert result.document == "isk.pdf"


def test_quote_normalized_spaces_case_yo() -> None:
    """Цитата матчится при отличиях пробелов, регистра и ё/е."""
    sources = {"акт.txt": "Счёт был оплачен.  Документ   подписан сторонами."}
    ref = SourceRef(document="акт.txt", quote="счет был оплачен. документ подписан сторонами.")

    result = check_source_integrity(ref, sources)

    assert result.status == SourceIntegrityStatus.VALID


def test_quote_normalized_quotes() -> None:
    """Типографские кавычки не ломают проверку цитаты."""
    sources = {"doc.txt": 'Компания ответила: "оплата будет завтра".'}
    ref = SourceRef(document="doc.txt", quote="Компания ответила: «оплата будет завтра».")

    result = check_source_integrity(ref, sources)

    assert result.status == SourceIntegrityStatus.VALID


def test_document_not_found() -> None:
    """Несуществующий документ даёт DOCUMENT_NOT_FOUND."""
    sources = {"a.txt": "текст"}
    ref = SourceRef(document="missing.txt", quote="текст")

    result = check_source_integrity(ref, sources)

    assert result.status == SourceIntegrityStatus.DOCUMENT_NOT_FOUND
    assert result.document == "missing.txt"


def test_empty_quote() -> None:
    """Пустая цитата не считается подтверждением."""
    sources = {"a.txt": "текст"}
    ref = SourceRef(document="a.txt", quote="   ")

    result = check_source_integrity(ref, sources)

    assert result.status == SourceIntegrityStatus.EMPTY_QUOTE
    assert result.document == "a.txt"


def test_quote_not_found() -> None:
    """Отсутствующая цитата даёт QUOTE_NOT_FOUND."""
    sources = {"a.txt": "В договоре указана сумма 5000 рублей."}
    ref = SourceRef(document="a.txt", quote="сумма 9000 рублей")

    result = check_source_integrity(ref, sources)

    assert result.status == SourceIntegrityStatus.QUOTE_NOT_FOUND


def test_basename_lookup_case_insensitive() -> None:
    """Документ ищется по basename без учёта регистра и пути."""
    sources = {r"C:\case\DOVERENNOST.PDF": "Доверенность выдана 01.02.2024."}
    ref = SourceRef(document="doverennost.pdf", quote="Доверенность выдана 01.02.2024.")

    result = check_source_integrity(ref, sources)

    assert result.status == SourceIntegrityStatus.VALID
    assert result.document == r"C:\case\DOVERENNOST.PDF"


def test_claim_supported_by_one_source() -> None:
    """Утверждение подтверждается одной валидной ссылкой."""
    sources = {"договор.txt": "Оплата должна быть произведена до 10 марта 2024 года."}
    refs = [SourceRef(document="договор.txt", quote="до 10 марта 2024 года")]

    result = check_claim_support("Срок оплаты установлен договором", refs, sources)

    assert result.status == ClaimSupportStatus.SUPPORTED
    assert result.supporting_documents == ["договор.txt"]


def test_claim_supported_by_multiple_sources() -> None:
    """Утверждение может опираться на несколько валидных источников."""
    sources = {
        "договор.txt": "Сумма договора 100 000 рублей.",
        "акт.txt": "Стороны подтвердили сумму 100 000 рублей.",
    }
    refs = [
        SourceRef(document="договор.txt", quote="Сумма договора 100 000 рублей"),
        SourceRef(document="акт.txt", quote="сумму 100 000 рублей"),
    ]

    result = check_claim_support("Сумма договора 100 000 рублей", refs, sources)

    assert result.status == ClaimSupportStatus.SUPPORTED
    assert result.supporting_documents == ["договор.txt", "акт.txt"]


def test_claim_unsupported_without_valid_refs() -> None:
    """Без валидных ссылок утверждение не подтверждено."""
    sources = {"договор.txt": "Сумма договора 100 000 рублей."}
    refs = [SourceRef(document="договор.txt", quote="Сумма договора 200 000 рублей")]

    result = check_claim_support("Сумма договора 200 000 рублей", refs, sources)

    assert result.status == ClaimSupportStatus.UNSUPPORTED
    assert result.supporting_documents == []


def test_claim_contradicted() -> None:
    """Явное противоречие имеет приоритет над подтверждением."""
    sources = {"договор.txt": "Сумма договора 100 000 рублей."}
    refs = [SourceRef(document="договор.txt", quote="Сумма договора 100 000 рублей")]

    result = check_claim_support(
        "Сумма договора 100 000 рублей",
        refs,
        sources,
        contradicted_by=["экспертиза.txt"],
    )

    assert result.status == ClaimSupportStatus.CONTRADICTED
    assert result.supporting_documents == []


def test_empty_claim_is_unverifiable() -> None:
    """Пустое утверждение нельзя проверить."""
    sources = {"a.txt": "любой текст"}

    result = check_claim_support("   ", [SourceRef("a.txt", "любой текст")], sources)

    assert result.status == ClaimSupportStatus.UNVERIFIABLE


def test_invalid_quote_does_not_support_claim() -> None:
    """Невалидная цитата не делает утверждение подтверждённым."""
    sources = {"a.txt": "Факт А подтверждён."}
    refs = [
        SourceRef(document="a.txt", quote="Факт Б подтверждён"),
        SourceRef(document="missing.txt", quote="Факт А подтверждён"),
    ]

    result = check_claim_support("Факт Б подтверждён", refs, sources)

    assert result.status == ClaimSupportStatus.UNSUPPORTED


def test_evaluate_claims_batch() -> None:
    """Пакетная проверка возвращает результат по каждому утверждению."""
    sources = {
        "a.txt": "Поставщик передал товар.",
        "b.txt": "Покупатель принял товар без замечаний.",
    }
    claims = [
        ("Товар передан", [SourceRef("a.txt", "Поставщик передал товар")]),
        ("Товар принят", [SourceRef("b.txt", "принял товар без замечаний")]),
        ("Оплата произведена", [SourceRef("a.txt", "оплата произведена")]),
    ]

    results = evaluate_claims(
        claims,
        sources,
        contradicted={"Товар принят": ["возражения.txt"]},
    )

    assert [item.status for item in results] == [
        ClaimSupportStatus.SUPPORTED,
        ClaimSupportStatus.CONTRADICTED,
        ClaimSupportStatus.UNSUPPORTED,
    ]
    assert results[0].supporting_documents == ["a.txt"]


def test_result_serialization() -> None:
    """Результаты сериализуются в простой словарь."""
    integrity = SourceIntegrityResult(
        status=SourceIntegrityStatus.VALID,
        document="a.txt",
        quote="цитата",
        reason="ok",
    )
    claim = ClaimSupportResult(
        claim="утверждение",
        status=ClaimSupportStatus.SUPPORTED,
        supporting_documents=["a.txt"],
        reason="ok",
    )

    integrity_dict = integrity.to_dict()
    claim_dict = claim.to_dict()

    assert integrity_dict == {
        "status": "VALID",
        "document": "a.txt",
        "quote": "цитата",
        "reason": "ok",
    }
    assert claim_dict["status"] == "SUPPORTED"
    assert claim_dict["supporting_documents"] == ["a.txt"]
    # dataclasses.asdict тоже работает (enum останется enum до нашего to_dict)
    raw = asdict(integrity)
    assert raw["document"] == "a.txt"
