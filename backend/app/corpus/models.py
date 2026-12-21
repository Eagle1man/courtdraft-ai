"""Модели корпуса: происхождение, нормы, практика, манифест.

Ключевое требование: у каждой единицы корпуса есть происхождение —
файл, его SHA-256 и точное место внутри файла. Без этого цитату нельзя
проверить, а корпус для юридической системы бесполезен.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from .errors import DateParseError


@dataclass(frozen=True, slots=True)
class Provenance:
    """Откуда взялась единица корпуса.

    ``source_name`` — путь относительно корня входных данных, а не
    абсолютный путь машины: абсолютный путь выдаёт структуру каталогов
    пользователя и не нужен для проверки цитаты.
    """

    source_name: str
    source_sha256: str
    locator: str
    encoding: str = "utf-8"


@dataclass(frozen=True, slots=True)
class RawRecord:
    """Документ до классификации: текст и поля выгрузки как есть."""

    text: str
    provenance: Provenance
    metadata: Mapping[str, str] = field(default_factory=dict)

    def get(self, key: str) -> str:
        """Значение поля выгрузки без пробелов по краям."""
        return self.metadata.get(key, "").strip()


@dataclass(frozen=True, slots=True)
class NormRecord:
    """Статья кодекса с редакцией и происхождением."""

    code: str
    article: str
    title: str
    text: str
    part: str
    effective_from: date | None
    effective_to: date | None
    edition: str
    provenance: Provenance
    source_url: str = ""

    @property
    def identity(self) -> tuple[str, str, str, str]:
        """Ключ версии: кодекс, статья и границы действия редакции."""
        return (
            self.code,
            self.article,
            self.effective_from.isoformat() if self.effective_from else "",
            self.effective_to.isoformat() if self.effective_to else "",
        )

    @property
    def record_id(self) -> str:
        payload = "|".join(
            (
                self.code,
                self.article,
                self.text,
                self.provenance.source_sha256,
                self.provenance.locator,
            )
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]


@dataclass(frozen=True, slots=True)
class PracticeRecord:
    """Обезличенный документ практики.

    ``case_ref`` — не номер дела, а необратимый отпечаток: номер дела
    вместе с судом позволяет идентифицировать участников. Сырой номер
    остаётся только во входном файле.
    """

    record_id: str
    text: str
    court: str
    case_ref: str
    decision_date: date | None
    case_kind: str
    provenance: Provenance
    pii_tokens: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class SourceFile:
    """Входной файл и его отпечаток."""

    name: str
    sha256: str
    size: int
    format: str
    documents: int
    encoding: str = ""


@dataclass(frozen=True, slots=True)
class Duplicate:
    """Документ, отброшенный как повтор."""

    kind: str
    kept_source: str
    kept_locator: str
    dropped_source: str
    dropped_locator: str
    reason: str


@dataclass(frozen=True, slots=True)
class OutputFile:
    """Записанный файл корпуса и его отпечаток."""

    name: str
    records: int
    sha256: str
    size: int


@dataclass(frozen=True, slots=True)
class CorpusManifest:
    """Манифест: что вошло, на каком основании и что получилось."""

    corpus_version: str
    created_at: str
    license: Mapping[str, Any]
    files: tuple[SourceFile, ...]
    counts: Mapping[str, int]
    codes: tuple[str, ...]
    warnings: tuple[str, ...]
    outputs: tuple[OutputFile, ...]
    training_allowed: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "format": "courtdraft-corpus-manifest/v1",
            "corpus_version": self.corpus_version,
            "created_at": self.created_at,
            "license": dict(self.license),
            "files": [
                {
                    "name": item.name,
                    "sha256": item.sha256,
                    "size": item.size,
                    "format": item.format,
                    "documents": item.documents,
                    "encoding": item.encoding,
                }
                for item in self.files
            ],
            "counts": dict(self.counts),
            "codes": list(self.codes),
            "training_allowed": self.training_allowed,
            "warnings": list(self.warnings),
            "outputs": [
                {
                    "name": item.name,
                    "records": item.records,
                    "sha256": item.sha256,
                    "size": item.size,
                }
                for item in self.outputs
            ],
        }


@dataclass(frozen=True, slots=True)
class ImportResult:
    """Итог импорта без записи на диск: удобно проверять в тестах."""

    manifest: CorpusManifest
    norms: tuple[NormRecord, ...]
    practice: tuple[PracticeRecord, ...]
    duplicates: tuple[Duplicate, ...]
    registry: Mapping[str, str]


#: Месяцы в родительном падеже — так даты пишут в судебных актах.
_MONTHS = (
    "января",
    "февраля",
    "марта",
    "апреля",
    "мая",
    "июня",
    "июля",
    "августа",
    "сентября",
    "октября",
    "ноября",
    "декабря",
)

_DATE_PREFIXES = ("с ", "по ", "на ", "от ", "ред. от ", "редакция от ")


def parse_date(raw: str | None) -> date | None:
    """Разобрать дату без догадок.

    Поддерживаются форматы, которые встречаются в выгрузках: ISO,
    ``ДД.ММ.ГГГГ``, ``ДД.ММ.ГГ``, ``ДД месяц ГГГГ``. Год без месяца и
    дня не превращается в дату: придумывать 1 января нельзя, иначе
    проверка редакции нормы покажет неверный период.
    """
    if raw is None:
        return None
    value = raw.strip()
    if not value:
        return None
    lowered = value.lower()
    for prefix in _DATE_PREFIXES:
        if lowered.startswith(prefix):
            value = value[len(prefix) :].strip()
            lowered = value.lower()

    iso = value[:10]
    if len(iso) == 10 and iso[4] == "-" and iso[7] == "-":
        try:
            return date.fromisoformat(iso)
        except ValueError as error:
            raise DateParseError(f"некорректная дата: {raw!r}") from error

    parts = value.replace("/", ".").replace("-", ".").split(".")
    if len(parts) == 3 and all(part.isdigit() for part in parts):
        day, month, year = (int(part) for part in parts)
        if year < 100:
            year += 2000
        try:
            return date(year, month, day)
        except ValueError as error:
            raise DateParseError(f"некорректная дата: {raw!r}") from error

    words = lowered.replace("г.", "" ).replace("года", "").split()
    if len(words) == 3 and words[1] in _MONTHS and words[0].isdigit() and words[2].isdigit():
        try:
            return date(int(words[2]), _MONTHS.index(words[1]) + 1, int(words[0]))
        except ValueError as error:
            raise DateParseError(f"некорректная дата: {raw!r}") from error

    if value.isdigit() and len(value) == 4:
        raise DateParseError(
            f"указан только год ({value}); месяц и день не восстанавливаются без догадок"
        )
    raise DateParseError(f"неизвестный формат даты: {raw!r}")
