"""Диагностика draft-кейсов v15 по results_details.jsonl.

Отвечает на вопрос «почему draft_coverage = 0»: модель отказалась, вернула
проект без цитат или вернула проект, который строгая метрика не узнала.

Строгая `draft_coverage` в metrics_v15 требует, чтобы весь key_fact (обычно
длинное предложение из документа) дословно вошёл в answer или в quote
цитаты. Настоящий проект пересказывает факты, поэтому строгая метрика может
дать 0 даже при корректном черновике. Здесь считается ещё и «атомарное»
покрытие: числа, даты и содержательные слова, которые обязаны сохраниться
при любом корректном пересказе.

Запуск:
    python scripts/kaggle/v15_eval/draft_diagnostics.py \
        --details artifacts/kaggle/v15_output/v15/v15_baseline/results_details.jsonl \
        --eval artifacts/eval_bundle/pilot_drtulu/eval.jsonl
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

REFUSAL_MARKERS = (
    "не найдено подтверждения",
    "недостаточно данных",
    "нет данных",
    "нельзя подтвердить",
    "не представлено",
    "отсутствуют сведения",
)

# Генератор пишет сбой выполнения прямо в answer_text. Такой ответ нельзя
# считать «модель выбрала не тот факт»: OOM/обрыв — это дефект прогона, и
# занижать из-за него coverage значит врать в отчёте.
RUN_ERROR_MARKER = "generator_error:"

_NUMBER_RE = re.compile(r"\d[\d\s.,-]*\d|\d")
_WORD_RE = re.compile(r"[а-яa-z]{6,}")


def normalize_text(text: str) -> str:
    lowered = (text or "").lower().replace("ё", "е")
    lowered = re.sub(r"\s+", " ", lowered)
    lowered = re.sub(r"[^0-9a-zа-я ]", " ", lowered, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", lowered).strip()


def load_eval_records(path: Path) -> dict[str, dict[str, Any]]:
    records: dict[str, dict[str, Any]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        record = json.loads(line)
        record_id = record.get("id")
        if isinstance(record_id, str) and record_id:
            records[record_id] = record
    return records


def load_details(path: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        record = json.loads(line)
        if isinstance(record, dict):
            records.append(record)
    return records


def citation_quotes(record: dict[str, Any]) -> list[str]:
    quotes: list[str] = []
    citations = record.get("citations")
    if isinstance(citations, list):
        for citation in citations:
            if isinstance(citation, dict):
                for key in ("quote", "snippet", "text"):
                    value = citation.get(key)
                    if isinstance(value, str) and value.strip():
                        quotes.append(value)
                        break
    answer_json = record.get("answer_json")
    if isinstance(answer_json, dict):
        for key in ("facts", "items", "draft_facts"):
            items = answer_json.get(key)
            if not isinstance(items, list):
                continue
            for item in items:
                if not isinstance(item, dict):
                    continue
                for field_name in ("quote", "fact", "text"):
                    value = item.get(field_name)
                    if isinstance(value, str) and value.strip():
                        quotes.append(value)
                        break
    return quotes


def answer_candidates(record: dict[str, Any]) -> list[str]:
    candidates: list[str] = []
    answer_text = record.get("answer_text")
    if isinstance(answer_text, str) and answer_text.strip():
        candidates.append(answer_text)
    answer_json = record.get("answer_json")
    if isinstance(answer_json, dict):
        answer_field = answer_json.get("answer")
        if isinstance(answer_field, str) and answer_field.strip():
            candidates.append(answer_field)
    candidates.extend(citation_quotes(record))
    return candidates


def fact_coverage(facts: list[str], candidates: list[str]) -> tuple[int, float]:
    """Строгое покрытие: весь нормализованный факт внутри кандидата."""
    normalized = [normalize_text(candidate) for candidate in candidates]
    hits = 0
    for fact in facts:
        needle = normalize_text(fact)
        if needle and any(needle in candidate for candidate in normalized):
            hits += 1
    return hits, (hits / len(facts) if facts else 0.0)


def _atomic_units(fact: str) -> tuple[set[str], set[str]]:
    numbers = {
        re.sub(r"\D", "", match.group(0))
        for match in _NUMBER_RE.finditer(fact)
        if re.sub(r"\D", "", match.group(0))
    }
    words = {match.group(0) for match in _WORD_RE.finditer(normalize_text(fact))}
    return numbers, words


def atomic_coverage(facts: list[str], candidates: list[str]) -> dict[str, float]:
    """Насколько сохранены числа и содержательные слова из key_facts."""
    haystack = normalize_text(" ".join(candidates))
    haystack_numbers = {
        re.sub(r"\D", "", match.group(0))
        for match in _NUMBER_RE.finditer(haystack)
        if re.sub(r"\D", "", match.group(0))
    }
    want_numbers: set[str] = set()
    want_words: set[str] = set()
    for fact in facts:
        numbers, words = _atomic_units(fact)
        want_numbers |= numbers
        want_words |= words

    number_hits = len(want_numbers & haystack_numbers)
    word_hits = len(want_words & set(_WORD_RE.findall(haystack)))
    return {
        "numbers_recall": number_hits / len(want_numbers) if want_numbers else 1.0,
        "words_recall": word_hits / len(want_words) if want_words else 1.0,
    }


def is_refusal(record: dict[str, Any]) -> bool:
    text = normalize_text(str(record.get("answer_text") or ""))
    return any(normalize_text(marker) in text for marker in REFUSAL_MARKERS)


def is_run_error(record: dict[str, Any]) -> bool:
    text = str(record.get("answer_text") or "").strip().lower()
    return text.startswith(RUN_ERROR_MARKER)


def normalize_doc_id(doc_id: str) -> str:
    """Нормализует doc_id для сравнения с gold_docs.

    Правило нормализации: берём basename (отрезаем путь), срезаем только
    последнее расширение вида ".pdf"/".txt" и сравниваем в нижнем регистре.
    Сравнение допускает два случая: точное совпадение после нормализации
    ИЛИ совпадение по суффиксу имени файла (один нормализованный id
    заканчивается на другой). Это покрывает и "foo" == "foo.pdf", и
    "path/to/foo.pdf" == "foo".
    """
    name = (doc_id or "").replace("\\", "/").rsplit("/", 1)[-1].strip()
    name = re.sub(r"\.[A-Za-z0-9]{1,10}$", "", name)
    return name.strip().lower()


def doc_id_matches_gold(doc_id: str, gold_docs: list[str]) -> bool:
    """Проверяет, относится ли citation doc_id к одному из gold_docs кейса."""
    norm = normalize_doc_id(doc_id)
    if not norm:
        return False
    for gold in gold_docs:
        gold_norm = normalize_doc_id(gold)
        if not gold_norm:
            continue
        if norm == gold_norm or norm.endswith(gold_norm) or gold_norm.endswith(norm):
            return True
    return False


def _fact_breakdown(
    facts: list[str],
    answer_text: str,
    quotes: list[str],
    candidates: list[str],
) -> list[dict[str, Any]]:
    """Пофактовая диагностика: найден ли факт и какие числа/слова сохранились."""
    answer_norm = normalize_text(answer_text)
    quote_norms = [normalize_text(quote) for quote in quotes]
    haystack = normalize_text(" ".join(candidates))
    haystack_numbers = {
        re.sub(r"\D", "", match.group(0))
        for match in _NUMBER_RE.finditer(haystack)
        if re.sub(r"\D", "", match.group(0))
    }
    haystack_words = set(_WORD_RE.findall(haystack))

    breakdown: list[dict[str, Any]] = []
    for index, fact in enumerate(facts):
        needle = normalize_text(fact)
        verbatim_hit = bool(needle) and (
            needle in answer_norm or any(needle in quote for quote in quote_norms)
        )
        numbers, words = _atomic_units(fact)
        number_hits = len(numbers & haystack_numbers)
        word_hits = len(words & haystack_words)
        breakdown.append(
            {
                "index": index,
                "verbatim_hit": verbatim_hit,
                "numbers_hit": number_hits,
                "numbers_total": len(numbers),
                "numbers_recall": (number_hits / len(numbers) if numbers else 1.0),
                "words_recall": (word_hits / len(words) if words else 1.0),
            }
        )
    return breakdown


def _citation_relevance(
    record: dict[str, Any],
    gold_docs: list[str] | None,
) -> dict[str, Any]:
    """Считает, сколько цитат ссылаются на документы из gold_docs кейса."""
    citations = record.get("citations")
    citation_list = citations if isinstance(citations, list) else []
    total = len(citation_list)
    gold_list = [str(item) for item in (gold_docs or []) if str(item).strip()]

    # Нет gold_docs -> релевантность не определена (не 0.0 и не 1.0).
    if not gold_list:
        return {
            "citation_doc_hits": 0,
            "citation_doc_total": total,
            "citation_relevance": None,
        }

    hits = 0
    for citation in citation_list:
        if not isinstance(citation, dict):
            continue
        doc_id = citation.get("doc_id")
        if isinstance(doc_id, str) and doc_id_matches_gold(doc_id, gold_list):
            hits += 1

    # Нет цитат -> деление не определено.
    relevance = (hits / total) if total > 0 else None
    return {
        "citation_doc_hits": hits,
        "citation_doc_total": total,
        "citation_relevance": relevance,
    }


def analyze_case(
    record: dict[str, Any],
    eval_record: dict[str, Any] | None,
) -> dict[str, Any]:
    expected = (eval_record or {}).get("expected")
    key_facts = expected.get("key_facts") if isinstance(expected, dict) else None
    facts = [str(item) for item in (key_facts or []) if str(item).strip()]
    candidates = answer_candidates(record)
    hits, strict = fact_coverage(facts, candidates)
    quotes = citation_quotes(record)
    answer_text = str(record.get("answer_text") or "")

    refusal = is_refusal(record)
    run_error = is_run_error(record)
    if run_error:
        verdict = "run_error"
    elif refusal:
        verdict = "refusal"
    elif not quotes:
        verdict = "draft_without_citations"
    else:
        verdict = "draft"

    citations_count = len(record.get("citations") or [])
    # grounded — отдельный флаг качества опоры: строгий факт найден И есть
    # citations. Не зависит от verdict (verdict описывает форму ответа,
    # grounded — доказанность). run_error может быть grounded=False по факту
    # данных, но в агрегатах run_error всё равно исключается из знаменателя.
    grounded = strict > 0.0 and citations_count > 0

    gold_docs = expected.get("gold_docs") if isinstance(expected, dict) else None
    gold_doc_list = gold_docs if isinstance(gold_docs, list) else None

    return {
        "id": str(record.get("id") or ""),
        "verdict": verdict,
        "refusal": refusal,
        "run_error": run_error,
        "grounded": grounded,
        "citations": citations_count,
        "citation_quotes": len(quotes),
        "key_facts": len(facts),
        "key_fact_hits": hits,
        "strict_coverage": strict,
        **atomic_coverage(facts, candidates),
        "fact_breakdown": _fact_breakdown(facts, answer_text, quotes, candidates),
        **_citation_relevance(record, gold_doc_list),
        "answer_chars": len(answer_text),
    }


def summarize(cases: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(cases)
    if total == 0:
        return {
            "n": 0,
            "draft_coverage": 0.0,
            "verdicts": {},
            "draft_coverage_with_citations": None,
            "n_grounded": 0,
            "fact_hit_rate": None,
            "numbers_recall_per_fact": None,
            "citation_relevance": None,
            "n_facts": 0,
        }
    verdicts: dict[str, int] = {}
    for case in cases:
        verdict = str(case["verdict"])
        verdicts[verdict] = verdicts.get(verdict, 0) + 1
    # Сбои выполнения не участвуют в средних: иначе OOM выглядит как «модель
    # не нашла факт», и решение принимается по испорченному знаменателю.
    measured = [case for case in cases if case["verdict"] != "run_error"]
    measured_n = len(measured)
    # draft_coverage_with_citations: строгий coverage засчитывается только при
    # наличии citations. Кейс без citations вносит 0.0, даже если strict_coverage
    # > 0 (покрытие без опоры — не достижение). Знаменатель — только измеримые
    # кейсы (без run_error), как и у draft_coverage.
    grounded_contributions = [
        float(case["strict_coverage"]) if int(case.get("citations") or 0) > 0 else 0.0
        for case in measured
    ]

    # Пофактовые агрегаты (F): считаем по всем фактам измеримых кейсов.
    # run_error исключается из всех средних; пустое множество -> None.
    fact_rows: list[dict[str, Any]] = []
    for case in measured:
        breakdown = case.get("fact_breakdown")
        if isinstance(breakdown, list):
            for item in breakdown:
                if isinstance(item, dict):
                    fact_rows.append(item)
    n_facts = len(fact_rows)

    citation_relevance_values = [
        float(case["citation_relevance"])
        for case in measured
        if case.get("citation_relevance") is not None
    ]

    return {
        "n": total,
        "n_measured": measured_n,
        "draft_coverage": (
            sum(float(case["strict_coverage"]) for case in measured) / measured_n
            if measured_n
            else None
        ),
        "draft_coverage_with_citations": (
            sum(grounded_contributions) / measured_n if measured_n else None
        ),
        "n_grounded": sum(1 for case in measured if bool(case.get("grounded"))),
        "numbers_recall": (
            sum(float(case["numbers_recall"]) for case in measured) / measured_n
            if measured_n
            else None
        ),
        "words_recall": (
            sum(float(case["words_recall"]) for case in measured) / measured_n
            if measured_n
            else None
        ),
        "fact_hit_rate": (
            sum(1 for row in fact_rows if bool(row.get("verbatim_hit"))) / n_facts
            if n_facts
            else None
        ),
        "numbers_recall_per_fact": (
            sum(float(row.get("numbers_recall") or 0.0) for row in fact_rows) / n_facts
            if n_facts
            else None
        ),
        "citation_relevance": (
            sum(citation_relevance_values) / len(citation_relevance_values)
            if citation_relevance_values
            else None
        ),
        "n_facts": n_facts,
        "verdicts": verdicts,
    }


def run(details_path: Path, eval_path: Path) -> dict[str, Any]:
    eval_records = load_eval_records(eval_path)
    cases = [
        analyze_case(record, eval_records.get(str(record.get("id") or "")))
        for record in load_details(details_path)
        if record.get("task") == "draft"
    ]
    return {"cases": cases, "summary": summarize(cases)}


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Диагностика draft-кейсов v15")
    parser.add_argument("--details", required=True, help="results_details.jsonl")
    parser.add_argument("--eval", required=True, help="eval.jsonl с expected.key_facts")
    parser.add_argument("--out", default=None, help="Куда записать JSON-отчёт")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    report = run(Path(args.details), Path(args.eval))
    payload = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(payload + "\n", encoding="utf-8")
    print(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
