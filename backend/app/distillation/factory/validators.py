"""Детерминированные валидаторы обучающих примеров.

Никаких LLM-вызовов: проверка должна давать одинаковый результат при каждом
запуске, иначе «прошло валидацию» зависит от настроения модели, а не от данных.
"""

from __future__ import annotations

import json
import re

from app.distillation.factory.base import Severity, ValidationIssue, ValidationResult
from app.distillation.schema import SourceMode, TaskType, TrainingExample

# Типы задач, у которых выход обязан содержать непустой список items.
_ITEMS_REQUIRED_TYPES: frozenset[TaskType] = frozenset(
    {
        TaskType.FACT_EXTRACTION,
        TaskType.EVENT_MENTION_EXTRACTION,
        TaskType.DATE_EXTRACTION,
        TaskType.AMOUNT_EXTRACTION,
        TaskType.EVENT_LINKING,
        TaskType.SOURCE_DEPENDENCY,
        TaskType.CONTRADICTION_DETECTION,
    }
)

# Допустимые решения по связи событий: только эти статусы означают,
# что линковка приняла осмысленное решение на уровне примера.
_EVENT_LINKING_DECISIONS: frozenset[str] = frozenset(
    {
        "LINK_CONFIRMED",
        "LINK_SEPARATE",
        "LINK_REQUIRES_REVIEW",
        "LINK_UNRESOLVED",
    }
)

# Суммы в юридических документах: группы разрядов с пробелом/неразрывным
# пробелом или обычное число с копейками.
_AMOUNT_RE = re.compile(
    r"\d{1,3}(?:[ \u00a0]\d{3})+(?:[.,]\d{2})?|\d+[.,]\d{2}"
)


def _normalize_amount(raw: str) -> str:
    """Привести сумму к канонической форме для сравнения.

    Убираем пробелы-разделители разрядов и сводим десятичный разделитель к
    точке: исходный текст и вывод модели могут форматировать одну и ту же
    сумму по-разному, но число должно остаться тем же.
    """
    return raw.replace(" ", "").replace("\u00a0", "").replace(",", ".")


def _amount_present(normalized_amount: str, output: dict[str, object]) -> bool:
    """Проверить наличие суммы в output с учётом форматов разделителей."""
    compact = json.dumps(output, ensure_ascii=False).replace(" ", "").replace("\u00a0", "")
    decimal_normalized = re.sub(r"(?<=\d),(?=\d{2}(?!\d))", ".", compact)
    if normalized_amount in decimal_normalized:
        return True
    # Запасной проход: убрать разделители тысяч запятой, потом нормализовать
    # десятичную запятую. Это покрывает формат "1,500.00"/"1,500,00".
    no_group_commas = re.sub(r"(?<=\d),(?=\d{3})", "", compact)
    no_group_commas = re.sub(r"(?<=\d),(?=\d{2}(?!\d))", ".", no_group_commas)
    return normalized_amount in no_group_commas


class SchemaValidator:
    """Проверяет обязательную структуру output по типу задачи."""

    name = "schema"

    def validate(self, example: TrainingExample) -> ValidationResult:
        issues: list[ValidationIssue] = []
        output = example.output
        task_type = example.task_type

        if task_type in _ITEMS_REQUIRED_TYPES:
            issues.extend(self._check_items(output))

        if task_type is TaskType.EVENT_LINKING:
            issues.extend(self._check_event_linking_decision(output))

        if task_type is TaskType.CASE_PASSPORT:
            issues.extend(self._check_case_passport_fields(output))

        return ValidationResult(validator=self.name, issues=issues)

    @staticmethod
    def _check_items(output: dict[str, object]) -> list[ValidationIssue]:
        items = output.get("items")
        if items is None:
            return [
                ValidationIssue(
                    code="schema.items_missing",
                    message="output должен содержать ключ items",
                    severity=Severity.ERROR,
                    field="output.items",
                )
            ]
        if not isinstance(items, list):
            return [
                ValidationIssue(
                    code="schema.items_not_list",
                    message="output.items должен быть списком",
                    severity=Severity.ERROR,
                    field="output.items",
                )
            ]
        if len(items) == 0:
            return [
                ValidationIssue(
                    code="schema.items_empty",
                    message="output.items не должен быть пустым",
                    severity=Severity.ERROR,
                    field="output.items",
                )
            ]
        return []

    @staticmethod
    def _check_event_linking_decision(output: dict[str, object]) -> list[ValidationIssue]:
        decision = output.get("decision")
        if decision is None:
            return [
                ValidationIssue(
                    code="schema.decision_missing",
                    message="output EVENT_LINKING должен содержать decision",
                    severity=Severity.ERROR,
                    field="output.decision",
                )
            ]
        if not isinstance(decision, str) or decision not in _EVENT_LINKING_DECISIONS:
            allowed = ", ".join(sorted(_EVENT_LINKING_DECISIONS))
            return [
                ValidationIssue(
                    code="schema.decision_invalid",
                    message=f"decision должен быть одним из: {allowed}",
                    severity=Severity.ERROR,
                    field="output.decision",
                )
            ]
        return []

    @staticmethod
    def _check_case_passport_fields(output: dict[str, object]) -> list[ValidationIssue]:
        fields = output.get("fields")
        if fields is None:
            return [
                ValidationIssue(
                    code="schema.fields_missing",
                    message="output CASE_PASSPORT должен содержать fields",
                    severity=Severity.ERROR,
                    field="output.fields",
                )
            ]
        if not isinstance(fields, dict):
            return [
                ValidationIssue(
                    code="schema.fields_not_dict",
                    message="output.fields должен быть объектом (dict)",
                    severity=Severity.ERROR,
                    field="output.fields",
                )
            ]
        return []


class GroundingValidator:
    """Проверяет привязку примера к исходному тексту.

    Grounding — доказательство, что пример не выдуман. Для синтетики спан
    может отсутствовать (это предупреждение), для остальных режимов — нет.
    """

    name = "grounding"

    def validate(self, example: TrainingExample) -> ValidationResult:
        issues: list[ValidationIssue] = []
        grounding = example.grounding

        if grounding is None:
            if example.source_mode is SourceMode.SYNTHETIC:
                issues.append(
                    ValidationIssue(
                        code="grounding.synthetic_missing",
                        message="синтетический пример без grounding-спана",
                        severity=Severity.WARNING,
                        field="grounding",
                    )
                )
            else:
                issues.append(
                    ValidationIssue(
                        code="grounding.missing",
                        message="несинтетический пример обязан иметь grounding",
                        severity=Severity.ERROR,
                        field="grounding",
                    )
                )
            return ValidationResult(validator=self.name, issues=issues)

        issues.extend(self._check_span_integrity(grounding.start, grounding.end, grounding.quote))
        issues.extend(
            self._check_quote_matches_input(
                example, grounding.start, grounding.end, grounding.quote
            )
        )
        return ValidationResult(validator=self.name, issues=issues)

    @staticmethod
    def _check_span_integrity(start: int, end: int, quote: str) -> list[ValidationIssue]:
        issues: list[ValidationIssue] = []
        if end <= start:
            issues.append(
                ValidationIssue(
                    code="grounding.span_invalid",
                    message="grounding.end должен быть больше grounding.start",
                    severity=Severity.ERROR,
                    field="grounding",
                )
            )
        if len(quote) != end - start:
            issues.append(
                ValidationIssue(
                    code="grounding.quote_length_mismatch",
                    message="длина grounding.quote должна совпадать с end-start",
                    severity=Severity.ERROR,
                    field="grounding.quote",
                )
            )
        return issues

    @staticmethod
    def _check_quote_matches_input(
        example: TrainingExample, start: int, end: int, quote: str
    ) -> list[ValidationIssue]:
        text = example.input.get("text")
        if not isinstance(text, str):
            return []
        # Невалидные границы уже пойманы проверкой целостности; здесь
        # индексирование может дать бессмысленный срез, поэтому пропускаем.
        if start < 0 or end > len(text) or end <= start:
            return []
        if text[start:end] != quote:
            return [
                ValidationIssue(
                    code="grounding.quote_mismatch",
                    message="grounding.quote не совпадает с input.text[start:end]",
                    severity=Severity.ERROR,
                    field="grounding.quote",
                )
            ]
        return []


class AmountPreservationValidator:
    """Проверяет, что суммы из входа не потерялись в выходе.

    Потеря суммы — юридически значимая ошибка: модель может «красиво»
    пересказать текст, но убрать число, на котором держится спор.
    """

    name = "amounts"

    def validate(self, example: TrainingExample) -> ValidationResult:
        text = example.input.get("text")
        if not isinstance(text, str):
            return ValidationResult(validator=self.name, issues=[])

        amounts = _AMOUNT_RE.findall(text)
        if not amounts:
            return ValidationResult(validator=self.name, issues=[])

        issues: list[ValidationIssue] = []
        seen: set[str] = set()
        for raw_amount in amounts:
            normalized = _normalize_amount(raw_amount)
            if normalized in seen:
                continue
            seen.add(normalized)
            if not _amount_present(normalized, example.output):
                issues.append(
                    ValidationIssue(
                        code="amounts.missing",
                        message=f"сумма {raw_amount!r} из input.text не найдена в output",
                        severity=Severity.ERROR,
                        field="input.text",
                    )
                )
        return ValidationResult(validator=self.name, issues=issues)
