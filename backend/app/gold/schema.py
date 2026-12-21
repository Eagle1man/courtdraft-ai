"""Схема gold-набора: строки разметки, вывод статусов К1–К4, лист «Дела».

Правила вывода взяты из протокола v2, раздел 2, и намеренно не оставляют
места «на усмотрение»: разметчик заполняет счётчики ошибок, а статусы
считаются. Если он всё же прислал готовый статус, он сверяется с выводом.

Почему так. Два разметчика, считающих статусы «в голове», расходятся не
только по существу, но и по арифметике; тогда kappa меряет аккуратность
счёта, а не согласие по праву. Счётчики первичны, статусы производны.

Ошибка в файле не «чинится»: `read_annotations` собирает все проблемы и
падает с их списком. Молчаливая правка данных разметки превратила бы
посчитанную kappa в фикцию.
"""

from __future__ import annotations

import csv
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path

DOC_TYPES: dict[str, str] = {
    "claim": "исковое заявление",
    "response": "отзыв",
    "protocol": "протокол судебного заседания",
    "decision": "решение",
}

CRITERIA: tuple[str, ...] = ("K1", "K2", "K3", "K4")

CRITERIA_TITLES: dict[str, str] = {
    "K1": "Факты (нет выдумок)",
    "K2": "Цитаты",
    "K3": "Полнота",
    "K4": "Правовые утверждения без опоры",
}

DISAGREEMENT_TYPES: tuple[str, ...] = (
    "неточность рубрики",
    "внимание",
    "экспертное несогласие",
    "двойная ошибка",
)

# Порядок колонок фиксирован: файл разметки открывают в Excel/ЛибреОфисе,
# и перестановка колонок между версиями шаблона ломает уже сданные листы.
ANNOTATION_FIELDS: tuple[str, ...] = (
    "case_id",
    "doc_id",
    "doc_type",
    "annotator_id",
    "err_f1",
    "err_f2",
    "err_f3",
    "citations_checked",
    "citations_false",
    "citations_scope",
    "missing_required",
    "missing_optional",
    "unsupported_claims",
    "blocking_total",
    "comment",
    "K1",
    "K2",
    "K3",
    "K4",
    "accepted_without_edits",
)

GOLD_FIELDS: tuple[str, ...] = ANNOTATION_FIELDS + ("disagreement_type", "arbiter_note")

CASE_FIELDS: tuple[str, ...] = (
    "case_id",
    "court",
    "case_number",
    "claim_registered",
    "decision_date",
    "downloaded_at",
    "claim_amount",
    "docs_present",
    "general_rules",
    "not_reversed",
    "kit_verified",
    "source_url",
    "notes",
)

REQUIRED_DOCS = tuple(DOC_TYPES)

CLAIM_MIN = 300_000
CLAIM_MAX = 10_000_000


class GoldFormatError(ValueError):
    """Файл разметки не соответствует протоколу. Проблемы — в `problems`."""

    def __init__(self, problems: Sequence[str]) -> None:
        self.problems = list(problems)
        super().__init__(
            "файл разметки не соответствует протоколу:\n  - " + "\n  - ".join(self.problems)
        )


class EmptySheet(GoldFormatError):  # noqa: N818 — публичное имя сохранено для совместимости
    """Файл корректен по колонкам, но в нём нет строк.

    Это не ошибка формата: только что созданный шаблон пуст по определению.
    Отдельный тип нужен, чтобы проверка не пугала человека «ОШИБКА» на
    заготовке, которую он ещё не заполнял, — и при этом не пропускала
    пустой файл там, где строки обязаны быть (оценка, согласие).
    """


def derive_statuses(
    *,
    err_f1: int,
    err_f2: int,
    citations_false: int,
    missing_required: int,
    missing_optional: int,
    unsupported_claims: int,
    blocking_total: int,
) -> dict[str, int]:
    """Статусы К1–К4 и «принят без правок» строго по правилам протокола v2.

    К1 = 0 при любой Ф1/Ф2; Ф3 статус не роняет (уходит в комментарий).
    К2 = 0 при любом нарушении Ц2.1–Ц2.3; Ц2.4 (применимость) — значимая,
    статус не роняет, но считается отдельно в `citations_scope`.
    К3 = 0 при пропуске обязательного элемента или двух желательных.
    К4 = 0 при более чем трёх утверждениях без опоры.
    «Принят без правок» требует всех четырёх статусов И нуля блокирующих:
    блокирующая ошибка вне К1–К4 (например, подпись неуполномоченного лица)
    документ не проходит, даже когда все критерии формально «1».
    """
    k1 = int(err_f1 == 0 and err_f2 == 0)
    k2 = int(citations_false == 0)
    k3 = int(missing_required == 0 and missing_optional < 2)
    k4 = int(unsupported_claims <= 3)
    accepted = int(k1 and k2 and k3 and k4 and blocking_total == 0)
    return {"K1": k1, "K2": k2, "K3": k3, "K4": k4, "accepted_without_edits": accepted}


@dataclass(frozen=True)
class Annotation:
    """Одна размеченная строка: документ глазами одного разметчика."""

    case_id: str
    doc_id: str
    doc_type: str
    annotator_id: str
    err_f1: int = 0
    err_f2: int = 0
    err_f3: int = 0
    citations_checked: int = 0
    citations_false: int = 0
    citations_scope: int = 0
    missing_required: int = 0
    missing_optional: int = 0
    unsupported_claims: int = 0
    blocking_total: int = 0
    comment: str = ""
    K1: int | None = None
    K2: int | None = None
    K3: int | None = None
    K4: int | None = None
    accepted_without_edits: int | None = None
    disagreement_type: str = ""
    arbiter_note: str = ""
    source_line: int = field(default=0, compare=False)

    def statuses(self) -> dict[str, int]:
        """Статусы, выведенные из счётчиков (не из колонок файла)."""
        return derive_statuses(
            err_f1=self.err_f1,
            err_f2=self.err_f2,
            citations_false=self.citations_false,
            missing_required=self.missing_required,
            missing_optional=self.missing_optional,
            unsupported_claims=self.unsupported_claims,
            blocking_total=self.blocking_total,
        )

    def declared_statuses(self) -> dict[str, int | None]:
        """Статусы как они записаны в файле (пустая колонка = не задана)."""
        return {
            "K1": self.K1,
            "K2": self.K2,
            "K3": self.K3,
            "K4": self.K4,
            "accepted_without_edits": self.accepted_without_edits,
        }

    def with_derived(self) -> Annotation:
        """Копия с заполненными статусами — для расчётов и отчётов."""
        statuses = self.statuses()
        return replace(
            self,
            K1=statuses["K1"],
            K2=statuses["K2"],
            K3=statuses["K3"],
            K4=statuses["K4"],
            accepted_without_edits=statuses["accepted_without_edits"],
        )

    def as_row(self) -> dict[str, str]:
        row = {
            "case_id": self.case_id,
            "doc_id": self.doc_id,
            "doc_type": self.doc_type,
            "annotator_id": self.annotator_id,
            "err_f1": self.err_f1,
            "err_f2": self.err_f2,
            "err_f3": self.err_f3,
            "citations_checked": self.citations_checked,
            "citations_false": self.citations_false,
            "citations_scope": self.citations_scope,
            "missing_required": self.missing_required,
            "missing_optional": self.missing_optional,
            "unsupported_claims": self.unsupported_claims,
            "blocking_total": self.blocking_total,
            "comment": self.comment,
        }
        row.update(self.statuses())
        row["disagreement_type"] = self.disagreement_type
        row["arbiter_note"] = self.arbiter_note
        return {k: str(v) for k, v in row.items()}

    def criteria(self) -> dict[str, int]:
        statuses = self.statuses()
        return {c: statuses[c] for c in CRITERIA}


@dataclass(frozen=True)
class CaseRecord:
    """Строка листа «Дела»: карточка КАД и результат скрининга."""

    case_id: str
    court: str = ""
    case_number: str = ""
    claim_registered: str = ""
    decision_date: str = ""
    downloaded_at: str = ""
    claim_amount: str = ""
    docs_present: str = ""
    general_rules: str = ""
    not_reversed: str = ""
    kit_verified: str = ""
    source_url: str = ""
    notes: str = ""
    source_line: int = field(default=0, compare=False)

    def docs(self) -> set[str]:
        return {d.strip() for d in self.docs_present.replace(";", ",").split(",") if d.strip()}

    def amount(self) -> float | None:
        raw = self.claim_amount.replace(" ", "").replace("\u00a0", "").replace(",", ".")
        if not raw:
            return None
        try:
            return float(raw)
        except ValueError:
            return None


def _prepare_csv(path: Path) -> str:
    text = path.read_text(encoding="utf-8-sig")
    return text


def _int_cell(
    raw: Mapping[str, str], name: str, line: int, problems: list[str], *, required: bool = True
) -> int:
    value = (raw.get(name) or "").strip()
    if not value:
        if required:
            problems.append(f"строка {line}: пустая обязательная колонка {name}")
        return 0
    try:
        number = int(value)
    except ValueError:
        problems.append(f"строка {line}: {name}={value!r} — не целое число")
        return 0
    if number < 0:
        problems.append(f"строка {line}: {name}={number} — отрицательное значение")
        return 0
    return number


def _opt_int_cell(raw: Mapping[str, str], name: str, line: int, problems: list[str]) -> int | None:
    value = (raw.get(name) or "").strip()
    if not value:
        return None
    try:
        number = int(value)
    except ValueError:
        problems.append(f"строка {line}: {name}={value!r} — не целое число")
        return None
    if number not in (0, 1):
        problems.append(f"строка {line}: {name}={number} — ожидалось 0 или 1")
        return None
    return number


def read_annotations(path: str | Path, *, gold: bool = False) -> list[Annotation]:
    """Прочитать лист разметки (или золота) и проверить его по протоколу."""
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(path)

    problems: list[str] = []
    rows: list[Annotation] = []
    reader = csv.DictReader(_prepare_csv(path).splitlines())
    header = tuple(reader.fieldnames or ())
    expected = GOLD_FIELDS if gold else ANNOTATION_FIELDS
    missing_cols = [c for c in expected if c not in header]
    if missing_cols:
        raise GoldFormatError([f"в файле нет колонок: {', '.join(missing_cols)}"])

    seen: set[tuple[str, str]] = set()
    for line, raw in enumerate(reader, start=2):
        case_id = (raw.get("case_id") or "").strip()
        doc_id = (raw.get("doc_id") or "").strip()
        doc_type = (raw.get("doc_type") or "").strip().lower()
        annotator_id = (raw.get("annotator_id") or "").strip()

        if not case_id:
            problems.append(f"строка {line}: пустой case_id")
        if not doc_id:
            problems.append(f"строка {line}: пустой doc_id")
        if not annotator_id:
            problems.append(f"строка {line}: пустой annotator_id")
        if doc_type not in DOC_TYPES:
            problems.append(
                f"строка {line}: doc_type={doc_type!r}, допустимо: {', '.join(DOC_TYPES)}"
            )
        if doc_id and (doc_id, annotator_id) in seen:
            problems.append(f"строка {line}: документ {doc_id} уже размечен {annotator_id}")
        seen.add((doc_id, annotator_id))

        row = Annotation(
            case_id=case_id,
            doc_id=doc_id,
            doc_type=doc_type,
            annotator_id=annotator_id,
            err_f1=_int_cell(raw, "err_f1", line, problems),
            err_f2=_int_cell(raw, "err_f2", line, problems),
            err_f3=_int_cell(raw, "err_f3", line, problems),
            citations_checked=_int_cell(raw, "citations_checked", line, problems),
            citations_false=_int_cell(raw, "citations_false", line, problems),
            citations_scope=_int_cell(raw, "citations_scope", line, problems),
            missing_required=_int_cell(raw, "missing_required", line, problems),
            missing_optional=_int_cell(raw, "missing_optional", line, problems),
            unsupported_claims=_int_cell(raw, "unsupported_claims", line, problems),
            blocking_total=_int_cell(raw, "blocking_total", line, problems),
            comment=(raw.get("comment") or "").strip(),
            K1=_opt_int_cell(raw, "K1", line, problems),
            K2=_opt_int_cell(raw, "K2", line, problems),
            K3=_opt_int_cell(raw, "K3", line, problems),
            K4=_opt_int_cell(raw, "K4", line, problems),
            accepted_without_edits=_opt_int_cell(raw, "accepted_without_edits", line, problems),
            disagreement_type=(raw.get("disagreement_type") or "").strip() if gold else "",
            arbiter_note=(raw.get("arbiter_note") or "").strip() if gold else "",
            source_line=line,
        )

        if row.citations_false > row.citations_checked:
            problems.append(
                f"строка {line}: citations_false={row.citations_false} больше "
                f"citations_checked={row.citations_checked}"
            )
        known_blocking = row.err_f1 + row.err_f2 + row.citations_false + row.missing_required
        if row.blocking_total < known_blocking:
            problems.append(
                f"строка {line}: blocking_total={row.blocking_total} меньше суммы известных "
                f"блокирующих ошибок ({known_blocking} = Ф1+Ф2+ложные цитаты+пропуски)"
            )
        if gold and row.disagreement_type and row.disagreement_type not in DISAGREEMENT_TYPES:
            problems.append(
                f"строка {line}: disagreement_type={row.disagreement_type!r}, допустимо: "
                + ", ".join(DISAGREEMENT_TYPES)
            )

        derived = row.statuses()
        for name, declared in row.declared_statuses().items():
            if declared is not None and declared != derived[name]:
                problems.append(
                    f"строка {line}: {name}={declared}, а по правилам протокола выходит "
                    f"{derived[name]} (счётчики ошибок не сходятся со статусом)"
                )
        rows.append(row)

    if not rows:
        raise EmptySheet(["в файле нет строк разметки"])
    if problems:
        raise GoldFormatError(problems)
    return rows


def read_cases(path: str | Path) -> list[CaseRecord]:
    """Прочитать лист «Дела» и проверить условия включения (протокол, п. 1.3)."""
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(path)

    problems: list[str] = []
    cases: list[CaseRecord] = []
    reader = csv.DictReader(_prepare_csv(path).splitlines())
    header = tuple(reader.fieldnames or ())
    missing_cols = [c for c in CASE_FIELDS if c not in header]
    if missing_cols:
        raise GoldFormatError([f"в листе «Дела» нет колонок: {', '.join(missing_cols)}"])

    seen: set[str] = set()
    for line, raw in enumerate(reader, start=2):
        case_id = (raw.get("case_id") or "").strip()
        if not case_id:
            problems.append(f"строка {line}: пустой case_id")
        if case_id in seen:
            problems.append(f"строка {line}: дело {case_id} уже есть в листе")
        seen.add(case_id)
        record = CaseRecord(
            case_id=case_id,
            **{name: (raw.get(name) or "").strip() for name in CASE_FIELDS[1:]},
            source_line=line,
        )
        problems.extend(validate_case_inclusion(record))
        cases.append(record)

    if not cases:
        raise EmptySheet(["в листе «Дела» нет строк"])
    if problems:
        raise GoldFormatError(problems)
    return cases


def validate_case_inclusion(case: CaseRecord) -> list[str]:
    """Проверить условия включения дела в выборку. Пустой список = включено.

    Проверка нужна не для красоты: подбор дел «по удобству» — запретная
    практика (протокол, п. 7), а единственный способ её поймать — сделать
    критерии машинно-проверяемыми до начала разметки.
    """
    problems: list[str] = []
    marker = f"дело {case.case_id or '?'} (строка {case.source_line})"

    if case.kit_verified.strip().lower() not in ("да", "yes", "1", "true"):
        problems.append(f"{marker}: комплект не проверен вручную (kit_verified != да)")
    missing_docs = sorted(set(REQUIRED_DOCS) - case.docs())
    if missing_docs:
        problems.append(f"{marker}: нет документов комплекта: {', '.join(missing_docs)}")

    if case.general_rules.strip().lower() in ("нет", "no", "0", "false"):
        problems.append(f"{marker}: упрощённое производство (ст. 227 АПК) — не включается")
    if case.not_reversed.strip().lower() in ("нет", "no", "0", "false"):
        problems.append(f"{marker}: решение отменено вышестоящей инстанцией")

    amount = case.amount()
    if amount is None:
        problems.append(f"{marker}: не указана сумма иска")
    elif not (CLAIM_MIN <= amount <= CLAIM_MAX):
        problems.append(
            f"{marker}: сумма иска {amount:,.0f} вне диапазона "
            f"{CLAIM_MIN:,}–{CLAIM_MAX:,} руб."
        )
    return problems


def write_template(
    path: str | Path,
    fields: Sequence[str],
    rows: Iterable[Mapping[str, object]] = (),
) -> Path:
    """Записать шаблон листа. utf-8-sig — чтобы Excel не ломал кириллицу."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(fields), extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k, "") for k in fields})
    return path
