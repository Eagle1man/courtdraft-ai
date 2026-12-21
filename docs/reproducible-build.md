# Воспроизводимая сборка

## Источник правды

Исходный код проекта находится в репозитории, а не в рабочей установке
`C:\Pomoshnik-v-sude`. Рабочая установка использовалась только как источник
утерянных модулей при восстановлении сборки.

На 2026-11-25 в репозиторий перенесено 135 файлов backend: 107 отсутствующих
модулей и 26 отличающихся файлов. Не переносились:

- `.env`;
- ключи и секреты;
- дела и документы;
- логи;
- `__pycache__`.

Список отсутствующих модулей включал `api/routes/claims.py`,
`api/routes/speech.py`, `drafting/claim_builder.py`, `licensing/*`, `auth/*`,
`harnesses/*`, `services/case_evidence_*`, `schemas/claim.py` и другие.

## Окружение

Целевой runtime: Python 3.12.10. Точные версии зависимостей зафиксированы в
`installer/requirements.lock.txt` (94 пакета, снято с рабочего runtime). Опциональные веса OCRia-nano-1 не входят в lock и скачиваются отдельно: `lit models pull ocria-nano`.

Установка:

```powershell
python -m pip install -r installer/requirements.lock.txt
```

## Проверка сборки

Из каталога `backend`:

```powershell
python -m compileall -q app
python -c "import app.main; print('IMPORT_OK')"
```

Из корня проекта:

```powershell
python scripts/check_reproducible_build.py
python backend/scripts/acceptance_claim.py
```

Ожидаемый результат:

- `compileall` — без ошибок;
- `IMPORT_OK`;
- `check_reproducible_build.py` — `REPRODUCIBLE_BUILD_OK`;
- `acceptance_claim.py` — `PASS 25/25`, A25 `d3d5e59d8e2b72c5`.

## Контроль качества

Из каталога `backend`:

```powershell
python -m ruff check app tests scripts
python -m mypy app --strict --follow-imports=silent --show-error-codes
$env:LICENSE_REQUIRED='false'
$env:TESSERACT_CMD='C:\Program Files\Tesseract-OCR\tesseract.exe'
$env:TESSDATA_PREFIX='C:\Pomoshnik-v-sude\runtime\tessdata'
python -X utf8 -m pytest -q
```

OCR-переменные задают локальный Tesseract и русскую модель `rus`; облачные
провайдеры для этой приёмки не используются. Полный приёмный прогон также
включает реальный OCR, переиндексацию после маскирования, PII-аудит и
браузерный сценарий `scripts/browser_acceptance.py`.

## Запуск

Локально:

```powershell
$env:PASSPORT_LLM_MODE='mock'
python -X utf8 backend/app/main.py
```

Рабочая установка использует `PASSPORT_LLM_MODE=host` и `.env` с ключом.
Секреты в репозиторий не попадают.

## Результат приёмки T-1079 (2026-11-25)

- Полный `pytest`: `1654 passed, 4 skipped`; пропуски относятся к отсутствующим
  локальным материалам, реальный OCR выполнен.
- Реальный OCR: `5 passed`; PII/masking/reindex: `18 passed`.
- Браузерный сценарий: `BROWSER_ACCEPTANCE_OK`, сырых PII нет в DOM, network
  и storage.
- `/api/health`: HTTP 200, `DEGRADED` только из-за необязательной БД в
  изолированном smoke-окружении.
- `docker-compose config --quiet`: код 0; локальный Compose v1 предупреждает,
  что `deploy` применяется только при swarm-развёртывании.

## Известное расхождение

В рабочей установке инсталляционные файлы имеют другие имена
(`pomoshnik-v-sude.iss`, `installer/pomoshnik-service.xml`), чем в репозитории
(`courtdraft.iss`, `installer/vendor/courtdraft-service.xml`). Это не влияет на
backend/frontend, но должно быть отдельно проверено при подготовке установщика.
