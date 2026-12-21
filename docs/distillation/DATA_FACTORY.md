# Data Factory

## Назначение

Data Factory проверяет обучающие примеры детерминированно. Контракты валидаторов определены в `backend/app/distillation/factory/base.py`: `Validator` — протокол с `name` и `validate(example) -> ValidationResult`; валидатор не ходит в сеть, не читает файлы и не меняет пример. `ValidationIssue` содержит `code`, `message`, `severity` (`ERROR|WARNING`), `field`. `ValidationResult.passed` истинно только при отсутствии ERROR; `errors()` возвращает только ERROR.

## Три валидатора

Реализации — `backend/app/distillation/factory/validators.py`.

### SchemaValidator (`name="schema"`)

Проверяет структуру `output` по типу задачи.
- Для типов из `_ITEMS_REQUIRED_TYPES` (`FACT_EXTRACTION`, `EVENT_MENTION_EXTRACTION`, `DATE_EXTRACTION`, `AMOUNT_EXTRACTION`, `EVENT_LINKING`, `SOURCE_DEPENDENCY`, `CONTRADICTION_DETECTION`) требуется непустой `output.items` типа list. Коды: `schema.items_missing`, `schema.items_not_list`, `schema.items_empty`.
- Для `EVENT_LINKING` требуется `output.decision` из допустимого множества `_EVENT_LINKING_DECISIONS`: `LINK_CONFIRMED`, `LINK_SEPARATE`, `LINK_REQUIRES_REVIEW`, `LINK_UNRESOLVED`. Коды: `schema.decision_missing`, `schema.decision_invalid`.
- Для `CASE_PASSPORT` требуется `output.fields` как dict. Коды: `schema.fields_missing`, `schema.fields_not_dict`.

### GroundingValidator (`name="grounding"`)

Проверяет привязку примера к исходному тексту. Grounding — `TextSpan` (`app.fav.schema.TextSpan`) с `start/end/quote`.
- Если grounding отсутствует: для `SYNTHETIC` — WARNING `grounding.synthetic_missing`; для несинтетических режимов — ERROR `grounding.missing`.
- Если grounding есть: `end > start` (`grounding.span_invalid`), длина `quote` равна `end-start` (`grounding.quote_length_mismatch`), при наличии строкового `input.text` срез `text[start:end]` должен совпадать с quote (`grounding.quote_mismatch`). Невалидные границы не сравниваются со срезом.

### AmountPreservationValidator (`name="amounts"`)

Проверяет, что суммы из `input.text` не потеряны в `output`. Суммы извлекаются regex `_AMOUNT_RE` (группы разрядов с пробелом/неразрывным пробелом или число с копейками). Нормализация убирает пробелы-разделители и приводит десятичный разделитель к точке; сравнение учитывает форматы с запятой/точкой. Для каждой уникальной нормализованной суммы отсутствие в output даёт ERROR `amounts.missing`.

## Дедупликация

`backend/app/distillation/factory/dedup.py`. `example_fingerprint` — SHA-256 канонического JSON `{task_type, input, output}` с `sort_keys=True`, `ensure_ascii=False`, компактными separators. `token_signature` нормализует текст (lower, `ё->е`, токены `[0-9a-zа-яё]+`), строит шинглы слов (`shingle=5` по умолчанию; `shingle<=0` — ошибка). `jaccard` считает коэффициент Жаккара; для двух пустых множеств возвращает 0.0.

`find_duplicates(examples, threshold=0.9)`:
- группирует точные дубли по fingerprint, выдаёт `DuplicateGroup(kind="EXACT", similarity=1.0)`;
- сравнивает представителей разных fingerprint-групп по Jaccard, выдаёт `NEAR` при `sim >= threshold`;
- примеры не удаляет; одиночки не возвращает; группы сортируются по `(kind, fingerprint, example_ids)`.
- `DuplicateGroup` (frozen, extra=forbid): `fingerprint`, `example_ids`, `kind`, `similarity`.

## Конвейер статусов

`FactoryPipeline` (`backend/app/distillation/factory/pipeline.py`) принимает хотя бы один валидатор. `process(example)` прогоняет все валидаторы и возвращает `ExampleReport(example_id, status, results, blocked_by)`. Вердикт: есть ERROR → `REJECTED`; ошибок нет, но есть issues (например WARNING) → `VALIDATED`; issues нет → `APPROVED`. Пример frozen, статус хранится в отчёте.

`process_many` сохраняет порядок. `approve(example, report)` — единственный легитимный путь получить trainable-копию: требует `report.status == APPROVED` и совпадение `example_id`, возвращает `example.model_copy` со `status=APPROVED` и `validators_passed=[validator for result in report.results]`. Ручная установка APPROVED вне pipeline не предусмотрена; это также зафиксировано в `schema.py` (`ExampleStatus`/`TrainingExample.is_trainable`).