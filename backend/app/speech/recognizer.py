"""Офлайн-распознавание речи для «Помощника в суде».

Конвейер:
  1. Запись с микрофона (sounddevice, 16 кГц моно).
  2. Подготовка сигнала: high-pass фильтр (гул/шум) + нормализация громкости.
  3. Распознавание sherpa-onnx (ONNX-модель, юридические hotwords).
  4. Посткорректор: числа словами → цифры, нормы, регистр.

Никаких обращений к сети. Модель и hotwords лежат в каталоге программы.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

SAMPLE_RATE = 16000


@dataclass
class RecognitionResult:
    raw: str
    corrected: str
    ok: bool
    error: str = ""


class SpeechRecognizer:
    """Лениво загружает модель; потокобезопасен для одного экземпляра."""

    def __init__(self, model_dir: Path) -> None:
        self.model_dir = Path(model_dir)
        self._recognizer: Any = None
        self._lock = threading.Lock()

    def _load(self) -> Any:
        if self._recognizer is not None:
            return self._recognizer
        import sherpa_onnx

        d = self.model_dir
        rec = sherpa_onnx.OfflineRecognizer.from_transducer(
            encoder=str(d / "am" / "encoder.int8.onnx"),
            decoder=str(d / "am" / "decoder.int8.onnx"),
            joiner=str(d / "am" / "joiner.int8.onnx"),
            tokens=str(d / "lang" / "tokens.txt"),
            hotwords_file=str(d / "hotwords.txt"),
            hotwords_score=1.5,
            decoding_method="modified_beam_search",
            max_active_paths=8,
            bpe_vocab=str(d / "lang" / "unigram_500.vocab"),
            modeling_unit="bpe",
            num_threads=2,
            sample_rate=SAMPLE_RATE,
            feature_dim=80,
        )
        self._recognizer = rec
        return rec

    @staticmethod
    def enhance(audio: Any) -> Any:
        """High-pass + AGC: убрать низкочастотный шум и выровнять громкость."""
        import numpy as np

        x = np.asarray(audio, dtype=np.float32)
        if x.size == 0:
            return x
        # Простой высокочастотный фильтр 1-го порядка (убирает гул/дыхание).
        # rc = 1/(2*pi*fc*dt), fc=80 Гц → coefficient ~0.97 при 16 кГц.
        alpha = 0.97
        filtered = np.empty_like(x)
        prev_x = 0.0
        prev_y = 0.0
        for i, sample in enumerate(x):
            prev_y = alpha * (prev_y + sample - prev_x)
            prev_x = sample
            filtered[i] = prev_y
        # AGC: нормируем на 90% пика, но не усиливаем тишину сверх 8x.
        peak = float(np.max(np.abs(filtered))) if filtered.size else 0.0
        if peak > 0.001:
            gain = min(8.0, 0.9 / peak)
            filtered = filtered * gain
        return filtered

    def recognize(self, audio: Any, sample_rate: int = SAMPLE_RATE) -> RecognitionResult:
        """Распознать PCM-массив float32 (диапазон -1..1)."""
        from .legal_vocab import correct_transcript

        try:
            import numpy as np

            x = np.asarray(audio, dtype=np.float32)
            if x.ndim > 1:
                x = x.mean(axis=1)
            if sample_rate != SAMPLE_RATE:
                # Линейная ресемплизация (достаточно для речи).
                n = int(len(x) * SAMPLE_RATE / sample_rate)
                x = np.interp(
                    np.linspace(0, len(x) - 1, n, endpoint=False),
                    np.arange(len(x)), x,
                ).astype(np.float32)
            x = self.enhance(x)

            with self._lock:
                rec = self._load()
                stream = rec.create_stream()
                stream.accept_waveform(SAMPLE_RATE, x)
                rec.decode_stream(stream)
                raw = (stream.result.text or "").strip()

            return RecognitionResult(
                raw=raw, corrected=correct_transcript(raw), ok=bool(raw)
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Ошибка распознавания речи: %s", exc)
            return RecognitionResult(raw="", corrected="", ok=False, error=str(exc))


def find_model_dir() -> Path:
    """Найти каталог модели: в поставке — рядом с программой."""
    candidates = [
        Path(__file__).resolve().parents[3] / "models" / "vosk-onnx-ru",  # репозиторий
        Path.cwd() / "models" / "vosk-onnx-ru",  # рабочий каталог поставки
    ]
    for p in candidates:
        if (p / "am" / "encoder.int8.onnx").exists():
            return p
    return candidates[0]
