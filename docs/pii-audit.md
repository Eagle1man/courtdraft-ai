# Расширенный аудит PII

Endpoint `GET /api/cases/{case_id}/masking/audit?student_code=...` проверяет:

- `CaseDocument.text` и `metadata`;
- `DocumentChunk.text`;
- `EvidenceItem.content` и `source`;
- `FactRegistry.payload`;
- `CasePassportRecord.payload`;
- `CaseDeviation.payload`;
- `Feedback.draft_text`, `comment`, `author_name`;
- тексты и цитаты версий проекта;
- `Verification.issues`;
- файлы `originals/<case_id>`, `masking/<case_id>` и `documents/<case_id>`:
  имена и извлечённый текст DOCX/PDF/TXT/JSON, включая локальный OCR для сканов.

В ответе нет сырых персональных данных: только категория, токен, HMAC-отпечаток, confidence и расположение. Путь к файлу также хэшируется, чтобы имя файла не стало утечкой PII.

Оригиналы сохраняются отдельно и **включаются** в аудит. Поэтому после маскирования рабочая копия может быть чистой, а общий отчёт — `clean=false`, если в защищённом оригинале остаются PII. Это ожидаемый fail-closed результат: аудит не скрывает вторую копию данных. Файл, который не удалось прочитать или извлечь, помечается `unaudited_file` и также не считается чистым.

## Проверка

```powershell
cd backend
python -m pytest tests/test_masking_audit.py tests/test_masking_reindex.py -q
```

Тесты создают дело с сырым ФИО и РПО, проверяют, что аудит видит PII в оригинале, но не выводит сырые значения и путь в ответе. После маскирования рабочая копия чиста, а находки в защищённом оригинале остаются видимыми.
