"""Метрики ИИ-судьи против золотых меток (протокол v2, раздел 6).

Четыре метрики обязательны, и каждая отвечает на свой вопрос:

1. «принят без правок» — доля документов, которые юрист пропустил бы
   без единой правки. Считается по золотой формуле, не по нашей.
2. фактические ошибки на документ — среднее, медиана, разброс, минимум
   и максимум. Среднее в одиночку врёт при тяжёлом хвосте.
3. доля ложных цитат — Σложных / Σпроверенных, с интервалом Уилсона.
4. accuracy по каждому критерию + macro-average.

Accuracy без CI не отчитываем: на 80 документах разница 0,05 обычно
внутри шума. Wilson-интервал считается в чистом Python.

Отдельно: ни одна метрика не «достраивается». Если в золоте и прогнозе
разные наборы документов — это ошибка, а не повод сравнивать по пересечению.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from hashlib import sha256
from pathlib import Path
from statistics import median, pstdev
from typing import cast

from app.gold.schema import CRITERIA, CRITERIA_TITLES, DOC_TYPES, Annotation

Z_95 = 1.959963984540054


def wilson_interval(successes: int, n: int, z: float = Z_95) -> tuple[float, float]:
    """Интервал Уилсона для доли. Корректен и при 0/n, и при n/n."""
    if n <= 0:
        raise ValueError("n должно быть положительным")
    if successes < 0 or successes > n:
        raise ValueError(f"successes={successes} вне диапазона 0..{n}")
    p = successes / n
    denominator = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denominator
    margin = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denominator
    return (max(0.0, centre - margin), min(1.0, centre + margin))


@dataclass
class CriterionAccuracy:
    criterion: str
    title: str
    n: int
    correct: int
    accuracy: float
    ci: tuple[float, float]

    def to_dict(self) -> dict[str, object]:
        data = asdict(self)
        data["ci"] = list(self.ci)
        return data


@dataclass
class SliceReport:
    """Один срез: вся выборка или конкретный тип документа."""

    name: str
    n_docs: int
    accepted: int
    accepted_rate: float
    accepted_ci: tuple[float, float]
    gold_accepted: int
    fact_errors_mean: float
    fact_errors_median: float
    fact_errors_stdev: float
    fact_errors_min: int
    fact_errors_max: int
    citations_checked: int
    citations_false: int
    false_citation_rate: float | None
    false_citation_ci: tuple[float, float] | None
    criteria: dict[str, CriterionAccuracy] = field(default_factory=dict)
    macro_accuracy: float = 0.0

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "n_docs": self.n_docs,
            "accepted": self.accepted,
            "accepted_rate": self.accepted_rate,
            "gold_accepted": self.gold_accepted,
            "accepted_ci": list(self.accepted_ci),
            "fact_errors_mean": self.fact_errors_mean,
            "fact_errors_median": self.fact_errors_median,
            "fact_errors_stdev": self.fact_errors_stdev,
            "fact_errors_min": self.fact_errors_min,
            "fact_errors_max": self.fact_errors_max,
            "citations_checked": self.citations_checked,
            "citations_false": self.citations_false,
            "false_citation_rate": self.false_citation_rate,
            "false_citation_ci": (
                list(self.false_citation_ci) if self.false_citation_ci else None
            ),
            "criteria": {k: v.to_dict() for k, v in self.criteria.items()},
            "macro_accuracy": self.macro_accuracy,
        }


@dataclass
class EvalReport:
    n_docs: int
    overall: SliceReport | None
    by_doc_type: dict[str, SliceReport] = field(default_factory=dict)
    worst_docs: list[dict[str, object]] = field(default_factory=list)
    meta: dict[str, object] = field(default_factory=dict)
    gold_sha256: str = ""
    predictions_sha256: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "n_docs": self.n_docs,
            "overall": self.overall.to_dict() if self.overall else None,
            "by_doc_type": {k: v.to_dict() for k, v in self.by_doc_type.items()},
            "worst_docs": self.worst_docs,
            "meta": self.meta,
            "gold_sha256": self.gold_sha256,
            "predictions_sha256": self.predictions_sha256,
        }

    def to_markdown(self, *, title: str = "Оценка ИИ-судьи против золотых меток") -> str:
        lines = [f"# {title}", ""]
        if self.overall is None:
            return "\n".join(lines + ["Нет данных."])

        overall = self.overall
        lines += [
            f"Документов: **{self.n_docs}**. "
            f"Золото sha256 `{self.gold_sha256[:16]}…`, "
            f"прогноз sha256 `{self.predictions_sha256[:16]}…`.",
            "",
            "## Итог",
            "",
            "| Метрика | Значение | 95 % CI |",
            "|---|---|---|",
            f"| Принят без правок (ИИ) | {overall.accepted}/{overall.n_docs} "
            f"= {overall.accepted_rate:.1%} | "
            f"{overall.accepted_ci[0]:.1%}–{overall.accepted_ci[1]:.1%} |",
            f"| Фактические ошибки на документ (среднее) | {overall.fact_errors_mean:.2f} | — |",
            f"| Фактические ошибки (медиана / σ / min–max) | "
            f"{overall.fact_errors_median:.1f} / {overall.fact_errors_stdev:.2f} / "
            f"{overall.fact_errors_min}–{overall.fact_errors_max} | — |",
        ]
        if overall.false_citation_rate is not None:
            false_citation_ci = cast(tuple[float, float], overall.false_citation_ci)
            lines.append(
                f"| Ложные цитаты | {overall.citations_false}/{overall.citations_checked} "
                f"= {overall.false_citation_rate:.1%} | "
                f"{false_citation_ci[0]:.1%}–{false_citation_ci[1]:.1%} |"
            )
        else:
            lines.append("| Ложные цитаты | нет проверенных цитат | — |")
        lines.append(f"| Macro-average по К1–К4 | {overall.macro_accuracy:.1%} | — |")
        lines += [
            "",
            "## По критериям",
            "",
            "| Критерий | Верно | n | Accuracy | 95 % CI |",
            "|---|---|---|---|---|",
        ]
        for criterion in CRITERIA:
            item = overall.criteria.get(criterion)
            if item is None:
                continue
            lines.append(
                f"| {criterion} {CRITERIA_TITLES[criterion]} | {item.correct} | {item.n} | "
                f"{item.accuracy:.1%} | {item.ci[0]:.1%}–{item.ci[1]:.1%} |"
            )
        if self.by_doc_type:
            lines += [
                "",
                "## По типам документов",
                "",
                "| Тип | Документов | Принят без правок | Факт. ошибки (среднее) | "
                "Ложные цитаты |",
                "|---|---|---|---|---|",
            ]
            for doc_type, slc in self.by_doc_type.items():
                rate = "—" if slc.false_citation_rate is None else f"{slc.false_citation_rate:.1%}"
                lines.append(
                    f"| {DOC_TYPES.get(doc_type, doc_type)} | {slc.n_docs} | "
                    f"{slc.accepted_rate:.1%} | {slc.fact_errors_mean:.2f} | {rate} |"
                )
        if self.worst_docs:
            lines += [
                "",
                "## Худшие документы",
                "",
                "| Документ | Блокирующих | Ф1+Ф2 | Принят |",
                "|---|---|---|---|",
            ]
            for worst in self.worst_docs:
                lines.append(
                    f"| {worst['doc_id']} | {worst['blocking_total']} | "
                    f"{worst['fact_errors']} | {'да' if worst['accepted'] else 'нет'} |"
                )
        if self.meta:
            lines += [
                "",
                "## Воспроизводимость",
                "",
                "```json",
                json.dumps(self.meta, ensure_ascii=False, indent=2),
                "```",
            ]
        return "\n".join(lines) + "\n"


def _slice(name: str, pairs: Sequence[tuple[Annotation, Annotation]]) -> SliceReport:
    n = len(pairs)
    if n == 0:
        return SliceReport(
            name=name,
            n_docs=0,
            accepted=0,
            accepted_rate=0.0,
            accepted_ci=(0.0, 0.0),
            gold_accepted=0,
            fact_errors_mean=0.0,
            fact_errors_median=0.0,
            fact_errors_stdev=0.0,
            fact_errors_min=0,
            fact_errors_max=0,
            citations_checked=0,
            citations_false=0,
            false_citation_rate=None,
            false_citation_ci=None,
        )

    gold_accepted = sum(1 for _, gold in pairs if gold.statuses()["accepted_without_edits"])
    pred_accepted = sum(1 for pred, _ in pairs if pred.statuses()["accepted_without_edits"])
    fact_errors = [pred.err_f1 + pred.err_f2 for pred, _ in pairs]
    citations_checked = sum(pred.citations_checked for pred, _ in pairs)
    citations_false = sum(pred.citations_false for pred, _ in pairs)

    criteria: dict[str, CriterionAccuracy] = {}
    for criterion in CRITERIA:
        correct = sum(
            1 for pred, gold in pairs if pred.statuses()[criterion] == gold.statuses()[criterion]
        )
        criteria[criterion] = CriterionAccuracy(
            criterion=criterion,
            title=CRITERIA_TITLES[criterion],
            n=n,
            correct=correct,
            accuracy=correct / n,
            ci=wilson_interval(correct, n),
        )
    macro = sum(c.accuracy for c in criteria.values()) / len(criteria)

    return SliceReport(
        name=name,
        n_docs=n,
        accepted=pred_accepted,
        accepted_rate=pred_accepted / n,
        accepted_ci=wilson_interval(pred_accepted, n),
        gold_accepted=gold_accepted,
        fact_errors_mean=sum(fact_errors) / n,
        fact_errors_median=median(fact_errors),
        fact_errors_stdev=pstdev(fact_errors) if n > 1 else 0.0,
        fact_errors_min=min(fact_errors),
        fact_errors_max=max(fact_errors),
        citations_checked=citations_checked,
        citations_false=citations_false,
        false_citation_rate=(citations_false / citations_checked) if citations_checked else None,
        false_citation_ci=(
            wilson_interval(citations_false, citations_checked) if citations_checked else None
        ),
        criteria=criteria,
        macro_accuracy=macro,
    )


def evaluate_predictions(
    predictions: Sequence[Annotation],
    gold: Sequence[Annotation],
    *,
    meta: Mapping[str, object] | None = None,
    gold_path: str | Path | None = None,
    predictions_path: str | Path | None = None,
    worst_n: int = 10,
) -> EvalReport:
    """Сравнить прогон ИИ с золотыми метками по всем четырём метрикам."""
    pred_by_doc = {r.doc_id: r for r in predictions}
    gold_by_doc = {r.doc_id: r for r in gold}
    if len(pred_by_doc) != len(predictions):
        raise ValueError("в прогнозе повторяются doc_id")
    if len(gold_by_doc) != len(gold):
        raise ValueError("в золоте повторяются doc_id")
    if set(pred_by_doc) != set(gold_by_doc):
        missing_pred = sorted(set(gold_by_doc) - set(pred_by_doc))
        missing_gold = sorted(set(pred_by_doc) - set(gold_by_doc))
        problems = []
        if missing_pred:
            problems.append(f"в прогнозе нет документов золота: {', '.join(missing_pred)}")
        if missing_gold:
            problems.append(f"в золоте нет документов прогноза: {', '.join(missing_gold)}")
        raise ValueError("; ".join(problems))

    pairs = [(pred_by_doc[doc_id], gold_by_doc[doc_id]) for doc_id in sorted(gold_by_doc)]
    report = EvalReport(
        n_docs=len(pairs),
        overall=_slice("all", pairs),
        meta=dict(meta or {}),
        gold_sha256=_file_sha256(gold_path) if gold_path else "",
        predictions_sha256=_file_sha256(predictions_path) if predictions_path else "",
    )

    for doc_type in DOC_TYPES:
        subset = [(pred, g) for pred, g in pairs if g.doc_type == doc_type]
        if subset:
            report.by_doc_type[doc_type] = _slice(doc_type, subset)

    worst = sorted(
        pairs,
        key=lambda pair: (
            -(pair[0].blocking_total + pair[0].err_f1 + pair[0].err_f2),
            pair[0].doc_id,
        ),
    )[:worst_n]
    report.worst_docs = [
        {
            "doc_id": pred.doc_id,
            "doc_type": pred.doc_type,
            "blocking_total": pred.blocking_total,
            "fact_errors": pred.err_f1 + pred.err_f2,
            "false_citations": pred.citations_false,
            "accepted": bool(pred.statuses()["accepted_without_edits"]),
            "gold_accepted": bool(gold_by_doc[pred.doc_id].statuses()["accepted_without_edits"]),
        }
        for pred, _ in worst
    ]
    return report


def _file_sha256(path: str | Path | None) -> str:
    if path is None:
        return ""
    data = Path(path).read_bytes()
    return sha256(data).hexdigest()
