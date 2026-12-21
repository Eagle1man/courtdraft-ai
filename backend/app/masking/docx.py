"""Безопасное обезличивание DOCX, включая split-runs и скрытые части."""

from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass
from typing import Any

from lxml import etree  # type: ignore[import-untyped]

from .models import MaskingError, MaskingPolicy, PIIFinding
from .text import TokenAllocator, mask_text

_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_W_T = f"{{{_W}}}t"
_W_DEL = f"{{{_W}}}delText"
_W_P = f"{{{_W}}}p"


@dataclass(frozen=True, slots=True)
class DocxMaskResult:
    data: bytes
    findings: tuple[PIIFinding, ...]
    residual: tuple[PIIFinding, ...]
    masked_text: str

    @property
    def safe(self) -> bool:
        return not self.residual


def _text_nodes(paragraph: Any) -> list[Any]:
    return [
        node
        for node in paragraph.iter()
        if node.tag in {_W_T, _W_DEL} and node.text is not None
    ]


def _mask_paragraph(
    paragraph: Any,
    *,
    part: str,
    index: int,
    policy: MaskingPolicy,
    known_names: tuple[str, ...],
    secret: str,
    allocator: TokenAllocator,
) -> tuple[PIIFinding, ...]:
    nodes = _text_nodes(paragraph)
    if not nodes:
        return ()
    full = "".join(node.text or "" for node in nodes)
    result = mask_text(
        full,
        policy=policy,
        known_names=known_names,
        secret=secret,
        base_location={"part": part, "paragraph": index},
        allocator=allocator,
    )
    if not result.detections:
        return ()

    spans: list[tuple[int, int]] = []
    cursor = 0
    for node in nodes:
        length = len(node.text or "")
        spans.append((cursor, cursor + length))
        cursor += length

    edits: dict[int, list[tuple[int, int, str]]] = {}
    for detection, finding in zip(result.detections, result.findings, strict=True):
        overlapping = [
            node_index
            for node_index, (start, end) in enumerate(spans)
            if detection.end > start and detection.start < end
        ]
        for position, node_index in enumerate(overlapping):
            start, end = spans[node_index]
            local_start = max(detection.start, start) - start
            local_end = min(detection.end, end) - start
            replacement = finding.token if position == 0 else ""
            edits.setdefault(node_index, []).append((local_start, local_end, replacement))

    for node_index, node_edits in edits.items():
        value = nodes[node_index].text or ""
        for start, end, replacement in sorted(node_edits, reverse=True):
            value = value[:start] + replacement + value[end:]
        nodes[node_index].text = value
    return result.findings


def _mask_xml_nodes(
    root: Any,
    *,
    part: str,
    policy: MaskingPolicy,
    known_names: tuple[str, ...],
    secret: str,
    allocator: TokenAllocator,
) -> tuple[PIIFinding, ...]:
    """Обработать текст и атрибуты, включая name/descr/title и customXml."""

    findings: list[PIIFinding] = []
    for index, node in enumerate(root.iter()):
        if node.text:
            result = mask_text(
                node.text,
                policy=policy,
                known_names=known_names,
                secret=secret,
                base_location={"part": part, "node": index},
                allocator=allocator,
            )
            node.text = result.text
            findings.extend(result.findings)
        for attribute, value in list(node.attrib.items()):
            result = mask_text(
                value,
                policy=policy,
                known_names=known_names,
                secret=secret,
                base_location={"part": part, "node": index, "attribute": str(attribute)},
                allocator=allocator,
            )
            node.attrib[attribute] = result.text
            findings.extend(result.findings)
    return tuple(findings)


def _xml_findings(xml: bytes, policy: MaskingPolicy, secret: str) -> tuple[PIIFinding, ...]:
    try:
        root = etree.fromstring(xml)
    except etree.XMLSyntaxError as exc:
        raise MaskingError("DOCX содержит повреждённый XML; проверка невозможна") from exc
    values = [
        node.text or ""
        for node in root.iter()
        if node.text
    ]
    values.extend(str(value) for node in root.iter() for value in node.attrib.values())
    return mask_text("\n".join(values), policy=policy, secret=secret).findings


def _masked_text(data: bytes) -> str:
    from docx import Document

    document = Document(io.BytesIO(data))
    chunks = [paragraph.text for paragraph in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            chunks.append(" ".join(cell.text for cell in row.cells))
    return "\n".join(chunks)


def mask_docx(
    data: bytes,
    *,
    policy: MaskingPolicy | None = None,
    known_names: tuple[str, ...] = (),
    secret: str = "change-me-in-production",  # noqa: S107
) -> DocxMaskResult:
    """Вернуть новый DOCX; исходные байты не изменяются."""

    active = policy or MaskingPolicy()
    allocator = TokenAllocator()
    source = io.BytesIO(data)
    target = io.BytesIO()
    findings: list[PIIFinding] = []
    try:
        with zipfile.ZipFile(source, "r") as zin, zipfile.ZipFile(
            target, "w", compression=zipfile.ZIP_DEFLATED
        ) as zout:
            for item in zin.infolist():
                raw = zin.read(item.filename)
                if item.filename.endswith((".xml", ".rels")):
                    try:
                        root = etree.fromstring(raw)
                    except etree.XMLSyntaxError as exc:
                        raise MaskingError(
                            f"DOCX содержит повреждённый XML: {item.filename}"
                        ) from exc
                    if item.filename.startswith("word/"):
                        for index, paragraph in enumerate(root.iter(_W_P)):
                            findings.extend(
                                _mask_paragraph(
                                    paragraph,
                                    part=item.filename,
                                    index=index,
                                    policy=active,
                                    known_names=known_names,
                                    secret=secret,
                                    allocator=allocator,
                                )
                            )
                    findings.extend(
                        _mask_xml_nodes(
                            root,
                            part=item.filename,
                            policy=active,
                            known_names=known_names,
                            secret=secret,
                            allocator=allocator,
                        )
                    )
                    raw = etree.tostring(root, xml_declaration=True, encoding="UTF-8")
                zout.writestr(item, raw)
    except zipfile.BadZipFile as exc:
        raise MaskingError("DOCX повреждён: не удалось прочитать ZIP-контейнер") from exc

    masked = target.getvalue()
    residual: list[PIIFinding] = []
    with zipfile.ZipFile(io.BytesIO(masked), "r") as check:
        for name in check.namelist():
            if name.endswith((".xml", ".rels")):
                residual.extend(_xml_findings(check.read(name), active, secret))
    if residual:
        raise MaskingError(
            "После обезличивания DOCX остались распознаваемые персональные данные; "
            "файл не будет сохранён."
        )
    return DocxMaskResult(
        data=masked,
        findings=tuple(findings),
        residual=(),
        masked_text=_masked_text(masked),
    )
