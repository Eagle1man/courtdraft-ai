"""Реальный локальный OCR-тест маскирования скана.

Запускается только при настроенном TESSERACT_CMD и TESSDATA_PREFIX с русской
моделью. Без готового OCR тест пропускается: невозможно проверить реальное
распознавание, не имея самого распознавателя.
"""

from __future__ import annotations

import io
import os
import shutil

import pytest

pytest.importorskip("pytesseract")
pytest.importorskip("pymupdf")
from PIL import Image, ImageDraw, ImageFont  # noqa: E402

from app.masking.detector import detect  # noqa: E402
from app.masking.documents import mask_document_bytes  # noqa: E402
from app.masking.models import MaskingError  # noqa: E402

COMMAND = os.getenv("TESSERACT_CMD", "")
TESSDATA = os.getenv("TESSDATA_PREFIX", "")
RAW_PII = [
    "Воронцова Мария Андреевна",
    "Соколов Артём Викторович",
    "999 123-45-67",
    "Ленина",
    "10900000001234",
    "01.02.1990",
    "4510 123456",
]

pytestmark = pytest.mark.skipif(
    not COMMAND or not TESSDATA or not os.path.isfile(COMMAND),
    reason="TESSERACT_CMD/TESSDATA_PREFIX не настроены",
)


def _make_scan() -> bytes:
    import pymupdf

    image = Image.new("RGB", (1240, 760), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype(r"C:\Windows\Fonts\arial.ttf", 28)
    lines = [
        "Истец: Воронцова Мария Андреевна",
        "Ответчик: Соколов Артём Викторович",
        "Телефон: +7 999 123-45-67",
        "Адрес: г. Москва, ул. Ленина, д. 5, кв. 10",
        "РПО: 10900000001234",
        "Дата рождения: 01.02.1990",
        "Паспорт: 4510 123456",
    ]
    for index, line in enumerate(lines):
        draw.text((40, 30 + index * 75), line, fill="black", font=font)
    png = io.BytesIO()
    image.save(png, format="PNG")
    document = pymupdf.open()
    page = document.new_page(width=1240, height=760)
    page.insert_image(page.rect, stream=png.getvalue())
    data = document.tobytes()
    document.close()
    return data


def _ocr(data: bytes) -> str:
    import pymupdf
    import pytesseract

    pytesseract.pytesseract.tesseract_cmd = COMMAND
    document = pymupdf.open(stream=data, filetype="pdf")
    chunks = []
    for index in range(document.page_count):
        pix = document.load_page(index).get_pixmap(dpi=200, alpha=False)
        chunks.append(
            pytesseract.image_to_string(
                Image.open(io.BytesIO(pix.tobytes("png"))), lang="rus+eng"
            )
        )
    document.close()
    return "\n".join(chunks)


def test_real_scan_masking_and_residual_ocr() -> None:
    import pytesseract

    pytesseract.pytesseract.tesseract_cmd = COMMAND
    source = _make_scan()
    before = _ocr(source)
    assert {item.category for item in detect(before)} >= {
        "person",
        "phone",
        "address",
        "rpo",
        "birth_date",
        "passport",
    }
    result = mask_document_bytes("scan.pdf", source, secret="test-secret")
    assert result.safe
    after = _ocr(result.data)
    assert not [item for item in RAW_PII if item in after]
    assert not detect(after)


def test_scan_without_ocr_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    import app.masking.pdf as pdf_module

    def broken_ocr(image: object) -> list[tuple[str, tuple[int, int, int, int], float]]:
        raise MaskingError("OCR недоступен")

    monkeypatch.setattr(pdf_module, "_ocr_lines", broken_ocr)
    with pytest.raises(MaskingError):
        mask_document_bytes("scan.pdf", _make_scan(), secret="test-secret")


def test_tesseract_command_is_configured() -> None:
    assert shutil.which(COMMAND) or os.path.isfile(COMMAND)
