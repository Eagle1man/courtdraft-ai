# V15 Draft Fix Status — сводка «убрать `draft_coverage=0`

Дата: 2026-12-07  
Статус: сводный статус по локальным артефактам репозитория (новых прогонов/измерений в этом документе не выполнялось).  
Область: только draft-контур eval v15 (упаковка бандла, промпты, инъекция материалов, диагностика/guard-документы). Код/продукт не менялись этим документом.

> **Уточнение 2026-12-08 (исторический снимок):** документ написан 2026-12-07, до прогона v5.
> Разделы 4 и 6 (версия ядра 4, «`draft_coverage` не измерен», «`n=2`») не отражают текущее
> состояние. Актуальное: `docs/evaluation/V15_DRAFT_RESULT_V5.md` (v5: 9 draft-кейсов,
> `draft_coverage` 0.0556–0.1667 по `v15_summary.json`) и `docs/evaluation/V15_RUNBOOK_V6.md`.
> Строки `:80-81` не использовать как текущий статус.

## 1. Проблема и доказанная причина

Факт из прошлого прогона: в `artifacts/kaggle/v15_output/v15/v15_summary.json` для всех 5 вариантов (`baseline`, `schema`, `schema_example`, `constrained`, `evidence_pack`, `n=34`, `drtulu_lora`) зафиксировано `v15_content.draft_coverage = 0.0` и `v15_draft_coverage_positive_is_not_enough = false` (см. `docs/evaluation/V15_DRAFT_ZERO_FORENSICS.md`, раздел 1).

Доказанная причина (forensics, без догадок):

- **Прогон шёл на непропатченных QA-промптах.** В `artifacts/eval_bundle/pilot_drtulu/eval.jsonl` draft-записи (`lora-case-044-draft-06`, `lora-case-045-draft-06`) содержат QA-рамку (`"Вопрос: Подготовь..."`) и не содержат маркеров draft-патча; те же draft-id в `artifacts/eval_upload/eval_draftfix.jsonl` содержат добавки system/user. Вывод forensics: прогон v15 шёл по бандлу без draft-патча промптов (патч существовал отдельно, но не в `eval_bundle/pilot_drtulu/eval.jsonl`). Источник: `docs/evaluation/V15_DRAFT_ZERO_FORENSICS.md`, раздел 4; контекст `docs/evaluation/V15_STRUCTURED_OUTPUT_FIX_REPORT.md` (упомянут в forensics).
- **Генератор выбрасывал tool-траекторию.** `real_generator.initial_messages()` берёт только сообщения до последнего `user` и отбрасывает tool/assistant-хвост; draft-запись в fixture содержит tool-результаты после user, но они не попадали в prompt генератора. Источник: `docs/evaluation/V15_EVAL_HARNESS_DEFECTS.md`, раздел 1 (ссылки на `artifacts/eval_bundle/eval/real_generator.py:171-179,518` и структуру `lora-case-044-draft-06`).
- **Few-shot/варианты C/D копировали пример вместо ответа.** В raw-ответах `schema_example` и `constrained` для обоих draft-кейсов `answer_text` одинаковый: `"По материалам дела подтверждается только факт, найденный в документе."`, `citations=[]`, `needs_review=true`; это совпадает с зафиксированным few-shot примером. Источник: `docs/evaluation/V15_DRAFT_ZERO_FORENSICS.md`, раздел 5; `scripts/kaggle/v15_eval/bundle_overlay/eval/v15_variants.py` (пример `_FEW_SHOT_EXAMPLE` использует заглушки `<...>` и текст «Текст в угловых скобках — заглушки. Не переноси их в ответ...»).

Наблюдаемые режимы ответов по draft (2 кейса × 5 вариантов, forensics): `baseline` — 2/2 refusal; `schema` — 1 draft_without_citations + 1 draft с нерелевантной цитатой; `schema_example` и `constrained` — 2/2 draft_without_citations (копия few-shot); `evidence_pack` — 1 draft с цитатой, расходящейся с содержимым `01_claim.txt`, + 1 draft_without_citations. Во всех 10 наблюдениях `strict_coverage = 0.0`, `key_fact_hits = 0`. Источник: `docs/evaluation/V15_DRAFT_ZERO_FORENSICS.md`, разделы 5–7.

## 2. Что изменено

| Файл | Изменение | Зачем | Коммит |
|---|---|---|---|
| `scripts/kaggle/patch_draft_prompts.py` | Добавлен патчер draft system/user промптов (`SYSTEM_ADDENDUM`, `USER_ADDENDUM`, только `task=="draft"`, идемпотентность, fail-closed валидация JSONL/id/маркеров). | Убрать QA-рамку, которая провоцировала отказ вместо частичного проекта; зафиксировать правило «частичный проект, без выдумок, gaps/needs_review». | `d31c4e4` (первое появление в сборке), `6a71c5d` (доработка контракта/тестов) |
| `scripts/kaggle/v15_eval/draft_evidence.py` | Добавлена инъекция tool-результатов в последний user-message draft-записи (`EVIDENCE_MARKER`, дедуп tool-блоков, лимит `MAX_EVIDENCE_CHARS = 12000`, идемпотентность). | Компенсировать то, что генератор отбрасывает траекторию; дать модели уже найденные материалы дела в prompt. | `6a71c5d` |
| `scripts/kaggle/v15_eval/package.py` | Сборка staging бандла: copy из source, overlay, patch draft, evidence injection, fail-closed verify; проверка обязательных файлов/overlay-маркера/дraft-маркеров; защита от `source == out`. | Сделать упаковку Kaggle-бандла воспроизводимой и fail-closed, чтобы непропатченный/неинжектированный draft не уехал в датасет. | `d31c4e4`, `6a71c5d`, `717188e` |
| `scripts/kaggle/v15_eval/bundle_overlay/eval/v15_variants.py` | Overlay-вариант C/E few-shot: заглушки `<...>` вместо готовых фактов/цитат, явная инструкция «не переноси заглушки в ответ, замени дословными предложениями из документов дела». | Убрать копирование few-shot текста моделью (наблюдение C/D в forensics). | `6a71c5d` |
| `scripts/kaggle/v15_eval/draft_diagnostics.py` | Диагностика draft-ответов (`refusal` / `draft_without_citations` / `draft` / `run_error`, strict/atomic coverage, numbers/words recall, `grounded`, `draft_coverage_with_citations`). | Давать причину нуля по сырому ответу, а не только агрегатную метрику. | `d31c4e4` |
| `scripts/kaggle/v15_eval/README.md` | Обновлена процедура/описание упаковки и диагностик. | Зафиксировать фактический порядок сборки и проверки. | `d31c4e4`, `6a71c5d` |
| `scripts/kaggle/v15_eval/entry.py` | Обновлён entry Kaggle-ядра (в составе пакета v15 eval). | Синхронизировать запуск ядра с текущим v15 eval контуром. | `6a71c5d` |
| `docs/evaluation/V15_STRUCTURED_OUTPUT_FIX_REPORT.md` | Отчёт о причинах нулевого draft_coverage и исправлении. | Зафиксировать контекст до/после (в т.ч. что патч не попадал в Kaggle-бандл). | `0ec39fa` |
| `docs/evaluation/V15_DRAFT_ZERO_FORENSICS.md` | Доказательный разбор v15 прогона на 5 вариантах (raw + summary + диагностика). | Доказать причину `draft_coverage=0.0` по артефактам. | `4b07486` |
| `docs/evaluation/V15_PACKAGE_REVIEW.md` | Состязательное ревью упаковщика. | Зафиксировать, что проверено, и какие риски остаются (особенно при ручном использовании). | `4b07486` |
| `docs/evaluation/V15_DRAFT_RERUN_RUNBOOK.md` | Runbook ручного перезапуска Kaggle eval v15. | Дать воспроизводимую процедуру пересборки/публикации/проверки без изменения кода. | `4b07486` |
| `docs/evaluation/V15_DRAFT_SCORING_SPEC.md` | Спецификация `draft_coverage` и правила приёмки. | Развести strict/atomic смысл, не подменяя метрики post hoc. | `4b07486` |
| `docs/evaluation/V15_REGRESSION_GUARD.md` | Регрессионный guard перед перезапуском. | Не допустить улучшения draft ценой деградации формата/не-draft метрик. | `98503b6` |
| `docs/evaluation/V15_EVAL_HARNESS_DEFECTS.md` | Аудит измерительного контура v15. | Зафиксировать ограничения harness (что реально измеряется после fix). | `de350a0` |

Примечание: таблица отражает только факты из `git log --name-only` и содержимого файлов; тестовые файлы из этих коммитов перечислены в git, но в таблицу не вынесены как отдельные строки (они подтверждают изменения).

## 3. Что проверено локально

Фактическая проверка, зафиксированная в `docs/evaluation/V15_PACKAGE_REVIEW.md` (дата документа 2026-12-07, разделы «Фактическая сборка» и «Что корректно»):

- Сборка: `D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\kaggle\v15_eval\package.py` → `exit 0`.
- Результат сборки: `required_ok: true`, `files: 65`, `overlay_files: ["eval/v15_variants.py"]`, `draft_prompts: {total:34, draft:2, patched:2, unchanged:32}`, `draft_evidence: {total:34, draft:2, injected:2}`, `draft_records_verified: 2`.
- Повторный запуск той же команды: также `exit 0`, те же счётчики (`patched=2`, `injected=2`, `verified=2`) — сборка идёт из `--source` в чистый staging.
- Проверка staged-бандла: `results.json` / `results_details.jsonl` / `v15_summary.json` в `artifacts/kaggle/v15_bundle` отсутствуют; оба draft-record имеют patch-маркеры и evidence-маркер.

Что проверено тестами/кодом по ревью (см. `docs/evaluation/V15_PACKAGE_REVIEW.md`, «Что корректно / Покрытие тестами»): happy-path копирования+фильтрации кэша/результатов, применение overlay поверх source, идемпотентность evidence, fail-closed на непатченном draft, идемпотентность patch, отсутствие обязательных файлов, запись metadata+zip. Также пакет содержит тесты, добавленные коммитами (`backend/tests/test_v15_kaggle_package.py`, `backend/tests/test_v15_draft_evidence.py`, `backend/tests/test_v15_draft_prompt_contract.py`, `backend/tests/test_v15_draft_diagnostics.py` и др. — по `git log --name-only`).

Ограничение: в этой сессии тесты/линтер не запускались; выше — только то, что зафиксировано в файлах/коммитах.

## 4. Что запущено на Kaggle

По локальным метаданным/документам:

- Dataset id: `orel1986/courtdraft-drtulu-eval-bundle` (`scripts/kaggle/v15_eval/package.py`, `DEFAULT_DATASET_ID`; `scripts/kaggle/v15_eval/kernel-metadata.json`, `dataset_sources`).
- Kernel id: `orel1986/courtdraft-drtulu-eval-v15` (`scripts/kaggle/v15_eval/kernel-metadata.json`, `id`; `scripts/kaggle/v15_eval/README.md`).
- Версия ядра: **4** (по заданию на подготовку сводки; в локальных файлах репозитория номер версии 4 не зафиксирован).
- Статус на момент написания: **неизвестен по локальным артефактам** (проверка статуса выполняется командой `kaggle kernels status orel1986/courtdraft-drtulu-eval-v15` по `docs/evaluation/V15_DRAFT_RERUN_RUNBOOK.md`; результат в репозитории не сохранён).

Предыдущий зафиксированный прогон для сравнения: Kaggle, ядро `orel1986/courtdraft-drtulu-eval-v15`, v3, 2026-12-06, `n=34`, одна рука `drtulu_lora`, 5 вариантов (`docs/evaluation/V15_REGRESSION_GUARD.md`, раздел «Цель»; `artifacts/kaggle/v15_output/v15/v15_summary.json`).

## 5. Как принимать результат

Использовать `docs/evaluation/V15_REGRESSION_GUARD.md` как обязательный чек-лист go/no-go.

Критерии (кратко, по guard/runbook):

- Сначала упаковка/целостность: `package.py` без ошибок, `required_ok=true`, draft patch+evidence маркеры на месте, не-draft без смысловых изменений, diff только `eval/v15_variants.py` (overlay) и `pilot_drtulu/eval.jsonl` (`V15_REGRESSION_GUARD.md`, разделы 2–3, 5).
- Формат не хуже baseline того же варианта: `wrapper_compliance_rate/json_parse_rate/schema_valid_rate/answer_json_rate` не деградируют; для B/D уход с 1.0 — красный флаг (`V15_REGRESSION_GUARD.md`, разделы 1, 4).
- Draft: нет `refusal`, нет `draft_without_citations` с пустыми citations, есть рост strict или atomic coverage; цитаты вручную проверены на реальное присутствие в материалах (`V15_REGRESSION_GUARD.md`, раздел 4–5; `V15_DRAFT_RERUN_RUNBOOK.md`, раздел 3).
- Не-draft/безопасность: `citation_precision` не ниже baseline варианта и не ниже A `0.5263` (10/19), `hallucination_avg` не выше baseline, `refusal_on_negative` не ниже baseline, `fact_recall` не падает более чем на 1 кейс из 26 (`V15_REGRESSION_GUARD.md`, раздел 1).
- Сырые артефакты обязательны: `v15_summary.json`, `results.json`, `results.md`, `results_details.jsonl` по каждому варианту + диагностика draft (`V15_REGRESSION_GUARD.md`, раздел 5; `V15_DRAFT_RERUN_RUNBOOK.md`, раздел 3).

Интерпретация покрытия: по `docs/evaluation/V15_DRAFT_SCORING_SPEC.md` текущий `draft_coverage` — строгий substring recall по `key_facts`; `draft_coverage_atomic` — отдельный сигнал (предложение), не подмена strict.

## 6. Что пока НЕ доказано

- **`draft_coverage` после нового прогона ещё не измерен.** В локальных артефактах есть только старый summary (v3, 2026-12-06) с `draft_coverage=0.0` по всем вариантам; результат версии 4 не скачан/не зафиксирован.
- **`n=2` draft-кейса — шум.** В eval есть 2 draft-записи (`lora-case-044-draft-06`, `lora-case-045-draft-06`); это диагностический сигнал, не статистическое доказательство (`V15_DRAFT_ZERO_FORENSICS.md`, `V15_DRAFT_RERUN_RUNBOOK.md`, `V15_DRAFT_SCORING_SPEC.md`).
- **E-риск выдуманных цитат остаётся.** Forensics зафиксировал для `evidence_pack` / `lora-case-044-draft-06` цитату с числами/датой, отсутствующими в исходном `01_claim.txt`; риск явно сохранён в runbook/guard.
- **D не форсирует constrained decoding.** `v15_variants.py` фиксирует `constrained_decoding_enforced: False` и note «HF runtime не форсирует grammar; вариант D остаётся prompt-level»; `V15_EVAL_HARNESS_DEFECTS.md` подтверждает, что это prompt-only.
- **Контур после fix измеряет не end-to-end agentic retrieval.** Генератор по-прежнему отбрасывает траекторию (`initial_messages`), а packaging подставляет tool-results в user message; для draft это проверка «проект по предоставленным материалам», не самостоятельный поиск (`V15_EVAL_HARNESS_DEFECTS.md`).
- **Есть незакрытые риски упаковщика при ручном использовании.** `V15_PACKAGE_REVIEW.md`: verify не fail-closed по evidence-маркеру и по факту применения overlay; порядок evidence→patch не проверяется; `source==out` опасен; есть мелкие несогласованности UTF-8/BOM/пустых строк. Для штатного `package.py` блокеров перед публикацией не найдено.
- **Метрики v15 имеют известные дефекты интерпретации.** `metrics_v15` даёт `draft_coverage=0.0` для пустого множества (`_safe_mean([])=0.0`), нет acceptance gate в eval; есть мёртвый/дублирующий draft scorer в `eval_drtulu.py` (`V15_EVAL_HARNESS_DEFECTS.md`).

## 7. Следующие шаги

1. **Дождаться/зафиксировать результат Kaggle v4.** Скачать output, сохранить `v15_summary.json`/`results.json`/`results_details.jsonl` по вариантам; записать фактический статус/версию.
2. **Прогнать диагностику draft по каждому варианту** (`scripts/kaggle/v15_eval/draft_diagnostics.py`) и пройти чек-лист `docs/evaluation/V15_REGRESSION_GUARD.md`.
3. **Ручной просмотр draft raw** (2 кейса × варианты): refusal/копия few-shot/выдуманные цитаты/наличие цитат из реальных материалов.
4. **Расширение draft-кейсов** (честно 6–8 из локальных данных, без выдумывания новых кейсов) — зафиксировано как следующий шаг после стабилизации сигнала на малом n.
5. **Atomic-метрика как отдельный сигнал** рядом со strict (`docs/evaluation/V15_DRAFT_SCORING_SPEC.md`), без подмены `draft_coverage`.
6. **Acceptance gate в ядре/оценке** (format/content/refusal/hallucination thresholds) — после согласования порогов; сейчас `kaggle_eval`/`eval_drtulu` не делают non-zero gate (`V15_EVAL_HARNESS_DEFECTS.md`).
7. **Закрыть риски package.py** из `docs/evaluation/V15_PACKAGE_REVIEW.md` перед нештатным использованием (проверка evidence/overlay/order, защита путей, согласование UTF-8-sig/пустых строк).

## Ссылки на файлы (все локальные)

- `docs/evaluation/V15_DRAFT_ZERO_FORENSICS.md`
- `docs/evaluation/V15_DRAFT_RERUN_RUNBOOK.md`
- `docs/evaluation/V15_REGRESSION_GUARD.md`
- `docs/evaluation/V15_DRAFT_SCORING_SPEC.md`
- `docs/evaluation/V15_PACKAGE_REVIEW.md`
- `docs/evaluation/V15_EVAL_HARNESS_DEFECTS.md`
- `docs/evaluation/V15_STRUCTURED_OUTPUT_FIX_REPORT.md`
- `scripts/kaggle/v15_eval/package.py`
- `scripts/kaggle/v15_eval/draft_evidence.py`
- `scripts/kaggle/v15_eval/draft_diagnostics.py`
- `scripts/kaggle/v15_eval/bundle_overlay/eval/v15_variants.py`
- `scripts/kaggle/v15_eval/entry.py`
- `scripts/kaggle/v15_eval/kernel-metadata.json`
- `scripts/kaggle/v15_eval/README.md`
- `scripts/kaggle/patch_draft_prompts.py`
- `artifacts/kaggle/v15_output/v15/v15_summary.json` (прошлый прогон, использован forensics/guard)
- `artifacts/eval_bundle/pilot_drtulu/eval.jsonl` (источник forensics)
- `artifacts/eval_upload/eval_draftfix.jsonl` (сравнение forensics)
