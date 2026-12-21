"""Deterministic builder for draft eval cases from local case JSON files.

This script extracts candidate key facts (verbatim sentences) from case documents
and emits draft eval records compatible with artifacts/eval_bundle/pilot_drtulu/eval.jsonl.

Safety properties (fail-closed):
- key facts are exact substrings of source document text;
- no key fact is leaked into system/user messages;
- cases with <2 facts are skipped;
- broken input JSON / unexpected structure raises an error.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SYSTEM_PROMPT = (
    "Ты — помощник судьи. Работай только с материалами дела и локальной базой НПА.\n"
    "Не выдумывай факты, суммы, даты, нормы.\n"
    "Каждое утверждение подтверждай цитатой.\n"
    "Документы НПА имеют id `law-GKRF-<статья>`, `law-GPKRF-<статья>`, `law-APKRF-<статья>`.\n"
    "Финальный ответ — `<answer>{json}</answer>`, где json содержит `answer`, `citations`, `norms`, `needs_review`, `gaps`.\n"
    "Если источника нет — `needs_review: true` и `gaps`."
)

USER_TEMPLATE = (
    "Дело: {case_id}\n"
    "Вопрос: Подготовь установительную часть проекта решения по материалам дела. "
    "Каждый факт — с точной цитатой и источником.\n"
    "Работай только с материалами этого дела. Верни один JSON."
)

TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "search",
            "description": "Search the case corpus and the Russian law corpus. Returns document ids and snippets.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "webterminal",
            "description": "Read-only terminal over case documents. Commands: browse <doc_id>, browse <doc_id> | rg -n -F '<text>', sed, head, tail, wc.",
            "parameters": {
                "type": "object",
                "properties": {"command": {"type": "string"}},
                "required": ["command"],
            },
        },
    },
]

CLAIM_MARKERS = (
    "просят взыскать",
    "просит взыскать",
    "просит суд взыскать",
    "прошу взыскать",
    "взыскать с",
    "обратилось в суд с иском",
    "обратилась в суд с иском",
    "обратился в суд с иском",
)
# Позиция стороны в протоколе формулируется по-разному: «просит отказать»,
# «признал иск», «возражал», «не явился», «заявил ходатайство». Узкое правило
# только по «просит + отказ» пропускало реальные протоколы (например 038).
POSITION_MARKERS = (
    "отказ",
    "прекратить",
    "рассмотрении",
    "принять",
    "поддержал",
    "поддержала",
    "возраж",
    "опроверг",
    "признал",
    "признала",
    "не явил",
    "ходатайств",
    "просит",
    "просил",
)
# Порядок силы маркера: содержательная позиция важнее процессуальной.
POSITION_PRIORITY = (
    "отказ",
    "признал",
    "признала",
    "опроверг",
    "возраж",
    "не явил",
    "поддержал",
    "поддержала",
    "ходатайств",
    "прекратить",
    "просит",
    "просил",
    "принять",
    "рассмотрении",
)
CLAIM_ROLES = {"claim"}
POSITION_ROLES = {"protocol", "response", "explanation"}
# Совместимость с прежним именем.
PROTOCOL_ROLES = POSITION_ROLES
MAX_POSITION_FACTS = 2


class BuildError(ValueError):
    """Invalid input or extraction invariant violation."""


@dataclass(frozen=True)
class SentenceSpan:
    text: str
    start: int
    end: int


@dataclass(frozen=True)
class Fact:
    text: str
    doc_id: str
    start: int
    end: int
    rule: str


def _load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise BuildError(f"file not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise BuildError(f"invalid JSON in {path}: {exc.msg} at line {exc.lineno}") from exc


def _is_sentence_boundary(text: str, punct_index: int) -> bool:
    """Return True when punctuation at punct_index ends a real sentence.

    The spec lists delimiters ". ", ".\\n", "?", "!". We treat the punctuation as
    a boundary unless the next non-separator char looks like an abbreviation
    continuation (digit or lowercase letter) after a period. This prevents
    breaking "руб. 68" while keeping "коп. Свои" as a boundary.
    """
    punct = text[punct_index]
    next_index = punct_index + 1
    if next_index >= len(text):
        return True
    # find next visible char after punctuation
    nxt = text[next_index]
    if punct in {"?", "!"}:
        # require separator after !/? to be boundary in middle of text
        return nxt in {" ", "\t", "\n", "\r"}
    # period
    if nxt == "\n":
        return True
    if nxt != " ":
        return False
    # ". " - look at char after space(s)
    j = next_index
    while j < len(text) and text[j] == " ":
        j += 1
    if j >= len(text):
        return True
    after = text[j]
    if after.isdigit():
        return False
    return not (after.isalpha() and after.islower())


def split_sentences(text: str) -> list[SentenceSpan]:
    """Split text into sentence spans by ". ", ".\\n", "?", "!" without altering text."""
    if not isinstance(text, str):
        raise BuildError("document text must be a string")
    spans: list[SentenceSpan] = []
    start = 0
    i = 0
    length = len(text)
    while i < length:
        ch = text[i]
        if ch in {".", "?", "!"} and _is_sentence_boundary(text, i):
            end = i + 1
            raw = text[start:end]
            stripped = raw.strip()
            if stripped:
                lstrip = len(raw) - len(raw.lstrip())
                rstrip = len(raw.rstrip())
                span = SentenceSpan(
                    text=text[start + lstrip : start + rstrip],
                    start=start + lstrip,
                    end=start + rstrip,
                )
                spans.append(span)
            k = i + 1
            while k < length and text[k] in {" ", "\t", "\n", "\r"}:
                k += 1
            start = k
            i = k
            continue
        i += 1
    if start < length:
        raw = text[start:length]
        stripped = raw.strip()
        if stripped:
            lstrip = len(raw) - len(raw.lstrip())
            rstrip = len(raw.rstrip())
            spans.append(
                SentenceSpan(
                    text=text[start + lstrip : start + rstrip],
                    start=start + lstrip,
                    end=start + rstrip,
                )
            )
    for span in spans:
        if not span.text or text[span.start : span.end] != span.text:
            raise BuildError("sentence split produced non-verbatim span")
        if span.text not in text:
            raise BuildError("sentence span is not a substring of source text")
    return spans


def _doc_role(doc: dict[str, Any]) -> str:
    role = doc.get("role")
    if isinstance(role, str) and role:
        return role.lower()
    filename = str(doc.get("filename", "")).lower()
    if "01_claim" in filename or "claim" in filename:
        return "claim"
    if "05_protocol" in filename or "protocol" in filename:
        return "protocol"
    return ""


def _matches_claim(sentence: str) -> bool:
    lower = sentence.lower()
    return any(marker in lower for marker in CLAIM_MARKERS)


def _matches_protocol_position(sentence: str) -> bool:
    lower = sentence.lower()
    return any(marker in lower for marker in POSITION_MARKERS)


def extract_facts_from_doc(doc: dict[str, Any]) -> list[Fact]:
    """Extract candidate facts from a single case document."""
    doc_id = doc.get("doc_id")
    text = doc.get("text")
    if not isinstance(doc_id, str) or not doc_id:
        raise BuildError("document missing doc_id")
    if not isinstance(text, str):
        raise BuildError(f"document {doc_id} missing text")
    role = _doc_role(doc)
    if role not in CLAIM_ROLES | PROTOCOL_ROLES:
        return []

    facts: list[Fact] = []
    seen: set[str] = set()
    for span in split_sentences(text):
        rule: str | None = None
        if _matches_claim(span.text):
            rule = "claim_request"
        elif role in PROTOCOL_ROLES and _matches_protocol_position(span.text):
            rule = "protocol_position"
        if rule is None:
            continue
        if span.text in seen:
            continue
        if span.text not in text:
            raise BuildError(f"extracted fact is not a substring of {doc_id}")
        # verify exact location
        if text[span.start : span.end] != span.text:
            raise BuildError(f"extracted fact span mismatch in {doc_id}")
        seen.add(span.text)
        facts.append(Fact(text=span.text, doc_id=doc_id, start=span.start, end=span.end, rule=rule))
    return facts


def extract_facts(case: dict[str, Any]) -> list[Fact]:
    docs = case.get("docs")
    if not isinstance(docs, list):
        raise BuildError(f"case {case.get('case_id')!r} has no docs list")
    all_facts: list[Fact] = []
    seen: set[str] = set()
    for doc in docs:
        if not isinstance(doc, dict):
            raise BuildError(f"case {case.get('case_id')!r} has non-object doc")
        for fact in extract_facts_from_doc(doc):
            if fact.text in seen:
                continue
            seen.add(fact.text)
            all_facts.append(fact)
    return all_facts


def select_key_facts(facts: list[Fact]) -> list[Fact]:
    """Выбрать оперативные факты: последнее требование истца + позиции сторон.

    Требование истца обычно стоит в конце искового заявления, поэтому берём
    последнее совпадение, а не первое (иначе модель видит вводную фабулу).
    Позиции сортируются по силе маркера и ограничиваются двумя.
    """
    claim = [fact for fact in facts if fact.rule == "claim_request"]
    positions = [fact for fact in facts if fact.rule == "protocol_position"]

    def priority(fact: Fact) -> int:
        lower = fact.text.lower()
        for index, marker in enumerate(POSITION_PRIORITY):
            if marker in lower:
                return index
        return len(POSITION_PRIORITY)

    positions = sorted(positions, key=priority)
    selected: list[Fact] = []
    if claim:
        selected.append(claim[-1])
    for fact in positions:
        if len(selected) >= 1 + MAX_POSITION_FACTS:
            break
        if fact not in selected:
            selected.append(fact)
    return selected


def expand_quote(text: str, contains: str) -> tuple[str, int, int]:
    """Расширить уникальный маркер до границ предложения/абзаца.

    Куратор задаёт только устойчивый фрагмент; границы определяет код, чтобы
    цитата оставалась дословной подстрокой. Неоднозначный или слишком длинный
    фрагмент — ошибка: лучше пропустить кейс, чем взять абзац целиком.
    """
    idx = text.find(contains)
    if idx < 0:
        raise BuildError(f"curated marker not found: {contains!r}")
    if text.find(contains, idx + 1) >= 0:
        raise BuildError(f"curated marker is ambiguous: {contains!r}")

    start = 0
    for i in range(idx, -1, -1):
        if i > 0 and text[i] == "\n" and text[i - 1] == "\n":
            start = i + 1
            break
        if text[i] in ".!?" and _is_sentence_boundary(text, i):
            start = i + 1
            break

    end = len(text)
    for i in range(idx, len(text)):
        if i + 1 < len(text) and text[i] == "\n" and text[i + 1] == "\n":
            end = i
            break
        if text[i] in ".!?" and _is_sentence_boundary(text, i):
            end = i + 1
            break

    quote = text[start:end].strip()
    if not quote:
        raise BuildError(f"curated marker produced empty quote: {contains!r}")
    offset = text.find(quote)
    if offset < 0:
        raise BuildError("curated quote is not a substring of source text")
    if len(quote) > 700:
        raise BuildError(f"curated quote too long ({len(quote)} chars): pick a tighter marker")
    return quote, offset, offset + len(quote)


def build_curated(
    *,
    cases_dir: Path,
    curated_path: Path,
    existing_eval: Path | None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Собрать кейсы из ручного списка маркеров с механической проверкой."""
    raw = _load_json(curated_path)
    if not isinstance(raw, list) or not raw:
        raise BuildError("curated file must be a non-empty JSON array")

    existing_case_ids = load_existing_case_ids(existing_eval)
    existing_record_ids: set[str] = set()
    if existing_eval is not None and existing_eval.exists():
        for line in existing_eval.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            obj = json.loads(line)
            if isinstance(obj, dict) and isinstance(obj.get("id"), str):
                existing_record_ids.add(obj["id"])

    grouped: dict[str, list[dict[str, Any]]] = {}
    for item in raw:
        if not isinstance(item, dict):
            raise BuildError("curated item must be an object")
        case_id = item.get("case_id")
        if not isinstance(case_id, str) or not case_id:
            raise BuildError("curated item missing case_id")
        grouped.setdefault(case_id, []).append(item)

    records: list[dict[str, Any]] = []
    manifest_items: list[dict[str, Any]] = []
    counts = {"total_cases": len(grouped), "built": 0, "skipped": 0, "errors": 0}

    for case_id in sorted(grouped):
        item: dict[str, Any] = {"case_id": case_id, "status": "skipped"}
        case_path = cases_dir / f"{case_id}.json"
        try:
            case = _load_json(case_path)
            if not isinstance(case, dict):
                raise BuildError(f"case file must contain object: {case_path}")
            if case_id in existing_case_ids:
                item["reason"] = "case_id_already_in_existing_eval"
                manifest_items.append(item)
                counts["skipped"] += 1
                continue
            docs = case.get("docs")
            if not isinstance(docs, list):
                raise BuildError(f"case {case_id!r} has no docs list")
            by_id = {
                doc.get("doc_id"): doc for doc in docs if isinstance(doc, dict) and doc.get("doc_id")
            }

            facts: list[Fact] = []
            for spec in grouped[case_id]:
                doc_id = spec.get("doc_id")
                contains = spec.get("contains")
                rule = spec.get("rule")
                if not isinstance(doc_id, str) or doc_id not in by_id:
                    raise BuildError(f"unknown doc_id {doc_id!r} in {case_id}")
                if not isinstance(contains, str) or not contains:
                    raise BuildError(f"missing 'contains' in {case_id}")
                if rule not in {"claim_request", "protocol_position"}:
                    raise BuildError(f"bad rule {rule!r} in {case_id}")
                text = by_id[doc_id].get("text")
                if not isinstance(text, str):
                    raise BuildError(f"document {doc_id} missing text")
                quote, start, end = expand_quote(text, contains)
                facts.append(Fact(text=quote, doc_id=doc_id, start=start, end=end, rule=rule))

            if len(facts) < 2:
                item["reason"] = "fewer_than_2_facts"
                manifest_items.append(item)
                counts["skipped"] += 1
                continue

            record = build_record(case, case_path, facts, existing_record_ids, docs_by_id=by_id)
            records.append(record)
            item.update(
                status="built",
                record_id=record["id"],
                reason="ok",
                split=record["split"],
                facts=[
                    {"doc_id": f.doc_id, "start": f.start, "end": f.end, "rule": f.rule, "text": f.text}
                    for f in facts
                ],
            )
            manifest_items.append(item)
            counts["built"] += 1
        except BuildError as exc:
            item["status"] = "error"
            item["reason"] = str(exc)
            manifest_items.append(item)
            counts["errors"] += 1
            break

    manifest = {
        "status": "ok" if counts["errors"] == 0 else "error",
        "mode": "curated",
        "curated": str(curated_path),
        "cases_dir": str(cases_dir),
        "existing_eval": str(existing_eval) if existing_eval else None,
        "counts": counts,
        "adjudication": "pending_human",
        "note": "Quotes are curator-selected and machine-verified as verbatim substrings.",
        "items": manifest_items,
    }
    return records, manifest


def _case_id(case: dict[str, Any], path: Path) -> str:
    case_id = case.get("case_id")
    if isinstance(case_id, str) and case_id:
        return case_id
    # fallback: filename stem
    return path.stem


def _case_split(case: dict[str, Any]) -> str:
    split = case.get("split")
    if isinstance(split, str) and split:
        return split
    return "unknown"


def load_existing_case_ids(eval_path: Path | None, *, task: str = "draft") -> set[str]:
    """case_id, у которых уже есть запись с указанным task.

    Для draft-кейсов нельзя исключать дело только потому, что для него есть
    fact/parties-запись: draft — отдельная задача по тем же материалам.
    """
    if eval_path is None:
        return set()
    ids: set[str] = set()
    for line_no, line in enumerate(eval_path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:
            raise BuildError(f"invalid JSONL in {eval_path} at line {line_no}: {exc.msg}") from exc
        if not isinstance(obj, dict):
            raise BuildError(f"eval record at line {line_no} must be object")
        if obj.get("task") != task:
            continue
        case_id = obj.get("case_id")
        if isinstance(case_id, str) and case_id:
            ids.add(case_id)
    return ids


def _next_draft_id(case_id: str, existing_record_ids: set[str]) -> str:
    # pick next free NN, starting from 01; avoid collisions
    n = 1
    while True:
        candidate = f"{case_id}-draft-{n:02d}"
        if candidate not in existing_record_ids:
            existing_record_ids.add(candidate)
            return candidate
        n += 1


def _ensure_no_leakage(messages: list[dict[str, Any]], facts: list[Fact]) -> None:
    """Key facts не должны попадать в system/user.

    tool-сообщения — это результаты чтения документов, они обязаны содержать
    исходный текст; иначе модель не сможет его процитировать.
    """
    blob = "\n".join(
        str(m.get("content", ""))
        for m in messages
        if isinstance(m, dict) and m.get("role") in {"system", "user"}
    )
    for fact in facts:
        if fact.text in blob:
            raise BuildError("key fact leaked into prompt messages")


def build_record(
    case: dict[str, Any],
    case_path: Path,
    facts: list[Fact],
    existing_record_ids: set[str],
    docs_by_id: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    case_id = _case_id(case, case_path)
    split = _case_split(case)
    record_id = _next_draft_id(case_id, existing_record_ids)
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": USER_TEMPLATE.format(case_id=case_id)},
    ]
    # Материалы кладём как результаты инструментов: при упаковке draft_evidence
    # переносит их в user-сообщение, и модель получает дословный текст.
    for doc_id in dict.fromkeys(fact.doc_id for fact in facts):
        doc = (docs_by_id or {}).get(doc_id)
        text = doc.get("text") if isinstance(doc, dict) else None
        if not isinstance(text, str) or not text.strip():
            continue
        messages.append(
            {
                "role": "tool",
                "content": json.dumps(
                    {
                        "tool": "webterminal",
                        "status": "ok",
                        "command": f"browse {doc_id}",
                        "output": text,
                    },
                    ensure_ascii=False,
                ),
            }
        )
    _ensure_no_leakage(messages, facts)
    record = {
        "id": record_id,
        "case_id": case_id,
        "split": split,
        "task": "draft",
        "tools": TOOLS,
        "messages": messages,
        "expected": {
            "key_facts": [f.text for f in facts],
            "gold_docs": [f.doc_id for f in facts],
        },
        "meta": {
            "negative": False,
            "target_kind": "template_from_materials",
            "notes": "Целевой текст собран шаблоном из цитат, а не написан юристом.",
            "trajectory": "eval_tools_v1",
            "source_split": split,
            "extraction_rule": "deterministic_sentence_markers_v2",
            "source_spans": [
                {"doc_id": f.doc_id, "start": f.start, "end": f.end, "rule": f.rule}
                for f in facts
            ],
            "adjudication": "pending_human",
        },
    }
    return record


def _iter_case_files(cases_dir: Path) -> list[Path]:
    if not cases_dir.exists():
        raise BuildError(f"cases dir not found: {cases_dir}")
    files = sorted(p for p in cases_dir.glob("*.json") if p.is_file())
    return files


def build_cases(
    *,
    cases_dir: Path,
    existing_eval: Path | None,
    splits: set[str] | None,
    limit: int | None,
    case_ids: set[str] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    existing_case_ids = load_existing_case_ids(existing_eval)
    existing_record_ids: set[str] = set()
    # also avoid colliding with existing record IDs in eval
    if existing_eval is not None and existing_eval.exists():
        for line in existing_eval.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            obj = json.loads(line)
            if isinstance(obj, dict) and isinstance(obj.get("id"), str):
                existing_record_ids.add(obj["id"])

    records: list[dict[str, Any]] = []
    manifest_items: list[dict[str, Any]] = []
    counts = {"total_files": 0, "built": 0, "skipped": 0, "errors": 0}

    for path in _iter_case_files(cases_dir):
        counts["total_files"] += 1
        item: dict[str, Any] = {"file": str(path), "status": "skipped"}
        try:
            case = _load_json(path)
            if not isinstance(case, dict):
                raise BuildError(f"case file must contain object: {path}")
            case_id = _case_id(case, path)
            split = _case_split(case)
            item["case_id"] = case_id
            item["split"] = split

            if splits is not None and split not in splits:
                item["reason"] = f"split_not_selected:{split}"
                manifest_items.append(item)
                counts["skipped"] += 1
                continue
            if case_ids is not None and case_id not in case_ids:
                item["reason"] = "case_id_not_selected"
                manifest_items.append(item)
                counts["skipped"] += 1
                continue
            if case_id in existing_case_ids:
                item["reason"] = "case_id_already_in_existing_eval"
                manifest_items.append(item)
                counts["skipped"] += 1
                continue

            facts = select_key_facts(extract_facts(case))
            item["facts_found"] = len(facts)
            item["facts"] = [
                {"doc_id": f.doc_id, "start": f.start, "end": f.end, "rule": f.rule, "text": f.text}
                for f in facts
            ]

            if len(facts) < 2:
                item["reason"] = "fewer_than_2_facts"
                manifest_items.append(item)
                counts["skipped"] += 1
                continue

            # ensure facts come from >=1 doc (always true if >=1) and are distinct
            doc_ids = {f.doc_id for f in facts}
            if not doc_ids:
                item["reason"] = "no_source_docs"
                manifest_items.append(item)
                counts["skipped"] += 1
                continue

            record = build_record(case, path, facts, existing_record_ids, docs_by_id={
                doc.get("doc_id"): doc
                for doc in case.get("docs", [])
                if isinstance(doc, dict) and isinstance(doc.get("doc_id"), str)
            })
            records.append(record)
            item["status"] = "built"
            item["record_id"] = record["id"]
            item["reason"] = "ok"
            manifest_items.append(item)
            counts["built"] += 1

            if limit is not None and counts["built"] >= limit:
                break
        except BuildError as exc:
            item["status"] = "error"
            item["reason"] = str(exc)
            manifest_items.append(item)
            counts["errors"] += 1
            # fail-closed: stop on error
            break
        except Exception as exc:  # noqa: BLE001 - surface as manifest error then fail-closed
            item["status"] = "error"
            item["reason"] = f"unexpected:{type(exc).__name__}:{exc}"
            manifest_items.append(item)
            counts["errors"] += 1
            break

    manifest = {
        "status": "ok" if counts["errors"] == 0 else "error",
        "cases_dir": str(cases_dir),
        "existing_eval": str(existing_eval) if existing_eval else None,
        "splits": sorted(splits) if splits else None,
        "case_ids": sorted(case_ids) if case_ids else None,
        "limit": limit,
        "counts": counts,
        "adjudication": "pending_human",
        "note": "Generated deterministically from local case texts; requires human adjudication before eval use.",
        "items": manifest_items,
    }
    return records, manifest


def _parse_splits(value: str | None) -> set[str] | None:
    if value is None or not value.strip():
        return None
    parts = {p.strip() for p in value.split(",") if p.strip()}
    return parts or None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build draft eval cases from local case JSON files.")
    parser.add_argument("--cases-dir", default="artifacts/eval_bundle/pilot/cases", help="Directory with case JSON files")
    parser.add_argument("--existing-eval", default=None, help="Existing eval JSONL to avoid duplicating case_id")
    parser.add_argument("--out", default=None, help="Output JSONL path (if omitted, no file is written)")
    parser.add_argument("--manifest", default=None, help="Output manifest JSON path (if omitted, no file is written)")
    parser.add_argument("--splits", default="eval", help="Comma-separated splits to include (default: eval). Empty = all")
    parser.add_argument("--case-ids", default=None, help="Comma-separated case_id allowlist (optional)")
    parser.add_argument("--curated", default=None, help="JSON list of curated fact markers (overrides auto-extraction)")
    parser.add_argument("--limit", type=int, default=None, help="Max number of built cases")
    args = parser.parse_args(argv)

    if args.limit is not None and args.limit < 0:
        raise BuildError("--limit must be >= 0")

    cases_dir = Path(args.cases_dir)
    existing_eval = Path(args.existing_eval) if args.existing_eval else None
    splits = _parse_splits(args.splits)
    case_ids = _parse_splits(args.case_ids)

    if args.curated:
        records, manifest = build_curated(
            cases_dir=cases_dir,
            curated_path=Path(args.curated),
            existing_eval=existing_eval,
        )
    else:
        records, manifest = build_cases(
            cases_dir=cases_dir,
            existing_eval=existing_eval,
            splits=splits,
            limit=args.limit,
            case_ids=case_ids,
        )

    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + ("\n" if records else ""),
            encoding="utf-8",
        )
    if args.manifest:
        manifest_path = Path(args.manifest)
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # print summary to stdout for CLI use
    print(json.dumps(manifest["counts"], ensure_ascii=False))
    if manifest["status"] != "ok":
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
