# CourDraft AI — backend

FastAPI-сервис подготовки проекта судебного акта. Общее описание проекта,
ограничения и порядок запуска — в [корневом README](../README.md).

## Установка

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e .
```

`readme` в `pyproject.toml` указывает на этот файл намеренно: ссылка на
`../README.md` не позволяет поставить пакет из каталога `backend`
(бэкенды сборки запрещают пути за пределами проекта).

## Проверки

```powershell
.venv\Scripts\python.exe -m pytest
.venv\Scripts\ruff.exe check app tests
.venv\Scripts\mypy.exe app
```
