# Две версии продукта: civil и criminal

Один репозиторий, один backend, два профиля поставки. Профиль задаётся
переменной `PRODUCT_PROFILE` — это не два разных кода, а две конфигурации
одной сборки.

| | Гражданская | Уголовная |
|---|---|---|
| `PRODUCT_PROFILE` | `civil` | `criminal` |
| Порт | 8081 | 8082 |
| URL на ВМ | `http://10.19.20.20:8081/app/` | `http://10.19.20.20:8082/app/` |
| Данные | `data/cases/civil` | `data/cases/criminal` |
| Qdrant | `data/qdrant/civil` | `data/qdrant/criminal` |
| Кэш ответов | `data/cache/civil.sqlite` | `data/cache/criminal.sqlite` |
| API | `/api/cases/*/draft`, claim, passport, facts, demo | `/api/criminal/*` |

Общие для обеих версий: `/api/health`, `/api/cases`, `/api/masking`,
`/api/feedback`. В уголовном профиле отключены гражданские маршруты генерации
иска/решения, чтобы нельзя было случайно собрать не тот документ.

Обратная совместимость: старый флаг `CRIMINAL_ENABLED=true` по-прежнему
добавляет криминальный роутер к гражданскому процессу. Новые установки
должны использовать `PRODUCT_PROFILE=criminal`.

## Запуск локально

```powershell
.\scripts\run_civil_profile.ps1      # порт 8081
.\scripts\run_criminal_profile.ps1   # порт 8082, нужен CRIMINAL_VAULT_SECRET
```

Скрипты сами выставляют профильные каталоги и переменные окружения.

## Проверка

`/api/health` содержит компонент `Profile` со значением `civil` или
`criminal`. Корень API (`/api`) тоже возвращает `profile`.

## ВМ

Готовы два unit-файла:

- `deploy/courtdraft-civil.service` — порт 8081;
- `deploy/courtdraft-criminal.service` — порт 8082.

Секрет vault для уголовного профиля задаётся отдельным drop-in
`/etc/systemd/system/courtdraft-criminal.service.d/vault.conf`, который
не хранится в репозитории.

**Выкладка на ВМ не выполнялась**: нужна авторизация по SSH и явное
разрешение. До этого стенд работает в прежней конфигурации.
