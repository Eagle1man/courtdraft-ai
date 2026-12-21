# Передача смены (HANDOFF)

## Состояние на 2026-12-20 (вечер; ветка `feat/fav-eir`, последний учтённый коммит среза — `b0cf10f`, далее см. `git log`)

Актуальный срез: [`PROJECT_STATUS.md`](./PROJECT_STATUS.md) (§10 — дополнение 2026-12-19/20, включая волны 3–4). Предыдущий срез §9 (2026-12-17) ниже сохранён.

Коротко (факты из кода/коммитов и проверок):
- Пакет 2026-12-19: `d45db5c` (официальные редакции норм: синк с `actual.pravo.gov.ru`, реестр 9004 записей, учёт периодов в `LawRegistry`), `44a512e` (русские даты, запрет выбора при двух датах, `filing_date` в trace), `92b1552` (установщик: пути службы, `.env`/BOM, копирование `backend/data` и реестра в поставку, чек-лист приёмки), `9db1d74`/`156c945`/`a358e96` (гард сумм, structured-провенанс, edge-тесты), `3b69ece` (Docker).
- Волна 3 (2026-12-20, закоммичено): `8907ca2`/`af94aa1` — портал приёмки 1.1.2 (нейтральный `Server` без версии Python; `send_error` в JSON с защитными заголовками; сетевой bind только `0.0.0.0`/`::` или локальные/частные/Tailscale IP, публичный IP отклоняется; лимит попыток отдельно по IP клиента 10/60 с и общий предохранитель 50/60 с; Markdown восстанавливается из JSON; тип подписи только `simple_local_typed`; после подписи чувствительные поля формы очищаются; `scrollIntoView` учитывает `prefers-reduced-motion`). `7a9312a` — исправлены повреждённые русские тексты в `installer/build.ps1` и `installer/README.md` (уточнён `-Wheelhouse`: отсутствующий/пустой каталог → предупреждение и онлайн-fallback, неполный → ошибка `pip --no-index`), добавлен UTF-8 BOM в `scripts/start-demo.ps1`, добавлены статические тесты `backend/tests/test_portal_assets_static.py` и `backend/tests/test_project_guardrails.py`. `996c873` — тесты `backend/tests/test_law_period_guard.py` (fail-closed вне подтверждённого периода: `LAW_NOT_FOUND` HIGH; границы включительно) и сквозные тесты `DraftService.generate` со structured output flag on/off (`backend/tests/test_structured_service_e2e.py`). `407beef` — тесты passport-маршрутов (`backend/tests/test_passport_routes_llm.py`, дополнение `test_passport_llmclient.py`: 503 без fake-результата при недоступной LLM в `auto`/`host`, 202 в mock, не-LLM операции без LLM). Также в волне закоммичены `backend/tests/test_citation_export_guard.py`, `backend/tests/test_law_coverage_fixture.py`, `backend/tests/test_durable_store.py`. Актуальное количество тестов — по прогону `pytest` (не фиксировать).
- Волна 4 (2026-12-20, закоммичено): `84852a9` — портал приёмки 1.1.3 (`PORTAL_VERSION` 1.1.3): auth-gate для неизвестных `POST /api/*` (401 без cookie до 404), корректный 400 при отсутствующем/нулевом `Content-Length`, тесты краевых HTTP-кейсов; `b363333` — сценарий 16 без `skip` (preflight не ловит несуществующую цитату, ловит verification), PowerShell AST-тест (`test_powershell_syntax.py`, 19 `.ps1`), инварианты реестра (`test_registry_integrity.py`, включая отсутствие пересечений периодов); `3fc47fe` — документация (устаревшие «реестр пуст», битая ссылка); `b0cf10f` — русское сообщение в `installer/runtime/start-portable.cmd` через PowerShell `-EncodedCommand` (ASCII-safe `.cmd`, проверено на CP866/UTF-8) + `test_start_portable_cmd.py`. Портал 1.1.3 перезапущен и проверен read-only (gate/401, `Server: CourtDraftAcceptance/1.1.3`, `portal_version=1.1.3`, 9004/9004, неизвестные `/api/*` 401→404, методы 501, новых актов нет). PII-аудит: перед внешней публикацией требуют решения/обезличивания `docs/report-mvp.*`, контакты в `installer/EULA.txt`/`LICENSE-PAGE.html`, дамп `docs/FULL_SOURCE_CODE.md` — см. `PROJECT_STATUS.md` §10. Актуальное количество тестов — по прогону `pytest` (не фиксировать).
- После `a8262eb`: `46e5130` (приоритет проверенной записи корпуса над непроверенной в `_load_corpus`, периоды в обосновании), `d4f26ef` (пакет юридической приёмки `docs/LEGAL_ACCEPTANCE_PACKAGE.md`), `1163f0f`/`ed0278c` (установщик: один проход pip с логом; проверка весов без обхода runtime; `scripts/acceptance_win_check.ps1`), `4ef6b36`/`0b8673a` (wheelhouse, acceptance-скрипт, статусная документация), `559e5fa` (патент), `3a4ef89` (`law_coverage`), `9601b34` (финальная пересборка 1.1.0). Документация/процесс: [`STRUCTURED_OUTPUT_RUNBOOK.md`](./STRUCTURED_OUTPUT_RUNBOOK.md) — контролируемая проверка structured-output флага на стенде v2 (гипотеза, не production).
- **Установщик 1.1.0 пересобран** (19.12.2026): EXE 121 057 047 B, SHA-256 `ba8ec008…257f7`; portable ZIP 167 639 855 B, SHA-256 `a23600b5…aeac6`; stage/ZIP/импорт/MOCK-health/acceptance-скрипт проверены (PASS=8 FAIL=0 SKIP=7).
- **ВМ (Linux) `check_all`:** 501 шаг — 493 passed, 7 failed (все платформенные/средовые: Windows-пути, `ctypes.windll`, отсутствие корпуса/OCR-шрифта в каталоге ВМ), 1 skipped (`docker compose`); **полный `pytest`:** 5385 — 5354 passed, 8 failed (те же платформенные/средовые), 23 skipped, 0 errors. **Локальный Windows-гейт:** ruff чисто, `mypy --strict` 444 файла Success, целевые 15 файлов без падений.
- **Стенд v2 (8087):** обновлён до `9601b344`, health OK/1.1.0; черновик 2-115/2026 → v7 REVIEW_REQUIRED: `LAW_NOT_FOUND`/`NORM_EDITION_UNVERIFIED`/`RESOL_AWARD_EXCEEDS_CLAIM` сняты; остались 4×`INCOMPLETE` (guardrail), `UNSUPPORTED_CLAIM` (госпошлина 9200 в иске против 10 312,50 по НК), `EVIDENCE_NOT_ASSESSED`; финальный экспорт → 409.
- **Патент:** DEPOSIT 23/23, 0 расхождений, DOCX 296 389 B пересобран. **law_coverage:** 26/26, 0 gaps, 14 тестов. **PII/безопасность:** блокеров нет.

Следующие шаги (внешние/человеческие):
- Юридическая приёмка реестра и закрытие оставшихся 6 замечаний v7 — **за заказчиком (пользователем)** по `docs/LEGAL_ACCEPTANCE_PACKAGE.md` (подпись/решение не проставлены; госпошлину 9200 проверить по иску/платежу, оценку доказательств включить по решению судьи). Электронная форма: локальный портал `http://127.0.0.1:8770/` (доступ с телефона — `--host 0.0.0.0` по коду доступа, см. `docs/LEGAL_ACCEPTANCE_PORTAL.md`, код `backend/scripts/legal_acceptance_portal.py`); подписанный акт сохраняется в `artifacts/acceptance/` на компьютере с порталом.
- Приёмка установщика на **чистой Windows 10/11** человеком по `docs/INSTALL_ACCEPTANCE.md` + `scripts/acceptance_win_check.ps1` (на чистой ОС не выполнялась; проверены сборка/stage/ZIP/импорт/MOCK-health).
- При необходимости — `docker compose config` на машине с Compose v2; контролируемый прогон стенда v2 с `DRAFT_STRUCTURED_OUTPUT_ENABLED=true`.
- Human-gold/чистая практика и production-контур (AUTH_MODE, шифрование, подпись кода) остаются внешними условиями, не заявляются.

Не проверено на 2026-12-19 (итог): чистая Windows-приёмка; `docker compose config`; structured-флаг на стенде новой генерацией; юридическая приёмка/подпись заказчика; human-gold; production-периметр.

## Состояние на 2026-12-17 (исторический срез)

Актуальный срез: [`PROJECT_STATUS.md`](./PROJECT_STATUS.md) (§9 — дополнение на 2026-12-17). Свежие отчёты: [`e2e_stand_v2_update_2026-12-16.md`](./e2e_stand_v2_update_2026-12-16.md), [`e2e_stand_v2_update_2026-12-17.md`](./e2e_stand_v2_update_2026-12-17.md).

Коротко (только факты):
- HEAD `40032a1` (`main`). Предыдущие: `be03402`, `41f70d7`, `e58a9bd`.
- Тестовый стенд v2 (`orlov@100.106.122.50`, `/home/orlov/courtdraft-v2`, порт `8087`, `.env.e2e-civil`) обновлён до `be034022` (fast-forward bundle, без `reset --hard`). Боевой стенд `8086` не трогали.
- Health стенда v2: 200 `status=OK`, версия 1.1.0, все компоненты OK (Backend/Profile/Python/Storage/Database SQLite/Qdrant/LLM ollama `meno-lite-q4`/Ollama/Embeddings `bge-m3 dim=1024`/GPU).
- Черновик дела 2-115/2026 (id `3042a5eb-aaf3-4ab2-9828-c27ba0a41a98`, данные дела не включены): статус `REVIEW_REQUIRED`; повторная верификация v6 — 14 замечаний, `LAW_NOT_FOUND=3` (807/809/810 ГК), `NORM_EDITION_UNVERIFIED=4` (395, 333, 131 ГПК, 132 ГПК; `material_date_missing`/`procedural_date_missing`), `claims_checked=6`, `unsupported_claims=0`. `RESOL_AWARD_EXCEEDS_CLAIM` — ошибка текста v6 (500 000 вместо 300 000), не проверки; `UNSUPPORTED_CLAIM` по госпошлине (9 200 vs 10 312,50) — арифметика верна, нужна подтверждённая редакция 333.19 НК. Экспорт: `final` → 409 `final_export_blocked` (REVIEW_REQUIRED; HIGH=8; проект не принят человеком), `draft` → 200 DOCX 39 919 байт.
- Dense-замер выполнен 2026-12-17 на Kaggle GPU (Tesla T4, `sentence_transformers`, `BAAI/bge-m3`, `device=cuda`; corpus 2820 / chunks 5961 / sample 300 / seed 42, тот же протокол, что BM25): recall@1 0.670, recall@5 0.897, recall@10 0.930, MRR 0.765 (379.06 с; ядро ~7 мин). BM25 baseline того же протокола: recall@1 0.393, recall@5 0.627, recall@10 0.707, MRR 0.489 (`artifacts/retrieval_eval.json`). CPU-попытка на стенде v2 (bge-m3 через Ollama) остановлена (~3–4 мин на первый батч, оценка ~9–12 часов). Mock/fallback не использовались. Подробности: [`DENSE_EVAL_RESULTS.md`](./DENSE_EVAL_RESULTS.md).
- `DRAFT_STRUCTURED_OUTPUT_ENABLED` на стенде не включался (по умолчанию `false`); локально тесты с флагом `true` проходят, на стенде новой генерацией не проверялся.
- Эталоны/источники (срез 2026-12-17, обновлено по фактам репозитория): таблицы законодательства в БД стенда на тот срез были пусты; `backend/data/law_editions/registry.json` заполнен (9004 подтверждённые записи, синхронизация 2026-12-19, см. `docs/OFFICIAL_NORMS_SYNC.md`; наличие записи не отменяет ручную юридическую проверку). Корпус для dense/BM25-замера 2026-12-17: `artifacts/corpus/official-unverified/rag/laws.jsonl` — 2820 статей (1544 ГК, 499 ГПК, 352 УК, 425 УПК), критичные нормы 26/26 (см. `docs/LAW_CORPUS_GAPS.md`); это корпусный файл замера (`official-unverified`), не подтверждённая редакция. Текущий локальный корпус после официальной синхронизации — 5943 записи: ГК 3256, ГПК 997, СК 740, НК 425, УК 352, УПК 173 (см. `docs/PROJECT_STATUS.md` §9).
- Патент: DOCX `artifacts/patent/Помощник_в_суде_сведения_2026-12-13.docx` (289 283 байта), разделы 1–7 + Приложение А, 23 файла в DEPOSIT с SHA-256, DEPOSIT 23/23 сверены (`be03402`), раздел 7 — вариант A+B. Подача — за человеком.

Оставшиеся блокеры (без смягчения формулировок): официальные подтверждённые редакции норм (реестр/БД пусты); проверка `DRAFT_STRUCTURED_OUTPUT_ENABLED` на стенде новой генерацией; human-gold вердикты (`claims_allowed=false`); contamination manifest = CONTAMINATED; подтверждённый импорт реальных сетевых данных практики; production-контур (AUTH_MODE=off, RBAC no-op, нет полноценной authz/аудита/шифрования/закрытого ops-контура). Dense-замер закрыт 2026-12-17 (GPU, см. [`DENSE_EVAL_RESULTS.md`](./DENSE_EVAL_RESULTS.md)), но корпус остаётся official-unverified и не заменяет human-gold. Производственная готовность не заявляется.

## Состояние на 2026-12-11 (исторический срез, не перепроверялся целиком)

Актуальный срез проекта: [`PROJECT_STATUS.md`](./PROJECT_STATUS.md).

Коротко (только факты, детали по ссылкам):
- Гражданский E2E на тестовом стенде RTX 3050 подтверждён прогоном 2026-12-11 (дело 2-108/2026, проект сформирован; verification `REVIEW_REQUIRED` без ложных выдуманных ФИО). Это тестовый стенд, не production. См. [`VM_E2E_STATUS.md`](./VM_E2E_STATUS.md).
- Основные незакрытые блокеры: пустой корпус ГК/ГПК, contamination manifest = `CONTAMINATED` (не clean), нет human-gold вердиктов (`claims_allowed=false`), нет подтверждённых реальных сетевых данных практики, CKB вне production. См. [`PROJECT_STATUS.md`](./PROJECT_STATUS.md).

### Доступ к ВМ (без секретов в репозитории)

- Доступ задаётся через переменные окружения: `COURTDRAFT_VM_HOST`, `COURTDRAFT_VM_USER`, `COURTDRAFT_VM_PASSWORD` (или эквивалентный секретный механизм). Значения в репозиторий не записывать.
- Известный тестовый стенд описан в [`VM_E2E_STATUS.md`](./VM_E2E_STATUS.md) (адрес/пользователь/путь/профиль) — это эксплуатационная справка стенда, не production и не хранилище паролей.
- Перед любыми действиями на ВМ: убедиться, что используется правильный env-профиль и не запущен второй экземпляр на том же Qdrant-каталоге.

### Ловушки (обязательно учитывать)

- 8 ГБ RAM: полный `pytest` одним процессом может дать `MemoryError`; использовать `scripts/check_all.py` (чанки, `--jobs 1`) или узкий `--only`.
- Qdrant lock: один каталог/экземпляр на процесс; второй запуск на том же профиле ломает health (`UNAVAILABLE`).
- Старый `OllamaProvider` на стенде: фабрика LLM должна передавать только параметры, поддерживаемые сигнатурой провайдера (контракт в коде/тестах); при обновлении стенда синхронизировать `backend/app/llm/ollama_provider.py` и перезапускать сервис.
- Кириллица/кодировка: повреждается при переносе файлов не через Python. Писать файлы Python-кодом (`Path.write_text(..., encoding='utf-8', newline='\n')`), не через PowerShell `Out-File`/`Set-Content`.

---

## Исторический срез (2026-11-30, ветка feat/m4-orchestrator; не перепроверялся в этом срезе)

Дата: 2026-11-30. Ветка `feat/m4-orchestrator`. Публикация и рестарт на ВМ —
только человек.

## Что сделано

- **Индекс**: 777 статей УК/УПК + 9 обезличенных практик → 3663 пассажа
  bge-m3 (1024), vectors.npy собран в Kaggle CPU-кернелом и импортирован
  в `data/qdrant/civil` и `data/qdrant/criminal`.
- **M4**: граф `plan → retrieve → analyze → draft → verify → final`, fix ≤ 2,
  бюджет шагов/токенов, STOP Answer Contract до модели, трассы
  `data/runs/<run_id>.json`, `/api/agents/run`, `/api/runs/{id}`.
  Драфтер вызывает `DraftService.generate` — суммы и резолютивная часть
  считаются правилами, проект сохраняется в БД.
- **M5**: JWT HS256, роли admin/lawyer/viewer, append-only аудит с
  хэш-цепочкой, `/api/auth/*`, `/api/search`, `/api/documents/render`,
  `/api/manifest`, `/api/audit`, SSE `/api/cases/{id}/messages`, slowapi.
- **Rerank/FRIDA**: занесены как кандидаты; двухступенчатый поиск под
  `RERANK_ENABLED=false` и в прод **не включён** (причины ниже).
- **Обоснованность цитат**: режим `select` (`CRIMINAL_CLAIM_MODE=select`,
  по умолчанию) — модель выбирает номер готовой выдержки, текст цитаты берёт
  код. Замер на **24 кейсах** (12 гражданских + 12 уголовных, GPU T4):
  свободная генерация 35/84 (41,7%), выбор выдержки 111/111 (100%);
  кейсов хотя бы с одним пунктом 13/24 → 24/24. Гейт не менялся.
  Прежние 48,3% (14/29 на 12 кейсах) устарели: другой размер набора, другое
  железо, проценты напрямую не сравниваются.

## Изменения 2026-11-29

- `ff14a34` — P0+P1 для quote-gate: `num_ctx` 8192 вместо 4096,
  `temperature` 0, `top_k=1`, `top_p=1.0`; схема выдержек `thesis` →
  `quote_id`; безопасная нормализация цитат (ё→е, кавычки, тире, многоточие,
  пробелы) с логом только классов правок — буквы, цифры и регистр не
  «прощаются»; частичная приёмка только в режиме `select` (в `free` ответ
  по-прежнему принимается целиком или отклоняется), ремонт отклонённых
  пунктов (`CRIMINAL_CLAIM_REPAIR_ATTEMPTS=2`, допустимые номера выдержек),
  best-of-N (`CRIMINAL_CLAIM_BEST_OF=1` по умолчанию — один вызов; при
  включении код ограничивает число вариантов восемью).
- `ae1c288` — `.gitignore`: данные оценки, отчёты, токены,
  `data/criminal_bench`.
- `75b76ac` — генератор синтетического уголовного корпуса
  `backend/scripts/gen_criminal_corpus.py`: прогон `--docs 1300` дал
  1304 документа, 24 840 строк `CORPUS.md`, 10 дефектов, 0 расхождений
  sha256; 10 тестов. Сгенерированные данные в git не входят.
- `35eec86` — уголовный контур: гражданский шаблон больше не подставляется
  (422 до сборки пакета и вызова модели), на шаге `admissibility`
  подключены `parse_billing_documents`/`billing_gaps` (`BILLING_DAY_GAPS`),
  на шаге `terms_and_norms` — `parse_detention_moments`/`detention_check`
  (`DETENTION_*`, 48 ч, ст. 94 УПК); `CASE_INGEST_MAX_DOCUMENTS` реально
  ограничивает приём: умолчание 500, 501-й документ → 422.
- `2fcb95a` — инструменты оценки релевантности `backend/scripts/relevance/`
  (`build_benchmark.py`, `score.py`, `run_eval.py`), методика
  `docs/RELEVANCE_METHOD.md`, 16 тестов. Тексты решений, `benchmark.json`
  и отчёты остаются вне git.
- `1a9fb1b` — GPU-прогон на Kaggle: Ollama ставится из датасета;
  2× Tesla T4, `current` 35/84 (41,7%), `pick` 111/111 (100%), кейсов
  13/24 → 24/24, всего 10 мин 29 с. Детали — `docs/KAGGLE_GPU_EVAL.md`.
- `e211aa0` — явное поднятие предела документов: оба профиля принимают
  `-MaxDocuments`, для корпуса на 1304 документа используют 1400;
  умолчание остаётся 500.

## ВМ

Адрес `100.106.122.50`, пользователь `orlov`, ключ
`C:\Users\diorl\.ssh\id_ed25519_vm`, каталог `/home/orlov/courtdraft-profiles`.
Порты: `8084=civil`, `8085=criminal`. Флаги в `.env.*`:
`ANSWER_CONTRACT_ENABLED=true`, `RAG_LAWS_ENABLED=true`, `HITL_ENABLED=true`,
`ORCHESTRATOR_ENABLED=true`, `AUTH_MODE=off`, `RERANK_ENABLED=false`,
`CRIMINAL_CLAIM_MODE=select`.

ВМ считает на CPU: `nvidia-smi` отсутствует, Ollama держит модель полностью
в памяти (`size_vram=0`). Один вызов `meno-lite-q4` занимает десятки секунд,
поэтому замеры идут минутами; для ускорения нужна машина с рабочим GPU.

**Синхронизация**: `backend/app`, `backend/scripts`, `frontend`,
`data/templates` (3 JSON — забытые шаблоны однажды уже сломали e2e),
`backend/data/laws`, зависимости `pyjwt`/`slowapi`, `data/vectors`, `data/qdrant`.
`.env` и БД архивом не заливать.

## Метрики и ограничения

| Что | Значение |
|---|---|
| Бейзлайн, 100 запросов по УК/УПК | recall@5 0,86 · recall@3 0,77 · MRR 0,683 · p50 0,76 с · p95 1,25 с |
| Замер, 102 запроса по ГК/ГПК/АПК | recall@5 0,892 · recall@3 0,843 · MRR 0,762 (2686 статей, 3785 пассажей) |
| Rerank (qwen2.5:3b, CPU) | recall/MRR без прироста · p50 41,95 с · p95 89,9 с → не внедрять |
| Quote-gate, 24 кейса (GPU T4) | свободная генерация 35/84 (41,7%), кейсов с цитатой 13/24 · выбор выдержки 111/111 (100%), кейсов 24/24 |
| E2E оркестратора | на синтетическом деле доходит до `final`, трасса и проект сохраняются. При тонком комплекте материалов честно уходит в `partial` (`UNSUPPORTED_CLAIM`/`LAW_NOT_FOUND`); happy-path с полным комплектом доказан A25 `25/25` |

Известные ограничения MVP:
- Эффект ремонта (`CRIMINAL_CLAIM_REPAIR_ATTEMPTS`) и best-of-N на
  прохождение гейта **не измерен**: числа не заявляются до прогона.
- Дословность цитат гарантирована конструкцией выбора, а **релевантность**
  выбранной выдержки — нет. Preliminary-замер по `docs/RELEVANCE_METHOD.md`:
  10 из 18 дел, recall 60,7%, precision 30,0%, recall норм 4,1%;
  сравнение с жребием не парное и не доказано (подробности ниже).
- HITL/orchestrator-чекпоинты в `MemorySaver` не переживают рестарт.
- `AUTH_MODE=off` — RBAC no-op; изоляция дел по `student_code`, не по RBAC.
- Хэш-цепочка аудита защищает от случайной правки, но не от злонамеренной
  перезаписи файла; нет внешнего якоря.
- Внешние блокеры (не агент): лицензированный экспорт Garant, ротация
  скомпрометированного токена Kaggle. Бенчмарк Docling выполнен:
  `docs/DOCLING_BENCHMARK.md` — парсер не включён, оставлен только как
  опция для табличных PDF.
- `AGENTS.md` содержит правку пользователя (удалён юридический блок) —
  в коммит не включать.

## Что в работе

- **P2-модели** — замер завершён (2026-11-30), итоги ниже и в
  `docs/LOCAL_MODEL_AB.md`.
- **Полный замер релевантности** по `docs/RELEVANCE_METHOD.md` пока не завершён:
  до отчёта дошли 10 из 18 дел. Preliminary-цифры и оговорки — ниже.

## Итоги P2 и релевантности (2026-11-30)

- **P2 завершён.** Ни одна модель статистически не превосходит
  `meno-lite-q4` (p > 0,1; p-значения оптимистичны из-за коррелированных
  тезисов внутри кейса). Модель по умолчанию остаётся `meno-lite-q4`;
  `t-lite-21-q5-t4` держим кандидатом, Vikhr — только для гражданского
  профиля при отдельном подтверждении. Q5_K_M предпочтительнее Q4_K_M
  для structured extraction. Таблица и оговорки — `docs/LOCAL_MODEL_AB.md`.
- **Релевантность (preliminary):** 10 из 18 дел дошли до отчёта, 8 незавершённы;
  recall 60,7%, precision 30,0%, recall норм 4,1%, покрыто 12 из 22
  доступных фактов. Baseline на 18 делах с пулом из 16 выдержек: первые 8 —
  51,9%, случайные 8 — 52,2%. Сравнение не парное (разное число дел),
  поэтому «модель лучше жребия» не доказано.
- **Живой замер P0/P1** ещё в работе; результат будет в
  `%TEMP%\opencode\live-p0p1\`. До него прирост от repair и best-of-N
  не заявляется.
- **ВМ:** диск был почти полон, дубликаты моделей удалены, осталось ~20 ГБ.

## Проверки

`ruff check app tests scripts`, `mypy app` (strict), целевые тесты M4/M5,
`backend/scripts/acceptance_claim.py` → `PASS 25/25`, хэш `d3d5e59d8e2b72c5`;
`backend/scripts/acceptance_criminal.py` → `PASS 25/25`, хэш `37acafb9c9d925f8`.
Отдельно: 16 тестов метрики релевантности (`tests/test_relevance_score.py`),
10 тестов генератора корпуса (`tests/test_criminal_corpus.py`).
После каждой фазы сверять `git status` и `git diff`. Полный `pytest` на
перегруженной машине может не добегать — это проблема окружения, а не кода.

Последние коммиты: `e211aa0` (явное `-MaxDocuments` для корпуса),
`1a9fb1b` (GPU-прогон на Kaggle), `2fcb95a` (оценка релевантности
выдержек), `35eec86` (шаблон, детекторы, лимит документов), `75b76ac`
(генератор уголовного корпуса), `ae1c288` (gitignore данных оценки),
`ff14a34` (контекст, приёмка, ремонт выдержек), `4b2f48b` (выбор готовой
выдержки вместо генерации цитаты). Что из этого уже развёрнуто на ВМ,
сверять по `git log` на сервере.
