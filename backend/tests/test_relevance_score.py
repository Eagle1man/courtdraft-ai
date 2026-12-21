"""Метрика релевантности выдержек на синтетическом тексте.

Тесты не ходят в сеть и не читают реальные дела: проверяется только логика
покрытия фактов, норм, достижимости, точности и базлайнов.
"""

from __future__ import annotations

from scripts.relevance.score import (
    ReferenceCase,
    fact_covered,
    first_baseline,
    grade,
    norm_covered,
    parse_norm,
    random_baseline,
    reachable_facts,
)

FACT_WITH_NUMBER = "перечисление 150000 рублей"
FACT_WITHOUT_NUMBER = "заключение договора аренды"

CASE = ReferenceCase(
    case_id="synthetic-1",
    text=(
        "Суд установил, что между сторонами заключён договор аренды помещения. "
        "Истец перечислил 150000 рублей, однако ответчик не вернул сумму. "
        "Согласно ст. 15 ГК РФ убытки подлежат возмещению."
    ),
    key_facts=(FACT_WITH_NUMBER, FACT_WITHOUT_NUMBER),
    norms=("ст. 15 ГК РФ",),
)

QUOTE_AMOUNT = "Истец перечислил 150000 рублей на счёт ответчика."
QUOTE_RENT = "Между сторонами заключён договор аренды помещения."
QUOTE_NORM = "Согласно ст. 15 ГК РФ убытки подлежат возмещению."
QUOTE_WEATHER = "Погода в день судебного заседания была солнечной."


class TestFactCoverage:
    def test_fact_with_number_requires_number(self) -> None:
        assert fact_covered(FACT_WITH_NUMBER, QUOTE_AMOUNT)
        assert not fact_covered(FACT_WITH_NUMBER, "Истец перечислил деньги")

    def test_number_with_space_is_same_amount(self) -> None:
        # Разделитель разрядов не должен превращать сумму в другой факт.
        assert fact_covered(FACT_WITH_NUMBER, "Перечислено 150 000 рублей")

    def test_fact_without_number_matches_by_stems(self) -> None:
        assert fact_covered(FACT_WITHOUT_NUMBER, QUOTE_RENT)
        assert not fact_covered(FACT_WITHOUT_NUMBER, "Стороны подписали соглашение")

    def test_empty_fact_is_never_covered(self) -> None:
        assert not fact_covered("", QUOTE_AMOUNT)


class TestNormCoverage:
    def test_norm_parsed_with_code(self) -> None:
        assert parse_norm("ст. 15 ГК РФ") == ("15", "ГК")
        assert parse_norm("статья без номера") is None

    def test_norm_requires_article_and_code(self) -> None:
        assert norm_covered("ст. 15 ГК РФ", QUOTE_NORM)
        assert not norm_covered("ст. 15 ГК РФ", "Согласно ст. 16 ГК РФ")
        assert not norm_covered("ст. 15 ГК РФ", "Согласно ст. 15 УК РФ")

    def test_code_is_not_matched_inside_another_word(self) -> None:
        # «УК» внутри «УКАЗА» — не упоминание Уголовного кодекса.
        assert not norm_covered("ст. 15 УК РФ", "Согласно ст. 15 УКАЗА")

    def test_norm_without_article_is_not_checkable(self) -> None:
        assert not norm_covered("обычай делового оборота", "обычай делового оборота")


class TestReachability:
    def test_only_facts_from_pool_count_in_recall(self) -> None:
        pool = (QUOTE_AMOUNT, QUOTE_WEATHER)
        assert reachable_facts(CASE, pool) == [FACT_WITH_NUMBER]

        metrics = grade(CASE, [QUOTE_AMOUNT], pool=pool)
        assert metrics.facts_total == 2
        assert metrics.facts_reachable == 1
        assert metrics.facts_covered == 1
        assert metrics.recall == 1.0

    def test_reachable_but_not_selected_lowers_recall(self) -> None:
        pool = (QUOTE_AMOUNT, QUOTE_RENT)
        metrics = grade(CASE, [QUOTE_WEATHER], pool=pool)
        assert metrics.facts_reachable == 2
        assert metrics.facts_covered == 0
        assert metrics.recall == 0.0


class TestPrecision:
    def test_half_of_selected_is_relevant(self) -> None:
        pool = (QUOTE_AMOUNT, QUOTE_RENT, QUOTE_NORM, QUOTE_WEATHER)
        metrics = grade(CASE, [QUOTE_AMOUNT, QUOTE_WEATHER], pool=pool)
        assert metrics.quotes == 2
        assert metrics.relevant == 1
        assert metrics.precision == 0.5

    def test_empty_selection_has_zero_precision(self) -> None:
        metrics = grade(CASE, [], pool=(QUOTE_AMOUNT,))
        assert metrics.quotes == 0
        assert metrics.precision == 0.0

    def test_unparseable_norm_is_outside_denominator(self) -> None:
        case = ReferenceCase(
            case_id="synthetic-2",
            text="Текст дела.",
            key_facts=(),
            norms=("ст. 15 ГК РФ", "обычай делового оборота"),
        )
        metrics = grade(case, [QUOTE_NORM], pool=(QUOTE_NORM,))
        assert metrics.norm_total == 1
        assert metrics.norm_hit == 1
        assert metrics.norm_recall == 1.0


class TestBaselines:
    def test_first_baseline_takes_pool_prefix(self) -> None:
        pool = (QUOTE_WEATHER, QUOTE_AMOUNT, QUOTE_RENT)
        selected = first_baseline(pool, 2)
        assert selected == [QUOTE_WEATHER, QUOTE_AMOUNT]
        assert grade(CASE, selected, pool=pool).precision == 0.5

    def test_random_baseline_is_reproducible(self) -> None:
        pool = (QUOTE_AMOUNT, QUOTE_RENT, QUOTE_NORM, QUOTE_WEATHER)
        assert random_baseline(pool, 2, seed=7) == random_baseline(pool, 2, seed=7)
        assert random_baseline(pool, 3, seed=7) != random_baseline(pool, 3, seed=8)

    def test_random_baseline_handles_short_pool(self) -> None:
        pool = (QUOTE_AMOUNT, QUOTE_RENT)
        assert random_baseline(pool, 10, seed=1) == list(pool)
        assert random_baseline(pool, 0, seed=1) == []
