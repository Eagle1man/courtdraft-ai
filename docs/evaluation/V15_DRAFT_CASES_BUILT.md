# V15: собранные draft-кейсы (расширение)

Дата: 2026-12-07.
Статус: кейсы собраны детерминированно, требуют человеческой адъюдикации
(`meta.adjudication = "pending_human"`).

## Что собрано

7 новых кейсов, всего 9 draft-записей: **5 eval-split + 4 val-split**.

| case_id | split | Требование истца | Позиция стороны |
|---|---|---|---|
| `lora-case-044` | eval | `9 918 руб. 68 коп.` | отказ от иска |
| `lora-case-045` | eval | `11 812 руб. 23 коп.` | неявка/позиция |
| `lora-case-038` | eval | `5 341 руб. 08 коп.` | иск поддержан |
| `lora-case-039` | eval | `3 190 руб.` + неустойка | мировое соглашение |
| `gold-case-2-101-2025` | eval | `90 000 руб.` основного долга | возражение по процентам |
| `lora-case-033` | val | задолженность + `400 руб.` | отказ от иска |
| `lora-case-034` | val | `3 096 руб. 32 коп.` | признание иска |
| `lora-case-035` | val | `33 561,88 руб.` | позиция истца |
| `lora-case-037` | val | `4 471 руб. 91 коп.` | отказ от иска |

Курированный список: `scripts/kaggle/v15_eval/draft_cases_curated.json`.
Генератор: `scripts/kaggle/v15_eval/build_draft_cases.py --curated`.
Каждый key_fact — точная подстрока текста документа; это проверяется кодом,
иначе сборка падает.

## Почему split разделён

`lora-case-033/034/035/037` — val-split. Их статус относительно обучения LoRA
не подтверждён, поэтому метрики по eval и val **нельзя объединять**. В отчёте
это должны быть две строки, а не одно число.

## Что важно в постановке

- В запись вкладываются результаты «чтения» документов (`role="tool"`), при
  упаковке они переносятся в user-сообщение. То есть измеряется проект по
  предоставленным материалам, а не повторный поиск.
- key_facts не попадают в system/user до инъекции (проверяется fail-closed).
- `gold-case-2-101-2025` — пограничный: позиция ответчика лежит в возражении,
  а не в протоколе. Это помечено в манифесте.

## Воспроизведение

```powershell
python scripts/kaggle/v15_eval/build_draft_cases.py `
  --curated scripts/kaggle/v15_eval/draft_cases_curated.json `
  --existing-eval artifacts/eval_bundle/pilot_drtulu/eval.jsonl `
  --out artifacts/kaggle/draft_curated.jsonl `
  --manifest artifacts/kaggle/draft_curated_manifest.json

python scripts/kaggle/v15_eval/package.py `
  --extra-draft-eval artifacts/kaggle/draft_curated.jsonl
```

Ожидаемая сборка: `total=41`, `draft=9`, `patched=9`, `injected=9`,
`verified=9`.

## Ограничения

- Это не полноценный gold: адъюдикация не проведена.
- val-кейсы нельзя использовать для утверждений о качестве без проверки
  контаминации.
- `n=9` всё ещё мало для статистических выводов; это расширение сигнала,
  а не доказательство.
