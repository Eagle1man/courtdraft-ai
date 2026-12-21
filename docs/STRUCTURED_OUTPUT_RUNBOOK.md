# Runbook: контролируемая проверка `DRAFT_STRUCTURED_OUTPUT_ENABLED` (стенд v2)

Документ описывает **контролируемую проверку гипотезы** включения структурированного вывода драфта (`<answer>{JSON}</answer>`) на E2E-стенде v2. Это **не подтверждение production-ready** и не инструкция для production.

Связанные документы (контекст, не менять в рамках этого runbook):
- [PROJECT_STATUS.md](./PROJECT_STATUS.md) — фактический статус проекта и открытые риски.
- [HANDOFF.md](./HANDOFF.md) — что проверено/не проверено на стендах.
- [VM_E2E_STATUS.md](./VM_E2E_STATUS.md) — последний подтверждённый E2E-статус.
- [../AGENTS.md](../AGENTS.md) — ограничения продукта/разработки.

## Область и ограничения

- Стенд: **только v2**.
- Хост/путь (по handoff): `orlov@100.106.122.50`, каталог `/home/orlov/courtdraft-v2`, порт `8087`.
- Production `8086` (`/home/orlov/courtdraft`) **не трогать**.
- ВМ может быть недоступна по Tailscale (`ping`/SSH timeout). **Runbook применим после восстановления доступа к ВМ/стенду v2.** Если ВМ offline — остановиться на шаге 0 и не делать выводов о работоспособности флага.
- Только тестовое/обезличенное дело. Не логировать ПДн, тексты документов и содержимое дел.
- Флаг меняет поведение draft-контура: это проверка, а не «тихий» тумблер.

## Что именно проверяем

Флаг (см. `backend/app/config.py`):
- `DRAFT_STRUCTURED_OUTPUT_ENABLED` (default `false`) — включает structured-output режим.
- `DRAFT_STRUCTURED_OUTPUT_SCHEMA_VERSION` (default `v1`) — версия инструкции/схемы ответа.
- `DRAFT_STRUCTURED_MAX_REPAIRS` (default `1`) — максимум format-only repair попыток (только обёртка/JSON, без изменения фактов/дат/сумм/цитат).

Ожидаемый эффект при `true` (по коду `backend/app/agents/draft_agent.py`, `backend/app/services/draft_service.py`):
- в prompt draft-секции добавляется инструкция `<answer>{JSON}</answer>` со schema v1;
- в LLM request передаётся `json_schema` (если схема доступна);
- при невалидном JSON/обёртке выполняется **один** format-only repair (без переписывания фактов);
- plain-text repair loop для truncated/empty output **не используется** в structured-режиме;
- anchor-retry для plain-text (`SECTION_ANCHORS` повторная попытка с якорем) **отключён** в structured-режиме;
- `DraftService._apply_structured_validation` дополнительно валидирует raw structured-ответ секции, пишет audit `draft.structured_validation` и sidecar `run_metrics/structured_validation_*.json`;
- невалидная структура помечает секцию `needs_review` + gaps `STRUCTURED_OUTPUT_INVALID` / `STRUCTURED_OUTPUT:*`; текст драфта не переписывается валидацией;
- отсутствующий `raw_response` у секции (например rules/служебная секция) даёт статус `NO_RAW_RESPONSE` и не должен ломать валидацию.

Риски/ограничения (фиксировать в отчёте):
- возможны ложные `needs_review` из-за citation-контракта (строгая проверка цитат/ID/наличия quote в документе);
- модель может деградировать по качеству текста при жёстком JSON-формате;
- результат зависит от конкретной модели/промпта/дела; один прогон не доказывает стабильность;
- при `structured_output: ...` ошибке секция может стать пустой по тексту, но с `needs_review`/gap — это ожидаемое защитное поведение, не silent success.

## 0. Предусловия (до изменений)

1. Подтвердить доступ к стенду v2 (после восстановления сети/VPN/Tailscale):
   ```bash
   ping -n 2 100.106.122.50   # Windows
   ssh orlov@100.106.122.50 "echo ok"
   ```
   Если доступа нет — зафиксировать «ВМ offline / Tailscale unavailable», остановиться.

2. Зафиксировать, что работаем только со стендом v2:
   ```bash
   ssh orlov@100.106.122.50 "ls -ld /home/orlov/courtdraft-v2 /home/orlov/courtdraft && ss -ltnp | grep ':808'"
   ```
   Ожидаемо: 8087 — v2, 8086 — production (не трогаем).

3. Зафиксировать исходное состояние v2:
   ```bash
   ssh orlov@100.106.122.50 "cd /home/orlov/courtdraft-v2 && git rev-parse --short HEAD && git status --short"
   ssh orlov@100.106.122.50 "curl -sS http://127.0.0.1:8087/api/health"
   ssh orlov@100.106.122.50 "cd /home/orlov/courtdraft-v2 && grep -nE '^(DRAFT_STRUCTURED_OUTPUT_ENABLED|DRAFT_STRUCTURED_OUTPUT_SCHEMA_VERSION|DRAFT_STRUCTURED_MAX_REPAIRS)=' .env.e2e-civil || true"
   ```
   Сохранить вывод в локальный артефакт отчёта (без ПДн).

## 1. Резервная копия конфигурации

```bash
ssh orlov@100.106.122.50 "cd /home/orlov/courtdraft-v2 && cp -a .env.e2e-civil .env.e2e-civil.bak.$(date +%Y%m%d-%H%M%S)"
ssh orlov@100.106.122.50 "cd /home/orlov/courtdraft-v2 && ls -la .env.e2e-civil .env.e2e-civil.bak.* | tail -n 5"
```

Не копировать/не публиковать содержимое `.env` (может содержать секреты). Для отчёта — только имена файлов и diff по трём ключам.

## 2. Включение флага (только нужные ключи)

Изменить **только**:
- `DRAFT_STRUCTURED_OUTPUT_ENABLED=true`
- `DRAFT_STRUCTURED_OUTPUT_SCHEMA_VERSION=v1` (явно зафиксировать)
- `DRAFT_STRUCTURED_MAX_REPAIRS=1` (явно зафиксировать)

Пример (осторожно, без перезаписи других строк):
```bash
ssh orlov@100.106.122.50 "cd /home/orlov/courtdraft-v2 && python3 - <<'PY'
from pathlib import Path
p = Path('.env.e2e-civil')
text = p.read_text(encoding='utf-8')
updates = {
    'DRAFT_STRUCTURED_OUTPUT_ENABLED': 'true',
    'DRAFT_STRUCTURED_OUTPUT_SCHEMA_VERSION': 'v1',
    'DRAFT_STRUCTURED_MAX_REPAIRS': '1',
}
lines = text.splitlines()
seen = set()
out = []
for line in lines:
    if '=' in line and not line.lstrip().startswith('#'):
        k = line.split('=', 1)[0].strip()
        if k in updates:
            out.append(f'{k}={updates[k]}')
            seen.add(k)
            continue
    out.append(line)
for k, v in updates.items():
    if k not in seen:
        out.append(f'{k}={v}')
p.write_text('\n'.join(out) + '\n', encoding='utf-8')
print('ok')
PY"
```

Проверить diff только по этим ключам:
```bash
ssh orlov@100.106.122.50 "cd /home/orlov/courtdraft-v2 && grep -nE '^(DRAFT_STRUCTURED_OUTPUT_ENABLED|DRAFT_STRUCTURED_OUTPUT_SCHEMA_VERSION|DRAFT_STRUCTURED_MAX_REPAIRS)=' .env.e2e-civil"
```

## 3. Перезапуск только стенда v2

Перезапускать только сервис/контейнер v2 (порт 8087). Не трогать 8086.

Точный способ зависит от того, как v2 поднят на ВМ (systemd/docker compose). Перед перезапуском зафиксировать команду запуска:
```bash
ssh orlov@100.106.122.50 "docker ps --format 'table {{.Names}}\t{{.Ports}}\t{{.Status}}' | grep 8087 || true"
ssh orlov@100.106.122.50 "systemctl --user list-units --type=service | grep courtdraft || true"
```

Далее использовать **тот же** механизм, которым v2 обычно обслуживается (не изобретать новый). После перезапуска:
```bash
ssh orlov@100.106.122.50 "curl -sS http://127.0.0.1:8087/api/health"
```
Критерий: health отвечает, сервис v2 жив, production 8086 не перезапускался.

## 4. Один контролируемый прогон

Использовать **тестовое дело** (обезличенное), не production-материалы. Предпочтительно существующее тестовое дело на стенде; если используется стандартный кейс, убедиться, что в нём нет ПДн.

Рекомендуемый минимум (адаптировать под фактический API стенда):
1. Создать/выбрать тестовое дело.
2. Загрузить минимальный набор тестовых документов (или использовать уже загруженные тестовые).
3. Запустить генерацию драфта **один раз**.
4. Зафиксировать идентификаторы `case_id`/`draft_id`/`job_id` (если есть) для сбора артефактов.

Не запускать массовые/параллельные прогоны и не включать другие экспериментальные флаги.

## 5. Сбор артефактов (без ПДн)

Собрать только технические артефакты:
- HTTP статус/ответ генерации (без тела документов).
- Статус дела/драфта в API.
- Verification status / needs_review / gaps (особенно `STRUCTURED_OUTPUT_*`, `structured_output:*`).
- Audit события `draft.structured_validation` (action, status, errors/warnings counts/codes, actor, timestamp) — без текста документов.
- Sidecar `run_metrics/structured_validation_*.json` для прогона.
- Фрагменты логов приложения с маркерами `Structured validation`, `structured_output`, `draft.structured_validation` (без ПДн).

Примеры команд (уточнить пути по факту):
```bash
ssh orlov@100.106.122.50 "cd /home/orlov/courtdraft-v2 && find backend/data -name 'structured_validation_*.json' | tail -n 10"
ssh orlov@100.106.122.50 "cd /home/orlov/courtdraft-v2 && grep -n 'draft.structured_validation\|Structured validation\|structured_output' <фактический_лог_сервиса> | tail -n 100"
```

Если лог пишется в stdout контейнера — использовать `docker logs --tail 200 <container_v2>`.

В отчёте не приводить: ФИО, адреса, номера дел реальных лиц, тексты документов, цитаты из документов, полные prompts/responses с ПДн.

## 6. Критерии оценки прогона

Фиксировать как наблюдения (не «успех/продакшен»):

| Проверка | Ожидание | Плохой сигнал / стоп |
|---|---|---|
| Health после рестарта | 200/OK | сервис не поднялся, 5xx, health degraded по критичным компонентам |
| Генерация завершилась | draft создан, есть статус | таймаут/500/пустой ответ API |
| Structured sidecar создан | есть `structured_validation_*.json` | sidecar отсутствует при включённом флаге |
| Audit событие | есть `draft.structured_validation` | событие отсутствует (если аудит включён) |
| Gaps | понятные `STRUCTURED_OUTPUT_*`/`structured_output:*` при проблемах | молчаливое повреждение текста без needs_review |
| Текст/needs_review | при невалидной структуре текст не переписан валидацией, секция помечена review | потеря текста без маркера review или падение пайплайна |
| Citation noise | единичные объяснимые ошибки цитирования | массовые ложные needs_review на нормальном тестовом деле |

## 7. Стоп / откат

Немедленный откат (возврат на `false`), если:
- v2 не поднимается после изменения env;
- `/api/health` не OK после рестарта;
- генерация падает с 500/исключением на базовом тестовом деле;
- наблюдается массовая деградация (все секции invalid/пустые) без понятной причины;
- есть риск записи/утечки ПДн в логи при сборе артефактов.

### Процедура отката

1. Вернуть значения:
   - `DRAFT_STRUCTURED_OUTPUT_ENABLED=false`
   - (опционально оставить schema version/max repairs как были, но безопаснее вернуть исходные значения из backup)
2. Перезапустить **только** v2 тем же механизмом.
3. Проверить `curl -sS http://127.0.0.1:8087/api/health`.
4. Выполнить один smoke-прогон/проверку health+простой запрос после отката.
5. Зафиксировать факт отката и причину.

Команда возврата (минимально):
```bash
ssh orlov@100.106.122.50 "cd /home/orlov/courtdraft-v2 && cp -a .env.e2e-civil .env.e2e-civil.broken.$(date +%Y%m%d-%H%M%S) && sed -i 's/^DRAFT_STRUCTURED_OUTPUT_ENABLED=.*/DRAFT_STRUCTURED_OUTPUT_ENABLED=false/' .env.e2e-civil && grep -n '^DRAFT_STRUCTURED_OUTPUT_ENABLED=' .env.e2e-civil"
```
После этого — рестарт только v2.

## 8. Что приложить к отчёту

- Дата/время проверки, кто выполнял.
- Подтверждение: ВМ доступна / недоступна (если недоступна — runbook не выполнялся).
- `git rev-parse --short HEAD` на v2 до/после (ожидаемо без изменений).
- Значения трёх env-ключей до/после.
- Результат health до/после.
- ID тестового прогона (case/draft/job) без ПДн.
- Статусы: generation/verification/needs_review/gaps.
- Наличие/содержимое (только коды/статусы) `structured_validation` sidecar и audit.
- Решение: `оставить false` / `допустимо повторить тест` / `нужен фикс`.
- Явная пометка: «проверка гипотезы на стенде v2, не production-ready».

## Примечание о ссылках

Этот runbook ссылается на [PROJECT_STATUS.md](./PROJECT_STATUS.md) и [HANDOFF.md](./HANDOFF.md). Обратные ссылки из этих файлов не добавлялись, потому что в задаче они указаны как read-only.
