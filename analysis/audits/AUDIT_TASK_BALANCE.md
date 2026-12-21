# Audit: Task Balance (staging/splits vs 203 pilot)

Дата: 2026-12-03  
Режим: только чтение исходных данных; отчёт сгенерирован по фактам.

## Источники

| Роль | Путь | Факт |
| --- | --- | --- |
| Staging splits | `C:\Users\diorl\AppData\Local\Temp\agentic-4b\staging\splits\{train,val,eval}.jsonl` | 417 строк, поля: `id, case_id, task, question, expected, source_doc_id, quote, status, needs_review, created_by` |
| Pilot 203 | `C:\Users\diorl\AppData\Local\Temp\agentic-4b\pilot\{train,val,eval,all}.jsonl` | 203 примера (train 141 / val 26 / eval 36), stats: `pilot/stats.json` |

## 1. Staging splits — counts по split/task

| task | train | val | eval | total | доля от staging |
| --- | ---: | ---: | ---: | ---: | ---: |
| amount | 54 | 15 | 17 | 86 | 20.62% |
| fact | 103 | 28 | 22 | 153 | 36.69% |
| link | 24 | 8 | 5 | 37 | 8.87% |
| negative | 54 | 9 | 12 | 75 | 17.99% |
| parties | 47 | 10 | 9 | 66 | 15.83% |
| **total** | **282** | **70** | **65** | **417** | **100.00%** |

Контрольные доли (staging): `negative` = 75/417 = **17.99%**, `link` = 37/417 = **8.87%**, `norm` = **0/417 = 0.00% (задача отсутствует)**.

## 2. Pilot 203 — counts по split/task (эталон сравнения)

| task | train | val | eval | total | доля от pilot |
| --- | ---: | ---: | ---: | ---: | ---: |
| amount | 13 | 2 | 4 | 19 | 9.36% |
| draft | 11 | 3 | 2 | 16 | 7.88% |
| fact | 72 | 12 | 12 | 96 | 47.29% |
| link | 3 | 0 | 3 | 6 | 2.96% |
| negative | 17 | 4 | 7 | 28 | 13.79% |
| norm | 16 | 2 | 4 | 22 | 10.84% |
| parties | 9 | 3 | 4 | 16 | 7.88% |
| **total** | **141** | **26** | **36** | **203** | **100.00%** |

Контрольные доли (pilot): `negative` = 28/203 = **13.79%** (`stats.json: negative_share=0.1379`), `link` = 6/203 = **2.96%**, `norm` = 22/203 = **10.84%**.

## 3. Сравнение staging vs pilot

| Метрика | Staging (417) | Pilot 203 | Δ (staging - pilot), п.п. | Комментарий |
| --- | ---: | ---: | ---: | --- |
| Всего примеров | 417 | 203 | +214 | Staging больше пилота в 2.05× |
| negative, доля | 17.99% (75) | 13.79% (28) | +4.20 | В staging негативов больше по доле |
| link, доля | 8.87% (37) | 2.96% (6) | +5.91 | В staging link существенно выше |
| norm, доля | 0.00% (0) | 10.84% (22) | -10.84 | В staging нет задачи `norm` |
| draft, доля | 0.00% (0) | 7.88% (16) | -7.88 | В staging нет задачи `draft` |
| fact, доля | 36.69% (153) | 47.29% (96) | -10.60 | Fact доминирует в pilot сильнее |
| amount, доля | 20.62% (86) | 9.36% (19) | +11.26 | В staging amount перекошен вверх |
| parties, доля | 15.83% (66) | 7.88% (16) | +7.95 | В staging parties выше |

### Баланс по split'ам (staging)

| split | total | negative | negative % | link | link % | norm | norm % |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| train | 282 | 54 | 19.15% | 24 | 8.51% | 0 | 0.00% |
| val | 70 | 9 | 12.86% | 8 | 11.43% | 0 | 0.00% |
| eval | 65 | 12 | 18.46% | 5 | 7.69% | 0 | 0.00% |

## 4. Вердикт

**WARN — баланс staging расходится с пилотом 203 и неполон по составу задач.**

Факты, определяющие вердикт:
- `norm` отсутствует в staging полностью (0 примеров), в pilot — 22 (10.84%).
- `draft` отсутствует в staging (0), в pilot — 16 (7.88%).
- `link` в staging завышен относительно pilot: 8.87% vs 2.96% (+5.91 п.п.).
- `negative` в staging выше pilot: 17.99% vs 13.79% (+4.20 п.п.), но присутствует во всех split'ах.
- Распределение staging смещено в сторону `amount/parties/link` и не воспроизводит профиль pilot 203.

Рекомендация (не выполнено, только чтение): перед использованием staging как замены/расширения pilot зафиксировать целевой профиль задач (включая `norm`/`draft` или осознанное исключение) и выровнять доли `negative/link/norm` под цель обучения/eval.
