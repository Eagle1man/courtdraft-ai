# Протокол обмена «Корреспондент» (correspondent/1)

Документ описывает фактический протокол модуля `correspondent/` по коду. Это не план и не предложение: поля, команды и ограничения ниже взяты из реализации.

Связанные документы:
- обзор модуля: [`correspondent/README.md`](../correspondent/README.md)
- эксплуатация: [`CORRESPONDENT_OPERATIONS.md`](./CORRESPONDENT_OPERATIONS.md)
- импорт практики в RAG: [`PRACTICE_IMPORT.md`](./PRACTICE_IMPORT.md)

## 1. Роли контуров

| Контур | Роль | Что видит | Чего не видит / не делает |
|---|---|---|---|
| А (офлайн, адвокатская часть) | Формирует задание, проверяет утечки, подписывает и кладёт задание в exchange; принимает и проверяет результат | Материалы дела и карточки дела локально; публичные реквизиты норм/фильтры; подписанные результаты контура Б | Не передаёт в задание ФИО, номера дел, суммы, адреса, том/л.д., контакты и другой контекст дела. Не публикует решения автоматически. |
| Б (модуль «Корреспондент») | Читает подписанное задание из exchange, обрабатывает его, пишет манифест/пакет знаний и квитанции | Только файлы exchange и публичные источники, разрешённые политикой адаптеров; только данные задания (`TaskV2`) | Не принимает материалы дела. Не обходит капчу/логины/anti-bot. Не делает POST для поиска БСР. Не использует облачные LLM. По умолчанию не ходит в сеть (`network_enabled=False`, `stub_handler`). |

Граница данных зафиксирована моделью `TaskV2` (`correspondent/models.py`): `no_case_context` допускает только `True`; `focus`, `filters`, `judge.court_code`, `task_id`, `package_id` проверяются на отсутствие номера дела; `judge.profile_url` — только HTTPS и без `query/fragment`.

## 2. Протокол `correspondent/1`

Версия протокола — константа `PROTOCOL_VERSION = "correspondent/1"` (`correspondent/models.py`). Поле `protocol` есть в `TaskV2`, `Receipt`, `Manifest`.

### 2.1 Задание (`TaskV2`, `tasks/<task_id>.json`)

Обязательные/фактические поля:

| Поле | Тип/ограничение |
|---|---|
| `protocol` | `"correspondent/1"` |
| `task_id` | формат `nt_<hex8-32>_<YYYYMMDD>`; не содержит номер дела |
| `type` | только `"NORM_PRACTICE"` |
| `mode` | `"case"` (по умолчанию) или `"package"` |
| `created_at`, `expires_at` | datetime с часовым поясом; срок жизни > 0 и ≤ 7 дней |
| `package_id` | обязателен для `mode="package"`; для `case` опционален; формат `pkg_<...>` |
| `norms` | список `NormRef`, 1..500 |
| `filters` | `court_level[]`, `region`, `years`, `practice_kind[]`; текстовые поля не должны содержать номер дела |
| `focus` | строка 3..300, без номера дела |
| `judge` | опционально: `judge_key` (`jg_<hex>`), `court_code`, публичный `profile_url` (HTTPS, без query/fragment), `region`, `instance`; ФИО не передаётся |
| `scope` | только `"open_only"` |
| `no_case_context` | только `true` |

`NormRef`: `ref` в виде `ст. ... <КОДЕКС>`, `edition_as_of` (дата, не в будущем). Кодексы распознаются по `NORM_CODES` (`УК/УПК/ГК/ГПК/АПК/КоАП/ТК/СК/ЖК/НК/УИК`).

Синтетический пример (без реальных данных):

```json
{
  "protocol": "correspondent/1",
  "task_id": "nt_ab12cd34_20261210",
  "type": "NORM_PRACTICE",
  "mode": "case",
  "created_at": "2026-12-10T09:00:00+00:00",
  "expires_at": "2026-12-12T09:00:00+00:00",
  "norms": [
    {"ref": "ст. 000 ч.0 ТК", "edition_as_of": "2026-01-01"}
  ],
  "filters": {"court_level": [], "practice_kind": []},
  "focus": "пример формулировки запроса без контекста дела",
  "scope": "open_only",
  "no_case_context": true
}
```

### 2.2 Квитанция (`Receipt`, `receipts/<task_id>.json`)

Поля: `protocol`, `task_id`, `state`, `ts` (aware datetime), `error` (опционально, ≤ 1000).

`error` допустим только при `state="failed"` (валидация модели). Квитанция — служебная запись внутри exchange-папки; HMAC-подпись для неё не используется (`correspondent/exchange.py`, раздел «Квитанции»).

### 2.3 Манифест (`Manifest`, `results/*.result.json`)

Поля: `protocol`, `package_id`, `generated_at` (aware), `tasks_done`, `results[]`, `stats`, `content_ref` (опционально).

Ограничения:
- `tasks_done` должен равняться числу `results`;
- `task_id` в `results` уникальны;
- `content_ref`, если задан, — только имя файла `*.knowledge.json` в `results/` (без путей, `..`, ведущей точки).

`ResultItem` содержит: `task_id`, `norms[]`, `practice[]`, `misses[]`, `captcha_blocked[]`, `judge_key`. Внутри одного результата уникальны `norms.ref`, `practice.doc_ref`, `captcha_blocked.domain`.

`NormResult`: статус сверки нормы (`unchanged_since_...`, `changed_after_...`, `revoked`, `not_found`, `no_registry_entry`, `unknown`) и опциональные `change_date/current_edition/flag/comment`.

`PracticeItem`: `doc_ref`, `title`, `court`, `instance`, `date`, `level`, `trust` (`official|aggregator`), `articles[]`, `summary_auto` (≤ 3 предложений), `needs_manual_check`, опционально `case_no/region/judge_key/norm_overlap`.

`Miss`: `what`, `reason`, `suggestion` — причина, почему результат неполный. Это штатный исход, а не скрытая ошибка.

`CaptchaBlocked`: `domain`, `until` (дата cooldown).

`Stats`: `fetched`, `new`, `duplicates`, `rejected`.

### 2.4 Пакет знаний (`KnowledgeBundle`, `results/*.knowledge.json`)

Отдельный файл с текстами для индексации. Манифест ссылается на него через `content_ref`.

Поля: `package_id`, `generated_at`, `norms[]`, `practice[]`, `templates[]`.

- `NormText`: `ref`, `article`, `text`, `anchor_hash` (sha256 hex), `source_url` (HTTPS), опционально `edition_id/in_force_from/edition_as_of`.
- `PracticeText`: `doc_ref`, `content_hash`, `title`, `text`, `source_url` (HTTPS), `court`, `instance`, `date`, `level`, `trust`, `articles[]`, опционально `case_no/region/judge_key`.
- `DecisionTemplate`: только каркас (`sections` со смещениями в тексте акта), без генерации текста.

Пакет проверяет уникальность норм/практики/шаблонов и то, что шаблон ссылается на существующий `practice.doc_ref`.

## 3. Состояния и переходы

Состояния квитанции (`ReceiptState`): `accepted`, `running`, `done`, `failed`, `expired`.

Фактические переходы:

```text
(нет квитанции) --receive-task--> accepted
accepted        --run-once/process_claimed--> running --> done
accepted        --run-once/process_claimed--> running --> failed
(нет/не terminal, срок истёк) --_expire_stale--> expired
любой не terminal, срок истёк до publish --> expired (publish_result откажет)
```

Правила из кода (`correspondent/cli.py`):

| Правило | Поведение |
|---|---|
| Выбор задания в работу | Берутся только задания без терминальной квитанции и не `running`; фактически из `OPEN_RECEIPT_STATES = {accepted}` через `collect_claimable()` (новое задание сначала получает `accepted` через `receive-task` или внешний процесс). |
| Просрочка | `_expire_stale()` помечает просроченные задания как `expired`, но не перезаписывает терминальные `done/failed/expired`. |
| `receive-task` | Выдаёт следующее задание без квитанции и не просроченное; записывает копию JSON в `--out` и квитанцию `accepted`. |
| `run-once` | `collect_claimable()` → для каждого `running` → обработчик → публикация `done` или квитанция `failed` с `error`. |
| `publish-result` | Если уже `done` — `already_done`. Если `failed/expired` — ошибка «публикация запрещена». Если срок истёк — пишет `expired` и ошибка. |
| Повторная обработка | Терминальные состояния не переобрабатываются. `running` не забирается повторно. |

## 4. Идемпотентность

- `exchange.write_task()` по умолчанию запрещает повторную выгрузку того же `task_id` (`overwrite=False`).
- `publish_result()` / `_publish()` возвращают `already_done`, если квитанция уже `done`; второй манифест не создаётся.
- Имена результатов детерминированы по `task_id`: `<task_id>.result.json` и `<task_id>.knowledge.json`.
- Публикация пишет пакеты (bundle/manifest) до квитанции `done`; если прогон оборвался после записи пакетов, но до квитанции, повторная публикация перезапишет те же имена.
- `run-once` использует обработчик `TaskHandler` (`TaskV2 -> ResultItem`). Результат с чужим `task_id` считается ошибкой и приводит к `failed`.

## 5. Подпись HMAC

Реализация: `correspondent/exchange.py`.

| Элемент | Факт |
|---|---|
| Алгоритм | HMAC-SHA256, подпись в hex. |
| Что подписывается | Байты канонического JSON (`canonical_json()`: `json.dumps(..., ensure_ascii=False, sort_keys=True, indent=2)` + `\n`). |
| Какие файлы подписаны | `tasks/*.json`, `results/*.json` (манифесты и пакеты знаний) — рядом файл `<имя>.sig`. |
| Какие файлы не подписаны | `receipts/*.json` (служебные квитанции внутри exchange-папки). |
| Где хранится ключ | Только в окружении процесса: `CORRESPONDENT_EXCHANGE_KEY` (`exchange.key_from_env()`). В репозиторий/артефакты не пишется. |
| Формат ключа | 64 hex-символа → 32 байта; иначе UTF-8 bytes строки. Длина ключа должна быть ≥ 32 байт. |
| Проверка | `read_signed()` проверяет подпись **до** разбора JSON. `verify()` использует `hmac.compare_digest`. |
| Порядок записи | `write_signed()` пишет `.sig` во временный файл и атомарно заменяет, затем атомарно пишет полезный payload. |
| При подмене/отсутствии подписи | `SignatureError` (`подпись отсутствует` / `подпись не совпала`). При неверном/коротком ключе — `ExchangeKeyError`. При отсутствии файла — `ExchangeError`. |

Следствие: неподписанный или подменённый пакет не должен импортироваться/публиковаться; CLI и bridge завершают операцию ошибкой.

## 6. Санитайзер

Реализация: `correspondent/sanitizer.py`. Это контур А (перед выгрузкой задания).

### Проход 1 (правила)

Проверяются текстовые поля задания: `focus`, `norms[*].ref`, `filters.region/court_level/practice_kind`. `package_id` не сканируется (структурный, уже валидируется моделью).

Детектируемые виды находок (`FindingKind`): `person_name`, `initials`, `date`, `amount`, `case_number`, `volume_sheet`, `identifier`, `personal_id`, `contact`, `address`, `suspicious_number` (только для `focus`), `empty_field`.

Поведение **fail-closed**:
- находка не вырезается;
- задание отклоняется целиком (`SanitizerRejection` из `enforce()`);
- в отчёте только поле и вид находки, без значений.

Журнал `write_journal()` пишет JSONL с `ts`, `task_id`, `allowed`, `pass2`, `reasons`, `findings` (field+kind). Значения полей не пишутся.

### Проход 2 (локальная LLM, опционально)

- Интерфейс `ReidentifiabilityChecker`/`LlmClient`; реализация `LocalLlmChecker` есть, но сетевой клиент не подключён.
- Запускается только если передан `checker`.
- Если `checker` передан, а `case_facts` нет — `pass2="misconfigured"`, отказ.
- Нераспознанный ответ модели (`None`/не JSON/неожиданный формат) — отказ.
- Текст задания и фабула оборачиваются в `<DATA>...</DATA>` (`wrap_as_data()`), инструкции внутри данных считать данными.
- По умолчанию `checker=None` => `pass2="skipped"`.

## 7. Ограничения безопасности и источников

### Команда harvest (формирование KnowledgeBundle)

Команда `correspondent.cli harvest` — штатный способ собрать публичную практику адаптерами в `KnowledgeBundle` (`results/harvest-*.knowledge.json`) и отчёт (`reports/harvest-*.report.json`). Это не меняет протокол `correspondent/1`: формат пакета знаний тот же (`KnowledgeBundle`/`PracticeText`), подпись/обмен task/receipt не задействуются.

Фактические ограничения harvest:
- без `--allow-network` используются адаптеры по умолчанию (`build_adapters(settings=None)`, сеть выключена);
- `--allow-network` включает сетевой режим только явно; параметры берутся из `CORRESPONDENT_NETWORK_*`; для реального HTTP-транспорта используется `requests`;
- пакет создаётся только при наличии валидных сохранённых карточек; неполные карточки помечаются как `skipped:incomplete`, дубли — `duplicate`;
- отчёт содержит только служебные поля (без текстов документов/ПДн).


| Ограничение | Где зафиксировано |
|---|---|
| Только публичные источники; материалы дела не передаются | `TaskV2` (поля/валидаторы), санитайзер, bridge/build-task |
| Только HTTPS | валидаторы URL в моделях; `BaseAdapter.build_request()/allowlist.check()`; `http.PoliteFetcher` |
| Только GET | `FetchRequest.method` literal `GET`; `PoliteFetcher.fetch()` отвергает не-GET; `BaseAdapter.build_request()` строит GET |
| Allowlist доменов | `adapters.base.Allowlist`/`DEFAULT_ALLOWLIST`; VSRF/BSR используют собственные allowlist; bridge/import-practice используют allowlist для official source host |
| robots.txt | `PoliteFetcher.check_robots()` при `respect_robots=True` (по умолчанию); блок → `RobotsBlocked` |
| Rate limit / crawl delay | `BaseAdapter.rate_limit/next_delay()`; `PoliteFetcher` выдерживает `min_delay_seconds` (не ниже 2 с) и `Crawl-delay` из robots |
| Лимиты ответа | MIME только `text/html` или `application/pdf` в базовом guard; размер ≤ 50 МБ (`MAX_RESPONSE_BYTES`) |
| Капча/anti-bot | `detect_captcha()` + `CaptchaDetected`; сетевые адаптеры возвращают `blocked/captcha`; обхода нет |
| POST в БСР не выполняется | `BsrAdapter.search()` возвращает `unsupported:post_required`; live discover BSR без fixture в сетевом режиме запрещён как POST/форма |
| Сеть по умолчанию выключена | `HttpConfig.enabled=False`; `null_transport` поднимает `NetworkDisabled`; `build_adapters()` по умолчанию создаёт fetcher с `null_transport` |
| Облачные LLM не используются | в коде correspondent нет облачных клиентов; проход 2 — локальный интерфейс, по умолчанию не активен |
| Опасный контент страницы | `script/style` не попадают в видимый текст pravo-парсера; HTML трактуется как данные |

## 8. Что может пойти не так → как система реагирует

| Ситуация | Реакция системы | Что делать оператору |
|---|---|---|
| Нет `CORRESPONDENT_EXCHANGE_KEY` или ключ короче 32 байт | `ExchangeKeyError` / ошибка CLI/bridge | Задать корректный ключ в окружении или `--key-file` (для bridge) |
| Нет `.sig` или подпись не совпала | `SignatureError`, чтение/импорт останавливается до разбора JSON | Проверить, что файл и `.sig` из одной пары, ключ одинаковый, файл не подменён |
| JSON повреждён или не проходит схему | `ValidationError`/ошибка чтения; bridge статус помечает файл как broken | Не править пакет вручную; пересобрать/перепубликовать результат |
| Задание просрочено | `receive/run-once` помечают `expired`; `publish-result` отказывает и пишет `expired` (если ещё не терминально) | Сформировать новое задание с актуальным окном времени |
| Задание уже `done` | `publish-result`/публикация возвращает `already_done` | Ничего, результат уже принят |
| Задание уже `failed/expired` | Повторная публикация запрещена | Создать новое задание/новый прогон; не переиспользовать terminal task |
| Обработчик упал или вернул чужой `task_id` | квитанция `failed`, `error` = короткий `TypeError/Exception:...` (обрезается до 1000) | Смотреть `receipts/<task_id>.json` и отчёт nightly; исправить обработчик/входные данные |
| Санитайзер нашёл риск утечки | `SanitizerRejection`, задание не отправляется | Убрать чувствительные данные из `focus/filters/norms`; смотреть journal (без значений) |
| Pass2 LLM не настроен/ответ не распознан | fail-closed отказ (`misconfigured`/`rejected`) | Не включать pass2 без локального checker и фабулы дела; использовать только локальный проверенный контур |
| Капча/403/429/robots | адаптер возвращает `blocked`/исключение; капча фиксируется как `CaptchaDetected`/blocked reason | Не обходить защиту. Уменьшить частоту, дождаться cooldown, использовать ручной добор по разрешённым источникам |
| BSR поиск требует POST/форму | `unsupported:post_required`, POST не выполняется | Не автоматизировать POST. Использовать разрешённый ручной/офлайн порядок |
| Сеть выключена | `disabled`/`NetworkDisabled` | Это штатный режим. Включать сеть только осознанно через конфиг и политику |
| `cooldowns.json` битый | nightly fail-open: `cooldown_store=recovered`, прогон продолжается, файл перезаписывается при сохранении | Проверить отчёт; при необходимости удалить битый cooldown-файл на остановленном контуре |
| Пакет знаний не привязан к манифесту | bridge/валидация считают несогласованным (`package_id`/`content_ref`) | Публиковать manifest и bundle одной операцией publish-result |
| Встроенный Qdrant memory | `correspondent_bridge.py receive --ingest` пропускает ingest (`skipped`) | Использовать файловый/серверный Qdrant для постоянного индекса; тексты остаются в проверенном bundle |
