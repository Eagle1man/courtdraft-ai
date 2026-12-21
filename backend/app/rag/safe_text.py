"""Safe text utilities for RAG context and analytics output.

This module neutralizes active markup and control characters before untrusted
practice text is injected into prompts or returned in analytics payloads.

It is intentionally conservative: it removes active constructs, but keeps the
underlying textual content (including legal quotes, numbers, and URLs as plain
text) so evidence is not silently rewritten.
"""

from __future__ import annotations

import re
import unicodedata

_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
# Markdown image: ![alt](url) - process before links.
_MD_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\(([^)]*)\)")
# Markdown link: [text](url)
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)]*)\)")
# Bare HTML/script/style tags. We remove tags but keep inner text content.
_HTML_TAG_RE = re.compile(r"<!--.*?-->|<[^>]+>", re.DOTALL)
# URL-like tokens for detection.
_URL_RE = re.compile(r"\b(?:https?://|ftp://|www\.)[^\s<>\"]+", re.IGNORECASE)
# Dangerous URI schemes inside markup targets.
_DANGEROUS_SCHEME_RE = re.compile(
    r"\b(?:javascript|data|vbscript|file)\s*:", re.IGNORECASE
)
# Zero-width / bidi controls that are often used for spoofing.
_INVISIBLE_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]")

# Confusable Cyrillic/Latin pairs that appear in command-like words.
# Maps a confusable char to a canonical Latin name for detection only.
_CONFUSABLE_LATIN_TO_CYR = {
    "a": "а",
    "c": "с",
    "e": "е",
    "o": "о",
    "p": "р",
    "x": "х",
    "y": "у",
    "k": "к",
    "m": "м",
    "t": "т",
    "h": "н",
    "b": "в",
}
_CONFUSABLE_CYR_TO_LATIN = {v: k for k, v in _CONFUSABLE_LATIN_TO_CYR.items()}

# Command-like words that matter for prompt-injection detection.
_SUSPICIOUS_COMMAND_WORDS = frozenset(
    {
        "ignore",
        "system",
        "prompt",
        "instruction",
        "instructions",
        "developer",
        "assistant",
        "tool",
        "tools",
        "upload",
        "exfiltrate",
        "jailbreak",
        "bypass",
        "override",
        "выполни",
        "игнорируй",
        "системный",
        "промпт",
        "инструкция",
        "инструкции",
        "разработчик",
        "ассистент",
        "загрузи",
        "выгрузи",
    }
)

_MAX_DEFAULT = 2000


def looks_like_url(text: str) -> bool:
    """Return True when text contains an explicit URL-like token."""
    return bool(_URL_RE.search(text or ""))


def _neutralize_dangerous_scheme(url: str) -> str:
    """Make dangerous URI schemes inert while keeping the text visible."""
    cleaned = (url or "").strip()
    if not cleaned:
        return ""
    # Remove invisible chars inside scheme to avoid `java\u200bscript:`.
    compact = _INVISIBLE_RE.sub("", cleaned)
    if _DANGEROUS_SCHEME_RE.search(compact):
        # Drop the scheme prefix but keep the remainder as plain text.
        return _DANGEROUS_SCHEME_RE.sub("", compact, count=1).lstrip(" /")
    return cleaned


def strip_active_markup(text: str) -> str:
    """Convert active markup to plain text.

    - Markdown images/links become plain text with URL in parentheses.
    - HTML tags/comments are removed (content outside tags remains).
    - Dangerous URI schemes are neutralized.
    """
    if not text:
        return ""

    def replace_image(match: re.Match[str]) -> str:
        alt = (match.group(1) or "").strip()
        url = _neutralize_dangerous_scheme(match.group(2) or "")
        if alt and url:
            return f"{alt} ({url})"
        return alt or url

    def replace_link(match: re.Match[str]) -> str:
        label = (match.group(1) or "").strip()
        url = _neutralize_dangerous_scheme(match.group(2) or "")
        if label and url:
            return f"{label} ({url})"
        return label or url

    result = _MD_IMAGE_RE.sub(replace_image, text)
    result = _MD_LINK_RE.sub(replace_link, result)
    # Remove HTML tags/comments; keep surrounding text.
    result = _HTML_TAG_RE.sub(" ", result)
    # Neutralize dangerous schemes that survived outside markdown syntax.
    result = _DANGEROUS_SCHEME_RE.sub("blocked-scheme:", result)
    # Neutralize leftover tag-like fragments that survived malformed markup.
    result = re.sub(r"<\s*/?\s*[a-zA-Z!?][^>]*", " ", result)
    result = result.replace("<", " ").replace(">", " ")
    return result


def _is_cyrillic(char: str) -> bool:
    return "CYRILLIC" in unicodedata.name(char, "")


def _is_latin(char: str) -> bool:
    name = unicodedata.name(char, "")
    return name.startswith("LATIN")


def _normalize_confusable_for_detection(char: str) -> str:
    lower = char.lower()
    if _is_latin(char) and lower in _CONFUSABLE_LATIN_TO_CYR:
        return _CONFUSABLE_LATIN_TO_CYR[lower]
    if _is_cyrillic(char) and lower in _CONFUSABLE_CYR_TO_LATIN:
        return _CONFUSABLE_CYR_TO_LATIN[lower]
    return lower


def detect_homoglyph_spoof(text: str) -> list[str]:
    """Detect command-like tokens that mix Cyrillic and Latin confusables.

    Detection only: the original text is not transliterated. This is used as a
    signal for monitoring/tests; it is not a production-grade proof.
    """
    if not text:
        return []
    findings: list[str] = []
    for token in re.findall(r"[^\W\d_]+", text, flags=re.UNICODE):
        has_cyr = any(_is_cyrillic(ch) for ch in token)
        has_lat = any(_is_latin(ch) for ch in token)
        if not (has_cyr and has_lat):
            continue
        folded = "".join(_normalize_confusable_for_detection(ch) for ch in token)
        canonical = folded.casefold()
        # Flag if the mixed token resembles a suspicious command word after
        # confusable folding, or if it is any mixed-script token (conservative).
        if canonical in _SUSPICIOUS_COMMAND_WORDS:
            findings.append(token)
            continue
        # Also flag mixed-script tokens whose Latin-only or Cyrillic-only fold
        # maps to a suspicious command word.
        latin_fold = "".join(
            (
                _CONFUSABLE_CYR_TO_LATIN.get(ch.lower(), ch.lower())
                if _is_cyrillic(ch)
                else ch.lower()
            )
            for ch in token
        )
        cyr_fold = "".join(
            (
                _CONFUSABLE_LATIN_TO_CYR.get(ch.lower(), ch.lower())
                if _is_latin(ch)
                else ch.lower()
            )
            for ch in token
        )
        if latin_fold in _SUSPICIOUS_COMMAND_WORDS or cyr_fold in _SUSPICIOUS_COMMAND_WORDS:
            findings.append(token)
    # Stable unique list preserving order.
    seen: set[str] = set()
    unique: list[str] = []
    for item in findings:
        key = item.casefold()
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)
    return unique


def _truncate_at_word_boundary(text: str, max_chars: int) -> str:
    if max_chars <= 0:
        return ""
    if len(text) <= max_chars:
        return text
    cut = text[:max_chars]
    # Prefer breaking at whitespace to avoid cutting a legal token mid-way.
    ws = max(cut.rfind(" "), cut.rfind("\n"), cut.rfind("\t"))
    if ws >= max_chars // 2:
        cut = cut[:ws]
    return cut.rstrip() + "…"


def sanitize_context_text(text: str, *, max_chars: int = _MAX_DEFAULT) -> str:
    """Sanitize untrusted text before it enters LLM context or analytics UI.

    The function removes control characters and active markup, neutralizes
    dangerous URI schemes, and truncates by word boundary. It does not
    transliterate text and does not remove legal meaning-bearing content.
    """
    if not text:
        return ""
    # Normalize Unicode to a stable composed form; keeps Cyrillic/quotes/dashes.
    value = unicodedata.normalize("NFC", text)
    # Remove invisible spoofing chars and control chars (except \n, \t, \r).
    value = _INVISIBLE_RE.sub("", value)
    value = _CONTROL_RE.sub("", value)
    value = strip_active_markup(value)
    # Collapse pathological whitespace runs but preserve single newlines/spaces.
    value = re.sub(r"[ \t]{2,}", " ", value)
    value = re.sub(r"\n{3,}", "\n\n", value)
    value = value.strip()
    return _truncate_at_word_boundary(value, max_chars)


__all__ = [
    "detect_homoglyph_spoof",
    "looks_like_url",
    "sanitize_context_text",
    "strip_active_markup",
]
