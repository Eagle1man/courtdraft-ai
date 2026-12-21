# v15 A–E на одном eval-датасете

Этот каталог запускает варианты output-контракта на **одних и тех же**
материалах, модели и LoRA. Меняется только промпт-контракт:

| Вариант | Что добавлено |
|---|---|
| `baseline` (A) | ничего, контроль v7 |
| `schema` (B) | JSON Schema eval-ответа |
| `schema_example` (C) | схема + few-shot пример |
| `constrained` (D) | схема + пример + запрос constrained decoding |
| `evidence_pack` (E) | схема + пример + citation/evidence contract |

## Что важно знать заранее

- Вариант D **не форсирует** grammar в HF runtime. Это prompt-level запрос;
  в метаданных отчёта стоит `constrained_decoding_enforced: false`.
- Eval-контракт — это reduced answer contract (`answer`, `citations`,
  `norms`, `needs_review: bool`, `gaps`, опционально `facts`). Каноническая
  backend-схема `DraftAnswer` (`sections`, `needs_review: list[str]`)
  подставляется только при `V15_USE_BACKEND_SCHEMA=1` и не используется на
  Kaggle, иначе A/B был бы невоспроизводим между окружениями.
- `draft_coverage > 0` само по себе не считается успехом: формат и содержание
  считаются раздельно (`v15_format_ok`, `v15_content`).

## Сборка датасета

```powershell
cd D:\courtdraft-ai-t1079
D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\kaggle\v15_eval\package.py
kaggle datasets version -p artifacts\kaggle\v15_bundle --dir-mode zip `
    -m "v15: structured output contract + raw telemetry"
```

Сборка выполняет строго по порядку: `stage_bundle` → `apply_overlay` →
`patch_draft_prompts_in_bundle` → `inject_draft_evidence` → `verify_bundle`.

- **Overlay.** Изменённые eval-модули лежат под git в
  `scripts/kaggle/v15_eval/bundle_overlay/` и перекрывают архивные копии из
  `artifacts/eval_bundle/eval`. Сейчас там `v15_variants.py`: few-shot пример
  заменён заглушками в угловых скобках, потому что 4B-модель копировала
  готовую фразу примера вместо ответа. В `summary.overlay_files` видно, что
  применилось.
- **Патч draft-промптов.** Сборка **сама патчит draft-промпты**
  (`scripts/kaggle/patch_draft_prompts.py`) и падает, если в бандле осталась
  draft-запись без маркеров «это проект, а не проверка утверждения». Без этого
  v15 прогонялся на исходных QA-промптах: модель отвечала «не найдено
  подтверждения», `draft_coverage` оставался 0 при валидном JSON и валидных
  tool-calls. В `summary.draft_prompts` пишется
  `{"total", "draft", "patched", "unchanged"}`.
- **Материалы дела.** `draft_evidence.py` переносит в user-сообщение
  draft-кейса результаты инструментов, уже содержащиеся в eval-записи
  (генератор выбрасывает готовую траекторию через `initial_messages`). Это
  меняет условие: измеряется проект по найденным материалам, а не повторный
  поиск. Статистика — в `summary.draft_evidence`.

Отчёт по сборке печатается JSON-ом в stdout: `files`, `overlay_files`,
`draft_prompts`, `draft_evidence`, `draft_records_verified`.

**Датасет обязан оставаться приватным.** В материалах дел есть остаточные
синтетические паспортные шаблоны и геометки (см.
`docs/evaluation/V15_BUNDLE_DATA_AUDIT.md`), поэтому публичная выкладка
запрещена до отдельной маскировки. Датасет создан с `isPrivate=true`; при
создании нового датасета это нужно проверить явно.

## Запуск ядра

```powershell
kaggle kernels push -p scripts\kaggle\v15_eval
kaggle kernels status orel1986/courtdraft-drtulu-eval-v15
```

Ядро загружает модель один раз и последовательно прогоняет все пять
вариантов. Результаты:

```
/kaggle/working/v15/v15_baseline/results.json
/kaggle/working/v15/v15_baseline/results_details.jsonl
...
/kaggle/working/v15/v15_summary.json
```

`results_details.jsonl` содержит `raw`, `parse_status`, `finish_reason`,
`truncated`, `generated_tokens`, `variant` — это сырой аудит, по которому
можно пересчитать формат и содержание, не перезапуская GPU.

## Ограничения текущего прогона

- `max_new_tokens=768`; обрезка фиксируется как `finish_reason="length"`,
  но stop-sequence на `</answer>` не задан.
- Один прогон — одна конфигурация retrieval/tool-loop; они не меняются
  между вариантами.
- Результаты не публикуются и не объявляются «финальным качеством»: это
  сравнение контрактов на одном датасете.
