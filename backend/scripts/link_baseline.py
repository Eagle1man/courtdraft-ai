"""Детерминированный baseline для связей «одно событие / разные».

Сравнивает событие и упоминание по денежным суммам в цитатах: если есть
хотя бы одна общая сумма — SAME, иначе DIFFERENT. Нужен как точка отсчёта
для модели, а не как готовое решение.
"""

from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

# Число: группы цифр с пробелами/NBSP/тонкими пробелами, опционально копейки.
_AMOUNT_RE = re.compile(
    r"(?<!\d)"
    r"(\d{1,3}(?:[\s\u00A0\u202F\u2009]?\d{3})+|\d+)"
    r"([.,]\d{1,2})?"
    r"(?!\d)"
)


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

    @property
    def correct(self) -> bool:
        return self.expected == self.predicted


def normalize_event_id(event_id: str) -> str:
    """Убирает префикс ev-, чтобы найти цитату в input-facts."""
    if event_id.startswith("ev-"):
        return event_id[3:]
    return event_id


def extract_amounts(text: str) -> set[str]:
    """Извлекает суммы: числа с копейками или с 4+ цифрами.

    Возвращает канонические строки для сравнения. Копейки сохраняются,
    чтобы 1000.00 и 1000.50 не склеивались.
    """
    amounts: set[str] = set()
    for match in _AMOUNT_RE.finditer(text):
        integer_part = match.group(1)
        decimal_part = match.group(2)
        digits_only = re.sub(r"[\s\u00A0\u202F\u2009]", "", integer_part)
        has_kopecks = decimal_part is not None
        if not has_kopecks and len(digits_only) < 4:
            continue

        normalized_decimal = ""
        if has_kopecks:
            # decimal_part включает разделитель, например ",35"
            normalized_decimal = "." + decimal_part[1:].ljust(2, "0")

        raw = digits_only + normalized_decimal
        try:
            value = Decimal(raw)
        except InvalidOperation:
            continue

        if has_kopecks:
            amounts.add(f"{value:.2f}")
        else:
            # Целое число без копеек: канонизируем без дробной части.
            if value == value.to_integral():
                amounts.add(str(value.to_integral()))
            else:
                amounts.add(format(value.normalize(), "f"))
    return amounts


def predict_same(
    event_quote: str | None, mention_quote: str | None
) -> tuple[str, set[str], set[str]]:
    """Предсказывает SAME/DIFFERENT по пересечению сумм."""
    event_amounts = extract_amounts(event_quote or "")
    mention_amounts = extract_amounts(mention_quote or "")
    predicted = "SAME" if event_amounts & mention_amounts else "DIFFERENT"
    return predicted, event_amounts, mention_amounts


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
            # Неизвестный статус — пропускаем, чтобы не гадать.
            continue

        event_quote = quotes.get(normalize_event_id(event_id))
        mention_quote = quotes.get(mention_id)
        predicted, event_amounts, mention_amounts = predict_same(event_quote, mention_quote)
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


def build_report(rows: list[LinkRow], gold_dir: Path) -> dict[str, Any]:
    matrix = confusion_matrix(rows)
    errors = [
        {
            "case_id": row.case_id,
            "event_id": row.event_id,
            "mention_id": row.mention_id,
            "expected": row.expected,
            "predicted": row.predicted,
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
        "errors": errors[:20],
        "errors_total": len(errors),
    }


def render_markdown(report: dict[str, Any]) -> str:
    matrix = report["confusion_matrix"]
    lines = [
        "# Link baseline",
        "",
        f"- gold_dir: `{report['gold_dir']}`",
        f"- total: {report['total']}",
        f"- correct: {report['correct']}",
        f"- accuracy: {report['accuracy']:.4f}",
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
    parser = argparse.ArgumentParser(description="Deterministic link baseline by amount overlap")
    parser.add_argument(
        "--gold",
        type=Path,
        default=repo_root / "data" / "gold",
        help="Каталог gold-данных (default: <repo>/data/gold)",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=repo_root / "artifacts" / "link_baseline",
        help="Каталог для report.json/report.md (default: <repo>/artifacts/link_baseline)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    gold_dir = args.gold.resolve()
    out_dir = args.out.resolve()

    rows = evaluate_gold(gold_dir)
    report = build_report(rows, gold_dir)
    write_report(report, out_dir)

    print(f"total={report['total']} correct={report['correct']} accuracy={report['accuracy']:.4f}")
    print(f"report_json={out_dir / 'report.json'}")
    print(f"report_md={out_dir / 'report.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
