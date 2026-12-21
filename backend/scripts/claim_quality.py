"""Метрика автозаполнения требований по реальным исковым документам.

Собирает EvidencePack из исковых документов целиком, извлекает требования
через app.drafting.requirements.extract_requirements и сравнивает найденные
денежные суммы с золотыми фактами дела.

Отчёт разделяет суммы на корзины, чтобы не смешивать требования с оплатами,
госпошлиной и агрегатами.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.agents.evidence_pack import EvidenceItem, EvidencePack  # noqa: E402
from app.drafting.requirements import extract_requirements  # noqa: E402

TARGET_FACT_TYPES = {"оплата", "задолженность", "ущерб"}
CLAIM_MARKERS = ("иск", "claim", "заявлен")
NON_CLAIM_MARKERS = ("возражен", "отзыв", "апелляц", "жалоб", "ходатайств")
# Документ режется на непересекающиеся части, чтобы не терять хвост.
MAX_DOC_CHARS = 12000

BUCKET_REQUIREMENTS = "требования"
BUCKET_DUTY = "госпошлина"
BUCKET_AGGREGATES = "агрегаты"
BUCKET_OTHER = "прочее"
BUCKETS = (BUCKET_REQUIREMENTS, BUCKET_DUTY, BUCKET_AGGREGATES, BUCKET_OTHER)


def claim_kopecks_total(claim) -> int | None:
    """Полная сумма требования в копейках."""
    if claim.amount is None:
        return None
    return int(round(float(claim.amount) * 100)) + int(claim.kopecks or 0)


def gold_amount_kopecks(amount: float | int) -> int:
    """Перевести золотую сумму в копейки."""
    return int(round(float(amount) * 100))


def is_claim_document(name: str) -> bool:
    """Проверяет, является ли файл исковым документом по имени."""
    lowered = name.lower()
    if any(marker in lowered for marker in NON_CLAIM_MARKERS):
        return False
    return any(marker in lowered for marker in CLAIM_MARKERS)


def find_claim_documents(gold_dir: Path, case_name: str) -> list[Path]:
    """Найти исковые txt-документы дела."""
    candidates: list[Path] = []
    source_dirs = [
        gold_dir / "source" / case_name,
        gold_dir / case_name / "source",
    ]
    seen: set[Path] = set()
    for source_dir in source_dirs:
        if not source_dir.is_dir():
            continue
        for path in sorted(source_dir.iterdir()):
            if not path.is_file() or path.suffix.lower() != ".txt":
                continue
            resolved = path.resolve()
            if resolved in seen:
                continue
            seen.add(resolved)
            if is_claim_document(path.name):
                candidates.append(path)
    return candidates


def split_document_text(text: str, max_chars: int = MAX_DOC_CHARS) -> list[str]:
    """Разбить длинный документ на непересекающиеся части."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    if len(normalized) <= max_chars:
        return [normalized] if normalized.strip() else []
    parts: list[str] = []
    for start in range(0, len(normalized), max_chars):
        chunk = normalized[start : start + max_chars]
        if chunk.strip():
            parts.append(chunk)
    return parts


def build_pack_from_claim_docs(claim_docs: list[Path]) -> EvidencePack:
    """Собрать EvidencePack из исковых документов целиком."""
    items: list[EvidenceItem] = []
    order = 0
    for doc in claim_docs:
        text = doc.read_text(encoding="utf-8", errors="replace")
        for part in split_document_text(text):
            items.append(
                EvidenceItem(
                    category="claims",
                    text=part,
                    source_document=doc.name,
                    source_type="иск",
                    order=order,
                )
            )
            order += 1
    return EvidencePack(items=items)


def load_gold_buckets(
    gold_case_dir: Path, claim_docs: list[Path]
) -> dict[str, list[int]]:
    """Эталонные суммы по корзинам: требование / пошлина / агрегат / прочее.

    Корзина определяется по контексту суммы в самом исковом документе, а не
    по цитате из gold: иначе «5000 руб.» без слова «взыскать» в цитате
    попадало бы в «прочее», хотя в документе это требование.
    """
    buckets: dict[str, list[int]] = {bucket: [] for bucket in BUCKETS}
    gold_path = gold_case_dir / "gold.jsonl"
    if not gold_path.exists():
        return buckets
    claim_ids = {doc.name for doc in claim_docs}
    claim_ids.update(doc.stem for doc in claim_docs)
    texts = [doc.read_text(encoding="utf-8", errors="replace") for doc in claim_docs]
    text_by_name = {doc.name: text for doc, text in zip(claim_docs, texts, strict=True)}
    text_by_stem = {doc.stem: text for doc, text in zip(claim_docs, texts, strict=True)}
    with gold_path.open(encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            row = json.loads(line)
            fact_type = row.get("fact_type")
            amount = row.get("amount")
            if fact_type not in TARGET_FACT_TYPES or amount is None:
                continue
            span = row.get("span") or {}
            source_id = str(span.get("source_id") or "")
            if source_id not in claim_ids:
                continue
            total = gold_amount_kopecks(amount)
            quote = str(span.get("quote") or "")
            text = (
                text_by_name.get(source_id)
                or text_by_stem.get(source_id)
                or "\n".join(texts)
            )
            buckets[_bucket_for_amount(total, quote, text)].append(total)
    return buckets


def _sentence_window(text: str, position: int, limit: int = 220) -> str:
    """Предложение вокруг позиции: без соседних строк про другие суммы."""
    start = max(text.rfind(".", 0, position), text.rfind("\n", 0, position))
    start = max(0, start + 1)
    ends = [value for value in (text.find(".", position), text.find("\n", position)) if value != -1]
    end = min(ends) + 1 if ends else len(text)
    window = text[start:end]
    if len(window) > limit:
        window = window[:limit]
    return window


def _bucket_for_amount(total: int, quote: str, text: str) -> str:
    whole = str(total // 100)
    variants = [whole, f"{int(whole):,}".replace(",", " ")]
    for variant in variants:
        pattern = rf"(?<![\d.,]){re.escape(variant)}(?![\d])"
        match = re.search(pattern, text)
        if match:
            return classify_quote(_sentence_window(text, match.start()))
    return classify_quote(quote)


def load_gold_target_kopecks(
    gold_case_dir: Path, claim_docs: list[Path]
) -> list[int]:
    """Все эталонные суммы (для обратной совместимости)."""
    buckets = load_gold_buckets(gold_case_dir, claim_docs)
    return [value for bucket in BUCKETS for value in buckets[bucket]]


def compute_metrics(gold_kopecks: list[int], claim_kopecks: list[int]) -> dict:
    """Посчитать recall/precision по мультимножествам сумм в копейках."""
    gold_counter = Counter(gold_kopecks)
    claim_counter = Counter(claim_kopecks)
    intersection = gold_counter & claim_counter
    matched = sum(intersection.values())

    gold_total = sum(gold_counter.values())
    claim_total = sum(claim_counter.values())
    recall = (matched / gold_total) if gold_total else 0.0
    precision = (matched / claim_total) if claim_total else 0.0
    return {
        "gold_total": gold_total,
        "claim_total": claim_total,
        "matched": matched,
        "recall": recall,
        "precision": precision,
    }


def _amount_variants(claim) -> list[str]:
    """Строковые варианты суммы для поиска цитаты в тексте документа."""
    if claim.amount is None:
        return []
    whole = int(claim.amount)
    kopecks = int(claim.kopecks or 0)
    variants = [str(whole), f"{whole:,}".replace(",", " "), f"{whole:,}".replace(",", "\u00a0")]
    if kopecks:
        variants.extend(
            [
                f"{whole},{kopecks:02d}",
                f"{whole}.{kopecks:02d}",
                f"{whole} руб. {kopecks:02d} коп",
            ]
        )
    return [v for v in variants if v]


def find_claim_quote(claim, doc_texts: dict[str, str]) -> str:
    """Найти строку документа, содержащую сумму требования."""
    text = doc_texts.get(claim.source, "")
    if not text:
        return claim.basis or ""

    variants = _amount_variants(claim)
    lines = [line.strip() for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    for line in lines:
        if not line:
            continue
        if any(variant in line for variant in variants):
            return line
    # Фолбэк: ищем подстрокой по целой части в нормализованном тексте.
    whole = str(int(claim.amount)) if claim.amount is not None else ""
    if whole:
        for line in lines:
            compact = line.replace("\u00a0", " ").replace(" ", "")
            if whole in compact:
                return line
    return claim.basis or ""


def classify_quote(quote: str) -> str:
    """Определить корзину по цитате/тексту требования."""
    lowered = (quote or "").lower()
    # Агрегаты проверяем раньше пошлины: в предложении «цена иска ...,
    # госпошлина ...» сумма относится к цене иска, а не к пошлине.
    if any(marker in lowered for marker in ("цена иска", "итого", "общая сумма", "всего")):
        return BUCKET_AGGREGATES
    if "пошлин" in lowered:
        return BUCKET_DUTY
    if any(marker in lowered for marker in ("взыск", "прошу", "требу", "взыскани")):
        return BUCKET_REQUIREMENTS
    return BUCKET_OTHER


def _empty_bucket() -> dict:
    return {"claim_total": 0, "matched": 0, "recall": 0.0, "precision": 0.0}


def amount_in_text(total: int, text: str) -> bool:
    """Есть ли сумма в тексте документа (с границами числа)."""
    whole = str(total // 100)
    variants = [whole, f"{int(whole):,}".replace(",", " ")]
    return any(
        re.search(rf"(?<![\d.,]){re.escape(variant)}(?![\d])", text)
        for variant in variants
    )


def evaluate_case(gold_dir: Path, gold_case_dir: Path) -> dict:
    """Посчитать метрики по одному делу с разбивкой на корзины."""
    case_name = gold_case_dir.name
    claim_docs = find_claim_documents(gold_dir, case_name)
    if not claim_docs:
        return {
            "case": case_name,
            "status": "skipped",
            "reason": "no_claim_docs",
            "claim_docs": [],
            "gold_total": 0,
            "claim_total": 0,
            "matched": 0,
            "recall": 0.0,
            "precision": 0.0,
            "excluded": 0,
            "buckets": {bucket: _empty_bucket() for bucket in BUCKETS},
        }

    gold_buckets = load_gold_buckets(gold_case_dir, claim_docs)
    gold_kopecks = [value for bucket in BUCKETS for value in gold_buckets[bucket]]
    if not gold_kopecks:
        return {
            "case": case_name,
            "status": "skipped",
            "reason": "no_gold_targets",
            "claim_docs": [doc.name for doc in claim_docs],
            "gold_total": 0,
            "claim_total": 0,
            "matched": 0,
            "recall": 0.0,
            "precision": 0.0,
            "excluded": 0,
            "buckets": {bucket: _empty_bucket() for bucket in BUCKETS},
        }

    pack = build_pack_from_claim_docs(claim_docs)
    doc_texts = {doc.name: doc.read_text(encoding="utf-8", errors="replace") for doc in claim_docs}
    money, _others, _unrecognised = extract_requirements(pack)

    bucket_claims: dict[str, list[int]] = {bucket: [] for bucket in BUCKETS}
    for claim in money:
        total = claim_kopecks_total(claim)
        if total is None:
            continue
        quote = find_claim_quote(claim, doc_texts)
        bucket = classify_quote(quote)
        bucket_claims[bucket].append(total)

    requirements_metrics = compute_metrics(
        gold_buckets[BUCKET_REQUIREMENTS], bucket_claims[BUCKET_REQUIREMENTS]
    )
    buckets_report: dict[str, dict] = {}
    for bucket in BUCKETS:
        if bucket == BUCKET_REQUIREMENTS:
            buckets_report[bucket] = {
                "gold_total": len(gold_buckets[bucket]),
                "claim_total": requirements_metrics["claim_total"],
                "matched": requirements_metrics["matched"],
                "recall": requirements_metrics["recall"],
                "precision": requirements_metrics["precision"],
            }
        else:
            metrics = compute_metrics(gold_buckets[bucket], bucket_claims[bucket])
            buckets_report[bucket] = {
                "gold_total": metrics["gold_total"],
                "claim_total": metrics["claim_total"],
                "matched": metrics["matched"],
                "recall": metrics["recall"],
                "precision": metrics["precision"],
            }

    excluded = sum(len(bucket_claims[b]) for b in BUCKETS if b != BUCKET_REQUIREMENTS)
    grounded = 0
    claims_with_amount = 0
    for claim in money:
        total = claim_kopecks_total(claim)
        if total is None:
            continue
        claims_with_amount += 1
        text = doc_texts.get(claim.source, "")
        if text and amount_in_text(total, text):
            grounded += 1
    return {
        "case": case_name,
        "status": "evaluated",
        "reason": "",
        "claim_docs": [doc.name for doc in claim_docs],
        **requirements_metrics,
        "excluded": excluded,
        "grounded": grounded,
        "claims_with_amount": claims_with_amount,
        "buckets": buckets_report,
    }


def collect_case_dirs(gold_dir: Path) -> list[Path]:
    """Найти директории дел с gold.jsonl."""
    cases: list[Path] = []
    for child in sorted(gold_dir.iterdir()):
        if child.is_dir() and (child / "gold.jsonl").exists():
            cases.append(child)
    return cases


def _sum_bucket(cases: list[dict], bucket: str, field: str) -> int:
    return sum(int(case.get("buckets", {}).get(bucket, {}).get(field, 0)) for case in cases)


def build_report(gold_dir: Path) -> dict:
    """Собрать отчёт по корпусу."""
    case_results = [evaluate_case(gold_dir, case_dir) for case_dir in collect_case_dirs(gold_dir)]
    evaluated = [case for case in case_results if case["status"] == "evaluated"]
    skipped = [case for case in case_results if case["status"] == "skipped"]

    gold_all = sum(case["gold_total"] for case in evaluated)
    req_gold = _sum_bucket(evaluated, BUCKET_REQUIREMENTS, "gold_total")
    req_claim_total = _sum_bucket(evaluated, BUCKET_REQUIREMENTS, "claim_total")
    req_matched = _sum_bucket(evaluated, BUCKET_REQUIREMENTS, "matched")
    recall = (req_matched / req_gold) if req_gold else 0.0
    precision = (req_matched / req_claim_total) if req_claim_total else 0.0
    excluded = sum(int(case.get("excluded", 0)) for case in evaluated)
    grounded = sum(int(case.get("grounded", 0)) for case in evaluated)
    claims_with_amount = sum(int(case.get("claims_with_amount", 0)) for case in evaluated)

    buckets: dict[str, dict] = {}
    for bucket in BUCKETS:
        claim_total = _sum_bucket(evaluated, bucket, "claim_total")
        matched = _sum_bucket(evaluated, bucket, "matched")
        gold_bucket = _sum_bucket(evaluated, bucket, "gold_total")
        buckets[bucket] = {
            "gold_total": gold_bucket,
            "claim_total": claim_total,
            "matched": matched,
            "recall": (matched / gold_bucket) if gold_bucket else 0.0,
            "precision": (matched / claim_total) if claim_total else 0.0,
        }

    return {
        "gold_dir": str(gold_dir),
        "cases": case_results,
        "totals": {
            "cases": len(case_results),
            "evaluated_cases": len(evaluated),
            "cases_with_claims": len(evaluated),
            "skipped_cases": len(skipped),
            "gold_total": req_gold,
            "gold_all": gold_all,
            "claim_total": req_claim_total,
            "matched": req_matched,
            "recall": recall,
            "precision": precision,
            "excluded": excluded,
            "grounded": grounded,
            "claims_with_amount": claims_with_amount,
            "grounded_precision": (
                grounded / claims_with_amount if claims_with_amount else 0.0
            ),
            "buckets": buckets,
        },
    }


def render_markdown(report: dict) -> str:
    """Сформировать Markdown-таблицу отчёта."""
    totals = report["totals"]
    lines = [
        "# Claim quality on Gold",
        "",
        f"Gold: `{report['gold_dir']}`",
        "",
        "## Требования (основная метрика)",
        "",
        (
            "| Case | Status | Gold | Req claims | Matched | Recall | "
            "Precision | Excluded | Claim docs |"
        ),
        "|---|---|---:|---:|---:|---:|---:|---:|---|",
    ]
    for case in report["cases"]:
        row = dict(case)
        row["claim_docs"] = ", ".join(case.get("claim_docs", [])).replace("|", "/")
        lines.append(
            "| {case} | {status} | {gold_total} | {claim_total} | {matched} | "
            "{recall:.2%} | {precision:.2%} | {excluded} | {claim_docs} |".format(**row)
        )
    lines.extend(
        [
            "",
            (
                "**Totals (requirements):** cases={cases}, evaluated={evaluated_cases}, "
                "skipped={skipped_cases}, gold={gold_total}, claims={claim_total}, "
                "matched={matched}, recall={recall:.2%}, precision={precision:.2%}, "
                "excluded={excluded}, grounded={grounded}/{claims_with_amount} "
                "({grounded_precision:.2%})"
            ).format(**totals),
            "",
            "## Корзины",
            "",
            "| Bucket | Claims | Matched | Recall | Precision |",
            "|---|---:|---:|---:|---:|",
        ]
    )
    for bucket in BUCKETS:
        b = totals.get("buckets", {}).get(bucket, _empty_bucket())
        lines.append(
            f"| {bucket} | {b['claim_total']} | {b['matched']} | "
            f"{b['recall']:.2%} | {b['precision']:.2%} |"
        )
    lines.append("")
    return "\n".join(lines)


def parse_args() -> argparse.Namespace:
    """Разобрать аргументы CLI."""
    repo = Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser(
        description="Метрика автозаполнения требований по исковым документам Gold"
    )
    parser.add_argument("--gold", type=Path, default=repo / "data" / "gold")
    parser.add_argument("--out", type=Path, default=repo / "artifacts" / "claim_quality")
    return parser.parse_args()


def main() -> int:
    """Точка входа CLI."""
    args = parse_args()
    report = build_report(args.gold)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (args.out / "report.md").write_text(render_markdown(report), encoding="utf-8")
    totals = report["totals"]
    buckets = totals.get("buckets", {})
    print(
        (
            "requirements recall={recall:.2%} precision={precision:.2%} matched={matched} "
            "gold={gold_total} claims={claim_total} excluded={excluded} "
            "cases={evaluated_cases} skipped={skipped_cases}"
        ).format(**totals)
    )
    for bucket in BUCKETS:
        b = buckets.get(bucket, _empty_bucket())
        print(
            f"  {bucket}: claims={b['claim_total']} matched={b['matched']} "
            f"recall={b['recall']:.2%} precision={b['precision']:.2%}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
