# Отчёт прогона уголовного eval (MOCK)

## Окружение и запуск

- Дата прогона: 2026-12-11.
- Режим: MOCK, локально, без LLM, без внешней сети (`--provider fake`).
- Провайдер/раннер: fake (детерминированный/скриптовый сценарий из `eval_criminal_pipeline.py`).
- Разметка в БД/системе/фактах не создавалась; `human-gold.json` не создавался.

### Команды

1. Прогон acceptance-скрипта (smoke/регресс):
   - `cd D:\courtdraft-ai-t1079\backend`
   - `D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\acceptance_criminal.py`
   - Код возврата: `0`.

2. Проверка eval-скрипта:
   - `D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\eval_criminal_pipeline.py --help`
   - Код возврата: `0`.

3. Eval на встроенных (builtin) кейсах:
   - `D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\eval_criminal_pipeline.py --provider fake --cases builtin --out <tmp>/eval_builtin.json`
   - Код возврата: `0`.

4. Eval на реальном криминальном bench-кейсе (собранный вход из `data/criminal_bench/`):
   - Готовый JSON для eval должен иметь формат `{"cases":[...]}` со встроенными документами кейса (ожидаемая схема; внешний файл не подходит). Для этого bench-кейс был обёрнут для одного прогона, т.к. формат eval ожидает кейсы с полями `documents` (см. замечания ниже).
   - `D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\eval_criminal_pipeline.py --provider fake --cases <tmp>/bench_case.json --out <tmp>/eval_bench.json`
   - Код возврата: `0`.

## Результаты прогонов

### 1) Acceptance (`acceptance_criminal.py`)

- Итог: **25/25 PASS, 0 FAIL**.
- Покрываемые зоны: валидация и парсинг (criminal checks).
- Регрессий замечено нет.

Покрытые сценарии (все PASS): C01–C25 (SGR-проверки/базовая схема, timeline/ссылки/проверка дат, детерминизм extraction, права/защита/задержание/повестка, протоколы, УПК, дубликаты PII, обработка битых/нечитаемых входов, quote-gate).

### 2) Eval builtin (`--cases builtin`, fake)

- Кейсов: 2 (`builtin-partial`, `builtin-best-of`).
- Статусы: ACCEPTED / ACCEPTED.
- Сводка: cases=2, accepted=6, rejected=0, pass_rate=100.0%, calls=4, repair_calls=2, repaired=2, best_of_winners={1: 2}, duration ~0.04s.
- Попадание фактов (expected_fact_hits/total): 2/2.
- Проблем нет.

### 3) Eval по bench-кейсу (`--cases <собранный bench>`, fake)

- Кейсов: 1.
- Статус: ACCEPTED.
- accepted=3, rejected=0, problems=[].
- pass_rate=100.0% (gate структурных проверок).
- calls=2, repair_calls=1, repaired=1, best_of_winner=1.
- duration ~2.78s.

Точность попадания в ожидаемые bench-метки:
- expected_code_hits / expected_codes_total: **4 / 10**.
- expected_fact_hits / expected_facts_total: **0 / 9**.

Коды, которые найдены (4): `PROTOCOL_SIGNATURE`, `EVIDENCE_NO_COUNSEL`, `NO_ATTESTING_WITNESSES`, `DETENTION_OVER_48H`.

Коды не найдены, хотя они были заложены как ожидание (6): `AMOUNT_CONFLICT`, `BILLING_DAY_GAPS`, `EXTRACTION_EMPTY`, `DUPLICATE_SHA256`, `INJECTION_WARNING`, `UNSUPPORTED_CLAIM`.

Дополнительно наблюдалось (не из ожиданий, но присутствовало в отчёте): вердикты `LAW_NOT_FOUND` и `LIMITATION_NO_ACT_DATE`; обычные отказы в части (cloud_disabled / no_consent), что соответствует MOCK/политике.

Важно по интерпретации:
- `pass_rate`/`ACCEPTED` здесь означают прохождение quote-gate/структурных проверок, а не полноту юридической разметки.
- Запуск делался с fake-провайдером (детерминизм), без реальной LLM; поэтому попадание по коду/факту **не является** мерой качества реальной модели. Это проверка smoke/eval-контура в MOCK.
- Для bench-кейса вход был собран ad hoc для одного eval-прогона (обёрнут вокруг ожиданий cases-JSON); такой формат не хранится из-за ограничений репозитория (см. замечания).

## Вердикт (честно кратко)

- **Финально не подтверждено.** Причина: отсутствует human-gold разметка (нет `human-gold.json` для bench-кейса полностью); текущий результат только подтверждает работу в MOCK-eval.
- **`claims_allowed = false`** (см. `docs/GOLD_ADJUDICATION.md`: без ручной подтверждённой human-gold downstream-оценки/claims запрещены).
- Что нужно сделать лично (ручная проверка):
  1. Разметить 10 дефектов bench-кейса (вердикт по каждому: дефект есть / нет / уточнить) по инструкции `docs/GOLD_ADJUDICATION.md` и шаблону `analysis/CRIMINAL_GOLD_REVIEW.md` (или через gold-site экспорт).
  2. Сформировать `human-gold.json` через `backend/scripts/gold_adjudicate.py import ... --confirm` (проверка, запись, и подтверждение).
  3. После появления `human-gold.json` со статусом complete и `claims_allowed=true` можно делать вывод о качестве только в рамках подтверждённой ручной разметки.

## Открытые ограничения/вопросные моменты

| Приоритет | Ограничение | Наблюдение | Рекомендация (без правок в коде сейчас) |
|---|---|---|---|
| P2 | Несовместимость формата bench-кейсов и входа eval-скрипта | `eval_criminal_pipeline.py` ожидает `cases[]` с `documents[{id,text,...}]`; в bench лежит `expected.json` (defects) + каталог `documents/`. Для прогона потребовалась ad-hoc сборка во временный JSON. | Добавить поддерживаемый режим загрузки bench-кейса (или конвертер) в скрипт/документацию, чтобы запуск был воспроизводимым одной командой. |
| P2 | Низкое покрытие expected_code для bench | Найдены 4 из 10 кодов по bench-кейсу; часть ожиданий ("битые файлы") и проверок типа prompt injection не сработали. Это могло быть из-за формата входа или из-за того что этот кейс fake (`EXTRACTION_EMPTY`). | Проверить формат входа для битых/пустых файлов в контексте eval или на отдельном fake bench-кейсе, чтобы понять, можно ли это покрыть. |
| P3 | Нет `LAW_NOT_FOUND` как цели bench в MOCK | Для полного bench-кейса ожидается больше кодов типа `LAW_NOT_FOUND` (ссылки есть, а нормы/не найдены в базе данных), что отражает часть кейса. | Для eval-сценария это документировать/интерпретировать отдельно: часть кодов это сигнал "нет нормы" по ограничению окружения и данных. |
| P3 | Низкий expected_fact_hits связан не только с качеством извлечения и модели | В bench-кейсе 0/9 при детерминизме прогона; формат/схема не совпали по ключам с фактами, которые ожидает fake-путь. | Уточнить ожидаемые ключи фактов (наименование/формат полей) и синхронизировать, когда проверяется реальная модель. |

Новых падений/регрессий в рамках прогонов C01–C25 не обнаружено (25/25 PASS, digest стабильный). Слабые моменты, которые стоит учесть дальше, не скрыты.

## Артефакты

- Отчёт: `docs/CRIMINAL_EVAL_REPORT.md` (этот файл).
- Временные JSON-результаты eval (для воспроизведения): `eval_builtin.json`, `eval_bench.json`, а также собранный вход `bench_case.json` в локальной temp-папке.
- Входные/эталонные не изменялись: `expected.json`, `CRIMINAL_GOLD_REVIEW.md`, `human-gold.json` (не создавался).
