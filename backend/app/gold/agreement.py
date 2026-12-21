"""Согласие разметчиков: Po, Cohen's kappa, Gwet's AC1, prevalence.

Зачем все три, а не только kappa. При редких ошибках (почти все документы
«1») kappa падает даже при высокой реальной согласованности — это парадокс
распространённости, а не «плохие разметчики». Если отчитываться одной
kappa, рабочую разметку можно забраковать, а раздутую — принять.

AC1 устойчив к парадоксу: вероятность случайного совпадения считается по
объединённой доле «1», а не по произведению маргиналов. Поэтому протокол
требует отчитывать kappa и AC1 вместе с Po и prevalence.

Реализация без numpy/scipy: объём — десятки документов, а бутстрап на
2000 пересчётов считается за доли секунды. Заодно результат побитово
воспроизводим при фиксированном seed, чего у внешней библиотеки нет.
"""

from __future__ import annotations

import random
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass, field
from statistics import mean
from typing import cast

from app.gold.schema import CRITERIA, CRITERIA_TITLES, Annotation, GoldFormatError

KAPPA_MIN = 0.60
AC1_MIN = 0.70
PARADOX_KAPPA_MAX = 0.40

DEFAULT_BOOTSTRAP = 2000
DEFAULT_SEED = 20261117


def _as_binary(pairs: Sequence[tuple[int, int]], name: str) -> list[tuple[int, int]]:
    for a, b in pairs:
        if a not in (0, 1) or b not in (0, 1):
            raise ValueError(f"{name}: метки должны быть 0/1, получено ({a}, {b})")
    return list(pairs)


def po(pairs: Sequence[tuple[int, int]]) -> float:
    """Доля полного совпадения — без поправки на случайность."""
    if not pairs:
        raise ValueError("пустой список пар")
    return sum(1 for a, b in pairs if a == b) / len(pairs)


def cohen_kappa(pairs: Sequence[tuple[int, int]]) -> float | None:
    """Cohen's kappa. None — когда оба разметчика поставили одну и ту же метку
    всем документам (ожидаемое согласие = 1, kappa не определена)."""
    pairs = _as_binary(pairs, "kappa")
    n = len(pairs)
    if n == 0:
        raise ValueError("пустой список пар")
    observed = sum(1 for a, b in pairs if a == b) / n
    p_a1 = sum(a for a, _ in pairs) / n
    p_b1 = sum(b for _, b in pairs) / n
    expected = p_a1 * p_b1 + (1 - p_a1) * (1 - p_b1)
    if expected >= 1.0:
        return None
    return (observed - expected) / (1 - expected)


def pooled_prevalence(pairs: Sequence[tuple[int, int]]) -> float:
    """Доля «1» по объединённым оценкам обоих разметчиков (как требует AC1)."""
    if not pairs:
        raise ValueError("пустой список пар")
    return (sum(a for a, _ in pairs) + sum(b for _, b in pairs)) / (2 * len(pairs))


def gwet_ac1(pairs: Sequence[tuple[int, int]]) -> float:
    """Gwet's AC1 для двух категорий, объединённые маргиналы."""
    pairs = _as_binary(pairs, "AC1")
    observed = po(pairs)
    pi = pooled_prevalence(pairs)
    expected = 2 * pi * (1 - pi)
    if expected >= 1.0:
        return 1.0
    return (observed - expected) / (1 - expected)


def _percentile(sorted_values: Sequence[float], q: float) -> float:
    if not sorted_values:
        raise ValueError("пустая выборка")
    if len(sorted_values) == 1:
        return sorted_values[0]
    position = q * (len(sorted_values) - 1)
    lower = int(position)
    upper = min(lower + 1, len(sorted_values) - 1)
    weight = position - lower
    return sorted_values[lower] * (1 - weight) + sorted_values[upper] * weight


@dataclass
class CriterionAgreement:
    criterion: str
    title: str
    n: int
    po: float
    kappa: float | None
    ac1: float
    prevalence: float
    prevalence_a: float
    prevalence_b: float
    kappa_ci: tuple[float | None, float | None]
    ac1_ci: tuple[float, float]
    prevalence_paradox: bool
    passed: bool

    def to_dict(self) -> dict[str, object]:
        data = asdict(self)
        data["kappa_ci"] = list(self.kappa_ci)
        data["ac1_ci"] = list(self.ac1_ci)
        return data


@dataclass
class AgreementReport:
    n_docs: int
    annotator_a: str
    annotator_b: str
    criteria: dict[str, CriterionAgreement] = field(default_factory=dict)
    disagreements: list[dict[str, object]] = field(default_factory=list)
    bootstrap: int = DEFAULT_BOOTSTRAP
    seed: int = DEFAULT_SEED
    problems: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return bool(self.criteria) and all(c.passed for c in self.criteria.values())

    def to_dict(self) -> dict[str, object]:
        return {
            "n_docs": self.n_docs,
            "annotator_a": self.annotator_a,
            "annotator_b": self.annotator_b,
            "bootstrap": self.bootstrap,
            "seed": self.seed,
            "passed": self.passed,
            "criteria": {k: v.to_dict() for k, v in self.criteria.items()},
            "disagreements": self.disagreements,
            "problems": self.problems,
        }

    def to_markdown(self, *, title: str = "Согласие разметчиков") -> str:
        lines = [
            f"# {title}",
            "",
            f"Документов: **{self.n_docs}**, разметчики: "
            f"`{self.annotator_a}` и `{self.annotator_b}`.",
            f"Бутстрап: {self.bootstrap} пересчётов, seed {self.seed} (95 % интервал).",
            "",
            "| Критерий | n | Po | kappa (95 % CI) | AC1 (95 % CI) | prevalence | Порог | Итог |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for criterion in CRITERIA:
            item = self.criteria.get(criterion)
            if item is None:
                continue
            kappa = "n/a" if item.kappa is None else f"{item.kappa:.3f}"
            if item.kappa_ci[0] is not None:
                lo = "n/a" if item.kappa_ci[0] is None else f"{item.kappa_ci[0]:.3f}"
                hi = "n/a" if item.kappa_ci[1] is None else f"{item.kappa_ci[1]:.3f}"
                kappa_cell = f"{kappa} ({lo}–{hi})"
            else:
                kappa_cell = kappa
            lines.append(
                "| {c} {t} | {n} | {po:.3f} | {k} | {ac1:.3f} ({lo:.3f}–{hi:.3f}) | {prev:.3f} | "
                "kappa≥{km:.2f}, AC1≥{am:.2f} | {res} |".format(
                    c=criterion,
                    t=CRITERIA_TITLES[criterion],
                    n=item.n,
                    po=item.po,
                    k=kappa_cell,
                    ac1=item.ac1,
                    lo=item.ac1_ci[0],
                    hi=item.ac1_ci[1],
                    prev=item.prevalence,
                    km=KAPPA_MIN,
                    am=AC1_MIN,
                    res="прошёл" if item.passed else "**не прошёл**",
                )
            )
        lines.append("")
        if any(c.prevalence_paradox for c in self.criteria.values()):
            lines += [
                "## Парадокс распространённости",
                "",
                "kappa < 0,40 при AC1 ≥ 0,70 — это редкие ошибки, а не плохие разметчики.",
                "Разбор расхождений всё равно обязателен, но пересматривать рубрику рано.",
                "",
            ]
        if self.disagreements:
            lines += [
                f"## Расхождения ({len(self.disagreements)})",
                "",
                "| Документ | Критерий | Разметчик A | Разметчик B |",
                "|---|---|---|---|",
            ]
            for disagreement in self.disagreements:
                lines.append(
                    f"| {disagreement['doc_id']} | {disagreement['criterion']} | "
                    f"{disagreement['a']} | {disagreement['b']} |"
                )
            lines.append("")
        if self.problems:
            lines += ["## Проблемы", ""] + [f"- {p}" for p in self.problems] + [""]
        return "\n".join(lines)


def _pairs_by_criterion(
    rows_a: Sequence[Annotation],
    rows_b: Sequence[Annotation],
) -> tuple[list[tuple[str, str, int, int]], dict[str, list[tuple[int, int]]], list[str]]:
    by_doc_a = {r.doc_id: r for r in rows_a}
    by_doc_b = {r.doc_id: r for r in rows_b}
    problems: list[str] = []

    only_a = sorted(set(by_doc_a) - set(by_doc_b))
    only_b = sorted(set(by_doc_b) - set(by_doc_a))
    if only_a:
        problems.append(f"разметчик B не размечил документы: {', '.join(only_a)}")
    if only_b:
        problems.append(f"разметчик A не размечил документы: {', '.join(only_b)}")

    triples: list[tuple[str, str, int, int]] = []
    pairs: dict[str, list[tuple[int, int]]] = {c: [] for c in CRITERIA}
    for doc_id in sorted(set(by_doc_a) & set(by_doc_b)):
        a, b = by_doc_a[doc_id], by_doc_b[doc_id]
        if a.doc_type != b.doc_type:
            problems.append(
                f"документ {doc_id}: doc_type расходится ({a.doc_type} против {b.doc_type})"
            )
        statuses_a, statuses_b = a.statuses(), b.statuses()
        for criterion in CRITERIA:
            pairs[criterion].append((statuses_a[criterion], statuses_b[criterion]))
            triples.append((doc_id, criterion, statuses_a[criterion], statuses_b[criterion]))
    return triples, pairs, problems


def _bootstrap_ci(
    pairs: Sequence[tuple[int, int]],
    statistic: Callable[[Sequence[tuple[int, int]]], float | None],
    *,
    n_boot: int,
    rng: random.Random,
) -> tuple[float, float] | tuple[None, None]:
    if not pairs:
        return (None, None)
    values: list[float] = []
    n = len(pairs)
    for _ in range(n_boot):
        sample = [pairs[rng.randrange(n)] for _ in range(n)]
        value = statistic(sample)
        if value is not None:
            values.append(value)
    if not values:
        return (None, None)
    values.sort()
    return (_percentile(values, 0.025), _percentile(values, 0.975))


def agreement_report(
    rows_a: Sequence[Annotation],
    rows_b: Sequence[Annotation],
    *,
    bootstrap: int = DEFAULT_BOOTSTRAP,
    seed: int = DEFAULT_SEED,
) -> AgreementReport:
    """Полный отчёт согласия двух разметчиков по четырём критериям."""
    if not rows_a or not rows_b:
        raise ValueError("на вход нужны непустые листы обоих разметчиков")

    annotator_a = sorted({r.annotator_id for r in rows_a})
    annotator_b = sorted({r.annotator_id for r in rows_b})
    if len(annotator_a) > 1 or len(annotator_b) > 1:
        raise GoldFormatError(
            [
                "в одном листе несколько annotator_id: "
                f"{', '.join(sorted(set(annotator_a + annotator_b)))} — "
                "листы должны быть раздельные"
            ]
        )

    triples, pairs, problems = _pairs_by_criterion(rows_a, rows_b)
    report = AgreementReport(
        n_docs=len({r.doc_id for r in rows_a} & {r.doc_id for r in rows_b}),
        annotator_a=annotator_a[0],
        annotator_b=annotator_b[0],
        bootstrap=bootstrap,
        seed=seed,
        problems=problems,
    )

    for criterion in CRITERIA:
        criterion_pairs = pairs[criterion]
        if not criterion_pairs:
            continue
        # Случайность нужна только для воспроизводимого бутстрапа, не для безопасности.
        rng = random.Random(seed)  # noqa: S311
        kappa = cohen_kappa(criterion_pairs)
        ac1 = gwet_ac1(criterion_pairs)
        kappa_ci = (
            _bootstrap_ci(criterion_pairs, cohen_kappa, n_boot=bootstrap, rng=rng)
            if kappa is not None
            else (None, None)
        )
        ac1_ci = cast(
            tuple[float, float],
            _bootstrap_ci(criterion_pairs, gwet_ac1, n_boot=bootstrap, rng=rng),
        )

        kappa_ok = kappa is not None and kappa >= KAPPA_MIN
        ac1_ok = ac1 >= AC1_MIN
        prevalence = pooled_prevalence(criterion_pairs)
        if kappa is None:
            report.problems.append(
                f"{criterion}: kappa не определена — оба разметчика поставили одну и ту же "
                "метку всем документам. Согласие по такому критерию доказать нельзя: "
                "нужна выборка с вариацией меток."
            )
        report.criteria[criterion] = CriterionAgreement(
            criterion=criterion,
            title=CRITERIA_TITLES[criterion],
            n=len(criterion_pairs),
            po=po(criterion_pairs),
            kappa=kappa,
            ac1=ac1,
            prevalence=prevalence,
            prevalence_a=mean(a for a, _ in criterion_pairs),
            prevalence_b=mean(b for _, b in criterion_pairs),
            kappa_ci=kappa_ci,
            ac1_ci=ac1_ci,
            prevalence_paradox=(
                kappa is not None and kappa < PARADOX_KAPPA_MAX and ac1 >= AC1_MIN
            ),
            passed=bool(kappa_ok and ac1_ok),
        )

    report.disagreements = [
        {"doc_id": doc_id, "criterion": criterion, "a": a, "b": b}
        for doc_id, criterion, a, b in triples
        if a != b
    ]
    return report


def disagreement_table(report: AgreementReport) -> Iterable[dict[str, object]]:
    """Расхождения в порядке документа: удобно переносить в лист арбитра."""
    return sorted(report.disagreements, key=lambda x: (str(x["doc_id"]), str(x["criterion"])))
