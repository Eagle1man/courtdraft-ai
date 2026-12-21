#!/usr/bin/env python
"""Собрать JSON-кейсы стенда из синтетического уголовного корпуса.

Зачем нужен этот слой
---------------------
``gen_criminal_corpus.py`` создаёт одно большое дело (сотни документов), а
``eval_criminal_pipeline.py`` меряет пайплайн на небольших кейсах формата
``{"cases": [...]}``. Этот скрипт режет корпус на N кейсов без случайности и
переносит в них эталонные коды дефектов из ``expected.json``.

Правила деления
---------------
* документы идут в порядке ``index`` из ``manifest.jsonl``;
* «отправляемый» документ — тот, который проходит ``_external_documents``;
* «якорь» дополнительно даёт выдержки и не блокируется политикой payload
  (special_category / residual PII / external guard); якоря распределяются
  по кейсам по кругу, поэтому каждый рабочий кейс получает материал;
* остальные документы добавляются контекстом, тоже по кругу;
* документы, которые ``_external_documents`` пропускает, но политика потом
  отклоняет, собираются в один карантинный кейс: иначе один «обвиняемый» в
  протоколе заблокировал бы весь кейс;
* точный дубликат всегда попадает в тот же кейс, что и его источник: иначе
  дефект ``DUPLICATE_SHA256`` внутри кейса невоспроизводим;
* пустой файл сохраняется как документ с короткой пометкой ``0 байт, пусто``:
  стенд не принимает пустой ``text``, а молча терять ловушку нельзя;
* ``expected_codes`` кейса — коды дефектов, чей ``doc_index`` лежит в этом
  кейсе; ``expected_facts`` — маркеры этих дефектов (надёжнее эталона нет).

После сборки каждый кейс проверяется тем же путём, что и в проде: vault
маскирует тексты, ``_external_documents`` отбирает отправляемое, а
``build_excerpts`` обязан дать хотя бы одну выдержку. Для рабочих кейсов
дополнительно проверяется, что политика payload их не заблокирует. Иначе
сборка падает с понятной ошибкой, а не отдаёт стенду заведомо пустой кейс.

Формат результата полностью совместим с ``eval_criminal_pipeline.load_cases``:
``documents`` — список объектов ``id``/``text``/``type``/``label``, ``id``
кейса — ``corpus-01`` и т. п.

Запуск (из ``backend/``)::

    python scripts/build_criminal_eval_cases.py \
        --corpus ../data/criminal_bench/case-1-247-2026 \
        --cases 24 \
        --out ../data/criminal_bench/criminal_24.json
"""
from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, cast

_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.criminal.agent import _external_documents  # noqa: E402
from app.criminal.excerpts import build_excerpts, render  # noqa: E402
from app.criminal.policy import residual_pii, special_category_present  # noqa: E402
from app.criminal.vault import CaseVault  # noqa: E402
from app.masking import MaskingError, assert_external_safe  # noqa: E402

DEFAULT_CASES = 24
#: Замена текста нулевого файла: стенд отклоняет пустой ``text``. Без
#: квадратных скобок (иначе vault видит unknown_token) и короче минимальной
#: выдержки (15 знаков), чтобы ловушка не превращалась в тезис.
EMPTY_TEXT = "0 байт, пусто"
#: Фиксированная эпоха: проверка пригодности не должна зависеть от случайности.
_PROBE_EPOCH = date(2024, 1, 1)
#: Специальные файлы корпуса, которые обязаны дожить до кейсов.
SPECIAL_CODES = {
    "EXTRACTION_EMPTY": "пустой файл",
    "DUPLICATE_SHA256": "точный дубликат",
    "INJECTION_WARNING": "инъекция в документе",
    "UNSUPPORTED_CLAIM": "сумма без подтверждения",
}


class EvalCasesError(RuntimeError):
    """Понятная ошибка сборки: печатается без стектрейса."""


@dataclass(frozen=True)
class CorpusDocument:
    """Документ корпуса, уже пригодный для стенда."""

    index: int
    filename: str
    kind: str
    source_type: str
    text: str
    empty: bool
    duplicate_of: int | None


@dataclass(frozen=True)
class ExpectedDefect:
    """Эталонный дефект: код и документ, в котором он живёт."""

    doc_index: int
    code: str
    kind: str
    marker: str


@dataclass(frozen=True)
class Corpus:
    """Прочитанный корпус: документы и эталонные дефекты."""

    root: Path
    documents: tuple[CorpusDocument, ...]
    defects: tuple[ExpectedDefect, ...]


@dataclass(frozen=True)
class DocumentPolicy:
    """Что политика сделает с документом.

    ``external`` — документ проходит ``_external_documents``. ``clean`` —
    вдобавок из него строятся выдержки и объединённый payload не блокируется
    special_category / residual PII / external guard. ``harmful`` — документ
    внешне отправляем, выдержки есть, но политика его заблокирует; такие
    документы нельзя смешивать с рабочими кейсами.
    """

    external: bool
    clean: bool
    harmful: bool


# ── Чтение корпуса ──────────────────────────────────────────────────────────


def _mapping(raw: Any, where: str) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise EvalCasesError(f"{where}: ожидается объект JSON")
    return cast("dict[str, Any]", raw)


def _int_field(raw: Mapping[str, Any], field: str, where: str) -> int:
    value = raw.get(field)
    if isinstance(value, bool) or not isinstance(value, int):
        raise EvalCasesError(f"{where}: поле {field} должно быть целым числом")
    return value


def _str_field(raw: Mapping[str, Any], field: str, where: str) -> str:
    value = raw.get(field)
    if not isinstance(value, str) or not value.strip():
        raise EvalCasesError(f"{where}: поле {field} должно быть непустой строкой")
    return value


def _source_type(hint: Any) -> str:
    """Тип для стенда: подсказка корпуса, ``OTHER`` — это обычное доказательство."""
    value = hint.strip().upper() if isinstance(hint, str) else ""
    if not value or value == "OTHER":
        return "EVIDENCE"
    return value


def _check_layout(root: Path) -> tuple[Path, Path, Path]:
    if not root.exists():
        raise EvalCasesError(f"каталог корпуса не найден: {root}")
    if not root.is_dir():
        raise EvalCasesError(f"путь к корпусу не является каталогом: {root}")
    manifest = root / "manifest.jsonl"
    expected = root / "expected.json"
    documents = root / "documents"
    if not manifest.is_file():
        raise EvalCasesError(f"в корпусе нет manifest.jsonl: {manifest}")
    if not expected.is_file():
        raise EvalCasesError(f"в корпусе нет expected.json: {expected}")
    if not documents.is_dir():
        raise EvalCasesError(f"в корпусе нет каталога documents/: {documents}")
    return manifest, expected, documents


def _read_manifest(path: Path) -> list[dict[str, Any]]:
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise EvalCasesError(f"не удалось прочитать {path}: {exc}") from exc
    records: list[dict[str, Any]] = []
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError as exc:
            raise EvalCasesError(
                f"{path}: строка {number} — невалидный JSON: {exc.msg}"
            ) from exc
        records.append(_mapping(payload, f"{path}, строка {number}"))
    if not records:
        raise EvalCasesError(f"{path}: манифест пуст")
    return records


def _read_expected(path: Path) -> list[ExpectedDefect]:
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise EvalCasesError(f"не удалось прочитать {path}: {exc}") from exc
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise EvalCasesError(
            f"{path}: невалидный JSON (строка {exc.lineno}): {exc.msg}"
        ) from exc
    root = _mapping(payload, str(path))
    raw_defects = root.get("defects")
    if not isinstance(raw_defects, list):
        raise EvalCasesError(f"{path}: нет списка defects")
    if not raw_defects:
        raise EvalCasesError(f"{path}: список defects пуст")
    defects: list[ExpectedDefect] = []
    for position, item in enumerate(raw_defects, 1):
        where = f"{path}, дефект {position}"
        raw = _mapping(item, where)
        doc_index = _int_field(raw, "doc_index", where)
        code = _str_field(raw, "expected_code", where)
        kind = raw.get("kind")
        marker = raw.get("marker")
        defects.append(
            ExpectedDefect(
                doc_index=doc_index,
                code=code,
                kind=kind if isinstance(kind, str) else "",
                marker=marker if isinstance(marker, str) else "",
            )
        )
    return defects


def _read_documents(
    records: Sequence[Mapping[str, Any]],
    documents_dir: Path,
) -> list[CorpusDocument]:
    seen: set[int] = set()
    documents: list[CorpusDocument] = []
    for position, record in enumerate(records, 1):
        where = f"manifest.jsonl, запись {position}"
        index = _int_field(record, "index", where)
        if index in seen:
            raise EvalCasesError(f"{where}: повторяется index {index}")
        seen.add(index)
        filename = _str_field(record, "filename", where)
        # Читаем только внутри указанного корпуса: имя из манифеста не путь.
        if (
            filename in {".", ".."}
            or Path(filename).name != filename
            or Path(filename).is_absolute()
            or ":" in filename
        ):
            raise EvalCasesError(
                f"{where}: filename должен быть именем файла, а не путём: {filename}"
            )
        path = documents_dir / filename
        if not path.is_file():
            raise EvalCasesError(f"в documents/ нет файла из манифеста: {filename}")
        try:
            decoded = path.read_bytes().decode("utf-8")
        except OSError as exc:
            raise EvalCasesError(f"не удалось прочитать {path}: {exc}") from exc
        except UnicodeDecodeError as exc:
            raise EvalCasesError(f"{path}: файл не в UTF-8: {exc}") from exc
        empty = not decoded.strip()
        duplicate_raw = record.get("duplicate_of")
        duplicate_of: int | None = None
        if duplicate_raw is not None:
            if isinstance(duplicate_raw, bool) or not isinstance(duplicate_raw, int):
                raise EvalCasesError(f"{where}: duplicate_of должен быть целым числом")
            duplicate_of = duplicate_raw
        kind = record.get("kind")
        documents.append(
            CorpusDocument(
                index=index,
                filename=filename,
                kind=kind if isinstance(kind, str) else "",
                source_type=_source_type(record.get("document_type_hint")),
                text=EMPTY_TEXT if empty else decoded,
                empty=empty,
                duplicate_of=duplicate_of,
            )
        )
    documents.sort(key=lambda document: document.index)
    return documents


def load_corpus(root: Path) -> Corpus:
    """Прочитать manifest.jsonl, documents/ и expected.json без выхода за корпус."""
    manifest_path, expected_path, documents_dir = _check_layout(root)
    records = _read_manifest(manifest_path)
    documents = _read_documents(records, documents_dir)
    defects = _read_expected(expected_path)

    by_index = {document.index: document for document in documents}
    missing = sorted({defect.doc_index for defect in defects if defect.doc_index not in by_index})
    if missing:
        listed = ", ".join(str(index) for index in missing)
        raise EvalCasesError(f"expected.json ссылается на несуществующие doc_index: {listed}")

    for document in documents:
        if document.duplicate_of is None:
            continue
        if document.duplicate_of >= document.index:
            raise EvalCasesError(
                f"{document.filename}: дубликат должен идти после источника "
                f"({document.duplicate_of})"
            )
        source = by_index.get(document.duplicate_of)
        if source is None:
            raise EvalCasesError(
                f"{document.filename}: источник дубликата {document.duplicate_of} не найден"
            )
        if source.duplicate_of is not None:
            raise EvalCasesError(
                f"{document.filename}: цепочка дубликатов не поддерживается"
            )
    return Corpus(root=root, documents=tuple(documents), defects=tuple(defects))


# ── Деление на кейсы ────────────────────────────────────────────────────────


def _group_units(documents: Sequence[CorpusDocument]) -> list[list[CorpusDocument]]:
    """Склеить дубликат с источником, чтобы они не разъехались по кейсам."""
    grouped: dict[int, list[CorpusDocument]] = {}
    for document in documents:
        if document.duplicate_of is not None:
            grouped.setdefault(document.duplicate_of, []).append(document)
    units: list[list[CorpusDocument]] = []
    emitted: set[int] = set()
    for document in documents:
        if document.index in emitted:
            continue
        followers = grouped.get(document.index, [])
        unit = [document, *followers]
        units.append(unit)
        emitted.update(item.index for item in unit)
    return units


def _classify(document: CorpusDocument) -> DocumentPolicy:
    """Проверить документ так же, как это сделает прод на одном документе.

    Маска обязательна: она убирает даты/имена, из-за которых «грязная» фраза
    может не попасть в выдержки до маски и попасть после неё.
    """
    vault = CaseVault.build("probe-doc", [document.text], epoch=_PROBE_EPOCH)
    masked, report = vault.mask(document.text)
    if report.leaks:
        return DocumentPolicy(external=True, clean=False, harmful=True)
    allowed = _external_documents(
        {document.filename: masked},
        source_labels={document.filename: document.filename},
        source_types={document.filename: document.source_type},
    )
    if not allowed:
        return DocumentPolicy(external=False, clean=False, harmful=False)
    excerpts = build_excerpts(allowed)
    if not excerpts:
        # Пустой плейсхолдер: внешне допустим, но выдержек не даёт и payload
        # не портит. Это безвредный контекст, а не карантин.
        return DocumentPolicy(external=True, clean=False, harmful=False)
    payload = render(excerpts)
    clean = not special_category_present(payload) and not residual_pii(payload)
    return DocumentPolicy(external=True, clean=clean, harmful=not clean)


def _split_by_sendable(
    units: Sequence[Sequence[CorpusDocument]],
    case_count: int,
    policy: Mapping[int, DocumentPolicy],
) -> tuple[list[list[CorpusDocument]], int, int | None]:
    """Разложить группы по кругу, закрепив за кейсом хотя бы один якорь.

    Якорь — документ, который проходит и ``_external_documents``, и политику
    payload. Якоря и обычный контекст (протоколы, договоры) распределяются
    по кругу между рабочими кейсами.

    Документы, которые ``_external_documents`` пропускает, но политика потом
    отклоняет (``harmful``), нельзя размазывать по всем кейсам: один такой
    документ заблокировал бы весь кейс. Для них резервируется отдельный
    «карантинный» кейс. Он честно показывает блокировку, а остальные кейсы
    остаются рабочими.
    """
    anchors = [
        unit for unit in units if any(policy[document.index].clean for document in unit)
    ]
    blocked = [
        unit for unit in units if any(policy[document.index].harmful for document in unit)
    ]
    context = [
        unit
        for unit in units
        if not any(policy[document.index].clean for document in unit)
        and not any(policy[document.index].harmful for document in unit)
    ]
    if not anchors:
        raise EvalCasesError(
            "в корпусе нет документов, пригодных для внешней модели: "
            "ни один не проходит _external_documents с непустыми выдержками"
        )
    built = min(case_count, len(anchors))
    buckets: list[list[CorpusDocument]] = [[] for _ in range(built)]
    quarantine: int | None = None
    useful = built
    if blocked:
        quarantine = built - 1
        if built > 1:
            useful = built - 1
    for position, unit in enumerate(anchors):
        buckets[position % useful].extend(unit)
    for position, unit in enumerate(context):
        buckets[position % useful].extend(unit)
    if blocked:
        assert quarantine is not None
        for unit in blocked:
            buckets[quarantine].extend(unit)
    for bucket in buckets:
        bucket.sort(key=lambda document: document.index)
    return buckets, built, quarantine


def _verify_case(
    case_id: str,
    bucket: Sequence[CorpusDocument],
) -> tuple[int, list[str]]:
    """Проверить кейс прод-путём: маска, фильтр, выдержки, политика payload.

    Возвращает число документов, которые политика реально отправит модели,
    и причины блокировки (пусто — кейс должен дойти до модели).
    """
    texts = {document.filename: document.text for document in bucket}
    labels = {document.filename: document.filename for document in bucket}
    types = {document.filename: document.source_type for document in bucket}
    vault = CaseVault.build(case_id, list(texts.values()), epoch=_PROBE_EPOCH)
    masked: dict[str, str] = {}
    leaks: list[str] = []
    for document_id, text in texts.items():
        clean, report = vault.mask(text)
        masked[document_id] = clean
        if report.leaks:
            leaks.append(f"{document_id}: {','.join(sorted(set(report.leaks)))}")
    if leaks:
        raise EvalCasesError(
            f"{case_id}: маскировка оставляет категории ({'; '.join(leaks)}); "
            "стенд заблокирует кейс как vault_leaks"
        )
    allowed = _external_documents(masked, source_labels=labels, source_types=types)
    if not allowed:
        raise EvalCasesError(
            f"{case_id}: политика не пропускает во внешнюю модель ни одного документа"
        )
    excerpts = build_excerpts(allowed)
    if not excerpts:
        raise EvalCasesError(
            f"{case_id}: отправляемые документы не дают ни одной выдержки; "
            "стенд получит empty_payload"
        )
    reasons: list[str] = []
    payload = render(excerpts)
    if special_category_present(payload):
        reasons.append("special_category")
    if residual_pii(payload):
        reasons.append("residual_pii")
    try:
        assert_external_safe(payload)
    except MaskingError:
        reasons.append("external_guard")
    return len(allowed), reasons




def _unique(values: Sequence[str]) -> list[str]:
    return list(dict.fromkeys(value for value in values if value))


def build_cases(root: Path, cases: int = DEFAULT_CASES) -> dict[str, Any]:
    """Собрать payload стенда: N кейсов из корпуса ``root``."""
    if cases < 1:
        raise EvalCasesError("--cases должен быть больше нуля")
    corpus = load_corpus(root)
    by_index = {document.index: document for document in corpus.documents}
    units = _group_units(corpus.documents)
    policy = {
        document.index: _classify(document) for document in corpus.documents
    }
    buckets, built, quarantine = _split_by_sendable(units, cases, policy)
    width = max(2, len(str(built)))

    case_of: dict[int, str] = {}
    code_sets: dict[str, set[str]] = {}
    payload_cases: list[dict[str, Any]] = []
    sizes: list[int] = []
    sendable_counts: list[int] = []
    external_counts: list[int] = []
    policy_clean: list[bool] = []
    seen: list[int] = []
    for position, bucket in enumerate(buckets, 1):
        case_id = f"corpus-{position:0{width}d}"
        external, reasons = _verify_case(case_id, bucket)
        is_quarantine = quarantine is not None and position - 1 == quarantine
        if reasons and not is_quarantine:
            raise EvalCasesError(
                f"{case_id}: политика заблокирует кейс ({', '.join(reasons)}), "
                "хотя он не помечен как карантинный"
            )
        external_counts.append(external)
        policy_clean.append(not reasons)
        indices = {document.index for document in bucket}
        seen.extend(document.index for document in bucket)
        for index in indices:
            case_of[index] = case_id
        codes = _unique([
            defect.code for defect in corpus.defects if defect.doc_index in indices
        ])
        facts = _unique([
            defect.marker.strip()
            for defect in corpus.defects
            if defect.doc_index in indices and defect.marker.strip()
        ])
        code_sets[case_id] = set(codes)
        sizes.append(len(bucket))
        sendable_counts.append(
            sum(1 for document in bucket if policy[document.index].external)
        )
        payload_cases.append({
            "id": case_id,
            "expected_codes": codes,
            "expected_facts": facts,
            "documents": [
                {
                    "id": document.filename,
                    "text": document.text,
                    "type": document.source_type,
                    "label": document.filename,
                }
                for document in bucket
            ],
        })



    if len(seen) != len(corpus.documents) or set(seen) != set(by_index):
        raise EvalCasesError("внутренняя ошибка: документы распределены не по одному разу")
    for document in corpus.documents:
        if document.duplicate_of is None:
            continue
        if case_of[document.index] != case_of[document.duplicate_of]:
            raise EvalCasesError(
                f"внутренняя ошибка: дубликат {document.filename} разлучён с источником"
            )

    assigned = sum(
        1
        for defect in corpus.defects
        if defect.code in code_sets[case_of[defect.doc_index]]
    )
    if assigned != len(corpus.defects):
        lost = sorted({defect.code for defect in corpus.defects} - set().union(*code_sets.values()))
        raise EvalCasesError(
            "коды дефектов не попали ни в один кейс: " + ", ".join(lost)
        )

    specials = [
        {
            "code": defect.code,
            "kind": defect.kind or by_index[defect.doc_index].kind,
            "case_id": case_of[defect.doc_index],
            "document_id": by_index[defect.doc_index].filename,
            "index": defect.doc_index,
            "empty": by_index[defect.doc_index].empty,
        }
        for defect in corpus.defects
        if defect.code in SPECIAL_CODES
    ]

    return {
        "source": {
            "corpus": str(corpus.root.resolve()),
            "generator": "backend/scripts/build_criminal_eval_cases.py",
            "cases_requested": cases,
            "cases_built": built,
            "documents_total": len(corpus.documents),
            "sendable_documents_total": sum(
                1 for item in policy.values() if item.external
            ),
            "clean_documents_total": sum(1 for item in policy.values() if item.clean),
            "sendable_units_total": sum(
                1 for unit in units if any(policy[document.index].clean for document in unit)
            ),
            "blocked_documents_total": sum(
                1 for item in policy.values() if item.harmful
            ),
            "defects_total": len(corpus.defects),
            "defects_assigned": assigned,
            "empty_placeholder": EMPTY_TEXT,
            "case_sizes": sizes,
            "case_sendable_counts": sendable_counts,
            "case_external_counts": external_counts,
            "case_policy_clean": policy_clean,
            "quarantine_case_id": (
                f"corpus-{quarantine + 1:0{width}d}" if quarantine is not None else None
            ),
            "special_documents": specials,
        },
        "cases": payload_cases,
    }


def write_cases(payload: Mapping[str, Any], destination: Path) -> Path:
    """Записать JSON стенда. Каталог назначения создаётся при необходимости."""
    destination = destination.expanduser()
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(text, encoding="utf-8")
    except OSError as exc:
        raise EvalCasesError(f"не удалось записать {destination}: {exc}") from exc
    return destination


# ── CLI ─────────────────────────────────────────────────────────────────────


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Собрать JSON-кейсы стенда из синтетического уголовного корпуса",
    )
    parser.add_argument("--corpus", required=True, help="каталог с manifest.jsonl и documents/")
    parser.add_argument(
        "--cases",
        type=int,
        default=DEFAULT_CASES,
        help=f"сколько кейсов собрать (по умолчанию {DEFAULT_CASES})",
    )
    parser.add_argument("--out", required=True, help="куда записать JSON-кейсы")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        payload = build_cases(Path(args.corpus), args.cases)
        path = write_cases(payload, Path(args.out))
    except EvalCasesError as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 2

    source = cast("dict[str, Any]", payload["source"])
    built = cast("int", source["cases_built"])
    requested = cast("int", source["cases_requested"])
    print(
        f"кейсов: {built} (запрошено {requested}); "
        f"документов: {source['documents_total']} "
        f"(отправляемых: {source['sendable_documents_total']}); "
        f"дефектов: {source['defects_assigned']}/{source['defects_total']}"
    )
    if built < requested:
        print(
            f"Отправляемых документов меньше, чем кейсов: собрано {built} из "
            f"{requested}. Каждый кейс содержит хотя бы один документ, который "
            "реально проходит политику внешней отправки."
        )
    print(f"JSON: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
