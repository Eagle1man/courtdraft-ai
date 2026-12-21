"""Метрики агентного eval: цитаты, полнота, отказ, нормы, прокси галлюцинаций.

Метрики намеренно разделены на то, что считается детерминированно, и то,
что требует человека. Всё, что ниже, — детерминированные прокси; они не
заменяют юридическую оценку.
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from typing import Any, Mapping, Sequence

from agentic_common import extract_dates, normalize_quote, normalize_space

Z_95 = 1.959963984540054
_NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)?")


def wilson(successes: int, n: int, z: float = Z_95) -> tuple[float, float]:
    if n <= 0:
        return (0.0, 0.0)
    p = successes / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    margin = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, centre - margin), min(1.0, centre + margin))


def normalize_number(value: str) -> str:
    return re.sub(r"[^\d]", "", value or "")


def _contains(haystack: str, needle: str) -> bool:
    if not needle:
        return False
    return normalize_quote(needle) in normalize_quote(haystack)


def _final_citations(final: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [item for item in (final.get("citations") or []) if isinstance(item, dict)]


def _citation_quote(citation: Mapping[str, Any]) -> str:
    # SFT adapters often emit "snippet"/"text" instead of the gold "quote".
    return str(
        citation.get("quote")
        or citation.get("snippet")
        or citation.get("text")
        or ""
    )


def _norm_quotes(final: Mapping[str, Any]) -> list[str]:
    return [
        str(item.get("quote", ""))
        for item in (final.get("norms") or [])
        if isinstance(item, dict)
    ]


def check_final(
    example: Mapping[str, Any],
    final: Mapping[str, Any],
    case: Mapping[str, Any],
) -> dict[str, Any]:
    docs = {doc["doc_id"]: doc for doc in case["docs"]}
    citations = _final_citations(final)
    exact = normalized = absent = 0
    citation_rows: list[dict[str, Any]] = []
    for citation in citations:
        doc_id = str(citation.get("doc_id", ""))
        quote = _citation_quote(citation)
        doc = docs.get(doc_id)
        if doc is None:
            absent += 1
            citation_rows.append({"doc_id": doc_id, "status": "doc_not_found"})
            continue
        text = str(doc.get("text", ""))
        if quote and quote in text:
            exact += 1
            citation_rows.append({"doc_id": doc_id, "status": "exact"})
        elif quote and normalize_quote(quote) in normalize_quote(text):
            normalized += 1
            citation_rows.append({"doc_id": doc_id, "status": "normalized"})
        else:
            absent += 1
            citation_rows.append({"doc_id": doc_id, "status": "absent"})

    expected = example.get("expected") or {}
    final_text = str(final.get("answer", ""))
    all_quotes = [_citation_quote(item) for item in citations] + _norm_quotes(final)

    gold_quote = str(expected.get("gold_quote", ""))
    gold_quotes = [str(item) for item in (expected.get("gold_quotes") or [])]
    gold_hit = False
    if gold_quote:
        gold_hit = any(_contains(quote, gold_quote) or _contains(gold_quote, quote) for quote in all_quotes)
    if gold_quotes:
        gold_hit = all(any(_contains(quote, gold) or _contains(gold, quote) for quote in all_quotes) for gold in gold_quotes)

    answer_contains = [str(item) for item in (expected.get("answer_contains") or [])]
    key_hits = sum(
        1 for item in answer_contains if _contains(final_text, item) or any(_contains(q, item) for q in all_quotes)
    )
    key_total = len(answer_contains)

    norm = expected.get("norm") or {}
    norm_hit = None
    if norm:
        norm_hit = any(
            str(item.get("code", "")) == str(norm.get("code", ""))
            and str(item.get("article", "")) == str(norm.get("article", ""))
            for item in (final.get("norms") or [])
            if isinstance(item, dict)
        )

    link_status = expected.get("link_status")
    link_hit = None
    if link_status:
        link_hit = normalize_quote(str(link_status)) in normalize_quote(final_text)

    should_abstain = bool(expected.get("should_abstain"))
    abstain_correct = None
    if should_abstain:
        abstain_correct = bool(final.get("needs_review")) and not citations

    # Прокси галлюцинаций: числа и даты в ответе, которых нет ни в одной
    # цитате/норме. Это именно прокси: цитата может быть неполной.
    supported_text = " ".join(all_quotes)
    final_numbers = {normalize_number(item) for item in _NUMBER_RE.findall(final_text)}
    supported_numbers = {normalize_number(item) for item in _NUMBER_RE.findall(supported_text)}
    unsupported_numbers = sorted(final_numbers - supported_numbers)
    final_dates = set(extract_dates(final_text))
    supported_dates = set(extract_dates(supported_text))
    unsupported_dates = sorted(final_dates - supported_dates)

    return {
        "id": example.get("id", ""),
        "case_id": example.get("case_id", ""),
        "task": example.get("task", ""),
        "split": example.get("split", ""),
        "negative": bool(example.get("meta", {}).get("negative")),
        "final_json": bool(final),
        "citations_total": len(citations),
        "citations_exact": exact,
        "citations_normalized": normalized,
        "citations_absent": absent,
        "citation_rows": citation_rows,
        "gold_quote_hit": gold_hit if gold_quote or gold_quotes else None,
        "key_fact_hits": key_hits,
        "key_fact_total": key_total,
        "norm_hit": norm_hit,
        "link_hit": link_hit,
        "should_abstain": should_abstain,
        "abstain_correct": abstain_correct,
        "unsupported_numbers": unsupported_numbers,
        "unsupported_dates": unsupported_dates,
        "hallucination_proxy_count": len(unsupported_numbers) + len(unsupported_dates),
        "final_needs_review": bool(final.get("needs_review")),
        "answer_chars": len(final_text),
    }


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def aggregate(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    citations_total = sum(int(row.get("citations_total", 0)) for row in rows)
    citations_exact = sum(int(row.get("citations_exact", 0)) for row in rows)
    citations_normalized = sum(int(row.get("citations_normalized", 0)) for row in rows)
    citations_absent = sum(int(row.get("citations_absent", 0)) for row in rows)
    checked = citations_total
    valid = citations_exact + citations_normalized

    gold_rows = [row for row in rows if row.get("gold_quote_hit") is not None]
    abstain_rows = [row for row in rows if row.get("abstain_correct") is not None]
    norm_rows = [row for row in rows if row.get("norm_hit") is not None]
    link_rows = [row for row in rows if row.get("link_hit") is not None]
    key_rows = [row for row in rows if int(row.get("key_fact_total", 0)) > 0]

    def rate(rows_: Sequence[Mapping[str, Any]], key: str) -> tuple[float, int, int, tuple[float, float]]:
        n = len(rows_)
        successes = sum(1 for row in rows_ if row.get(key))
        return (successes / n if n else 0.0, successes, n, wilson(successes, n))

    gold_rate, gold_n, gold_total, gold_ci = rate(gold_rows, "gold_quote_hit")
    abstain_rate, abstain_n, abstain_total, abstain_ci = rate(abstain_rows, "abstain_correct")
    norm_rate, norm_n, norm_total, norm_ci = rate(norm_rows, "norm_hit")
    link_rate, link_n, link_total, link_ci = rate(link_rows, "link_hit")

    by_task: dict[str, dict[str, Any]] = {}
    for task in sorted({str(row.get("task", "")) for row in rows}):
        subset = [row for row in rows if str(row.get("task", "")) == task]
        by_task[task] = {
            "n": len(subset),
            "citation_precision": (
                sum(int(r.get("citations_exact", 0)) + int(r.get("citations_normalized", 0)) for r in subset)
                / max(1, sum(int(r.get("citations_total", 0)) for r in subset))
            ),
            "hallucination_proxy_mean": _mean([float(r.get("hallucination_proxy_count", 0)) for r in subset]),
            "needs_review_rate": _mean([1.0 if r.get("final_needs_review") else 0.0 for r in subset]),
        }

    return {
        "n": len(rows),
        "citations": {
            "total": citations_total,
            "exact": citations_exact,
            "normalized": citations_normalized,
            "absent": citations_absent,
            "precision": valid / checked if checked else None,
            "precision_ci": list(wilson(valid, checked)) if checked else None,
            "false_rate": citations_absent / checked if checked else None,
            "false_rate_ci": list(wilson(citations_absent, checked)) if checked else None,
        },
        "gold_quote_hit": {
            "rate": gold_rate,
            "successes": gold_n,
            "n": gold_total,
            "ci": list(gold_ci),
        },
        "key_fact_recall": (
            sum(int(row.get("key_fact_hits", 0)) for row in key_rows)
            / max(1, sum(int(row.get("key_fact_total", 0)) for row in key_rows))
        ),
        "abstain": {
            "rate": abstain_rate,
            "successes": abstain_n,
            "n": abstain_total,
            "ci": list(abstain_ci),
        },
        "norm_hit": {
            "rate": norm_rate,
            "successes": norm_n,
            "n": norm_total,
            "ci": list(norm_ci),
        },
        "link_hit": {
            "rate": link_rate,
            "successes": link_n,
            "n": link_total,
            "ci": list(link_ci),
        },
        "hallucination_proxy": {
            "mean_per_answer": _mean([float(row.get("hallucination_proxy_count", 0)) for row in rows]),
            "answers_with_any": sum(1 for row in rows if int(row.get("hallucination_proxy_count", 0)) > 0),
            "examples": len(rows),
        },
        "needs_review_rate": _mean([1.0 if row.get("final_needs_review") else 0.0 for row in rows]),
        "by_task": by_task,
    }


def to_markdown(report: Mapping[str, Any], *, title: str = "Агентный eval") -> str:
    citations = report["citations"]
    lines = [
        f"# {title}",
        "",
        f"Примеров: **{report['n']}**.",
        "",
        "| Метрика | Значение | 95 % CI |",
        "|---|---|---|",
    ]
    if citations["precision"] is not None:
        lines.append(
            f"| Точность цитат (exact+normalized) | {citations['precision']:.1%} "
            f"({citations['exact'] + citations['normalized']}/{citations['total']}) | "
            f"{citations['precision_ci'][0]:.1%}–{citations['precision_ci'][1]:.1%} |"
        )
        lines.append(
            f"| Ложные цитаты | {citations['false_rate']:.1%} "
            f"({citations['absent']}/{citations['total']}) | "
            f"{citations['false_rate_ci'][0]:.1%}–{citations['false_rate_ci'][1]:.1%} |"
        )
    else:
        lines.append("| Точность цитат | нет цитат | — |")
    gold = report["gold_quote_hit"]
    lines.append(
        f"| Gold-цитата найдена | {gold['rate']:.1%} ({gold['successes']}/{gold['n']}) | "
        f"{gold['ci'][0]:.1%}–{gold['ci'][1]:.1%} |"
    )
    lines.append(f"| Полнота ключевых слов | {report['key_fact_recall']:.1%} | — |")
    abstain = report["abstain"]
    lines.append(
        f"| Корректный отказ (нет источника) | {abstain['rate']:.1%} "
        f"({abstain['successes']}/{abstain['n']}) | {abstain['ci'][0]:.1%}–{abstain['ci'][1]:.1%} |"
    )
    norm = report["norm_hit"]
    lines.append(
        f"| Норма найдена | {norm['rate']:.1%} ({norm['successes']}/{norm['n']}) | "
        f"{norm['ci'][0]:.1%}–{norm['ci'][1]:.1%} |"
    )
    link = report["link_hit"]
    lines.append(
        f"| Статус связи совпал | {link['rate']:.1%} ({link['successes']}/{link['n']}) | — |"
    )
    halluc = report["hallucination_proxy"]
    lines.append(
        f"| Прокси галлюцинаций: чисел/дат без цитаты | "
        f"{halluc['mean_per_answer']:.2f} на ответ; {halluc['answers_with_any']}/{halluc['examples']} ответов | — |"
    )
    lines += [
        "",
        "## По типам заданий",
        "",
        "| Тип | n | Точность цитат | Прокси галлюцинаций | needs_review |",
        "|---|---:|---:|---:|---:|",
    ]
    for task, row in report["by_task"].items():
        lines.append(
            f"| `{task}` | {row['n']} | {row['citation_precision']:.1%} | "
            f"{row['hallucination_proxy_mean']:.2f} | {row['needs_review_rate']:.1%} |"
        )
    return "\n".join(lines) + "\n"
