# Сырая диагностика Ollama

Скрипт `scripts/ollama_raw_probe.py` нужен, когда модель возвращает пустой `content`. Он печатает **точный JSON запроса** и сырой ответ, чтобы отделить четыре разные причины:

- ответ ушёл в `thinking` (режим размышления);
- не хватило `num_ctx` и промпт обрезался;
- генерация зациклилась из-за `repeat_penalty`;
- системный промпт передан в формате, который модель игнорирует.

## Запуск

С готовым текстом промпта, без БД:

```powershell
$env:OLLAMA_BASE_URL='http://127.0.0.1:11434'
$env:OLLAMA_MODEL='vichr:latest'
python -X utf8 scripts/ollama_raw_probe.py descriptive `
  --prompt-file prompt.txt `
  --num-ctx 2048 --temperature 0.1 `
  --repeat-penalty 1.05 --system-format system
```

Через реальный пайплайн (нужен `data/demo/output/real-run.db`):

```powershell
python -X utf8 scripts/ollama_raw_probe.py established --num-ctx 4096
```

Флаги:

| Флаг | Назначение |
|---|---|
| `--num-ctx` | контекст в `options`; проверьте, не обрезается ли промпт |
| `--temperature` | температура в `options` |
| `--repeat-penalty` | штраф за повторы в `options` (по умолчанию 1.0) |
| `--system-format` | `system`, `user-only` или `none` — как передан системный промпт |
| `--reasoning` | включает `think: true` для проверки гипотезы про `thinking` |
| `--prompt-file` | готовый промпт, чтобы не зависеть от БД |
| `--db` | путь к SQLite для real pipeline |

Скрипт сохраняет `artifacts/ollama-raw-<section>.json` с полями `request` и `response`. Сравнивайте `eval_count`, `done_reason`, длины `content` и `thinking`.

Если Ollama недоступна, скрипт печатает `OLLAMA_UNAVAILABLE: <url>: <тип ошибки>` и возвращает код 2 — без stack trace.

## Текущее состояние машины

На машине разработки `ollama serve` не запущен и исполняемый файл Ollama не найден. Live-прогон с Vichr невозможен до запуска Ollama и загрузки модели. Логика сборки запроса и все параметры покрыты unit-тестами.
