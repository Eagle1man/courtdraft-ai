"""Детерминированный baseline v2 для связей событие / упоминание.

Расширяет v1 (совпадение суммы) признаками даты, редких маркеров и типа
события. Правило SAME:
  - сумма совпала, ИЛИ
  - дата + общий редкий маркер, ИЛИ
  - дата + одинаковый тип события и >=2 общих значимых слова.
Иначе DIFFERENT.
"""

from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

# Суммы: целая часть с пробелами/NBSP/тонкими пробелами, опционально копейки.
_AMOUNT_RE = re.compile(
    r"(?<!\d)"
    r"(\d{1,3}(?:[\s\u00A0\u202F\u2009]?\d{3})+|\d+)"
    r"([.,]\d{1,2})?"
    r"(?!\d)"
)

_DATE_RE = re.compile(r"\b(\d{2}\.\d{2}\.\d{4})\b")
# Редкие маркеры: <ФИОn>, номера квитанций/п/п.
_FIO_RE = re.compile(r"<ФИО\d*>", re.IGNORECASE)
_RECEIPT_RE = re.compile(
    r"(?:квитанци[яи]|п/п|№)\s*[N№]?\s*([A-Za-zА-Яа-я0-9/-]+)",
    re.IGNORECASE,
)

# Типы событий по ключевым словам. Порядок не важен - берём все совпавшие типы.
_EVENT_TYPES: dict[str, tuple[str, ...]] = {
    "payment": ("оплат", "уплат", "платеж", "платёж", "внес", "перечисл"),
    "refund": ("возврат", "вернул"),
    "hearing": ("заседан", "слушан"),
    "contract": ("договор", "контракт", "соглашен"),
}

# Стоп-слова для сравнения "значимых слов" - короткие и частые служебные.
_STOP_WORDS = {
    "и", "в", "во", "не", "на", "с", "со", "что", "как", "а", "то", "все", "она",
    "так", "его", "но", "да", "ты", "к", "у", "же", "вы", "за", "бы", "по", "ее",
    "мне", "было", "вот", "от", "меня", "еще", "нет", "о", "из", "ему", "теперь",
    "когда", "даже", "ну", "вдруг", "ли", "если", "уже", "или", "ни", "быть",
    "был", "него", "до", "вас", "нибудь", "опять", "уж", "вам", "ведь", "там",
    "потом", "себя", "ничего", "ей", "может", "они", "тут", "где", "есть", "надо",
    "ней", "для", "мы", "тебя", "их", "чем", "была", "сам", "чтоб", "без", "будто",
    "чего", "раз", "тоже", "себе", "под", "будет", "ж", "тогда", "кто", "этот",
    "того", "потому", "этого", "какой", "совсем", "ним", "здесь", "этом", "один",
    "почти", "мой", "тем", "чтобы", "нее", "сейчас", "были", "куда", "зачем", "всех",
    "никогда", "можно", "при", "наконец", "два", "об", "другой", "хоть", "после",
    "над", "больше", "тот", "через", "эти", "нас", "про", "всего", "них", "какая",
    "много", "разве", "три", "эту", "моя", "впрочем", "хорошо", "свою", "этой",
    "перед", "иногда", "лучше", "чуть", "том", "нельзя", "такой", "им", "более",
    "всегда", "конечно", "всю", "между", "это", "г", "года", "году", "руб", "рублей",
}
_WORD_RE = re.compile(r"[A-Za-zА-Яа-яЁё0-9]+", re.IGNORECASE)


@dataclass(frozen=True)
class LinkRow:
    case_id: str
    event_id: str
    mention_id: str
    expected: str  # SAME | DIFFERENT
    predicted: str  # SAME | DIFFERENT
    event_quote: str | None
    mention_quote: str | None
    event_amounts: set[str]
    mention_amounts: set[str]
    matched_rule: str  # amount | date+marker | date+type+words | none

    @property
    def correct(self) -> bool:
        return self.expected == self.predicted


def normalize_event_id(event_id: str) -> str:
    """Убрать префикс ev-, чтобы найти цитату в input-facts."""
    if event_id.startswith("ev-"):
        return event_id[3:]
    return event_id


def _is_inside_date(text: str, start: int, end: int) -> bool:
    """Проверить, попадает ли совпадение внутрь даты дд.мм.гггг."""
    # Расширяем окно и ищем дату, перекрывающую match.
    window_start = max(0, start - 10)
    window_end = min(len(text), end + 10)
    for dm in _DATE_RE.finditer(text, window_start, window_end):
        if dm.start() <= start and end <= dm.end():
            return True
    return False


def extract_amounts(text: str) -> set[str]:
    """Извлечь суммы: целые с 4+ цифрами или с копейками."""
    amounts: set[str] = set()
    for match in _AMOUNT_RE.finditer(text):
        if _is_inside_date(text, match.start(), match.end()):
            continue
        integer_part = match.group(1)
        decimal_part = match.group(2)
        digits_only = re.sub(r"[\s\u00A0\u202F\u2009]", "", integer_part)
        has_kopecks = decimal_part is not None
        if not has_kopecks and len(digits_only) < 4:
            continue

        normalized_decimal = ""
        if has_kopecks:
            normalized_decimal = "." + decimal_part[1:].ljust(2, "0")

        raw = digits_only + normalized_decimal
        try:
            value = Decimal(raw)
        except InvalidOperation:
            continue

        if has_kopecks:
            amounts.add(f"{value:.2f}")
        else:
            if value == value.to_integral():
                amounts.add(str(value.to_integral()))
            else:
                amounts.add(format(value.normalize(), "f"))
    return amounts


def extract_dates(text: str) -> set[str]:
    return set(_DATE_RE.findall(text))


def extract_rare_markers(text: str) -> set[str]:
    markers: set[str] = set()
    for m in _FIO_RE.finditer(text):
        markers.add(m.group(0).upper())
    for m in _RECEIPT_RE.finditer(text):
        # Нормализуем номер: только значимая часть, без пробелов.
        num = re.sub(r"\s+", "", m.group(1)).upper().strip(".,;:)")
        if len(num) >= 2:
            markers.add(f"№{num}")
    return markers


def extract_event_types(text: str) -> set[str]:
    low = text.lower()
    types: set[str] = set()
    for type_name, keywords in _EVENT_TYPES.items():
        if any(kw in low for kw in keywords):
            types.add(type_name)
    return types


def extract_significant_words(text: str) -> set[str]:
    words: set[str] = set()
    for m in _WORD_RE.finditer(text.lower()):
        w = m.group(0)
        # Отбрасываем короткие, чисто числовые и стоп-слова.
        if len(w) < 4:
            continue
        if w.isdigit():
            continue
        if w in _STOP_WORDS:
            continue
        words.add(w)
    return words


def predict_same(
    event_quote: str | None, mention_quote: str | None
) -> tuple[str, set[str], set[str], str]:
    """Предсказать SAME/DIFFERENT и вернуть правило, сработавшее первым."""
    eq = event_quote or ""
    mq = mention_quote or ""

    event_amounts = extract_amounts(eq)
    mention_amounts = extract_amounts(mq)
    if event_amounts & mention_amounts:
        return "SAME", event_amounts, mention_amounts, "amount"

    event_dates = extract_dates(eq)
    mention_dates = extract_dates(mq)
    common_dates = event_dates & mention_dates

    if common_dates:
        event_markers = extract_rare_markers(eq)
        mention_markers = extract_rare_markers(mq)
        if event_markers & mention_markers:
            return "SAME", event_amounts, mention_amounts, "date+marker"

        event_types = extract_event_types(eq)
        mention_types = extract_event_types(mq)
        if event_types & mention_types:
            event_words = extract_significant_words(eq)
            mention_words = extract_significant_words(mq)
            if len(event_words & mention_words) >= 2:
                return "SAME", event_amounts, mention_amounts, "date+type+words"

    return "DIFFERENT", event_amounts, mention_amounts, "none"


def expected_from_status(status: str) -> str:
    if status == "LINK_CONFIRMED":
        return "SAME"
    if status == "LINK_SEPARATE":
        return "DIFFERENT"
    raise ValueError(f"Неизвестный expected_status: {status!r}")


def load_facts(items_path: Path) -> dict[str, str]:
    data = json.loads(items_path.read_text(encoding="utf-8"))
    items = data.get("items", [])
    quotes: dict[str, str] = {}
    for item in items:
        item_id = item.get("item_id")
        quote = item.get("quote")
        if isinstance(item_id, str) and isinstance(quote, str):
            quotes[item_id] = quote
    return quotes


def load_links(links_path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line in links_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        rows.append(json.loads(line))
    return rows


def evaluate_case(case_dir: Path) -> list[LinkRow]:
    facts_path = case_dir / "input-facts.json"
    links_path = case_dir / "gold_links.jsonl"
    if not facts_path.exists() or not links_path.exists():
        return []

    quotes = load_facts(facts_path)
    rows: list[LinkRow] = []
    for raw in load_links(links_path):
        event_id = str(raw.get("event_id", ""))
        mention_id = str(raw.get("mention_id", ""))
        expected_status = str(raw.get("expected_status", ""))
        try:
            expected = expected_from_status(expected_status)
        except ValueError:
            continue

        event_quote = quotes.get(normalize_event_id(event_id))
        mention_quote = quotes.get(mention_id)
        predicted, event_amounts, mention_amounts, matched_rule = predict_same(
            event_quote, mention_quote
        )
        rows.append(
            LinkRow(
                case_id=case_dir.name,
                event_id=event_id,
                mention_id=mention_id,
                expected=expected,
                predicted=predicted,
                event_quote=event_quote,
                mention_quote=mention_quote,
                event_amounts=event_amounts,
                mention_amounts=mention_amounts,
                matched_rule=matched_rule,
            )
        )
    return rows


def evaluate_gold(gold_dir: Path) -> list[LinkRow]:
    rows: list[LinkRow] = []
    for case_dir in sorted(p for p in gold_dir.iterdir() if p.is_dir()):
        rows.extend(evaluate_case(case_dir))
    return rows


def confusion_matrix(rows: list[LinkRow]) -> dict[str, dict[str, int]]:
    labels = ["SAME", "DIFFERENT"]
    matrix: dict[str, dict[str, int]] = {label: dict.fromkeys(labels, 0) for label in labels}
    for row in rows:
        if row.expected in matrix and row.predicted in matrix[row.expected]:
            matrix[row.expected][row.predicted] += 1
    return matrix


def accuracy(rows: list[LinkRow]) -> float:
    if not rows:
        return 0.0
    return sum(1 for row in rows if row.correct) / len(rows)


def precision_recall_same(rows: list[LinkRow]) -> dict[str, float]:
    tp = sum(1 for r in rows if r.expected == "SAME" and r.predicted == "SAME")
    fp = sum(1 for r in rows if r.expected == "DIFFERENT" and r.predicted == "SAME")
    fn = sum(1 for r in rows if r.expected == "SAME" and r.predicted == "DIFFERENT")
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0
    return {"tp": tp, "fp": fp, "fn": fn, "precision": precision, "recall": recall, "f1": f1}


def build_report(rows: list[LinkRow], gold_dir: Path) -> dict[str, Any]:
    matrix = confusion_matrix(rows)
    pr = precision_recall_same(rows)
    errors = [
        {
            "case_id": row.case_id,
            "event_id": row.event_id,
            "mention_id": row.mention_id,
            "expected": row.expected,
            "predicted": row.predicted,
            "matched_rule": row.matched_rule,
            "event_amounts": sorted(row.event_amounts),
            "mention_amounts": sorted(row.mention_amounts),
            "event_quote": row.event_quote,
            "mention_quote": row.mention_quote,
        }
        for row in rows
        if not row.correct
    ]
    return {
        "gold_dir": str(gold_dir),
        "total": len(rows),
        "correct": sum(1 for row in rows if row.correct),
        "accuracy": accuracy(rows),
        "confusion_matrix": matrix,
        "same_metrics": pr,
        "errors": errors[:20],
        "errors_total": len(errors),
    }


def render_markdown(report: dict[str, Any]) -> str:
    matrix = report["confusion_matrix"]
    pr = report["same_metrics"]
    lines = [
        "# Link baseline v2",
        "",
        f"- gold_dir: `{report['gold_dir']}`",
        f"- total: {report['total']}",
        f"- correct: {report['correct']}",
        f"- accuracy: {report['accuracy']:.4f}",
        f"- SAME precision: {pr['precision']:.4f}",
        f"- SAME recall: {pr['recall']:.4f}",
        f"- SAME f1: {pr['f1']:.4f}",
        f"- errors_total: {report['errors_total']}",
        "",
        "## Confusion matrix",
        "",
        "| expected \\ predicted | SAME | DIFFERENT |",
        "|---|---:|---:|",
        f"| SAME | {matrix['SAME']['SAME']} | {matrix['SAME']['DIFFERENT']} |",
        f"| DIFFERENT | {matrix['DIFFERENT']['SAME']} | {matrix['DIFFERENT']['DIFFERENT']} |",
        "",
        "## Errors (up to 20)",
        "",
    ]
    errors = report["errors"]
    if not errors:
        lines.append("Ошибок нет.")
    else:
        for err in errors:
            lines.extend(
                [
                    f"### {err['case_id']} {err['event_id']} / {err['mention_id']}",
                    "",
                    f"- expected: {err['expected']}",
                    f"- predicted: {err['predicted']}",
                    f"- matched_rule: {err['matched_rule']}",
                    f"- event_amounts: {err['event_amounts']}",
                    f"- mention_amounts: {err['mention_amounts']}",
                    f"- event_quote: {err['event_quote']}",
                    f"- mention_quote: {err['mention_quote']}",
                    "",
                ]
            )
    return "\n".join(lines)


def write_report(report: dict[str, Any], out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (out_dir / "report.md").write_text(render_markdown(report), encoding="utf-8")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    repo_root = Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser(description="Deterministic link baseline v2")
    parser.add_argument(
        "--gold",
        type=Path,
        default=repo_root / "data" / "gold",
        help="Каталог gold-данных (default: <repo>/data/gold)",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=repo_root / "artifacts" / "link_baseline_v2",
        help="Каталог для report.json/report.md (default: <repo>/artifacts/link_baseline_v2)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    gold_dir = args.gold.resolve()
    out_dir = args.out.resolve()

    rows = evaluate_gold(gold_dir)
    report = build_report(rows, gold_dir)
    write_report(report, out_dir)

    pr = report["same_metrics"]
    print(
        f"total={report['total']} correct={report['correct']} "
        f"accuracy={report['accuracy']:.4f}"
    )
    print(
        f"same_precision={pr['precision']:.4f} "
        f"same_recall={pr['recall']:.4f} same_f1={pr['f1']:.4f}"
    )
    print(f"report_json={out_dir / 'report.json'}")
    print(f"report_md={out_dir / 'report.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
