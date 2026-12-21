from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path

from app.services.norm_as_of import (
    AsOfDecision,
    detect_norm_kind,
    resolve_as_of_for_norm,
    to_v15_status,
)


@dataclass
class Fact:
    fact_type: str | None = None
    event_date: object = None
    status: str | None = None
    source_kind: str | None = None
    confirmed: object = None
    explicit: object = None


@dataclass
class Mention:
    factual_action_date: object = None
    event_date_from: object = None
    event_date_to: object = None


def test_detect_norm_kind_procedural() -> None:
    assert detect_norm_kind("ст. 131 ГПК РФ") == "procedural"
    assert detect_norm_kind("АПК ст. 125") == "procedural"
    assert detect_norm_kind("ст. 1 КАС РФ") == "procedural"
    assert detect_norm_kind("УПК РФ ст. 1") == "procedural"


def test_detect_norm_kind_material() -> None:
    assert detect_norm_kind("ст. 309 ГК РФ") == "material"
    assert detect_norm_kind("НК РФ ст. 1") == "material"
    assert detect_norm_kind("п. 1 ст. 15 ЖК РФ") == "material"
    assert detect_norm_kind("ст. 1 СК РФ") == "material"
    assert detect_norm_kind("ст. 1 ТК РФ") == "material"
    assert detect_norm_kind("ст. 1 ЗК РФ") == "material"
    assert detect_norm_kind("ст. 1 КоАП РФ") == "material"
    assert detect_norm_kind("ст. 1 БК РФ") == "material"


def test_detect_norm_kind_unknown() -> None:
    assert detect_norm_kind("") == "unknown"
    assert detect_norm_kind("какой-то закон") == "unknown"
    assert detect_norm_kind(None) == "unknown"  # type: ignore[arg-type]


def test_detect_norm_kind_mixed_procedural_and_material_is_ambiguous() -> None:
    # Дефект 1: смешанная ссылка не должна разрешаться по "последнему коду".
    assert detect_norm_kind("ст. 309 ГК РФ и ст. 131 ГПК РФ") == "unknown"
    assert detect_norm_kind("ст. 131 ГПК РФ и ст. 309 ГК РФ") == "unknown"


def test_detect_norm_kind_multiple_material_codes_stays_material() -> None:
    # Несколько кодов одного домена не делают ссылку неоднозначной.
    assert detect_norm_kind("ст. 309 ГК РФ и ст. 1 НК РФ") == "material"


def test_procedural_uses_only_procedural_date() -> None:
    decision = resolve_as_of_for_norm(
        norm_ref="ст. 131 ГПК РФ",
        facts=[Fact(fact_type="violation", event_date=date(2020, 1, 1))],
        mentions=[Mention(factual_action_date=date(2020, 2, 2))],
        procedural_dates={"filing_date": date(2021, 3, 3), "decision_date": date(2022, 4, 4)},
    )

    assert decision.kind == "procedural"
    assert decision.status == "ambiguous"
    assert decision.reason == "procedural_date_conflict"
    assert decision.as_of is None
    # Материальные кандидаты не должны использоваться для процессуальной нормы.
    assert "case_fact" not in " ".join(decision.candidates)
    assert "event_mention" not in " ".join(decision.candidates)


def test_procedural_single_date_resolved() -> None:
    decision = resolve_as_of_for_norm(
        norm_ref="АПК РФ ст. 125",
        facts=[],
        mentions=[],
        procedural_dates={"filing_date": date(2021, 5, 6)},
    )

    assert decision == AsOfDecision(
        as_of=date(2021, 5, 6),
        kind="procedural",
        source="procedural_dates.filing_date",
        status="resolved",
        reason="procedural_date_resolved",
        candidates=("procedural_dates.filing_date=2021-05-06",),
    )


def test_procedural_missing_date() -> None:
    decision = resolve_as_of_for_norm(
        norm_ref="ГПК РФ ст. 1",
        facts=[],
        mentions=[],
        procedural_dates={},
    )

    assert decision.status == "date_unresolved"
    assert decision.reason == "procedural_date_missing"
    assert decision.as_of is None


def test_material_uses_fact_date_not_procedural() -> None:
    decision = resolve_as_of_for_norm(
        norm_ref="ст. 395 ГК РФ",
        facts=[Fact(fact_type="payment", event_date=date(2019, 7, 8), status="confirmed")],
        mentions=[],
        procedural_dates={"decision_date": date(2024, 1, 1), "filing_date": date(2023, 1, 1)},
    )

    assert decision.kind == "material"
    assert decision.status == "resolved"
    assert decision.as_of == date(2019, 7, 8)
    assert decision.source == "case_fact.event_date"
    assert "decision_date" not in decision.source


def test_material_explicit_confirmed_has_priority() -> None:
    decision = resolve_as_of_for_norm(
        norm_ref="ГК РФ ст. 15",
        facts=[
            Fact(fact_type="payment", event_date=date(2020, 1, 1), status="confirmed"),
            Fact(
                fact_type="other",
                event_date=date(2018, 2, 2),
                source_kind="explicit",
                confirmed=True,
                status="confirmed",
            ),
        ],
        mentions=[],
        procedural_dates={},
    )

    assert decision.status == "resolved"
    assert decision.as_of == date(2018, 2, 2)
    assert decision.source == "explicit_confirmed_case_fact"


def test_material_conflicting_fact_dates_ambiguous() -> None:
    decision = resolve_as_of_for_norm(
        norm_ref="ГК РФ ст. 309",
        facts=[
            Fact(fact_type="obligation", event_date=date(2020, 1, 1), status="confirmed"),
            Fact(fact_type="violation", event_date=date(2021, 1, 1), status="confirmed"),
        ],
        mentions=[],
        procedural_dates={},
    )

    assert decision.status == "ambiguous"
    assert decision.reason == "material_date_conflict"
    assert decision.as_of is None


def test_material_no_date_is_date_unresolved() -> None:
    decision = resolve_as_of_for_norm(
        norm_ref="НК РФ ст. 1",
        facts=[Fact(fact_type="payment", event_date=None)],
        mentions=[Mention()],
        procedural_dates={"decision_date": date(2024, 1, 1)},
    )

    assert decision.status == "date_unresolved"
    assert decision.reason == "material_date_missing"
    assert decision.as_of is None


def test_material_invalid_date_is_date_unresolved() -> None:
    decision = resolve_as_of_for_norm(
        norm_ref="ГК РФ ст. 10",
        facts=[Fact(fact_type="violation", event_date="not-a-date", status="confirmed")],
        mentions=[],
        procedural_dates={},
    )

    assert decision.status == "date_unresolved"
    assert decision.reason == "invalid_material_date"
    assert decision.as_of is None
    assert decision.candidates == ("case_fact[0].event_date=invalid",)


def test_material_mention_only_is_ambiguous_low_confidence() -> None:
    decision = resolve_as_of_for_norm(
        norm_ref="ГК РФ ст. 12",
        facts=[],
        mentions=[Mention(factual_action_date=date(2020, 9, 9))],
        procedural_dates={},
    )

    assert decision.status == "ambiguous"
    assert decision.reason == "material_date_only_from_mention"
    assert decision.source == "event_mention"
    assert decision.as_of is None


def test_material_conflicting_mentions_ambiguous() -> None:
    decision = resolve_as_of_for_norm(
        norm_ref="ГК РФ ст. 12",
        facts=[],
        mentions=[
            Mention(factual_action_date=date(2020, 1, 1)),
            Mention(factual_action_date=date(2021, 1, 1)),
        ],
        procedural_dates={},
    )

    assert decision.status == "ambiguous"
    assert decision.reason == "material_date_conflict"
    assert decision.as_of is None


def test_material_mention_interval_is_ambiguous() -> None:
    decision = resolve_as_of_for_norm(
        norm_ref="ГК РФ ст. 12",
        facts=[],
        mentions=[Mention(event_date_from=date(2020, 1, 1), event_date_to=date(2020, 2, 1))],
        procedural_dates={},
    )

    assert decision.status == "ambiguous"
    assert decision.as_of is None


def test_unknown_norm_does_not_guess() -> None:
    decision = resolve_as_of_for_norm(
        norm_ref="ст. 1 Неизвестного кодекса",
        facts=[Fact(fact_type="violation", event_date=date(2020, 1, 1), status="confirmed")],
        mentions=[],
        procedural_dates={"filing_date": date(2021, 1, 1)},
    )

    assert decision.kind == "unknown"
    assert decision.status == "date_unresolved"
    assert decision.reason == "norm_kind_unknown"
    assert decision.as_of is None
    assert decision.candidates == ()


def test_material_does_not_fallback_to_decision_date() -> None:
    decision = resolve_as_of_for_norm(
        norm_ref="ГК РФ ст. 395",
        facts=[],
        mentions=[],
        procedural_dates={"decision_date": date(2024, 5, 5)},
    )

    assert decision.status == "date_unresolved"
    assert decision.reason == "material_date_missing"
    assert decision.as_of is None


def test_invalid_inputs_do_not_raise() -> None:
    decision = resolve_as_of_for_norm(
        norm_ref="ГК РФ ст. 1",
        facts=[object()],
        mentions=[object()],
        procedural_dates={"filing_date": "bad-date"},
    )

    assert isinstance(decision, AsOfDecision)
    assert decision.status in {"date_unresolved", "ambiguous", "resolved", "not_applicable"}


# --- Регрессии аудита norm_as_of ---


def test_mixed_reference_returns_ambiguous_kind_reason() -> None:
    # Дефект 1: смешанная ссылка даёт unknown + явную причину неоднозначности.
    decision = resolve_as_of_for_norm(
        norm_ref="ст. 309 ГК РФ и ст. 131 ГПК РФ",
        facts=[Fact(fact_type="violation", event_date=date(2020, 1, 1), status="confirmed")],
        mentions=[],
        procedural_dates={"filing_date": date(2021, 1, 1)},
    )

    assert decision.kind == "unknown"
    assert decision.status == "date_unresolved"
    assert decision.reason == "norm_kind_ambiguous"
    assert decision.as_of is None


def test_explicit_rejected_fact_does_not_become_as_of() -> None:
    # Дефект 2: отклонённый explicit/confirmed факт не должен резолвиться.
    decision = resolve_as_of_for_norm(
        norm_ref="ГК РФ ст. 395",
        facts=[
            Fact(
                fact_type="payment",
                event_date=date(2020, 1, 1),
                source_kind="explicit",
                confirmed=True,
                status="rejected",
            )
        ],
        mentions=[],
        procedural_dates={},
    )

    assert decision.as_of is None
    assert decision.status == "ambiguous"
    assert decision.reason == "material_date_rejected"


def test_explicit_conflict_fact_does_not_become_as_of() -> None:
    # Дефект 2: конфликтный explicit-факт тоже fail-closed.
    decision = resolve_as_of_for_norm(
        norm_ref="ГК РФ ст. 395",
        facts=[
            Fact(
                fact_type="other",
                event_date=date(2020, 1, 1),
                explicit=True,
                status="conflict",
            )
        ],
        mentions=[],
        procedural_dates={},
    )

    assert decision.as_of is None
    assert decision.status == "ambiguous"
    assert decision.reason == "material_date_rejected"


def test_invalid_procedural_date_next_to_valid_is_ambiguous() -> None:
    # Дефект 3: невалидная дата рядом с валидной — сигнал качества данных.
    decision = resolve_as_of_for_norm(
        norm_ref="ГПК РФ ст. 131",
        facts=[],
        mentions=[],
        procedural_dates={"filing_date": "bad-date", "decision_date": date(2021, 1, 1)},
    )

    assert decision.as_of is None
    assert decision.status == "ambiguous"
    assert decision.reason == "invalid_procedural_date"
    assert "procedural_dates.filing_date=invalid" in decision.candidates


def test_invalid_material_candidate_next_to_valid_is_ambiguous() -> None:
    # Дефект 3 (материальный аналог): невалидный кандидат не должен молча игнорироваться.
    decision = resolve_as_of_for_norm(
        norm_ref="ГК РФ ст. 395",
        facts=[
            Fact(fact_type="payment", event_date="bad-date", status="confirmed"),
            Fact(fact_type="payment", event_date=date(2021, 1, 1), status="confirmed"),
        ],
        mentions=[],
        procedural_dates={},
    )

    assert decision.as_of is None
    assert decision.status == "ambiguous"
    assert decision.reason == "invalid_material_date_candidate"


def test_mention_only_event_date_to_is_interval_ambiguous() -> None:
    # Дефект 4: конец интервала без начала — не "дата отсутствует".
    decision = resolve_as_of_for_norm(
        norm_ref="ГК РФ ст. 12",
        facts=[],
        mentions=[Mention(event_date_to=date(2020, 2, 1))],
        procedural_dates={},
    )

    assert decision.as_of is None
    assert decision.status == "ambiguous"
    assert decision.reason == "material_date_interval_unresolved"
    assert decision.source == "event_mention"


def test_none_procedural_dates_returns_invalid_input_reason() -> None:
    # Дефект 5: None-контейнер — предметный fail-closed, не resolver_error.
    decision = resolve_as_of_for_norm(
        norm_ref="ГПК РФ ст. 131",
        facts=[],
        mentions=[],
        procedural_dates=None,  # type: ignore[arg-type]
    )

    assert decision.as_of is None
    assert decision.status == "date_unresolved"
    assert decision.reason == "procedural_dates_invalid"
    assert decision.kind == "procedural"


def test_none_facts_returns_invalid_input_reason() -> None:
    # Дефект 5: битый контейнер facts.
    decision = resolve_as_of_for_norm(
        norm_ref="ГК РФ ст. 395",
        facts=None,  # type: ignore[arg-type]
        mentions=[],
        procedural_dates={},
    )

    assert decision.as_of is None
    assert decision.status == "date_unresolved"
    assert decision.reason == "facts_invalid"


def test_none_mentions_returns_invalid_input_reason() -> None:
    # Дефект 5: битый контейнер mentions.
    decision = resolve_as_of_for_norm(
        norm_ref="ГК РФ ст. 395",
        facts=[],
        mentions=None,  # type: ignore[arg-type]
        procedural_dates={},
    )

    assert decision.as_of is None
    assert decision.status == "date_unresolved"
    assert decision.reason == "mentions_invalid"


def test_string_container_is_not_treated_as_sequence() -> None:
    # Дефект 5: строка — это не валидная последовательность фактов.
    decision = resolve_as_of_for_norm(
        norm_ref="ГК РФ ст. 395",
        facts="not-a-list",  # type: ignore[arg-type]
        mentions=[],
        procedural_dates={},
    )

    assert decision.reason == "facts_invalid"
    assert decision.status == "date_unresolved"


# --- Маппинг V15 (этап 2) ---


def test_v15_mapping_resolved_material() -> None:
    decision = AsOfDecision(
        as_of=date(2020, 1, 1),
        kind="material",
        source="case_fact.event_date",
        status="resolved",
        reason="material_date_resolved",
    )
    assert to_v15_status(decision) == ("material_event", "resolved", "event_date_resolved")


def test_v15_mapping_resolved_procedural() -> None:
    decision = AsOfDecision(
        as_of=date(2021, 1, 1),
        kind="procedural",
        source="procedural_dates.filing_date",
        status="resolved",
        reason="procedural_date_resolved",
    )
    assert to_v15_status(decision) == ("procedural_action", "resolved", "event_date_resolved")


def test_v15_mapping_conflict() -> None:
    decision = AsOfDecision(
        as_of=None,
        kind="material",
        source="case_fact.event_date",
        status="ambiguous",
        reason="material_date_conflict",
    )
    assert to_v15_status(decision) == ("material_event", "conflict", "event_date_conflict")


def test_v15_mapping_mixed_codes_ambiguous() -> None:
    decision = AsOfDecision(
        as_of=None,
        kind="unknown",
        source="none",
        status="date_unresolved",
        reason="norm_kind_ambiguous",
    )
    assert to_v15_status(decision) == ("unknown", "ambiguous", "norm_type_or_event_date_ambiguous")


def test_v15_mapping_missing() -> None:
    decision = AsOfDecision(
        as_of=None,
        kind="material",
        source="none",
        status="date_unresolved",
        reason="material_date_missing",
    )
    assert to_v15_status(decision) == ("material_event", "missing", "event_date_missing")


def test_v15_mapping_invalid_input() -> None:
    decision = AsOfDecision(
        as_of=None,
        kind="procedural",
        source="none",
        status="date_unresolved",
        reason="procedural_dates_invalid",
    )
    assert to_v15_status(decision) == ("procedural_action", "invalid", "event_date_input_invalid")


def test_v15_mapping_invalid_date_candidate() -> None:
    decision = AsOfDecision(
        as_of=None,
        kind="procedural",
        source="procedural_dates",
        status="ambiguous",
        reason="invalid_procedural_date",
    )
    assert to_v15_status(decision) == ("procedural_action", "ambiguous", "event_date_invalid_candidate")


def test_v15_mapping_rejected_fact() -> None:
    decision = AsOfDecision(
        as_of=None,
        kind="material",
        source="case_fact.event_date",
        status="ambiguous",
        reason="material_date_rejected",
    )
    assert to_v15_status(decision) == ("material_event", "ambiguous", "event_date_rejected")


def test_v15_mapping_interval_unresolved() -> None:
    decision = AsOfDecision(
        as_of=None,
        kind="material",
        source="event_mention",
        status="ambiguous",
        reason="material_date_interval_unresolved",
    )
    assert to_v15_status(decision) == ("material_event", "ambiguous", "event_date_interval_unresolved")


def test_v15_mapping_mention_only_low_confidence() -> None:
    decision = AsOfDecision(
        as_of=None,
        kind="material",
        source="event_mention",
        status="ambiguous",
        reason="material_date_only_from_mention",
    )
    assert to_v15_status(decision) == (
        "material_event",
        "ambiguous",
        "event_date_ambiguous_low_confidence",
    )


def test_no_case_specific_hardcode_in_module() -> None:
    module_path = Path(__file__).resolve().parents[1] / "app" / "services" / "norm_as_of.py"
    text = module_path.read_text(encoding="utf-8")
    # Не должно быть конкретных дат/UUID/номеров дел как хардкод бизнес-логики.
    forbidden = [
        "2020-",
        "2021-",
        "2022-",
        "2023-",
        "2024-",
        "2025-",
        "2026-",
        "А40-",
        "№2-",
    ]
    for token in forbidden:
        assert token not in text, token
