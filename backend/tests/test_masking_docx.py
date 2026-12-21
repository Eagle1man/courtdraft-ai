from __future__ import annotations

import io
import zipfile

from docx import Document

from app.masking.documents import mask_document_bytes


def test_docx_masks_split_runs_headers_and_metadata() -> None:
    document = Document()
    paragraph = document.add_paragraph()
    paragraph.add_run("Истец: ")
    paragraph.add_run("Смирнова ")
    paragraph.add_run("Ольга Викторовна")
    document.add_paragraph("Телефон +7 (999) 123-45-67")
    document.sections[0].header.paragraphs[0].text = "Смирнова Ольга Викторовна"
    document.core_properties.author = "Смирнова Ольга Викторовна"
    source = io.BytesIO()
    document.save(source)

    result = mask_document_bytes(
        "case.docx", source.getvalue(), secret="test-secret"
    )

    assert result.safe
    assert "<ФИО1>" in result.masked_text
    assert "<ТЕЛЕФОН1>" in result.masked_text
    with zipfile.ZipFile(io.BytesIO(result.data)) as archive:
        xml = b"\n".join(
            archive.read(name)
            for name in archive.namelist()
            if name.endswith((".xml", ".rels"))
        )
    assert "Смирнова".encode() not in xml
    assert "Викторовна".encode() not in xml
    assert b"123-45-67" not in xml


def test_docx_masks_image_attributes() -> None:
    document = Document()
    document.add_paragraph("Обычный текст")
    paragraph = document.add_paragraph()
    run = paragraph.add_run()
    drawing = run._r.makeelement(
        "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}docPr",
        {
            "id": "1",
            "name": "Смирнова Ольга Викторовна",
            "descr": "Смирнова Ольга Викторовна",
        },
    )
    run._r.append(drawing)
    source = io.BytesIO()
    document.save(source)

    result = mask_document_bytes("case.docx", source.getvalue(), secret="test-secret")
    with zipfile.ZipFile(io.BytesIO(result.data)) as archive:
        xml = b"\n".join(
            archive.read(name)
            for name in archive.namelist()
            if name.endswith((".xml", ".rels"))
        )
    assert "Смирнова".encode() not in xml
    assert any(item.location.get("attribute") for item in result.findings)
