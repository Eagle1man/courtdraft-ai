from __future__ import annotations

from pathlib import Path

from scripts.serve_gold import list_case_documents


def _make_doc(case_dir: Path, name: str, content: str = "text") -> Path:
    path = case_dir / name
    path.write_text(content, encoding="utf-8")
    return path


def test_lists_txt_documents_sorted_by_name(tmp_path: Path) -> None:
    case_dir = tmp_path / "case-1"
    case_dir.mkdir()
    _make_doc(case_dir, "b-second.txt", "bbb")
    _make_doc(case_dir, "a-first.txt", "a")

    docs = list_case_documents("case-1", source_root=tmp_path)

    assert [doc["id"] for doc in docs] == ["a-first", "b-second"]
    assert docs[0]["size"] == 1
    assert docs[1]["size"] == 3


def test_missing_case_returns_empty_list(tmp_path: Path) -> None:
    assert list_case_documents("no-such-case", source_root=tmp_path) == []


def test_path_traversal_returns_empty_list(tmp_path: Path) -> None:
    # Даже если каталог существует выше source_root, наружу ничего не отдаём.
    outside = tmp_path / "secret.txt"
    outside.write_text("top secret", encoding="utf-8")

    assert list_case_documents("../../etc", source_root=tmp_path / "source") == []
    assert list_case_documents("..\\..\\windows", source_root=tmp_path / "source") == []


def test_dot_and_dotdot_are_rejected(tmp_path: Path) -> None:
    # `.` и `..` — единственные имена, где Path(...).name совпадает с входом,
    # поэтому их нужно отсекать отдельно: иначе отдаётся корень источников.
    sources = tmp_path / "source"
    sources.mkdir()
    (tmp_path / "root-doc.txt").write_text("outside", encoding="utf-8")

    assert list_case_documents(".", source_root=sources) == []
    assert list_case_documents("..", source_root=sources) == []


def test_non_txt_files_are_ignored(tmp_path: Path) -> None:
    case_dir = tmp_path / "case-2"
    case_dir.mkdir()
    _make_doc(case_dir, "keep.txt", "ok")
    _make_doc(case_dir, "notes.md", "skip")
    _make_doc(case_dir, "image.png", "skip")
    (case_dir / "subdir.txt").mkdir()  # каталог с именем *.txt не документ

    docs = list_case_documents("case-2", source_root=tmp_path)

    assert [doc["id"] for doc in docs] == ["keep"]
