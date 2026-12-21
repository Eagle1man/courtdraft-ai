"""Тесты разделения системных промптов по типам юридических задач (ТЗ раздел 4)."""

from __future__ import annotations

import pytest

from app.drafting.task_prompts import (
    NEEDS_REVIEW_MARKER,
    TaskType,
    build_task_prompt,
    draft_decision_system,
    draft_operative_system,
    draft_section_system,
    fact_extraction_system,
    legal_qa_system,
    system_prompt_for,
)


class TestTaskType:
    def test_enum_values_match_tz(self) -> None:
        """Значения enum совпадают с ТЗ (раздел 4.1)."""
        assert TaskType.LEGAL_QA.value == "LEGAL_QA"
        assert TaskType.FACT_EXTRACTION.value == "FACT_EXTRACTION"
        assert TaskType.DRAFT_DECISION.value == "DRAFT_DECISION"
        assert TaskType.DRAFT_SECTION.value == "DRAFT_SECTION"
        assert TaskType.DRAFT_OPERATIVE.value == "DRAFT_OPERATIVE"
        assert len(TaskType) == 5


class TestSystemPromptDispatcher:
    @pytest.mark.parametrize(
        ("task", "expected_fn"),
        [
            (TaskType.LEGAL_QA, legal_qa_system),
            (TaskType.FACT_EXTRACTION, fact_extraction_system),
            (TaskType.DRAFT_DECISION, draft_decision_system),
            (TaskType.DRAFT_SECTION, draft_section_system),
            (TaskType.DRAFT_OPERATIVE, draft_operative_system),
        ],
    )
    def test_dispatcher_returns_correct_prompt(self, task: TaskType, expected_fn: object) -> None:
        """Диспетчер возвращает промпт именно для запрошенного типа."""
        assert system_prompt_for(task) == expected_fn()  # type: ignore[operator]

    def test_unknown_task_raises_value_error(self) -> None:
        """Неизвестный тип задачи — ошибка маршрутизации, не тихий fallback."""
        with pytest.raises(ValueError, match="Неизвестный тип задачи"):
            system_prompt_for("NOT_A_TASK")  # type: ignore[arg-type]


class TestDraftPromptRules:
    """Draft-промпты обязаны содержать все 9 обязательных смыслов §4.3."""

    @pytest.mark.parametrize(
        "task",
        [TaskType.DRAFT_DECISION, TaskType.DRAFT_SECTION, TaskType.DRAFT_OPERATIVE],
    )
    def test_contains_all_nine_mandatory_rules(self, task: TaskType) -> None:
        prompt = system_prompt_for(task)
        lower = prompt.lower()

        # 1. Юридический текст, а не ответ на вопрос.
        assert "юридический текст" in lower
        assert "не ответ на вопрос" in lower or "не отвечать на вопрос" in lower

        # 2. Использовать только предоставленные материалы.
        assert "предоставленные материалы" in lower
        assert "только" in lower

        # 3. Нельзя создавать неподтверждённые факты.
        assert "неподтверждённые факты" in lower
        assert "нельзя создавать" in lower or "нельзя" in lower

        # 4. Позиция стороны != установленное обстоятельство.
        assert "позиция стороны" in lower
        assert "установленным обстоятельством" in lower
        assert "не является" in lower

        # 5. Противоречия сохранять и передавать на проверку.
        assert "противоречия" in lower
        assert "сохраняться" in lower or "сохранять" in lower
        assert "передаваться на проверку" in lower or "передавать на проверку" in lower

        # 6. Недостающие сведения фиксировать отдельно, маркер ТРЕБУЕТ ПРОВЕРКИ.
        assert "недостающие сведения" in lower
        assert "фиксировать отдельно" in lower
        assert NEEDS_REVIEW_MARKER in prompt

        # 7. Только часть раздела — подготовить доступную часть, не отказываться целиком.
        assert "часть раздела" in lower
        assert "доступную часть" in lower
        assert "не отказываться целиком" in lower

        # 8. Не выдумывать нормы права и судебную практику.
        assert "не выдумывать нормы права" in lower
        assert "судебную практику" in lower

        # 9. Не подменять судебную оценку доказательств неподтверждённым выводом.
        assert "судебную оценку доказательств" in lower
        assert "неподтверждённым выводом" in lower

    @pytest.mark.parametrize(
        "task",
        [TaskType.DRAFT_DECISION, TaskType.DRAFT_SECTION, TaskType.DRAFT_OPERATIVE],
    )
    def test_draft_prompt_marks_as_project_not_final_act(self, task: TaskType) -> None:
        prompt = system_prompt_for(task)
        assert "ПРОЕКТ" in prompt
        assert "решение принимает человек" in prompt.lower()

    def test_draft_decision_has_explicit_project_phrase(self) -> None:
        """DRAFT_DECISION явно говорит, что это ПРОЕКТ, а решение принимает человек."""
        prompt = draft_decision_system()
        assert "Ты готовишь ПРОЕКТ судебного решения; решение принимает человек" in prompt


class TestLegalQaSeparation:
    def test_legal_qa_allows_not_found_as_correct_qa_result(self) -> None:
        """QA допускает «Не найдено подтверждения» как корректный результат QA."""
        prompt = legal_qa_system()
        assert "Не найдено подтверждения" in prompt
        assert "корректный результат QA" in prompt
        assert "НЕ результат генерации" in prompt

    def test_legal_qa_does_not_contain_draft_generation_mandate(self) -> None:
        """QA-промпт не требует готовить проект раздела вместо ответа."""
        prompt = legal_qa_system().lower()
        assert "не отказываться целиком" not in prompt
        assert "подготовь доступную часть" not in prompt

    def test_draft_section_does_not_treat_refusal_as_answer(self) -> None:
        """Draft-section не содержит инструкцию отказываться; он требует доступную часть."""
        prompt = draft_section_system().lower()
        assert "не отказываться целиком" in prompt
        # Не должно быть инструкции отвечать "не найдено подтверждения" как финального результата.
        assert "не найдено подтверждения" not in prompt


class TestBuildTaskPrompt:
    def test_includes_materials_in_full_without_truncation(self) -> None:
        """Материалы включаются целиком, хвост длинного текста не теряется."""
        tail = "ХВОСТ_МАТЕРИАЛОВ_КОНЕЦ_МАРКЕР"
        materials = "A" * 20000 + tail
        prompt = build_task_prompt(TaskType.DRAFT_SECTION, materials=materials, section_title="Фабула")
        assert materials in prompt
        assert tail in prompt
        assert prompt.endswith(tail)
        assert len(prompt) >= len(materials)

    def test_includes_section_title(self) -> None:
        prompt = build_task_prompt(
            TaskType.DRAFT_SECTION,
            materials="Материал 1",
            section_title="Мотивировочная часть",
        )
        assert "Мотивировочная часть" in prompt
        assert "Материал 1" in prompt

    def test_includes_extra_and_context_for_non_section(self) -> None:
        prompt = build_task_prompt(
            TaskType.DRAFT_DECISION,
            materials="Текст дела",
            section_title="Контекст суда",
            extra="Учитывать сроки исковой давности",
        )
        assert "Текст дела" in prompt
        assert "Контекст суда" in prompt
        assert "Учитывать сроки исковой давности" in prompt

    def test_unknown_task_raises_value_error(self) -> None:
        with pytest.raises(ValueError, match="Неизвестный тип задачи"):
            build_task_prompt("BAD", materials="x")  # type: ignore[arg-type]


class TestDeterminism:
    def test_system_prompts_are_deterministic(self) -> None:
        for task in TaskType:
            assert system_prompt_for(task) == system_prompt_for(task)

    def test_builder_is_deterministic(self) -> None:
        kwargs = {
            "materials": "Материалы дела: договор, акт.",
            "section_title": "Резолютивная часть",
            "extra": "Без лишних слов.",
        }
        first = build_task_prompt(TaskType.DRAFT_SECTION, **kwargs)
        second = build_task_prompt(TaskType.DRAFT_SECTION, **kwargs)
        assert first == second
