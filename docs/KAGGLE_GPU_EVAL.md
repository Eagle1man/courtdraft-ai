# GPU-прогон оценки на Kaggle

ВМ `100.106.122.50` считает на CPU: `nvidia-smi` там отсутствует, Ollama держит
7,6B-модель целиком в памяти (`size_vram=0`). Один вызов занимает десятки
секунд, полный A/B — десятки минут. Для быстрых прогонов используется
бесплатный Kaggle GPU: в прогоне 29.11.2026 выдали **две Tesla T4 по
15 360 MiB** (драйвер 580.178.04, CUDA 13.0). Ollama занимает одну карту,
вторая простаивает.

## Что лежит в Kaggle

| Датасет | Что внутри | Размер |
|---|---|---|
| `orel1986/courtdraft-meno-lite-gguf` | `Q4_K_M.gguf` — та же модель, что на ВМ | 4,3 ГБ |
| `orel1986/courtdraft-eval-code` | `backend/app` + `backend/scripts` без данных | 1,1 МБ (zip) |
| `orel1986/courtdraft-ollama` | `ollama-linux-amd64.tgz` — бинарь и библиотеки Ollama | 1,83 ГБ |

Все датасеты **приватные**. Модель и код в публичный доступ не попадают.

Ядро `orel1986/courtdraft-eval-gpu` (script, GPU T4, интернет включён):

1. берёт Ollama из датасета: готовое дерево `bin/ollama` либо архив
   `ollama-linux-amd64.tgz`, который распаковывает в `/tmp/courtdraft-kaggle`;
2. только если в датасете ничего нет — скачивает `ollama-linux-amd64.tar.zst`
   из GitHub Releases (актуальное имя ассета; `.tgz` из релиза убран);
3. поднимает `ollama serve` на `127.0.0.1:11434`;
4. собирает `meno-lite-q4` из GGUF (`ollama create`, `num_ctx 4096` —
   как на ВМ);
5. печатает `/api/ps`, чтобы видеть `size_vram` (доказательство, что модель
   на GPU, а не на CPU);
6. распаковывает код и запускает:
   - `eval_prompt_variants.py --per-profile 12 --variants current,pick`;
   - `eval_local_models.py --per-profile 12`.
7. складывает `summary.json`, `eval_variants.txt`, `eval_local.txt`,
   `local_models.json`, `ollama.log` в `/kaggle/working`.

Бинарь и блобы модели лежат в `/tmp/courtdraft-kaggle`, а не в
`/kaggle/working`: иначе они добавляют к архиву output несколько гигабайт,
и скачивать отчёты приходится вместе с моделью. В прогоне 29.11 output
занял 5,3 МБ.

## Прогон 29.11.2026

| Параметр | Значение |
|---|---|
| GPU | 2× Tesla T4, 15 360 MiB, драйвер 580.178.04, CUDA 13.0 |
| Ollama | 0.40.19 из `courtdraft-ollama`, без сети |
| Модель | `meno-lite-q4`, qwen2, 7.6B, Q4_K_M, 4,3 ГБ |
| `size_vram` | 4 735 075 613 Б = полный размер модели |
| Слои на GPU | 29/29, `CUDA0 model buffer` 4148,71 MiB, KV-кэш 224 MiB |
| `current` | 35/84 quote-gate (41,7%), кейсов с цитатой 13/24 |
| `pick` | 111/111 quote-gate (100,0%), кейсов с цитатой 24/24 |
| `eval_local_models` | 0/72 quote-gate (0,0%) |
| A/B, 24 кейса | 243,5 с |
| базовый замер, 24 кейса | 128,7 с |
| всего | 10 мин 29 с |

`eval_local_models` даёт 0/72 — это результат гейта, а не сбой запуска:
все 24 кейса вернули по 3 тезиса (`claims=72`), но ни один не прошёл
проверку `thesis ⊑ quote ⊑ источник`. Его user-промпт («Верни не более
3 тезисов») не требует дословности, в отличие от `current` в A/B, который
просит дословные выдержки и даёт 41,7%. Режим `pick` — единственный,
который проходит гейт на всех 24 кейсах.

## Запуск

Токен Kaggle — только в `~/.kaggle/access_token` (права `600`), в git и логи
не попадает. Ядро и упаковщик лежат в `scripts/kaggle/gpu_eval/`:
`run.py`, `kernel-metadata.json`, `package.py`.

```bash
# 1. код-датасет из текущего дерева backend
python scripts/kaggle/gpu_eval/package.py --out artifacts/kaggle
kaggle datasets create -p artifacts/kaggle/code --dir-mode zip

# при повторной отправке без создания нового датасета:
kaggle datasets version -p artifacts/kaggle/code -m "обновление кода"

# 2. ядро
kaggle kernels push -p scripts/kaggle/gpu_eval
kaggle kernels status orel1986/courtdraft-eval-gpu

# 3. результат
kaggle kernels output orel1986/courtdraft-eval-gpu -p artifacts/kaggle/out
```

GGUF меняется редко: при обновлении модели нужен
`kaggle datasets version -p kaggle-datasets/meno-lite -m "..."`.
Датасет Ollama обновляется так же: `kaggle datasets version -p <каталог>`.

## Ограничения и грабли Kaggle

- **Две одновременные GPU-сессии на аккаунт.** Если занято, push падает с
  `Maximum batch GPU session count of 2 reached` — нужно дождаться
  завершения чужой сессии или закрыть открытый ноутбук.
- **Датасет должен быть готов до push.** Сразу после загрузки 4 ГБ Kaggle
  ещё несколько минут обрабатывает архив и отвечает `403 Forbidden` на
  `datasets metadata`. Если приложить датасет в этот момент, ядро
  запустится без него. Готовность проверяется
  `kaggle datasets files <owner>/<dataset>`.
- **Ассеты Ollama переименовываются.** `https://ollama.com/download/...`
  из Kaggle отдаёт 404, а `releases/latest/download/ollama-linux-amd64.tgz`
  — тоже 404: в релизах теперь `ollama-linux-amd64.tar.zst`. Поэтому
  основной путь — датасет, сеть только запасной.
- **`tar --zstd` не гарантирован.** В образе Kaggle может не быть внешнего
  `zstd`; тогда ядро ставит `zstandard` через pip и распаковывает потоком
  через `tarfile`. Проверять `tar --zstd` заранее не нужно — код сначала
  пробует tar и откатывается на Python.
- **Kaggle сам распаковывает датасет кода.** `--dir-mode zip` снимает
  внешний zip, после чего в `/kaggle/input` лежит готовое дерево
  `backend/app` + `backend/scripts`, а не `courtdraft-backend.tar.gz`.
  `stage_code()` поддерживает оба вида. Архив Ollama при этом остаётся
  одним `.tgz` — его распаковывает ядро.
- **Повторный push, пока версия в очереди, заменяет запуск.** В прогоне
  29.11 версия 3 осталась в `QUEUED`, после push версии 4 стартовала именно
  она (по `started_at` и по путям `/tmp` в `summary.json`).
- **T4 16 ГБ** хватает на 7,6B Q4 с `num_ctx 4096`: модель + KV-кэш занимают
  около 4,4 ГиБ. Контекст больше увеличивает KV-кэш и замедляет прогон.
- GPU Kaggle — T4: числа могут немного отличаться от CPU-ВМ из-за
  особенностей ядер, но сравнение режимов (`current` против `pick`) на
  одном железе остаётся корректным.

## Зачем это нужно

Замер на CPU-ВМ: `current` 14/29 (48,3%), `pick` 63/63 (100%). Повторить
такой прогон после каждой правки промпта на CPU — почти час. На T4 те же
24 кейса (A/B плюс базовый замер) заняли 10 мин 29 с, поэтому проверка
гипотез перестаёт быть узким местом.
