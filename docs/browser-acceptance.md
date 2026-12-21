# Браузерная приёмка

Сценарий `scripts/browser_acceptance.py` поднимает backend на отдельном порту
`8019` с временной SQLite, загружает синтетический DOCX и проверяет UI:

1. вход по коду участника `S01`;
2. выбор дела;
3. открытие раздела «Защита персональных данных»;
4. предпросмотр маскирования;
5. подтверждение человеком;
6. применение;
7. скачивание маскированной копии.

Проверяется отсутствие сырых PII:

- в DOM;
- в `localStorage` / `sessionStorage`;
- в сетевых запросах и ответах;
- в скачанном DOCX.

```powershell
python scripts/browser_acceptance.py
```

Ожидаемый вывод: `BROWSER_ACCEPTANCE_OK`.

Артефакты:

- `C:\Users\diorl\AppData\Local\Temp\opencode\browser_acceptance\browser_report.json`;
- `masking_ui.png`;
- `masked_download.docx`.

Если сырые PII обнаружены в любом из контуров, сценарий завершается кодом `2`.
