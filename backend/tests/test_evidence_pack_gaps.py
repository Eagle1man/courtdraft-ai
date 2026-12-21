from __future__ import annotations

from uuid import uuid4

from app.agents.evidence_pack import build_evidence_pack
from app.models.entities import CaseDocument

LEGAL_GAP = "Нет данных: правовая позиция / подтверждённые нормы права"
FACTS_GAP = "Нет данных: установленные обстоятельства"


def _doc(
    filename: str,
    document_type: str,
    text: str,
) -> CaseDocument:
    return CaseDocument(
        id=uuid4(),
        case_id=uuid4(),
        filename=filename,
        document_type=document_type,
        text=text,
        mime_type="text/plain",
        sha256="0" * 64,
    )


def _pack(*docs: CaseDocument):
    return build_evidence_pack(
        case_number="2-1234/2026",
        court_name="Районный суд",
        category="civil",
        documents=list(docs),
    )


def test_claim_with_norms_has_no_legal_position_gap() -> None:
    pack = _pack(
        _doc(
            "claim.txt",
            "CLAIM",
            "Прошу взыскать долг по договору займа. "
            "Основание: ст. 807, 809, 810 ГК РФ, ст. 131, 132 ГПК РФ.",
        )
    )

    assert LEGAL_GAP not in pack.gaps
    assert pack.has_material_laws is True
    assert pack.material_laws


def test_claim_without_norms_has_legal_position_gap() -> None:
    pack = _pack(
        _doc(
            "claim.txt",
            "CLAIM",
            "Прошу взыскать задолженность по договору поставки.",
        )
    )

    assert LEGAL_GAP in pack.gaps
    assert pack.has_material_laws is False
    assert pack.material_laws == []


def test_norms_only_in_appendix_are_counted() -> None:
    pack = _pack(
        _doc("claim.txt", "CLAIM", "Прошу взыскать задолженность по договору."),
        _doc(
            "appendix.txt",
            "APPLICATION",
            "Приложение: расчет основан на ст. 395 ГК РФ.",
        ),
    )

    assert LEGAL_GAP not in pack.gaps
    assert pack.has_material_laws is True
    assert any("395" in law for law in pack.material_laws)


def test_norms_in_protocol_are_counted() -> None:
    pack = _pack(
        _doc(
            "protocol.txt",
            "PROTOCOL",
            "Суд огласил материалы дела. Истец сослался на ст. 309 ГК РФ.",
        )
    )

    assert LEGAL_GAP not in pack.gaps
    assert pack.has_material_laws is True


def test_empty_pack_has_both_gaps() -> None:
    pack = _pack()

    assert LEGAL_GAP in pack.gaps
    assert FACTS_GAP in pack.gaps
    assert pack.has_material_laws is False
    assert pack.material_laws == []


def test_claim_circumstances_do_not_trigger_established_facts_gap() -> None:
    pack = _pack(
        _doc(
            "claim.txt",
            "CLAIM",
            "Истец передал ответчику денежные средства по договору займа. "
            "Ответчик сумму не вернул. Прошу взыскать долг.",
        )
    )

    assert FACTS_GAP not in pack.gaps
    assert pack.by_category("claims")


def test_no_circumstances_triggers_established_facts_gap() -> None:
    # No documents => no extracted items/categories at all.
    pack = _pack()

    assert FACTS_GAP in pack.gaps


def test_has_material_laws_false_when_no_norms() -> None:
    pack = _pack(
        _doc("note.txt", "OTHER", "Текст без ссылок на нормативные акты и статьи.")
    )

    assert pack.has_material_laws is False
    assert pack.material_laws == []


def test_material_laws_list_contains_parsed_norms() -> None:
    pack = _pack(
        _doc(
            "claim.txt",
            "CLAIM",
            "Прошу взыскать сумму по ст. 807 ГК РФ и ст. 131 ГПК РФ.",
        )
    )

    assert pack.has_material_laws is True
    assert "ст. 807 ГК РФ" in pack.material_laws
    assert "ст. 131 ГПК РФ" in pack.material_laws


def test_norms_in_claim_without_legal_position_category_no_gap() -> None:
    # Bug case: norms are cited inside claim text; classifier keeps sentence as claim.
    pack = _pack(
        _doc(
            "claim.txt",
            "CLAIM",
            "Прошу взыскать долг по ст. 807, 809, 810 ГК РФ и применить ст. 131, 132 ГПК РФ.",
        )
    )

    assert not pack.by_category("legal_position")
    assert LEGAL_GAP not in pack.gaps


def test_protocol_circumstances_do_not_trigger_established_facts_gap() -> None:
    pack = _pack(
        _doc(
            "protocol.txt",
            "PROTOCOL",
            "Суд заслушал стороны. Истец поддержал требования. Ответчик возражал.",
        )
    )

    assert FACTS_GAP not in pack.gaps


def test_established_facts_gap_absent_when_only_legal_position_present() -> None:
    # Norm-only material: no factual circumstances, so facts gap should remain.
    pack = _pack(
        _doc(
            "law_ref.txt",
            "OTHER",
            "Применению подлежит ст. 333 ГК РФ.",
        )
    )

    assert LEGAL_GAP not in pack.gaps
    assert FACTS_GAP in pack.gaps


def test_both_gaps_absent_when_norms_and_circumstances_present() -> None:
    pack = _pack(
        _doc(
            "claim.txt",
            "CLAIM",
            "Истец передал ответчику 100 000 рублей. "
            "Прошу взыскать долг по ст. 807 ГК РФ.",
        )
    )

    assert LEGAL_GAP not in pack.gaps
    assert FACTS_GAP not in pack.gaps


def test_to_dict_exposes_material_law_fields() -> None:
    pack = _pack(
        _doc(
            "claim.txt",
            "CLAIM",
            "Прошу взыскать долг по ст. 809 ГК РФ.",
        )
    )

    data = pack.to_dict()
    assert data["has_material_laws"] is True
    assert isinstance(data["material_laws"], list)
    assert "ст. 809 ГК РФ" in data["material_laws"]


def test_amount_gap_still_present_when_no_amounts() -> None:
    pack = _pack(
        _doc(
            "claim.txt",
            "CLAIM",
            "Прошу взыскать долг по ст. 807 ГК РФ. Ответчик не вернул деньги.",
        )
    )

    assert "Нет данных: суммы требования" in pack.gaps
