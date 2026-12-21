"""Тесты для abstention control (Phase 6)."""

from __future__ import annotations

from copy import deepcopy

from app.drafting.abstention import (
    AbstentionDecision,
    AbstentionScenario,
    apply_to_answer,
    classify_case,
    refusal_is_justified,
)


class TestClassifyCaseScenarios:
    def test_sufficient(self) -> None:
        decision = classify_case(
            has_required_inputs=True,
            evidence_count=3,
            unsupported_claims=0,
            supported_claims=5,
            contradictions=0,
            missing_fields=[],
        )

        assert decision.scenario is AbstentionScenario.SUFFICIENT
        assert decision.should_generate is True
        assert decision.should_refuse is False
        assert decision.partial is False
        assert decision.needs_review == []
        assert decision.gaps == []
        assert "достаточно" in decision.reason.lower()

    def test_partial_missing_fields(self) -> None:
        decision = classify_case(
            has_required_inputs=True,
            evidence_count=2,
            unsupported_claims=0,
            supported_claims=2,
            contradictions=0,
            missing_fields=["дата решения", "резолютивная часть"],
        )

        assert decision.scenario is AbstentionScenario.MISSING_REQUIRED_DATA
        assert decision.should_generate is True
        assert decision.should_refuse is False
        assert decision.partial is True
        assert any("дата решения" in gap for gap in decision.gaps)
        assert any("резолютивная часть" in gap for gap in decision.gaps)
        assert decision.needs_review

    def test_unsupported_claims_only(self) -> None:
        decision = classify_case(
            has_required_inputs=True,
            evidence_count=2,
            unsupported_claims=3,
            supported_claims=0,
            contradictions=0,
            missing_fields=[],
        )

        assert decision.scenario is AbstentionScenario.UNSUPPORTED_CLAIMS
        assert decision.should_generate is True
        assert decision.should_refuse is False
        assert decision.partial is True
        assert any("неподтверж" in item.lower() for item in decision.needs_review)
        assert any("не подтверждена" in gap.lower() for gap in decision.gaps)

    def test_unsupported_and_supported_claims_is_partial_not_refusal(self) -> None:
        decision = classify_case(
            has_required_inputs=True,
            evidence_count=4,
            unsupported_claims=1,
            supported_claims=2,
            contradictions=0,
            missing_fields=[],
        )

        assert decision.scenario is AbstentionScenario.PARTIAL
        assert decision.should_generate is True
        assert decision.should_refuse is False
        assert decision.partial is True
        assert any("1" in item for item in decision.needs_review)

    def test_contradictory_sources_generate_with_review(self) -> None:
        decision = classify_case(
            has_required_inputs=True,
            evidence_count=3,
            unsupported_claims=0,
            supported_claims=2,
            contradictions=2,
            missing_fields=[],
        )

        assert decision.scenario is AbstentionScenario.CONTRADICTORY_SOURCES
        assert decision.should_generate is True
        assert decision.should_refuse is False
        assert any("противореч" in item.lower() for item in decision.needs_review)
        assert decision.reason

    def test_cannot_answer_without_required_inputs(self) -> None:
        decision = classify_case(
            has_required_inputs=False,
            evidence_count=3,
            unsupported_claims=0,
            supported_claims=0,
            contradictions=0,
            missing_fields=["основание иска"],
        )

        assert decision.scenario is AbstentionScenario.CANNOT_ANSWER
        assert decision.should_generate is False
        assert decision.should_refuse is True
        assert decision.partial is False
        assert decision.gaps
        assert decision.needs_review

    def test_cannot_answer_without_materials(self) -> None:
        decision = classify_case(
            has_required_inputs=True,
            evidence_count=0,
            unsupported_claims=0,
            supported_claims=0,
            contradictions=0,
            missing_fields=[],
        )

        assert decision.scenario is AbstentionScenario.CANNOT_ANSWER
        assert decision.should_generate is False
        assert decision.should_refuse is True
        assert any("материал" in gap.lower() for gap in decision.gaps)


class TestAbstentionRules:
    def test_full_refusal_only_for_cannot_answer(self) -> None:
        scenarios = [
            classify_case(
                has_required_inputs=True,
                evidence_count=1,
                unsupported_claims=0,
                supported_claims=1,
                contradictions=0,
                missing_fields=[],
            ),
            classify_case(
                has_required_inputs=True,
                evidence_count=1,
                unsupported_claims=0,
                supported_claims=1,
                contradictions=0,
                missing_fields=["дата"],
            ),
            classify_case(
                has_required_inputs=True,
                evidence_count=1,
                unsupported_claims=2,
                supported_claims=0,
                contradictions=0,
                missing_fields=[],
            ),
            classify_case(
                has_required_inputs=True,
                evidence_count=1,
                unsupported_claims=0,
                supported_claims=1,
                contradictions=1,
                missing_fields=[],
            ),
            classify_case(
                has_required_inputs=False,
                evidence_count=0,
                unsupported_claims=0,
                supported_claims=0,
                contradictions=0,
                missing_fields=[],
            ),
        ]

        refusing = [d for d in scenarios if d.should_refuse]
        assert len(refusing) == 1
        assert refusing[0].scenario is AbstentionScenario.CANNOT_ANSWER

    def test_refusal_is_justified_only_for_cannot_answer(self) -> None:
        cannot = classify_case(
            has_required_inputs=False,
            evidence_count=0,
            unsupported_claims=0,
            supported_claims=0,
            contradictions=0,
            missing_fields=[],
        )
        partial = classify_case(
            has_required_inputs=True,
            evidence_count=2,
            unsupported_claims=1,
            supported_claims=1,
            contradictions=0,
            missing_fields=[],
        )

        assert refusal_is_justified(cannot) is True
        assert refusal_is_justified(partial) is False

    def test_contradictions_keep_generation_but_require_review(self) -> None:
        decision = classify_case(
            has_required_inputs=True,
            evidence_count=2,
            unsupported_claims=1,
            supported_claims=1,
            contradictions=1,
            missing_fields=["дата"],
        )

        assert decision.scenario is AbstentionScenario.CONTRADICTORY_SOURCES
        assert decision.should_generate is True
        assert decision.should_refuse is False
        assert decision.partial is True
        assert any("противореч" in item.lower() for item in decision.needs_review)
        assert any("дата" in gap.lower() for gap in decision.gaps)


class TestApplyToAnswer:
    def test_apply_does_not_rewrite_text_or_facts(self) -> None:
        answer = {
            "answer": "Проект решения: иск удовлетворить.",
            "sections": [{"section_id": "operative", "title": "Резолютивная часть", "text": "Иск удовлетворить."}],
            "facts": [{"fact_id": "f1", "text": "Факт из дела"}],
            "citations": [{"document_id": "d1", "quote": "цитата"}],
            "needs_review": [],
            "gaps": [],
        }
        original = deepcopy(answer)
        decision = classify_case(
            has_required_inputs=True,
            evidence_count=2,
            unsupported_claims=1,
            supported_claims=2,
            contradictions=0,
            missing_fields=[],
        )

        result = apply_to_answer(answer, decision)

        assert result["answer"] == original["answer"]
        assert result["sections"] == original["sections"]
        assert result["facts"] == original["facts"]
        assert result["citations"] == original["citations"]
        # исходный dict не мутирован
        assert answer["needs_review"] == []
        assert answer["gaps"] == []

    def test_apply_supplements_existing_markers_without_duplicates(self) -> None:
        answer = {
            "answer": "Текст проекта.",
            "needs_review": ["Уже есть пометка."],
            "gaps": ["Уже есть пробел."],
        }
        decision = AbstentionDecision(
            scenario=AbstentionScenario.PARTIAL,
            should_generate=True,
            should_refuse=False,
            partial=True,
            needs_review=["Уже есть пометка.", "Новая пометка."],
            gaps=["Новый пробел."],
            reason="частичный",
        )

        result = apply_to_answer(answer, decision)

        assert result["needs_review"] == ["Уже есть пометка.", "Новая пометка."]
        assert result["gaps"] == ["Уже есть пробел.", "Новый пробел."]

    def test_apply_refusal_sets_only_markers_and_reason(self) -> None:
        answer = {
            "answer": "Черновик текста, который нельзя переписывать.",
            "sections": [{"section_id": "facts", "title": "Факты", "text": "Факт."}],
            "facts": [{"fact_id": "f1"}],
            "citations": [],
            "needs_review": [],
            "gaps": [],
        }
        original_text = answer["answer"]
        original_sections = deepcopy(answer["sections"])
        original_facts = deepcopy(answer["facts"])
        decision = classify_case(
            has_required_inputs=False,
            evidence_count=0,
            unsupported_claims=0,
            supported_claims=0,
            contradictions=0,
            missing_fields=[],
        )

        result = apply_to_answer(answer, decision)

        assert result["answer"] == original_text
        assert result["sections"] == original_sections
        assert result["facts"] == original_facts
        assert result["should_refuse"] is True
        assert result["partial"] is False
        assert result["abstention_scenario"] == AbstentionScenario.CANNOT_ANSWER.value
        assert result["refusal_reason"] == decision.reason
        assert any("отказ" in item.lower() for item in result["needs_review"])
        assert any("невозможно" in gap.lower() or "обязатель" in gap.lower() for gap in result["gaps"])


class TestDeterminismAndSerialization:
    def test_deterministic_for_same_input(self) -> None:
        def _run() -> AbstentionDecision:
            return classify_case(
                has_required_inputs=True,
                evidence_count=2,
                unsupported_claims=1,
                supported_claims=3,
                contradictions=0,
                missing_fields=["дата"],
            )

        first = _run()
        second = _run()

        assert first == second
        assert first.to_dict() == second.to_dict()

    def test_to_dict_serializable_and_stable(self) -> None:
        decision = classify_case(
            has_required_inputs=True,
            evidence_count=2,
            unsupported_claims=0,
            supported_claims=2,
            contradictions=1,
            missing_fields=[],
        )

        payload = decision.to_dict()

        assert payload["scenario"] == "CONTRADICTORY_SOURCES"
        assert payload["should_generate"] is True
        assert payload["should_refuse"] is False
        assert isinstance(payload["needs_review"], list)
        assert isinstance(payload["gaps"], list)
        # Повторный вызов не мутирует результат.
        assert decision.to_dict() == payload

    def test_no_invented_gap_texts_only_input_fields(self) -> None:
        decision = classify_case(
            has_required_inputs=True,
            evidence_count=2,
            unsupported_claims=0,
            supported_claims=1,
            contradictions=0,
            missing_fields=["ИНН истца", "дата договора"],
        )

        joined = "\n".join([*decision.gaps, *decision.needs_review, decision.reason])
        assert "ИНН истца" in joined
        assert "дата договора" in joined
        # Не должно появляться произвольных "фактов", которых не было во входе.
        assert "паспорт" not in joined.lower()
        assert "свидетель" not in joined.lower()
