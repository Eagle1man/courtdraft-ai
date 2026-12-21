"""Convert a Garant-exported GK RF RTF into JSONL for import_laws.py.

Usage:
  python backend/scripts/convert_gk_rtf_to_jsonl.py \
      --input "<rtf>" --output "<jsonl>" --report "<json>"

No external dependencies. Output is UTF-8 JSONL (one object per line).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

CODE = "ГК"
EFFECTIVE_FROM = "2026-03-01"
EFFECTIVE_TO = None
EDITION = (
    "Локальная выгрузка из файла пользователя (ГАРАНТ), "
    "требует проверки редакции специалистом"
)

# Контрол-группы RTF, содержимое которых в текст не попадает.
_SKIP_GROUPS_RE = re.compile(
    r"\\(fonttbl|colortbl|stylesheet|info|pict|header|footer|footnote|xe|tc|txe|rxe)\b"
)
# HTML-теги в тексте нормы — признак битой выгрузки.
_HTML_TAG_RE = re.compile(
    r"<\s*/?\s*(?:p|div|br|script|html|body|table|a|li|ul|ol|h[1-6])\b",
    re.IGNORECASE,
)
SOURCE_URL = "https://pravo.gov.ru/"


@dataclass
class Article:
    article: str
    title: str
    text: str
    raw_start: int
    raw_end: int


def _decode_rtf_bytes(data: bytes) -> str:
    # RTF declares ansicpg1251; the payload uses \'hh escapes in cp1251.
    return data.decode("cp1251", errors="replace")


def strip_rtf(raw: str) -> str:
    """Convert RTF to plain text (best-effort, no external deps).

    Keeps visible text (including hyperlink field results) and paragraph breaks.
    Drops RTF control groups like fonttbl/colortbl/stylesheet/info/pict and all
    * destinations (fldinst, bkmkstart/bkmkend, generator, etc.).
    """
    out: list[str] = []
    i = 0
    n = len(raw)
    # Stack of booleans: True => skip this group's output.
    skip_stack: list[bool] = []
    uc_skip = 1  # number of chars to skip after \uN
    pending_uc_skip = 0

    def flush_newline() -> None:
        if out and out[-1] != "\n":
            out.append("\n")

    while i < n:
        ch = raw[i]
        if pending_uc_skip > 0 and ch not in ("\\", "{", "}"):
            # Skip replacement char(s) after \uN (RTF uses ASCII replacement chars).
            pending_uc_skip -= 1
            i += 1
            continue
        if ch == "{":
            # When already inside a skipped group, keep skipping nested groups.
            if skip_stack and skip_stack[-1]:
                skip_stack.append(True)
                i += 1
                continue
            # Look ahead to detect destination groups to skip.
            skip = False
            j = i + 1
            # Skip whitespace/newlines after brace
            while j < n and raw[j] in "\r\n":
                j += 1
            if raw.startswith(r"{\*", i):
                skip = True
            else:
                # Check for specific control-word groups to skip entirely.
                m = _SKIP_GROUPS_RE.match(raw[j:])
                if m:
                    skip = True
            skip_stack.append(skip)
            i += 1
            continue
        if ch == "}":
            if skip_stack:
                skip_stack.pop()
            pending_uc_skip = 0
            i += 1
            continue
        if skip_stack and skip_stack[-1]:
            # Inside skipped group, but still need to parse braces/nesting.
            # Advance past backslash escapes so we don't misread braces.
            if ch == "\\":
                # consume control word or symbol
                if i + 1 < n:
                    nxt = raw[i + 1]
                    if nxt in ("\\", "{", "}"):
                        i += 2
                        continue
                    if nxt == "'":
                        i += 4  # \'hh
                        continue
                    m = re.match(r"[a-zA-Z]+-?\d* ?", raw[i + 1 :])
                    if m:
                        i += 1 + len(m.group(0))
                        continue
                i += 1
                continue
            i += 1
            continue

        if ch == "\\":
            if i + 1 >= n:
                i += 1
                continue
            nxt = raw[i + 1]
            if nxt == "\\" or nxt == "{" or nxt == "}":
                out.append(nxt)
                i += 2
                continue
            if nxt == "~":
                out.append("\u00a0")
                i += 2
                continue
            if nxt == "-":
                # optional hyphen
                i += 2
                continue
            if nxt == "_":
                # non-breaking hyphen
                out.append("-")
                i += 2
                continue
            if nxt == "'":
                # hex char in cp1251
                hex_part = raw[i + 2 : i + 4]
                if len(hex_part) == 2 and re.fullmatch(r"[0-9a-fA-F]{2}", hex_part):
                    b = bytes.fromhex(hex_part)
                    out.append(b.decode("cp1251", errors="replace"))
                    i += 4
                    continue
                i += 2
                continue
            # Control word
            m = re.match(r"([a-zA-Z]+)(-?\d+)?([ ])?", raw[i + 1 :])
            if m:
                word = m.group(1).lower()
                num_str = m.group(2)
                # m.group(3) — наличие пробела после контрол-слова; не нужно.
                consumed = 1 + len(m.group(0))
                if word == "par" or word == "line":
                    flush_newline()
                elif word == "tab":
                    out.append("\t")
                elif word == "u":
                    # Unicode char
                    if num_str is not None:
                        codepoint = int(num_str)
                        if codepoint < 0:
                            codepoint += 65536
                        # Skip surrogate range / invalid
                        if 0 <= codepoint <= 0x10FFFF and not (0xD800 <= codepoint <= 0xDFFF):
                            out.append(chr(codepoint))
                        pending_uc_skip = uc_skip
                    # Нет пробела в regex, но дальше может идти "?":
                elif word == "uc" and num_str is not None:
                    uc_skip = max(0, int(num_str))
                # Other control words: ignore (formatting)
                i += consumed
                continue
            # Unknown single-char control symbol
            i += 2
            continue

        if ch == "\r" or ch == "\n":
            i += 1
            continue
        if ch == "\t":
            out.append("\t")
            i += 1
            continue
        # Normal char
        out.append(ch)
        i += 1

    text = "".join(out)
    # Normalize line breaks and spaces
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\u00a0", " ")
    # Collapse spaces within lines, preserve paragraph breaks
    lines: list[str] = []
    for line in text.split("\n"):
        # collapse whitespace
        cleaned = re.sub(r"[ \t]+", " ", line).strip()
        # Remove stray RTF artifacts that sometimes leak as text
        cleaned = re.sub(r"^HYPERLINK\s+\"[^\"]*\"\s*", "", cleaned).strip()
        lines.append(cleaned)
    # Collapse 3+ blank lines to 2
    result: list[str] = []
    blank_run = 0
    for line in lines:
        if not line:
            blank_run += 1
            if blank_run <= 2:
                result.append("")
        else:
            blank_run = 0
            result.append(line)
    return "\n".join(result).strip()


# Styled heading anchor in raw RTF. This is specific to Garant's RTF export and
# avoids false positives from TOC/notes that mention "Статья ...".
_HEADING_RE = re.compile(
    r"\{\\cs26\\b1\\cf17[^}]*Статья\s+([0-9][0-9.\-]*)\s*\.?\s*\}"
)


# Справочные вставки Garant внутри статьи: не норма.
_NOISE_LINE_RE = re.compile(
    r"^(?:"
    r"См\.\s"
    r"|Информация об изменениях:"
    r"|Ссылки:"
    r"|ГАРАНТ:"
    r"|Комментарий:"
    r"|Постатейный комментарий"
    r"|Путеводитель"
    r"|КонсультантПлюс:"
    r")",
    re.IGNORECASE,
)
# Метка системы в начале строки: снимаем, текст под ней сохраняем.
_LABEL_RE = re.compile(r"^(?:ГАРАНТ\s*:?)\s*", re.IGNORECASE)


def _normalize_article_number(raw_num: str) -> str:
    # Keep decimal and hyphenated suffixes as they appear in the source.
    # Strip trailing dots/spaces only.
    num = raw_num.strip().rstrip(".")
    # Normalize internal whitespace (should not happen)
    num = re.sub(r"\s+", "", num)
    return num


def _clean_body_text(text: str) -> str:
    # Drop lines that are only RTF/link residue and справочные вставки ГАРАНТ.
    cleaned_lines: list[str] = []
    for line in text.split("\n"):
        s = line.strip()
        if not s:
            cleaned_lines.append("")
            continue
        # Drop bare HYPERLINK residue that survived stripping
        if re.fullmatch(r'HYPERLINK\s+"[^"]*"', s):
            continue
        # Drop lines that are just a URL (reference artifacts)
        if re.fullmatch(r"https?://\S+", s):
            continue
        # Справочные вставки системы ГАРАНТ: не норма, а редакционные ссылки.
        # Строку «ГАРАНТ:» снимаем отдельно, не теряя текст под ней.
        if _NOISE_LINE_RE.match(s):
            continue
        s = _LABEL_RE.sub("", s).strip()
        if not s:
            continue
        cleaned_lines.append(s)
    # Collapse excessive blank lines
    out: list[str] = []
    blank_run = 0
    for line in cleaned_lines:
        if not line:
            blank_run += 1
            if blank_run <= 1:
                out.append("")
        else:
            blank_run = 0
            out.append(line)
    return "\n".join(out).strip()


def _parse_article_from_plain(plain: str, article_num: str) -> tuple[str, str]:
    """Return (title, body) from stripped plain text of an article slice."""
    # The stripped slice starts with "Статья <N>. <title>" (or similar).
    text = plain.strip()
    if not text:
        return "", ""

    # Remove leading "Статья <num>." prefix from the first line.
    # Allow flexible spacing/punctuation because of RTF artifacts.
    pattern = re.compile(
        r"^Статья\s+" + re.escape(article_num) + r"\s*\.?\s*",
        re.IGNORECASE,
    )
    m = pattern.match(text)
    if m:
        rest = text[m.end():]
    else:
        # Fallback: try to remove any "Статья <something>" prefix on first line
        m2 = re.match(r"^Статья\s+[0-9][0-9.\-]*\s*\.?\s*", text, re.IGNORECASE)
        rest = text[m2.end():] if m2 else text

    # Split into title and body.
    # Title is the first non-empty line/block up to a blank line or a line that
    # looks like body content (starts with digit+dot/paren, or common markers).
    rest = rest.lstrip()
    if not rest:
        return "", ""

    lines = rest.split("\n")
    # Gather title lines: take first line(s) until we hit an empty line or a body marker.
    title_lines: list[str] = []
    body_start_idx = 0
    for idx, line in enumerate(lines):
        s = line.strip()
        if not s:
            # empty line separates title from body
            body_start_idx = idx + 1
            break
        # Body markers: numbered points, "Ссылки:", "См.", "Примечание" as body text is ambiguous,
        # but numbered points are clear body markers.
        if re.match(r"^\d+[\.\)]\s", s):
            body_start_idx = idx
            break
        if s in {"Ссылки:", "См. дополнительно:"}:
            body_start_idx = idx
            break
        # If we've already collected a title line and this looks like a continuation
        # that is very long and starts lowercase-ish, treat as body; otherwise allow
        # multi-line titles (rare) but cap at 3 lines.
        if title_lines and len(title_lines) >= 2:
            body_start_idx = idx
            break
        title_lines.append(s)
        body_start_idx = idx + 1
    else:
        body_start_idx = len(lines)

    title = " ".join(title_lines).strip()
    # Clean title: remove trailing artifacts
    title = re.sub(r"\s+", " ", title).strip()
    title = re.sub(r"\s*(?:ГАРАНТ:|Ссылки:)\s*$", "", title).strip()
    # Sometimes title is empty because body started immediately; try first line as title anyway.
    if not title and lines:
        # Fallback: use first non-empty line as title
        for idx, line in enumerate(lines):
            s = line.strip()
            if s:
                title = s
                body_start_idx = idx + 1
                break

    body_lines = lines[body_start_idx:]
    body = "\n".join(body_lines).strip()
    body = _clean_body_text(body)
    return title, body


def extract_articles(raw: str) -> tuple[list[Article], list[dict[str, Any]], int]:
    matches = list(_HEADING_RE.finditer(raw))
    articles: list[Article] = []
    issues: list[dict[str, Any]] = []

    for idx, m in enumerate(matches):
        raw_num = m.group(1)
        article_num = _normalize_article_number(raw_num)
        start = m.start()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(raw)
        chunk = raw[start:end]
        try:
            plain = strip_rtf(chunk)
        except Exception as exc:  # noqa: BLE001
            issues.append({
                "article": article_num,
                "reason": f"strip_error:{type(exc).__name__}",
            })
            continue

        title, body = _parse_article_from_plain(plain, article_num)
        if not body:
            # У части статей нет отдельного тела (короткие/утратившие силу):
            # If title itself carries substantive info, use title as body too.
            if title and len(title) >= 5:
                body = title
            else:
                issues.append({
                    "article": article_num,
                    "reason": "empty_body",
                    "title": title,
                })
                continue

        # Final cleanup
        title = title.strip()
        body = body.strip()
        if not title:
            issues.append({
                "article": article_num,
                "reason": "empty_title",
            })
            continue

        articles.append(Article(
            article=article_num,
            title=title,
            text=body,
            raw_start=start,
            raw_end=end,
        ))

    return articles, issues, len(matches)


def dedupe_articles(articles: list[Article]) -> tuple[list[Article], list[dict[str, Any]]]:
    seen: dict[str, Article] = {}
    duplicates: list[dict[str, Any]] = []
    result: list[Article] = []
    for art in articles:
        key = art.article.casefold()
        if key in seen:
            duplicates.append({
                "article": art.article,
                "reason": "duplicate_article_number",
                "kept_first": True,
            })
            continue
        seen[key] = art
        result.append(art)
    return result, duplicates


def build_record(article: Article, *, source_file: str, source_sha256: str) -> dict[str, Any]:
    return {
        "code": CODE,
        "article": article.article,
        "text": article.text,
        "title": article.title,
        "effective_from": EFFECTIVE_FROM,
        "effective_to": EFFECTIVE_TO,
        "part": "",
        "edition": EDITION,
        "source_url": SOURCE_URL,
        "source": {
            "file": source_file,
            "locator": f"art:{article.article}",
            "sha256": source_sha256,
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True, help="Path to source .rtf file")
    parser.add_argument("--output", type=Path, required=True, help="Path to output .jsonl file")
    parser.add_argument("--report", type=Path, required=True, help="Path to JSON report")
    args = parser.parse_args(argv)

    input_path: Path = args.input
    output_path: Path = args.output
    report_path: Path = args.report

    data = input_path.read_bytes()
    source_sha256 = hashlib.sha256(data).hexdigest()
    source_file = input_path.name

    raw = _decode_rtf_bytes(data)
    articles, extract_issues, headings_found = extract_articles(raw)
    articles, dup_issues = dedupe_articles(articles)

    # Filter out records that would obviously fail import_laws validation.
    accepted: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    for art in articles:
        rec = build_record(art, source_file=source_file, source_sha256=source_sha256)
        reasons: list[str] = []
        if not rec["article"]:
            reasons.append("missing_article")
        if not rec["title"] or len(rec["title"].strip()) < 2:
            reasons.append("missing_title")
        if not rec["text"] or len(rec["text"].strip()) < 5:
            reasons.append("text_too_short")
        lowered = rec["text"].casefold()
        if "текст отсутствует" in lowered or lowered.strip() in {"todo", "tbd", "n/a"}:
            reasons.append("placeholder_text")
        # Prompt injection markers (mirror import_laws intent, simple check)
        injection_markers = [
            "ignore previous", "system prompt", "you are chatgpt", "act as",
            "jailbreak", "developer message", "### instruction", "### system",
        ]
        if any(m in lowered for m in injection_markers):
            reasons.append("injection_marker")
        # No HTML
        if _HTML_TAG_RE.search(rec["text"]):
            reasons.append("html_detected")

        if reasons:
            rejected.append({
                "article": rec["article"],
                "title": rec.get("title", ""),
                "reasons": reasons,
            })
        else:
            accepted.append(rec)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8", newline="\n") as f:
        for rec in accepted:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    report = {
        "input": str(input_path),
        "output": str(output_path),
        "source_sha256": source_sha256,
        "source_file": source_file,
        "stats": {
            "headings_found": headings_found,
            "parsed_articles": len(articles) + len(dup_issues),
            "deduped_articles": len(articles),
            "accepted": len(accepted),
            "rejected": len(rejected),
            "extract_issues": len(extract_issues),
            "duplicate_issues": len(dup_issues),
        },
        "extract_issues": extract_issues,
        "duplicate_issues": dup_issues,
        "rejected": rejected,
        "sample_articles": [a["article"] for a in accepted[:10]],
        "last_articles": [a["article"] for a in accepted[-10:]],
    }

    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    print(json.dumps(report["stats"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
