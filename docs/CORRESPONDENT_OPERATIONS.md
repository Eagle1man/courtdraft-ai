# Эксплуатация модуля «Корреспондент»

Практический runbook по фактическому коду (`correspondent/cli.py`, `correspondent/nightly.py`, `backend/scripts/correspondent_bridge.py`, `backend/scripts/import_practice.py`).

Связанные документы:
- протокол и гарантии: [`CORRESPONDENT_PROTOCOL.md`](./CORRESPONDENT_PROTOCOL.md)
- импорт практики в RAG: [`PRACTICE_IMPORT.md`](./PRACTICE_IMPORT.md)

## 1. Базовые правила

- Сеть по умолчанию выключена. Обработчик `run-once`/`nightly` в CLI — `stub_handler` (пишет `misses`, а не выдумывает практику).
- Реальные сетевые адаптеры/транспорт подключаются только снаружи и только при явном включении (`HttpConfig.enabled=True`, свой `Transport`/fetcher). По умолчанию `build_adapters()` использует `null_transport`.
- Ключ обмена не хранится в репозитории. Для CLI correspondent используется `CORRESPONDENT_EXCHANGE_KEY`.
- Команды ниже — шаблоны с плейсхолдерами. Не подставляйте реальные ФИО, номера дел, суммы, токены и пароли.

## 2. Ночной прогон

### 2.1 Без сети (штатный безопасный режим)

```powershell
cd D:\courtdraft-ai-t1079\correspondent
$env:CORRESPONDENT_EXCHANGE_KEY = "<HEX_64_ИЛИ_СЕКРЕТ_НЕ_КОРОЧЕ_32_БАЙТ>"

python cli.py nightly --exchange ..\exchange --limit 20 --cooldown-hours 24 --report-dir ..\exchange\reports
```

Что делает проход (`NightlyRunner.run_once()`):
1. Читает cooldown-метки из `<exchange>/cooldowns.json`.
2. Выбирает задания через `cli.collect_claimable()` (просроченные помечает `expired`).
3. Пропускает задания, чьи нормы в cooldown.
4. Обрабатывает оставшиеся через `cli.process_claimed()` (квитанции `running -> done|failed`).
5. Пишет JSON-отчёт в `<exchange>/reports/nightly-YYYYMMDD-HHMMSS.json`.
6. Обновляет cooldown только после успешной обработки (`done`); при `recovered` битого cooldown-файла также перезаписывает нормализованное хранилище.

Опциональная ротация exchange включается только явными флагами `--retention-days N` (и при необходимости `--retention-dry-run`): после обработки заданий nightly вызывает ту же безопасную ротацию, что и `cli.py retention` (удаляются только старые терминальные `done/failed/expired`, свежие/активные не трогаются; `cooldowns.json` и `reports/` не затрагиваются). Результат попадает в отчёт nightly отдельным блоком `retention` (статус/счётчики/ошибки, без ПДн и текстов); ошибка ротации не роняет ночной прогон — в отчёте фиксируется `retention.status=error`, а проход считается выполненным.

### 2.2 С сетью (только осознанно)

CLI `nightly`/`run-once` не включает сеть сам. Для сетевого сбора нужен внешний обработчик/код, который:
- использует `PoliteFetcher`/адаптеры с явным `HttpConfig(enabled=True)` и реальным транспортом;
- соблюдает allowlist, robots, rate-limit/crawl-delay, лимиты размера;
- не обходит капчу и не выполняет POST там, где это запрещено (БСР поиск).

Перед включением сети пройти чек-лист раздела 6.

### 2.3 Где смотреть отчёты

| Артефакт | Путь | Содержимое |
|---|---|---|
| Отчёт nightly | `<exchange>/reports/nightly-*.json` | `protocol`, `started_at/finished_at`, `counts`, `results[]`, `manifest_totals`, `cooldown_store`, `report_path` |
| Cooldown | `<exchange>/cooldowns.json` | словарь `{norm_key: iso_datetime_utc}` |
| Квитанции | `<exchange>/receipts/<task_id>.json` | состояние задания (`accepted/running/done/failed/expired`) |
| Результаты | `<exchange>/results/*.result.json[.sig]` | манифест |
| Пакеты знаний | `<exchange>/results/*.knowledge.json[.sig]` | тексты норм/практики/шаблоны |

В отчёте nightly в `results[]` только `task_id`, `refs`, `state`, `reason` — без текстов документов, ФИО, сумм и номеров дел.

## 3. Cooldown по нормам

Зачем: не тратить проходы на одни и те же нормы слишком часто и не создавать лишнюю нагрузку на источники.

Как считается ключ (`norm_cooldown_key()`):
- реквизит нормы нормализуется в форму вида `ст.<article>|ч.<part>|п.<point>|<code>`;
- код берётся из распознанного реквизита (`ук/упк/...`, иначе `unknown`);
- ФИО/номера дел в ключ не входят.

Как применяется:
- если любая норма задания имеет свежую метку в пределах `--cooldown-hours`, задание пропускается (`skipped`, reason `cooldown`);
- при `--cooldown-hours <= 0` cooldown не блокирует задания;
- метка ставится только после успешного `done` (не после `failed/expired/skipped/already_done`).

Хранение: `<exchange>/cooldowns.json` (JSON-объект key -> ISO datetime). Запись атомарная.

Сбой файла cooldown:
- отсутствует — штатно, пустое хранилище;
- битый/неожиданный формат — fail-open, в отчёте `cooldown_store=recovered`, прогон продолжается.

Как сбросить:
1. Остановить ночной прогон/обработчик.
2. Удалить `<exchange>/cooldowns.json` (полный сброс) или аккуратно удалить только нужные ключи в резервной копии и атомарно заменить файл.
3. Запустить прогон снова и убедиться, что `cooldown_store` не `recovered` из-за ошибки формата.

## 4. Сбор практики (harvest)

`harvest` — штатный CLI-способ собрать публичную практику существующими адаптерами в `KnowledgeBundle` (без изменения протокола `correspondent/1`). Команда не обрабатывает задания exchange и не публикует манифесты; она только обходит источники через адаптеры и складывает валидные карточки в пакет знаний.

### 4.1 Запуск без сети (безопасный по умолчанию)

```powershell
cd D:\courtdraft-ai-t1079\correspondent
python cli.py harvest --exchange ..\exchange --limit 20
```

- Без `--allow-network` адаптеры строятся как `build_adapters(settings=None)` (сеть выключена, `null_transport`).
- Обычно адаптеры вернут `disabled` / пустой результат; пакет не создаётся, если нет валидных сохранённых карточек.
- Отчёт всё равно пишется.

### 4.2 Запуск с сетью (только явно)

```powershell
cd D:\courtdraft-ai-t1079\correspondent
python cli.py harvest --exchange ..\exchange --limit 20 --allow-network --report-dir ..\exchange\reports
```

`--allow-network` — явный флаг CLI. Только при нём вызывается `build_network_adapters()`, который читает параметры из env (`CORRESPONDENT_NETWORK_*`) и пытается создать реальный HTTP-транспорт на базе `requests`.

Переменные окружения (читаются только при `--allow-network`):

| Переменная | Назначение | Значение по умолчанию в harvest |
|---|---|---|
| `CORRESPONDENT_NETWORK_TIMEOUT_SECONDS` | timeout HTTP-запроса | `20.0` |
| `CORRESPONDENT_NETWORK_MAX_BYTES` | лимит размера ответа | `52428800` (50 МБ) |
| `CORRESPONDENT_NETWORK_MIN_DELAY_SECONDS` | минимальная задержка между запросами | `2.0` (и не ниже 2.0 в `build_adapters`) |
| `CORRESPONDENT_NETWORK_MAX_PAGES` | лимит страниц/ссылок обхода | `20` |
| `CORRESPONDENT_NETWORK_MAX_ITEMS` | лимит элементов | `50` |
| `CORRESPONDENT_NETWORK_RESPECT_ROBOTS` | учитывать robots.txt | `true` |
| `CORRESPONDENT_NETWORK_USER_AGENT` | User-Agent | значение по умолчанию `HttpConfig` |
| `CORRESPONDENT_NETWORK_BSR_HOSTS` | список хостов БСР через запятую | не задан (используется дефолт адаптера) |

Если пакет `requests` недоступен при `--allow-network`, harvest завершается ошибкой (`HarvestError`) с понятным сообщением; сеть не включается «молча».

### 4.3 Куда пишутся результаты

| Артефакт | Путь |
|---|---|
| KnowledgeBundle | `<exchange>/results/harvest-<YYYYMMDD-HHMMSS>.knowledge.json` |
| Отчёт harvest | `<report-dir>/harvest-<YYYYMMDD-HHMMSS>.report.json` (по умолчанию `<exchange>/reports/`) |

Пакет создаётся только если есть валидные сохранённые карточки (`saved > 0`). Запись пакета и отчёта атомарная (`.tmp-*` не должны оставаться).

### 4.4 Статусы в отчёте

В отчёте есть `counts` и `items[]` (adapter, url, status, reason, при наличии `case_ref`). Тексты документов/ПДн в отчёт не пишутся.

| Статус | Значение |
|---|---|
| `discovered` | ссылка найдена `discover()` и будет обрабатываться |
| `parsed` / итоговый `saved` | карточка разобрана, прошла проверки полноты/дедупликации и сохранена в bundle |
| `skipped:incomplete` | карточка неполная или не прошла преобразование (`missing:case_ref/court/decision_date/instance/region/articles`, `missing:candidate`, `missing:required_fields`, `invalid:*`) |
| `duplicate` | дубль по ключу `case_ref + decision_date + instance` (нормализованный регистр/пробелы) |
| `blocked` | источник заблокировал/ограничил запрос (например `http_403/http_429`, robots/captcha — по reason адаптера) |
| `disabled` | адаптер/сеть выключены (`network disabled`) |
| `unsupported` | операция не поддерживается политикой (например `unsupported:post_required` для БСР) |
| `error` | техническая ошибка discover/fetch/parse |

`HarvestReport.summary()` отдаёт агрегаты: `discovered`, `fetched`, `saved`, `duplicates`, `skipped_incomplete`, `blocked`, `disabled`, `unsupported`, `errors`.

## 5. Получение результата на контуре А

`correspondent_bridge.py` работает на стороне контура А. Ключ можно передать через `CORRESPONDENT_EXCHANGE_KEY` или `--key-file`.

### 4.1 Сформировать и отправить задание

```powershell
cd D:\courtdraft-ai-t1079\backend
$env:CORRESPONDENT_EXCHANGE_KEY = "<HEX_64_ИЛИ_СЕКРЕТ_НЕ_КОРОЧЕ_32_БАЙТ>"

python scripts/correspondent_bridge.py build-task `
  --norms-file .\norms.example.json `
  --focus "публичная формулировка вопроса без контекста дела" `
  --out .\task.json

python scripts/correspondent_bridge.py send --task .\task.json --exchange ..\exchange
```

Примечания:
- `build-task` валидирует `TaskV2` и прогоняет санитайзер fail-closed.
- Можно собирать нормы из `--norms`, `--norms-file`, `--article`, `--card-ids`.
- Для PowerShell безопаснее передавать JSON через файл (`--norms-file`).

### 4.2 Принять результат

```powershell
python scripts/correspondent_bridge.py status --exchange ..\exchange
python scripts/correspondent_bridge.py receive --exchange ..\exchange
python scripts/correspondent_bridge.py receive --exchange ..\exchange --ingest
```

`receive`:
- проверяет HMAC-подпись и схему манифестов/пакетов знаний;
- собирает сводку (нормы/практика/misses/blocked/bundles);
- при `--ingest` передаёт тексты в RAG только если backend-хранилище доступно и это не `qdrant_mode=memory`; иначе ingest помечается `skipped`, но проверенный пакет остаётся в exchange.

### 4.3 Импорт практики

Используйте существующий инструмент импорта и руководство: [`PRACTICE_IMPORT.md`](./PRACTICE_IMPORT.md).

Коротко:

```powershell
cd D:\courtdraft-ai-t1079\backend
python -m scripts.import_practice --bundle ..\exchange\results\<package>.knowledge.json --dry-run --report .\import-report.json
```

`import_practice.py` не скачивает источники. Для `official=true` требуются `source_url` и разрешённый host.

## 6. Диагностика

### 6.1 Быстрая проверка состояния

```powershell
cd D:\courtdraft-ai-t1079\correspondent
python cli.py status --exchange ..\exchange
```

`status` в CLI не требует ключа и показывает счётчики задач/результатов/квитанций по состояниям.

Для проверки подписей и схем на контуре А используйте:

```powershell
cd D:\courtdraft-ai-t1079\backend
python scripts/correspondent_bridge.py status --exchange ..\exchange
```

### 6.2 Типичные состояния и причины

| Что видно | Причина | Действие |
|---|---|---|
| `disabled` / `network disabled` | Сетевой обход выключен или используется заглушка | Штатно для MVP. Не включать сеть без чек-листа |
| `blocked`, reason `http_401/403/429` | Источник ограничил доступ/частоту | Остановить автоматический сбор по источнику, снизить частоту, ручной добор |
| `blocked`, reason `captcha` | Обнаружена капча/anti-bot | Не обходить. Зафиксировать cooldown/ручную проверку |
| `blocked`, reason содержит `robots.txt` | URL запрещён robots.txt | Не запрашивать запрещённый путь |
| `unsupported:post_required` | BSR поиск требует POST/форму | Не выполнять POST автоматически |
| receipt `expired` | Истёк `expires_at` | Создать новое задание |
| receipt `failed` | Ошибка обработчика/публикации | Смотреть `error` в квитанции и nightly report; исправить причину, запустить новый прогон |
| `SignatureError` / `подпись отсутствует` | Нет/битая подпись или неверный ключ | Сверить пару `.json+.sig` и ключ |
| `already_done` | Повторная публикация уже завершённого задания | Игнорировать как идемпотентный ответ |
| `cooldown_store=recovered` | Битый `cooldowns.json` | Проверить файл, при необходимости сбросить на остановленном контуре |
| ingest `skipped` (`qdrant_mode=memory`) | Встроенный индекс непостоянный | Использовать файловый/серверный Qdrant |

## 7. Чек-лист перед включением сети

Включение сети — отдельное осознанное действие. По умолчанию оставлять выключенным.

- [ ] Подтверждён правовой/операционный допуск на обращение к выбранным источникам.
- [ ] `network_enabled` включается только в явной конфигурации; без явного включения остаётся `False`.
- [ ] Для `harvest` сеть включается только явным флагом `--allow-network`; env `CORRESPONDENT_NETWORK_*` проверены, ключи/секреты в env не логируются.
- [ ] Используется только HTTPS и GET.
- [ ] Allowlist доменов проверен; лишние домены не добавлены.
- [ ] `respect_robots=True`, обработка `RobotsBlocked` не отключена.
- [ ] Установлены задержки/лимиты (`min_delay_seconds >= 2`, разумные `max_pages/max_items`, timeout).
- [ ] Лимит размера ответа не превышает допустимый (`MAX_RESPONSE_BYTES`/конфиг).
- [ ] Капча/anti-bot приводит к блокировке/cooldown, а не к обходу.
- [ ] POST-запросы не используются (включая поиск БСР).
- [ ] Логи/отчёты не содержат тексты документов, ФИО, номера дел, суммы, токены.
- [ ] Ключ `CORRESPONDENT_EXCHANGE_KEY` хранится только в окружении/секрет-хранилище, не в git.
- [ ] Проверен dry-run/fixture режим, затем ограниченный пробный прогон.
- [ ] Есть процедура остановки: выключить сеть (`network_enabled=False`), остановить прогон, сохранить отчёты.

## 8. Что не реализовано (на момент документа)

- Сквозной сетевой конвейер «задание → адаптеры → манифест» в `run-once/nightly` по умолчанию не подключён: обработчик по умолчанию — `stub_handler` (misses). `harvest` формирует только `KnowledgeBundle` практики и отчёт, без обработки task/receipt.
- Автоматический сетевой конвейер «задание → адаптеры → публикация» в CLI по умолчанию не подключён: обработчик по умолчанию — заглушка.
- Обход капчи/логинов, POST-поиск БСР, облачные LLM — запрещены/не поддерживаются.

## 9. Ротация exchange

Старые терминальные записи exchange можно удалять локальной командой retention. Команда не использует сеть и не требует HMAC-ключа (работает по квитанциям/файлам).

Команда:

```powershell
cd D:\courtdraft-ai-t1079\correspondent
python cli.py retention --exchange ..\exchange --keep-days 30 --dry-run
# реальное удаление:
python cli.py retention --exchange ..\exchange --keep-days 30
# включая старые отчёты nightly/harvest:
python cli.py retention --exchange ..\exchange --keep-days 30 --include-reports
```

Что удаляется:
- только терминальные задачи: `done`, `failed`, `expired`;
- только записи старше `--keep-days` (граница «ровно N дней» не удаляется);
- связка по `task_id`: `tasks/<task_id>.json(.sig)`, `receipts/<task_id>.json`, связанные `results/<task_id>.result.json(.sig)`, `results/<task_id>.knowledge.json(.sig)`;
- при `--include-reports` — только старые файлы внутри `reports/`.

Что никогда не удаляется:
- незавершённые задачи (`accepted`, `running`);
- свежие записи моложе/на границе порога;
- `cooldowns.json`;
- `reports/` без явного `--include-reports`;
- файлы/каталоги вне известных подкаталогов exchange (`tasks/`, `results/`, `receipts/`, `reports/`).

Как проверить dry-run:
- запустить с `--dry-run` и убедиться, что в JSON есть `dry_run: true`, а в `items[]` только `would_delete`;
- повторно проверить `python cli.py status --exchange ..\exchange` и убедиться, что счётчики не изменились;
- убедиться, что файлы задач/квитанций/результатов остались на месте.

Отчёт retention содержит только технические счётчики, `task_id`, состояние, возраст и относительные пути; тексты документов/ПДн в него не попадают.

## 10. Проверка готовности

Перед первым реальным сетевым запуском (и после изменений env/каталогов) выполните проверку готовности. Команда не делает сетевых запросов.

```powershell
cd D:\courtdraft-ai-t1079\correspondent
$env:CORRESPONDENT_EXCHANGE_KEY = "<HEX_64_ИЛИ_СЕКРЕТ_НЕ_КОРОЧЕ_32_СИМВОЛОВ>"

# Локальная готовность (без сетевых предусловий)
python cli.py readiness --exchange ..\exchange --json

# Готовность к сетевому запуску (проверяет ACK, requests, allowlist, задержку, UA)
$env:CORRESPONDENT_NETWORK_ACK = "yes"
python cli.py readiness --exchange ..\exchange --network --json
```

Коды выхода:
- `0` — `ready` (можно запускать);
- `3` — `degraded` (есть предупреждения; запуск возможен, но нужно проверить детали);
- `2` — `blocked` (есть блокирующие проблемы; сетевой запуск запрещён).

Что проверяется:
- ключ `CORRESPONDENT_EXCHANGE_KEY` задан и не короче 32 символов (значение ключа в отчёт не выводится);
- каталог exchange существует или может быть создан;
- allowlist не пуст;
- `MIN_DELAY_SECONDS >= 2`;
- `USER_AGENT` содержит контакт;
- каталоги exchange не переполнены (мягкий порог, warning);
- нет просроченных активных квитанций сверх мягкого порога;
- при `--network`: доступен `requests`, задан `CORRESPONDENT_NETWORK_ACK=yes`, сетевой режим включается только явным флагом CLI.

`harvest --allow-network` без `CORRESPONDENT_NETWORK_ACK=yes` завершается ошибкой (код 2) до создания сетевых адаптеров. Для автоматических тестов в коде есть явный API-параметр `allow_without_ack=True` (не CLI-флаг).
