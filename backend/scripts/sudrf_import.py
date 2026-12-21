"""Импорт выгрузки SUDRF Scraper в каталоги дел для разметки и обучения.

Зачем отдельный шаг. SUDRF Scraper отдаёт JSONL, где на строку — дело:
карточка, движение дела (`steps`) и полный текст судебного акта (`text`).
Наш `gold_sources.py` ждёт каталог с файлами `<hash>_00_case_info.txt`,
`<hash>_05_protocol.txt`, `<hash>_06_court_findings.txt`. Конвертер
раскладывает выгрузку в этот вид и сразу обезличивает тексты: сырые
судебные акты содержат ФИО, адреса и паспортные данные.

Важное ограничение: `text` — это готовый судебный акт, а не материалы
дела. Для обучения извлечению фактов и для few-shot это допустимо, но
для проекта решения по тому же делу такой текст подавать нельзя — это
утечка готового ответа.

Запуск:
    python backend/scripts/sudrf_import.py \
        --input /srv/sudrf/results/pilot-79-2026/pilot-79-2026.json \
        --out data/cases/originals \
        --secret local-scraper-masking
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.masking import mask_text  # noqa: E402
from app.masking.models import MaskingPolicy  # noqa: E402

MIN_TEXT = 500
CASE_NO_RE = re.compile(r"[^\w]+")
DOC_SUFFIXES = (".json", ".jsonl", ".csv")

#: Номер дела и CUI — публичные идентификаторы, а не персональные данные.
#: Их маскировка ломает трассировку: по номеру дело находят в картотеке.
POLICY = MaskingPolicy(
    categories=MaskingPolicy().categories - {"case_number", "rpo"},
)


class SkipReason:
    NO_TEXT = "no_text"
    TOO_SHORT = "too_short"
    MASK_UNSAFE = "mask_unsafe"
    DUPLICATE = "duplicate"
    PARSE_ERROR = "parse_error"


@dataclass
class ConvertedCase:
    case_id: str
    files: dict[str, str]
    source_meta: dict[str, Any]


@dataclass
class Counters:
    written: int = 0
    no_text: int = 0
    too_short: int = 0
    mask_unsafe: int = 0
    duplicate: int = 0
    parse_error: int = 0

    @property
    def skipped(self) -> int:
        return (
            self.no_text
            + self.too_short
            + self.mask_unsafe
            + self.duplicate
            + self.parse_error
        )

    def add_skip(self, reason: str) -> None:
        if not hasattr(self, reason):
            raise ValueError(f"неизвестная причина пропуска: {reason}")
        setattr(self, reason, getattr(self, reason) + 1)

    def as_dict(self) -> dict[str, int]:
        return {
            "written": self.written,
            "no_text": self.no_text,
            "too_short": self.too_short,
            "mask_unsafe": self.mask_unsafe,
            "duplicate": self.duplicate,
            "parse_error": self.parse_error,
        }


def _slug(value: str) -> str:
    return CASE_NO_RE.sub("-", value or "").strip("-").lower()


def case_id_for(record: dict[str, Any]) -> str:
    """Идентификатор дела: номер, иначе CUI, иначе хеш текста.

    Номер дела не уникален между судами, поэтому при совпадении каталогов
    вызывающий код добавит суффикс. CUI стабилен и есть почти всегда.
    """
    number = str(record.get("caseNumber") or "").strip()
    slug = _slug(number)
    if slug and re.search(r"\d", slug):
        return f"case-{slug}"
    cui = str(record.get("cui") or "").strip()
    if cui:
        return f"vm-{_slug(cui)[:24]}"
    digest = hashlib.sha256(str(record.get("text") or "").encode("utf-8")).hexdigest()
    return f"vm-{digest[:16]}"


def _normalize_names(value: Any) -> list[dict[str, str]]:
    """Best-effort: `names` -> структура, похожая на `sides`."""
    if isinstance(value, str):
        parts = [part.strip() for part in re.split(r"[;\n]+", value) if part.strip()]
        return [{"sideName": part} for part in parts]
    if not isinstance(value, list):
        return []
    result: list[dict[str, str]] = []
    for item in value:
        if isinstance(item, str):
            name = item.strip()
            if name:
                result.append({"sideName": name})
            continue
        if isinstance(item, dict):
            name = str(item.get("sideName") or item.get("name") or "").strip()
            role = str(item.get("sideType") or item.get("role") or "").strip()
            if not name:
                continue
            side: dict[str, str] = {"sideName": name}
            if role:
                side["sideType"] = role
            result.append(side)
    return result


def _normalize_links(record: dict[str, Any]) -> dict[str, Any]:
    """Собрать link_* / connected_links_* в links, не теряя существующие."""
    links_raw = record.get("links")
    links: dict[str, Any] = dict(links_raw) if isinstance(links_raw, dict) else {}
    for key, value in record.items():
        if value in (None, "", [], {}):
            continue
        if key.startswith("connected_links_"):
            target_key = key.removeprefix("connected_links_")
        elif key.startswith("link_"):
            target_key = key.removeprefix("link_")
        else:
            continue
        if target_key and target_key not in links:
            links[target_key] = value
    return links


def normalize_record(record: dict[str, Any], *, source_file: str = "") -> dict[str, Any]:
    """Нормализовать алиасы выгрузки, не теряя исходные данные."""
    normalized = dict(record)
    if not str(normalized.get("name") or "").strip():
        court_name = str(normalized.get("court_name") or "").strip()
        if court_name:
            normalized["name"] = court_name
    if not normalized.get("sides") and normalized.get("names"):
        normalized["sides"] = _normalize_names(normalized.get("names"))
    normalized["links"] = _normalize_links(normalized)
    if source_file:
        normalized["_source_file"] = source_file
    return normalized


def _sides(record: dict[str, Any]) -> list[str]:
    result: list[str] = []
    for side in record.get("sides") or []:
        if not isinstance(side, dict):
            continue
        name = str(side.get("sideName") or "").strip()
        role = str(side.get("sideType") or "").strip()
        if name:
            result.append(f"{role}: {name}" if role else name)
    return result


def _known_names(record: dict[str, Any]) -> list[str]:
    names: list[str] = []
    judge = str(record.get("judge") or "").strip()
    if judge:
        names.append(judge)
    for side in record.get("sides") or []:
        if isinstance(side, dict):
            name = str(side.get("sideName") or "").strip()
            if name:
                names.append(name)
    return names


def _steps_text(record: dict[str, Any]) -> str:
    lines: list[str] = []
    for step in record.get("steps") or []:
        if not isinstance(step, dict):
            continue
        date = str(step.get("eventDate") or "").strip()
        time = str(step.get("eventTime") or "").strip()
        name = str(step.get("eventName") or "").strip()
        place = str(step.get("eventPlace") or "").strip()
        result = str(step.get("eventResult") or "").strip()
        head = " ".join(part for part in (date, time) if part)
        line = " — ".join(part for part in (head, name) if part)
        if place:
            line = f"{line}. Место: {place}"
        if result:
            line = f"{line}. Результат: {result}"
        if line:
            lines.append(line)
    return "\n".join(lines)


def _case_info(record: dict[str, Any]) -> str:
    lines = [
        f"Дело № {record.get('caseNumber') or 'не указан'}",
        f"Суд: {record.get('name') or 'не указан'}",
        f"Судья: {record.get('judge') or 'не указан'}",
        f"Регион: {record.get('region') or 'не указан'}",
        f"Инстанция: {record.get('instance') or 'не указана'}",
        f"Дата поступления: {record.get('entryDate') or 'не указана'}",
        f"Дата результата: {record.get('resultDate') or 'не указана'}",
        f"Решение: {record.get('decision') or 'не указано'}",
        f"CUI: {record.get('cui') or 'не указан'}",
    ]
    sides = _sides(record)
    if sides:
        lines.append("Стороны:")
        lines.extend(f"- {side}" for side in sides)
    links = record.get("links")
    if isinstance(links, dict):
        for key, value in links.items():
            if value:
                lines.append(f"{key}: {value}")
    return "\n".join(lines)


def _restore_identifiers(masked: str, record: dict[str, Any]) -> str:
    """Вернуть CUI: маскировщик принимает его за номер карты.

    CUI — публичный идентификатор дела, а не платёжные данные. В карточке
    он нужен целиком: по нему дело находят в картотеке.
    """
    cui = str(record.get("cui") or "").strip()
    if not cui:
        return masked
    lines = []
    for line in masked.splitlines():
        if line.startswith("CUI:"):
            lines.append(f"CUI: {cui}")
        else:
            lines.append(line)
    return "\n".join(lines)


def _mask(text: str, known_names: Iterable[str], secret: str) -> str | None:
    if not text.strip():
        return None
    result = mask_text(text, policy=POLICY, known_names=known_names, secret=secret)
    if not result.safe:
        return None
    return result.text


def build_source_meta(record: dict[str, Any], *, source_file: str = "") -> dict[str, Any]:
    """Метаданные источника рядом с делом — только технические поля, без ПДн."""
    return {
        "field": str(record.get("field") or ""),
        "region": record.get("region", ""),
        "instance": str(record.get("instance") or ""),
        "period": str(record.get("period") or ""),
        "source_file": source_file or str(record.get("_source_file") or ""),
        "imported_at": datetime.now(UTC).isoformat(),
    }


def convert_record(
    record: dict[str, Any], *, secret: str, source_file: str = ""
) -> ConvertedCase | str:
    """Одно дело → ConvertedCase или причина пропуска."""
    normalized = normalize_record(record, source_file=source_file)
    text = str(normalized.get("text") or "").strip()
    if not text:
        return SkipReason.NO_TEXT
    if len(text) < MIN_TEXT:
        return SkipReason.TOO_SHORT
    names = _known_names(normalized)
    files: dict[str, str] = {}
    info = _mask(_case_info(normalized), names, secret)
    protocol = _mask(_steps_text(normalized), names, secret)
    findings = _mask(text, names, secret)
    if not info or not findings:
        return SkipReason.MASK_UNSAFE
    files["00_case_info"] = _restore_identifiers(info, normalized)
    if protocol:
        files["05_protocol"] = protocol
    files["06_court_findings"] = findings
    meta = build_source_meta(normalized, source_file=source_file)
    return ConvertedCase(case_id=case_id_for(normalized), files=files, source_meta=meta)


def _coerce_csv_value(value: str) -> Any:
    stripped = value.strip()
    if not stripped:
        return ""
    if stripped[0] in "[{":
        try:
            return json.loads(stripped)
        except json.JSONDecodeError:
            return value
    return value


def _read_csv(path: Path, counters: Counters) -> Iterable[dict[str, Any]]:
    with path.open("r", encoding="utf-8-sig", errors="replace", newline="") as fh:
        reader = csv.DictReader(fh, delimiter=";")
        if reader.fieldnames is None:
            return
        for row_number, row in enumerate(reader, start=2):
            try:
                record: dict[str, Any] = {
                    str(key).strip(): _coerce_csv_value(val if val is not None else "")
                    for key, val in row.items()
                    if key is not None
                }
            except Exception:
                counters.parse_error += 1
                continue
            if not any(str(v).strip() for v in record.values()):
                continue
            record["_source_file"] = str(path)
            record["_source_row"] = row_number
            yield record


def _read_records(
    path: Path, counters: Counters | None = None
) -> Iterable[dict[str, Any]]:
    counters = counters if counters is not None else Counters()
    if path.is_dir():
        for file in sorted(path.rglob("*")):
            if file.suffix.lower() in DOC_SUFFIXES and file.is_file():
                yield from _read_records(file, counters)
        return

    if path.suffix.lower() == ".csv":
        yield from _read_csv(path, counters)
        return

    text = path.read_text(encoding="utf-8", errors="replace")
    stripped = text.strip()
    if not stripped:
        return
    if stripped.startswith("["):
        try:
            items = json.loads(stripped)
        except json.JSONDecodeError:
            counters.parse_error += 1
            return
        if not isinstance(items, list):
            counters.parse_error += 1
            return
        for index, item in enumerate(items):
            if isinstance(item, dict):
                item = dict(item)
                item["_source_file"] = str(path)
                item["_source_index"] = index
                yield item
            else:
                counters.parse_error += 1
        return

    for line_no, line in enumerate(stripped.splitlines(), start=1):
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            counters.parse_error += 1
            continue
        if isinstance(item, dict):
            item = dict(item)
            item["_source_file"] = str(path)
            item["_source_line"] = line_no
            yield item
        else:
            counters.parse_error += 1


def import_records(
    source: Path,
    out: Path,
    *,
    secret: str = "local-scraper-masking",  # noqa: S107 - соль обезличивания, не пароль
    limit: int = 0,
    dry_run: bool = False,
) -> Counters:
    counters = Counters()
    seen: set[str] = set()
    total_records = 0

    for record in _read_records(source, counters):
        total_records += 1
        if limit and counters.written + counters.skipped >= limit:
            break
        source_file = str(record.get("_source_file") or source)
        converted = convert_record(record, secret=secret, source_file=source_file)
        if isinstance(converted, str):
            counters.add_skip(converted)
            continue

        case_id = converted.case_id
        if case_id in seen:
            counters.duplicate += 1
            # Дубликат — это отдельная запись источника, не пишем поверх.
            continue
        seen.add(case_id)

        if dry_run:
            print(f"{case_id}: документов {len(converted.files)}")
            counters.written += 1
            continue

        target = out / case_id
        target.mkdir(parents=True, exist_ok=True)
        for key, text in converted.files.items():
            digest = hashlib.sha256(f"{case_id}:{key}:{text}".encode()).hexdigest()[:12]
            (target / f"{digest}_{key}.txt").write_text(text, encoding="utf-8")
        meta_path = target / "source_meta.json"
        meta_path.write_text(
            json.dumps(converted.source_meta, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        counters.written += 1

    if total_records == 0:
        print(f"предупреждение: записей не найдено: {source}")
    return counters


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Импорт JSONL/CSV SUDRF Scraper в каталоги дел")
    parser.add_argument("--input", required=True, help="JSONL/JSON/CSV/каталог выгрузки")
    parser.add_argument("--out", required=True, help="Куда писать каталоги дел")
    parser.add_argument("--secret", default="local-scraper-masking")
    parser.add_argument("--limit", type=int, default=0, help="Сколько дел взять (0 — все)")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    source = Path(args.input)
    if not source.exists():
        print(f"вход не найден: {source}")
        return 2

    counters = import_records(
        source,
        Path(args.out),
        secret=args.secret,
        limit=args.limit,
        dry_run=args.dry_run,
    )
    print(
        "записано дел: {written}, пропущено: {skipped} "
        "(no_text={no_text}, too_short={too_short}, mask_unsafe={mask_unsafe}, "
        "duplicate={duplicate}, parse_error={parse_error}), каталог: {out}".format(
            out=args.out,
            skipped=counters.skipped,
            **counters.as_dict(),
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
