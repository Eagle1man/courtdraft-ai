"""Нарезка медиа (аудио/видео) на фрагменты улик с таймкодами.

Скрипт не делает эмбеддинги и не извлекает содержимое медиа: он только
планирует временные фрагменты и записывает JSONL со ссылками на источник.
Логи содержат только идентификаторы, длительность и количество фрагментов.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import subprocess
import sys
from pathlib import Path

# sys.path bootstrap: запуск как файла или как модуля из backend.
_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.evidence.models import EvidenceFragment, EvidenceModality  # noqa: E402

TOOL_VERSION = "evidence_ingest/1"

_AUDIO_EXTENSIONS = {".mp3", ".wav", ".ogg", ".m4a", ".flac", ".aac", ".wma", ".opus"}
_VIDEO_EXTENSIONS = {".mp4", ".avi", ".mkv", ".mov", ".webm", ".wmv", ".m4v", ".mpg", ".mpeg"}

logger = logging.getLogger(__name__)


class IngestInputError(ValueError):
    """Некорректные входные параметры CLI."""


def plan_segments(
    duration_ms: int,
    segment_ms: int,
    overlap_ms: int,
) -> list[tuple[int, int]]:
    """Построить список временных сегментов [start_ms, end_ms).

    Функция чистая: не обращается к ffprobe и файловой системе.
    """
    if duration_ms <= 0:
        raise ValueError("duration_ms должен быть > 0")
    if segment_ms <= 0:
        raise ValueError("segment_ms должен быть > 0")
    if overlap_ms < 0:
        raise ValueError("overlap_ms должен быть >= 0")
    if overlap_ms >= segment_ms:
        raise ValueError("overlap_ms должен быть меньше segment_ms")

    if duration_ms <= segment_ms:
        return [(0, duration_ms)]

    step_ms = segment_ms - overlap_ms
    segments: list[tuple[int, int]] = []
    start_ms = 0
    while start_ms < duration_ms:
        end_ms = min(start_ms + segment_ms, duration_ms)
        segments.append((start_ms, end_ms))
        if end_ms == duration_ms:
            break
        start_ms += step_ms

    # Хвост, который не добавляет нового содержимого beyond перекрытия,
    # склеиваем с предыдущим сегментом.
    if len(segments) >= 2:
        last_start, last_end = segments[-1]
        prev_start, _prev_end = segments[-2]
        if last_end == duration_ms and (last_end - last_start) <= overlap_ms:
            segments[-2] = (prev_start, last_end)
            segments.pop()

    return segments


def detect_modality(path: Path) -> EvidenceModality:
    """Определить модальность по расширению файла."""
    ext = path.suffix.lower()
    if ext in _AUDIO_EXTENSIONS:
        return "audio"
    if ext in _VIDEO_EXTENSIONS:
        return "video"
    raise IngestInputError(
        f"Не удалось определить модальность по расширению '{ext}'. "
        "Укажите --modality audio|video."
    )


def compute_sha256(path: Path) -> str:
    """Посчитать SHA256 файла потоком, не загружая целиком в память."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def probe_duration_ms(media_path: Path) -> int:
    """Получить длительность медиа через ffprobe (в миллисекундах)."""
    command = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(media_path),
    ]
    try:
        completed = subprocess.run(  # noqa: S603
            command,
            check=False,
            capture_output=True,
            text=True,
        )
    except FileNotFoundError as exc:
        raise IngestInputError(
            "ffprobe не найден. Установите FFmpeg и убедитесь, что ffprobe доступен в PATH."
        ) from exc

    if completed.returncode != 0:
        stderr = (completed.stderr or "").strip()
        detail = f" Подробности: {stderr}" if stderr else ""
        raise IngestInputError(
            f"Не удалось определить длительность файла через ffprobe.{detail}"
        )

    raw = (completed.stdout or "").strip()
    try:
        seconds = float(raw)
    except ValueError as exc:
        raise IngestInputError(
            f"ffprobe вернул некорректную длительность: {raw!r}"
        ) from exc

    if seconds <= 0:
        raise IngestInputError("Длительность медиа должна быть больше 0.")

    duration_ms = int(seconds * 1000)
    if duration_ms <= 0:
        raise IngestInputError("Длительность медиа слишком мала для нарезки.")
    return duration_ms


def build_fragments(
    *,
    segments: list[tuple[int, int]],
    case_id: str,
    evidence_id: str,
    modality: EvidenceModality,
    source_path: str,
    sha256: str,
) -> list[EvidenceFragment]:
    """Собрать объекты EvidenceFragment по плану сегментов."""
    fragments: list[EvidenceFragment] = []
    for start_ms, end_ms in segments:
        fragment = EvidenceFragment(
            fragment_id=f"{evidence_id}-{start_ms}",
            case_id=case_id,
            evidence_id=evidence_id,
            modality=modality,
            source_path=source_path,
            sha256=sha256,
            start_ms=start_ms,
            end_ms=end_ms,
            page_or_frame=None,
            transcript="",
            ocr_text="",
            note="",
            meta={"tool": TOOL_VERSION},
        )
        # Валидация контракта до записи в JSONL.
        fragment.validate()
        fragments.append(fragment)
    return fragments


def _write_jsonl(fragments: list[EvidenceFragment], out_path: Path | None) -> None:
    lines = [
        json.dumps(fragment.to_payload(), ensure_ascii=False, separators=(",", ":"))
        for fragment in fragments
    ]
    payload = "\n".join(lines)
    if payload:
        payload += "\n"

    if out_path is None:
        sys.stdout.write(payload)
        return

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(payload, encoding="utf-8")


def _positive_int(value: str) -> int:
    try:
        parsed = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("ожидается целое число") from exc
    if parsed <= 0:
        raise argparse.ArgumentTypeError("значение должно быть > 0")
    return parsed


def _non_negative_int(value: str) -> int:
    try:
        parsed = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("ожидается целое число") from exc
    if parsed < 0:
        raise argparse.ArgumentTypeError("значение должно быть >= 0")
    return parsed


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Нарезка медиа на фрагменты улик (JSONL) с таймкодами."
    )
    parser.add_argument("--media", type=Path, required=True, help="Путь к аудио/видео файлу")
    parser.add_argument("--case-id", required=True, help="Идентификатор дела")
    parser.add_argument("--evidence-id", required=True, help="Идентификатор улики")
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Путь к выходному JSONL (по умолчанию stdout)",
    )
    parser.add_argument(
        "--segment-sec",
        type=_positive_int,
        default=20,
        help="Длительность сегмента в секундах (по умолчанию 20)",
    )
    parser.add_argument(
        "--overlap-sec",
        type=_non_negative_int,
        default=2,
        help="Перекрытие сегментов в секундах (по умолчанию 2)",
    )
    parser.add_argument(
        "--modality",
        choices=["audio", "video"],
        default=None,
        help="Модальность (по умолчанию определяется по расширению)",
    )
    parser.add_argument(
        "--sha256",
        default=None,
        help="SHA256 источника (если не указан, считается по файлу)",
    )
    return parser


def _validate_args(args: argparse.Namespace) -> None:
    if args.overlap_sec >= args.segment_sec:
        raise IngestInputError("--overlap-sec должен быть меньше --segment-sec.")
    if not args.case_id.strip():
        raise IngestInputError("--case-id не должен быть пустым.")
    if not args.evidence_id.strip():
        raise IngestInputError("--evidence-id не должен быть пустым.")


def run(args: argparse.Namespace) -> int:
    """Выполнить нарезку и записать JSONL."""
    _validate_args(args)

    media_path: Path = args.media
    if not media_path.exists() or not media_path.is_file():
        raise IngestInputError(f"Медиафайл не найден: {media_path}")

    modality = detect_modality(media_path) if args.modality is None else args.modality

    sha256_raw = args.sha256.strip() if isinstance(args.sha256, str) else ""
    sha256 = sha256_raw if sha256_raw else compute_sha256(media_path)
    duration_ms = probe_duration_ms(media_path)
    segment_ms = int(args.segment_sec) * 1000
    overlap_ms = int(args.overlap_sec) * 1000
    segments = plan_segments(duration_ms, segment_ms, overlap_ms)

    fragments = build_fragments(
        segments=segments,
        case_id=args.case_id.strip(),
        evidence_id=args.evidence_id.strip(),
        modality=modality,
        source_path=str(media_path),
        sha256=sha256,
    )

    _write_jsonl(fragments, args.out)

    logger.info(
        "evidence_ingest: evidence_id=%s modality=%s duration_ms=%s fragments=%s",
        args.evidence_id.strip(),
        modality,
        duration_ms,
        len(fragments),
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    parser = _parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        # argparse уже напечатал сообщение; нормализуем код для ошибок ввода.
        code = exc.code
        if code is None:
            return 2
        if isinstance(code, int):
            return code
        return 2

    try:
        return run(args)
    except IngestInputError as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("Ошибка: операция прервана пользователем.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
