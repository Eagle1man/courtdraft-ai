"""Проверки списка дел для страницы Gold-разметки.

Список — единственное место, где юрист видит, из чего выбирать. Ошибка
здесь тихая: дело просто не появляется в выпадающем списке.
"""

from __future__ import annotations

import json
from pathlib import Path

from scripts.serve_gold import list_cases


def write_case(
    root: Path,
    case_id: str,
    quotes: list[str],
    pairs: int = 0,
    gold: int = 0,
) -> Path:
    case = root / case_id
    case.mkdir(parents=True)
    (case / "input-facts.json").write_text(
        json.dumps(
            {"task": "facts", "items": [{"item_id": f"f-{i}", "quote": q} for i, q in enumerate(quotes)]},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (case / "input-linking.json").write_text(
        json.dumps({"task": "linking", "pairs": [{"pair_id": f"p-{i}"} for i in range(pairs)]}),
        encoding="utf-8",
    )
    if gold:
        lines = [json.dumps({"item_id": f"g-{i}"}, ensure_ascii=False) for i in range(gold)]
        (case / "gold.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return case


def test_case_number_and_subject_are_read_from_quotes(tmp_path: Path) -> None:
    write_case(
        tmp_path,
        "case-2-456-2025",
        [
            "В производстве мирового судьи гражданское дело № 2-456/2025 по иску о взыскании суммы займа.",
        ],
        pairs=3,
        gold=7,
    )
    cases = list_cases(
        root=tmp_path, source_root=tmp_path / "source", show_done=True
    )
    assert [case["id"] for case in cases] == ["case-2-456-2025"]
    case = cases[0]
    assert case["number"] == "2-456/2025"
    assert case["subject"] == "суммы займа"
    assert case["facts"] == 1
    assert case["pairs"] == 3
    assert case["gold"] == 7


def test_cases_with_gold_are_hidden_by_default(tmp_path: Path) -> None:
    """Размеченное дело не показываем: иначе юрист пройдёт его второй раз."""
    write_case(tmp_path, "case-done", ["Сумма 150 000 руб."], gold=1)
    write_case(tmp_path, "case-new", ["Сумма 150 000 руб."])

    visible = list_cases(root=tmp_path, source_root=tmp_path / "source")
    assert [case["id"] for case in visible] == ["case-new"]

    everything = list_cases(
        root=tmp_path, source_root=tmp_path / "source", show_done=True
    )
    assert {case["id"] for case in everything} == {"case-done", "case-new"}


def test_case_without_input_is_not_listed(tmp_path: Path) -> None:
    (tmp_path / "exports").mkdir()
    write_case(tmp_path, "case-1", ["Оплачено 150 000 руб."])
    cases = list_cases(root=tmp_path, source_root=tmp_path / "source")
    assert [case["id"] for case in cases] == ["case-1"]


def test_case_without_source_documents_is_marked(tmp_path: Path) -> None:
    """Старый вход без документов: размечать нечего, но и молчать нельзя."""
    write_case(tmp_path, "case-orphan", ["Суд установил состав правонарушения."])
    write_case(tmp_path, "case-ready", ["Суд установил состав правонарушения."])
    sources = tmp_path / "source"
    (sources / "case-ready").mkdir(parents=True)

    cases = {case["id"]: case for case in list_cases(root=tmp_path, source_root=sources)}
    assert cases["case-orphan"]["has_source"] is False
    assert cases["case-ready"]["has_source"] is True


def test_broken_case_files_do_not_break_the_list(tmp_path: Path) -> None:
    broken = tmp_path / "case-broken"
    broken.mkdir()
    (broken / "input-facts.json").write_text("{не json", encoding="utf-8")
    write_case(tmp_path, "case-ok", ["Оплачено 150 000 руб."])

    cases = list_cases(root=tmp_path, source_root=tmp_path / "source")
    assert [case["id"] for case in cases] == ["case-ok"]
