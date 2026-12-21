"""Тесты дедупликации примеров CDTP."""

from __future__ import annotations

from datetime import UTC, datetime

from app.distillation.factory.dedup import (
    example_fingerprint,
    find_duplicates,
    jaccard,
)
from app.distillation.schema import SourceMode, TaskType, TrainingExample


def _example(
    example_id: str,
    *,
    text: str = "Исходный текст",
    output_text: str = "Результат",
    task_type: TaskType = TaskType.FACT_EXTRACTION,
) -> TrainingExample:
    return TrainingExample(
        example_id=example_id,
        task_id="task-1",
        task_type=task_type,
        source_mode=SourceMode.SYNTHETIC,
        input={"text": text},
        output={"text": output_text},
        teacher_provider="mock",
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
    )


def test_identical_examples_form_exact_group() -> None:
    first = _example("ex-1", text="Один и тот же текст", output_text="Один ответ")
    second = _example("ex-2", text="Один и тот же текст", output_text="Один ответ")

    groups = find_duplicates([first, second])

    assert len(groups) == 1
    group = groups[0]
    assert group.kind == "EXACT"
    assert group.similarity == 1.0
    assert group.example_ids == ["ex-1", "ex-2"]
    assert group.fingerprint == example_fingerprint(first)


def test_different_examples_return_empty_list() -> None:
    first = _example("ex-1", text="Первый текст", output_text="Ответ один")
    second = _example("ex-2", text="Совершенно иной документ", output_text="Другой ответ")

    assert find_duplicates([first, second]) == []


def test_near_duplicate_one_word_out_of_many_is_detected() -> None:
    base_words = [f"слово{i}" for i in range(20)]
    changed_words = base_words.copy()
    changed_words[10] = "замена"
    stable_tail = " ".join(f"фон{i}" for i in range(200))
    first = _example("ex-1", text=" ".join(base_words), output_text=stable_tail)
    second = _example("ex-2", text=" ".join(changed_words), output_text=stable_tail)

    groups = find_duplicates([first, second], threshold=0.9)

    assert len(groups) == 1
    group = groups[0]
    assert group.kind == "NEAR"
    assert group.similarity >= 0.9
    assert group.example_ids == ["ex-1", "ex-2"]


def test_near_duplicate_below_threshold_is_not_reported() -> None:
    base_words = [f"слово{i}" for i in range(20)]
    changed_words = base_words.copy()
    changed_words[10] = "замена"
    stable_tail = " ".join(f"фон{i}" for i in range(200))
    first = _example("ex-1", text=" ".join(base_words), output_text=stable_tail)
    second = _example("ex-2", text=" ".join(changed_words), output_text=stable_tail)

    # Порог выше фактического сходства — пара не должна попасть в результат.
    assert find_duplicates([first, second], threshold=0.99) == []


def test_fingerprint_is_stable_between_calls() -> None:
    example = _example("ex-1", text="Стабильный текст", output_text="Стабильный ответ")

    assert example_fingerprint(example) == example_fingerprint(example)


def test_fingerprint_changes_when_output_changes() -> None:
    first = _example("ex-1", text="Тот же ввод", output_text="Ответ А")
    second = _example("ex-2", text="Тот же ввод", output_text="Ответ Б")

    assert example_fingerprint(first) != example_fingerprint(second)


def test_empty_input_returns_empty_list() -> None:
    assert find_duplicates([]) == []


def test_groups_and_ids_are_deterministic() -> None:
    a1 = _example("b-id", text="одинаково", output_text="да")
    a2 = _example("a-id", text="одинаково", output_text="да")
    b1 = _example("d-id", text="другой одинаковый", output_text="нет")
    b2 = _example("c-id", text="другой одинаковый", output_text="нет")

    groups_first = find_duplicates([b2, a1, b1, a2])
    groups_second = find_duplicates([a2, b1, a1, b2])

    assert groups_first == groups_second
    assert [g.kind for g in groups_first] == ["EXACT", "EXACT"]
    assert [g.example_ids for g in groups_first] == [
        sorted(g.example_ids) for g in groups_first
    ]
    assert [(g.kind, g.fingerprint) for g in groups_first] == sorted(
        (g.kind, g.fingerprint) for g in groups_first
    )
    assert sorted(g.example_ids for g in groups_first) == [["a-id", "b-id"], ["c-id", "d-id"]]


def test_jaccard_of_two_empty_sets_is_zero() -> None:
    assert jaccard(frozenset(), frozenset()) == 0.0
