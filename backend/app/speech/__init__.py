"""Подсистема голосового ввода «Помощник в суде»."""
from .hotwords import write_hotwords
from .legal_vocab import correct_transcript, vosk_grammar
from .recognizer import SpeechRecognizer, find_model_dir

__all__ = [
    "correct_transcript",
    "vosk_grammar",
    "write_hotwords",
    "SpeechRecognizer",
    "find_model_dir",
]
