# Локальный OCR для маскирования сканов

Маскирование сканированных PDF требует локального Tesseract. Облачные OCR/LLM не используются.

## Переменные окружения

```powershell
$env:TESSERACT_CMD = 'C:\Program Files\Tesseract-OCR\tesseract.exe'
$env:TESSDATA_PREFIX = 'C:\Pomoshnik-v-sude\runtime\tessdata'
```

`TESSERACT_CMD` задаёт явный путь, если бинарник отсутствует в `PATH`.
`TESSDATA_PREFIX` должен содержать `rus.traineddata`, `eng.traineddata` и `osd.traineddata`.

## Проверка

```powershell
& $env:TESSERACT_CMD --list-langs
```

Ожидаемый вывод включает `eng`, `osd`, `rus`.

```powershell
cd backend
python -m pytest tests/test_ocr_real_masking.py -q
```

Тест создаёт синтетический скан с известными персональными данными,
маскирует его, повторно распознаёт результат и требует отсутствия остаточных PII.

## Fail-closed

Если OCR недоступен или распознал пустую страницу с изображением,
маскирование завершается ошибкой и файл не сохраняется как безопасный.
