"""Обезличивание PDF: текстовый слой, встроенные изображения и XMP."""

from __future__ import annotations

import io
import os
from dataclasses import dataclass, replace
from typing import Any

import pymupdf
from PIL import Image

from .models import MaskingError, MaskingPolicy, PIIFinding
from .text import TokenAllocator, mask_text


@dataclass(frozen=True, slots=True)
class PdfMaskResult:
    data: bytes
    findings: tuple[PIIFinding, ...]
    residual: tuple[PIIFinding, ...]
    masked_text: str

    @property
    def safe(self) -> bool:
        return not self.residual


def _rects_for_value(page: Any, value: str) -> list[Any]:
    rects = page.search_for(value)
    if rects:
        return list(rects)

    def normalize(item: str) -> str:
        return item.replace("\xad", "-").replace("\u00a0", " ")

    target = normalize(value).split()
    if not target:
        return []
    words = page.get_text("words")
    matches: list[Any] = []
    for start in range(0, len(words) - len(target) + 1):
        candidate = [normalize(str(word[4])) for word in words[start : start + len(target)]]
        if [word.casefold() for word in candidate] == [word.casefold() for word in target]:
            rect = pymupdf.Rect(words[start][:4])  # type: ignore[no-untyped-call]
            for word in words[start + 1 : start + len(target)]:
                rect |= pymupdf.Rect(word[:4])  # type: ignore[no-untyped-call]
            matches.append(rect)
    return matches


def _rect_payload(rect: Any) -> list[float]:
    return [round(rect.x0, 2), round(rect.y0, 2), round(rect.x1, 2), round(rect.y1, 2)]


def _bbox_finding(finding: PIIFinding, rect: Any, **extra: Any) -> PIIFinding:
    location = dict(finding.location)
    location["bbox"] = _rect_payload(rect)
    location.update(extra)
    return replace(finding, location=location, requires_review=True)


def _dedupe(findings: list[PIIFinding]) -> tuple[PIIFinding, ...]:
    seen: set[tuple[str, str, str]] = set()
    result: list[PIIFinding] = []
    for item in findings:
        key = (item.category, item.fingerprint, str(item.location.get("bbox", "")))
        if key in seen:
            continue
        seen.add(key)
        result.append(item)
    return tuple(result)


def _ocr_lines(image: Image.Image) -> list[tuple[str, tuple[int, int, int, int], float]]:
    """Строки OCR с координатами. Локально, без облака."""

    import pytesseract  # type: ignore[import-untyped]

    # Tesseract не всегда лежит в PATH: portable-установка задаёт явный путь.
    command = os.getenv("TESSERACT_CMD")
    if command:
        pytesseract.pytesseract.tesseract_cmd = command
    try:
        data = pytesseract.image_to_data(
            image,
            lang="rus+eng",
            config="--psm 6",
            output_type=pytesseract.Output.DICT,
        )
    except Exception as exc:  # noqa: BLE001 - Tesseract может отсутствовать
        raise MaskingError(
            "На странице есть изображение, а локальный OCR недоступен. "
            "Безопасно замаскировать сканы нельзя."
        ) from exc

    grouped: dict[
        tuple[int, int, int, int],
        list[tuple[str, tuple[int, int, int, int], float]],
    ] = {}
    for index, raw in enumerate(data.get("text", [])):
        word = str(raw or "").strip()
        if not word:
            continue
        try:
            confidence = float(data.get("conf", [])[index])
        except (TypeError, ValueError):
            confidence = 0.0
        if confidence < 0:
            continue
        key = (
            int(data.get("page_num", [])[index]),
            int(data.get("block_num", [])[index]),
            int(data.get("par_num", [])[index]),
            int(data.get("line_num", [])[index]),
        )
        left = int(data["left"][index])
        top = int(data["top"][index])
        right = left + int(data["width"][index])
        bottom = top + int(data["height"][index])
        grouped.setdefault(key, []).append((word, (left, top, right, bottom), confidence))

    lines: list[tuple[str, tuple[int, int, int, int], float]] = []
    for words in grouped.values():
        text = " ".join(word[0] for word in words)
        left = min(word[1][0] for word in words)
        top = min(word[1][1] for word in words)
        right = max(word[1][2] for word in words)
        bottom = max(word[1][3] for word in words)
        confidence = sum(word[2] for word in words) / max(1, len(words)) / 100.0
        lines.append((text, (left, top, right, bottom), confidence))
    return lines


def _mask_ocr_page(
    page: Any,
    *,
    policy: MaskingPolicy,
    known_names: tuple[str, ...],
    secret: str,
    allocator: TokenAllocator,
) -> tuple[str, tuple[PIIFinding, ...]]:
    pix = page.get_pixmap(dpi=200, alpha=False)
    image = Image.open(io.BytesIO(pix.tobytes("png")))
    scale_x = page.rect.width / max(1, image.width)
    scale_y = page.rect.height / max(1, image.height)
    lines = _ocr_lines(image)
    if not lines and page.get_images(full=True):
        raise MaskingError(
            f"Изображение на странице {page.number + 1} не распознано; "
            "скрыть персональные данные на нём нельзя."
        )
    masked_lines: list[str] = []
    findings: list[PIIFinding] = []
    for line_index, (line, bbox, ocr_confidence) in enumerate(lines):
        result = mask_text(
            line,
            policy=policy,
            known_names=known_names,
            secret=secret,
            base_location={"page": page.number + 1, "line": line_index},
            allocator=allocator,
        )
        masked_lines.append(result.text)
        if not result.detections:
            continue
        rect = pymupdf.Rect(  # type: ignore[no-untyped-call]
            bbox[0] * scale_x,
            bbox[1] * scale_y,
            bbox[2] * scale_x,
            bbox[3] * scale_y,
        )
        page.add_redact_annot(rect, fill=(0, 0, 0))
        for finding in result.findings:
            findings.append(
                _bbox_finding(finding, rect, ocr_confidence=round(ocr_confidence, 3))
            )
    return "\n".join(masked_lines), tuple(findings)


def mask_pdf(
    data: bytes,
    *,
    policy: MaskingPolicy | None = None,
    known_names: tuple[str, ...] = (),
    secret: str = "change-me-in-production",  # noqa: S107
) -> PdfMaskResult:
    """Вернуть новый PDF с физически удалённым текстом/изображением PII."""

    active = policy or MaskingPolicy()
    allocator = TokenAllocator()
    findings: list[PIIFinding] = []
    masked_pages: list[str] = []
    try:
        document = pymupdf.open(stream=data, filetype="pdf")  # type: ignore[no-untyped-call]
    except Exception as exc:  # noqa: BLE001 - PyMuPDF бросает разные классы
        raise MaskingError("PDF повреждён или не поддерживается") from exc

    target = io.BytesIO()
    try:
        for page_index in range(document.page_count):
            page = document.load_page(page_index)  # type: ignore[no-untyped-call]
            text = page.get_text("text").replace("\xad", "-").replace("\u00a0", " ")
            if len(text.strip()) >= 20:
                result = mask_text(
                    text,
                    policy=active,
                    known_names=known_names,
                    secret=secret,
                    base_location={"page": page.number + 1},
                    allocator=allocator,
                )
                masked_pages.append(result.text)
                for detection, finding in zip(result.detections, result.findings, strict=True):
                    rects = _rects_for_value(page, detection.value)
                    if not rects:
                        raise MaskingError(
                            "Не удалось определить координаты персональных данных "
                            f"на странице {page.number + 1}; файл не будет сохранён."
                        )
                    for rect in rects:
                        page.add_redact_annot(rect, fill=(0, 0, 0))
                        findings.append(_bbox_finding(finding, rect, source="text_layer"))
            else:
                masked_page_text, ocr_findings = _mask_ocr_page(
                    page,
                    policy=active,
                    known_names=known_names,
                    secret=secret,
                    allocator=allocator,
                )
                masked_pages.append(masked_page_text)
                findings.extend(ocr_findings)

            # Гибридный PDF: текстовый слой есть, но на странице также лежит
            # изображение с подписью/печатью/скан-вставкой.
            if page.get_images(full=True):
                _, ocr_findings = _mask_ocr_page(
                    page,
                    policy=active,
                    known_names=known_names,
                    secret=secret,
                    allocator=allocator,
                )
                findings.extend(ocr_findings)
            page.apply_redactions(images=2, graphics=2, text=0)
        document.set_metadata({})
        if hasattr(document, "del_xml_metadata"):
            document.del_xml_metadata()  # type: ignore[no-untyped-call]
        document.save(target, garbage=4, clean=True, deflate=True)  # type: ignore[no-untyped-call]
    finally:
        document.close()  # type: ignore[no-untyped-call]

    masked_bytes = target.getvalue()
    residual: list[PIIFinding] = []
    check = pymupdf.open(stream=masked_bytes, filetype="pdf")  # type: ignore[no-untyped-call]
    try:
        for page_index in range(check.page_count):
            page = check.load_page(page_index)  # type: ignore[no-untyped-call]
            result = mask_text(page.get_text("text"), policy=active, secret=secret)
            residual.extend(result.findings)
        if hasattr(check, "get_xml_metadata"):
            xml_metadata = check.get_xml_metadata() or ""  # type: ignore[no-untyped-call]
            result = mask_text(xml_metadata, policy=active, secret=secret)
            residual.extend(result.findings)
        info = check.metadata or {}
        for value in info.values():
            if isinstance(value, str) and value:
                residual.extend(mask_text(value, policy=active, secret=secret).findings)
    finally:
        check.close()  # type: ignore[no-untyped-call]
    if residual:
        raise MaskingError(
            "После обезличивания PDF остались распознаваемые персональные данные; "
            "файл не будет сохранён."
        )
    return PdfMaskResult(
        data=masked_bytes,
        findings=_dedupe(findings),
        residual=(),
        masked_text="\n\f\n".join(masked_pages),
    )
