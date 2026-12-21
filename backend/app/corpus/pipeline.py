"""Импорт лицензированной выгрузки в корпус.

Порядок жёсткий и не переставляется:

1. проверить основание использования (без него — отказ);
2. прочитать файлы и сохранить происхождение каждого документа;
3. отнести документы к нормам или практике (неоднозначность — отказ);
4. убрать дубликаты, не склеивая разные редакции;
5. обезличить практику;
6. собрать реестр УК/УПК (без дат — отказ);
7. записать корпус только целиком, во временный каталог с переименованием.

Ошибка на любом шаге не оставляет частичный корпус: иначе неполный
набор выглядел бы полным и попал бы в обучение.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from app.datasets.court_decisions import (
    case_kind,
    clean_decision,
    decision_date,
    extract_decision_body,
)
from app.datasets.law_corpus import (
    normalize_law_text,
    parse_articles,
    strip_page_furniture,
)

from .classify import KNOWN_CODES, Kind, classify, parse_kind
from .dedupe import dedupe_norms, dedupe_practice
from .errors import CorpusError
from .license import (
    LicenseBasis,
    load_license,
    require_machine_processing,
    unverified_basis,
)
from .masking import case_reference, check_secret, pseudonymize
from .models import (
    CorpusManifest,
    Duplicate,
    ImportResult,
    NormRecord,
    OutputFile,
    PracticeRecord,
    Provenance,
    RawRecord,
    SourceFile,
    parse_date,
)
from .readers import SUPPORTED_FORMATS, iter_source_files, read_source
from .registry import RegistryBuild, build_registry

PIPELINE_VERSION = "corpus-import/v1"

#: Ниже этого порога статья считается заголовком без текста. Запись не
#: выбрасывается молча: причина попадает в манифест.
MIN_LAW_TEXT = 20


@dataclass(frozen=True, slots=True)
class ImportOptions:
    """Параметры запуска импортёра."""

    inputs: tuple[Path, ...]
    output_dir: Path
    mask_secret: str
    license_path: Path | None = None
    license_waiver: str = ""
    waiver_training: bool = False
    default_kind: Kind | None = None
    default_code: str = ""
    known_names: tuple[str, ...] = ()
    registry_edition: str = ""
    skip_registry: bool = False
    overwrite: bool = False
    dry_run: bool = False
    install_registry_dir: Path | None = None
    overwrite_registry: bool = False
    exclude_inputs: tuple[Path, ...] = ()
    now: datetime | None = None


@dataclass
class _Accumulator:
    """Промежуточные данные: всё в памяти, на диск ничего не пишется."""

    files: list[SourceFile] = field(default_factory=list)
    norms: list[NormRecord] = field(default_factory=list)
    practice: list[PracticeRecord] = field(default_factory=list)
    duplicates: list[Duplicate] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    documents: int = 0


@dataclass(frozen=True, slots=True)
class _Built:
    """Готовые файлы корпуса и итоговые списки записей."""

    outputs: dict[str, bytes]
    counts: dict[str, int]
    registry: dict[str, str]
    warnings: list[str]
    training_allowed: bool
    duplicates: list[Duplicate]
    norms: list[NormRecord]
    practice: list[PracticeRecord]


def _as_kind(value: str | Kind | None) -> Kind | None:
    if value is None:
        return None
    return parse_kind(str(value))


def _iso(value: date | None) -> str | None:
    return value.isoformat() if value else None


def _provenance_dict(provenance: Provenance) -> dict[str, str]:
    return {
        "file": provenance.source_name,
        "sha256": provenance.source_sha256,
        "locator": provenance.locator,
    }


def _norm_payload(record: NormRecord) -> dict[str, Any]:
    return {
        "id": record.record_id,
        "code": record.code,
        "article": record.article,
        "part": record.part,
        "title": record.title,
        "text": record.text,
        "effective_from": _iso(record.effective_from),
        "effective_to": _iso(record.effective_to),
        "edition": record.edition,
        "source_url": record.source_url,
        "source": _provenance_dict(record.provenance),
    }


def _practice_payload(record: PracticeRecord) -> dict[str, Any]:
    return {
        "id": record.record_id,
        "text": record.text,
        "court": record.court,
        "case_ref": record.case_ref,
        "decision_date": _iso(record.decision_date),
        "case_kind": record.case_kind,
        "pii_tokens": list(record.pii_tokens),
        "source": _provenance_dict(record.provenance),
    }


def _jsonl(rows: Sequence[Mapping[str, Any]]) -> bytes:
    if not rows:
        return b""
    text = "\n".join(
        json.dumps(row, ensure_ascii=False, sort_keys=True) for row in rows
    )
    return (text + "\n").encode("utf-8")


def _law_from_record(
    record: RawRecord,
    *,
    code: str,
    warnings: list[str],
) -> list[NormRecord]:
    """Развернуть запись в статьи.

    Один структурированный документ = одна статья. TXT/DOCX/PDF кодекса
    содержит весь текст, и его нужно разобрать на статьи. Если заголовков
    нет, это ошибка: молча сделать из кодекса одну «статью» нельзя.
    """
    if code not in KNOWN_CODES:
        raise CorpusError(
            f"{record.provenance.source_name} {record.provenance.locator}: "
            f"кодекс {code!r} не входит в проверяемый список. "
            "Импортёр не создаёт реестр для неизвестного кодекса."
        )

    try:
        effective_from = parse_date(record.get("effective_from"))
        effective_to = parse_date(record.get("effective_to"))
    except CorpusError as error:
        raise CorpusError(
            f"{record.provenance.source_name} {record.provenance.locator}: {error}"
        ) from error

    edition = record.get("edition")
    article = record.get("article")
    title = record.get("title")
    part = record.get("part")

    if article:
        text = normalize_law_text(strip_page_furniture(record.text))
        if not text:
            raise CorpusError(
                f"{record.provenance.source_name} {record.provenance.locator}: "
                f"пустой текст статьи {code} ст. {article}"
            )
        return [
            NormRecord(
                code=code,
                article=article,
                title=title,
                text=text,
                part=part,
                effective_from=effective_from,
                effective_to=effective_to,
                edition=edition,
                provenance=record.provenance,
                source_url=record.get("source"),
            )
        ]

    parsed = parse_articles(record.text, code=code)
    if not parsed:
        raise CorpusError(
            f"{record.provenance.source_name} {record.provenance.locator}: "
            "нет номера статьи и не найдены заголовки «Статья N». "
            "Такой документ нельзя превращать в норму."
        )
    result: list[NormRecord] = []
    for item in parsed:
        if len(item.text) < MIN_LAW_TEXT:
            warnings.append(
                f"{record.provenance.source_name}: {code} ст. {item.number} — "
                f"текст короче {MIN_LAW_TEXT} знаков, запись пропущена"
            )
            continue
        result.append(
            NormRecord(
                code=code,
                article=item.number,
                title=item.title,
                text=item.text,
                part=item.part or part,
                effective_from=effective_from,
                effective_to=effective_to,
                edition=edition,
                provenance=Provenance(
                    source_name=record.provenance.source_name,
                    source_sha256=record.provenance.source_sha256,
                    locator=f"{record.provenance.locator}:art{item.number}",
                    encoding=record.provenance.encoding,
                ),
                source_url=record.get("source"),
            )
        )
    if not result:
        raise CorpusError(
            f"{record.provenance.source_name}: все статьи короче "
            f"{MIN_LAW_TEXT} знаков — корпус не собран"
        )
    return result


def _practice_from_record(
    record: RawRecord,
    *,
    secret: str,
    known_names: tuple[str, ...],
) -> PracticeRecord:
    body = extract_decision_body(record.text) or record.text
    cleaned = clean_decision(body)
    if not cleaned:
        raise CorpusError(
            f"{record.provenance.source_name} {record.provenance.locator}: "
            "пустой текст судебного акта"
        )

    try:
        decided = parse_date(record.get("decision_date"))
    except CorpusError as error:
        raise CorpusError(
            f"{record.provenance.source_name} {record.provenance.locator}: {error}"
        ) from error
    decided = decided or parse_date(decision_date(cleaned) or None)

    masked, tokens = pseudonymize(cleaned, secret=secret, known_names=known_names)
    case_number = record.get("case_number")
    kind = case_kind(case_number, cleaned)
    record_id = hashlib.sha256(
        f"{masked}|{record.provenance.source_sha256}|{record.provenance.locator}".encode()
    ).hexdigest()[:24]
    return PracticeRecord(
        record_id=record_id,
        text=masked,
        court=record.get("court"),
        case_ref=case_reference(case_number, secret=secret),
        decision_date=decided,
        case_kind=kind,
        provenance=record.provenance,
        pii_tokens=tokens,
    )


def _collect(options: ImportOptions, *, basis: LicenseBasis) -> _Accumulator:
    accumulator = _Accumulator()
    secret = check_secret(options.mask_secret)
    default_kind = _as_kind(options.default_kind)

    files = iter_source_files(
        list(options.inputs),
        exclude=frozenset(
            item.resolve()
            for item in (*options.exclude_inputs, options.license_path)
            if item is not None
        ),
    )
    for path in files:
        root = next(
            (item for item in options.inputs if item.is_dir() and path.is_relative_to(item)),
            path.parent,
        )
        result = read_source(path, root=root)
        accumulator.files.append(
            SourceFile(
                name=result.records[0].provenance.source_name,
                sha256=result.sha256,
                size=result.size,
                format=result.format,
                documents=len(result.records),
                encoding=result.encoding,
            )
        )
        accumulator.documents += len(result.records)

        for record in result.records:
            classified = classify(
                record,
                default_kind=default_kind,
                default_code=options.default_code,
            )
            if classified.kind == "law":
                accumulator.norms.extend(
                    _law_from_record(record, code=classified.code, warnings=accumulator.warnings)
                )
            else:
                accumulator.practice.append(
                    _practice_from_record(
                        record,
                        secret=secret,
                        known_names=options.known_names,
                    )
                )

    if not accumulator.norms and not accumulator.practice:
        raise CorpusError("в выгрузке не нашлось ни одной нормы и ни одного судебного акта")

    if not basis.verified:
        accumulator.warnings.append(
            "основание использования не проверено: пользователь запустил импорт "
            "без документа. Корпус нельзя считать подтверждённым источником."
        )
    if not basis.allows_redistribution:
        accumulator.warnings.append(
            "основание не разрешает распространение: готовый корпус нельзя "
            "коммитить в git и публиковать, только локальное использование."
        )
    accumulator.warnings.append(
        "обезличивание практики выполнено автоматически; regex-детектор не "
        "гарантирует полноту, выборочная проверка человеком обязательна."
    )
    return accumulator


def _outputs(
    accumulator: _Accumulator,
    *,
    basis: LicenseBasis,
    generated_at: str,
    registry_edition: str,
    skip_registry: bool,
) -> _Built:
    norms, norm_duplicates = dedupe_norms(accumulator.norms)
    practice, practice_duplicates = dedupe_practice(accumulator.practice)
    duplicates = [*accumulator.duplicates, *norm_duplicates, *practice_duplicates]

    norms.sort(
        key=lambda item: (
            item.code,
            tuple(int(part) for part in item.article.replace(".", " ").split() if part.isdigit()),
            item.effective_from or date.min,
            item.record_id,
        )
    )
    practice.sort(key=lambda item: item.record_id)

    warnings = list(accumulator.warnings)
    training_allowed = basis.allows_ml_training
    if not training_allowed:
        warnings.append(
            "основание не разрешает обучение моделей: SFT/CPT-корпус не собран, "
            "остался только RAG-корпус."
        )

    if skip_registry:
        warnings.append("сборка реестра отключена ключом --skip-registry")
        registry = RegistryBuild(files={}, articles={})
    else:
        registry = build_registry(
            norms,
            edition=registry_edition,
            generated_at=generated_at,
        )
    warnings.extend(registry.warnings)

    outputs: dict[str, bytes] = {}
    outputs["rag/laws.jsonl"] = _jsonl([_norm_payload(item) for item in norms])
    outputs["rag/practice.jsonl"] = _jsonl([_practice_payload(item) for item in practice])

    if training_allowed:
        outputs["finetune/cpt_laws.jsonl"] = _jsonl(
            [
                {
                    "text": f"{item.code} РФ, ст. {item.article}. {item.title}\n{item.text}",
                    "meta": _norm_payload(item),
                }
                for item in norms
            ]
        )
        outputs["finetune/cpt_practice.jsonl"] = _jsonl(
            [{"text": item.text, "meta": _practice_payload(item)} for item in practice]
        )

    for name, content in registry.files.items():
        outputs[f"registry/{name}"] = content.encode("utf-8")

    provenance_rows: list[dict[str, Any]] = []
    for norm_item in norms:
        provenance_rows.append(
            {
                "kind": "law",
                "id": norm_item.record_id,
                "source": _provenance_dict(norm_item.provenance),
                "code": norm_item.code,
                "article": norm_item.article,
            }
        )
    for practice_item in practice:
        provenance_rows.append(
            {
                "kind": "practice",
                "id": practice_item.record_id,
                "source": _provenance_dict(practice_item.provenance),
                "case_kind": practice_item.case_kind,
            }
        )
    outputs["provenance.jsonl"] = _jsonl(provenance_rows)
    outputs["duplicates.jsonl"] = _jsonl(
        [
            {
                "kind": duplicate_item.kind,
                "kept": {
                    "file": duplicate_item.kept_source,
                    "locator": duplicate_item.kept_locator,
                },
                "dropped": {
                    "file": duplicate_item.dropped_source,
                    "locator": duplicate_item.dropped_locator,
                },
                "reason": duplicate_item.reason,
            }
            for duplicate_item in duplicates
        ]
    )

    counts = {
        "documents": accumulator.documents,
        "norms": len(norms),
        "practice": len(practice),
        "duplicates": len(duplicates),
        "practice_without_pii_tokens": sum(1 for item in practice if not item.pii_tokens),
        "warnings": len(warnings),
        "registry_articles": sum(registry.articles.values()),
    }
    for code in KNOWN_CODES:
        count = sum(1 for item in norms if item.code == code)
        if count:
            counts[f"code_{code}"] = count

    return _Built(
        outputs=outputs,
        counts=counts,
        registry=dict(registry.files),
        warnings=warnings,
        training_allowed=training_allowed,
        duplicates=duplicates,
        norms=norms,
        practice=practice,
    )


def _corpus_version(files: list[SourceFile], basis: LicenseBasis) -> str:
    payload = "|".join(
        [PIPELINE_VERSION, basis.document, *(f"{item.name}:{item.sha256}" for item in files)]
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def build_corpus(options: ImportOptions) -> ImportResult:
    """Собрать корпус в памяти, ничего не записывая."""
    if options.license_path is None:
        basis = unverified_basis(
            options.license_waiver, training=options.waiver_training
        )
    else:
        basis = load_license(options.license_path)
    require_machine_processing(basis)

    now = options.now or datetime.now(UTC)
    generated_at = now.replace(microsecond=0).isoformat()

    accumulator = _collect(options, basis=basis)
    built = _outputs(
        accumulator,
        basis=basis,
        generated_at=generated_at,
        registry_edition=options.registry_edition,
        skip_registry=options.skip_registry,
    )

    output_files: list[OutputFile] = []
    for name, content in sorted(built.outputs.items()):
        output_files.append(
            OutputFile(
                name=name,
                records=_count_lines(content) if name.endswith(".jsonl") else 0,
                sha256=hashlib.sha256(content).hexdigest(),
                size=len(content),
            )
        )

    manifest = CorpusManifest(
        corpus_version=_corpus_version(accumulator.files, basis),
        created_at=generated_at,
        license=basis.as_dict(),
        files=tuple(sorted(accumulator.files, key=lambda item: item.name)),
        counts=built.counts,
        codes=tuple(sorted({item.code for item in built.norms})),
        warnings=tuple(built.warnings),
        outputs=tuple(output_files),
        training_allowed=built.training_allowed,
    )

    if not options.dry_run:
        payloads = dict(built.outputs)
        payloads["manifest.json"] = (
            json.dumps(manifest.as_dict(), ensure_ascii=False, indent=2) + "\n"
        ).encode("utf-8")
        write_corpus(options.output_dir, payloads, overwrite=options.overwrite)
        if options.install_registry_dir is not None:
            install_registry(
                built.outputs,
                target=options.install_registry_dir,
                overwrite=options.overwrite_registry,
            )

    return ImportResult(
        manifest=manifest,
        norms=tuple(built.norms),
        practice=tuple(built.practice),
        duplicates=tuple(built.duplicates),
        registry=built.registry,
    )


def _count_lines(content: bytes) -> int:
    if not content:
        return 0
    return content.count(b"\n")


def write_corpus(
    output_dir: Path,
    files: Mapping[str, bytes],
    *,
    overwrite: bool,
) -> None:
    """Записать корпус целиком через временный каталог.

    Прямая запись в целевой каталог оставила бы половину файлов при
    сбое. Переименование каталога делает результат целым или никаким.
    """
    target = output_dir.resolve()
    if target.parent == target:
        raise CorpusError(f"нельзя писать корпус в корень диска: {target}")
    if target.exists() and any(target.iterdir()) and not overwrite:
        raise CorpusError(
            f"каталог {target} не пуст. Укажите другой --out "
            "или --overwrite, если старый корпус можно заменить."
        )

    staging = target.with_name(f".{target.name}.tmp-{os.getpid()}")
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)

    try:
        for name, content in files.items():
            path = staging / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        if target.exists():
            shutil.rmtree(target)
        os.replace(staging, target)
    except OSError:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        raise


def install_registry(
    outputs: Mapping[str, bytes],
    *,
    target: Path,
    overwrite: bool,
) -> None:
    """Скопировать реестр в каталог законодательства.

    Это отдельное явное действие: реестр влияет на проверку ссылок в
    проектах. Молча заменять действующие ``uk.json``/``upk.json`` нельзя.
    """
    registry = {
        name.split("/", 1)[1]: content
        for name, content in outputs.items()
        if name.startswith("registry/")
    }
    if not registry:
        raise CorpusError("в результате нет файлов реестра — устанавливать нечего")
    target.mkdir(parents=True, exist_ok=True)
    conflicts = [
        name
        for name, content in registry.items()
        if (target / name).exists() and (target / name).read_bytes() != content
    ]
    if conflicts and not overwrite:
        raise CorpusError(
            "в каталоге законодательства уже есть другие версии: "
            + ", ".join(sorted(conflicts))
            + ". Нужен --overwrite-registry после сверки."
        )
    for name, content in registry.items():
        path = target / name
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_bytes(content)
        os.replace(temporary, path)


def supported_formats() -> tuple[str, ...]:
    """Форматы, которые принимает импортёр (для справки CLI)."""
    return SUPPORTED_FORMATS
