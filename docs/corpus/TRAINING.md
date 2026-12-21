# Дообучение Vikhr-7B на корпусе CourtDraft AI

## Что подготовлено

- `backend/scripts/build_corpus_rag.py` — индекс RAG из корпуса;
- `backend/scripts/build_sft_dataset.py` — SFT-выборка из корпуса;
- `kaggle/vikhr7b_sft.ipynb` — ноутбук LoRA-дообучения на Kaggle.

Текущая выборка: `artifacts/sft/vikhr7b_train.jsonl`, 786 пар.

**Важное про качество:** 777 статей и 9 решений — очень маленькая база для 7B.
Обученная модель годится как эксперимент, а не как готовый помощник судьи.
После запуска нужна оценка на контрольных вопросах и сверка с источником.

## Источники и ограничения

- УК/УПК — официальный портал `actual.pravo.gov.ru`, тексты законов не
  охраняются авторским правом (ст. 1259 ГК РФ).
- Практика — 9 обезличенных решений из папки пользователя; основание
  использования в манифесте корпуса помечено **непроверенным**.
  Повторная проверка детектора PII нашла 0 остаточных совпадений.
- Карточка `Vikhrmodels/Vikhr-7b-0.2` на Hugging Face не содержит лицензии.
  Подтвердите право на дообучение модели самостоятельно, прежде чем
  публиковать или применять результат.

Ответы в SFT-выборке — дословные выдержки из корпуса. Модель не учится
выдумывать нормы или факты; это не отменяет проверку человеком.

## Как запустить на Kaggle

1. Загрузите `artifacts/sft/vikhr7b_train.jsonl` как Kaggle Dataset
   (например, `courtdraft-sft`).
2. Создайте новый Kaggle Notebook, добавьте этот датасет и ноутбук
   `kaggle/vikhr7b_sft.ipynb`.
3. В настройках включите **Accelerator → GPU T4 ×2** (P100 тоже подойдёт).
4. При необходимости задайте переменные окружения `CORPUS_DATA` и `BASE_MODEL`.
   Токены Kaggle не вставляйте в ноутбук и не присылайте в чат — они
   подтягиваются из `~/.kaggle/kaggle.json` внутри Kaggle.
5. Запустите все ячейки. Адаптер сохранится в `/kaggle/working/vikhr7b-lora`.

## RAG-индекс локально

```powershell
cd backend
$env:QDRANT_MODE='local'
$env:QDRANT_PATH='D:\courtdraft-ai-t1079\artifacts\qdrant\criminal'
C:\Pomoshnik-v-sude\runtime\python\python.exe scripts\build_corpus_rag.py `
  --corpus ..\artifacts\corpus\official-unverified `
  --out ..\artifacts\rag\official-index.json --provider hash --verify 10
```

Провайдер `hash` работает без модели, но **не семантический**: проверка
цитирования на 10 статьях дала 3 попадания. Для настоящего качества
поднимите bge-m3 через Ollama и запустите с `--provider local`.

## Фактический запуск 27.11.2026

- Приватный датасет: `https://www.kaggle.com/datasets/orel1986/courtdraft-criminal-sft`
- Ноутбук: `https://www.kaggle.com/code/orel1986/courtdraft-vikhr-7b-lora-sft`
- Актуальный путь данных внутри Kaggle:
  `/kaggle/input/datasets/orel1986/courtdraft-criminal-sft/vikhr7b_train.jsonl`
  (новый формат монтирования: `/kaggle/input/datasets/<owner>/<slug>/`).
- JSONL загружен через PowerShell с BOM, поэтому ноутбук читает его как
  `utf-8-sig` — иначе `json.loads` падает на первом символе.
- Статус и логи: `kaggle kernels status <slug>`, `kaggle kernels output <slug> -p <dir>`.

**Результат запуска:** `KernelWorkerStatus.COMPLETE`. Адаптер скачан в
`artifacts/kaggle/final/vikhr7b-lora/` (67 МБ), манифест с хэшами —
`artifacts/kaggle/final/manifest.json`.

LoRA обучено: 16 777 216 trainable из 6 986 665 984 параметров (0,24%).
Демонстрационный вывод в логе — это дословные обрывки ст. 105 УК РФ, а не
проверенный ответ. **Это не оценка качества**: модель надо прогонять на
контрольных вопросах и сверять с RAG-источниками до какого-либо применения.

Токен Kaggle, который был показан в чате, считайте скомпрометированным и
перегенерируйте после завершения задания.

## Проблемы с доступом

`kaggle datasets list` может работать и без авторизации — это публичный
список. Для загрузки датасета и запуска kernel нужна авторизация:
выполните `kaggle auth login` или положите токен в `~/.kaggle/access_token`
(переменная `KAGGLE_API_TOKEN`). Токен не присылайте в чат.

Если `api.kaggle.com` не отвечает, проверьте сеть/прокси на этой машине;
без доступа к API запуск ноутбука невозможен.

## Что делать после обучения

- прогнать тесты криминального контура и A25;
- проверить, что модель не выдумывает статьи и даты (numeric/date guard);
- сравнить ответы с RAG-поиском по источникам;
- только после этого говорить о качестве.
