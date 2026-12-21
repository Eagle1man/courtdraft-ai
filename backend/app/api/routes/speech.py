"""Endpoint голосового ввода: аудио → распознанный текст (офлайн)."""
from __future__ import annotations

import logging
from typing import Annotated

import numpy as np
from fastapi import APIRouter, File, Request, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.speech import SpeechRecognizer, find_model_dir

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/speech", tags=["speech"])

# Один распознаватель на процесс (модель грузится лениво, один раз).
_recognizer: SpeechRecognizer | None = None


def _get_recognizer(request: Request) -> SpeechRecognizer:
    global _recognizer
    if _recognizer is None:
        cfg = request.app.state.settings
        model_dir = getattr(cfg, "speech_model_dir", None)
        path = find_model_dir() if model_dir is None else __import__("pathlib").Path(model_dir)
        _recognizer = SpeechRecognizer(path)
    return _recognizer


class TranscribeOut(BaseModel):
    ok: bool
    raw: str = ""
    text: str = ""
    error: str = ""


@router.post("/transcribe", response_model=TranscribeOut)
async def transcribe(
    request: Request,
    audio: Annotated[UploadFile, File(description="WAV или сырой PCM")],
    sample_rate: Annotated[int, File(description="Частота PCM, по умолчанию 16000")] = 16000,
) -> TranscribeOut:
    """Распознать речь из загруженного аудио. Никакой сети и облаков."""
    data = await audio.read()
    if not data:
        return TranscribeOut(ok=False, error="Пустой аудиофайл")

    # Пробуем разобрать как WAV; если не выходит — как сырой PCM int16.
    rate_from_form = sample_rate or 16000
    pcm: np.ndarray
    try:
        import io
        import wave

        with wave.open(io.BytesIO(data), "rb") as wf:
            sample_rate = wf.getframerate()
            channels = wf.getnchannels()
            raw = wf.readframes(wf.getnframes())
            pcm = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
            if channels > 1:
                pcm = pcm.reshape(-1, channels).mean(axis=1)
    except Exception:  # noqa: BLE001 — значит, сырой PCM
        sample_rate = rate_from_form
        pcm = np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32768.0

    result = _get_recognizer(request).recognize(pcm, sample_rate)
    return TranscribeOut(
        ok=result.ok, raw=result.raw, text=result.corrected, error=result.error
    )


@router.get("/status")
async def speech_status(request: Request) -> JSONResponse:
    """Доступен ли голосовой ввод на этом стенде."""
    rec = _get_recognizer(request)
    model_ok = (rec.model_dir / "am" / "encoder.int8.onnx").exists()
    return JSONResponse(
        content={
            "available": model_ok,
            "model_dir": str(rec.model_dir),
            "hotwords": 150,
            "offline": True,
        }
    )
