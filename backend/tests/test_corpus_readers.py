"""Чтение выгрузки: форматы, происхождение, отказы."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.corpus.errors import UnsupportedFormatError
from app.corpus.readers import (
    canonical_fields,
    clean_text,
    iter_source_files,
    normalize_key,
    read_source,
)
from tests.corpus_fixtures import norm_record, practice_record


class TestCanonicalFields:
    def test_russian_header_aliases(self) -> None:
        fields = canonical_fields(
            {"Кодекс": "УК", "Статья": "105", "Текст": "Убийство наказывается."}
        )
        assert fields["code"] == "УК"
        assert fields["article"] == "105"
        assert fields["text"] == "Убийство наказывается."

    def test_unknown_field_preserved(self) -> None:
        fields = canonical_fields({"text": " Норма ", "Ведомство": "МВД"})
        assert fields["ведомство"] == "МВД"

    def test_normalize_key(self) -> None:
        assert normalize_key(" ДАТА  ВСТУПЛЕНИЯ ") == "дата_вступления"
        assert normalize_key("effective-from") == "effective_from"

    def test_conflicting_aliases_rejected(self) -> None:
        with pytest.raises(UnsupportedFormatError, match="заданы дважды"):
            canonical_fields({"text": "один", "content": "два"})


class TestStructuredFormats:
    def test_json_documents(self, tmp_path: Path) -> None:
        path = tmp_path / "laws.json"
        path.write_text(
            json.dumps(
                {
                    "documents": [
                        norm_record(article="105"),
                        norm_record(article="106", title="Убийство матерью"),
                    ]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        result = read_source(path)
        assert [record.get("article") for record in result.records] == ["105", "106"]
        assert [record.provenance.locator for record in result.records] == [
            "record:1",
            "record:2",
        ]
        assert result.format == "json"
        assert len(result.sha256) == 64

    def test_jsonl_line_locators(self, tmp_path: Path) -> None:
        path = tmp_path / "laws.jsonl"
        path.write_text(
            "\n".join(
                json.dumps(norm_record(article=article), ensure_ascii=False)
                for article in ("105", "106")
            ),
            encoding="utf-8",
        )
        result = read_source(path)
        assert [record.provenance.locator for record in result.records] == [
            "line:1",
            "line:2",
        ]

    def test_csv_semicolon_with_russian_headers(self, tmp_path: Path) -> None:
        path = tmp_path / "practice.csv"
        single_line = practice_record()["text"].replace("\n", " ")
        path.write_text(
            "Тип;Суд;Номер дела;Текст\n"
            f"practice;Районный суд;1-245/2026;{single_line}\n",
            encoding="utf-8-sig",
        )
        result = read_source(path)
        assert result.encoding == "utf-8"
        assert result.records[0].get("case_number") == "1-245/2026"
        assert result.records[0].get("court") == "Районный суд"
        assert result.records[0].provenance.locator == "row:2"

    def test_csv_comma_delimiter(self, tmp_path: Path) -> None:
        path = tmp_path / "laws.csv"
        path.write_text(
            "code,article,title,text,effective_from\n"
            f"УК,105,Убийство,\"{norm_record()['text']}\",1997-01-01\n",
            encoding="utf-8",
        )
        result = read_source(path)
        assert result.records[0].get("effective_from") == "1997-01-01"

    def test_xml_containers(self, tmp_path: Path) -> None:
        path = tmp_path / "export.xml"
        path.write_text(
            "<documents>"
            "<document><code>УК</code><article>105</article>"
            "<title>Убийство</title><text>Убийство наказывается.</text></document>"
            "</documents>",
            encoding="utf-8",
        )
        result = read_source(path)
        assert len(result.records) == 1
        assert result.records[0].get("article") == "105"
        assert result.records[0].provenance.locator == "xml:1"

    def test_xml_entity_rejected(self, tmp_path: Path) -> None:
        path = tmp_path / "bomb.xml"
        path.write_text(
            '<!DOCTYPE doc [<!ENTITY a "x">]><document><text>&a;</text></document>',
            encoding="utf-8",
        )
        with pytest.raises(UnsupportedFormatError, match="DOCTYPE/ENTITY"):
            read_source(path)

    def test_xml_invalid(self, tmp_path: Path) -> None:
        path = tmp_path / "bad.xml"
        path.write_text("<documents><document>", encoding="utf-8")
        with pytest.raises(UnsupportedFormatError, match="некорректный XML"):
            read_source(path)


class TestPlainFormats:
    def test_txt_relative_name(self, tmp_path: Path) -> None:
        source_dir = tmp_path / "export"
        source_dir.mkdir()
        path = source_dir / "uk.txt"
        path.write_text("Статья 105. Убийство\n" + norm_record()["text"], encoding="utf-8")
        result = read_source(path, root=source_dir)
        assert result.records[0].provenance.source_name == "uk.txt"
        assert result.records[0].provenance.locator == "text"

    def test_cp1251_decoded(self, tmp_path: Path) -> None:
        path = tmp_path / "uk.txt"
        path.write_bytes("Статья 105. Убийство".encode("cp1251"))
        result = read_source(path)
        assert result.encoding == "cp1251"
        assert "Убийство" in result.records[0].text

    def test_clean_text_keeps_headings(self) -> None:
        text = clean_text("Статья 1.  Название\r\n\r\n\r\nТекст с пробелом")
        assert text == "Статья 1. Название\n\nТекст с пробелом"

    def test_docx(self, tmp_path: Path) -> None:
        from docx import Document

        path = tmp_path / "decision.docx"
        document = Document()
        document.add_paragraph("Именем Российской Федерации")
        document.add_paragraph("Рассмотрено дело.")
        document.save(path)
        result = read_source(path)
        assert len(result.records) == 1
        assert result.records[0].provenance.locator == "docx"
        assert "Рассмотрено дело." in result.records[0].text

    def test_odt(self, tmp_path: Path) -> None:
        import zipfile

        path = tmp_path / "decision.odt"
        content = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<office:document-content '
            'xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
            'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">'
            '<office:body><office:text>'
            '<text:p>Именем Российской Федерации</text:p>'
            '<text:p>ПОСТАНОВЛЕНИЕ</text:p>'
            '</office:text></office:body></office:document-content>'
        )
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("content.xml", content)
        result = read_source(path)
        assert result.format == "odt"
        assert result.records[0].provenance.locator == "odt"
        assert "Именем Российской Федерации" in result.records[0].text

    def test_pdf_text_layer(self, tmp_path: Path) -> None:
        import pymupdf

        path = tmp_path / "law.pdf"
        document = pymupdf.open()
        page = document.new_page()
        page.insert_text((72, 72), "Article 105 Criminal Code")
        document.save(path)
        document.close()
        result = read_source(path)
        assert "Article 105" in result.records[0].text
        assert result.records[0].provenance.locator.startswith("pages:")

    def test_pdf_without_text_layer_rejected(self, tmp_path: Path) -> None:
        import pymupdf

        path = tmp_path / "scan.pdf"
        document = pymupdf.open()
        document.new_page()
        document.save(path)
        document.close()
        with pytest.raises(UnsupportedFormatError, match="текстового слоя"):
            read_source(path)


class TestFailures:
    def test_unknown_format(self, tmp_path: Path) -> None:
        path = tmp_path / "export.xlsx"
        path.write_bytes(b"data")
        with pytest.raises(UnsupportedFormatError, match="не поддерживается"):
            read_source(path)

    def test_record_without_text(self, tmp_path: Path) -> None:
        path = tmp_path / "laws.json"
        path.write_text(json.dumps([{"article": "105", "title": "Убийство"}]), encoding="utf-8")
        with pytest.raises(UnsupportedFormatError, match="без текста"):
            read_source(path)

    def test_empty_jsonl(self, tmp_path: Path) -> None:
        path = tmp_path / "laws.jsonl"
        path.write_text("\n\n", encoding="utf-8")
        with pytest.raises(UnsupportedFormatError, match="нет ни одной записи"):
            read_source(path)

    def test_iter_source_files(self, tmp_path: Path) -> None:
        source_dir = tmp_path / "export"
        source_dir.mkdir()
        (source_dir / "b.jsonl").write_text("{}", encoding="utf-8")
        (source_dir / "a.jsonl").write_text("{}", encoding="utf-8")
        (source_dir / ".hidden.json").write_text("{}", encoding="utf-8")
        (source_dir / "~$temp.docx").write_bytes(b"")
        (source_dir / "readme.md").write_text("text", encoding="utf-8")
        found = iter_source_files([source_dir])
        assert [path.name for path in found] == ["a.jsonl", "b.jsonl"]

    def test_iter_source_files_exclude(self, tmp_path: Path) -> None:
        source_dir = tmp_path / "export"
        source_dir.mkdir()
        (source_dir / "a.jsonl").write_text("{}", encoding="utf-8")
        (source_dir / "corpus_license.json").write_text("{}", encoding="utf-8")
        found = iter_source_files(
            [source_dir],
            exclude=frozenset({(source_dir / "corpus_license.json").resolve()}),
        )
        assert [path.name for path in found] == ["a.jsonl"]

    def test_missing_path(self, tmp_path: Path) -> None:
        with pytest.raises(UnsupportedFormatError, match="путь не найден"):
            iter_source_files([tmp_path / "nope"])
