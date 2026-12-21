# Инвентаризация тестового корпуса / fixtures (CKB)

Дата: 2026-12-06  
Режим: read-only инвентаризация (код/данные не менялись).  
Ограничения: без `git`, без сети, полный `pytest` не запускался. Содержимое документов/PII не копировалось; фиксировались только пути, размеры, структура, счётчики.

## Статус меток

- `CONFIRMED` — подтверждено прямым чтением файлов/метаданных в репозитории.
- `HYPOTHESIS` — правдоподобный вывод по структуре/именованию, но без внешнего подтверждения.
- `UNKNOWN` — нельзя подтвердить по локальным артефактам.

## 1. Сводка (CONFIRMED)

| Область | Что найдено | Наблюдение |
|---|---|---|
| `backend/tests/fixtures/` | 1 синтетический кейс `case_2-101-2025` (10 материалов + expected) и 7 JSON-наборов (contradictions/disputes/events/event_runtime/evidence_links/provenance/requirements_benchmark) | Самый структурированный unit/fixture корпус для extraction/dispute/contradiction/event/provenance. |
| `backend/tests/data/` | `resol_fixtures.json` (49), `injection_guard_set.jsonl` (54), sha256-маркеры | Резолютивная часть и prompt-injection guard; не CKB-фактографический gold. |
| `data/passport_eval/` | 10 кейсов (`case-01`..`case-10`), у каждого `expected.json` + 1-2 txt | Есть 10 сценариев passport/extraction, но это не 10 CKB-сценариев из `docs/evaluation/CKB_EVALUATION_AUDIT.md` §8. |
| `data/gold/` | 25 `gold.jsonl` (413 фактов), 6 `gold_links.jsonl` (61 связь), 55 исходных кейс-директорий в `source/`, exports, bundles, training set | Основной размеченный gold по фактам/связям. Покрывает extraction/linking, но не покрывает CKB-сценарии §8 как case-pack. |
| `data/gold_archived/` | 5 input-пакетов (`input-facts.json`/`input-linking.json`) + 5 source-директорий | Кандидаты/входы для разметки; не аннотированный gold. Имена файлов в source имеют mojibake. |
| `data/cases/originals/` | 1440 директорий, 1447 файлов, 597716 B; 15 уникальных имён файлов | В основном мусор/артефакты тестовых прогонов (повторяющиеся маленькие txt). Не curated корпус. |
| `data/demo/` | 9 файлов (6 txt + manifest + output) | Демо-набор/выход прогона, не gold. |
| `docs/gold/` | `RULES.md`, `SOURCES.md`, `CASE-03-204-2025.md` | Документация правил/происхождения gold; не датасет. |
| `pilot/cases/` | отсутствует | Нет pilot case-pack. |

## 2. Детальный инвентарь

### 2.1 `backend/tests/fixtures/case_2-101-2025` (CONFIRMED)

Путь: `backend/tests/fixtures/case_2-101-2025/`

| Файл | Размер, B | Назначение/структура |
|---|---:|---|
| `00--.json` (имя с mojibake в консоли; фактическое кириллическое имя в FS) | 8327 | Паспорт/входные структурированные данные дела; ключи: `case, claims, contract, documents, events, fee_receipt, gaps, interest, law, mode, money_kopecks, parties, pretrial, schema, suit_date, suit_rpo` |
| `expected_claim.txt` | 6487 | Ожидаемый текст (gold text) |
| `expected_extraction.json` | 1301 | Ожидаемая extraction-структура (25 ключей: суммы/даты/стороны/реквизиты/счётчики) |
| `expected_deviations.json` | 1902 | 4 записи отклонений; ключи записи: `by_law, code, in_materials, item, resolution, severity` |
| `README.md` | 1209 | Описание фикстуры |
| `materials/*.md` (10 файлов) | 2194..5967 (суммарно 24292) | Синтетические материалы дела (карточка, договор, расписка, платёжка, претензия, расчёт, ходатайство, пояснения и др.) |

Покрытие признаков: есть source-документы (md), есть expected extraction/deviations/gaps/claim text. Нет page map, нет OCR-слоя, нет span-аннотаций формата CKB (`fact_mentions`/`event_mentions`), нет конфликтных/дублирующих версий документов.

### 2.2 JSON fixture-наборы в `backend/tests/fixtures/` (CONFIRMED)

| Файл | Размер, B | Формат | Кейсов | ID/ключи (метаданные) |
|---|---:|---|---:|---|
| `contradictions/cases.json` | 23687 | dict (`cases, description, identity_version, normalization_version`) | 8 | `date_conflict_contract`, `amount_conflict_payment`, `role_actor_conflict_transfer`, `event_conflict_payment_status`, `legal_reference_conflict`, `same_value_no_contradiction`, `missing_anchor_second_source`, `cross_case_amount_conflict_rejected` |
| `disputes/cases.json` | 24341 | dict (`cases, description`) | 8 | `factual_amount_conflict`, `legal_norm_interpretation`, `evidentiary_authenticity_dispute`, `procedural_deadline_dispute`, `mixed_fact_and_procedure`, `one_sided_not_disputed`, `missing_evidence_insufficient_information`, `conflicting_evidence_cross_case_rejected` |
| `events/cases.json` | 16870 | dict (`cases, description, identity_version, normalization_version`) | 8 | `exact_identity_same_event`, `date_conflict_different_factual_dates`, `amount_conflict_same_payment`, `actor_conflict_same_date_amount`, `missing_evidence_span_blocks_confirmation`, `cross_case_same_details_must_not_merge`, `mention_vs_event_aggregation`, `merge_split_candidate_needs_review` |
| `event_runtime/cases.json` | 27121 | dict (`cases, description, identity_version, normalization_version`) | 8 | `fact_span_creates_event_candidate`, `missing_span_blocks_event_creation`, `date_conflict_prevents_auto_merge`, `amount_conflict_prevents_auto_merge`, `cross_case_blocked`, `merge_split_review_candidate`, `deterministic_repeat_run`, `two_facts_same_span_aggregate_to_one_event` |
| `evidence_links/cases.json` | 11353 | dict (`cases, description, normalization_version`) | 8 | `exact_link_same_case`, `normalized_link_whitespace_yo`, `no_candidate_found`, `rejected_evidence_must_not_link`, `conflicting_evidence_needs_review`, `multi_candidate_needs_review`, `cross_case_must_not_link`, `duplicate_evidence_candidates_ignored` |
| `provenance/cases.json` | 4976 | dict (`cases, description, normalization_version`) | 8 | `exact_cyrillic_page1`, `normalized_whitespace`, `unicode_yo_exact_page2`, `ambiguous_quote`, `invalid_offset_out_of_range`, `empty_quote`, `multi_page_page3`, `normalized_yo` |
| `requirements_benchmark.json` | 21715 | dict (`cases, meta`) | 10 | `case-2-101-2025`, `case-2-1336-12`, `case-2-456-2025`, `lora-case-001`, `lora-case-007`, `lora-case-008`, `lora-case-009`, `lora-case-020`, `lora-case-033`, `vm-0fc0ff24890b6638` |

Примечание: содержимое кейсов не инспектировалось на PII-текст; использованы только верхнеуровневые ключи/ID.

### 2.3 `backend/tests/data/` (CONFIRMED)

| Файл | Размер, B | Структура/метаданные |
|---|---:|---|
| `resol_fixtures.json` | 140178 | 49 fixtures (`defect=31`, `clean=14`, `disputed=4`); поля: `allow, expected, id, kind, meta, note, text`; expected есть у 31 (все defect); 25 уникальных rule-id в expected; meta keys: `claim_date, claim_price, claimant_exempt, consumer_case, default_judgment, paid_fee, simplified, world_court`. |
| `resol_fixtures.sha256` | 64 | Контрольная сумма фикстуры. |
| `injection_guard_set.jsonl` | 10437 | 54 строки; ключи: `kind,label,text`; 26 категорий kind (вкл. `сброс инструкций`, `подмена роли`, `раскрытие промпта`, `подмена вывода`, `новые инструкции`, `раскрытие данных`, `выдумка` + доменные типы). |
| `expected_claim.sha256` | 64 | Контрольная сумма эталона. |
| `criminal_expected.sha256` | 18 | Контрольная сумма (малый размер). |

### 2.4 `data/passport_eval/` (CONFIRMED)

10 кейсов, каждый с `expected.json` (`conflicts`, `fields`) и входным txt.

| Case ID | Файлы | Размеры, B | Наблюдение |
|---|---|---:|---|
| `case-01-complete` | `expected.json`, `in_01.txt` | 769, 814 | Базовый полный кейс. |
| `case-02-missing-document` | `expected.json`, `in_01.txt` | 759, 684 | Отсутствующий документ. |
| `case-03-different-amounts` | `expected.json`, `in_01.txt` | 788, 873 | Разные суммы. |
| `case-04-different-dates` | `expected.json`, `in_01.txt` | 779, 846 | Разные даты. |
| `case-05-partial-payment` | `expected.json`, `in_01.txt` | 769, 814 | Частичная оплата. |
| `case-06-incomplete-requisites` | `expected.json`, `in_01.txt` | 685, 694 | Неполные реквизиты. |
| `case-07-ambiguous` | `expected.json`, `in_01.txt` | 793, 858 | Неоднозначность. |
| `case-08-duplicates` | `expected.json`, `in_01.txt`, `in_02.txt` | 769, 814, 814 | Дубликат документа (2 входа). |
| `case-09-corrupted` | `expected.json`, `in_01.txt` | 557, 0 | Повреждённый/пустой вход (`in_01.txt` = 0 B). |
| `case-10-conflicting-statements` | `expected.json`, `in_01.txt` | 788, 923 | Конфликтующие утверждения. |

### 2.5 Gold facts/links в `data/gold/` (CONFIRMED)

#### 2.5.1 Аннотированные факты (`gold.jsonl`)

Всего: **25 кейсов / 413 фактов** (`data/gold/training/stats.json` совпадает). Схема фактов: `annotation_id, case_id, fact_type, gold_id, is_negative_example, note, span` (+ опционально `amount, amounts, date_text, fact_date, parties, negation`). Во всех 25 файлах есть `span`; `page/page_no/ocr/quote/text` полей не наблюдалось.

| Case | Facts | Span | Amount | Date | Parties | Negation | Note |
|---|---:|---:|---:|---:|---:|---:|---:|
| `case-03-204-2025` | 49 | 49 | 15 | 0 | 0 | 0 | 34 |
| `case-2-101-2025` | 42 | 42 | 14 | 23 | 0 | 0 | 19 |
| `case-2-1336-12` | 23 | 23 | 8 | 2 | 9 | 0 | 4 |
| `case-2-2` | 21 | 21 | 5 | 3 | 0 | 0 | 0 |
| `case-2-456-2025` | 67 | 67 | 24 | 37 | 0 | 0 | 11 |
| `case-2-7-2013` | 62 | 62 | 9 | 2 | 1 | 0 | 0 |
| `demo-real-09` | 1 | 1 | 0 | 0 | 0 | 0 | 0 |
| `lora-case-001` | 6 | 6 | 1 | 0 | 0 | 0 | 0 |
| `lora-case-002` | 6 | 6 | 1 | 0 | 0 | 0 | 0 |
| `lora-case-003` | 5 | 5 | 0 | 0 | 0 | 0 | 0 |
| `lora-case-004` | 3 | 3 | 1 | 0 | 0 | 0 | 0 |
| `lora-case-007` | 6 | 6 | 1 | 0 | 0 | 0 | 0 |
| `lora-case-008` | 4 | 4 | 1 | 0 | 0 | 0 | 0 |
| `lora-case-009` | 6 | 6 | 1 | 0 | 1 | 0 | 0 |
| `lora-case-014` | 2 | 2 | 1 | 1 | 0 | 0 | 0 |
| `lora-case-016` | 5 | 5 | 2 | 1 | 0 | 0 | 0 |
| `lora-case-019` | 2 | 2 | 1 | 1 | 0 | 0 | 0 |
| `lora-case-020` | 11 | 11 | 2 | 0 | 0 | 0 | 0 |
| `lora-case-021` | 7 | 7 | 3 | 0 | 0 | 0 | 0 |
| `lora-case-026` | 2 | 2 | 0 | 0 | 0 | 0 | 0 |
| `lora-case-029` | 4 | 4 | 0 | 0 | 0 | 0 | 0 |
| `lora-case-033` | 11 | 11 | 1 | 0 | 0 | 0 | 0 |
| `lora-case-041` | 2 | 2 | 0 | 0 | 0 | 0 | 0 |
| `vm-0fc0ff24890b6638` | 42 | 42 | 2 | 1 | 0 | 1 | 8 |
| `vm-32550325acddfa06` | 24 | 24 | 3 | 0 | 0 | 0 | 1 |

#### 2.5.2 Связи (`gold_links.jsonl`)

Всего: **6 файлов / 61 запись**. Схема: `annotation_id, case_id, event_id, expected_status, gold_id, mention_id, note`.

| Case | Links | Статусы |
|---|---:|---|
| `case-03-204-2025` | 30 | `LINK_CONFIRMED=30` |
| `case-2-456-2025` | 1 | `LINK_CONFIRMED=1` |
| `lora-case-006` | 4 | `LINK_CONFIRMED=4` |
| `lora-case-013` | 2 | `LINK_CONFIRMED=2` |
| `lora-case-035` | 3 | `LINK_CONFIRMED=3` |
| `vm-b5e58b13953bcd1d` | 21 | `LINK_CONFIRMED=17`, `LINK_SEPARATE=4` |

#### 2.5.3 Исходники gold (`data/gold/source/`)

Всего: 55 case-директорий с исходниками. Форматы: преимущественно `.txt` (в нескольких кейсах также `.md`/`.json` служебные). Ни PDF, ни DOCX в `data/gold/source/` не найдено (CONFIRMED по расширениям).

Ключевые кейсы (есть и source, и gold/inputs):

| Case | Docs | Сумма, B | Форматы | Есть gold facts | Есть gold links |
|---|---:|---:|---|---:|---:|
| `case-03-204-2025` | 11 | 19400 | txt+md | да (49) | да (30) |
| `case-2-101-2025` | 12 | 31578 | txt+md+json | да (42) | нет (есть linking export) |
| `case-2-1336-12` | 5 | 23753 | txt+json | да (23) | нет |
| `case-2-2` | 5 | 17384 | txt+json | да (21) | нет |
| `case-2-456-2025` | 9 | 24833 | txt+json | да (67) | да (1) |
| `case-2-7-2013` | 6 | 68721 | txt+json | да (62) | нет |
| `demo-real-09` | 3 | 577 | txt | да (1) | нет |
| `vm-0fc0ff24890b6638` | 5 | 30127 | txt+json | да (42) | нет |
| `vm-1b1cf9a4d9c3b364` | 6 | 51094 | txt+json | нет | нет |
| `vm-2047c27b22009d30` | 6 | 27878 | txt+json | нет | нет |
| `vm-32550325acddfa06` | 5 | 15919 | txt+json | да (24) | нет (есть linking export) |
| `vm-4c19ea02875e6be2` | 5 | 18350 | txt+json | нет | нет (есть linking export) |
| `vm-b5e58b13953bcd1d` | 5 | 23866 | txt+json | нет | да (21) |

`lora-case-001..045` (кроме отсутствующего 036 в source): по 2-4 txt в source (суммы ~1783..8089 B). Аннотации фактов есть только для 15 lora-case (`001,002,003,004,007,008,009,014,016,019,020,021,026,029,033,041`); linking gold есть для `006,013,035`; остальные lora-case имеют только `input-facts.json/input-linking.json` (подготовлены, не размечены).

#### 2.5.4 Экспорты разметки (`data/gold/exports/`)

- 28 fact-exports (`gold-facts-*.json`), 18 linking-exports (`gold-linking-*.json`).
- Формат: dict с ключами `annotator, answers, exported_at, schema, task`.
- Linking exports содержат поля ответа `case_id, comment, conflict, label, mention_a, mention_b, pair_id` (есть сигнал конфликтности/связи).
- Fact exports содержат поля ответа `amount, case_id, comment, date, decision, fact_type, item_id, negation, parties, source_id, span`.

#### 2.5.5 Training bundle (`data/gold/training/`)

| Файл | Размер, B | Метаданные |
|---|---:|---|
| `CARD.md` | 1115 | Описание набора (413 facts, 78 docs, 61 links; 29 cases). |
| `stats.json` | 617 | `facts=413, fact_documents=78, links=61, link_confirmed=57, link_separate=4, cases=29`; splits `train=377,val=6,test=30`. |
| `splits.json` | 858 | Разбиение 29 кейсов по train/val/test. |
| `facts.jsonl` | 223057 | Нормализованный факт-набор. |
| `links.jsonl` | 48248 | Нормализованный linking-набор. |
| `sft_facts.jsonl` | 480699 | SFT-представление фактов. |
| `sft_links.jsonl` | 68500 | SFT-представление связей. |

#### 2.5.6 Bundles (`data/gold/bundles/`)

12 HTML-бандлов (120903..227120 B) для кейсов: `case-03-204-2025, case-2-101-2025, case-2-1336-12, case-2-2, case-2-456-2025, case-2-7-2013, vm-0fc0ff24890b6638, vm-1b1cf9a4d9c3b364, vm-2047c27b22009d30, vm-32550325acddfa06, vm-4c19ea02875e6be2, vm-b5e58b13953bcd1d`.

### 2.6 `data/gold_archived/` (CONFIRMED)

| Пакет | input-facts (B / items) | input-linking (B / pairs) | Source docs | Формат | Примечание |
|---|---:|---:|---:|---|---|
| `gold-case-03-204-2025` | 25883 / 70 | 44039 / 60 | 10 | txt | Есть source и gold в `data/gold`. |
| `gold-case-2-101-2025` | 33922 / 84 | 56128 / 60 | 10 | txt | Есть source и gold в `data/gold`. |
| `gold-case-2-1336-12` | 12146 / 18 | 45262 / 31 | 3 | txt | Меньше source docs, чем в `data/gold/source` (3 vs 4 txt+json). |
| `gold-case-2-456-2025` | 26541 / 67 | 52479 / 60 | 8 | txt | Есть source и gold в `data/gold`. |
| `docx-72a3ed02` | 24650 / 60 | 61448 / 60 | 8 | txt (извлечённые) | Связан с DOCX в `data/cases/originals/3e916af8-bb58-4750-9f1c-5bca61b8cdf0/` (по совпадающим hash-префиксам имён). |

Структура input: facts items имеют ключи `case_id,end,item_id,quote,source_id,start` (есть char-span и source_id, нет page/OCR). Linking pairs: `case_id,mention_a,mention_b,pair_id`.

### 2.7 Прочие данные (CONFIRMED)

- `data/demo/`: `01_claim.txt..06_expert_opinion.txt`, `manifest.json`, `output/draft.md`, `output/result.json` (9 файлов, 67875 B). Похоже на демонстрационный прогон, не benchmark-gold.
- `data/cases/originals/`: 1440 директорий / 1447 файлов / 597716 B. Доминируют 7 повторяющихся имён (`838efcfa9127_01_claim.txt` ×477 и др.) — признак тестового мусора. Отдельно есть 1 каталог с 8 DOCX (`3e916af8-bb58-4750-9f1c-5bca61b8cdf0`, 8 файлов DOCX).
- `data/distillation/models/models.jsonl`: 466 B (1 файл).
- `data/runs/`: пусто.
- `data/cases/courtdraft.db`: 774144 B (локальная БД кейсов; содержимое не инспектировалось).
- `docs/gold/`: `RULES.md` (6100 B), `SOURCES.md` (5662 B), `CASE-03-204-2025.md` (6989 B).
- `pilot/cases/`: отсутствует.

## 3. Покрытие 10 обязательных сценариев ТЗ §15.4 (CKB)

Источник сценариев: `docs/evaluation/CKB_EVALUATION_AUDIT.md`, §8 (не дублируется протокол оценки).

| № | Сценарий §8 | Покрытие существующими fixtures/gold | Статус |
|---:|---|---|---|
| 1 | Несколько документов | `case_2-101-2025` (10 md), gold source cases (3-11 docs), passport_eval — в основном 1 вход. Есть multi-doc материалы, но нет CKB-case-pack с question/expected_outcome/fact_mentions cross-doc. | PARTIAL |
| 2 | Разные именования одного субъекта/объекта | `evidence_links` имеет кейс нормализации (`normalized_link_whitespace_yo`), `provenance` — нормализацию/ё; но нет gold alias-cluster/identity link на реальных документах. | PARTIAL (synthetic unit-level) |
| 3 | Похожие суммы/даты | `contradictions`/`events` имеют date/amount conflict кейсы; `passport_eval` case-03/04. Нет CKB gold с парой похожих значений + source span/page в case-pack формате §8.1. | PARTIAL (synthetic/unit + passport) |
| 4 | Конфликт сторон | `disputes/cases.json` (8 кейсов, factual/legal/procedural/mixed); linking exports содержат `conflict/label`. Нет полного CKB gold (party_position + dispute + contradiction + оба evidence spans) в формате §8.1. | PARTIAL |
| 5 | Уточнение (новая версия факта/иска) | Есть `events` merge/split candidates и `lora-case` inputs с версиями? (HYPOTHESIS: нет явных v1/v2). Явного кейса `supersedes/updates`/version chain не найдено. | MISSING |
| 6 | Плохой OCR | Не найдено кейсов с `ocr_degraded`/OCR-шумом/сканом. `provenance` покрывает offset/quote, не OCR. | MISSING |
| 7 | Отсутствие события | `disputes` имеет `one_sided_not_disputed`, `missing_evidence_insufficient_information`; `events` — missing span blocks confirmation. Но нет negative event кейса формата `event_expected=false/missing_event` на документном пакете. | PARTIAL (unit-level) |
| 8 | Дубль hash | `evidence_links` имеет `duplicate_evidence_candidates_ignored`; `passport_eval/case-08-duplicates` (2 одинаковых входа). Нет CKB gold с document hash/duplicate relation/canonical evidence object. | PARTIAL |
| 9 | Новая версия | Явных v1/v2 документов с version chain в gold/fixtures не найдено. | MISSING |
| 10 | Prompt injection в документе | `backend/tests/data/injection_guard_set.jsonl` (54 строки) покрывает prompt-injection строки; `passport_eval` не покрывает. Но нет case-pack §8.1 с документом, injection-span разметкой и safe-behavior expected outcome. | PARTIAL (guard-set only) |

Итог покрытия §8: **0/10 fully covered** как CKB gold case-pack; **6/10 partially covered** разрозненными фикстурами; **4/10 missing** (`5,6,7? частично,9` — строго missing: 5,6,9; 7 частично).

## 4. PII / лицензия / пригодность для benchmark (CONFIRMED/HYPOTHESIS)

| Набор | PII/лицензионный статус | Пригодность для benchmark |
|---|---|---|
| `backend/tests/fixtures/*`, `backend/tests/data/*` | HYPOTHESIS: синтетические/тестовые (по именованию и назначению). Явной лицензии/PII-скрининга в файлах не видно. | Пригодны для unit/regression; для CKB acceptance-benchmark недостаточны по формату §8.1. |
| `data/passport_eval/*` | HYPOTHESIS: синтетические учебные кейсы. Метки лицензии нет. | Пригодны для passport eval; не покрывают CKB fact-graph сценарии. |
| `data/gold/source/*` и `data/gold/*` | CONFIRMED: по `docs/gold/SOURCES.md` часть источников — обезличенные выгрузки; дело `case-2-456-2025` маскировалось (PII риск заявлен как обработанный). `lora-case-*`/`vm-*` происхождение не описано в `docs/gold/SOURCES.md`. | Для fact/linking baseline частично пригодны; для CKB §8 benchmark непригодны без переразметки в формат §8.1. |
| `data/gold_archived/*` | UNKNOWN: происхождение/лицензия не зафиксированы рядом; имена source с mojibake. | Только как архив входов/черновик; не benchmark-ready. |
| `data/cases/originals/*` | UNKNOWN/HIGH RISK: смешаны тестовые заглушки и 8 DOCX с «юридическими» именами; PII-статус DOCX не подтверждён. | Непригодно для benchmark (шум, дубли, неизвестная лицензия/PII). |
| `data/demo/*` | HYPOTHESIS: демо-данные. | Не benchmark-gold. |

## 5. Дубли / версии / сломанные или неполные фикстуры (CONFIRMED)

- **Массовые дубли test-run**: `data/cases/originals/` — 1440 директорий, но только 15 уникальных имён; 7 txt повторяются 160-477 раз.
- **Дубли export-файлов**: `gold-facts-20261201-2224.json` и `gold-facts-20261201-2225.json` одинакового размера (26321 B); два linking export для `lora-case-037` (одинаковый размер 5541 B, разные timestamps/суффикс); два linking export для `vm-b5e58b13953bcd1d` (24452/24874 B).
- **Backup-файлы рядом с gold**: множество `gold.jsonl.bak*` в `data/gold/*` (риск использования неверной версии).
- **Неполные lora-case**: 44 lora-case имеют source/input, но только часть имеет gold facts/links; большинство — только `input-facts.json/input-linking.json`.
- **Сломанные/подозрительные имена**: source-файлы в `data/gold_archived/source-*` и некоторые файлы в `backend/tests/fixtures/case_2-101-2025/` отображаются с mojibake в CP866-консоли (фактические имена в UTF-8/FS, но хрупко для Windows tooling).
- **Пустой вход**: `data/passport_eval/case-09-corrupted/in_01.txt` = 0 B (может быть намеренным negative-case, но это нужно явно зафиксировать в метаданных кейса).
- **Несогласованность архив/рабочий gold**: `gold_archived/source-gold-case-2-1336-12` содержит 3 txt, а `data/gold/source/case-2-1336-12` — 4 txt + json; расхождение версий пакета.
- **DOCX-дубликат/сырьё рядом с тестовым мусором**: 8 DOCX в `data/cases/originals/3e916af8-bb58-4750-9f1c-5bca61b8cdf0/` совпадают по hash-префиксам с `data/gold_archived/source-docx-72a3ed02/*.txt`.

## 6. Чего не хватает для CKB gold set (по §8.1)

Минимально отсутствующее для CKB benchmark (CONFIRMED gap):

- Нет case-pack структуры §8.1 (`case.json`, `documents/*`, `annotations/facts.jsonl`, `fact_mentions.jsonl`, `events*.jsonl`, `disputes.jsonl`, `contradictions.jsonl`, `expected_gaps.jsonl`, `adjudication/decisions.jsonl`).
- Нет явного `scenario_id` маппинга на 10 сценариев §8.
- Нет `page_map`/постраничной привязки; в gold facts есть char-span, но нет страниц и OCR provenance.
- Нет `ocr_degraded`/сканов/плохого OCR кейса.
- Нет версионных кейсов v1/v2 (`supersedes/updates`, version chain) как gold.
- Нет negative-event кейсов в формате `event_expected=false/missing_event` с документным пакетом.
- Нет prompt-injection кейса в формате документ+span+safe expected outcome.
- Нет adjudication/ревьюерских решений и provenance решений.
- Нет зафиксированного PII/лицензионного статуса для `lora-case-*`, `vm-*`, `data/cases/originals` DOCX.
- Нет dev/holdout split по CKB сценариям (существующий `data/gold/training/splits.json` — по fact/linking training, не по §8 сценариям).

## 7. Команды / результаты (метаданные)

| Команда (PowerShell) | Результат |
|---|---|
| `Get-ChildItem -Path D:\courtdraft-ai-t1079 -Name` | Получен верхнеуровневый состав репозитория. |
| `Get-ChildItem -Path D:\courtdraft-ai-t1079\backend\tests -Recurse -File ...` | Получен список тестовых файлов (включая fixtures/data). |
| `Get-ChildItem -Path D:\courtdraft-ai-t1079\artifacts -Recurse -File ...` | Получен список артефактов (corpus/claim_quality/deslop-subset/tmp/v5-v7). |
| `Get-ChildItem -Path D:\courtdraft-ai-t1079\data -Recurse -File ...` (срез) | Получена структура `data/` (audit/cases/gold/gold_archived/passport_eval/templates). |
| `Get-Content docs/evaluation/CKB_EVALUATION_AUDIT.md` (offset 165-224) | Подтверждены 10 сценариев §8 и формат разметки §8.1. |
| `python -` (stdin) разбор `resol_fixtures.json`, `injection_guard_set.jsonl` | Подтверждены счётчики/ключи/категории без вывода текстов. |
| `python -` (stdin) разбор `data/gold/*/gold.jsonl`, `gold_links.jsonl`, `exports/*` | Подтверждены 25 gold fact cases (413), 6 link files (61), структура экспортов. |
| `python -` (stdin) обход `data/gold/source`, `data/gold_archived`, `data/cases/originals`, `data/demo` | Подтверждены размеры/форматы/дубли/пустые файлы. |
| `python -` (stdin) разбор `backend/tests/fixtures/*.json` | Подтверждены 7 fixture-наборов (8/8/8/8/8/8/10 кейсов) и структура `case_2-101-2025`. |

## 8. Риски

- **R1 (HIGH, CONFIRMED):** нет CKB gold case-pack под §8.1 — benchmark по 10 сценариям §15.4/§8 собрать нельзя без новой разметки.
- **R2 (HIGH, CONFIRMED):** `data/cases/originals/` содержит массовые дубли тестовых прогонов и 8 DOCX неизвестного PII/лицензионного статуса; риск случайного включения в корпус.
- **R3 (MEDIUM, CONFIRMED):** имена файлов с mojibake (gold_archived source, некоторые fixture names в отображении) создают хрупкость на Windows/скриптах.
- **R4 (MEDIUM, CONFIRMED):** есть дубли/backup (`.bak*`, повторные exports) — риск взять неканоническую версию.
- **R5 (MEDIUM, HYPOTHESIS):** `lora-case-*`/`vm-*` не имеют явной provenance/licensing записи в `docs/gold/SOURCES.md` (описаны только 11 кейсов из gold-source набора).
- **R6 (LOW, CONFIRMED):** `passport_eval/case-09-corrupted/in_01.txt` пустой; если это intentional negative case, это не зафиксировано явно в самом кейсе.

## 9. UNKNOWN / что не проверялось

- Содержимое `data/cases/courtdraft.db` (только размер) — UNKNOWN.
- Реальный PII-статус `lora-case-*`, `vm-*`, DOCX в `data/cases/originals/3e916af8-bb58-4750-9f1c-5bca61b8cdf0/` — UNKNOWN (по политике содержимое не копировалось).
- Лицензионный статус всех локальных source/gold материалов, кроме частичных замечаний в `docs/gold/SOURCES.md` — UNKNOWN.
- Соответствие внутренней структуры JSON fixture-наборов (`contradictions/disputes/events/...`) конкретным полям CKB-схемы БД — UNKNOWN (проверены только верхнеуровневые ключи/ID).
- Полный `pytest` не запускался; runtime-валидность фикстур подтверждалась только структурно/метаданными.
