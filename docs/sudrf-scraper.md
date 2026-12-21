# SUDRF Scraper на ВМ: установка, запуск, импорт

Дата: 03.12.2026. ВМ: `rector-vm` (Tailscale `100.106.122.50`), пользователь
`orlov`. Проект парсера: `/opt/sudrfscraper`, выгрузки: `/srv/sudrf/results`.

## Что установлено

- OpenJDK 17, Maven wrapper (сборка `./mvnw -DskipTests package`);
- Firefox 161 (Mozilla tarball в `/opt/firefox`, симлинк `/usr/local/bin/firefox`);
- geckodriver 0.37.1 в `/usr/local/bin` и в `src/main/resources/linux/geckodriver`;
- Xvfb (запуск через `xvfb-run`: приложение открывает стартовую страницу браузером);
- systemd-служба `sudrfscraper`, порт **18080** на `127.0.0.1`.

Официальный `Dockerfile` не используется: он собирает образ и запускает
живой тест, а не приложение. Свой Docker-образ не делали — на ВМ уже есть
Java и Firefox, bare-metal проще для отладки geckodriver.

## Почему порт 18080

Порты 8080/8081 на ВМ заняты рабочим стендом CourtDraft. В `scraping.html`
адрес WebSocket был жёстко `ws://localhost:8080/ws`; он заменён на 18080.
Порт наружу не публикуется: UI открывается только через SSH-туннель.

```bash
ssh -i ~/.ssh/id_ed25519_vm -L 18080:127.0.0.1:18080 orlov@100.106.122.50
# затем http://localhost:18080/
```

## Патчи, без которых парсер не работает в 2026

Сайты судов перешли на HTTPS и отдают CAPTCHA чаще, чем записано в
конфиге 2024 года. В `/opt/sudrfscraper` внесены минимальные правки:

1. `RequestBuilder` — URL принудительно переводится на `https://`,
   убран ручной заголовок `Host` (дублирование ломало запрос).
2. `CaptchaPropertiesConfigurator` — data-URI картинки чистится от пробелов
   перед Base64; без этого `Base64.getDecoder()` падал на `data: image/png`.
3. `SUDRFScraperApplication.openStartPage` — стартовая страница открывается
   с `http://localhost:18080/`, ошибка Selenium больше не убивает `main`.
4. Конфиг суда `83RS0001`: `hasCaptcha=true` — иначе второй проход не
   переходил в `CaptchaStrategy`.

Патчи не отправлены в upstream; при обновлении репозитория их нужно
перенести заново.

## Запуск задания

Приложение принимает HTTP-запросы (недокументированный API):

```bash
curl -X POST http://127.0.0.1:18080/check_request \
  -H 'Content-Type: application/json' -H 'Selected-Language: ru' \
  --data @job.json
curl http://127.0.0.1:18080/init
```

`job.json` для гражданских дел первой инстанции:

```json
{
  "article": {"partOfCas": "", "mosgorsudCode": "", "field": "CIVIL"},
  "meta": {
    "name": "pilot-79-2026",
    "chosenDirectory": "/srv/sudrf/results",
    "regions": ["79"],
    "levels": ["DISTRICT"],
    "filterMode": "soft",
    "needToContinue": false
  },
  "instances": ["FIRST"],
  "chosenDump": "JSON",
  "field": "CIVIL",
  "connectionInf": null,
  "startDate": "01/01/2026",
  "endDate": "01/12/2026",
  "entryStartDate": "",
  "entryEndDate": "",
  "text": ""
}
```

Даты — `dd/MM/yyyy`. Пустой `partOfCas` означает все гражданские дела
(парсер сам не рекомендует так делать на больших регионах). Один процесс —
одно задание: после завершения `curl http://127.0.0.1:18080/finish`
(процесс завершится, systemd поднимет его снова), либо `systemctl restart`.

Результат: `/srv/sudrf/results/<project>/<project>.json` — JSONL, один
объект на строку: `cui`, `caseNumber`, `name` (суд), `judge`, `steps`,
`sides`, `text` (полный судебный акт), `links`.

## CAPTCHA

- Ручная. Приложение отправляет PNG в WebSocket `/captcha` и ждёт код.
- Код живёт около 30 секунд: пока картинку копируют и читают, он истекает.
  На практике нужен быстрый цикл «картинка → код → submit».
- `POST /submit_captcha` с `{"captcha":"12345"}`.
- Кэш по региону: `src/main/resources/captcha/captcha<region>.properties`,
  значение `код&captchaid`. После неудачной попытки файл нужно удалить,
  иначе парсер повторяет тот же неверный код.
- Полностью безлюдный сбор невозможен: 51 регион имеет суды с CAPTCHA,
  остальные — по снимку конфига 2024 года.

Вспомогательный watcher (вне репозитория, на ВМ):

```text
/home/orlov/watch_captcha.py  — подписка на /captcha, сохраняет PNG в /home/orlov/captcha
/home/orlov/venv             — venv с websockets
```

## Импорт выгрузки в проект

```bash
cd backend
python scripts/sudrf_import.py \
  --input /path/to/<project>.json \
  --out ../data/cases/originals
```

Скрипт:

- читает JSONL/JSON, берёт только дела с текстом акта не короче 500 знаков;
- делает `00_case_info`, `05_protocol` (из `steps`), `06_court_findings`;
- обезличивает ФИО, адреса, паспорта, телефоны; номер дела и CUI сохраняет
  (публичные идентификаторы, нужны для трассировки);
- дедуплицирует по каталогу, при совпадении номера добавляет суффикс.

Дальше — обычный путь: `scripts/gold_sources.py` → `data/gold/source` →
разметка → Gold. Текст акта — это **готовый ответ**, а не материалы дела:
для обучения извлечению фактов и few-shot он годится, для проекта решения
по тому же делу — нет (утечка ответа).

## Ограничения и риски

- Конфиг судов — снимок 2024 года; часть сайтов переехала, часть отдаёт
  CAPTCHA без флага.
- Скорость: 2–4 потока, в REQUEST-режиме без паузы; на больших регионах
  это заметная нагрузка. Для постоянного сбора — один регион + одна
  категория + короткий период, ночью, с паузами.
- `BLOCKED`/`CONNECTION_ERROR` в `*_summary.txt` — сигнал остановиться,
  а не повторять.
- 262-ФЗ делает судебные акты открытыми, но не отменяет защиту ПДн и
  правила сайтов. Сырые выгрузки не коммитить, не пересылать, не
  логировать тексты.
- UI парсера без аутентификации: только `127.0.0.1` + SSH-туннель.
