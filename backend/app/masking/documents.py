"""Единый вход для файлов и сгенерированных текстов."""

from __future__ import annotations

import io
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .docx import mask_docx
from .models import MaskingError, MaskingPolicy, PIIFinding
from .pdf import mask_pdf
from .text import mask_text


@dataclass(frozen=True, slots=True)
class DocumentMaskResult:
    data: bytes
    filename: str
    mime_type: str
    masked_text: str
    findings: tuple[PIIFinding, ...]
    residual: tuple[PIIFinding, ...] = ()

    @property
    def safe(self) -> bool:
        return not self.residual


def _masked_filename(name: str) -> str:
    """Имя файла не должно само становиться утечкой PII."""

    suffix = Path(name).suffix.lower() or ".txt"
    return f"masked_document{suffix}"


def _decode_plain(data: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1251"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _mask_html(
    text: str,
    policy: MaskingPolicy,
    names: tuple[str, ...],
    secret: str,
) -> tuple[str, tuple[PIIFinding, ...]]:
    from bs4 import BeautifulSoup
    from bs4.element import NavigableString

    soup = BeautifulSoup(text, "html.parser")
    findings: list[PIIFinding] = []
    strings = soup.find_all(string=lambda item: isinstance(item, NavigableString))
    for index, node in enumerate(strings):
        result = mask_text(
            str(node),
            policy=policy,
            known_names=names,
            secret=secret,
            base_location={"node": index},
        )
        node.replace_with(NavigableString(result.text))
        findings.extend(result.findings)
    for index, tag in enumerate(soup.find_all(True)):
        for attribute, value in list(tag.attrs.items()):
            result = mask_text(
                str(value),
                policy=policy,
                known_names=names,
                secret=secret,
                base_location={"node": index, "attribute": attribute},
            )
            tag.attrs[attribute] = result.text
            findings.extend(result.findings)
    return str(soup), tuple(findings)


def _mask_json(
    value: Any,
    policy: MaskingPolicy,
    names: tuple[str, ...],
    secret: str,
    path: str = "$",
) -> tuple[Any, tuple[PIIFinding, ...]]:
    if isinstance(value, str):
        result = mask_text(
            value,
            policy=policy,
            known_names=names,
            secret=secret,
            base_location={"json_path": path},
        )
        return result.text, result.findings
    if isinstance(value, list):
        findings: list[PIIFinding] = []
        output: list[Any] = []
        for index, item in enumerate(value):
            masked, item_findings = _mask_json(item, policy, names, secret, f"{path}[{index}]")
            output.append(masked)
            findings.extend(item_findings)
        return output, tuple(findings)
    if isinstance(value, dict):
        dict_findings: list[PIIFinding] = []
        output_dict: dict[str, Any] = {}
        for index, (key, item) in enumerate(value.items()):
            key_result = mask_text(
                str(key),
                policy=policy,
                known_names=names,
                secret=secret,
                base_location={"json_path": path, "key_index": index},
            )
            masked_key = key_result.text
            key_findings = key_result.findings
            masked, item_findings = _mask_json(
                item, policy, names, secret, f"{path}.key[{index}]"
            )
            output_key = masked_key or f"key_{index}"
            while output_key in output_dict:
                output_key = f"{output_key}_{index}"
            output_dict[output_key] = masked
            dict_findings.extend(key_findings)
            dict_findings.extend(item_findings)
        return output_dict, tuple(dict_findings)
    return value, ()


def mask_document_bytes(
    filename: str,
    data: bytes,
    *,
    policy: MaskingPolicy | None = None,
    known_names: tuple[str, ...] = (),
    secret: str = "change-me-in-production",  # noqa: S107
) -> DocumentMaskResult:
    """Обезличить документ локально и вернуть новые байты."""

    active = policy or MaskingPolicy()
    suffix = Path(filename).suffix.lower()
    if suffix == ".docx":
        docx_result = mask_docx(data, policy=active, known_names=known_names, secret=secret)
        return DocumentMaskResult(
            data=docx_result.data,
            filename=_masked_filename(filename),
            mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            masked_text=docx_result.masked_text,
            findings=docx_result.findings,
        )
    if suffix == ".pdf":
        pdf_result = mask_pdf(data, policy=active, known_names=known_names, secret=secret)
        return DocumentMaskResult(
            data=pdf_result.data,
            filename=_masked_filename(filename),
            mime_type="application/pdf",
            masked_text=pdf_result.masked_text,
            findings=pdf_result.findings,
        )

    text = _decode_plain(data)
    if suffix in {".html", ".htm"}:
        masked, findings = _mask_html(text, active, known_names, secret)
        mime = "text/html; charset=utf-8"
    elif suffix == ".json":
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as exc:
            raise MaskingError("JSON повреждён: обезличивание невозможно") from exc
        parsed, findings = _mask_json(parsed, active, known_names, secret)
        masked = json.dumps(parsed, ensure_ascii=False, indent=2)
        mime = "application/json; charset=utf-8"
    else:
        text_result = mask_text(text, policy=active, known_names=known_names, secret=secret)
        masked = text_result.text
        findings = text_result.findings
        mime = "text/plain; charset=utf-8"
    return DocumentMaskResult(
        data=masked.encode("utf-8"),
        filename=_masked_filename(filename),
        mime_type=mime,
        masked_text=masked,
        findings=findings,
    )


def text_to_docx(
    title: str,
    text: str,
    *,
    case_number: str = "",
    court: str = "",
    disclaimer: str = "Проект документа. Требует проверки человеком.",
) -> bytes:
    """Сформировать простой DOCX из уже обезличенного текста."""

    from docx import Document

    document = Document()
    if court:
        document.add_paragraph(court)
    document.add_heading(title, level=1)
    if case_number:
        line = case_number if case_number.lower().startswith("дело") else f"Дело № {case_number}"
        document.add_paragraph(line)
    for paragraph in text.splitlines():
        document.add_paragraph(paragraph)
    document.add_paragraph(disclaimer)
    output = io.BytesIO()
    document.save(output)
    return output.getvalue()
