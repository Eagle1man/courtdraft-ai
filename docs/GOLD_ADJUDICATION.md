# Аджудикация human-gold по уголовному дефекту

Этот документ описывает процедуру ручной разметки 10 ожидаемых дефектов уголовного
кейса (`case-1-247-2026`) и выдачи канонического артефакта `human-gold.json`.

Цель — не генерировать вердикт, а зафиксировать контролируемое решение человека:
вердикт по каждому дефекту с комментариями/следом, чтобы система не делала
юридические выводы.

## Что считается входом

- `analysis/CRIMINAL_GOLD_REVIEW.md` — таблица для ручной разметки (10 дефектов).
- Экспорт gold-site (`task=defects`) в JSON.
- Эталонный набор дефектов: `data/criminal_bench/case-1-247-2026/expected.json`
  (канонический список из десяти дефектов; ID из экспорта).

## Два способа разметки

### Вариант A: через gold-site

1. Откройте gold-site и выберите дефекты для кейса `case-1-247-2026`.
2. Для каждого дефекта выберите вердикт:
   - `ДА` — дефект подтверждён;
   - `НЕТ` — дефекта нет / замечание неверно;
   - `УТОЧНИТЬ` — нужен контекст и уточнение формулировки (недостаточно данных).
3. Нажмите `Скачать JSON` и сохраните файл.

Экспорт содержит `answers[]` с `item_id`, `verdict`, `comment`, метаданными
ревьюера и меткой готовности (`annotator`). Используйте экспорт как вход для
скрипта.

### Вариант B: через Markdown

1. Откройте `analysis/CRIMINAL_GOLD_REVIEW.md`.
2. В колонке `Ваш вердикт` заполните для каждой строки одно из значений:
   `ДА`, `НЕТ` или `УТОЧНИТЬ: <что уточнить>`.
3. Передайте заполненный файл в `gold_adjudicate.py` через `--review-md`.

Важно: меняйте `CRIMINAL_GOLD_REVIEW.md` по минимально необходимому.

## Команды

Запуск из `backend/` (или с указанием путей):

```powershell
cd D:\courtdraft-ai-t1079\backend

# Импорт экспорта gold-site в файл human-gold
D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\gold_adjudicate.py import `
  --export ..\path\to\gold-defects-export.json `
  --expected ..\data\criminal_bench\case-1-247-2026\expected.json `
  --out ..\data\gold\case-1-247-2026\human-gold.json `
  --reviewer "Имя ФИО" `
  --confirm

# Импорт из заполненного Markdown
D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\gold_adjudicate.py import `
  --review-md ..\analysis\CRIMINAL_GOLD_REVIEW.md `
  --expected ..\data\criminal_bench\case-1-247-2026\expected.json `
  --out ..\data\gold\case-1-247-2026\human-gold.json `
  --reviewer "Имя ФИО" `
  --confirm

# Только проверка (без записи)
D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\gold_adjudicate.py validate `
  --export ..\path\to\export.json `
  --expected ..\data\criminal_bench\case-1-247-2026\expected.json

# Статус уже существующего human-gold
D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\gold_adjudicate.py status `
  --input ..\data\gold\case-1-247-2026\human-gold.json `
  --expected ..\data\criminal_bench\case-1-247-2026\expected.json
```

Флаги:

- `--dry-run` — проверяет без записи файла.
- `--confirm` — явное подтверждение, что человек проверил разметку и берёт
  решение снять гейт. Без `--confirm` файл сохраняется только как
  `status=incomplete`, `claims_allowed=false`.
- `--reviewer` — обязателен, если его нет в самом экспорте.

## Формат `human-gold.json`

```json
{
  "case_id": "case-1-247-2026",
  "reviewer": "Имя/ID проверяющего",
  "reviewed_at": "2026-12-11T10:00:00Z",
  "protocol": "criminal-gold-v1",
  "verdicts": [
    {"defect_id": "d-01", "verdict": "ДА", "comment": ""}
  ],
  "coverage": {"marked": 10, "total": 10},
  "status": "complete",
  "claims_allowed": true
}
```

Поля:

- `defect_id` — канонический идентификатор дефекта (`d-01` — `d-10`), берётся
  сопоставлением с `expected.json`.
- `verdict` — только `ДА`, `НЕТ` или `УТОЧНИТЬ`.
- `coverage` — сколько дефектов размечено из числа всего.
- `status` — `complete` или `incomplete`.
- `claims_allowed` — гейт для downstream-оценки.

Артефакт не содержит текст документов, цитаты фрагментов и PII из материалов
дела.

## Правила гейта

`claims_allowed=true` ставится только при выполнении всех условий:

1. Размечены все 10 дефектов из `expected.json`.
2. Нет лишних/неизвестных `defect_id`.
3. Нет пустых вердиктов.
4. Нет `УТОЧНИТЬ` (это допустимый ввод, но блокирующий).
5. Передан флаг `--confirm`.

Во всех остальных случаях:

- `status=incomplete`
- `claims_allowed=false`

Без `--confirm` артефакт **не может считаться подтверждённым**, даже если
все 10 строк размечены. Это защита от случайного снятия блокировки.

## Когда без human-gold нельзя утверждать

Жёсткое правило: `claims_allowed=false` из human-gold. Eval и acceptance
проверяют качество пайплайна, но не дают оснований утверждать юридическую
корректность по реальному дефекту. Автоматические метрики могут показать прогресс;
это лишь индикатор, что нужно человеческое подтверждение каждого кейса, а не
основание для вывода.

Нельзя делать вывод о корректности дефектного трекинга без
`human-gold.json` со `status=complete` и `claims_allowed=true`, подтверждённого
проверяющим.

## Ошибки и валидация

- Некорректный/пустой `defect_id` — ошибка.
- Пустой вердикт — ошибка.
- Повторяющийся вердикт по одному `defect_id` — ошибка с понятным id.
- Неизвестный символ или текст вместо вердикта (например, опечатка) — ошибка,
  чтобы не угадывать.
- Несовпадение `expected.json` или `reviewer` — ошибка.
- `--dry-run` ничего не пишет.

## Команды проверки

```powershell
cd D:\courtdraft-ai-t1079\backend
D:\courtdraft-ai\backend\.venv\Scripts\python.exe -m pytest tests\test_gold_adjudicate.py -q --maxfail=5
D:\courtdraft-ai\backend\.venv\Scripts\ruff.exe check scripts\gold_adjudicate.py tests\test_gold_adjudicate.py
D:\courtdraft-ai\backend\.venv\Scripts\mypy.exe scripts\gold_adjudicate.py --strict
```

## Экспорт из gold-site и импорт

В режиме ручной проверки (`?case=case-1-247-2026&task=defects`) кнопка
**Скачать для проверки** сохраняет JSON для ручной разметки, который принимает
`gold_adjudicate.py import`.

Формат экспорта (верхний уровень):
- `schema`: `"gold-v1"`
- `task`: `"defects"`
- `case_id`: id кейса (например `"case-1-247-2026"`)
- `exported_at`: ISO-8601 время экспорта
- `reviewer`: имя/ID проверяющего (если указано)
- `complete`: `true`/`false` — все ли 10 дефектов размечены
- `answers[]`: по одному ответу на дефект

Поля `answers[]`:
- `defect_id`: канонический id (`d-01`..`d-10`)
- `item_id`: id элемента разметки (`f-00001`...)
- `verdict`: `DEFECT` | `NO_DEFECT` | `CLARIFY`
- `comment`: комментарий (может быть пустым)

В экспорте нет PII и нет текста документов (нет `quote`/`note`/`source_id`).
Если экспорт неполный, скачать можно, но `complete=false` и UI предупреждает,
что импорт не пройдёт. Скрипт (`import --confirm`) не снимет гейт при неполном
покрытии, неизвестных `defect_id`, дубликатах, неверных вердиктах или отсутствии reviewer.

Пример импорта (из `backend/`):

```powershell
cd D:\courtdraft-ai-t1079\backend
D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\gold_adjudicate.py import `
  --export ..\path\to\gold-adjudication-case-1-247-2026-2026-12-11-10-00-00.json `
  --expected ..\data\criminal_bench\case-1-247-2026\expected.json `
  --out ..\data\gold\case-1-247-2026\human-gold.json `
  --confirm
```

Если в экспорте нет `reviewer`, добавьте `--reviewer "Имя/ID"`.

Проверка без записи:

```powershell
D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\gold_adjudicate.py validate `
  --export ..\path\to\gold-adjudication-case-1-247-2026-2026-12-11-10-00-00.json `
  --expected ..\data\criminal_bench\case-1-247-2026\expected.json
```

## Просмотр документов дела при разметке дефектов

Во время разметки карточка дефекта показывает цитату только из своего источника
(поле `source_id` / фрагмент). Если пояснение дефекта опирается на другой документ
дела (например, акт осмотра `0044` против протокола допроса `0016`), сверить
утверждение раньше было нельзя: спорный пункт приходилось оставлять `УТОЧНИТЬ`
только из-за отсутствия доступа к тексту в интерфейсе.

Как пользоваться:

1. В режиме разметки дефектов нажмите кнопку **«Документы дела»** в панели над
   карточкой.
2. В открывшемся окне выберите нужный документ из списка и просмотрите его полный
   текст.
3. Закройте окно кнопкой **«Закрыть»** или клавишей `Esc`. Разметка при этом не
   меняется.

Что под капотом:

- `GET /api/case-docs?case=<id>` возвращает `{case, documents:[{id,size}]}` —
  список документов из каталога `data/gold/source/<case>/`.
- Текст документа отдаётся существующим маршрутом
  `/data/gold/source/<case>/<id>.txt` (тот же каталог исходников, только чтение).
- Просмотр только для чтения: сервер не изменяет данные дела и не записывает ответы.

Ограничение: список строится по файлам исходников в `data/gold/source/<case>/`.
Если каталог исходников отсутствует или пуст, окно покажет, что документы
недоступны.

### Заметка про импорт при ответах «УТОЧНИТЬ»

Если в экспорте остались ответы `УТОЧНИТЬ` (или есть неразмеченные дефекты),
`gold_adjudicate.py import --confirm` всё равно запишет артефакт, но только со
статусом `status=incomplete` и `claims_allowed=false`. Это ожидаемое поведение
гейта (см. раздел «Правила гейта»), а не ошибка импорта: до снятия блокировки
нужна полная разметка без `УТОЧНИТЬ`.

## Разметка с телефона (стенд, Tailscale)

Gold-site развёрнут на стенде и опубликован через Funnel по пути `/gold`:

- `https://rector-vm.tailf9bc98.ts.net/gold/?case=case-1-247-2026&task=defects`

Ссылка открывается с любого телефона (Funnel, публично). Материалы —
синтетический benchmark-кейс `case-1-247-2026`.

Как устроено на стенде:

- статика: `/home/orlov/courtdraft-profiles/docs/gold-site`;
- данные: `/home/orlov/courtdraft-profiles/data/gold/case-1-247-2026`
  и `data/gold/source/case-1-247-2026`;
- сервер: `backend/scripts/serve_gold.py --port 8770 --prefix /gold`
  (слушает `127.0.0.1`; префикс `/gold` снимает сервер, потому что Funnel
  пробрасывает путь как есть);
- публикация: `sudo tailscale funnel --bg --set-path /gold http://127.0.0.1:8770`
  (порт 443 основного Funnel, отдельный порт не нужен);
- экспорт разметки сохраняется на стенде в
  `/home/orlov/courtdraft-profiles/data/gold/exports/`.

Локальный запуск без Funnel (как раньше):

```powershell
cd backend
python scripts\serve_gold.py --port 8765
# http://127.0.0.1:8765/
```

Отключить публикацию пути: `sudo tailscale serve --set-path /gold off`
(если версия Tailscale не принимает `off`, удалите обработчик через
`tailscale serve status` и повторную настройку).

После разметки скачать экспорт со стенда и импортировать human-gold:

```powershell
scp orlov@100.106.122.50:/home/orlov/courtdraft-profiles/data/gold/exports/<file>.json .
cd backend
D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\gold_adjudicate.py import `
  --export ..\<file>.json `
  --expected ..\data\criminal_bench\case-1-247-2026\expected.json `
  --out ..\data\gold\case-1-247-2026\human-gold.json `
  --reviewer "<кто размечал>" `
  --confirm
```
