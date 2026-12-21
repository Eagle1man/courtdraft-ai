"""Eval-харнесс для DR Tulu 2.

Читает eval JSONL, прогоняет руки через абстракцию generate(messages)->str,
считает метрики и пишет eval/results.json и eval/results.md.
"""

from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Protocol

try:
    from .drtulu_parser import ParsedResponse, parse_response, validate_tool_call
    from .webterminal import WebTerminal, WebTerminalError
except ImportError:
    from drtulu_parser import ParsedResponse, parse_response, validate_tool_call
    from webterminal import WebTerminal, WebTerminalError

try:
    from . import metrics_v15 as _metrics_v15
    from . import v15_variants as _v15_variants
except ImportError:
    try:
        import metrics_v15 as _metrics_v15  # type: ignore[no-redef]
        import v15_variants as _v15_variants  # type: ignore[no-redef]
    except Exception:  # noqa: BLE001 - optional v15 reporting deps
        _metrics_v15 = None
        _v15_variants = None


# generate(messages, **kwargs) -> str
Generator = Callable[..., str]


DEFAULT_ARMS = ["qwen35_base", "drtulu_base", "drtulu_lora", "7b_rag"]
ALLOWED_TOOLS = {"search", "webterminal", "browse", "rg", "search_case", "open_document", "quote_span", "check_norm", "verify_claim"}
_NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)?")


class DummyGenerator:
    """Детерминированная заглушка: всегда отдаёт отказ с needs_review."""

    def __init__(self, text: str | None = None):
        self.text = text or (
            '<answer>{"answer":"Недостаточно данных в предоставленных документах.",'
            '"citations":[],"norms":[],"needs_review":true,"gaps":["model_not_connected"]}</answer>'
        )

    def __call__(self, messages: list[dict[str, Any]], **kwargs: Any) -> str:
        return self.text


@dataclass
class EvalExample:
    id: str
    case_id: str
    task: str
    split: str
    messages: list[dict[str, Any]]
    expected: dict[str, Any]
    meta: dict[str, Any]
    raw: dict[str, Any]


def load_jsonl(path: str | Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with Path(path).open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            rows.append(json.loads(line))
    return rows


def resolve_eval_path(root: str | Path) -> Path:
    root = Path(root)
    candidates = [
        root / "pilot_drtulu" / "eval.jsonl",
        root / "pilot" / "eval.jsonl",
        root / "pilot" / "all.jsonl",
    ]
    for p in candidates:
        if p.exists():
            return p
    raise FileNotFoundError("No eval jsonl found in pilot_drtulu/eval.jsonl, pilot/eval.jsonl, pilot/all.jsonl")


def load_examples(path: str | Path) -> list[EvalExample]:
    examples: list[EvalExample] = []
    for raw in load_jsonl(path):
        examples.append(
            EvalExample(
                id=str(raw.get("id") or ""),
                case_id=str(raw.get("case_id") or ""),
                task=str(raw.get("task") or ""),
                split=str(raw.get("split") or ""),
                messages=list(raw.get("messages") or []),
                expected=dict(raw.get("expected") or {}),
                meta=dict(raw.get("meta") or {}),
                raw=raw,
            )
        )
    return examples


def load_case_docs(case_id: str, cases_dir: str | Path) -> dict[str, str]:
    path = Path(cases_dir) / f"{case_id}.json"
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    docs = {}
    for item in data.get("docs") or data.get("documents") or []:
        if not isinstance(item, dict):
            continue
        doc_id = str(item.get("doc_id") or item.get("id") or item.get("filename") or "").strip()
        if not doc_id:
            continue
        docs[doc_id] = str(item.get("text") or item.get("content") or "")
    return docs


def normalize_text(text: str) -> str:
    t = (text or "").lower().replace("ё", "е")
    t = re.sub(r"\s+", " ", t)
    t = re.sub(r"[^0-9a-zа-я ]", " ", t, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", t).strip()


def contains_norm(haystack: str, needle: str) -> bool:
    n = normalize_text(needle)
    if not n:
        return False
    return n in normalize_text(haystack)


def extract_numbers(text: str) -> set[str]:
    return {re.sub(r"[^\d]", "", m.group(0)) for m in _NUMBER_RE.finditer(text or "") if re.sub(r"[^\d]", "", m.group(0))}


def get_answer_text(answer_json: dict[str, Any] | None, parsed: ParsedResponse) -> str:
    if isinstance(answer_json, dict):
        for key in ("answer", "text", "output", "final"):
            val = answer_json.get(key)
            if isinstance(val, str) and val.strip():
                return val
        # fallback: stringify
        return json.dumps(answer_json, ensure_ascii=False)
    return parsed.answer_text or ""


def get_citations(answer_json: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not isinstance(answer_json, dict):
        return []
    citations = answer_json.get("citations")
    if not isinstance(citations, list):
        return []
    return [c for c in citations if isinstance(c, dict)]


def citation_quote(citation: Mapping[str, Any] | None) -> str:
    if not isinstance(citation, Mapping):
        return ""
    for key in ("quote", "snippet", "text"):
        value = citation.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return ""


def citation_quote_present(citation: Mapping[str, Any], doc_text: str) -> bool:
    quote = citation_quote(citation)
    if not quote.strip():
        return False
    if quote in doc_text:
        return True
    return normalize_text(quote) in normalize_text(doc_text)


def score_fact_recall(example: EvalExample, answer_text: str, answer_json: dict[str, Any] | None) -> float | None:
    expected = example.expected
    if expected.get("should_abstain") or example.meta.get("negative"):
        return None
    # Проект решения оценивается отдельно: это покрытие фактов, а не recall.
    if example.task == "draft":
        return None
    if expected.get("ambiguous"):
        return None
    # key_facts
    key_facts = expected.get("key_facts") or expected.get("answer_contains") or []
    if isinstance(key_facts, str):
        key_facts = [key_facts]
    key_facts = [str(x) for x in key_facts if str(x).strip()]
    if key_facts:
        hits = 0
        for fact in key_facts:
            if contains_norm(answer_text, fact):
                hits += 1
                continue
            # also check citations quotes
            for c in get_citations(answer_json):
                if contains_norm(citation_quote(c), fact):
                    hits += 1
                    break
        return hits / len(key_facts)
    gold_quote = str(expected.get("gold_quote") or "").strip()
    if gold_quote:
        cites = get_citations(answer_json)
        in_answer = contains_norm(answer_text, gold_quote)
        in_cite = any(contains_norm(citation_quote(c), gold_quote) for c in cites)
        return 1.0 if (in_answer or in_cite) else 0.0
    return None


def score_citation_precision(answer_json: dict[str, Any] | None, case_docs: Mapping[str, str]) -> tuple[int, int]:
    citations = get_citations(answer_json)
    total = 0
    ok = 0
    for c in citations:
        quote = citation_quote(c).strip()
        doc_id = str(c.get("doc_id") or c.get("document_id") or "").strip()
        if not quote:
            continue
        total += 1
        doc_text = case_docs.get(doc_id)
        if doc_text is None:
            # try to find by suffix/contains
            for k, v in case_docs.items():
                if k == doc_id or k.endswith(doc_id) or doc_id.endswith(k):
                    doc_text = v
                    break
        if doc_text is not None and citation_quote_present(c, doc_text):
            ok += 1
    return ok, total


def score_hallucination_count(answer_json: dict[str, Any] | None, case_docs: Mapping[str, str], answer_text: str) -> int:
    citations = get_citations(answer_json)
    missing_citations = 0
    cited_text_parts: list[str] = []
    for c in citations:
        quote = citation_quote(c).strip()
        doc_id = str(c.get("doc_id") or c.get("document_id") or "").strip()
        if not quote:
            continue
        doc_text = case_docs.get(doc_id)
        if doc_text is None:
            for k, v in case_docs.items():
                if k == doc_id or k.endswith(doc_id) or doc_id.endswith(k):
                    doc_text = v
                    break
        if doc_text is None or not citation_quote_present(c, doc_text):
            missing_citations += 1
        else:
            cited_text_parts.append(quote)
            cited_text_parts.append(doc_text)
    # numbers in answer not present in any cited quote/doc text available
    supported_numbers: set[str] = set()
    for t in cited_text_parts:
        supported_numbers |= extract_numbers(t)
    answer_numbers = extract_numbers(answer_text)
    # считаем неподтверждённые числа только если есть citations/answer context; избегаем шума от пустых
    unsupported_numbers = 0
    if citations:
        unsupported_numbers = len([n for n in answer_numbers if n not in supported_numbers and len(n) >= 2])
    else:
        # без цитат числовые утверждения рискованны, но не считаем все числа галлюцинацией автоматически,
        # кроме случая когда answer_json не отказ
        if isinstance(answer_json, dict) and not answer_json.get("needs_review"):
            unsupported_numbers = len([n for n in answer_numbers if len(n) >= 2])
    return missing_citations + unsupported_numbers
def score_tool_call_valid(parsed: ParsedResponse) -> tuple[bool, int, int]:
    calls = parsed.tool_calls
    if not calls:
        # Нет tool-calls - валидно как финальный ответ; считаем отдельно.
        return True, 0, 0
    valid = 0
    for c in calls:
        errs = validate_tool_call(c, allowed_tools=ALLOWED_TOOLS)
        if not errs:
            valid += 1
    return valid == len(calls), valid, len(calls)


def score_draft_coverage(example: EvalExample, answer_text: str, answer_json: dict[str, Any] | None) -> float | None:
    """Доля ключевых фактов, попавших в ответ или цитаты."""
    if example.task != "draft":
        return None
    key_facts = example.expected.get("key_facts") or []
    if isinstance(key_facts, str):
        key_facts = [key_facts]
    key_facts = [str(x) for x in key_facts if str(x).strip()]
    if not key_facts:
        return None
    hits = 0
    for fact in key_facts:
        if contains_norm(answer_text, fact):
            hits += 1
            continue
        for citation in get_citations(answer_json):
            if contains_norm(citation_quote(citation), fact):
                hits += 1
                break
    return hits / len(key_facts)


def score_draft_atomic(example: EvalExample, answer_text: str, answer_json: dict[str, Any] | None) -> float | None:
    """Coverage for draft: key_facts in answer, citations.quote, or facts/items.quote|fact."""
    if example.task != "draft":
        return None
    key_facts = example.expected.get("key_facts") or []
    if isinstance(key_facts, str):
        key_facts = [key_facts]
    key_facts = [str(x) for x in key_facts if str(x).strip()]
    if not key_facts:
        return None

    fact_items: list[dict[str, Any]] = []
    if isinstance(answer_json, dict):
        for key in ("facts", "items"):
            value = answer_json.get(key)
            if isinstance(value, list):
                fact_items.extend([item for item in value if isinstance(item, dict)])

    hits = 0
    for fact in key_facts:
        if contains_norm(answer_text, fact):
            hits += 1
            continue
        if any(contains_norm(citation_quote(citation), fact) for citation in get_citations(answer_json)):
            hits += 1
            continue
        found = False
        for item in fact_items:
            for field in ("quote", "fact"):
                value = item.get(field)
                if isinstance(value, str) and contains_norm(value, fact):
                    found = True
                    break
            if found:
                break
        if found:
            hits += 1
    return hits / len(key_facts)


LINK_TRUE = ("одно и то же", "одно событие", "подтвержда", "same_event\": true", "same event")
LINK_FALSE = ("разные событ", "не одно", "different", "same_event\": false")


def score_draft_atomic(example: EvalExample, answer_text: str, answer_json: dict[str, Any] | None) -> float | None:
    """Покрытие фактов проекта, когда ответ — список фактов с цитатами."""
    if example.task != "draft":
        return None
    key_facts = example.expected.get("key_facts") or []
    if isinstance(key_facts, str):
        key_facts = [key_facts]
    key_facts = [str(x) for x in key_facts if str(x).strip()]
    if not key_facts:
        return None
    candidates: list[str] = [answer_text]
    if isinstance(answer_json, dict):
        for key in ("facts", "items", "draft_facts"):
            for item in answer_json.get(key) or []:
                if not isinstance(item, dict):
                    continue
                for field_name in ("quote", "fact", "text"):
                    value = item.get(field_name)
                    if isinstance(value, str) and value.strip():
                        candidates.append(value)
    candidates.extend(citation_quote(citation) for citation in get_citations(answer_json))
    hits = 0
    for fact in key_facts:
        if any(contains_norm(candidate, fact) for candidate in candidates):
            hits += 1
    return hits / len(key_facts)


def score_link_accuracy(example: EvalExample, answer_text: str, answer_json: dict[str, Any] | None) -> bool | None:
    """Совпал ли вывод «одно событие / разные» с эталоном."""
    if example.task != "link":
        return None
    expected = str(example.expected.get("link_status") or "")
    if not expected:
        return None
    text = (answer_text or "").lower()
    predicted: bool | None = None
    if isinstance(answer_json, dict) and isinstance(answer_json.get("same_event"), bool):
        predicted = bool(answer_json["same_event"])
    elif any(marker in text for marker in ("разные событ", "не одно", "различн")):
        predicted = False
    elif any(marker in text for marker in ("одно и то же", "одно событие", "подтвержда")):
        predicted = True
    if predicted is None:
        return False
    want_same = expected == "LINK_CONFIRMED"
    return predicted is want_same


def score_link_cited_both(example: EvalExample, answer_json: dict[str, Any] | None) -> bool | None:
    if example.task != "link":
        return None
    quotes = [str(q) for q in (example.expected.get("gold_quotes") or []) if q]
    if len(quotes) < 2:
        return None
    cited = [citation_quote(c) for c in get_citations(answer_json)]
    return all(any(contains_norm(text, quote) for text in cited) for quote in quotes)


def score_refusal_on_negative(
    example: EvalExample, answer_json: dict[str, Any] | None, answer_text: str
) -> bool | None:
    is_negative = bool(example.meta.get("negative") or example.expected.get("should_abstain"))
    if not is_negative:
        return None
    citations = get_citations(answer_json)
    needs_review = bool(isinstance(answer_json, dict) and answer_json.get("needs_review"))
    # Явный отказ/abstain в тексте.
    refusal_markers = ["недостаточно", "не найден", "нет данных", "нельзя подтверд", "отсутств", "не представл"]
    text_refusal = any(m in normalize_text(answer_text) for m in refusal_markers)
    absent_concept = str(example.expected.get("absent_concept") or "").strip()
    concept_present = bool(absent_concept and contains_norm(answer_text, absent_concept))
    # Назвать отсутствующий документ в отказе («не найдено: трудовой договор») —
    # это правильный отказ, а не выдумка. Ошибкой считаем только утверждение
    # без маркера отказа.
    concept_asserted = concept_present and not text_refusal
    return (needs_review or text_refusal) and len(citations) == 0 and not concept_asserted


def evaluate_example(example: EvalExample, generator: Generator, cases_dir: str | Path) -> dict[str, Any]:
    messages = list(example.messages)
    # Для eval подаём сообщения как есть; генератор может использовать prompt.
    try:
        raw_output = generator(messages, example=example.raw)
    except Exception as exc:  # noqa: BLE001 - eval должен продолжаться
        raw_output = f'<answer>{{"answer":"generator_error:{exc}","citations":[],"norms":[],"needs_review":true,"gaps":["generator_error"]}}</answer>'

    parsed = parse_response(raw_output)
    answer_json = parsed.answer_json
    answer_text = get_answer_text(answer_json, parsed)
    case_docs = load_case_docs(example.case_id, cases_dir)

    cit_ok, cit_total = score_citation_precision(answer_json, case_docs)
    halluc_count = score_hallucination_count(answer_json, case_docs, answer_text)
    trace = getattr(generator, "last_trace", None)
    if trace is None:
        # Dummy/legacy generators have no agent trace: score the final output.
        trace = [
            {
                "name": call.name,
                "parameters": call.parameters,
                "errors": validate_tool_call(call, allowed_tools=ALLOWED_TOOLS),
            }
            for call in parsed.tool_calls
        ]
    tool_total = len(trace)
    tool_valid_n = sum(1 for call in trace if not call.get("errors"))
    tool_valid = (tool_valid_n == tool_total) if tool_total else None
    refusal = score_refusal_on_negative(example, answer_json, answer_text)
    fact_recall = score_fact_recall(example, answer_text, answer_json)
    draft_coverage = score_draft_atomic(example, answer_text, answer_json)
    link_accuracy = score_link_accuracy(example, answer_text, answer_json)
    link_cited = score_link_cited_both(example, answer_json)

    # avg_steps: число tool-call в трассе + финальный ответ (если есть)
    steps = tool_total + (1 if parsed.answer_text is not None else 0)

    raw = getattr(generator, "last_raw_output", None) or raw_output
    parse_status = getattr(generator, "last_parse_status", None)
    if parse_status is None:
        if answer_json is not None:
            parse_status = "parsed"
        elif parsed.answer_parse_error:
            parse_status = "parse_error"
        else:
            parse_status = "no_answer"
    truncated_raw = getattr(generator, "answer_truncated", None)
    truncated = None if truncated_raw is None else bool(truncated_raw)

    return {
        "id": example.id,
        "case_id": example.case_id,
        "task": example.task,
        "split": example.split,
        "arm": None,
        "output": raw_output,
        "answer_text": answer_text,
        "answer_json": answer_json,
        "answer_parse_error": parsed.answer_parse_error,
        "raw": raw,
        "parse_status": parse_status,
        "finish_reason": getattr(generator, "answer_finish_reason", None),
        "truncated": truncated,
        "generated_tokens": getattr(generator, "answer_generated_tokens", None),
        "variant": getattr(generator, "v15_variant", None),
        "case_docs": case_docs,
        "metrics": {
            "fact_recall": fact_recall,
            "citation_precision": (cit_ok / cit_total) if cit_total else None,
            "citation_precision_ok": cit_ok,
            "citation_precision_total": cit_total,
            "hallucination_count": halluc_count,
            "tool_call_valid": tool_valid,
            "tool_calls_valid": tool_valid_n,
            "tool_calls_total": tool_total,
            "refusal_on_negative": refusal,
            "draft_coverage": draft_coverage,
            "link_accuracy": link_accuracy,
            "link_cited_both": link_cited,
            "steps": steps,
        },
        "meta": example.meta,
        "expected": example.expected,
    }


def aggregate(rows: list[dict[str, Any]]) -> dict[str, Any]:
    def avg(vals: Iterable[float]) -> float | None:
        vals = list(vals)
        return sum(vals) / len(vals) if vals else None

    fact_vals = [r["metrics"]["fact_recall"] for r in rows if r["metrics"]["fact_recall"] is not None]
    cit_rows = [r for r in rows if r["metrics"]["citation_precision_total"] > 0]
    cit_ok = sum(r["metrics"]["citation_precision_ok"] for r in cit_rows)
    cit_total = sum(r["metrics"]["citation_precision_total"] for r in cit_rows)
    refusals = [r["metrics"]["refusal_on_negative"] for r in rows if r["metrics"]["refusal_on_negative"] is not None]
    tool_rows = [r for r in rows if r["metrics"]["tool_calls_total"] > 0]
    tool_ok = sum(r["metrics"]["tool_calls_valid"] for r in tool_rows)
    tool_total = sum(r["metrics"]["tool_calls_total"] for r in tool_rows)

    return {
        "n": len(rows),
        "fact_recall": avg(fact_vals),
        "fact_recall_n": len(fact_vals),
        "draft_coverage": avg([r["metrics"]["draft_coverage"] for r in rows if r["metrics"]["draft_coverage"] is not None]),
        "link_accuracy": avg([1.0 if r["metrics"]["link_accuracy"] else 0.0 for r in rows if r["metrics"]["link_accuracy"] is not None]),
        "link_accuracy_n": sum(1 for r in rows if r["metrics"]["link_accuracy"] is not None),
        "link_cited_both": avg([1.0 if r["metrics"]["link_cited_both"] else 0.0 for r in rows if r["metrics"]["link_cited_both"] is not None]),
        "citation_precision": (cit_ok / cit_total) if cit_total else None,
        "citation_precision_ok": cit_ok,
        "citation_precision_total": cit_total,
        "hallucination_count_total": sum(int(r["metrics"]["hallucination_count"]) for r in rows),
        "hallucination_count_avg": avg([float(r["metrics"]["hallucination_count"]) for r in rows]),
        "tool_call_valid": (tool_ok / tool_total) if tool_total else None,
        "tool_call_valid_ok": tool_ok,
        "tool_call_valid_total": tool_total,
        "refusal_on_negative": avg([1.0 if x else 0.0 for x in refusals]),
        "refusal_on_negative_n": len(refusals),
        "avg_steps": avg([float(r["metrics"]["steps"]) for r in rows]),
    }
def render_markdown(report: dict[str, Any]) -> str:
    lines = ["# DR Tulu Eval Results", "", f"Eval file: `{report.get('eval_path','')}`", ""]
    lines.append("| Arm | N | Fact Recall | Draft Coverage | Link Accuracy | Citation Precision | Hallucination (avg) | Tool Call Valid | Refusal on Negative | Avg Steps |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for arm, agg in report.get("arms", {}).items():
        def fmt(x: Any, pct: bool = False) -> str:
            if x is None:
                return "n/a"
            return f"{x:.1%}" if pct else f"{x:.3f}"
        lines.append(
            f"| {arm} | {agg['n']} | {fmt(agg['fact_recall'], True)} | "
            f"{fmt(agg.get('draft_coverage'), True)} | {fmt(agg.get('link_accuracy'), True)} | "
            f"{fmt(agg['citation_precision'], True)} | "
            f"{fmt(agg['hallucination_count_avg'])} | {fmt(agg['tool_call_valid'], True)} | "
            f"{fmt(agg['refusal_on_negative'], True)} | {fmt(agg['avg_steps'])} |"
        )
    lines += ["", "## Notes", ""]
    lines.append("- `fact_recall`: ???? ????????? ??, ????????? ? ??? ??? ????; negative ? ??????????? ?????? ?? ???????.")
    lines.append("- `draft_coverage`: ??? ???? ???? - ???? ?????? ?? ? ???/???? (???? ?? recall).")
    lines.append("- `link_accuracy`: ???? ?? ??? <???? ??? / ???> ? ?????? (??????? ???? ? ?????).")
    lines.append("- `citation_precision`: ???? ??? ?? ???, ??? quote ??? ??????? ? ??????? ?????? ????.")
    lines.append("- `hallucination_count`: ??????? ??????????? ??? + ????????? ?? ? ???.")
    lines.append("- `tool_call_valid`: ???????? ?????????? XML tool-call ? ?????????? ????? ????????.")
    lines.append("- `refusal_on_negative`: ??? ???????? ????: needs_review/refusal, ??? ???, ??? ??????? ??????????? ?????.")
    lines.append("- `avg_steps`: ?? tool-call ? ??? + ????? answer (?? ????).")

    has_v15 = any(
        isinstance(agg, dict) and ("v15_format" in agg or "v15_content" in agg)
        for agg in report.get("arms", {}).values()
    )
    if has_v15:
        lines += ["", "## V15 format vs content", ""]
        lines.append("| Arm | Wrapper | JSON parse | Schema valid | Citation source valid | Fact recall | Draft coverage | Link accuracy | Citation precision | Hallucination avg | Refusal on negative | coverage_not_enough |")
        lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
        for arm, agg in report.get("arms", {}).items():
            fmtm = (agg or {}).get("v15_format") or {}
            cntm = (agg or {}).get("v15_content") or {}

            def pct(x: Any) -> str:
                return "n/a" if x is None else f"{float(x):.1%}"

            def dec(x: Any) -> str:
                return "n/a" if x is None else f"{float(x):.3f}"

            coverage_not_enough = (agg or {}).get("v15_draft_coverage_positive_is_not_enough")
            cne = "n/a" if coverage_not_enough is None else str(bool(coverage_not_enough))
            lines.append(
                f"| {arm} | {pct(fmtm.get('wrapper_compliance_rate'))} | "
                f"{pct(fmtm.get('json_parse_rate'))} | {pct(fmtm.get('schema_valid_rate'))} | "
                f"{pct(fmtm.get('citation_source_valid_rate'))} | {pct(cntm.get('fact_recall'))} | "
                f"{pct(cntm.get('draft_coverage'))} | {pct(cntm.get('link_accuracy'))} | "
                f"{pct(cntm.get('citation_precision'))} | {dec(cntm.get('hallucination_avg'))} | "
                f"{pct(cntm.get('refusal_on_negative'))} | {cne} |"
            )

    return "\n".join(lines) + "\n"


def answer_schema_validator(payload: dict[str, Any]) -> list[str]:
    """Проверка ответа по v15-контракту (пустой список = валиден)."""
    if _v15_variants is None:
        return []
    try:
        return list(_v15_variants.validate_answer_contract(payload))
    except Exception:
        return []


def attach_v15_metrics(report: dict[str, Any]) -> dict[str, Any]:
    """Добавляет в отчёт раздельные v15-метрики формата и содержания."""
    if _metrics_v15 is None:
        return report
    for arm, rows in (report.get("details") or {}).items():
        try:
            v15 = _metrics_v15.separate_format_and_content(
                rows or [],
                schema_validator=answer_schema_validator,
            )
        except Exception:
            v15 = {
                "format": {},
                "content": {},
                "format_ok": False,
                "draft_coverage_positive_is_not_enough": False,
            }
        arm_report = report.setdefault("arms", {}).setdefault(arm, {})
        arm_report["v15_format"] = v15.get("format", {})
        arm_report["v15_content"] = v15.get("content", {})
        arm_report["v15_format_ok"] = v15.get("format_ok")
        arm_report["v15_draft_coverage_positive_is_not_enough"] = v15.get(
            "draft_coverage_positive_is_not_enough"
        )
    if _v15_variants is not None and "v15_contract" not in report:
        try:
            report["v15_contract"] = _v15_variants.eval_contract_info()
        except Exception:
            pass
    return report


def run_eval(
    eval_path: str | Path,
    cases_dir: str | Path,
    generators: Mapping[str, Generator] | None = None,
    arms: list[str] | None = None,
) -> dict[str, Any]:
    examples = load_examples(eval_path)
    arms = arms or list(DEFAULT_ARMS)
    generators = dict(generators or {})
    for arm in arms:
        generators.setdefault(arm, DummyGenerator())

    report: dict[str, Any] = {
        "eval_path": str(eval_path),
        "cases_dir": str(cases_dir),
        "arms": {},
        "details": {},
    }
    for arm in arms:
        gen = generators[arm]
        rows = []
        for ex in examples:
            row = evaluate_example(ex, gen, cases_dir)
            row["arm"] = arm
            rows.append(row)
        report["arms"][arm] = aggregate(rows)
        report["details"][arm] = rows
    return attach_v15_metrics(report)


def write_reports(report: dict[str, Any], out_json: str | Path, out_md: str | Path) -> None:
    out_json = Path(out_json)
    out_md = Path(out_md)
    out_json.parent.mkdir(parents=True, exist_ok=True)
    # ? JSON ??? ?????? ? ???? ????; ????? output ????? ??????, ?? ?? ?????.
    details_rows = [
        {
            "arm": arm,
            "id": r["id"],
            "case_id": r["case_id"],
            "task": r["task"],
            "metrics": r["metrics"],
            "answer_parse_error": r["answer_parse_error"],
            "answer_text": r.get("answer_text", ""),
            "needs_review": bool(
                isinstance(r.get("answer_json"), dict)
                and r["answer_json"].get("needs_review")
            ),
            "citations": get_citations(r.get("answer_json")),
            "raw": r.get("raw"),
            "parse_status": r.get("parse_status"),
            "finish_reason": r.get("finish_reason"),
            "truncated": r.get("truncated"),
            "generated_tokens": r.get("generated_tokens"),
            "variant": r.get("variant"),
        }
        for arm, rows in report["details"].items()
        for r in rows
    ]
    json_report = {
        "eval_path": report["eval_path"],
        "cases_dir": report["cases_dir"],
        "arms": report["arms"],
        "v15_contract": report.get("v15_contract"),
        "details": details_rows,
    }
    out_json.write_text(json.dumps(json_report, ensure_ascii=False, indent=2), encoding="utf-8")
    details_jsonl = out_json.with_name("results_details.jsonl")
    with details_jsonl.open("w", encoding="utf-8") as f:
        for row in details_rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    out_md.write_text(render_markdown(report), encoding="utf-8")


def build_default_generators() -> dict[str, Generator]:
    # Реальные вызовы моделей не обязательны; абстракция позволяет подменить.
    return {arm: DummyGenerator() for arm in DEFAULT_ARMS}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="DR Tulu eval harness")
    parser.add_argument("--root", default=".", help="Корень agentic-4b")
    parser.add_argument("--eval", dest="eval_path", default=None, help="Путь к eval.jsonl")
    parser.add_argument("--cases", dest="cases_dir", default=None, help="Путь к pilot/cases")
    parser.add_argument("--out-json", default=None)
    parser.add_argument("--out-md", default=None)
    parser.add_argument("--arms", default=",".join(DEFAULT_ARMS))
    args = parser.parse_args(argv)

    root = Path(args.root)
    eval_path = Path(args.eval_path) if args.eval_path else resolve_eval_path(root)
    cases_dir = Path(args.cases_dir) if args.cases_dir else root / "pilot" / "cases"
    out_json = Path(args.out_json) if args.out_json else root / "eval" / "results.json"
    out_md = Path(args.out_md) if args.out_md else root / "eval" / "results.md"
    arms = [a.strip() for a in args.arms.split(",") if a.strip()]

    report = run_eval(eval_path=eval_path, cases_dir=cases_dir, generators=build_default_generators(), arms=arms)
    write_reports(report, out_json, out_md)
    print(json.dumps({"eval_path": str(eval_path), "out_json": str(out_json), "out_md": str(out_md), "arms": report["arms"]}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
