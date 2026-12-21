"""Дедупликация и пропуск срабатываний RESOL_NO_ID.

Проверка зафиксированного кейса MVP: где по тексту резолютивки стороны
повторяются/ООО без ИНН/ОГРН и физлица-однофамильцы. Это бытовой признак
с неполной идентификацией лиц.
"""

from __future__ import annotations

from app.verification.resol_checks import check_resolution

TEXT_ORG = """Руководствуясь ст. 194-199 ГПК РФ, суд решил:
1. Взыскать с ООО «Ромашка» в пользу Иванов Иван Иванович 300 000 руб.
2. Взыскать с ООО «Ромашка» в пользу Иванов Иван Иванович 12 500 руб.
3. Взыскать с ООО «Ромашка» в пользу Иванов Иван Иванович 9 200 руб.
"""


def _ids(text: str) -> list[str]:
    return [d.id for d in check_resolution(text, {})]


def test_party_reported_once() -> None:
    ids = _ids(TEXT_ORG)
    # ООО без ИНН/ОГРН в деле одно; Иванов без идентификатора — не флаг.
    assert ids.count("RESOL_NO_ID") == 1


def test_identifier_silences_party() -> None:
    text = TEXT_ORG.replace("ООО «Ромашка»", "ООО «Ромашка» (ИНН 7701234567)")
    ids = _ids(text)
    assert ids.count("RESOL_NO_ID") == 0


def test_different_parties_both_reported() -> None:
    text = TEXT_ORG + "4. Взыскать с ООО «Василёк» в пользу Иванов Иван Иванович 100 руб."
    ids = _ids(text)
    assert ids.count("RESOL_NO_ID") == 2


def test_physical_person_without_id_not_reported() -> None:
    text = """Руководствуясь ст. 194-199 ГПК РФ, суд решил:
1. Взыскать с Иванов Иван Иванович в пользу Петров Пётр Петрович 300 000 руб.
"""
    assert "RESOL_NO_ID" not in _ids(text)


def test_same_surname_ambiguity_reported() -> None:
    text = """Руководствуясь ст. 194-199 ГПК РФ, суд решил:
1. Взыскать с Иванов Иван Иванович в пользу Сидоров Сидор Сидорович 300 000 руб.
2. Взыскать с Иванов Пётр Сергеевич в пользу Сидоров Сидор Сидорович 100 руб.
"""
    ids = _ids(text)
    # Два разных Иванова без идентификатора — неоднозначность.
    assert ids.count("RESOL_NO_ID") == 2
