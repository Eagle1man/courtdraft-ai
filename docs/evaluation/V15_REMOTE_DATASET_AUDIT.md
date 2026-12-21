# V15 Remote Dataset Audit

Дата проверки: 2026-12-07 (основной снимок); повторная сверка под прогон v6 — 2026-12-08 (раздел в конце документа).

Цель: подтвердить, что на Kaggle лежит исправленный V15 bundle (а не локальный staging/старый вариант), без публикации и без изменения кода.

## Источник и команда

- Kaggle dataset: `orel1986/courtdraft-drtulu-eval-bundle`
- Команда скачивания:
  ```powershell
  kaggle datasets download -d orel1986/courtdraft-drtulu-eval-bundle -p C:\Users\diorl\AppData\Local\Temp\v15_remote --unzip
  ```
- Локальный эталон: `artifacts\kaggle\v15_bundle`
- Удалённая копия для сверки: `C:\Users\diorl\AppData\Local\Temp\v15_remote` (только чтение/скачивание; в репозиторий не копировалось)

## Итог

**Вердикт: СОВПАДАЕТ (по содержимому бандла).**

Все файлы датасета, присутствующие в Kaggle-выгрузке, побайтно совпадают по размеру с локальным staging; ключевые файлы совпадают по SHA256. Единственное расхождение — локальный `dataset-metadata.json` отсутствует в распакованной выгрузке Kaggle (метаданные загрузки, не часть содержимого eval/adapter/pilot).

## Контрольные проверки (удалённая копия)

> Исторический снимок до расширения набора: 34 записи / 2 draft. Актуальная сверка —
> раздел «Повторная сверка: версия датасета под прогон v6 (2026-12-08)» в конце документа
> (41 запись / 9 draft).

- Файлов локально: 66; удалённо (после unzip): 65.
- `eval/v15_variants.py`: содержит `V15Variant` = True; содержит `Не переноси их в ответ` = True.
- `pilot_drtulu/eval.jsonl`: записей = 34; draft-записей (с маркером материалов) = 2.
  - `lora-case-044-draft-06` (case `lora-case-044`): `Ты готовишь ПРОЕКТ`=True, `Верни частичный проект`=True, маркер `МАТЕРИАЛЫ ДЕЛА (получены инструментами, используй дословно)`=True, `9 918 руб. 68 коп.`=True, `11 812 руб. 23 коп.`=False.
  - `lora-case-045-draft-06` (case `lora-case-045`): `Ты готовишь ПРОЕКТ`=True, `Верни частичный проект`=True, маркер `МАТЕРИАЛЫ ДЕЛА (получены инструментами, используй дословно)`=True, `9 918 руб. 68 коп.`=False, `11 812 руб. 23 коп.`=True.
- Артефакты прошлого прогона (`results.json`, `results.md`, `results_details.jsonl`, `v15_summary.json`): НЕ найдены.

## SHA256 ключевых файлов

| Файл | Локальный размер | Удалённый размер | SHA256 локально | SHA256 удалённо | Совпадает |
|---|---:|---:|---|---|:---:|
| `adapter\adapter_model.safetensors` | 95198680 | 95198680 | `4c25c709c7665690d9498eec4c1119d29005dd29efa46aff03081709827b29f1` | `4c25c709c7665690d9498eec4c1119d29005dd29efa46aff03081709827b29f1` | да |
| `eval\v15_variants.py` | 20126 | 20126 | `fdfbb273cb07de77c33eeaef45ea0704a2aa71f95900ac074a9b623d7b92e095` | `fdfbb273cb07de77c33eeaef45ea0704a2aa71f95900ac074a9b623d7b92e095` | да |
| `pilot_drtulu\eval.jsonl` | 281260 | 281260 | `d6ab24f0c4bac01df4d2271e8f510cd435c622101e51835882a7021f5668407f` | `d6ab24f0c4bac01df4d2271e8f510cd435c622101e51835882a7021f5668407f` | да |

## Таблица файлов (локально vs удалённо)

| Файл | Локально (байт) | Удалённо (байт) | Совпадает |
|---|---:|---:|:---:|
| `adapter\README.md` | 5192 | 5192 | да |
| `adapter\adapter_config.json` | 1229 | 1229 | да |
| `adapter\adapter_model.safetensors` | 95198680 | 95198680 | да |
| `adapter\chat_template.jinja` | 7756 | 7756 | да |
| `dataset-metadata.json` | 163 | — | НЕТ |
| `eval\drtulu_parser.py` | 3582 | 3582 | да |
| `eval\eval_drtulu.py` | 33640 | 33640 | да |
| `eval\kaggle_eval.py` | 9242 | 9242 | да |
| `eval\metrics.py` | 13256 | 13256 | да |
| `eval\metrics_v15.py` | 24404 | 24404 | да |
| `eval\norm_corpus.py` | 6365 | 6365 | да |
| `eval\real_generator.py` | 29102 | 29102 | да |
| `eval\v15_variants.py` | 20126 | 20126 | да |
| `eval\webterminal.py` | 9678 | 9678 | да |
| `pilot\cases\demo-real-09.json` | 17762 | 17762 | да |
| `pilot\cases\docx-72a3ed02.json` | 28711 | 28711 | да |
| `pilot\cases\gold-case-03-204-2025.json` | 40864 | 40864 | да |
| `pilot\cases\gold-case-2-101-2025.json` | 92901 | 92901 | да |
| `pilot\cases\gold-case-2-1336-12.json` | 47875 | 47875 | да |
| `pilot\cases\gold-case-2-456-2025.json` | 66928 | 66928 | да |
| `pilot\cases\lora-case-001.json` | 10125 | 10125 | да |
| `pilot\cases\lora-case-002.json` | 11004 | 11004 | да |
| `pilot\cases\lora-case-003.json` | 6840 | 6840 | да |
| `pilot\cases\lora-case-004.json` | 6483 | 6483 | да |
| `pilot\cases\lora-case-005.json` | 9697 | 9697 | да |
| `pilot\cases\lora-case-006.json` | 9181 | 9181 | да |
| `pilot\cases\lora-case-007.json` | 9890 | 9890 | да |
| `pilot\cases\lora-case-008.json` | 11314 | 11314 | да |
| `pilot\cases\lora-case-009.json` | 10439 | 10439 | да |
| `pilot\cases\lora-case-010.json` | 7975 | 7975 | да |
| `pilot\cases\lora-case-011.json` | 8861 | 8861 | да |
| `pilot\cases\lora-case-012.json` | 8728 | 8728 | да |
| `pilot\cases\lora-case-013.json` | 11468 | 11468 | да |
| `pilot\cases\lora-case-014.json` | 11038 | 11038 | да |
| `pilot\cases\lora-case-015.json` | 8398 | 8398 | да |
| `pilot\cases\lora-case-016.json` | 11568 | 11568 | да |
| `pilot\cases\lora-case-017.json` | 8572 | 8572 | да |
| `pilot\cases\lora-case-018.json` | 9835 | 9835 | да |
| `pilot\cases\lora-case-019.json` | 11083 | 11083 | да |
| `pilot\cases\lora-case-020.json` | 13251 | 13251 | да |
| `pilot\cases\lora-case-021.json` | 11038 | 11038 | да |
| `pilot\cases\lora-case-022.json` | 10870 | 10870 | да |
| `pilot\cases\lora-case-023.json` | 10640 | 10640 | да |
| `pilot\cases\lora-case-024.json` | 9151 | 9151 | да |
| `pilot\cases\lora-case-025.json` | 10345 | 10345 | да |
| `pilot\cases\lora-case-026.json` | 9978 | 9978 | да |
| `pilot\cases\lora-case-027.json` | 10545 | 10545 | да |
| `pilot\cases\lora-case-028.json` | 11312 | 11312 | да |
| `pilot\cases\lora-case-029.json` | 12193 | 12193 | да |
| `pilot\cases\lora-case-030.json` | 11207 | 11207 | да |
| `pilot\cases\lora-case-031.json` | 11484 | 11484 | да |
| `pilot\cases\lora-case-032.json` | 13077 | 13077 | да |
| `pilot\cases\lora-case-033.json` | 9246 | 9246 | да |
| `pilot\cases\lora-case-034.json` | 9027 | 9027 | да |
| `pilot\cases\lora-case-035.json` | 9281 | 9281 | да |
| `pilot\cases\lora-case-037.json` | 9426 | 9426 | да |
| `pilot\cases\lora-case-038.json` | 9733 | 9733 | да |
| `pilot\cases\lora-case-039.json` | 11241 | 11241 | да |
| `pilot\cases\lora-case-040.json` | 7627 | 7627 | да |
| `pilot\cases\lora-case-041.json` | 9777 | 9777 | да |
| `pilot\cases\lora-case-042.json` | 9832 | 9832 | да |
| `pilot\cases\lora-case-043.json` | 9113 | 9113 | да |
| `pilot\cases\lora-case-044.json` | 10472 | 10472 | да |
| `pilot\cases\lora-case-045.json` | 9543 | 9543 | да |
| `pilot\norms\norms.jsonl` | 6664687 | 6664687 | да |
| `pilot_drtulu\eval.jsonl` | 281260 | 281260 | да |

## Расхождения

- `dataset-metadata.json`: присутствует только локально (163 байта), в распакованной Kaggle-выгрузке отсутствует. Это файл метаданных Kaggle-датасета (используется при `kaggle datasets version/create`), не входит в содержимое `eval/`, `adapter/`, `pilot/`, `pilot_drtulu/` и не влияет на прогон.

## Примечания

- Проверка выполнена только чтением/скачиванием; публикация на Kaggle не выполнялась, код и git не менялись.
- Для кириллических фрагментов `eval.jsonl` использовалась проверка через Python (UTF-8), чтобы избежать искажений PowerShell-вывода.
- Подтверждённые дословные key_facts-предложения в draft-записях удалённой копии: case-044 содержит сумму `9 918 руб. 68 коп.` (и не содержит `11 812 руб. 23 коп.`); case-045 содержит сумму `11 812 руб. 23 коп.` (и не содержит `9 918 руб. 68 коп.`).

## Повторная сверка: версия датасета под прогон v6 (2026-12-08)

После правки draft-промпта датасет загружен заново и скачан с Kaggle для
сверки с локальным бандлом.

- pilot_drtulu/eval.jsonl: SHA256 2cbb4d34721370f9... совпадает с локальным.
- eval/v15_variants.py: SHA256 dfbb273cb07de77... совпадает с overlay.
- Записей 41, draft 9, split = eval (5) + val (4).
- Новая формулировка USER_ADDENDUM (что именно просит истец, позиции сторон
  из протокола) присутствует во всех 9 draft-записях удалённой копии.
- dataset-metadata.json в выгрузку не входит (как и раньше); приватность
  задаётся при загрузке через isPrivate: true.
