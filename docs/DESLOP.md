# Архитектурный линтер deslop-please

Инструмент проверяет структуру кода по принципам *A Philosophy of
Software Design*: глубокие модули, узкие интерфейсы. Для нашего Python-кода
используется форк с поддержкой Python:

- оригинал: `github.com/deterministic-machines/deslop-please` (MIT, Rust);
- порт: `github.com/Bor4brn/deslop-please` (MIT, Python/TS/JS).

## Установка на этой машине (Windows, без Visual Studio)

MSVC-линкер `link.exe` отсутствует, поэтому собираем через GNU-таргет:

```powershell
winget install -e --id Rustlang.Rustup --accept-source-agreements
winget install -e --id MSYS2.MSYS2 --accept-source-agreements
C:\msys64\usr\bin\bash.exe -lc "pacman -S --noconfirm mingw-w64-x86_64-gcc"
rustup toolchain install stable-x86_64-pc-windows-gnu --profile minimal
$env:PATH = "C:\msys64\mingw64\bin;$env:PATH"
cargo +stable-gnu install --git https://github.com/Bor4brn/deslop-please deslop-please
npm install -g @sourcegraph/scip-python
```

Если Visual Studio Build Tools с C++ уже стоят, можно обычный
`cargo install --git ... deslop-please`.

## Запуск

```powershell
cd D:\courtdraft-ai-t1079
deslop-please --language python
deslop-please --language typescript   # frontend, если нужно
```

Индекс `scip-python` кэшируется и пересобирается только при изменении
исходников. Тесты, фикстуры, виртуальные окружения и сгенерированные файлы
не читаются.

## Находки 27.11.2026

Полный `backend` не индексируется: `scip-python` падает по памяти около
2,8 ГБ даже при `NODE_OPTIONS=--max-old-space-size=6144`. Проверен снимок
модулей `app/{corpus,pageindex,civil,criminal}` в
`artifacts/deslop-subset/` — это не весь проект, а диагностический срез.

Итог: **0 ошибок**, `deslop-please: ok` (было 9).

Как устраняли:
1. Поля `AnalysisResult` сделаны приватными, добавлены узкие методы записи
   и view-методы чтения; API и тесты переведены на них — осталось 6 ошибок.
2. Вся оркестрация перенесена внутрь `AnalysisResult.run()`: модульная
   `run_analysis()` теперь только проверяет vault, создаёт объект и зовёт
   метод. Все записи в состояние происходят внутри класса — линтер больше
   не видит утечек. Allow-файл не использовался.

Проверка: `deslop-please --language python` в срезе → `ok`, exit 0.

## Что делать с находками

Не гасить через `--update-allow`. Сначала понять слой абстракции:

- `module-cycle`, `tangle` — кто должен знать о ком, нарисовать схему;
- `field-leak`, `shallow-module` — почему поле/функция существуют и можно
  ли спрятать их за узкий интерфейс;
- исправлять holistic, не по одному предупреждению.

Правило добавлено в `AGENTS.md`, чтобы проверка стала частью рабочего цикла.
