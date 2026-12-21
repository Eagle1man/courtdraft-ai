"""Тесты статуса завершения генерации (ТЗ п.6.5)."""

from __future__ import annotations

import pytest

from app.llm.generation_status import (
    GenerationResult,
    GenerationStatus,
    build_generation_result,
    classify_generation,
    describe_status,
    is_complete,
)


class TestClassifyGeneration:
    def test_plain_text_is_generated(self) -> None:
        assert classify_generation("Готовый текст проекта.") == GenerationStatus.GENERATED

    def test_finish_reason_length_is_truncated(self) -> None:
        status = classify_generation("Обрезанный текст", finish_reason="length")
        assert status == GenerationStatus.OUTPUT_TRUNCATED

    @pytest.mark.parametrize("reason", ["length", "max_tokens", "max_output_tokens", "LENGTH"])
    def test_truncation_reasons(self, reason: str) -> None:
        assert (
            classify_generation("Текст есть", finish_reason=reason)
            == GenerationStatus.OUTPUT_TRUNCATED
        )

    def test_empty_text_is_empty_output(self) -> None:
        assert classify_generation("") == GenerationStatus.EMPTY_OUTPUT

    def test_whitespace_only_is_empty_output(self) -> None:
        assert classify_generation("  \n\t  ") == GenerationStatus.EMPTY_OUTPUT

    def test_error_is_generation_error(self) -> None:
        assert classify_generation("что-то", error="timeout") == GenerationStatus.GENERATION_ERROR

    def test_error_has_priority_over_empty(self) -> None:
        status = classify_generation("", finish_reason=None, error="boom")
        assert status == GenerationStatus.GENERATION_ERROR

    def test_error_has_priority_over_truncation(self) -> None:
        status = classify_generation("часть", finish_reason="length", error="network")
        assert status == GenerationStatus.GENERATION_ERROR

    def test_stop_reason_with_text_is_generated(self) -> None:
        assert classify_generation("Ок", finish_reason="stop") == GenerationStatus.GENERATED

    def test_unknown_reason_with_text_is_generated(self) -> None:
        assert classify_generation("Ок", finish_reason="eos") == GenerationStatus.GENERATED


class TestHelpers:
    def test_is_complete_only_for_generated(self) -> None:
        assert is_complete(GenerationStatus.GENERATED) is True
        for status in GenerationStatus:
            if status is not GenerationStatus.GENERATED:
                assert is_complete(status) is False

    def test_requires_review_for_all_non_generated(self) -> None:
        result_ok = GenerationResult(text="ok", status=GenerationStatus.GENERATED)
        assert result_ok.requires_review is False

        for status in GenerationStatus:
            if status is not GenerationStatus.GENERATED:
                result = GenerationResult(text="x", status=status)
                assert result.requires_review is True

    def test_usable_only_for_generated(self) -> None:
        assert GenerationResult(text="ok", status=GenerationStatus.GENERATED).usable is True
        assert (
            GenerationResult(text="x", status=GenerationStatus.OUTPUT_TRUNCATED).usable is False
        )

    def test_describe_status_non_empty_for_all(self) -> None:
        for status in GenerationStatus:
            description = describe_status(status)
            assert isinstance(description, str)
            assert description.strip()
            # Описание должно быть русскоязычным/читаемым, не просто имя enum.
            assert description != status.value


class TestBuildGenerationResult:
    def test_build_preserves_fields(self) -> None:
        result = build_generation_result("текст", finish_reason="length", error=None)
        assert result.text == "текст"
        assert result.finish_reason == "length"
        assert result.error is None
        assert result.status == GenerationStatus.OUTPUT_TRUNCATED

    def test_build_generated(self) -> None:
        result = build_generation_result("Полный ответ", finish_reason="stop")
        assert result.status == GenerationStatus.GENERATED
        assert result.usable is True
        assert result.requires_review is False

    def test_build_error(self) -> None:
        result = build_generation_result("", finish_reason=None, error="ошибка")
        assert result.status == GenerationStatus.GENERATION_ERROR
        assert result.usable is False
        assert result.requires_review is True
        assert result.error == "ошибка"

    def test_build_empty(self) -> None:
        result = build_generation_result("   ", finish_reason="stop")
        assert result.status == GenerationStatus.EMPTY_OUTPUT
        assert result.usable is False
