# Firecrawl Local как внешний offline-инструмент: аудит безопасности

Дата: 2026-12-07
Статус: analysis only. Firecrawl не добавлялся в зависимости, runtime, MCP или CKB.
Вердикт: УСЛОВНО ДОПУСТИМ как внешний изолированный инструмент для публичных
не-ПДн материалов; для материалов дел/ПДн — НЕДОПУСТИМ по умолчанию.

## 1. Что такое Firecrawl Local

- Web-scrape/crawl API, выдаёт Markdown; self-host через Docker Compose,
  API по умолчанию `http://localhost:3002`.
- Проверенный в документации релиз: `v2.11.162` (main может расходиться).
- Лицензия: AGPL-3.0 (CONFIRMED).
- Компоненты compose: `api` (Node), `playwright-service` (Chromium),
  `redis:alpine`, `rabbitmq:3-management`, `nuq-postgres` (Postgres+pg_cron),
  опционально `foundationdb` + init. Сеть `backend` bridge.
- Установка: clone, checkout тега, `.env` (`USE_DB_AUTHENTICATION=false`,
  `POSTGRES_*`), `docker compose up --build -d`, smoke `POST /v2/scrape`.
- Сборка тянет из сети: Docker base images, apt, pnpm, Playwright Chromium,
  Rustup, Go modules, FoundationDB .deb. Часть артефактов pin по digest/sha256,
  часть (npm/go) — только lockfile.

## 2. Offline / исходящие соединения

- Полностью offline «из коробки» — нет: для работы нужна сеть к целевым
  сайтам, для установки — реестры/зеркала (HYPOTHESIS/UNKNOWN, динамический
  аудит не проводился).
- Scraping всегда делает исходящие запросы к целевым сайтам (CONFIRMED).
- Опциональные внешние потоки (CONFIRMED по env):
  `OPENAI_API_KEY/BASE_URL`, `SEARXNG_ENDPOINT`, `PROXY_SERVER`,
  `SELF_HOSTED_WEBHOOK_URL`, `OTEL_EXPORTER_OTLP_ENDPOINT`.
- OTel — opt-in, по умолчанию endpoint не задан.
- Явного авто-обновления/phone-home не найдено, но полный код не аудирован
  (UNKNOWN).

## 3. Supply-chain риски

- `redis:alpine`, `rabbitmq:3-management` — плавающие теги.
- `nuq-postgres` `FROM postgres:${PG_MAJOR}` — плавающий minor.
- Закомментированные `ghcr.io/...:latest` — риск случайного включения.
- Сборка из исходников выполняет apt/pnpm/Playwright/Rust/Go install scripts.
- `npx -y @latest` в проверенных self-host файлах не найден, но в экосистеме
  Firecrawl встречается; использовать нельзя.
- Pin по тегу лучше main, но не даёт SBOM/provenance; подписи не проверялись.

## 4. Безопасность браузера

- URL: только http/https (`validateUrl`).
- SSRF в API: блокировка private IP/localhost до dispatch и на connect;
  отключается `ALLOW_LOCAL_WEBHOOKS=true`; при `PROXY_SERVER` socket-проверка
  не видит destination — ответственность на proxy.
- SSRF в Playwright: `assertSafeTargetUrl` + DNS-resolve проверка public
  unicast; локальный proxy-chain с pinned DNS lookup.
- JS целевой страницы выполняется в реальном Chromium (штатно).
- Chromium запускается с `--no-sandbox --disable-setuid-sandbox`: браузерная
  изоляция ослаблена; контейнер запускается под `USER node`, есть `cap_drop`.
- API по умолчанию без auth (`USE_DB_AUTHENTICATION=false`): любой, кто
  достигнет порта 3002 в доверенной сети, может заставить сервис ходить по
  URL. Наружу не выставлять.
- DNS rebinding/edge cases и escape при `--no-sandbox` не доказаны — UNKNOWN.

## 5. Секреты

- Self-host без DB auth не требует API key; `fc-...` — типичный cloud-ключ.
- Секреты только в локальном `.env`/secret store вне git; не в коде, тестах,
  логах, коммитах, MCP/CKB-конфиге, URL.
- Минимальный scope, короткий TTL, ротация. В логах Firecrawl наличие
  ключей/URL не аудировано — UNKNOWN, поэтому токены не передавать в URL.
- В репозитории CourtDraft `fc-...` быть не должно ни в каком виде.

## 6. Соответствие LOCAL ONLY

Firecrawl может отправить данные наружу, если:
1. целевой сайт внешний (это суть инструмента);
2. включены LLM-фичи с внешним `OPENAI_*`;
3. задан `SELF_HOSTED_WEBHOOK_URL`;
4. задан `OTEL_EXPORTER_OTLP_ENDPOINT`;
5. задан внешний `PROXY_SERVER`/`SEARXNG_ENDPOINT`;
6. при сборке — сеть к реестрам (supply-chain, не контент дел).

Как запретить: egress deny-by-default на хосте/контейнерах; API только на
`127.0.0.1`; не задавать `OPENAI_*`, webhook, OTel, proxy, SearXNG;
`ALLOW_LOCAL_WEBHOOKS=false`; не подавать ПДн; логи в изолированное место.

## 7. Условия допустимости

1. Firecrawl вне `D:\courtdraft-ai-t1079`; нет импортов/вызовов из продукта.
2. Только self-host, не cloud; никаких cloud `fc-...` в рабочем контуре.
3. Отдельная VM/хост/контур; firewall egress default-deny; API bind
   `127.0.0.1`; разрешены только утверждённые публичные домены.
4. Пустые `OPENAI_*`, `SEARXNG_*`, webhook, OTel, внешний proxy.
5. В Firecrawl — только публичные не-ПДн тексты; материалы дел не подавать.
6. Фиксированный тег, pinned digests, локальное зеркало образов; никаких
   `latest`/`npx -y @latest`; изолированная сборка; SBOM при наличии.
7. Секреты вне git/логов/URL; минимальный scope; ротация.
8. Не использовать unauth baseline вне доверенной сети; учесть `--no-sandbox`;
   контейнеры непривилегированные, без лишних mounts.
9. Приёмка: в изолированной сети нет лишних исходящих; логи без ПДн/секретов;
   корпус очищен от ПДн и хранится отдельно.

## 8. Red flags — использовать нельзя

- Встраивание Firecrawl в репозиторий/зависимости/MCP/runtime/CKB.
- Firecrawl Cloud или внешние ключи в контуре с данными проекта.
- Передача материалов дел, ПДн, закрытых документов, внутренних URL.
- Включённые внешние LLM/webhook/OTel/proxy/SearXNG без контроля.
- `ALLOW_LOCAL_WEBHOOKS=true` или ослабление SSRF в недоверенной сети.
- Открытый наружу `:3002` без auth/TLS/сетевых ограничений.
- Плавающие образы/`latest`/`npx -y @latest`/сборка из main.
- Отсутствие egress-контроля.
- Невозможность доказать отсутствие утечки в логи/внешние системы.

## 9. Безопасный паттерн (если инструмент вообще нужен)

- Отдельная машина/VM, только публичные судебные акты по whitelist доменов.
- Результат (Markdown) — ручная/автоматическая проверка ПДн перед переносом.
- В рабочий контур переносится только очищенный derived corpus; source of
  truth и CKB остаются по правилам проекта, без зависимости от Firecrawl.

## 10. Что осталось UNKNOWN (нужен hands-on аудит)

Полный перечень runtime-соединений (динамический анализ трафика); логирование
контента/URL/заголовков; скрытая телеметрия в непросмотренных модулях; защита
от DNS rebinding/escape при `--no-sandbox`; юридическая допустимость
скрейпинга конкретных источников.
