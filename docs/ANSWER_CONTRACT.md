# Answer Contract: цитата или воздержание

Фаза A адаптации стека Harvey/CoCounsel для локального проекта.

## Суть

Генератор видит только те факты, у которых:

- есть цитата, дословно найденная в исходном документе (`check_quote`);
- сумма разбирается и положительна;
- дата является реальной (`DD.MM.YYYY`).

Факт без цитаты получает `abstain` и **не попадает в промпт**. Если есть
блокирующие замечания, `assert_can_generate()` бросает
`GenerationStoppedError` до вызова модели.

## Включение

По умолчанию выключено, чтобы не менять A25 и текущие сценарии:

```
ANSWER_CONTRACT_ENABLED=true
```

Точка входа: `app/services/draft_service.py` после `get_settings()`,
до ветвления `claim / multi_agent / direct`.

## Модули

- `app/answer_contract/contract.py` — `AnswerContract`, `AnswerContractSet`,
  `prompt_context()`;
- `app/answer_contract/facts.py` — проекция `EvidencePack` в факты с citation;
- `app/answer_contract/validation.py` — `preflight()`, `assert_can_generate()`.

## Что не заменено

- `CaseRegistry` остаётся каноническим реестром фактов;
- `verify_draft()` после генерации остаётся вторым барьером;
- `export_gate` и ручная смена статуса остаются за человеком;
- A25 и `expected_claim.txt` не тронуты — проверка `PASS 25/25`,
  хэш `d3d5e59d8e2b72c5`.

## Следующие фазы

- B: выполнен — см. [`docs/HYBRID_RAG.md`](HYBRID_RAG.md);
- C: выполнен — см. [`docs/HITL.md`](HITL.md);
- D: Docling только как опциональный парсер после бенчмарка.
