# Kaggle: квота и артефакты (проверка 2026-12-03)

Проверка выполнена только чтением/отчётом. **Ничего не удалялось.**

## 1. Ядра (courtdraft / drtulu / eval / smoke)

Источник: `kaggle kernels list -m` (фильтр по courtdraft/drtulu/eval/smoke).

| Kernel | Статус | Last run (UTC, из list) | GPU-часы (оценка по логу) | Комментарий | Рекомендация |
|---|---:|---|---:|---|---|
| `orel1986/courtdraft-drtulu-qlora-smoke` | ERROR | 2026-12-03 00:42:11 | ~0.06 ч (~3.6 мин, wall-clock до OOM) | Smoke упал на `torch.OutOfMemoryError` при backward (~206s). Лог: `courtdraft-drtulu-qlora-smoke.log`. | Оставить как диагностический артефакт до фикса OOM; не перезапускать без изменения batch/seq/grad-accum. |
| `orel1986/courtdraft-drtulu-qlora` | COMPLETE | 2026-12-03 00:48:44 | **не подтверждено по логу** | Лог не скачан: Kaggle API таймаутил (`ListKernelSessionOutput`/connect timeout) при попытке `kernels output --file-pattern`. Статус COMPLETE подтверждён `kaggle kernels status`. | Оставить. При восстановлении сети скачать лог и уточнить фактический GPU-runtime. |
| `orel1986/courtdraft-drtulu-eval-base` | COMPLETE | 2026-12-03 08:22:55 | ~1.07 ч (~64.2 мин, 3849s до конца лога) | Eval base, 36 примеров, `fact_recall=0.034`, `refusal_on_negative=1.0`, `avg_steps=6.94`. Лог: `courtdraft-drtulu-eval-base.log`, результаты скачаны. | Оставить: актуальный базовый eval. |
| `orel1986/courtdraft-drtulu-eval-lora` | COMPLETE | 2026-12-03 08:22:46 | ~0.70 ч (~41.9 мин, 2517s до конца лога) | Eval LoRA, 36 примеров, `fact_recall=0.362`, `refusal_on_negative=0.0`, `avg_steps=3.42`, `hallucination_count_total=26`. Лог: `courtdraft-drtulu-eval-lora.log`, результаты скачаны. | Оставить: актуальный LoRA eval. |
| `orel1986/courtdraft-drtulu-debug` | (в списке) | 2026-12-03 06:06:31 | не оценивалось | Не запрашивался детально в этой проверке. | Проверить статус/нужность отдельно; кандидат на удаление после подтверждения. |

Прочие courtdraft-ядра (старые, из общего списка): `courtdraft-facts-qlora-1-5b`, `courtdraft-facts-eval-1-5b`, `courtdraft-eval-gpu`, embed/cpt/sft/golden-eval старые версии и т.д. — см. раздел 5.

## 2. Датасеты (поиск `courtdraft`)

Источник: `kaggle datasets list -m --search courtdraft`.

| Dataset | Размер | Last updated (UTC) | Downloads | Usability | Статус/роль | Рекомендация |
|---|---:|---|---:|---:|---|---|
| `orel1986/courtdraft-meno-lite-gguf` | 4,571,755,377 B (~4.26 GiB) | 2026-11-29 16:06:39 | 0 | 0.25 | GGUF модель для eval. | Оставить, если ещё используется для CPU/GPU eval; крупный, но ключевой. |
| `orel1986/courtdraft-vikhr7b-gguf` | 4,175,675,440 B (~3.89 GiB) | 2026-11-21 01:00:36 | 0 | 0.125 | Старый GGUF. | Кандидат на удаление после подтверждения, что не нужен. |
| `orel1986/courtdraft-ollama` | 1,965,190,400 B (~1.83 GiB) | 2026-11-29 16:29:55 | 0 | 0.25 | Ollama linux бинарь/библиотеки. | Оставить, если нужен offline GPU eval. |
| `orel1986/courtdraft-sft-facts-adapter` | 124,477,544 B (~118.7 MiB) | 2026-11-17 20:31:01 | 1 | 0.25 | Старый адаптер facts. | Можно оставить как артефакт; проверить, не заменён ли v1. |
| `orel1986/courtdraft-drtulu-eval-data` | 88,148,161 B (~84.1 MiB) | 2026-12-03 03:04:06 | 0 | 0.25 | Данные eval drtulu. | Оставить (актуальный eval). |
| `orel1986/courtdraft-drtulu-eval-bundle` | 88,148,667 B (~84.1 MiB) | 2026-12-03 06:05:59 | 0 | 0.25 | Bundle eval drtulu (используется eval base/lora). | Оставить (актуальный). |
| `orel1986/courtdraft-legal-cpt` | 19,560,987 B (~18.7 MiB) | 2026-11-16 00:05:51 | 1 | 0.5 | CPT корпус. | Оставить, если планируется CPT. |
| `orel1986/courtdraft-sft` | 3,341,544 B (~3.19 MiB) | 2026-11-05 20:07:43 | 0 | 0.25 | Старый SFT. | Кандидат на архив/удаление после сверки с актуальными SFT. |
| `orel1986/courtdraft-cpt-codes` | 3,096,601 B (~2.95 MiB) | 2026-11-21 00:43:49 | 0 | 0.125 | CPT codes. | Оставить при необходимости CPT. |
| `orel1986/courtdraft-corpus-rag-2026-11` | 1,293,300 B (~1.23 MiB) | 2026-11-28 06:09:37 | 0 | 0.5 | RAG корпус. | Оставить. |
| `orel1986/courtdraft-civil-corpus-2026-11` | 1,263,227 B (~1.20 MiB) | 2026-11-28 21:18:37 | 0 | 0.3125 | Civil codes корпус. | Оставить. |
| `orel1986/courtdraft-criminal-sft` | 1,257,990 B (~1.20 MiB) | 2026-11-27 05:47:33 | 0 | 0.625 | Criminal SFT. | Оставить. |
| `orel1986/courtdraft-eval-code` | 1,152,602 B (~1.10 MiB) | 2026-11-29 16:06:44 | 1 | 0.125 | Код eval для Kaggle. | Оставить, пока используется GPU eval. |
| `orel1986/courtdraft-testcases-37` | 531,292 B (~519 KiB) | 2026-11-21 22:54:44 | 0 | 0.25 | Тест-кейсы. | Оставить; проверить актуальность vs локальные кейсы. |
| `orel1986/courtdraft-sft-facts` | 209,987 B (~205 KiB) | 2026-11-17 18:37:54 | 0 | 0.25 | Старый facts SFT. | Кандидат на удаление/архив: есть `courtdraft-sft-facts-v1`. |
| `orel1986/courtdraft-drtulu-pilot` | 195,660 B (~191 KiB) | 2026-12-03 00:47:39 | 0 | 0.25 | Pilot dataset для drtulu smoke/full. | Оставить (актуальный). |
| `orel1986/courtdraft-sft-facts-v1` | 187,317 B (~183 KiB) | 2026-12-01 07:40:12 | 0 | 0.25 | Очищенный facts SFT v1. | Оставить. |
| `orel1986/courtdraft-sft-claims-code` | 89,234 B (~87 KiB) | 2026-11-21 17:40:09 | 0 | 0.25 | Claims SFT code. | Оставить при необходимости. |
| `orel1986/courtdraft-sft-claims-real` | 87,607 B (~86 KiB) | 2026-11-21 17:38:48 | 0 | 0.25 | Claims SFT real. | Оставить при необходимости. |
| `orel1986/courtdraft-sft-eval-code` | 2,425 B (~2.4 KiB) | 2026-11-22 05:15:51 | 0 | 0.125 | Маленький eval code. | Можно удалить после подтверждения, что заменён. |

## 3. Оценка GPU-часы по логам

### Факты из логов

| Ресурс | Лог | Наблюдаемый wall-clock | Оценка GPU-часы | Примечание |
|---|---|---:|---:|---|
| `kaggle_smoke_out_v3` / `courtdraft-drtulu-qlora-smoke` | `courtdraft-drtulu-qlora-smoke.log` | ~216s до завершения лога; OOM на ~206s | ~0.06 GPU-ч | Не успешный прогон; GPU всё равно занята до падения/завершения. |
| `kaggle_full_out_v3` / `courtdraft-drtulu-qlora` | **не получен** (таймаут Kaggle API) | неизвестно | **неизвестно** | Статус COMPLETE. Нужен повторный `kaggle kernels output ... --file-pattern "*.log"` при доступном API. |
| `eval_out_*_v4` / `courtdraft-drtulu-eval-base` | `courtdraft-drtulu-eval-base.log` | ~3849s | ~1.07 GPU-ч | Включает pip install, загрузку модели, inference eval, nbconvert. |
| `eval_out_*_v4` / `courtdraft-drtulu-eval-lora` | `courtdraft-drtulu-eval-lora.log` | ~2517s | ~0.70 GPU-ч | Аналогично; быстрее base (меньше avg_steps/другой режим). |

**Подтверждённая сумма по скачанным логам:** ~1.83 GPU-ч (smoke + eval base + eval lora).  
**Полная сумма по четырём названным прогонам:** неизвестна без лога full.

## 4. Остаток недельной квоты T4

- Kaggle free tier обычно даёт **~30 GPU-ч/неделю** (T4/P100 pool; фактический лимит зависит от аккаунта/типа GPU и политики Kaggle).
- Подтверждённо израсходовано по скачанным логам в этой выборке: **~1.83 ч**.
- Если учитывать только эти 4 прогона и считать full неизвестным, безопасная оценка остатка: **<= ~28.17 ч**, но **реальный остаток может быть меньше**, потому что:
  - `kaggle_full_out_v3` не учтён;
  - другие Kaggle GPU-сессии на аккаунте за неделю не учитывались этой проверкой;
  - Kaggle считает квоту по использованию GPU-сессий, а не по нашим локальным именам логов.

**Рекомендация:** для точного остатка смотреть Kaggle account/quota в UI/API аккаунта; этот отчёт даёт только нижнюю оценку расхода по доступным логам.

## 5. Что можно удалить/оставить (без действий)

| Ресурс | Размер/часы | Статус | Рекомендация | Риск |
|---|---|---|---|---|
| Старые debug/probe/embed kernels (`courtdraft-input-probe`, `courtdraft-cpu-probe`, `embed-cpu-v2/v3`, `embed-civil*`, старые CPT/SFT/golden-eval версии) | GPU-ч неизвестно | старые/заменённые | Кандидаты на удаление после проверки, что артефакты не нужны. | Низкий/средний: потеря истории воспроизведения. |
| `courtdraft-drtulu-debug` | неизвестно | недавний debug | Удалить после фиксации выводов в docs/issue. | Средний: может понадобиться для воспроизведения. |
| `courtdraft-drtulu-qlora-smoke` (ERROR) | ~0.06 ч | ERROR, OOM | Пока оставить; удалить/заменить после успешного smoke. | Низкий. |
| `courtdraft-drtulu-qlora` (COMPLETE) | неизвестно | COMPLETE | Оставить. | Средний при удалении: потеря полного прогона. |
| `courtdraft-drtulu-eval-base/lora` | ~1.07/+0.70 ч | COMPLETE | Оставить как актуальные eval. | Высокий при удалении: потеря последних метрик. |
| Датасеты `*-eval-bundle`, `*-eval-data`, `*-pilot`, `*-sft-facts-v1` | 84–191 MiB / 183 KiB | актуальные | Оставить. | Высокий. |
| `courtdraft-vikhr7b-gguf` | 3.89 GiB | старый | Кандидат на удаление после подтверждения замены. | Средний: большой объём, но может понадобиться. |
| `courtdraft-meno-lite-gguf`, `courtdraft-ollama` | 4.26 + 1.83 GiB | используемые ранее | Оставить, если планируются GPU eval/offline Ollama. | Средний/высокий. |
| `courtdraft-sft-facts` (старый) | 205 KiB | заменён v1 | Кандидат на удаление после проверки ссылок. | Низкий. |
| Промежуточные/дублирующие малые датасеты | <5 MiB | смешанные | Удалять только после проверки зависимостей ядер. | Низкий. |

## 6. Источники и ограничения

- Kaggle CLI: `kernels list -m`, `kernels status`, `kernels output`, `datasets list -m --search courtdraft`.
- Локальные логи/результаты, скачанные во временную папку:
  - `C:\Users\diorl\AppData\Local\Temp\opencode\kaggle-quota-check\smoke\courtdraft-drtulu-qlora-smoke.log`
  - `C:\Users\diorl\AppData\Local\Temp\opencode\kaggle-quota-check\eval_base\courtdraft-drtulu-eval-base.log`
  - `C:\Users\diorl\AppData\Local\Temp\opencode\kaggle-quota-check\eval_base\results.json`
  - `C:\Users\diorl\AppData\Local\Temp\opencode\kaggle-quota-check\eval_lora\courtdraft-drtulu-eval-lora.log`
  - `C:\Users\diorl\AppData\Local\Temp\opencode\kaggle-quota-check\eval_lora\results.json`
- Ограничения: лог `kaggle_full_out_v3` не скачан из-за таймаута Kaggle API; точный недельный остаток квоты по аккаунту не получен через CLI в этой проверке; wall-clock по логу ≈ верхняя оценка GPU-сессии, не точный биллинг Kaggle.
