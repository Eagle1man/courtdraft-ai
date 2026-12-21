"""Генератор hotwords-файла для sherpa-onnx из юридического словаря.

Hotwords поднимают вероятность нужных слов при распознавании —
модель чаще выберет «истец», чем постороннее похожее слово.
"""
from __future__ import annotations

from pathlib import Path

from .legal_vocab import LEGAL_WORDS


def write_hotwords(path: Path, boost: float = 1.5) -> int:
    """Записать hotwords в формате sherpa-onnx: 'слово<tab>boost'."""
    unique = sorted({w.strip() for w in LEGAL_WORDS if w.strip()})
    lines = [f"{w}\t{boost}" for w in unique]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return len(lines)
