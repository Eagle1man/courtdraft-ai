"""Собирает обучающие данные из разметки Gold.

Источник: `data/gold/<дело>/gold.jsonl` (факты) и `gold_links.jsonl` (связи).
Ничего не досочиняем: только перекладываем проверенные цитаты в формат,
пригодный для обучения модели извлечения.

Что пишет в `--out`:
  facts.jsonl       — по строке на факт (цитата, тип, сумма, источник, сплит)
  sft_facts.jsonl   — пара «документ → JSON фактов» для дообучения
  links.jsonl       — связи (одно событие / разные) с цитатами сторон
  sft_links.jsonl   — пара «два фрагмента → same_event»
  splits.json       — какое дело в каком сплите (по делу, не по документу)
  stats.json        — счётчики
  CARD.md           — карточка набора: происхождение и ограничения

Сплит считается по хешу case_id, поэтому воспроизводим и не зависит от порядка.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
DEFAULT_GOLD = REPO / "data" / "gold"
DEFAULT_OUT = DEFAULT_GOLD / "training"

FACT_TYPES = {
    "поставка", "оплата", "договор", "задолженность", "ущерб", "документ",
    "норма права", "срок", "процессуальное действие", "заседание",
    "судебный акт", "иное",
}

EXTRACT_SYSTEM = (
    "Ты извлекаешь юридические факты из текста судебного дела. "
    "Верни только JSON-массив объектов {\"quote\", \"fact_type\", \"amount\"}. "
    "quote — дословный фрагмент из документа; ничего не придумывай. "
    "Если фактов нет — верни []."
)

LINK_SYSTEM = (
    "Ты определяешь, описывают ли два фрагмента из разных документов одно и то же "
    "событие. Верни только JSON {\"same_event\": true|false}."
)


def norm(text: str) -> str:
    return " ".join((text or "").split())


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def assign_split(case_id: str) -> str:
    """80/10/10 по делу: один случай не попадает в два сплита."""
    digest = hashlib.sha256(case_id.encode("utf-8")).hexdigest()
    bucket = int(digest[:8], 16) % 100
    if bucket < 80:
        return "train"
    if bucket < 90:
        return "val"
    return "test"


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def fact_answer(facts: list[dict[str, Any]]) -> str:
    payload = [
        {
            "quote": fact["quote"],
            "fact_type": fact.get("fact_type", "иное"),
            "amount": fact.get("amount"),
        }
        for fact in facts
    ]
    return json.dumps(payload, ensure_ascii=False)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Gold → обучающие данные")
    parser.add_argument("--gold", type=Path, default=DEFAULT_GOLD)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")

    gold = args.gold
    out = args.out
    out.mkdir(parents=True, exist_ok=True)

    facts_rows: list[dict[str, Any]] = []
    sft_facts: list[dict[str, Any]] = []
    links_rows: list[dict[str, Any]] = []
    sft_links: list[dict[str, Any]] = []
    splits: dict[str, str] = {}
    type_counts: Counter[str] = Counter()
    skipped_links = 0

    for case_dir in sorted(p for p in gold.iterdir() if p.is_dir()):
        if not (case_dir / "gold.jsonl").exists() and not (case_dir / "gold_links.jsonl").exists():
            continue
        case_id = case_dir.name
        split = assign_split(case_id)
        splits[case_id] = split

        facts = load_jsonl(case_dir / "gold.jsonl")
        by_source: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for fact in facts:
            span = fact.get("span") or {}
            source_id = str(span.get("source_id") or "")
            quote = str(span.get("quote") or "")
            if not source_id or not quote:
                continue
            fact_type = str(fact.get("fact_type") or "иное")
            type_counts[fact_type] += 1
            row = {
                "case_id": case_id,
                "source_id": source_id,
                "quote": quote,
                "start": span.get("start"),
                "end": span.get("end"),
                "fact_type": fact_type,
                "amount": fact.get("amount"),
                "negation": bool(fact.get("negation")),
                "split": split,
            }
            facts_rows.append(row)
            by_source[source_id].append(row)

        for source_id, source_facts in by_source.items():
            source_path = gold / "source" / case_id / f"{source_id}.txt"
            if not source_path.exists():
                continue
            text = source_path.read_text(encoding="utf-8")
            sft_facts.append(
                {
                    "case_id": case_id,
                    "source_id": source_id,
                    "split": split,
                    "messages": [
                        {"role": "system", "content": EXTRACT_SYSTEM},
                        {"role": "user", "content": text},
                        {"role": "assistant", "content": fact_answer(source_facts)},
                    ],
                }
            )

        items_path = case_dir / "input-facts.json"
        items: dict[str, dict[str, Any]] = {}
        if items_path.exists():
            for item in json.loads(items_path.read_text(encoding="utf-8")).get("items") or []:
                items[str(item.get("item_id"))] = item

        for link in load_jsonl(case_dir / "gold_links.jsonl"):
            event = items.get(str(link.get("event_id") or "").removeprefix("ev-"))
            mention = items.get(str(link.get("mention_id") or ""))
            if not event or not mention:
                skipped_links += 1
                continue
            same = str(link.get("expected_status")) == "LINK_CONFIRMED"
            row = {
                "case_id": case_id,
                "event": {"quote": event.get("quote"), "source_id": event.get("source_id")},
                "mention": {"quote": mention.get("quote"), "source_id": mention.get("source_id")},
                "same_event": same,
                "split": split,
            }
            links_rows.append(row)
            sft_links.append(
                {
                    "case_id": case_id,
                    "split": split,
                    "messages": [
                        {"role": "system", "content": LINK_SYSTEM},
                        {
                            "role": "user",
                            "content": json.dumps(
                                {
                                    "a": {
                                        "text": event.get("quote"),
                                        "doc": event.get("source_id"),
                                    },
                                    "b": {
                                        "text": mention.get("quote"),
                                        "doc": mention.get("source_id"),
                                    },
                                },
                                ensure_ascii=False,
                            ),
                        },
                        {"role": "assistant", "content": json.dumps({"same_event": same})},
                    ],
                }
            )

    write_jsonl(out / "facts.jsonl", facts_rows)
    write_jsonl(out / "sft_facts.jsonl", sft_facts)
    write_jsonl(out / "links.jsonl", links_rows)
    write_jsonl(out / "sft_links.jsonl", sft_links)
    (out / "splits.json").write_text(
        json.dumps(splits, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8"
    )

    split_counts = Counter(row["split"] for row in facts_rows)
    stats = {
        "facts": len(facts_rows),
        "fact_documents": len(sft_facts),
        "links": len(links_rows),
        "link_confirmed": sum(1 for row in links_rows if row["same_event"]),
        "link_separate": sum(1 for row in links_rows if not row["same_event"]),
        "cases": len(splits),
        "facts_by_split": dict(split_counts),
        "types": dict(type_counts),
        "skipped_links": skipped_links,
    }
    (out / "stats.json").write_text(
        json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    card = [
        "# Gold: обучающий набор",
        "",
        f"Фактов: **{stats['facts']}** · документов с фактами: **{stats['fact_documents']}**",
        f"Связей: **{stats['links']}** ({stats['link_confirmed']} «одно событие», "
        f"{stats['link_separate']} «разные»)",
        f"Дел: **{stats['cases']}**, сплит по делу: {dict(split_counts)}",
        "",
        "## Откуда",
        "",
        "Ручная разметка в локальном приложении `docs/gold-site` по документам дел.",
        "Каждая цитата проверена по тексту источника, координаты пересчитаны.",
        "",
        "## Ограничения",
        "",
        "- Суммы в части дел обезличены в самих судебных актах (`<ОБЕЗЛИЧИНО>`):",
        "  такие факты помечены `amount: null`.",
        "- 34 связи по совпадению суммы отмечены пакетным решением владельца,",
        "  а не поштучно; в `gold_links.jsonl` это видно по `annotation_id`.",
        "- Связи редки: корпус содержит мало независимых подтверждений одного факта.",
    ]
    (out / "CARD.md").write_text("\n".join(card) + "\n", encoding="utf-8")

    print(json.dumps(stats, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
