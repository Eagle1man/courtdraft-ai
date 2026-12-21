from app.law.norm_ref import parse_norm_ref
from app.verification.engine import _laws_in


def test_laws_in_recognizes_genitive_code_name_gk() -> None:
    refs = _laws_in("в соответствии со ст. 807 ГРАЖДАНСКОГО и ст. 810 ГРАЖДАНСКОГО")
    assert ("807", "ГК") in refs
    assert ("810", "ГК") in refs


def test_laws_in_recognizes_short_code_without_rf() -> None:
    refs = _laws_in("на основании ст. 132 СК")
    assert ("132", "СК") in refs


def test_laws_in_recognizes_full_code_name_with_kodeksa() -> None:
    refs = _laws_in("согласно ст. 333 Гражданского кодекса Российской Федерации")
    assert ("333", "ГК") in refs


def test_parse_norm_ref_recognizes_genitive_code_name() -> None:
    ref = parse_norm_ref("ст. 807 Гражданского кодекса")
    assert ref.article == "807"
    assert ref.code == "ГК"
