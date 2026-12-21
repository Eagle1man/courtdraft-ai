# Прототип SGR-схемы для CourtDraft

Дата: 2026-12-03  
Статус: прототип для PoC, **backend не менялся**.  
Файл: только `analysis/SGR_SCHEMA_PROTOTYPE.md`.

## Назначение

Прототип описывает Schema-Guided Reasoning как **контракт ответа** для агента, который готовит проект судебного акта. Это не замена существующим SGR-контрактам шагов (`backend/app/civil/sgr.py`, `backend/app/criminal/sgr.py`) и не замена `verification/engine.py`. Цель — дать Pydantic-схему, которую LLM заполняет структурированно, а код проверяет до попадания текста в проект.

Текущие SGR в репозитории фиксируют **последовательность и допустимые инструменты**. Этот прототип фиксирует **форму утверждения**: что именно модель утверждает, на каком доказательстве, с какой нормой, где пробел, и можно ли это показывать без пометки проверки.

## 1. Схема (Pydantic)

```python
from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class StepKind(StrEnum):
    """Тип шага SGR-плана."""

    PLAN = "plan"
    TOOL = "tool"
    ANSWER = "answer"


class ClaimKind(StrEnum):
    """Тип утверждения в контракте ответа."""

    FACT = "fact"          # подтверждённый факт из материалов
    NEGATIVE = "negative"  # явное отсутствие факта/доказательства в материалах
    LINK = "link"          # связь между двумя фактами/источниками


class GapKind(StrEnum):
    """Что именно отсутствует для безопасного вывода."""

    NO_EVIDENCE = "no_evidence"
    NO_NORM = "no_norm"
    CONFLICT = "conflict"
    INSUFFICIENT_CONTEXT = "insufficient_context"


class Span(BaseModel):
    """Позиция цитаты в исходном документе."""

    model_config = ConfigDict(extra="forbid")

    page: int | None = Field(default=None, ge=1, description="Номер страницы, если известен")
    char_start: int | None = Field(default=None, ge=0, description="Начало фрагмента в тексте")
    char_end: int | None = Field(default=None, ge=0, description="Конец фрагмента, exclusive")

    @model_validator(mode="after")
    def _check_range(self) -> "Span":
        if (
            self.char_start is not None
            and self.char_end is not None
            and self.char_end < self.char_start
        ):
            raise ValueError("span.char_end должен быть >= span.char_start")
        return self


class Evidence(BaseModel):
    """Атомарное доказательство из материалов дела."""

    model_config = ConfigDict(extra="forbid")

    doc_id: str = Field(min_length=1, description="ID/имя документа дела")
    node_id: str | None = Field(
        default=None,
        description="ID узла/чанка/фрагмента в индексе (chunk_id, node_id, evidence_span_id)",
    )
    quote: str = Field(min_length=1, description="Дословная цитата из источника")
    span: Span | None = Field(default=None, description="Позиция цитаты")

    @model_validator(mode="after")
    def _quote_not_blank(self) -> "Evidence":
        if not self.quote.strip():
            raise ValueError("evidence.quote не может быть пустым")
        return self


class Citation(BaseModel):
    """Ссылка на доказательство, пригодная для проверки."""

    model_config = ConfigDict(extra="forbid")

    doc_id: str = Field(min_length=1)
    node_id: str | None = None
    quote: str = Field(min_length=1, description="Дословная цитата, которую проверяет verification")
    span: Span | None = None
    evidence_id: str | None = Field(
        default=None,
        description="Локальный ID Evidence внутри AnswerContract, если используется ссылка",
    )

    @model_validator(mode="after")
    def _quote_not_blank(self) -> "Citation":
        if not self.quote.strip():
            raise ValueError("citation.quote не может быть пустым")
        return self


class Norm(BaseModel):
    """Норма права, на которую опирается утверждение."""

    model_config = ConfigDict(extra="forbid")

    act: str = Field(min_length=1, description="Кодекс/закон, например ГПК РФ")
    article: str = Field(min_length=1, description="Статья/пункт/часть")
    edition: str | None = Field(default=None, description="Редакция/дата, если важна")
    quote: str | None = Field(default=None, description="Короткая цитата нормы, если есть в контексте")
    source_id: str | None = Field(default=None, description="ID нормы в базе знаний/RAG")


class Gap(BaseModel):
    """Пробел, не позволяющий сделать подтверждённый вывод."""

    model_config = ConfigDict(extra="forbid")

    kind: GapKind
    detail: str = Field(min_length=1)
    blocks_conclusion: bool = True


class Step(BaseModel):
    """Один шаг SGR-плана/исполнения."""

    model_config = ConfigDict(extra="forbid")

    plan: str = Field(min_length=1, description="Зачем выполняется шаг")
    tool: str | None = Field(default=None, description="Имя инструмента; None для чистого рассуждения")
    args: dict[str, Any] = Field(default_factory=dict, description="Аргументы инструмента")
    expected: str | None = Field(default=None, description="Ожидаемый результат шага")

    @model_validator(mode="after")
    def _tool_args_consistency(self) -> "Step":
        if self.tool is None and self.args:
            raise ValueError("args допустимы только для шага с tool")
        return self


class AnswerContract(BaseModel):
    """Контракт структурированного ответа агента."""

    model_config = ConfigDict(extra="forbid")

    kind: ClaimKind
    text: str = Field(min_length=1, description="Текст утверждения для проекта/аналитики")
    citations: list[Citation] = Field(default_factory=list)
    norms: list[Norm] = Field(default_factory=list)
    gaps: list[Gap] = Field(default_factory=list)
    evidence: list[Evidence] = Field(default_factory=list)
    steps: list[Step] = Field(default_factory=list)
    needs_review: bool = False
    confidence: Annotated[float, Field(ge=0.0, le=1.0)] = 0.0
    review_reason: str | None = None

    @model_validator(mode="after")
    def _validate_contract(self) -> "AnswerContract":
        text = self.text.strip()
        if not text:
            raise ValueError("text не может быть пустым")

        # 1) citation quote непустой — дополнительно страхуем на уровне контракта.
        for idx, citation in enumerate(self.citations):
            if not citation.quote.strip():
                raise ValueError(f"citations[{idx}].quote не может быть пустым")

        # 2) negative -> citations=[]
        if self.kind == ClaimKind.NEGATIVE and self.citations:
            raise ValueError("negative-утверждение не должно содержать citations")

        # 3) needs_review при отсутствии evidence
        has_evidence = bool(self.evidence) or bool(self.citations)
        if not has_evidence and not self.needs_review:
            raise ValueError("при отсутствии evidence/citations needs_review должен быть true")
        if not has_evidence and not self.gaps:
            raise ValueError("при отсутствии evidence/citations должен быть указан gap")

        # 4) link -> две цитаты
        if self.kind == ClaimKind.LINK and len(self.citations) != 2:
            raise ValueError("link-утверждение должно содержать ровно две citations")

        # Отрицательный ответ должен быть честным: нет подтверждения — нет уверенного вывода.
        if self.kind == ClaimKind.NEGATIVE and self.confidence > 0.5:
            raise ValueError("negative-утверждение не должно иметь confidence > 0.5")

        return self
```

## 2. Валидаторы и семантика

| Правило | Где проверяется | Поведение |
|---|---|---|
| `citation.quote` непустой | `Citation._quote_not_blank`, `Evidence._quote_not_blank`, защитная проверка в `AnswerContract` | Пустая/пробельная цитата отклоняется при парсинге. |
| `negative -> citations=[]` | `AnswerContract._validate_contract` | Нельзя оформлять отсутствие факта как подтверждённую цитатами находку. |
| `needs_review` при отсутствии evidence | `AnswerContract._validate_contract` | Любой ответ без `evidence` и без `citations` обязан иметь `needs_review=true` и хотя бы один `Gap`. |
| `link -> две цитаты` | `AnswerContract._validate_contract` | Связующее утверждение должно опираться на два источника/фрагмента, иначе это не link, а неподтверждённая интерпретация. |

Дополнительные защитные правила в прототипе:

- `Span.char_end >= Span.char_start` — ловит битые оффсеты.
- `Step.args` запрещены для шага без `tool` — план не должен притворяться вызовом.
- `extra="forbid"` — модель не может тихо добавить произвольные поля.
- Для `NEGATIVE` confidence ограничена сверху 0.5 — отсутствие доказательства не равно уверенности.

## 3. Примеры JSON

### 3.1. FACT

```json
{
  "kind": "fact",
  "text": "Ответчик перечислил истцу 50 000 руб. по платёжному поручению № 128 от 10.03.2025.",
  "citations": [
    {
      "doc_id": "payment_order_128.pdf",
      "node_id": "chunk-12",
      "quote": "Плательщик: ООО \"Ромашка\". Получатель: Иванов И.И. Сумма: 50 000,00 руб. Дата: 10.03.2025.",
      "span": {
        "page": 1,
        "char_start": 120,
        "char_end": 214
      },
      "evidence_id": "ev-1"
    }
  ],
  "norms": [],
  "gaps": [],
  "evidence": [
    {
      "doc_id": "payment_order_128.pdf",
      "node_id": "chunk-12",
      "quote": "Плательщик: ООО \"Ромашка\". Получатель: Иванов И.И. Сумма: 50 000,00 руб. Дата: 10.03.2025.",
      "span": {
        "page": 1,
        "char_start": 120,
        "char_end": 214
      }
    }
  ],
  "steps": [
    {
      "plan": "Найти подтверждение оплаты в материалах дела",
      "tool": "pageindex.search",
      "args": {
        "query": "платёжное поручение 50 000 10.03.2025"
      },
      "expected": "фрагмент платёжного поручения с суммой и датой"
    }
  ],
  "needs_review": false,
  "confidence": 0.98,
  "review_reason": null
}
```

### 3.2. NEGATIVE

```json
{
  "kind": "negative",
  "text": "В представленных материалах не найдено доказательство направления претензии до обращения в суд.",
  "citations": [],
  "norms": [
    {
      "act": "ГПК РФ",
      "article": "ст. 132",
      "edition": null,
      "quote": null,
      "source_id": "law-gpk-132"
    }
  ],
  "gaps": [
    {
      "kind": "no_evidence",
      "detail": "Отсутствует претензия, почтовая квитанция, опись вложения или иной документ о досудебном порядке.",
      "blocks_conclusion": true
    }
  ],
  "evidence": [],
  "steps": [
    {
      "plan": "Проверить наличие претензии и подтверждения отправки",
      "tool": "pageindex.search",
      "args": {
        "query": "претензия досудебный порядок почтовая квитанция опись"
      },
      "expected": "документ о направлении претензии или пустой результат"
    }
  ],
  "needs_review": true,
  "confidence": 0.2,
  "review_reason": "Отрицательный вывод сделан по отсутствию подтверждения в пакете материалов; требуется проверка комплекта документов."
}
```

## 4. Как встроить в `backend/app/agents` без замены verification

Интеграция должна быть **добавочной**: существующий pipeline и `verify_draft` остаются источником финального решения о PASS/REVIEW_REQUIRED/BLOCKED.

### 4.1. Точка встраивания

1. **После сборки evidence/trace, до генерации текста раздела.**  
   В `backend/app/agents/draft_agent.py`, рядом с `build_section_prompt(...)`, добавить опциональный режим, где модель сначала возвращает `AnswerContract` (или список контрактов) в JSON, а текст раздела рендерится из подтверждённых полей.
2. **Новый узкий модуль, не смешивать с verification.**  
   Предлагаемое место: `backend/app/agents/sgr_contract.py` (в будущем; в этом прототипе код только в markdown). Он отвечает за parse/validate/normalize, но не за юридическую полноту решения.
3. **Pipeline фиксирует контракт как артефакт стадии.**  
   В `backend/app/agents/pipeline.py` можно сохранять валидированные контракты в `PipelineResult` отдельным полем, например `sgr_contracts`, не меняя смысл существующих `sgr_steps`.
4. **Verification остаётся последним гейтом.**  
   `backend/app/verification/engine.py` продолжает проверять итоговый текст/пакет. Контракт даёт ему структурные входы: цитаты, gaps, needs_review. Verification не заменяется, а получает дополнительный источник сигналов.

### 4.2. Поток данных

```text
EvidencePack / trace_context
        │
        ▼
build_section_prompt / retrieval
        │
        ▼
LLM -> AnswerContract JSON  ──(Pydantic validate)──> reject/retry/fallback
        │
        ▼
render section text from contract
        │
        ▼
existing verify_draft(...)  ──> PASS / REVIEW_REQUIRED / BLOCKED
```

### 4.3. Правила совместимости

- **Не отключать rule-based секции.** `operative`, `objections`, `introductory`, `descriptive` и текущие fallback уже детерминированы; SGR-контракт там может быть только режимом проверки/аннотации, не заменой правил.
- **Не подменять guardrails.** `app.guardrails.check_output` и проверки чисел/дат/норм в `verification` обязательны даже при валидном `AnswerContract`.
- **Fallback при невалидном JSON.** Если модель вернула невалидный контракт, агент не публикует сырой ответ: повтор с более строгим промптом, затем обычный текущий путь с `needs_review`.
- **Маппинг в существующие сущности.** `Citation` -> источник для проверки цитаты; `Gap` -> `SectionDraft.gaps` / reason; `Norm` -> проверка наличия нормы в `pack.law_context` или базе норм; `needs_review` -> `SectionDraft.needs_review`.
- **Feature flag.** Включать через настройку вида `sgr_contract_enabled=false` по умолчанию, чтобы PoC не влиял на текущий контур.

## 5. Тест-кейсы (5)

| # | Название | Вход | Ожидание | Зачем |
|---:|---|---|---|---|
| 1 | `test_citation_quote_not_blank` | `Citation(quote="   ", ...)` или `Evidence(quote="")` | `ValidationError`, сообщение про пустую цитату | Базовая гарантия проверяемости цитаты. |
| 2 | `test_negative_answer_has_no_citations` | `AnswerContract(kind="negative", citations=[...], evidence=[], needs_review=True, gaps=[...])` | `ValidationError` с правилом `negative -> citations=[]` | Отрицательный вывод не должен маскироваться под подтверждённый. |
| 3 | `test_missing_evidence_requires_needs_review_and_gap` | `AnswerContract(kind="fact", evidence=[], citations=[], needs_review=False, gaps=[])` | `ValidationError`: требуется `needs_review` и `gap` | Нельзя выдавать неподтверждённый факт как готовый. |
| 4 | `test_link_requires_exactly_two_citations` | `AnswerContract(kind="link", citations=[one], ...)` и вариант с тремя цитатами | Оба варианта дают `ValidationError`; ровно две — проходят | Связь двух фактов должна иметь два якоря. |
| 5 | `test_fact_contract_roundtrip_json` | Валидный FACT JSON из раздела 3.1 | `AnswerContract.model_validate_json(...)` проходит; `model_dump(mode="json")` сохраняет поля; `needs_review is False` | Контракт сериализуем, стабилен и пригоден для логов/артефактов пайплайна. |

Минимальный каркас pytest для будущего PoC:

```python
import pytest
from pydantic import ValidationError

# from app.agents.sgr_contract import AnswerContract, Citation, Evidence, Gap, GapKind


def test_link_requires_exactly_two_citations() -> None:
    payload = {
        "kind": "link",
        "text": "Сумма в договоре совпадает с суммой в платёжном поручении.",
        "citations": [
            {"doc_id": "dogovor.pdf", "quote": "Цена договора 50 000 руб."}
        ],
        "norms": [],
        "gaps": [],
        "evidence": [],
        "needs_review": False,
        "confidence": 0.8,
    }
    with pytest.raises(ValidationError):
        AnswerContract.model_validate(payload)
```

## 6. Ограничения

- **Это не юридическая проверка.** Схема проверяет форму и минимальную дисциплину доказательств, но не истинность правовой квалификации, не сроки, не подсудность и не корректность расчётов.
- **Цитата может быть формально непустой, но нерелевантной.** Нужен существующий/будущий semantic+anchor check в verification.
- **`negative` по результату поиска ненадёжен.** Отсутствие hit в retrieval не доказывает отсутствие документа в деле; поэтому negative всегда `needs_review=true` и требует gap.
- **LINK упрощён.** В прототипе link = ровно две цитаты. Реальные цепочки доказательств могут требовать N>2 или граф причинности; это следующий шаг после PoC.
- **Нет версии схемы и миграций.** Перед прод-использованием нужен `schema_version`, стабильные ID и политика совместимости.
- **LLM может генерировать валидный, но неполный JSON.** Нужны retry, JSON-repair/structured output, и fallback на текущий генератор.
- **Производительность на локальной модели.** Дополнительный JSON-шаг увеличит латентность; на CPU-only 1.5B это ощутимо, поэтому режим должен быть opt-in.
- **Не покрывает все типы артефактов CourtDraft.** Для сумм, дат, процессуальных сроков и таблиц расчёта понадобятся специализированные поля/проверки поверх базового контракта.

## 7. Вердикт

**Условно готово к PoC.**

Готово как изолированный прототип схемы: поля, валидаторы, примеры, тест-план и путь интеграции без замены verification определены. Не готово к включению в прод-контур без PoC-обвязки: structured output/retry, маппинг в `SectionDraft`/`PipelineResult`, feature flag, метрики качества (валидность JSON, доля fallback, влияние на verification issues) и проверка на реальных делах.
