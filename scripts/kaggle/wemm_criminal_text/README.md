# WeMM 0.9B — донастройка под русский уголовный текстовый поиск (Kaggle)

Цель: **маленькая донастройка** `tencent/WeMM-Embedding-Omni-0.9B` под русский уголовный/процессуальный текстовый retrieval (не полное обучение, не мультимодальная донастройка).

## Что нужно заранее

- Kaggle Notebook с GPU (T4 16 GB достаточно для LoRA на 0.9B).
- Датасет с обучающими парами (JSONL), **без ПДн**.
- Базовый eval-набор (отложенный).

## Формат данных

`train.jsonl` / `eval.jsonl`, одна запись на строку:

```json
{"query": "какой срок обжалования приговора", "positive": "Приговор суда первой инстанции может быть обжалован...", "negative": "необязательный негатив"}
```

Минимум: `query`, `positive`. `negative` опционален; без него используются in-batch negatives.

## Файлы

- `build_pairs.py` — собирает пары из JSONL корпуса (нормы/акты) в простой формат.
- `train_lora.py` — LoRA-донастройка (contrastive, in-batch negatives).
- `eval_retrieval.py` — baseline/after метрики Recall@k, MRR.
- `requirements.txt` — зависимости для Kaggle.
- `kaggle_kernel/run_kernel.py` — скрипт для Kaggle Kernel (smoke-run / обучение).
- `kaggle_kernel/kernel-metadata.json` — метаданные kernel для Kaggle CLI.

## Запуск на Kaggle

1. Создать Notebook, включить GPU.
2. Залить папку как Dataset или скопировать файлы.
3. Установить зависимости:

```bash
pip install -r requirements.txt
```

4. Подготовить пары:

```bash
python build_pairs.py --input /kaggle/input/your-corpus/laws.jsonl --out /kaggle/working/train.jsonl --eval-out /kaggle/working/eval.jsonl
```

5. Запустить обучение:

```bash
python train_lora.py \
  --model tencent/WeMM-Embedding-Omni-0.9B \
  --train /kaggle/working/train.jsonl \
  --eval /kaggle/working/eval.jsonl \
  --output /kaggle/working/wemm-0.9b-ru-criminal-lora \
  --batch-size 4 --grad-accum 8 --epochs 1 --lr 2e-4 --max-len 512
```

6. Оценить:

```bash
python eval_retrieval.py --model tencent/WeMM-Embedding-Omni-0.9B --adapter /kaggle/working/wemm-0.9b-ru-criminal-lora --data /kaggle/working/eval.jsonl
```

## Запуск через Kaggle CLI

**Фактический статус:** kernel уже создан — `orel1986/wemm-09b-ru-criminal-lora` (приватный, GPU включён, интернет включён). Ссылка: https://www.kaggle.com/code/orel1986/wemm-09b-ru-criminal-lora

### Авторизация

Токен Kaggle кладётся в `~/.kaggle/access_token` (Windows: `%USERPROFILE%\.kaggle\access_token`) или задаётся через переменную окружения `KAGGLE_API_TOKEN`. Токен в репозиторий не коммитить.

### Команды (из папки `kaggle_kernel`)

```bash
# отправить/обновить kernel
kaggle kernels push -p .

# проверить статус
kaggle kernels status orel1986/wemm-09b-ru-criminal-lora

# скачать вывод/логи
kaggle kernels output orel1986/wemm-09b-ru-criminal-lora -p <dir>
```

### Что делает kernel по умолчанию

Если в `/kaggle/input/criminal-law-text-pairs/` нет `train.jsonl` и `eval.jsonl`, `run_kernel.py` генерирует синтетический набор **без ПДн** (12 пар: 10 train / 2 eval), затем:

1. считает baseline-метрики (`eval_retrieval.py`);
2. обучает LoRA-адаптер (`train_lora.py`);
3. считает метрики после обучения.

Результат (адаптер) сохраняется в `/kaggle/working/wemm-0.9b-ru-criminal-lora`.

### Подключение реальных данных

1. Загрузить Kaggle Dataset с файлами `train.jsonl` и `eval.jsonl` (формат как выше, без ПДн).
2. Подключить dataset к kernel.
3. Задать переменную окружения `DATA_DIR=/kaggle/input/<dataset>` (имя папки датасета на Kaggle).

### Известная проблема (v1)

В первой версии kernel падал на `pip install -r requirements.txt`, потому что `requirements.txt` не попадает в контекст kernel. В v2 зависимости ставятся списком прямо в `run_kernel.py`.

### Ограничения запуска

- Только текст, без ПДн/материалов реальных дел.
- Обучение: 0.9B LoRA на T4 (smoke-run / маленькая донастройка).
- Результат — адаптер в `/kaggle/working/wemm-0.9b-ru-criminal-lora`; перед использованием сравнить с baseline.

## Ограничения

- Только текст. Аудио/видео не дообучаем в этом MVP.
- Не класть ПДн/материалы реальных дел в Kaggle.
- Перед использованием сравнить с baseline; если хуже — не выкатывать.
- Лицензия/источник обучающих данных должны быть проверены.
