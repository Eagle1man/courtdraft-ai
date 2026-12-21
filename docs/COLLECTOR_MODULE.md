

## Fetch (allowlist)

`collector_package.py fetch` скачивает материал по явному URL из allowlist (`https`), сохраняет в `files/`, считает SHA-256, фиксирует `retrieved_at/source_url/content_type` в manifest. Статус `verified=false` по умолчанию: перед использованием требуется ручная проверка источника/редакции.

Пример:

```bash
python scripts/collector_package.py fetch --package-dir ./pkg --item-id law-gk-309 --source-url https://pravo.gov.ru/... --allow-host pravo.gov.ru --ext html
```
