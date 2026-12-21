from __future__ import annotations

import io

import pymupdf

from app.masking.documents import mask_document_bytes


def _pdf_with_text() -> bytes:
    document = pymupdf.open()
    page = document.new_page()
    font = r"C:\Windows\Fonts\arial.ttf"
    page.insert_text(
        (72, 72), "Истец Смирнова Ольга Викторовна", fontname="arial", fontfile=font
    )
    page.insert_text(
        (72, 100), "Телефон +7 (999) 123-45-67", fontname="arial", fontfile=font
    )
    output = io.BytesIO()
    document.save(output)
    document.close()
    return output.getvalue()


def test_pdf_redacts_text_layer_and_metadata() -> None:
    source = _pdf_with_text()
    result = mask_document_bytes("case.pdf", source, secret="test-secret")

    assert result.safe
    assert "<ФИО1>" in result.masked_text
    assert "<ТЕЛЕФОН1>" in result.masked_text
    document = pymupdf.open(stream=result.data, filetype="pdf")
    try:
        text = "\n".join(page.get_text("text") for page in document)
        assert "Смирнова" not in text
        assert "123-45-67" not in text
        assert not any(
            document.metadata.get(key)
            for key in (
                "author",
                "title",
                "subject",
                "keywords",
                "creator",
                "producer",
                "creationDate",
                "modDate",
            )
        )
    finally:
        document.close()


def test_image_only_pdf_requires_ocr_and_uses_bbox(monkeypatch) -> None:
    source = _pdf_with_text()
    # Убираем текстовый слой, оставляя только изображение страницы.
    original = pymupdf.open(stream=source, filetype="pdf")
    page = original[0]
    pix = page.get_pixmap(dpi=150, alpha=False)
    image_doc = pymupdf.open()
    image_page = image_doc.new_page(width=page.rect.width, height=page.rect.height)
    image_page.insert_image(image_page.rect, stream=pix.tobytes("png"))
    output = io.BytesIO()
    image_doc.save(output)
    image_doc.close()
    original.close()

    calls: list[str] = []

    def fake_ocr(image):
        calls.append("ocr")
        return [
            (
                "Истец Смирнова Ольга Викторовна",
                (10, 10, max(10, image.width - 10), 40),
                0.95,
            )
        ]

    monkeypatch.setattr("app.masking.pdf._ocr_lines", fake_ocr)
    result = mask_document_bytes("scan.pdf", output.getvalue(), secret="test-secret")

    assert calls and all(item == "ocr" for item in calls)
    assert result.safe
    assert any(finding.category == "person" for finding in result.findings)
    assert all("bbox" in finding.location for finding in result.findings)
