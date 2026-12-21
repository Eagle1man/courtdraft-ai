# V15 Kaggle package: состязательное ревью

Проверено по коду и фактическим запускам (без публикации датасета).

Проверенные файлы:
- `scripts/kaggle/v15_eval/package.py`
- `scripts/kaggle/v15_eval/draft_evidence.py`
- `scripts/kaggle/patch_draft_prompts.py`
- `backend/tests/test_v15_kaggle_package.py`
- `scripts/kaggle/v15_eval/bundle_overlay/eval/v15_variants.py` (состав overlay)
- `scripts/kaggle/v15_eval/README.md` (процедура публикации)

Фактическая сборка (выполнено):
- Команда: `D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\kaggle\v15_eval\package.py`
- Результат: `exit 0`, `required_ok: true`, `files: 65`, `overlay_files: ["eval/v15_variants.py"]`, `draft_prompts: {total:34, draft:2, patched:2, unchanged:32}`, `draft_evidence: {total:34, draft:2, injected:2}`, `draft_records_verified: 2`.
- Повторный запуск той же команды: тоже `exit 0`, те же счётчики (`patched=2`, `injected=2`, `verified=2`) — потому что сборка каждый раз идёт из `--source` в чистый staging (см. ниже).
- Проверка staged-бандла: `results.json` / `results_details.jsonl` / `v15_summary.json` в `artifacts/kaggle/v15_bundle` отсутствуют; оба draft-record имеют patch-маркеры и evidence-маркер.

## Блокеры перед публикацией

Блокеров, ломающих текущий штатный сценарий (`package.py` → ручной `kaggle datasets version ...` по README), не найдено.

Оговорка: это верно при запуске `package.py` как единой точки сборки и при публикации именно каталога/zip, собранного этим запуском. Ниже есть дефекты, которые становятся блокерами при ручном/нестандартном использовании функций.

## Не блокеры (дефекты/риски)

### 1. Fail-closed не покрывает evidence-инъекцию
- Факт: `verify_bundle()` проверяет только наличие обязательных файлов и patch-маркеров draft-промптов (`scripts/kaggle/v15_eval/package.py:234-238`, `143-185`). Маркер evidence (`EVIDENCE_MARKER`) нигде не проверяется.
- Воспроизведение: staging собран, overlay применён, patch применён, `inject_draft_evidence()` пропущен → `verify_bundle()` проходит (`VERIFY_OK count=2`), при этом evidence-маркера в `eval.jsonl` нет.
- Риск: можно собрать/опубликовать бандл без инъекции материалов дела, хотя цель v15 — принудительно дать evidence в prompt (см. `draft_evidence.py:3-24`, README).
- Правка: добавить в `verify_draft_prompt_markers()` (или отдельную проверку в `verify_bundle()`) обязательную проверку наличия `draft_evidence.EVIDENCE_MARKER` в последнем user-сообщении draft-record; падать, если draft есть, а evidence-маркера нет.

### 2. Fail-closed не покрывает применение overlay (можно уйти со stale `v15_variants.py`)
- Факт: `apply_overlay()` копирует файлы overlay (`package.py:211-231`), но `verify_bundle()` не проверяет, что overlay реально применён. Он лишь проверяет существование `eval/v15_variants.py` как обязательного файла (`package.py:29-38`, `234-238`).
- Воспроизведение: staging собран без `apply_overlay()`, затем patch+evidence+verify → `verify_bundle()` проходит, но `eval/v15_variants.py` остаётся из source и отличается от `bundle_overlay/eval/v15_variants.py` (`SAME_AS_OVERLAY=False`).
- Риск: в датасет может уехать stale eval-код при ручном вызове функций/изменённом порядке.
- Правка: в `verify_bundle()` сравнивать содержимое (или SHA-256) файлов overlay с файлами в staging для всех файлов из `OVERLAY_DIR`; либо включить проверку overlay в обязательный шаг и фиксировать результат в метаданных.

### 3. Draft без tool-сообщений проходит verify (evidence отсутствует, но бандл «валидный»)
- Факт: `inject_evidence()` возвращает `changed=False`, если tool-блоков нет (`draft_evidence.py:93-96`), `inject_draft_evidence()` просто возвращает статистику (`package.py:111-128`), а verify evidence не требует (дефект №1).
- Воспроизведение: draft-record с system/user, но без `role=tool` → `inject_draft_evidence()` даёт `injected=0`, `verify_bundle()` проходит, evidence-маркера нет.
- Риск: «пустой» по evidence draft пройдёт в опубликованный бандл.
- Правка: если для draft есть user/system, но нет tool-evidence, считать это ошибкой (fail-closed) либо как минимум требовать явного флага; как минимум — проверять marker после инъекции (см. №1).

### 4. Порядок операций не зафиксирован проверкой (evidence до patch даёт неверную структуру prompt)
- Факт: в `main()` порядок корректный: stage → overlay → patch → evidence → verify (`package.py:276-280`). Но функции публичные и verify не ловит перестановку.
- Воспроизведение: выполнить evidence до patch → оба шага проходят, `verify_bundle()` проходит, но в user-сообщении блок evidence идёт раньше `USER_ADDENDUM` (инструкция «отвечай только из evidence» оказывается после evidence).
- Причина: patch дописывает в первое user-сообщение (`patch_draft_prompts.py:80-93`), evidence дописывает в последнее user-сообщение (`draft_evidence.py:64-68`, `101-105`), verify проверяет только наличие маркеров в любом user/system (`package.py:170-177`).
- Риск: деградирует компоновка prompt при ручном вызове.
- Правка: проверять порядок маркеров (USER_ADDENDUM должен идти до EVIDENCE_MARKER в том же user-сообщении) или ввести один orchestration-шаг, который и есть единственный поддерживаемый API.

### 5. `stage_bundle()` опасно молча разрушает данные при `source == out` (и при пересечении путей)
- Факт: `stage_bundle()` делает `shutil.rmtree(out)` если out существует, затем копирует из source (`package.py:191-196`). Нет проверки на совпадение/вложенность путей.
- Воспроизведение: `stage_bundle(out, out)` удаляет каталог и возвращает `copied=0` без исключения; после этого `verify_bundle()` падает (обязательные файлы отсутствуют), но данные уже потеряны.
- Риск: случайная потеря staging/исходного каталога при опечатке в `--source/--out`.
- Правка: перед `rmtree` проверить `source.resolve() == out.resolve()` и случаи, когда один путь является родителем другого; поднимать `ValueError/SystemExit`.

### 6. `verify_draft_prompt_markers()` читает JSONL как UTF-8 без BOM, в отличие от patch/evidence
- Факт: verify читает `eval_path.read_text(encoding="utf-8")` (`package.py:150`), тогда как patch и evidence читают `utf-8-sig` (`patch_draft_prompts.py:119-121`, `draft_evidence.py:133`).
- Риск: BOM в eval.jsonl приведёт к падению verify на первом JSON-объекте. В штатном pipeline BOM обычно снимается записью patch/evidence (они пишут `utf-8`), но при ручном запуске verify на «сыром» файле поведение неконсистентно.
- Правка: читать в verify тоже через `utf-8-sig`.

### 7. Несогласованная обработка пустых строк в JSONL (patch падает, evidence пропускает)
- Факт: `_load_jsonl_lines()` в patch оставляет пустые строки внутри файла (удаляет только финальную пустую строку) и затем парсит каждую (`patch_draft_prompts.py:127-142`); `process_jsonl()` в evidence пропускает пустые строки (`draft_evidence.py:136-138`); `verify_draft_prompt_markers()` пропускает пустые строки (`package.py:151-152`).
- Воспроизведение: JSONL с пустой строкой внутри → patch падает с `invalid JSONL at line N: Expecting value`; evidence такой же файл обрабатывает нормально.
- Риск: хрупкость на «грязном», но семантически валидном JSONL; ошибка маскируется под «битый JSONL».
- Правка: единообразно фильтровать `if not line.strip(): continue` в patch (или явно документировать запрет пустых строк).

### 8. `apply_overlay()` не фильтрует мусор по `SKIP_DIRS/SKIP_NAMES/SKIP_SUFFIXES`
- Факт: `apply_overlay()` копирует все файлы из overlay (`package.py:221-228`) без фильтрации; `stage_bundle()` фильтрует (`package.py:46-58`).
- Риск: случайный `__pycache__`/`results.json`/`.pyc` в `bundle_overlay` утечёт в staging. Сейчас overlay чистый (только `eval/v15_variants.py`).
- Правка: переиспользовать тот же фильтр, что в `_iter_files()`, или явно проверять allowlist.

### 9. Нет защиты от случайной сборки/публикации под чужим dataset id
- Факт: `--dataset-id` принимается без валидации, default — реальный id (`package.py:24, 269-281`); `write_metadata()` пишет переданные `id`/`title`, а `isPrivate` жёстко = `true` (`package.py:338-350`, `fd76d51`; прежняя ссылка на строки 242-250 устарела). Публикация в Kaggle — отдельная ручная команда (README), но metadata в бандле управляет target.
- Риск: опечатка в `--dataset-id` даст metadata на чужой датасет; при последующем `kaggle datasets version -p ...` публикация уйдёт не туда (если есть права).
- Правка: валидировать формат `owner/slug`; опционально требовать явный `--dataset-id` (без дефолта) или сверять с allowlist; печатать предупреждение при нестандартном id.

### 10. Молчаливое «успех-с-нулями» при отсутствии `eval.jsonl` на промежуточных шагах
- Факт: `inject_draft_evidence()` и `patch_draft_prompts_in_bundle()` возвращают нулевые счётчики, если `eval.jsonl` отсутствует (`package.py:120-121`, `133-134`). Итоговый `verify_bundle()` затем падает (`package.py:146-147`).
- Риск: шумный/вводящий в заблуждение вывод (два шага «успешно» вернули нули перед фатальной ошибкой). Fail-closed в итоге есть, но диагностика хуже.
- Правка: падать сразу в patch/evidence, если `eval.jsonl` отсутствует (как делает verify).

## Что корректно (подтверждено)

- Штатная сборка проходит и даёт ожидаемый результат (фактический запуск, см. выше).
- Патч draft-промптов fail-closed: без patch `verify_bundle()` падает (`package.py:143-185`, тест `test_unpatched_draft_prompts_fail_closed`).
- Порядок в `main()` корректный: stage → overlay → patch → evidence → verify (`package.py:276-280`).
- `stage_bundle()` чистит staging через `rmtree` и копирует только `COPY_DIRS` (`package.py:191-205`) — мусор из source root не попадает.
- Фильтрация утечек прошлых прогонов работает: `SKIP_NAMES` исключает `results.json`, `results.md`, `results_details.jsonl`, `v15_summary.json`; `SKIP_DIRS/SKIP_SUFFIXES` исключают `__pycache__`/`.pyc` (`package.py:39-58`). В текущем source таких файлов нет; в staged-бандле их тоже нет (проверено).
- Идемпотентность patch/evidence на уровне функций подтверждена тестами (`test_patch_is_idempotent`, `test_draft_evidence_is_injected_once`) и ручной проверкой: повторный запуск в том же уже пропатченном staging даёт `patched=0`, `injected=0`.
- Повторный запуск `package.py` даёт корректный бандл (пересборка с нуля из source через `rmtree+copy`).
- `patch_draft_prompts.py` валидирует JSONL строго: битый JSON, не-объект, отсутствующий/нестроковый/дублирующийся id, draft без messages, отсутствие system/user addendum после патча — всё fail-closed (`patch_draft_prompts.py:134-246`).
- `draft_evidence.py` не инъецирует повторно при наличии `EVIDENCE_MARKER` (`draft_evidence.py:90-91`), дедуплицирует tool-блоки (`draft_evidence.py:48-59`), ограничивает размер (`MAX_EVIDENCE_CHARS`).
- BOM при чтении поддержан в patch и evidence (`utf-8-sig`); запись — UTF-8 без BOM. Пути — `pathlib`, zip-имена — `as_posix()`.
- Контент документов не логируется: `package.py` печатает только сводку (пути/счётчики/id), patch/evidence не печатают содержимое. (Инъекция текста в eval.jsonl — ожидаемое поведение по задаче.)
- Датасет не публикуется кодом; публикация — отдельная команда из README.

## Покрытие тестами (ветки, которые не покрыты)

Покрыто (`backend/tests/test_v15_kaggle_package.py`): happy-path копирования+фильтрации кэша/результатов, применение overlay поверх source, идемпотентность evidence, fail-closed на непатченном draft, идемпотентность patch, отсутствие обязательных файлов, запись metadata+zip.

Не покрыто:
- `verify_bundle()`/`verify_draft_prompt_markers()`: отсутствие `eval.jsonl`; битый JSONL; запись не-dict; draft без `messages`/messages не list; draft без system или без user addendum по отдельности; случай «0 draft-records в eval.jsonl» (`package.py:182-184`) — важная fail-closed ветка.
- Отсутствие evidence-маркера при пропущенной инъекции (нет проверки и нет теста) — дефект №1.
- Пропуск `apply_overlay()` при валидном source (бандл проходит verify со stale overlay) — дефект №2.
- Draft без tool-сообщений (`injected=0`, но verify проходит) — дефект №3.
- Неверный порядок evidence→patch (verify проходит, структура prompt деградирует) — дефект №4.
- `stage_bundle()`: source не существует (`FileNotFoundError`, ветка есть, теста нет); `source == out` / пересечение путей; source/out как файл.
- `apply_overlay()`: пустой overlay / отсутствующий overlay (`SystemExit`) — есть код, нет теста.
- `inject_draft_evidence()`: отсутствующий `eval.jsonl` (возврат нулей); `EvidenceError` из `process_jsonl`.
- `patch_draft_prompts_in_bundle()`: отсутствующий `eval.jsonl` (возврат нулей); `PatchError`.
- `write_zip()` с фильтрацией мусора не проверяется (и фильтра в функции нет).
- Невалидный/чужой `--dataset-id`, кастомные `--source/--out/--zip` через `main()`.
- Пустая строка внутри JSONL (расхождение patch vs evidence) — дефект №7.
- Дубликаты id / нестроковой id / не-dict record проходят через `draft_evidence.process_jsonl()`? (evidence не проверяет id/дубликаты; patch проверяет) — нет теста на поведение evidence-модуля отдельно.
- Множественные user/system messages (patch на первый, evidence на последний) — дефект структуры, нет теста.
- Кодировка с BOM на входе `verify_draft_prompt_markers()` — дефект №6.

## Итог

- Сборка проходит (фактически проверено).
- Блокеров для штатной публикации через `python scripts/kaggle/v15_eval/package.py` + ручной `kaggle datasets version ...` не выявлено.
- Главные риски нештатного/ручного использования: verify не fail-closed по evidence и по overlay (№1-№3), порядок не проверяется (№4), `stage_bundle` может уничтожить каталог при совпадении путей (№5). Их стоит закрыть до того, как сборку начнут вызывать не только «как в README».
