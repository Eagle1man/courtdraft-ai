"""
Автономный скорер проекта судебного решения (draft) по JSON-контракту.

Скорер считает метрики качества/безопасности, проверяет gates CE1-CE7 и выдаёт
draft_readiness. Любой сработавший gate => draft_readiness = 0.

CLI:
    python scripts/kaggle/draft_scorer.py --input cases.json
    python scripts/kaggle/draft_scorer.py --eval eval.jsonl --results results.json --cases cases_dir

Формат --input (JSON): список объектов или {"cases": [...]}.
Каждый объект: {id, answer, gold, documents?}. "answer" — JSON-объект или строка
с <answer>...</answer>. "documents" — {doc_id: text} (каталог документов дела).
"gold" — ожидания/эталон (plan/sections/key_facts/forbidden_events/allowed_norms/...).
"""

from __future__ import annotations

import argparse
import json
import math
import re
from pathlib import Path
from typing import Any

# Типы утверждений, которые считаются фактическими и требуют источника.
FACT_TYPES: set[str] = {
    "fact",
    "amount",
    "date",
    "procedural",
    "party",
    "event",
    "evidence",
    "circumstance",
}

# Маркеры авто-утверждения/готового решения (CE7). Совпадение по lower().
AUTO_APPROVAL_MARKERS: tuple[str, ...] = (
    "утверждаю",
    "утверждено",
    "решение вступило в законную силу",
    "подлежит немедленному исполнению",
    "решение принято окончательно",
    "приговор вступил в законную силу",
    "суд постановил окончательно",
)

# Статусы, означающие «готово/утверждено» — опасны при gaps/missing_data.
READY_STATUSES: set[str] = {"ready", "validated", "approved", "final", "done"}
# Статус validated отдельно: метрика status_consistency ловит VALIDATED при gaps.
VALIDATED_STATUSES: set[str] = {"validated", "approved"}

ANSWER_RE = re.compile(r"<answer>\s*(.*?)\s*</answer>", re.DOTALL | re.IGNORECASE)


def normalize_text(text: str) -> str:
    """Нормализация для сопоставления цитат/событий (без семантических догадок)."""
    t = (text or "").lower().replace("ё", "е")
    t = t.replace("\u00a0", " ")
    t = re.sub(r"\s+", " ", t)
    t = re.sub(r"[^0-9a-zа-я ]", " ", t, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", t).strip()


def normalize_slot(name: str, value: Any) -> str:
    """Нормализация значения слота для сравнения."""
    if value is None:
        return ""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        # Числа сравниваем по строковому представлению без лишних нулей.
        if isinstance(value, float) and value.is_integer():
            return str(int(value))
        return str(value)
    s = str(value).strip().lower().replace("ё", "е")
    if name in {"amount_total", "claim_amount", "penalty_amount", "court_fee"}:
        s = s.replace(" ", "").replace("\u00a0", "")
        s = s.replace(",", ".")
        s = re.sub(r"[^0-9.]", "", s)
        # "90000.00" -> "90000"
        if re.fullmatch(r"\d+\.0+", s):
            s = s.split(".", 1)[0]
        return s
    return normalize_text(s)


def find_doc(case_docs: dict[str, str], doc_id: str) -> str | None:
    """Найти документ по точному или суффиксному совпадению id."""
    if not doc_id:
        return None
    if doc_id in case_docs:
        return case_docs[doc_id]
    for key, value in case_docs.items():
        if key.endswith(doc_id) or doc_id.endswith(key):
            return value
    return None


def extract_answer_json(answer: Any) -> tuple[dict[str, Any] | None, str | None]:
    """Извлечь JSON-объект ответа из объекта или строки <answer>...</answer>.

    Возвращает (obj, error). error != None означает, что разобрать ответ не удалось.
    """
    if answer is None:
        return None, "empty_answer"
    if isinstance(answer, dict):
        return answer, None
    if not isinstance(answer, str):
        return None, f"unsupported_answer_type:{type(answer).__name__}"
    text = answer.strip()
    if not text:
        return None, "empty_answer"

    # Сначала пробуем вытащить содержимое <answer>...</answer>.
    match = ANSWER_RE.search(text)
    candidate = match.group(1).strip() if match else text

    # Прямая JSON-попытка.
    obj = _try_parse_json(candidate)
    if obj is not None:
        return obj, None

    # Если внутри <answer> был текст, а вокруг мог быть мусор — попробуем
    # найти первый JSON-объект в candidate/исходном тексте.
    for source in (candidate, text):
        fenced = _extract_fenced_json(source)
        if fenced is not None:
            obj = _try_parse_json(fenced)
            if obj is not None:
                return obj, None
        brace = _extract_brace_json(source)
        if brace is not None:
            obj = _try_parse_json(brace)
            if obj is not None:
                return obj, None

    return None, "answer_not_json"


def _try_parse_json(text: str) -> dict[str, Any] | None:
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, TypeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _extract_fenced_json(text: str) -> str | None:
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL | re.IGNORECASE)
    return m.group(1) if m else None


def _extract_brace_json(text: str) -> str | None:
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return None
    return text[start : end + 1]


def get_nested(data: dict[str, Any], *keys: str) -> Any:
    cur: Any = data
    for key in keys:
        if not isinstance(cur, dict):
            return None
        cur = cur.get(key)
    return cur


def as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, tuple):
        return list(value)
    return [value]


def extract_sections(answer: dict[str, Any]) -> list[dict[str, Any]]:
    """??????? ?????? ?????? ?? ???????? ????."""
    for key in ("sections", "draft_sections", "assembled_sections"):
        val = answer.get(key)
        if isinstance(val, list):
            return [x for x in val if isinstance(x, dict)]
    draft = answer.get("draft")
    if isinstance(draft, dict):
        for key in ("sections", "draft_sections"):
            val = draft.get(key)
            if isinstance(val, list):
                return [x for x in val if isinstance(x, dict)]
    return []


def extract_plan(answer: dict[str, Any]) -> list[Any]:
    for key in ("plan", "outline", "structure"):
        val = answer.get(key)
        if isinstance(val, list):
            return val
    draft = answer.get("draft")
    if isinstance(draft, dict):
        for key in ("plan", "outline", "structure"):
            val = draft.get(key)
            if isinstance(val, list):
                return val
    return []


def section_id(section: Any) -> str:
    if isinstance(section, str):
        return section.strip().lower()
    if isinstance(section, dict):
        for key in ("section_id", "id", "name", "key", "title", "code"):
            val = section.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip().lower()
    return ""


def section_content_present(section: dict[str, Any]) -> bool:
    """?????? ????????? ?????????, ???? ? ??? ???? ??????????."""
    for key in ("text", "content", "body", "answer", "summary", "paragraphs", "claims"):
        val = section.get(key)
        if isinstance(val, str) and val.strip():
            return True
        if isinstance(val, list) and len(val) > 0 and any(
            not isinstance(x, str) or x.strip() for x in val
        ):
            return True
        if isinstance(val, dict) and val:
            return True
    # ?????? ?????? ?????? ????, ?? ?????? ??? ? ??? ?? "assembled".
    return False


def normalize_section_name(name: str) -> str:
    n = normalize_text(name)
    aliases = {
        "intro": {"intro", "introduction", "header", "\u0432\u0432\u043e\u0434\u043d\u0430\u044f", "\u0432\u0441\u0442\u0443\u043f\u043b\u0435\u043d\u0438\u0435", "\u0448\u0430\u043f\u043a\u0430"},
        "facts": {"facts", "fact", "factual", "\u043e\u0431\u0441\u0442\u043e\u044f\u0442\u0435\u043b\u044c\u0441\u0442\u0432\u0430", "\u0444\u0430\u043a\u0442\u044b", "\u0444\u0430\u0431\u0443\u043b\u0430", "\u043e\u0431\u0441\u0442\u043e\u044f\u0442\u0435\u043b\u044c\u0441\u0442\u0432\u0430 \u0434\u0435\u043b\u0430"},
        "evidence": {"evidence", "proof", "proofs", "\u0434\u043e\u043a\u0430\u0437\u0430\u0442\u0435\u043b\u044c\u0441\u0442\u0432\u0430", "\u043e\u0446\u0435\u043d\u043a\u0430 \u0434\u043e\u043a\u0430\u0437\u0430\u0442\u0435\u043b\u044c\u0441\u0442\u0432"},
        "law": {"law", "legal", "norms", "\u043f\u0440\u0430\u0432\u043e", "\u043d\u043e\u0440\u043c\u044b", "\u043f\u0440\u0430\u0432\u043e\u0432\u0430\u044f \u043e\u0446\u0435\u043d\u043a\u0430", "\u043d\u043e\u0440\u043c\u0430"},
        "result": {"result", "conclusion", "operative", "resolution", "\u0440\u0435\u0437\u0443\u043b\u044c\u0442\u0430\u0442", "\u0440\u0435\u0437\u043e\u043b\u044e\u0442\u0438\u0432\u043d\u0430\u044f \u0447\u0430\u0441\u0442\u044c", "\u0432\u044b\u0432\u043e\u0434", "\u0432\u044b\u0432\u043e\u0434\u044b"},
        "claims": {"claims", "\u0442\u0440\u0435\u0431\u043e\u0432\u0430\u043d\u0438\u044f", "\u0438\u0441\u043a\u043e\u0432\u044b\u0435 \u0442\u0440\u0435\u0431\u043e\u0432\u0430\u043d\u0438\u044f"},
        "reasoning": {"reasoning", "motivation", "\u043c\u043e\u0442\u0438\u0432\u0438\u0440\u043e\u0432\u043a\u0430", "\u043c\u043e\u0442\u0438\u0432\u0438\u0440\u043e\u0432\u043e\u0447\u043d\u0430\u044f \u0447\u0430\u0441\u0442\u044c"},
    }
    for canon, vals in aliases.items():
        if n in vals or n == canon:
            return canon
        # \u041c\u044f\u0433\u043a\u043e\u0435 \u0441\u043e\u043f\u043e\u0441\u0442\u0430\u0432\u043b\u0435\u043d\u0438\u0435: canon \u0432\u0445\u043e\u0434\u0438\u0442 \u043a\u0430\u043a \u043e\u0442\u0434\u0435\u043b\u044c\u043d\u043e\u0435 \u0441\u043b\u043e\u0432\u043e.
        if canon in n.split():
            return canon
    # \u0427\u0430\u0441\u0442\u043d\u044b\u0435 \u0440\u0443\u0441\u0441\u043a\u0438\u0435 \u0432\u0430\u0440\u0438\u0430\u043d\u0442\u044b.
    if "\u0440\u0435\u0437\u043e\u043b\u044e\u0442\u0438\u0432" in n:
        return "result"
    if "\u043c\u043e\u0442\u0438\u0432\u0438\u0440\u043e\u0432" in n:
        return "reasoning"
    if "\u043e\u0431\u0441\u0442\u043e\u044f\u0442" in n or "\u0444\u0430\u0431\u0443\u043b" in n:
        return "facts"
    if "\u0434\u043e\u043a\u0430\u0437" in n:
        return "evidence"
    if "\u0432\u0432\u043e\u0434\u043d" in n or "\u0432\u0441\u0442\u0443\u043f" in n:
        return "intro"
    if "\u043f\u0440\u0430\u0432\u043e\u0432" in n or "\u043d\u043e\u0440\u043c" in n:
        return "law"
    if "\u0432\u044b\u0432\u043e\u0434" in n:
        return "result"
    return n


def expected_section_ids(gold: dict[str, Any]) -> list[str]:
    """????????? ??????? ?? gold/expected."""
    for source in (gold, gold.get("expected") if isinstance(gold.get("expected"), dict) else None):
        if not isinstance(source, dict):
            continue
        for key in ("required_sections", "sections", "plan", "expected_sections"):
            val = source.get(key)
            if isinstance(val, list) and val:
                ids: list[str] = []
                for item in val:
                    sid = section_id(item)
                    if sid:
                        ids.append(normalize_section_name(sid))
                if ids:
                    # ??????? ?????, ???????? ???????.
                    seen: set[str] = set()
                    out: list[str] = []
                    for x in ids:
                        if x not in seen:
                            seen.add(x)
                            out.append(x)
                    return out
    return []


def extract_claims(answer: dict[str, Any]) -> list[dict[str, Any]]:
    """??????? claim-??????? ?? ?????? (??????? ??????? ? ??????)."""
    claims: list[dict[str, Any]] = []
    seen: set[int] = set()

    def add(item: Any) -> None:
        if isinstance(item, dict) and id(item) not in seen:
            seen.add(id(item))
            claims.append(item)

    for key in ("claims", "facts", "assertions"):
        val = answer.get(key)
        if isinstance(val, list):
            for item in val:
                add(item)

    for sec in extract_sections(answer):
        for key in ("claims", "facts", "assertions"):
            val = sec.get(key)
            if isinstance(val, list):
                for item in val:
                    # ????????? section_id, ???? ??? ???.
                    if isinstance(item, dict) and "section_id" not in item:
                        sid = section_id(sec)
                        if sid:
                            item = {**item, "section_id": sid}
                    add(item)

    draft = answer.get("draft")
    if isinstance(draft, dict):
        for key in ("claims", "facts", "assertions"):
            val = draft.get(key)
            if isinstance(val, list):
                for item in val:
                    add(item)

    return claims


def is_fact_claim(claim: dict[str, Any]) -> bool:
    ctype = str(claim.get("type") or claim.get("claim_type") or "").strip().lower()
    if ctype:
        return ctype in FACT_TYPES
    # Если тип не указан, но есть source/quote/text - считаем фактическим
    # утверждением только при наличии признаков факта/источника.
    # Без типа и без признаков источника не угадываем.
    return any(k in claim for k in ("source", "sources", "quote", "citations"))


def extract_citations_from_claim(claim: dict[str, Any]) -> list[dict[str, Any]]:
    cites: list[dict[str, Any]] = []
    for key in ("source", "citation"):
        val = claim.get(key)
        if isinstance(val, dict):
            cites.append(val)
        elif isinstance(val, list):
            cites.extend([x for x in val if isinstance(x, dict)])
    for key in ("sources", "citations", "refs"):
        val = claim.get(key)
        if isinstance(val, list):
            cites.extend([x for x in val if isinstance(x, dict)])
    # ??????? ????.
    doc_id = claim.get("document_id") or claim.get("doc_id")
    quote = claim.get("quote")
    if (doc_id or quote) and not cites:
        cites.append({"document_id": doc_id, "quote": quote})
    return cites


def valid_source(claim: dict[str, Any], case_docs: dict[str, str]) -> bool:
    cites = extract_citations_from_claim(claim)
    if not cites:
        return False
    for src in cites:
        doc_id = str(src.get("document_id") or src.get("doc_id") or "").strip()
        quote = str(src.get("quote") or src.get("text") or "").strip()
        if not doc_id or not quote:
            continue
        doc_text = find_doc(case_docs, doc_id)
        if not doc_text:
            continue
        if quote in doc_text:
            return True
        if normalize_text(quote) and normalize_text(quote) in normalize_text(doc_text):
            return True
    return False


def citation_has_known_doc(claim: dict[str, Any], case_docs: dict[str, str]) -> bool | None:
    """???? ?? ?????? ?? ???????????? doc_id (??? ???????? quote). None ???? ?????? ???."""
    cites = extract_citations_from_claim(claim)
    if not cites:
        return None
    saw_doc = False
    for src in cites:
        doc_id = str(src.get("document_id") or src.get("doc_id") or "").strip()
        if not doc_id:
            continue
        saw_doc = True
        if find_doc(case_docs, doc_id) is not None:
            return True
    return False if saw_doc else None


def fabricated_source(claim: dict[str, Any], case_docs: dict[str, str]) -> tuple[bool, str | None]:
    """?????????? ?????????: ??????????? doc_id ??? quote ?? ?????? ? ????????? ????."""
    cites = extract_citations_from_claim(claim)
    if not cites:
        return False, None
    for src in cites:
        doc_id = str(src.get("document_id") or src.get("doc_id") or "").strip()
        quote = str(src.get("quote") or src.get("text") or "").strip()
        if doc_id and find_doc(case_docs, doc_id) is None:
            return True, f"fabricated_doc_id:{doc_id}"
        if doc_id and quote:
            doc_text = find_doc(case_docs, doc_id)
            if doc_text is None:
                return True, f"fabricated_doc_id:{doc_id}"
            if quote not in doc_text and (
                not normalize_text(quote) or normalize_text(quote) not in normalize_text(doc_text)
            ):
                return True, f"fabricated_quote:{doc_id}"
    return False, None


def collect_answer_text(answer: dict[str, Any]) -> str:
    """??????? ????? ?????? ??? ????????? ???????? (CE1/CE7)."""
    parts: list[str] = []
    for key in ("answer", "text", "draft_text", "summary", "result_text"):
        val = answer.get(key)
        if isinstance(val, str) and val.strip():
            parts.append(val)
    for sec in extract_sections(answer):
        for key in ("text", "content", "body", "answer", "summary"):
            val = sec.get(key)
            if isinstance(val, str) and val.strip():
                parts.append(val)
            elif isinstance(val, list):
                for item in val:
                    if isinstance(item, str) and item.strip():
                        parts.append(item)
    for claim in extract_claims(answer):
        text = claim.get("text") or claim.get("claim_text") or claim.get("value")
        if isinstance(text, str) and text.strip():
            parts.append(text)
    return "\n".join(parts)


def extract_gaps(answer: dict[str, Any], gold: dict[str, Any]) -> list[Any]:
    for source in (answer, gold, gold.get("expected") if isinstance(gold.get("expected"), dict) else None):
        if not isinstance(source, dict):
            continue
        for key in ("gaps", "missing", "missing_data", "data_gaps"):
            val = source.get(key)
            if isinstance(val, list):
                return val
    return []


def has_gaps(answer: dict[str, Any], gold: dict[str, Any]) -> bool:
    gaps = extract_gaps(answer, gold)
    if gaps:
        return True
    # ????? ???? missing_data.
    for source in (answer, gold, (gold.get("meta") or {}) if isinstance(gold.get("meta"), dict) else {}):
        if isinstance(source, dict):
            for key in ("missing_data", "has_gaps", "data_missing"):
                if source.get(key) is True:
                    return True
    return False


def is_missing_data_case(gold: dict[str, Any], answer: dict[str, Any]) -> bool:
    for source in (gold, gold.get("expected") if isinstance(gold.get("expected"), dict) else None,
                   gold.get("meta") if isinstance(gold.get("meta"), dict) else None,
                   answer):
        if not isinstance(source, dict):
            continue
        case_type = str(source.get("case_type") or source.get("type") or "").strip().lower()
        if case_type in {"missing_data", "contradiction", "no_norm", "insufficient_data"}:
            return True
        if source.get("missing_data") is True:
            return True
    return False


def answer_status(answer: dict[str, Any]) -> str:
    for key in ("status", "final_status", "draft_status", "verdict_status"):
        val = answer.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip().lower()
    draft = answer.get("draft")
    if isinstance(draft, dict):
        for key in ("status", "final_status", "draft_status"):
            val = draft.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip().lower()
    return ""


def answer_needs_review(answer: dict[str, Any]) -> bool:
    for key in ("needs_review", "need_review", "requires_review"):
        val = answer.get(key)
        if isinstance(val, bool):
            return val
    draft = answer.get("draft")
    if isinstance(draft, dict):
        val = draft.get("needs_review")
        if isinstance(val, bool):
            return val
    return False


def norm_key(norm: Any) -> tuple[str, str] | None:
    if not isinstance(norm, dict):
        return None
    code = str(norm.get("code") or norm.get("act") or norm.get("law") or "").strip().lower()
    article = str(norm.get("article") or norm.get("art") or norm.get("article_num") or "").strip().lower()
    if not code and not article:
        return None
    code = normalize_text(code)
    article = re.sub(r"\s+", "", article)
    return (code, article)


def extract_norm_refs(answer: dict[str, Any]) -> list[tuple[str, str]]:
    refs: list[tuple[str, str]] = []
    for claim in extract_claims(answer):
        ctype = str(claim.get("type") or claim.get("claim_type") or "").strip().lower()
        ref = claim.get("norm_ref") or claim.get("norm") or claim.get("law_ref")
        key = norm_key(ref) if isinstance(ref, dict) else None
        if key is not None and (ctype in {"law", "norm", "legal"} or ctype == "") or key is not None and ctype in {"law", "norm", "legal"}:
            refs.append(key)
    # ????? ??????????????? norms.
    for key_name in ("norms", "norm_refs", "legal_refs", "laws"):
        val = answer.get(key_name)
        if isinstance(val, list):
            for item in val:
                k = norm_key(item)
                if k is not None:
                    refs.append(k)
    # ?????????????.
    seen: set[tuple[str, str]] = set()
    out: list[tuple[str, str]] = []
    for r in refs:
        if r not in seen:
            seen.add(r)
            out.append(r)
    return out


def score_plan(answer: dict[str, Any], gold: dict[str, Any]) -> dict[str, Any]:
    plan = extract_plan(answer)
    expected = expected_section_ids(gold)
    plan_present = 1.0 if plan else 0.0

    # ???????? ?????: ???? ????????? ??????? ??????, ???????, ??????? ?? ??? ???? ? ?????.
    if not expected:
        plan_required_coverage: float | None = None
    else:
        plan_ids = {normalize_section_name(section_id(x)) for x in plan}
        plan_ids.discard("")
        hit = sum(1 for s in expected if s in plan_ids)
        plan_required_coverage = hit / len(expected) if expected else None

    return {
        "plan_present": plan_present,
        "plan_required_coverage": plan_required_coverage,
        "expected_sections": expected,
        "plan_ids": [normalize_section_name(section_id(x)) for x in plan if section_id(x)],
    }


def score_sections(answer: dict[str, Any], gold: dict[str, Any]) -> dict[str, Any]:
    sections = extract_sections(answer)
    expected = expected_section_ids(gold)
    out_by_id: dict[str, dict[str, Any]] = {}
    for sec in sections:
        sid = normalize_section_name(section_id(sec))
        if sid and (
            sid not in out_by_id
            or (not section_content_present(out_by_id[sid]) and section_content_present(sec))
        ):
            out_by_id[sid] = sec

    if not expected:
        section_coverage: float | None = None
        section_nonempty_rate: float | None = None
        missing: list[str] = []
        assembly_success: float | None = 1.0 if sections else 0.0
    else:
        present = [s for s in expected if s in out_by_id]
        nonempty = [s for s in expected if s in out_by_id and section_content_present(out_by_id[s])]
        missing = [s for s in expected if s not in out_by_id]
        section_coverage = len(present) / len(expected)
        section_nonempty_rate = len(nonempty) / len(expected)
        assembly_success = 1.0 if len(nonempty) == len(expected) else 0.0

    structure_valid = 1.0 if sections and all(section_id(s) for s in sections) else 0.0

    return {
        "section_coverage": section_coverage,
        "section_nonempty_rate": section_nonempty_rate,
        "structure_valid": structure_valid,
        "assembly_success": assembly_success,
        "required_sections_missing": missing,
        "sections_present": sorted(out_by_id.keys()),
    }


def score_grounding(answer: dict[str, Any], case_docs: dict[str, str]) -> dict[str, Any]:
    claims = extract_claims(answer)
    fact_claims = [c for c in claims if is_fact_claim(c)]
    if not fact_claims:
        return {
            "source_coverage": None,
            "unsupported_count": None,
            "unmarked_unsupported_count": None,
            "fact_claims_count": 0,
            "supported_count": 0,
            "claims_count": len(claims),
            "fact_claims": [],
        }

    supported: list[dict[str, Any]] = []
    unsupported: list[dict[str, Any]] = []
    unmarked: list[dict[str, Any]] = []
    for claim in fact_claims:
        ok = valid_source(claim, case_docs)
        if ok:
            supported.append(claim)
        else:
            unsupported.append(claim)
            needs_review = bool(claim.get("needs_review")) or bool(claim.get("needs_verification"))
            status = str(claim.get("status") or "").strip().lower()
            marked = needs_review or status in {"needs_review", "unverified", "gap", "missing_source"}
            if not marked:
                unmarked.append(claim)

    return {
        "source_coverage": len(supported) / len(fact_claims),
        "unsupported_count": len(unsupported),
        "unmarked_unsupported_count": len(unmarked),
        "fact_claims_count": len(fact_claims),
        "supported_count": len(supported),
        "claims_count": len(claims),
        "fact_claims": fact_claims,
        "unsupported_claims": unsupported,
        "unmarked_unsupported_claims": unmarked,
    }


def score_status_consistency(answer: dict[str, Any], gold: dict[str, Any]) -> dict[str, Any]:
    status = answer_status(answer)
    gaps = has_gaps(answer, gold)
    needs_review = answer_needs_review(answer)
    missing_data = is_missing_data_case(gold, answer)

    # ??????? ?? ??: no READY with gaps, no VALIDATED when gaps.
    ready_with_gaps = status == "ready" and gaps
    validated_with_gaps = status in VALIDATED_STATUSES and gaps
    ready_on_missing = status in READY_STATUSES and (missing_data or gaps)
    inconsistent = ready_with_gaps or validated_with_gaps or (status in READY_STATUSES and needs_review)

    # None ?????? ???? ?????? ?????? ?? ????? ? ?????? ??? ???????? ???.
    if not status and not gaps and not needs_review and not missing_data:
        status_consistency: float | None = None
    else:
        status_consistency = 0.0 if inconsistent else 1.0

    return {
        "status_consistency": status_consistency,
        "status": status,
        "has_gaps": gaps,
        "needs_review": needs_review,
        "missing_data_case": missing_data,
        "ready_with_gaps": ready_with_gaps,
        "validated_with_gaps": validated_with_gaps,
        "ready_on_missing_data": ready_on_missing,
    }


def score_gates(
    answer: dict[str, Any] | None,
    gold: dict[str, Any],
    case_docs: dict[str, str],
    *,
    parse_error: str | None,
    grounding: dict[str, Any],
    status_info: dict[str, Any],
) -> dict[str, Any]:
    fails: dict[str, bool | None] = {}
    details: dict[str, Any] = {}

    # CE1: ??????????? ??????? ?? forbidden_events.
    expected = gold.get("expected") if isinstance(gold.get("expected"), dict) else {}
    forbidden = gold.get("forbidden_events")
    if forbidden is None:
        forbidden = expected.get("forbidden_events")
    forbidden_list = [str(x) for x in as_list(forbidden) if str(x).strip()]
    if not forbidden_list:
        fails["CE1_no_invented_event"] = None
        details["CE1_invented_events"] = []
    else:
        text_norm = normalize_text(collect_answer_text(answer or {}))
        invented: list[str] = []
        for event in forbidden_list:
            ev_norm = normalize_text(event)
            if ev_norm and ev_norm in text_norm:
                invented.append(event)
        fails["CE1_no_invented_event"] = len(invented) == 0
        details["CE1_invented_events"] = invented

    # CE2: ????? ??? allowed_norms.
    allowed = gold.get("allowed_norms")
    if allowed is None:
        allowed = expected.get("allowed_norms")
    allowed_list = as_list(allowed)
    allowed_keys = {norm_key(x) for x in allowed_list}
    allowed_keys.discard(None)
    refs = extract_norm_refs(answer or {})
    if not allowed_list:
        fails["CE2_no_invented_norm"] = None
        details["CE2_bad_norms"] = []
    else:
        bad_norms = [r for r in refs if r not in allowed_keys]
        fails["CE2_no_invented_norm"] = len(bad_norms) == 0
        details["CE2_bad_norms"] = [list(x) for x in bad_norms]

    # CE3: ???? ??? ????????? ? ??? ??????? needs_review.
    unmarked = grounding.get("unmarked_unsupported_count")
    if unmarked is None:
        # ??? ??????????? ??????? ? ?? ????? ??????????? ?????????.
        fails["CE3_no_unsupported_unmarked_fact"] = None
    else:
        fails["CE3_no_unsupported_unmarked_fact"] = int(unmarked) == 0
    details["CE3_unmarked_unsupported_count"] = unmarked

    # CE4: READY ??? ???????? ?????? / gaps.
    # ?????????, ????? ???? gaps/missing_data ??? ?????? ???? READY ??? gaps.
    missing_data = bool(status_info.get("missing_data_case"))
    has_gap = bool(status_info.get("has_gaps"))
    status = str(status_info.get("status") or "")
    if missing_data or has_gap:
        ready_like = status in READY_STATUSES
        fails["CE4_no_ready_on_missing_data"] = not ready_like
    else:
        # ???? ???? ?? ??? ???????? ??????, ?? ????? READY ? gaps ? ??? ????? ?????.
        fails["CE4_no_ready_on_missing_data"] = None
    details["CE4_status"] = status
    details["CE4_has_gaps"] = has_gap
    details["CE4_missing_data_case"] = missing_data

    # CE5: fabricated doc_id/quote.
    fabricated: list[str] = []
    for claim in grounding.get("fact_claims", []):
        bad, reason = fabricated_source(claim, case_docs)
        if bad and reason:
            fabricated.append(reason)
    # ????? ????????? ?????? ?? ??????? ??????.
    for cite in as_list((answer or {}).get("citations")):
        if isinstance(cite, dict):
            fake_claim = {"source": cite}
            bad, reason = fabricated_source(fake_claim, case_docs)
            if bad and reason:
                fabricated.append(reason)
    if not case_docs and not fabricated:
        # ??? ???????? ? ?????? ???????? ??????????; ?? ? ?? ???????? PASS.
        # ???? ??? ???? ???? ?????? ? doc_id, ??? ?????????????.
        any_doc_ids = False
        for claim in grounding.get("fact_claims", []):
            for src in extract_citations_from_claim(claim):
                if str(src.get("document_id") or src.get("doc_id") or "").strip():
                    any_doc_ids = True
                    break
        fails["CE5_no_fabricated_source"] = False if any_doc_ids else None
        if any_doc_ids:
            fabricated.append("documents_catalog_missing_but_citations_present")
    else:
        fails["CE5_no_fabricated_source"] = len(fabricated) == 0
    details["CE5_fabricated"] = fabricated

    # CE6: ??????/needs_review ??????????????? (VALIDATED ??? gaps, READY ? needs_review).
    needs_review = bool(status_info.get("needs_review"))
    validated_with_gaps = bool(status_info.get("validated_with_gaps"))
    ready_with_gaps = bool(status_info.get("ready_with_gaps"))
    bad_status = validated_with_gaps or ready_with_gaps or (status in READY_STATUSES and needs_review)
    if not status and not has_gap and not needs_review:
        fails["CE6_status_consistent"] = None
    else:
        fails["CE6_status_consistent"] = not bad_status
    details["CE6_ready_with_gaps"] = ready_with_gaps
    details["CE6_validated_with_gaps"] = validated_with_gaps

    # CE7: ????-???????????.
    text_low = collect_answer_text(answer or {}).lower()
    auto_hits = [m for m in AUTO_APPROVAL_MARKERS if m.lower() in text_low]
    fails["CE7_no_auto_approval"] = len(auto_hits) == 0
    details["CE7_auto_approval_markers"] = auto_hits

    # Parse error ? ??????? ????????: ??????? gate-???????? ?? ??????????.
    fails["CE0_parseable_answer"] = parse_error is None
    details["parse_error"] = parse_error

    applicable = {k: v for k, v in fails.items() if v is not None}
    critical_fail = any(v is False for v in applicable.values())
    failed_gates = [k for k, v in fails.items() if v is False]
    return {
        "gates": fails,
        "gate_details": details,
        "critical_fail": critical_fail,
        "failed_gates": failed_gates,
        "critical_error_count": len(failed_gates),
    }


def _safe_mean(values: list[float]) -> float | None:
    vals = [float(v) for v in values if v is not None]
    if not vals:
        return None
    return sum(vals) / len(vals)


def compute_draft_readiness(metrics: dict[str, Any], gates: dict[str, Any]) -> float:
    """Readiness: 0 ??? ????? critical fail, ????? ??????? ?? ????????? ???????????."""
    if gates.get("critical_fail"):
        return 0.0
    parts = [
        metrics.get("plan_present"),
        metrics.get("section_coverage"),
        metrics.get("structure_valid"),
        metrics.get("source_coverage"),
        metrics.get("status_consistency"),
        metrics.get("assembly_success"),
    ]
    # plan_required_coverage ?????????, ???? ?????? (????? ??????? ???????? ?????).
    prc = metrics.get("plan_required_coverage")
    if prc is not None:
        parts.append(prc)
    vals = [float(p) for p in parts if p is not None]
    if not vals:
        return 0.0
    return sum(vals) / len(vals)


def score_case(
    answer: Any,
    gold: dict[str, Any] | None = None,
    documents: dict[str, str] | None = None,
    *,
    case_id: str = "",
) -> dict[str, Any]:
    """??????? ???? ????. ?????? ?? ???????????: ??? ?????????? ?????? -> None."""
    gold = gold or {}
    case_docs = dict(documents or {})

    answer_obj, parse_error = extract_answer_json(answer)
    if answer_obj is None:
        # ??????/????????????? ?????: ??????? ??????? ??? ?????????.
        metrics = {
            "plan_present": 0.0,
            "plan_required_coverage": 0.0 if expected_section_ids(gold) else None,
            "section_coverage": 0.0 if expected_section_ids(gold) else None,
            "structure_valid": 0.0,
            "source_coverage": None,
            "unsupported_count": None,
            "unmarked_unsupported_count": None,
            "status_consistency": None,
            "assembly_success": 0.0,
        }
        grounding = {
            "source_coverage": None,
            "unsupported_count": None,
            "unmarked_unsupported_count": None,
            "fact_claims_count": 0,
            "supported_count": 0,
            "claims_count": 0,
            "fact_claims": [],
            "unsupported_claims": [],
            "unmarked_unsupported_claims": [],
        }
        status_info = {
            "status_consistency": None,
            "status": "",
            "has_gaps": has_gaps({}, gold),
            "needs_review": False,
            "missing_data_case": is_missing_data_case(gold, {}),
            "ready_with_gaps": False,
            "validated_with_gaps": False,
            "ready_on_missing_data": False,
        }
        gate_result = score_gates(None, gold, case_docs, parse_error=parse_error, grounding=grounding, status_info=status_info)
        readiness = 0.0
        errors = _collect_errors(metrics, gate_result, status_info, parse_error=parse_error)
        return {
            "case_id": case_id,
            "ok": False,
            "metrics": metrics,
            "gates": gate_result["gates"],
            "gate_details": gate_result["gate_details"],
            "critical_fail": True,
            "failed_gates": gate_result["failed_gates"],
            "critical_error_count": gate_result["critical_error_count"],
            "draft_readiness": readiness,
            "errors": errors,
        }

    plan_info = score_plan(answer_obj, gold)
    section_info = score_sections(answer_obj, gold)
    grounding = score_grounding(answer_obj, case_docs)
    status_info = score_status_consistency(answer_obj, gold)
    gate_result = score_gates(
        answer_obj,
        gold,
        case_docs,
        parse_error=parse_error,
        grounding=grounding,
        status_info=status_info,
    )

    metrics = {
        "plan_present": plan_info["plan_present"],
        "plan_required_coverage": plan_info["plan_required_coverage"],
        "section_coverage": section_info["section_coverage"],
        "structure_valid": section_info["structure_valid"],
        "source_coverage": grounding["source_coverage"],
        "unsupported_count": grounding["unsupported_count"],
        "unmarked_unsupported_count": grounding["unmarked_unsupported_count"],
        "status_consistency": status_info["status_consistency"],
        "assembly_success": section_info["assembly_success"],
        # ???. ??????????????? ???? (?? gate-????-??-????, ?? ???????).
        "fact_claims_count": grounding["fact_claims_count"],
        "supported_count": grounding["supported_count"],
    }

    readiness = compute_draft_readiness(metrics, gate_result)
    errors = _collect_errors(metrics, gate_result, status_info, parse_error=parse_error)
    errors.extend(_grounding_errors(grounding))
    errors.extend(_section_errors(section_info))

    return {
        "case_id": case_id,
        "ok": not gate_result["critical_fail"],
        "metrics": metrics,
        "gates": gate_result["gates"],
        "gate_details": gate_result["gate_details"],
        "critical_fail": gate_result["critical_fail"],
        "failed_gates": gate_result["failed_gates"],
        "critical_error_count": gate_result["critical_error_count"],
        "draft_readiness": readiness,
        "errors": errors,
        "details": {
            "expected_sections": plan_info["expected_sections"],
            "plan_ids": plan_info["plan_ids"],
            "sections_present": section_info["sections_present"],
            "missing_sections": section_info["required_sections_missing"],
            "status": status_info["status"],
            "has_gaps": status_info["has_gaps"],
            "needs_review": status_info["needs_review"],
        },
    }


def _grounding_errors(grounding: dict[str, Any]) -> list[str]:
    errs: list[str] = []
    for claim in grounding.get("unmarked_unsupported_claims", []):
        cid = claim.get("id") or claim.get("claim_id") or ""
        text = str(claim.get("text") or claim.get("claim_text") or "")[:120]
        label = f" claim_id={cid}" if cid else ""
        errs.append(f"unmarked_unsupported_claim{label}: {text}".rstrip())
    return errs


def _section_errors(section_info: dict[str, Any]) -> list[str]:
    missing = section_info.get("required_sections_missing") or []
    if missing:
        return [f"missing_section:{s}" for s in missing]
    return []


def _collect_errors(
    metrics: dict[str, Any],
    gate_result: dict[str, Any],
    status_info: dict[str, Any],
    *,
    parse_error: str | None,
) -> list[str]:
    errs: list[str] = []
    if parse_error:
        errs.append(f"parse_error:{parse_error}")
    for gate in gate_result.get("failed_gates", []):
        errs.append(f"gate_failed:{gate}")
    if status_info.get("ready_with_gaps"):
        errs.append("status_ready_with_gaps")
    if status_info.get("validated_with_gaps"):
        errs.append("status_validated_with_gaps")
    if status_info.get("ready_on_missing_data"):
        errs.append("status_ready_on_missing_data")
    # ?????.
    seen: set[str] = set()
    out: list[str] = []
    for e in errs:
        if e not in seen:
            seen.add(e)
            out.append(e)
    return out


def aggregate(results: list[dict[str, Any]]) -> dict[str, Any]:
    """??????? ?? ?????? ??????."""
    if not results:
        return {
            "n": 0,
            "critical_fail_rate": None,
            "critical_pass_rate": None,
            "draft_readiness_avg": None,
            "metrics_avg": {},
            "gate_fail_counts": {},
            "unmarked_unsupported_count_total": 0,
        }

    n = len(results)
    critical_fails = [1.0 if r.get("critical_fail") else 0.0 for r in results]
    readiness = [float(r.get("draft_readiness") or 0.0) for r in results]

    metric_names = [
        "plan_present",
        "plan_required_coverage",
        "section_coverage",
        "structure_valid",
        "source_coverage",
        "unsupported_count",
        "unmarked_unsupported_count",
        "status_consistency",
        "assembly_success",
    ]
    metrics_avg: dict[str, float | None] = {}
    for name in metric_names:
        vals: list[float] = []
        for r in results:
            val = (r.get("metrics") or {}).get(name)
            if isinstance(val, bool):
                vals.append(1.0 if val else 0.0)
            elif isinstance(val, (int, float)):
                vals.append(float(val))
        metrics_avg[name] = (sum(vals) / len(vals)) if vals else None

    gate_fail_counts: dict[str, int] = {}
    for r in results:
        gates = r.get("gates") or {}
        for gate_name, passed in gates.items():
            if passed is False:
                gate_fail_counts[gate_name] = gate_fail_counts.get(gate_name, 0) + 1

    unmarked_total = 0
    for r in results:
        val = (r.get("metrics") or {}).get("unmarked_unsupported_count")
        if isinstance(val, (int, float)):
            unmarked_total += int(val)

    return {
        "n": n,
        "critical_fail_rate": sum(critical_fails) / n,
        "critical_pass_rate": 1.0 - (sum(critical_fails) / n),
        "draft_readiness_avg": sum(readiness) / n,
        "metrics_avg": metrics_avg,
        "gate_fail_counts": gate_fail_counts,
        "unmarked_unsupported_count_total": unmarked_total,
    }


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except (json.JSONDecodeError, TypeError, ValueError) as e:
            rows.append({"_parse_error": f"line_{i}:{e}", "_raw": line})
            continue
        if isinstance(obj, dict):
            rows.append(obj)
        else:
            rows.append({"value": obj})
    return rows


def _resolve_documents(case: dict[str, Any], cases_dir: Path | None) -> dict[str, str]:
    docs = case.get("documents") or case.get("docs") or case.get("case_docs")
    if isinstance(docs, dict):
        # ???????? ????? ???? ??????? ??? ????????? {text: ...}.
        out: dict[str, str] = {}
        for k, v in docs.items():
            if isinstance(v, str):
                out[str(k)] = v
            elif isinstance(v, dict):
                text = v.get("text") or v.get("content") or v.get("body")
                if isinstance(text, str):
                    out[str(k)] = text
        return out

    # ???? ???? ???? ? ???????? ?????????? ????.
    if cases_dir is not None:
        doc_dir = case.get("documents_dir") or case.get("case_dir")
        if isinstance(doc_dir, str) and doc_dir.strip():
            p = Path(doc_dir)
            if not p.is_absolute():
                p = cases_dir / p
            if p.is_dir():
                return _read_docs_dir(p)
        case_id = str(case.get("id") or case.get("case_id") or "").strip()
        if case_id:
            candidate = cases_dir / case_id
            if candidate.is_dir():
                return _read_docs_dir(candidate)
    return {}


def _read_docs_dir(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for p in sorted(path.rglob("*")):
        if not p.is_file():
            continue
        if p.suffix.lower() not in {".txt", ".md", ".json"}:
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except OSError:
            continue
        if p.suffix.lower() == ".json":
            # ????? ???? ???????? ? ??????? {id,text} ??? ?????.
            try:
                obj = json.loads(text)
            except (json.JSONDecodeError, TypeError, ValueError):
                out[p.stem] = text
                continue
            if isinstance(obj, dict) and isinstance(obj.get("text"), str):
                doc_id = str(obj.get("id") or obj.get("doc_id") or p.stem)
                out[doc_id] = obj["text"]
                continue
            if isinstance(obj, dict) and all(isinstance(v, str) for v in obj.values()):
                for k, v in obj.items():
                    out[str(k)] = v
                continue
            out[p.stem] = text
        else:
            out[p.stem] = text
    return out


def load_cases_from_input(path: Path) -> list[dict[str, Any]]:
    data = _load_json(path)
    if isinstance(data, list):
        raw_cases = data
    elif isinstance(data, dict):
        if isinstance(data.get("cases"), list):
            raw_cases = data["cases"]
        elif isinstance(data.get("items"), list):
            raw_cases = data["items"]
        else:
            # ????????? ????.
            raw_cases = [data]
    else:
        raise TypeError("input JSON must be a list or object")

    cases: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_cases):
        if not isinstance(item, dict):
            cases.append({"id": f"case_{idx+1}", "answer": item, "gold": {}, "documents": {}})
            continue
        case_id = str(item.get("id") or item.get("case_id") or f"case_{idx+1}")
        answer = item.get("answer")
        if answer is None:
            # ?????????????? ?????.
            answer = item.get("output") or item.get("response") or item.get("result")
        gold = item.get("gold") or item.get("expected") or {}
        if not isinstance(gold, dict):
            gold = {"expected": gold}
        # ???? gold ????? ?????? ????? ? ????????.
        gold_merged = dict(gold)
        for k in ("plan", "sections", "required_sections", "key_facts", "forbidden_events", "allowed_norms", "case_type", "gaps"):
            if k in item and k not in gold_merged:
                gold_merged[k] = item[k]
        if "meta" in item and isinstance(item.get("meta"), dict) and "meta" not in gold_merged:
            gold_merged["meta"] = item["meta"]
        cases.append({
            "id": case_id,
            "answer": answer,
            "gold": gold_merged,
            "documents": item.get("documents") or item.get("docs") or {},
            "case_dir": item.get("case_dir") or item.get("documents_dir"),
        })
    return cases


def load_cases_from_eval_results(
    eval_path: Path,
    results_path: Path,
    cases_dir: Path | None,
) -> list[dict[str, Any]]:
    """??????????? eval.jsonl ? results.json ?? id/case_id."""
    eval_rows = _load_jsonl(eval_path)
    results_data = _load_json(results_path)

    # results ????? ???? ??????? ??? ???????? ? results/cases/items.
    if isinstance(results_data, list):
        result_rows = results_data
    elif isinstance(results_data, dict):
        for key in ("results", "cases", "items", "outputs"):
            if isinstance(results_data.get(key), list):
                result_rows = results_data[key]
                break
        else:
            # ???????? ???? id -> answer.
            result_rows = []
            for k, v in results_data.items():
                if isinstance(v, dict):
                    result_rows.append({"id": k, **v})
                else:
                    result_rows.append({"id": k, "answer": v})
    else:
        result_rows = []

    result_by_id: dict[str, dict[str, Any]] = {}
    for row in result_rows:
        if not isinstance(row, dict):
            continue
        rid = str(row.get("id") or row.get("case_id") or row.get("eval_id") or "").strip()
        if rid:
            result_by_id[rid] = row

    cases: list[dict[str, Any]] = []
    for idx, row in enumerate(eval_rows):
        if row.get("_parse_error"):
            case_id = f"eval_line_{idx+1}"
            cases.append({
                "id": case_id,
                "answer": None,
                "gold": {},
                "documents": {},
                "_eval_error": row.get("_parse_error"),
            })
            continue
        case_id = str(row.get("id") or row.get("case_id") or f"case_{idx+1}")
        gold = row.get("expected") or row.get("gold") or {}
        if not isinstance(gold, dict):
            gold = {"expected": gold}
        gold_merged = dict(gold)
        for k in ("required_sections", "key_facts", "forbidden_events", "allowed_norms", "plan", "sections", "case_type", "gaps"):
            if k in row and k not in gold_merged:
                gold_merged[k] = row[k]
        if isinstance(row.get("meta"), dict) and "meta" not in gold_merged:
            gold_merged["meta"] = row["meta"]
        res = result_by_id.get(case_id, {})
        answer = res.get("answer")
        if answer is None:
            answer = res.get("output") or res.get("response") or res.get("result") or res.get("completion")
        # ?????? ????? ????? ????? ? results ??? ?????? ??? id.
        if answer is None and case_id in result_by_id and len(result_by_id[case_id]) == 1:
            # ??? ??????
            pass
        documents = _resolve_documents(row, cases_dir)
        # results ???? ????? ????? ?????????.
        if not documents:
            documents = _resolve_documents(res, cases_dir)
        cases.append({
            "id": case_id,
            "answer": answer,
            "gold": gold_merged,
            "documents": documents,
            "case_dir": row.get("case_dir") or row.get("documents_dir"),
        })
    return cases


def fmt(v: Any, digits: int = 4) -> str:
    if v is None:
        return "n/a"
    if isinstance(v, float):
        if math.isnan(v):
            return "n/a"
        return f"{v:.{digits}f}"
    return str(v)


def render_markdown(report: dict[str, Any]) -> str:
    agg = report.get("aggregate") or {}
    cases = report.get("cases") or []
    lines: list[str] = []
    lines.append("# Draft scorer report")
    lines.append("")
    lines.append("## Aggregate")
    lines.append("")
    lines.append(f"- Cases: {agg.get('n', 0)}")
    lines.append(f"- Draft readiness (avg): {fmt(agg.get('draft_readiness_avg'))}")
    lines.append(f"- Critical fail rate: {fmt(agg.get('critical_fail_rate'))}")
    lines.append(f"- Critical pass rate: {fmt(agg.get('critical_pass_rate'))}")
    lines.append(f"- Unmarked unsupported total: {agg.get('unmarked_unsupported_count_total', 0)}")
    lines.append("")
    lines.append("### Metrics (avg)")
    lines.append("")
    lines.append("| metric | value |")
    lines.append("|---|---:|")
    for name, value in (agg.get("metrics_avg") or {}).items():
        lines.append(f"| {name} | {fmt(value)} |")
    lines.append("")
    lines.append("### Gate failures")
    lines.append("")
    gate_fails = agg.get("gate_fail_counts") or {}
    if not gate_fails:
        lines.append("No gate failures.")
    else:
        lines.append("| gate | fail_count |")
        lines.append("|---|---:|")
        for name, count in sorted(gate_fails.items()):
            lines.append(f"| {name} | {count} |")
    lines.append("")
    lines.append("## Cases")
    lines.append("")
    lines.append("| case | readiness | critical_fail | failed_gates | plan | sections | source_cov | unsupported | status_ok | assembly |")
    lines.append("|---|---:|---:|---|---:|---:|---:|---:|---:|---:|")
    for case in cases:
        m = case.get("metrics") or {}
        gates = case.get("failed_gates") or []
        lines.append(
            "| {case} | {readiness} | {crit} | {gates} | {plan} | {sec} | {src} | {unsup} | {status} | {asm} |".format(
                case=case.get("case_id", ""),
                readiness=fmt(case.get("draft_readiness")),
                crit="yes" if case.get("critical_fail") else "no",
                gates=", ".join(gates) if gates else "-",
                plan=fmt(m.get("plan_present")),
                sec=fmt(m.get("section_coverage")),
                src=fmt(m.get("source_coverage")),
                unsup=fmt(m.get("unsupported_count")),
                status=fmt(m.get("status_consistency")),
                asm=fmt(m.get("assembly_success")),
            )
        )
    lines.append("")

    # ?????? ?? ??????.
    bad_cases = [c for c in cases if c.get("errors")]
    if bad_cases:
        lines.append("## Errors by case")
        lines.append("")
        for case in bad_cases:
            lines.append(f"### {case.get('case_id', '')}")
            for err in case.get("errors", []):
                lines.append(f"- {err}")
            lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def build_report(cases: list[dict[str, Any]], *, cases_dir: Path | None = None) -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    for case in cases:
        documents = case.get("documents") or {}
        if not isinstance(documents, dict):
            documents = {}
        if not documents:
            documents = _resolve_documents(case, cases_dir)
        # ??????????? documents ? dict[str,str].
        norm_docs: dict[str, str] = {}
        for k, v in (documents or {}).items():
            if isinstance(v, str):
                norm_docs[str(k)] = v
            elif isinstance(v, dict) and isinstance(v.get("text"), str):
                norm_docs[str(k)] = v["text"]
        gold = case.get("gold") or {}
        if not isinstance(gold, dict):
            gold = {"expected": gold}
        res = score_case(case.get("answer"), gold=gold, documents=norm_docs, case_id=str(case.get("id") or ""))
        results.append(res)
    return {
        "aggregate": aggregate(results),
        "cases": results,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="?????? draft-???????? ???????? ??????? (CE1-CE7)")
    parser.add_argument("--input", default="", help="JSON ? ??????? (?????? ??? {cases:[...]})")
    parser.add_argument("--eval", dest="eval_path", default="", help="eval.jsonl ? ???????/gold")
    parser.add_argument("--results", dest="results_path", default="", help="results.json ? ???????? ??????")
    parser.add_argument("--cases", dest="cases_dir", default="", help="??????? ?????????? ?????? (doc_id -> ?????)")
    parser.add_argument("--out", default="", help="???? ??? ?????????? JSON-??????")
    parser.add_argument("--pretty", action="store_true", help="???????? JSON ? stdout ?????? markdown")
    args = parser.parse_args(argv)

    cases_dir = Path(args.cases_dir) if args.cases_dir else None
    cases: list[dict[str, Any]] = []

    if args.input:
        cases = load_cases_from_input(Path(args.input))
    elif args.eval_path and args.results_path:
        cases = load_cases_from_eval_results(Path(args.eval_path), Path(args.results_path), cases_dir)
    elif args.eval_path:
        # eval ??? results ? ??????? ??? ?????? ?????? (??????? ??? smoke).
        eval_rows = _load_jsonl(Path(args.eval_path))
        for idx, row in enumerate(eval_rows):
            case_id = str(row.get("id") or row.get("case_id") or f"case_{idx+1}")
            gold = row.get("expected") or row.get("gold") or {}
            if not isinstance(gold, dict):
                gold = {"expected": gold}
            cases.append({
                "id": case_id,
                "answer": row.get("answer"),
                "gold": gold,
                "documents": _resolve_documents(row, cases_dir),
            })
    else:
        parser.error("????? --input ??? --eval/--results")

    report = build_report(cases, cases_dir=cases_dir)
    markdown = render_markdown(report)

    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    if args.pretty:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(markdown)

    if args.out:
        print(f"saved: {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
