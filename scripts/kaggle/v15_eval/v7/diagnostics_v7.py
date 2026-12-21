"""V7-диагностика draft-кейсов: grounded fact coverage и citation relevance.

Модуль детерминированный (stdlib only), без LLM/эмбеддингов/сети.
Правила метрик зафиксированы заранее (см. README.md в этом каталоге) и не
подгоняются под результаты прогона или конкретные кейсы.

Поведение существующей диагностики (strict/atomic/verdict/run_error) не
дублируется: используется делегирование в scripts.kaggle.v15_eval.draft_diagnostics.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

# Импорт базовой диагностики без изменения её кода (делегирование, не копипаста).
_REPO_ROOT = Path(__file__).resolve().parents[4]
import sys

if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

try:
    from scripts.kaggle.v15_eval import draft_diagnostics as base
except ModuleNotFoundError:  # pragma: no cover - fallback для запуска без пакета scripts
    import importlib.util

    _base_path = Path(__file__).resolve().parents[1] / "draft_diagnostics.py"
    _spec = importlib.util.spec_from_file_location("_v15_draft_diagnostics_base", _base_path)
    if _spec is None or _spec.loader is None:
        raise
    base = importlib.util.module_from_spec(_spec)
    sys.modules[_spec.name] = base
    _spec.loader.exec_module(base)

RUN_ERROR_MARKER = base.RUN_ERROR_MARKER

# --- Фиксированные правила (не менять после прогона) ---

# Минимальная длина нормализованной цитаты, чтобы она считалась содержательной.
# Короткие фрагменты (заголовки документов, "Исковое заявление", номера)
# не подтверждают факт и отсекаются этим порогом.
MIN_QUOTE_NORM_LEN = 25

# Документы-шапки: метаданные дела, а не доказательство факта.
# Правило детерминированное и не зависит от case_id.
CASE_INFO_MARKERS = ("00_case_info", "case_info", "case-info", "caseinfo")

# Заголовки документов — нерелевантные цитаты даже если doc_id содержательный.
# Список общий (типы документов), без привязки к кейсам/суммам/формулировкам.
HEADER_PATTERNS = (
    re.compile(r"^исковое\s+заявлен"),
    re.compile(r"^заявлен"),
    re.compile(r"^протокол\s+судебн"),
    re.compile(r"^определен"),
    re.compile(r"^решени"),
    re.compile(r"^апелляционн"),
    re.compile(r"^кассационн"),
    re.compile(r"^ходатайств"),
    re.compile(r"^отзыв"),
    re.compile(r"^приложен"),
)


_CLAIM_DOC_MARKERS = (
    "claim", "isk", "iskov", "исков", "претенз", "zayavlenie-o-vzysk",
)
_PROCESS_DOC_MARKERS = (
    "protocol", "protokol", "протокол",
    "vozrazhen", "возраж", "otzyv", "отзыв",
    "zayavlen", "заявлен", "hodata", "ходатай",
    "opredelen", "определен",
    "reshen", "решен",
    "appeal", "apelly", "апелл",
)


def _norm_doc_id(doc_id: str) -> str:
    return base.normalize_doc_id(doc_id)


def _is_case_info_doc(doc_id: str) -> bool:
    norm = _norm_doc_id(doc_id)
    return any(marker in norm for marker in CASE_INFO_MARKERS)


def _is_claim_doc(doc_id: str, documents: dict[str, str]) -> bool:
    norm = _norm_doc_id(doc_id)
    if any(marker in norm for marker in _CLAIM_DOC_MARKERS):
        return True
    # Content fallback (generic): look at beginning of the document.
    text = _doc_text_for_id(doc_id, documents)
    if not text:
        return False
    head = base.normalize_text(text[:1200])
    claim_signals = ("исковое заявление", "заявление о взыскании", "прошу взыскать", "прошу суд")
    return any(sig in head for sig in claim_signals)


def _is_process_doc(doc_id: str, documents: dict[str, str]) -> bool:
    norm = _norm_doc_id(doc_id)
    if any(marker in norm for marker in _PROCESS_DOC_MARKERS):
        return True
    text = _doc_text_for_id(doc_id, documents)
    if not text:
        return False
    head = base.normalize_text(text[:1500])
    process_signals = (
        "протокол судебного заседания", "протокол",
        "возражение", "отзыв",
        "ходатайство", "заявление", "определение",
        "апелляционная", "судебное",
    )
    return any(sig in head for sig in process_signals)


def _is_header_quote(quote: str) -> bool:
    norm = base.normalize_text(quote)
    if len(norm) < MIN_QUOTE_NORM_LEN:
        return True
    words = norm.split()
    if len(words) <= 3:
        for pattern in HEADER_PATTERNS:
            if pattern.search(norm):
                return True
    for pattern in HEADER_PATTERNS:
        if pattern.search(norm) and len(words) <= 6:
            return True
    return False


def _normalize_for_match(text: str) -> str:
    """Нормализация для проверки вхождения quote/факта в документ."""
    return base.normalize_text(text)


def load_fact_map(path: Path) -> dict[str, Any]:
    """Загружает sidecar-карту факт->doc_id.

    Формат зафиксирован заранее: строится из eval-записи/expected, не из ответов
    модели. См. build_fact_map() и README.md.
    """
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("cases"), list):
        raise TypeError("fact_map must be an object with 'cases' list")
    return data


def build_fact_map(eval_records: list[dict[str, Any]]) -> dict[str, Any]:
    """Строит sidecar-карту факт->doc_id из eval-записей (только expected).

    Источник: expected.key_facts + expected.gold_docs. Ответы модели не
    используются. При неоднозначном соответствии (несколько gold_docs на факт
    без позиционного соответствия) в allowed_doc_ids попадают все gold_docs
    кейса — это консервативное правило, зафиксированное заранее.
    """
    cases: list[dict[str, Any]] = []
    for record in eval_records:
        if not isinstance(record, dict) or record.get("task") != "draft":
            continue
        expected = record.get("expected")
        if not isinstance(expected, dict):
            continue
        key_facts = expected.get("key_facts")
        if isinstance(key_facts, str):
            key_facts = [key_facts]
        facts = [str(item) for item in (key_facts or []) if str(item).strip()]
        gold_docs_raw = expected.get("gold_docs")
        gold_docs = (
            [str(item) for item in gold_docs_raw if str(item).strip()]
            if isinstance(gold_docs_raw, list)
            else []
        )
        fact_entries: dict[str, dict[str, Any]] = {}
        for index in range(len(facts)):
            if index < len(gold_docs):
                allowed = [gold_docs[index]]
            else:
                # Нет позиционного соответствия — допускаем все gold_docs кейса.
                # Правило заранее: не угадываем документ по ответу модели.
                allowed = list(gold_docs)
            fact_entries[str(index)] = {"allowed_doc_ids": allowed}
        cases.append(
            {
                "id": str(record.get("id") or ""),
                "case_id": str(record.get("case_id") or ""),
                "split": record.get("split"),
                "facts": fact_entries,
                "gold_docs": list(gold_docs),
            }
        )
    return {
        "version": 1,
        "source": "eval records: expected.key_facts + expected.gold_docs (no model answers)",
        "cases": cases,
    }


def _fact_map_for_case(
    fact_map: dict[str, Any] | None, case_id: str
) -> dict[str, dict[str, Any]] | None:
    if not isinstance(fact_map, dict):
        return None
    cases = fact_map.get("cases")
    if not isinstance(cases, list):
        return None
    for item in cases:
        if isinstance(item, dict) and str(item.get("id") or "") == case_id:
            facts = item.get("facts")
            if isinstance(facts, dict):
                return {str(k): v for k, v in facts.items() if isinstance(v, dict)}
            return {}
    return None


def _allowed_doc_ids(fact_entry: dict[str, Any]) -> list[str]:
    raw = fact_entry.get("allowed_doc_ids")
    if not isinstance(raw, list):
        return []
    return [str(item) for item in raw if str(item).strip()]


def load_case_documents(case_id: str, cases_dir: Path) -> dict[str, str]:
    """Загружает тексты документов дела из pilot case JSON.

    Возвращает mapping doc_id -> text. Используется только для детерминированной
    проверки вхождения quote в документ (без сети).
    """
    path = cases_dir / f"{case_id}.json"
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    docs = data.get("docs")
    if not isinstance(docs, list):
        return {}
    result: dict[str, str] = {}
    for doc in docs:
        if not isinstance(doc, dict):
            continue
        doc_id = doc.get("doc_id")
        text = doc.get("text")
        if isinstance(doc_id, str) and doc_id.strip() and isinstance(text, str):
            result[doc_id] = text
    return result


def load_case_documents_from_record(record: dict[str, Any]) -> dict[str, str]:
    """Извлекает тексты документов из tool-сообщений eval-записи.

    Fallback, когда case JSON недоступен. Берёт только уже присутствующие
    в записи результаты инструментов (детерминированно, без сети).
    """
    messages = record.get("messages")
    if not isinstance(messages, list):
        return {}
    docs: dict[str, str] = {}
    for message in messages:
        if not isinstance(message, dict) or message.get("role") != "tool":
            continue
        content = message.get("content")
        if not isinstance(content, str) or not content.strip():
            continue
        doc_id: str | None = None
        text = content
        try:
            payload = json.loads(content)
        except json.JSONDecodeError:
            payload = None
        if isinstance(payload, dict):
            cmd = payload.get("command")
            if isinstance(cmd, str):
                m = re.search(r"\b(?:browse|cat|grep)\s+([A-Za-z0-9_.\-]+)", cmd)
                if m:
                    doc_id = m.group(1)
            output = payload.get("output")
            if isinstance(output, str):
                text = output
            elif isinstance(payload.get("text"), str):
                text = str(payload["text"])
        if doc_id and len(text) >= len(docs.get(doc_id, "")):
            docs[doc_id] = text
    return docs


def _doc_text_for_id(doc_id: str, documents: dict[str, str]) -> str | None:
    """Возвращает текст документа по doc_id с нормализацией id."""
    if doc_id in documents:
        return documents[doc_id]
    norm = base.normalize_doc_id(doc_id)
    for key, value in documents.items():
        if base.normalize_doc_id(key) == norm:
            return value
    for key, value in documents.items():
        key_norm = base.normalize_doc_id(key)
        if not key_norm:
            continue
        if norm.endswith(key_norm) or key_norm.endswith(norm):
            return value
    return None


def _quote_in_doc(quote: str, doc_id: str, documents: dict[str, str]) -> bool | None:
    """Проверяет, что нормализованная quote содержится в тексте документа.

    Возвращает None, если текст документа недоступен (NO_DATA), иначе bool.
    """
    text = _doc_text_for_id(doc_id, documents)
    if text is None:
        return None
    needle = _normalize_for_match(quote)
    if not needle:
        return False
    return needle in _normalize_for_match(text)


def _collect_citations(record: dict[str, Any]) -> list[dict[str, Any]]:
    """Собирает цитаты из record.citations (структурированные)."""
    citations = record.get("citations")
    if not isinstance(citations, list):
        return []
    result: list[dict[str, Any]] = []
    for citation in citations:
        if isinstance(citation, dict):
            result.append(citation)
    return result


def _citation_doc_id(citation: dict[str, Any]) -> str:
    value = citation.get("doc_id")
    return value if isinstance(value, str) else ""


def _citation_quote(citation: dict[str, Any]) -> str:
    # base.citation_quote() exists in some versions; fall back to local extraction.
    fn = getattr(base, "citation_quote", None)
    if callable(fn):
        try:
            value = fn(citation)
        except (AttributeError, TypeError, ValueError):
            value = None
        if isinstance(value, str) and value.strip():
            return value
    if not isinstance(citation, dict):
        return ""
    for key in ("quote", "snippet", "text"):
        value = citation.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return ""


def _is_relevant_citation(
    citation: dict[str, Any],
    gold_docs: list[str],
    documents: dict[str, str],
) -> tuple[bool | None, str]:
    """Classify citation relevance.

    Returns (is_relevant, reason). is_relevant is None when the document text is
    unavailable (NO_DATA) rather than a relevance failure.
    """
    doc_id = _citation_doc_id(citation)
    quote = _citation_quote(citation)

    if not doc_id.strip():
        return False, "missing_doc_id"
    if _is_case_info_doc(doc_id):
        return False, "case_info_doc"
    if not quote.strip():
        return False, "empty_quote"
    if _is_header_quote(quote):
        return False, "header_or_short_quote"
    if not gold_docs:
        return None, "no_gold_docs"
    if not base.doc_id_matches_gold(doc_id, gold_docs):
        return False, "doc_not_in_gold"

    in_doc = _quote_in_doc(quote, doc_id, documents)
    if in_doc is None:
        return None, "doc_text_unavailable"
    if not in_doc:
        return False, "quote_not_in_doc"
    return True, "ok"


def evaluate_citation_relevance(
    record: dict[str, Any],
    eval_record: dict[str, Any] | None,
    documents: dict[str, str],
) -> dict[str, Any]:
    """Evaluate citation relevance (V7-F)."""
    expected = (eval_record or {}).get("expected")
    gold_docs_raw = expected.get("gold_docs") if isinstance(expected, dict) else None
    gold_docs = (
        [str(item) for item in gold_docs_raw if str(item).strip()]
        if isinstance(gold_docs_raw, list)
        else []
    )
    citations = _collect_citations(record)
    reasons: dict[str, int] = {}
    relevant = 0
    known = 0
    unknown = 0
    for citation in citations:
        ok, reason = _is_relevant_citation(citation, gold_docs, documents)
        reasons[reason] = reasons.get(reason, 0) + 1
        if ok is None:
            unknown += 1
            continue
        known += 1
        if ok:
            relevant += 1

    total = len(citations)
    if not gold_docs:
        rate: float | None = None
        status = "NO_DATA"
    elif total == 0:
        rate = None
        status = "NO_CITATIONS"
    elif known == 0:
        rate = None
        status = "NO_DATA"
    else:
        rate = relevant / known
        status = "OK" if unknown == 0 else "PARTIAL_NO_DATA"

    return {
        "citation_relevance_rate": rate,
        "citation_relevance_status": status,
        "citation_relevant_hits": relevant,
        "citation_total": total,
        "citation_known_total": known,
        "citation_unknown_total": unknown,
        "citation_relevance_reasons": reasons,
    }


def _answer_candidates_no_citations(record: dict[str, Any]) -> list[str]:
    """Answer-side candidates only (no citation quotes).

    Prevents circular credit where a citation quote itself is treated as the answer
    containing the fact.
    """
    candidates: list[str] = []
    answer_text = record.get("answer_text")
    if isinstance(answer_text, str) and answer_text.strip():
        candidates.append(answer_text)
    answer_json = record.get("answer_json")
    if isinstance(answer_json, dict):
        answer_field = answer_json.get("answer")
        if isinstance(answer_field, str) and answer_field.strip():
            candidates.append(answer_field)
        for key in ("facts", "items", "draft_facts"):
            items = answer_json.get(key)
            if not isinstance(items, list):
                continue
            for item in items:
                if isinstance(item, dict):
                    for field_name in ("fact", "text", "value", "claim"):
                        value = item.get(field_name)
                        if isinstance(value, str) and value.strip():
                            candidates.append(value)
                            break
                elif isinstance(item, str) and item.strip():
                    candidates.append(item)
    return candidates


def _extract_number_atoms(text: str) -> set[str]:
    """Extract comparable number atoms from raw text.

    Uses amount-aware parsing for money (kopecks) so "9 918,68" and "9918.68"
    map to the same atom. Also collects plain integer tokens for ids/dates/counts.
    Avoids treating date fragments as money.
    """
    source = text or ""
    atoms: set[str] = {str(v) for v in _amount_to_cents(source)}
    # Plain integers for non-money facts.
    for m in re.finditer(r"(?<!\d)\d[\d\s\u00a0\u202f\u2009]*\d(?!\d)|(?<!\d)\d(?!\d)", source):
        raw = re.sub(r"[\s\u00a0\u202f\u2009]", "", m.group(0))
        if not raw.isdigit():
            continue
        if _looks_like_date_fragment(source, m.start(), m.end()):
            continue
        atoms.add(raw)
    return atoms


def _fact_has_atomic_support(fact: str, candidates: list[str]) -> bool:
    """Atomic support: fact numbers/keywords are present in answer-side candidates."""
    haystack_raw = " ".join(candidates)
    haystack_norm = base.normalize_text(haystack_raw)
    if not haystack_norm and not haystack_raw.strip():
        return False
    needle = base.normalize_text(fact)
    if needle and needle in haystack_norm:
        return True
    fact_numbers = _extract_number_atoms(fact)
    fact_words = set(base._WORD_RE.findall(base.normalize_text(fact)))
    if not fact_numbers and not fact_words:
        # Fallback: short/non-word fact - require normalized substring.
        return bool(needle) and needle in haystack_norm
    haystack_numbers = _extract_number_atoms(haystack_raw)
    haystack_words = set(base._WORD_RE.findall(haystack_norm))
    numbers_ok = fact_numbers.issubset(haystack_numbers) if fact_numbers else True
    if not numbers_ok:
        return False
    if not fact_words:
        return True
    word_hits = len(fact_words & haystack_words)
    threshold = len(fact_words) if len(fact_words) <= 3 else max(2, (len(fact_words) + 1) // 2)
    return word_hits >= threshold


def _quote_supports_fact(fact: str, quote: str) -> bool:
    """Check that a quote actually confirms this fact (not just any quote from allowed doc).

    Generic rule: quote must carry the fact key atoms. For numeric facts, all fact
    numbers must appear in the quote. For non-numeric facts, require meaningful word overlap.
    """
    quote_norm = base.normalize_text(quote)
    if not quote_norm:
        return False
    fact_norm = base.normalize_text(fact)
    if fact_norm and fact_norm in quote_norm:
        return True
    fact_numbers = _extract_number_atoms(fact)
    fact_words = set(base._WORD_RE.findall(base.normalize_text(fact)))
    if not fact_numbers and not fact_words:
        return False
    quote_numbers = _extract_number_atoms(quote)
    quote_words = set(base._WORD_RE.findall(quote_norm))
    if fact_numbers:
        if not fact_numbers.issubset(quote_numbers):
            return False
        # Numbers match; require at least some lexical overlap when words exist.
        if not fact_words:
            return True
        word_hits = len(fact_words & quote_words)
        threshold = 1 if len(fact_words) <= 4 else max(2, (len(fact_words) + 1) // 3)
        return word_hits >= threshold
    # No numbers: rely on word overlap.
    if not fact_words:
        return False
    word_hits = len(fact_words & quote_words)
    threshold = len(fact_words) if len(fact_words) <= 3 else max(2, (len(fact_words) + 1) // 2)
    return word_hits >= threshold


def evaluate_grounded_fact_coverage(
    record: dict[str, Any],
    eval_record: dict[str, Any] | None,
    documents: dict[str, str],
    fact_map: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Per-fact grounded coverage (V7-F).

    A fact is GROUNDED only when:
    (a) the fact's atoms are present in the ANSWER (answer_text / answer_json facts/items),
        NOT only inside a citation quote;
    (b) there is a citation with doc_id allowed by the fact map;
    (c) the citation quote is present in the actual document text; and
    (d) the citation quote itself confirms the fact's key atoms (not an unrelated quote
        from the same allowed document).
    """
    case_id = str(record.get("id") or "")
    expected = (eval_record or {}).get("expected")
    key_facts = expected.get("key_facts") if isinstance(expected, dict) else None
    if isinstance(key_facts, str):
        key_facts = [key_facts]
    facts = [str(item) for item in (key_facts or []) if str(item).strip()]

    if not facts:
        return {
            "grounded_fact_coverage": None,
            "grounded_fact_status": "NO_DATA",
            "grounded_fact_hits": 0,
            "grounded_fact_total": 0,
            "grounded_fact_details": [],
        }

    case_map = _fact_map_for_case(fact_map, case_id)
    # IMPORTANT: answer-side only; citation quotes are evidence, not the answer.
    answer_candidates = _answer_candidates_no_citations(record)
    citations = _collect_citations(record)

    details: list[dict[str, Any]] = []
    hits = 0
    no_data = False

    for index, fact in enumerate(facts):
        fact_entry = (case_map or {}).get(str(index), {})
        allowed = _allowed_doc_ids(fact_entry)
        atomic_ok = _fact_has_atomic_support(fact, answer_candidates)

        supporting: list[dict[str, str]] = []
        doc_unavailable = False
        for citation in citations:
            doc_id = _citation_doc_id(citation)
            quote = _citation_quote(citation)
            if not doc_id.strip() or not quote.strip():
                continue
            if _is_case_info_doc(doc_id):
                continue
            if _is_header_quote(quote):
                continue
            if not allowed:
                continue
            if not base.doc_id_matches_gold(doc_id, allowed):
                continue
            if not _quote_supports_fact(fact, quote):
                continue
            in_doc = _quote_in_doc(quote, doc_id, documents)
            if in_doc is None:
                doc_unavailable = True
                continue
            if in_doc:
                supporting.append({"doc_id": doc_id, "quote": quote})

        if not allowed:
            status = "NO_DATA"
            no_data = True
        elif not atomic_ok:
            status = "NO_ATOMIC_SUPPORT"
        elif not supporting:
            if doc_unavailable:
                # We saw an allowed citation whose quote may support the fact but doc text missing.
                status = "NO_DATA"
                no_data = True
            else:
                status = "NO_SUPPORTING_CITATION"
        else:
            status = "GROUNDED"
            hits += 1

        details.append(
            {
                "fact_index": index,
                "status": status,
                "atomic_support": atomic_ok,
                "allowed_doc_ids": allowed,
                "supporting_citations": supporting[:2],
            }
        )

    total = len(facts)
    if no_data and hits == 0:
        coverage: float | None = None
        overall = "NO_DATA"
    elif no_data:
        coverage = None
        overall = "PARTIAL_NO_DATA"
    else:
        coverage = hits / total if total else None
        overall = "OK"

    return {
        "grounded_fact_coverage": coverage,
        "grounded_fact_status": overall,
        "grounded_fact_hits": hits,
        "grounded_fact_total": total,
        "grounded_fact_details": details,
    }



# --- Amount / process checks (V7-F slots) ---

# Money-like token: digits with spaces, decimal separator + 2 digits.
# Post-filter rejects date fragments (dd.mm.yyyy) to avoid "10.02.2024" -> 1002 kop.
_AMOUNT_TOKEN_RE = re.compile(
    r"(?<!\d)(\d[\d\s\u00a0\u202f\u2009]*[\.,]\s?\d{2})(?!\d)"
)
# Rubles + kopecks, allowing words/parenthesized text between rubles and kopecks
# (e.g. "90 000 (девяносто тысяч) рублей 00 копеек") and optional space after decimal sep.
_AMOUNT_RUB_KOP_RE = re.compile(
    r"(?<!\d)(\d[\d\s\u00a0\u202f\u2009]*)\s*"
    r"(?:\([^)]{0,80}\)\s*)?"
    r"(?:руб(?:л(?:ей|я|ь))?\.?|р\.?)\s*"
    r"(?:\([^)]{0,80}\)\s*)?"
    r"(\d{1,2})\s*"
    r"(?:коп(?:е(?:ек|йки|йка))?\.?)",
    re.IGNORECASE,
)
_DATE_LIKE_RE = re.compile(
    r"(?<!\d)\d{1,2}[./-]\d{1,2}[./-]\d{2,4}(?!\d)"
)

def _looks_like_date_fragment(text: str, start: int, end: int) -> bool:
    """Reject amount tokens that are part of a date (dd.mm.yyyy / yyyy-mm-dd etc.)."""
    window_start = max(0, start - 6)
    window_end = min(len(text), end + 6)
    window = text[window_start:window_end]
    for m in _DATE_LIKE_RE.finditer(window):
        abs_start = window_start + m.start()
        abs_end = window_start + m.end()
        if abs_start <= start and end <= abs_end:
            if re.search(r"\b\d{4}\b", m.group(0)):
                return True
            if abs_end - abs_start >= 8:
                return True
    before = text[start - 1] if start > 0 else ""
    after = text[end] if end < len(text) else ""
    if after in "./-" and re.match(r"\d", before or ""):
        return True
    return bool(before in "./-" and end < len(text))


def _amount_to_cents(text: str) -> set[int]:
    """Extract money amounts from text as integer kopecks/cents.

    Handles "9 918,68 руб.", "9918.68", "9 918 руб. 68 коп.", and
    "90 000 (девяносто тысяч) рублей 00 копеек". Rejects date fragments
    like 10.02.2024 so they are not misread as 1002 kop.
    """
    source = text or ""
    values: set[int] = set()
    for match in _AMOUNT_RUB_KOP_RE.finditer(source):
        rub_raw = re.sub(r"[\s\u00a0\u202f\u2009]", "", match.group(1))
        kop_raw = match.group(2)
        if rub_raw.isdigit() and kop_raw.isdigit():
            values.add(int(rub_raw) * 100 + int(kop_raw.ljust(2, "0")[:2]))
    for match in _AMOUNT_TOKEN_RE.finditer(source):
        if _looks_like_date_fragment(source, match.start(), match.end()):
            continue
        raw = re.sub(r"[\s\u00a0\u202f\u2009]", "", match.group(1)).replace(",", ".")
        raw = re.sub(r"\.\s+", ".", raw)  # tolerate "400, 00" OCR/spacing artifact
        if re.fullmatch(r"\d+\.\d{2}", raw):
            rub, kop = raw.split(".")
            if rub.isdigit() and kop.isdigit():
                values.add(int(rub) * 100 + int(kop))
    return values

def _expected_amounts(eval_record: dict[str, Any] | None) -> list[int]:
    """Достаёт ожидаемые суммы из expected.key_facts (детерминированно)."""
    expected = (eval_record or {}).get("expected")
    key_facts = expected.get("key_facts") if isinstance(expected, dict) else None
    if isinstance(key_facts, str):
        key_facts = [key_facts]
    amounts: list[int] = []
    for fact in (key_facts or []):
        if not isinstance(fact, str):
            continue
        for value in sorted(_amount_to_cents(fact)):
            if value not in amounts:
                amounts.append(value)
    return amounts


def evaluate_amount(
    record: dict[str, Any],
    eval_record: dict[str, Any] | None,
    documents: dict[str, str],
) -> dict[str, Any]:
    """Amount presence and source correctness (V7-F).

    amount_ok: all expected amounts present in answer/citations.
    amount_source_correct: there is a citation from a CLAIM-like document (by doc name/type
    or content header, not by literal "claim" token only) whose quote is in the document
    and contains the expected amount(s).
    """
    expected_amounts = _expected_amounts(eval_record)
    if not expected_amounts:
        return {
            "amount_ok": None,
            "amount_status": "NO_DATA",
            "expected_amounts_cents": [],
            "found_amounts_cents": [],
            "amount_source_correct": None,
        }

    candidates = base.answer_candidates(record)
    found: set[int] = set()
    for candidate in candidates:
        found.update(_amount_to_cents(candidate))

    missing = [value for value in expected_amounts if value not in found]
    amount_ok = len(missing) == 0

    source_correct = False
    expected_set = set(expected_amounts)
    for citation in _collect_citations(record):
        doc_id = _citation_doc_id(citation)
        quote = _citation_quote(citation)
        if not quote.strip() or not doc_id.strip():
            continue
        if not _is_claim_doc(doc_id, documents):
            continue
        quote_amounts = _amount_to_cents(quote)
        if not (quote_amounts & expected_set):
            continue
        in_doc = _quote_in_doc(quote, doc_id, documents)
        if in_doc is True:
            source_correct = True
            break

    return {
        "amount_ok": amount_ok,
        "amount_status": "OK",
        "expected_amounts_cents": expected_amounts,
        "found_amounts_cents": sorted(found),
        "missing_amounts_cents": missing,
        "amount_source_correct": source_correct,
    }




# Процессуальные позиции: фиксированный словарь маркеров (русские формулировки).
# Не привязан к кейсу/сумме; покрывает позиции из спеки.
# Procedural position patterns (V7-F).
# Heuristics: avoid matching "отказ от исполнения..." as claim refusal, and avoid
# "не признал" being counted as admission.
_REFUSAL_RE = re.compile(
    r"(?:\bотказал(?:ась|ся|ись)?\b"
    r"|\bотказыва(?:ет|ют|лся|лась|лись)\b"
    r"|\bне\s+признал(?:а|и)?\b"
    r"|\bвозражал(?:а|и)?\b(?:\s+\w+){0,3}\s+против\s+иска\b"
    r"|\bпротив\s+удовлетворения\b"
    r"|\bпросил(?:а|и)?\s+отказать\b)",
    re.IGNORECASE,
)
_ADMISSION_RE = re.compile(
    r"(?:\bпризнал(?:а|и)?\s+(?:иск|требовани\w*|долг|обязательств\w*)"
    r"|\bиск\w*\s+признал(?:а|и)?\b)",
    re.IGNORECASE,
)
_NO_SHOW_RE = re.compile(
    r"\b\u043d\u0435\s+\u044f\u0432\u0438\u043b(?:\u0441\u044f|\u0430\u0441\u044c|\u0438\u0441\u044c)\b|\b\u043d\u0435\u044f\u0432\u043a\w*\b",
    re.IGNORECASE,
)
_SETTLEMENT_RE = re.compile(
    r"\b\u043c\u0438\u0440\u043e\u0432\w+\s+\u0441\u043e\u0433\u043b\u0430\u0448\u0435\u043d\u0438\w*\b",
    re.IGNORECASE,
)
_PARTIAL_ADMISSION_RE = re.compile(
    r"\b\u0447\u0430\u0441\u0442\u0438\u0447\u043d\w*\s+\u043f\u0440\u0438\u0437\u043d\u0430\u043b(?:\u0430|\u0438)?\b"
    r"|\b\u043f\u0440\u0438\u0437\u043d\u0430\u043b(?:\u0430|\u0438)?\s+\u0447\u0430\u0441\u0442\u0438\u0447\u043d\w*\b",
    re.IGNORECASE,
)
_REFUSAL_FALSE_POSITIVE_RE = re.compile(
    r"\b\u043e\u0442\u043a\u0430\u0437\w*\s+\u043e\u0442\s+(?:\u0438\u0441\u043f\u043e\u043b\u043d\u0435\u043d\u0438|\u043e\u043f\u043b\u0430\u0442|\u0434\u043e\u0433\u043e\u0432\u043e\u0440|\u0437\u0430\u043a\u0430\u0437|\u0443\u0441\u043b\u0443\u0433|\u043f\u043e\u0441\u0442\u0430\u0432\u043a)\w*",
    re.IGNORECASE,
)

def _detect_process_positions(text: str) -> set[str]:
    source = text or ""
    found: set[str] = set()
    # Exclude "отказ от исполнения..." phrases by masking them for refusal detection.
    refusal_source = _REFUSAL_FALSE_POSITIVE_RE.sub(" ", source)
    has_not_admitted = bool(re.search(r"(?i)\b\u043d\u0435\s+\u043f\u0440\u0438\u0437\u043d\u0430\u043b(?:\u0430|\u0438)?\b", source))
    if _PARTIAL_ADMISSION_RE.search(source) and not has_not_admitted:
        found.add("partial_admission")
    if _ADMISSION_RE.search(source) and not has_not_admitted:
        found.add("admission")
    if _REFUSAL_RE.search(refusal_source):
        found.add("refusal")
    if _NO_SHOW_RE.search(source):
        found.add("no_show")
    if _SETTLEMENT_RE.search(source):
        found.add("settlement")
    # "не признал" is a refusal/contest, not an admission.
    if has_not_admitted:
        found.discard("admission")
        found.discard("partial_admission")
        # keep refusal if it was detected; otherwise do not force-add.
    return found


def evaluate_process_position(
    record: dict[str, Any],
    eval_record: dict[str, Any] | None,
    documents: dict[str, str],
) -> dict[str, Any]:
    """Process-position check (V7-F).

    process_position_ok: position (refusal/admission/no_show/...) is present in answer-side
    candidates and supported by a citation from a PROCESS-like document (protocol/objection/
    review/statement/order/decision etc., by name or content) whose quote is in the document.
    """
    expected = (eval_record or {}).get("expected")
    key_facts = expected.get("key_facts") if isinstance(expected, dict) else None
    if isinstance(key_facts, str):
        key_facts = [key_facts]
    expected_positions: set[str] = set()
    for fact in (key_facts or []):
        if isinstance(fact, str):
            expected_positions |= _detect_process_positions(fact)

    if not expected_positions:
        return {
            "process_position_ok": None,
            "process_position_status": "NO_DATA",
            "expected_positions": [],
            "found_positions": [],
            "supporting_citation": None,
        }

    candidates = _answer_candidates_no_citations(record)
    found_positions: set[str] = set()
    for candidate in candidates:
        found_positions |= _detect_process_positions(candidate)

    supporting: dict[str, str] | None = None
    for citation in _collect_citations(record):
        doc_id = _citation_doc_id(citation)
        quote = _citation_quote(citation)
        if not doc_id.strip() or not quote.strip():
            continue
        if not _is_process_doc(doc_id, documents):
            continue
        quote_positions = _detect_process_positions(quote)
        if not (quote_positions & expected_positions):
            continue
        in_doc = _quote_in_doc(quote, doc_id, documents)
        if in_doc is True:
            supporting = {"doc_id": doc_id, "quote": quote}
            break

    ok = bool((found_positions & expected_positions) and supporting is not None)
    return {
        "process_position_ok": ok,
        "process_position_status": "OK",
        "expected_positions": sorted(expected_positions),
        "found_positions": sorted(found_positions),
        "supporting_citation": supporting,
    }


def _resolve_documents(
    record: dict[str, Any],
    eval_record: dict[str, Any] | None,
    cases_dir: Path | None,
) -> dict[str, str]:
    """Загружает документы дела для проверки quote-in-doc.

    Приоритет: case JSON из cases_dir (полный текст) -> tool-сообщения записи.
    Никаких сетевых запросов.
    """
    case_id = ""
    if isinstance(eval_record, dict):
        case_id = str(eval_record.get("case_id") or "")
    if not case_id:
        meta = record.get("meta")
        if isinstance(meta, dict):
            case_id = str(meta.get("case_id") or "")
    if cases_dir is not None and case_id:
        docs = load_case_documents(case_id, cases_dir)
        if docs:
            return docs
    return load_case_documents_from_record(record)


def analyze_case_v7(
    record: dict[str, Any],
    eval_record: dict[str, Any] | None,
    *,
    fact_map: dict[str, Any] | None = None,
    cases_dir: Path | None = None,
    documents: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Полная v7-диагностика одного draft-кейса.

    Базовые поля (strict/atomic/verdict/run_error/...) берутся через
    делегирование в draft_diagnostics.analyze_case(), чтобы не расходиться
    с существующей логикой.
    """
    base_result = base.analyze_case(record, eval_record)

    docs = documents if documents is not None else _resolve_documents(record, eval_record, cases_dir)
    relevance = evaluate_citation_relevance(record, eval_record, docs)
    grounded = evaluate_grounded_fact_coverage(record, eval_record, docs, fact_map=fact_map)
    amount = evaluate_amount(record, eval_record, docs)
    process = evaluate_process_position(record, eval_record, docs)

    split: Any = None
    if isinstance(eval_record, dict):
        split = eval_record.get("split")
    elif isinstance(record.get("split"), str):
        split = record.get("split")

    return {
        **base_result,
        "split": split,
        **relevance,
        **grounded,
        **amount,
        **process,
    }


def _mean_or_none(values: list[float]) -> float | None:
    return (sum(values) / len(values)) if values else None


def summarize_v7(cases: list[dict[str, Any]]) -> dict[str, Any]:
    """Агрегаты v7. run_error исключается из средних, как в базовой диагностике."""
    total = len(cases)
    measured = [case for case in cases if not bool(case.get("run_error"))]
    measured_n = len(measured)

    def _rate(values: list[Any]) -> float | None:
        nums = [float(v) for v in values if isinstance(v, (int, float))]
        return _mean_or_none(nums)

    def _bool_rate(field: str) -> dict[str, Any]:
        vals = [case.get(field) for case in measured]
        known = [bool(v) for v in vals if isinstance(v, bool)]
        return {
            "rate": _mean_or_none([1.0 if v else 0.0 for v in known]),
            "n_known": len(known),
        }

    grounded_cov_values = [
        float(case["grounded_fact_coverage"])
        for case in measured
        if isinstance(case.get("grounded_fact_coverage"), (int, float))
    ]
    relevance_values = [
        float(case["citation_relevance_rate"])
        for case in measured
        if isinstance(case.get("citation_relevance_rate"), (int, float))
    ]

    verdicts: dict[str, int] = {}
    for case in cases:
        verdict = str(case.get("verdict") or "unknown")
        verdicts[verdict] = verdicts.get(verdict, 0) + 1

    base_summary = base.summarize(cases)
    amount = _bool_rate("amount_ok")
    process = _bool_rate("process_position_ok")
    amount_source = _bool_rate("amount_source_correct")

    return {
        **base_summary,
        "n": total,
        "n_measured": measured_n,
        "verdicts": verdicts,
        "grounded_fact_coverage": _mean_or_none(grounded_cov_values),
        "grounded_fact_coverage_n": len(grounded_cov_values),
        "citation_relevance_rate": _mean_or_none(relevance_values),
        "citation_relevance_rate_n": len(relevance_values),
        "amount_ok_rate": amount["rate"],
        "amount_ok_n": amount["n_known"],
        "amount_source_correct_rate": amount_source["rate"],
        "amount_source_correct_n": amount_source["n_known"],
        "process_position_ok_rate": process["rate"],
        "process_position_ok_n": process["n_known"],
    }


def summarize_by_split(cases: list[dict[str, Any]]) -> dict[str, Any]:
    groups: dict[str, list[dict[str, Any]]] = {}
    for case in cases:
        split = case.get("split")
        key = str(split) if isinstance(split, str) and split.strip() else "unknown"
        groups.setdefault(key, []).append(case)
    return {name: summarize_v7(items) for name, items in sorted(groups.items())}


def run_v7(
    details_path: Path,
    eval_path: Path,
    *,
    fact_map_path: Path | None = None,
    cases_dir: Path | None = None,
) -> dict[str, Any]:
    eval_records_list = base.load_details(eval_path)
    eval_records = {str(r.get("id") or ""): r for r in eval_records_list if isinstance(r, dict)}
    fact_map = load_fact_map(fact_map_path) if fact_map_path is not None else None

    cases = [
        analyze_case_v7(
            record,
            eval_records.get(str(record.get("id") or "")),
            fact_map=fact_map,
            cases_dir=cases_dir,
        )
        for record in base.load_details(details_path)
        if record.get("task") == "draft"
    ]
    return {
        "cases": cases,
        "summary": summarize_v7(cases),
        "by_split": summarize_by_split(cases),
        "meta": {
            "details_path": str(details_path),
            "eval_path": str(eval_path),
            "fact_map_path": str(fact_map_path) if fact_map_path else None,
            "cases_dir": str(cases_dir) if cases_dir else None,
            "rules_version": "v7-f-2",
        },
    }


def build_arg_parser() -> Any:
    import argparse

    parser = argparse.ArgumentParser(description="V7 диагностика draft-кейсов (grounded + citation relevance)")
    parser.add_argument("--details", required=True, help="results_details.jsonl")
    parser.add_argument("--eval", required=True, help="eval.jsonl с expected")
    parser.add_argument("--fact-map", default=None, help="sidecar fact_map.json (из eval, не из ответов модели)")
    parser.add_argument("--cases-dir", default=None, help="каталог с case JSON (pilot/cases) для проверки quote-in-doc")
    parser.add_argument("--out", default=None, help="Куда записать JSON-отчёт")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    report = run_v7(
        Path(args.details),
        Path(args.eval),
        fact_map_path=Path(args.fact_map) if args.fact_map else None,
        cases_dir=Path(args.cases_dir) if args.cases_dir else None,
    )
    payload = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(payload + "\n", encoding="utf-8")
    print(payload)
    return 0


__all__ = [
    "RUN_ERROR_MARKER",
    "analyze_case_v7",
    "build_fact_map",
    "evaluate_amount",
    "evaluate_citation_relevance",
    "evaluate_grounded_fact_coverage",
    "evaluate_process_position",
    "load_case_documents",
    "load_fact_map",
    "run_v7",
    "summarize_by_split",
    "summarize_v7",
]


if __name__ == "__main__":
    raise SystemExit(main())
