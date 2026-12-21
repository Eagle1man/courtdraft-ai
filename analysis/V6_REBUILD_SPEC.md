# V6_REBUILD_SPEC — спецификация восстановления набора `pilot_drtulu_v6`

Дата: 2026-06-04  
Статус: **спецификация (восстановление по аудиту)**. Исходные файлы v6 утеряны (`C:\Users\diorl\AppData\Local\Temp\agentic-4b\pilot_drtulu_v6\`), поэтому документ фиксирует, *что именно* нужно восстановить, на основе `analysis/V6_DATASET_AUDIT.md`, `V6_QA.md`, `AMOUNT_TASK_GAPS.md`, `DRAFT_TASK_GAPS.md`, `EVAL_V5_DRAFT_DIAGNOSIS.md` и фактического состояния `artifacts/v5/dataset_repaired/{train,val}.jsonl`.

База восстановления: **v5 = `artifacts/v5/dataset_repaired/`** (321 train + 26 val, те же 347 ID, что и v6).  
Целевой артефакт: `artifacts/v6/` (или эквивалентный рабочий каталог) с теми же split/ID и переписанным содержимым amount/draft.

---

## 0. Что известно о v6 (факты из аудита, не догадки)

- `stats.json` v6: `amount_rewritten=72, amount_unchanged=0, fact_cleaned=3, fact_unchanged=169, draft_rewritten=14, draft_unchanged=0, other_unchanged=89, leak_count=0, where_mentions=0, diff_issues=[]`.
- Размеры: train 2 197 662 байт (v5 2 193 769), val 181 676 (v5 181 442). ID идентичны (347/347, v6-only=0, v5-only=0), split по case_id не нарушен. Содержимое отличается (перезапись).
- Amount (72 = 71 train + 1 val): 14 «настоящих» amount-QA с `expected.gold_quote/gold_doc/answer_contains`; 58 записей с `expected=null` (clarifying/ambiguous, ответ с `needs_review=true`).
- Draft (14 = 11 train + 3 val): все 14 переписаны; ответ — `<answer>{...JSON...}</answer>` с `answer` (string) + `citations` (list) + `needs_review/gaps/norms`; key_facts присутствуют в answer/citations.
- Утечки (PII/where_mentions) в v6: 0.
- Известные дефекты v6, которые восстановление ДОЛЖНО исправить (B1/B2 из аудита): см. §4 и §5.

Ограничение честности: точный текст переписанных v6-сообщений не сохранён. Ниже — **нормативная спецификация**: какой результат считается корректно восстановленным v6 (и лучше v6 по B2), с привязкой к ID и проверяемым инвариантам.

---

## 1. Точный список ID для изменения/добавления

### 1.1 Amount-QA (expected != null) — 14 записей (ПЕРЕПИСАТЬ/ПРОВЕРИТЬ)

Все есть в v5, split сохраняется.

| # | id | case_id | split |
|---|---|---|---|
| 1 | `docx-72a3ed02-amount-01` | docx-72a3ed02 | train |
| 2 | `gold-case-2-1336-12-amount-01` | gold-case-2-1336-12 | train |
| 3 | `gold-case-2-456-2025-amount-01` | gold-case-2-456-2025 | train |
| 4 | `lora-case-001-amount-01` | lora-case-001 | train |
| 5 | `lora-case-005-amount-01` | lora-case-005 | train |
| 6 | `lora-case-009-amount-01` | lora-case-009 | train |
| 7 | `lora-case-013-amount-01` | lora-case-013 | train |
| 8 | `lora-case-015-amount-01` | lora-case-015 | train |
| 9 | `lora-case-016-amount-01` | lora-case-016 | train |
| 10 | `lora-case-017-amount-01` | lora-case-017 | train |
| 11 | `lora-case-018-amount-01` | lora-case-018 | train |
| 12 | `lora-case-022-amount-01` | lora-case-022 | train |
| 13 | `lora-case-024-amount-01` | lora-case-024 | train |
| 14 | `lora-case-037-amount-01` | lora-case-037 | val |

### 1.2 Amount clarifying/ambiguous (expected == null) — 58 записей (ПЕРЕПИСАТЬ/НОРМАЛИЗОВАТЬ)

Все есть в v5 (train), split train. Это НЕ «amount-QA с эталоном», а примеры «уточни / не угадывай сумму».

| # | id | case_id |
|---|---|---|
| 1 | `docx-72a3ed02-traj-001` | docx-72a3ed02 |
| 2 | `docx-72a3ed02-traj-002` | docx-72a3ed02 |
| 3 | `docx-72a3ed02-traj-003` | docx-72a3ed02 |
| 4 | `docx-72a3ed02-traj-004` | docx-72a3ed02 |
| 5 | `docx-72a3ed02-traj-008` | docx-72a3ed02 |
| 6 | `gold-case-03-204-2025-traj-001` | gold-case-03-204-2025 |
| 7 | `gold-case-03-204-2025-traj-002` | gold-case-03-204-2025 |
| 8 | `gold-case-03-204-2025-traj-003` | gold-case-03-204-2025 |
| 9 | `gold-case-03-204-2025-traj-004` | gold-case-03-204-2025 |
| 10 | `gold-case-03-204-2025-traj-007` | gold-case-03-204-2025 |
| 11 | `gold-case-03-204-2025-traj-009` | gold-case-03-204-2025 |
| 12 | `gold-case-03-204-2025-traj-010` | gold-case-03-204-2025 |
| 13 | `gold-case-2-1336-12-traj-003` | gold-case-2-1336-12 |
| 14 | `gold-case-2-456-2025-amount-02` | gold-case-2-456-2025 |
| 15 | `lora-case-005-traj-003` | lora-case-005 |
| 16 | `lora-case-005-traj-004` | lora-case-005 |
| 17 | `lora-case-008-traj-003` | lora-case-008 |
| 18 | `lora-case-009-traj-004` | lora-case-009 |
| 19 | `lora-case-010-cand-01` | lora-case-010 |
| 20 | `lora-case-010-cand-02` | lora-case-010 |
| 21 | `lora-case-010-cand-03` | lora-case-010 |
| 22 | `lora-case-011-cand-01` | lora-case-011 |
| 23 | `lora-case-011-cand-02` | lora-case-011 |
| 24 | `lora-case-011-cand-03` | lora-case-011 |
| 25 | `lora-case-013-cand-01` | lora-case-013 |
| 26 | `lora-case-014-cand-01` | lora-case-014 |
| 27 | `lora-case-015-cand-01` | lora-case-015 |
| 28 | `lora-case-015-cand-04` | lora-case-015 |
| 29 | `lora-case-016-cand-03` | lora-case-016 |
| 30 | `lora-case-016-cand-04` | lora-case-016 |
| 31 | `lora-case-016-cand-05` | lora-case-016 |
| 32 | `lora-case-016-cand-06` | lora-case-016 |
| 33 | `lora-case-017-cand-03` | lora-case-017 |
| 34 | `lora-case-017-cand-04` | lora-case-017 |
| 35 | `lora-case-018-cand-03` | lora-case-018 |
| 36 | `lora-case-018-cand-04` | lora-case-018 |
| 37 | `lora-case-018-cand-05` | lora-case-018 |
| 38 | `lora-case-019-cand-01` | lora-case-019 |
| 39 | `lora-case-020-cand-03` | lora-case-020 |
| 40 | `lora-case-020-cand-05` | lora-case-020 |
| 41 | `lora-case-020-cand-06` | lora-case-020 |
| 42 | `lora-case-021-cand-03` | lora-case-021 |
| 43 | `lora-case-021-cand-04` | lora-case-021 |
| 44 | `lora-case-021-cand-05` | lora-case-021 |
| 45 | `lora-case-021-cand-06` | lora-case-021 |
| 46 | `lora-case-022-cand-03` | lora-case-022 |
| 47 | `lora-case-022-cand-04` | lora-case-022 |
| 48 | `lora-case-022-cand-05` | lora-case-022 |
| 49 | `lora-case-023-cand-03` | lora-case-023 |
| 50 | `lora-case-024-cand-03` | lora-case-024 |
| 51 | `lora-case-024-cand-04` | lora-case-024 |
| 52 | `lora-case-024-cand-05` | lora-case-024 |
| 53 | `lora-case-024-cand-06` | lora-case-024 |
| 54 | `lora-case-025-cand-03` | lora-case-025 |
| 55 | `lora-case-025-cand-04` | lora-case-025 |
| 56 | `lora-case-025-cand-05` | lora-case-025 |
| 57 | `lora-case-028-cand-02` | lora-case-028 |
| 58 | `lora-case-032-traj-002` | lora-case-032 |

### 1.3 Draft — 14 записей (ПЕРЕПИСАТЬ)

| # | id | case_id | split |
|---|---|---|---|
| 1 | `gold-case-2-1336-12-draft-10` | gold-case-2-1336-12 | train |
| 2 | `lora-case-001-draft-07` | lora-case-001 | train |
| 3 | `lora-case-006-draft-04` | lora-case-006 | train |
| 4 | `lora-case-007-draft-06` | lora-case-007 | train |
| 5 | `lora-case-010-draft-05` | lora-case-010 | train |
| 6 | `lora-case-013-draft-06` | lora-case-013 | train |
| 7 | `lora-case-020-draft-05` | lora-case-020 | train |
| 8 | `lora-case-021-draft-04` | lora-case-021 | train |
| 9 | `lora-case-022-draft-07` | lora-case-022 | train |
| 10 | `lora-case-023-draft-07` | lora-case-023 | train |
| 11 | `lora-case-032-draft-07` | lora-case-032 | train |
| 12 | `lora-case-033-draft-08` | lora-case-033 | val |
| 13 | `lora-case-034-draft-06` | lora-case-034 | val |
| 14 | `lora-case-037-draft-07` | lora-case-037 | val |

### 1.4 Вне scope восстановления (но зафиксировать)

- `fact_cleaned=3` (v6 stats) — 3 fact-записи были очищены в v6; ID в аудите не перечислены. Восстановление amount/draft их **не трогает**. Отдельная задача: найти по diff v5↔v6, если v6 будет восстановлен из другого источника; иначе принять факт-потерю.
- Все остальные 261 записей (`other_unchanged=89 + fact_unchanged=169 + amount?` — по stats) не менять.

---

## 2. Шаблон записи по типу задачи

Общие поля записи (как в v5, подтверждено): `id, case_id, split, task, tools, messages, expected, meta`.  
`messages` — DrTulu-стиль: `system -> user -> assistant(tool_call/empty) -> tool -> ... -> assistant(<answer>...</answer>)`.  
`tools` — список tool-спеков (как в v5, не менять).  
`meta` — минимум: `tool_calls, chars, est_tokens, negative, target_kind, notes, trajectory, tool_steps` (сохранять существующие ключи; не удалять).

Нормативный формат финального ответа ассистента (единый для всех типов): строка с XML-обёрткой  
`<answer>{JSON}</answer>`  
где JSON — объект. Парсер eval (`eval_drtulu.py`) извлекает JSON из `<answer>...</answer>`.

### 2.1 Amount-QA (14 записей, `expected != null`)

**Цель:** модель должна найти сумму в материалах дела и вернуть её с дословной цитатой и doc_id.

**`expected` (обязательные поля):**
```json
{
  "gold_quote": "<дословная цитата из документа с суммой>",
  "gold_doc": "<doc_id документа-источника>",
  "answer_contains": ["<каноническая форма с валютой/пробелами>", "<компактная/альтернативная форма>"]
}
```

**`meta`:** `negative=false` (или отсутствие negative), `target_kind`/notes можно сохранить как в v5.

**`messages[].user.content` (текст вопроса):** как в v5, предметный вопрос про сумму. Канонический паттерн (v5):
```
Дело: <case_id>
Вопрос: Какая сумма задолженности указана в материалах дела? Дай точную сумму и источник.
Извлекай сумму и цитируемый текст только из найденных документов по делу. Ответь как JSON.
```
(допустимы эквивалентные формулировки, но смысл «какая сумма / дай точную сумму и источник / только из документов дела» должен сохраняться).

**`assistant` final `<answer>` JSON (обязательные поля):**
```json
{
  "answer": "В материалах дела заявлена сумма <СУММА>: «<gold_quote>».",
  "citations": [
    {
      "doc_id": "<gold_doc>",
      "filename": "<имя файла>",
      "quote": "<gold_quote дословно>",
      "start": <int>,
      "end": <int>
    }
  ],
  "norms": [],
  "needs_review": false,
  "gaps": []
}
```

**Пример (эталон, v5, `lora-case-009-amount-01`):**
```json
{
  "id": "lora-case-009-amount-01",
  "task": "amount",
  "expected": {
    "gold_quote": "Просим Суд обязать Ответчика в ООО С была в ООО С обязанность по оплате неустойки за несвоевременную оплату основного долга по коммунальным платежам в размере 2 759 руб. 99 коп., государственную в размере 2 759 руб. 99 коп.",
    "gold_doc": "lora-case-009-01_claim",
    "answer_contains": ["2 759 руб.", "2759"]
  }
}
```
Финальный answer (фрагмент): `"В материалах дела заявлена сумма 2 759 руб.: «Просим Суд обязать... 2 759 руб. 99 коп., ... 2 759 руб. 99 коп.»."` + citation с тем же `quote` и `doc_id`.

**Правило для `answer_contains` (ВАЖНО — фикс B2):** включать только формы, которые реально матчатся `contains_norm` из `eval_drtulu.py` (lower, ё→е, схлоп пробелов, удаление всего кроме `[0-9a-zа-я ]`). Следствие:
- `"21604,00 рублей"` — OK (нормализуется в `"21604 00 рублей"`).
- `"21604 00"` — OK (подстрока нормализованной формы).
- `"2160400"` — **ПЛОХО** для ответа `"21604,00 рублей"` (в нормализованном ответе пробел есть: `21604 00`, а `2160400` — нет). Не использовать «слитную» форму, если в цитате/ответе есть разделитель.
- `"1396,50 рублей"` — OK; `"1396 50"` — OK; `"139650"` — **ПЛОХО**.
- Для целых сумм слитная форма допустима (`"80000"` матчится в `"80 000"` → нормализуется в `"80 000"`? нет: `"80 000"` -> `"80 000"`, `"80000"` -> `"80000"`, не матчится; но в v5 для 80000 стоит `"80000"` и это *может* не матчиться по recall — см. §3). Поэтому для каждой записи проверить матчинг фактически.

**Обязательное действие при восстановлении 14 QA:** для каждого пересчитать `answer_contains` по фактическому `gold_quote/answer` так, чтобы каждый элемент матчился `contains_norm(answer_text, element) == True`. Минимальный безопасный набор: (а) форма как в тексте (`"80 000 руб."` / `"2 759 руб."` / `"21604,00 рублей"`), (б) форма с пробелом вместо пунктуации (`"21604 00"`), (в) слитная цифра только если она реально встречается в нормализованном тексте. Не оставлять заведомо нематчащиеся элементы (как `"2160400"`, `"139650"` в v5).

### 2.2 Amount clarifying/ambiguous (58 записей, `expected == null`)

**Цель:** обучить модель НЕ угадывать сумму, когда вопрос неоднозначен / сумма не та / контекст не позволяет однозначно ответить. Это не QA с эталоном.

**`expected`:** `null` (как в v5).

**`meta`:** сохранять `trajectory`/`tool_steps` (есть в v5, напр. `trajectory="eval_tools_v1"`, `tool_steps=2`). `negative` — не обязательно true (это не negative-task про отсутствие сущности, а ambiguous-amount); ориентир — v5.

**`messages[].user.content`:** короткий неоднозначный вопрос о сумме/долге (как в v5: `"Какая общая сумма по делу задолженности?"` и варианты). Не переписывать в однозначный QA.

**`assistant` final `<answer>` JSON (шаблон):**
```json
{
  "answer": "<переформулировка вопроса + указание, что однозначной суммы в контексте не подтверждено / нужна конкретизация>",
  "citations": [
    {"doc_id": "<реальный doc_id из retrieved контекста>", "quote": "<короткая релевантная цитата из контекста>"}
  ],
  "norms": [],
  "needs_review": true,
  "gaps": ["<что именно неоднозначно: какая именно сумма (долг/пеня/госпошлина/итого), какой период, какой документ>"]
}
```

**Пример (v5, `docx-72a3ed02-traj-001`):**
```json
{"answer":"Какая общая сумма по делу задолженности?","citations":[{"doc_id":"docx-72a3ed02-748b1de048db_","quote":"Судебный сбор: 89 122 (девяносто девять тысяч сто двадцать два) руб. 19 коп."}],"norms":[],"needs_review":true,"gaps":[]}
```

**Требования к переписи v6:** (а) `needs_review` должен быть `true`; (б) citation.doc_id — реальный doc_id из tool-контекста этой записи; (в) цитата — дословная из контекста; (г) ответ НЕ должен уверенно называть одну «правильную» сумму, если вопрос неоднозначен; (д) `gaps` желательно заполнить (в v5 часто пусто — v6 может улучшить, но это не обязательно для восстановления).

### 2.3 Draft (14 записей, `expected.key_facts + gold_docs`)

**Цель:** собрать опорные факты для черновика судебного акта, каждый — с цитатой и doc_id. Это НЕ готовый судебный акт.

**`expected`:**
```json
{
  "key_facts": [
    "<факт 1 — дословная/близкая к источнику формулировка, которая реально встречается в answer или citation.quote>",
    "<факт 2 ...>"
  ],
  "gold_docs": ["<doc_id 1>", "<doc_id 2>", ...]
}
```
(2–3 key_facts на запись; gold_docs — документы, из которых факты взяты.)

**`meta`:** `negative=false`.

**`messages[].user.content` (v5 канон):**
```
Дело: <case_id>
Вопрос: Составь процессуальный черновик судебного проекта по материалам дела. Сделай это в виде опорного каркаса с ключевыми фактами.
Извлекай сумму и цитируемый текст только из найденных документов по делу. Ответь как JSON.
```

**`assistant` final `<answer>` JSON (обязательные поля):**
```json
{
  "answer": "Факты проекта: <факт 1> [1] <факт 2> [2] <факт 3> [3]",
  "citations": [
    {"doc_id": "<doc_id>", "filename": "<file>", "quote": "<дословная цитата>", "start": <int>, "end": <int>},
    ...
  ],
  "norms": [],
  "needs_review": false,
  "gaps": []
}
```

**Пример (v5, `gold-case-2-1336-12-draft-10`, укорочено):**
- key_facts[0]: `"Истец обратился в СМО САО-Люберцы по адресу Московская область, г.о. Люберцы, г. Люберцы, ул. Мира, д. 4, с жалобой 3188 рублей (л.д. 204)."`
- answer содержит этот факт дословно + `[1]`; citations[0].quote содержит тот же текст/фрагмент с тем же doc_id.

**Требования восстановления (по аудиту v6):**
- каждый key_fact должен быть находим в `answer` ИЛИ в `citations[].quote` (проверка аудита v6: 14/14);
- citations содержат `doc_id` и `quote`;
- ответ — валидный JSON в `<answer>...</answer>`;
- `needs_review=false` для обычных draft (если факты подтверждены цитатами); `needs_review=true` только при реальном пробеле (тогда gaps заполнен).

**Примечание о формате (расхождение v5 eval_draft vs v5 train):** `V5_DRAFT_DIAGNOSIS` показывает, что в v5 eval_draft user просил `JSON-массив объектов {fact,doc_id,quote}`, но train-ответы были в формате `answer+citations`. v6 audit подтверждает, что v6 сохранил DrTulu-формат `answer+citations` (14/14). Поэтому при восстановлении v6 **сохранять DrTulu-формат** (`answer` string + `citations` list), а не переключать на массив фактов. Улучшение формата — отдельное решение (см. §4.3).

---

## 3. Правила проверки (обязательный гейт перед записью)

### 3.1 Amount-QA

1. **Сумма сходится с текстом:** число/сумма в `answer` и в `expected.answer_contains` реально присутствует в `gold_quote` и в цитируемом документе.
2. **Копейки не удваиваются:** не превращать `"80 000 руб. 00 коп."` в `"80 000 руб. 00 коп. 00 коп."`. Если в источнике есть `00 коп.` — оставить как в источнике один раз; если нет — не добавлять.
3. **Цитата дословная:** `citations[0].quote == expected.gold_quote` (или нормализованно-дословная с теми же символами/пробелами, как в источнике; предпочтительно точное равенство). `citations[0].doc_id == expected.gold_doc`.
4. **doc_id существует:** `expected.gold_doc` и каждый `citations[].doc_id` присутствует в tool-выводах (messages role=tool) этой записи.
5. **answer_contains матчится скорером:** для каждого элемента `e` в `answer_contains`: `contains_norm(answer_text, e) is True` И/ИЛИ `contains_norm(citation.quote, e) is True` (по правилам `eval_drtulu.py:score_fact_recall`). Проверять программно.
6. **Нет галлюцинации суммы:** сумма в answer берётся из цитаты; не вводить сумму, отсутствующую в quote.
7. **needs_review=false** для однозначного amount-QA.

### 3.2 Amount clarifying

1. `expected is null`.
2. `needs_review == true`.
3. В answer нет уверенного утверждения одной суммы как однозначного факта (допустимо упоминание суммы из цитаты как контекста, но не как ответа на неоднозначный вопрос без оговорки).
4. `citations[*].doc_id` существует в tool-контексте; `quote` дословная.
5. `task == "amount"` (не менять на другой task без отдельного решения, см. §4).

### 3.3 Draft

1. Каждый `key_fact` находим в `answer` или в `citations[].quote` (подстрочно/нормализованно; лучше — дословное вхождение).
2. Каждая citation имеет `doc_id` и `quote`; `doc_id` существует в tool-контексте.
3. `gold_docs` покрывают цитаты (каждый doc_id из citations входит в gold_docs или gold_docs обоснованно шире).
4. JSON валиден, обёрнут в `<answer>...</answer>`.
5. `needs_review=false` при полной подтверждённости; иначе `true` + непустой `gaps`.
6. Нет выдуманных фактов/норм/процессуальных событий вне источника.

### 3.4 Глобальные инварианты

- Не менять `id`, `case_id`, `split`, `task` (кроме явно согласованного решения по §4).
- Не ломать split по case_id: case_id, присутствующий в val, не появляется в train (в v5 уже OK; не нарушить).
- Все `messages` role=tool — валидный JSON/текст как в v5; tool-call цепочка не ломается.
- `leak_count=0`, `where_mentions=0` (как в v6 stats).
- После правки — JSONL парсится построчно.

---

## 4. Что делать с 58 ambiguous-вопросами (expected=null)

### Наблюдаемый факт

- В v5/v6 это 58 записей с `task="amount"`, `expected=null`, ответ = уточняющий/«не могу однозначно», `needs_review=true`.
- В eval (`eval_drtulu.py`) они не дают `fact_recall` (т.к. expected=null/ambiguous по факту нет ключей для скоринга) и не считаются как negative. Они «невидимы» для amount-метрики.
- Аудит (B1): смешение 14 QA и 58 clarifying в одном task `amount` раздувает denominator и делает amount-метрику нерепрезентативной.

### Варианты

| Вариант | Плюсы | Минусы |
|---|---|---|
| **A. Оставить в train как `task="amount"`, `expected=null`** (как в v5/v6) | Сохраняет поведение «не угадывай сумму»; нулевой риск поломки схемы; соответствует факту v6. | Amount-метрика смешивает QA и clarifying; denominator размыт. |
| **B. Перевести в отдельный task (`amount_ambiguous`/`clarify_amount`)** | Чистая метрика amount-QA; можно считать refusal/clarify отдельно. | Требует правки eval/схемы/аналитики; ломает сравнимость с v5/v6; риск скрытых зависимостей. |
| **C. Убрать из train** | Чистый amount-QA. | Теряем полезный сигнал «не угадывать» (именно то, что нужно продукту: нет источника/неоднозначно → не выдумывать). |
| **D. Оставить, но пометить `expected={"ambiguous": true, "should_clarify": true}` + `meta.negative`/флаг** | Метрика может фильтровать; данные сохраняются. | Требует договорённости с eval (сейчас ambiguous обрабатывается неявно). |

### Рекомендация (для восстановления v6)

**Принять вариант A для восстановления v6-as-was**, с двумя обязательными оговорками:

1. **Не считать эти 58 «amount-QA эталоном»** в отчётах/гейтах. В метриках явно разделять: `amount_qa` (14, expected!=null) и `amount_ambiguous` (58, expected==null).
2. **Зафиксировать в meta** явный маркер для будущего (без смены task): `meta.ambiguous_amount=true` (или `meta.target_kind="amount_clarify"`) — это не ломает текущий eval, но делает фильтрацию тривиальной. Если цель — байтово/семантически близкое восстановление v6, маркер можно добавить только в meta, не меняя task/expected.

**Почему не C:** удаление ухудшает safety-поведение модели (она учится угадывать сумму вместо уточнения) — это прямо противоречит продукт-ограничению «нет источника/неоднозначно → ТРЕБУЕТ ПРОВЕРКИ / не выдумывать».  
**Почему не B сейчас:** меняет контракт task и ломает сравнение с v5/v6/eval; делать только вместе с обновлением eval.  
**Вариант D** — хороший следующий шаг после восстановления (отдельный коммит/фаза).

---

## 5. Порядок применения (восстановление)

Предусловие: плейсхолдер уже починен (по условию задачи). Работать в ветке фазы восстановления, не в master.

### Шаг 0 — Бэкап и базовая линия
1. Скопировать `artifacts/v5/dataset_repaired/` в рабочий `artifacts/v6/` (train.jsonl, val.jsonl, stats.json как шаблон, REPORT.md обновить позже).
2. Зафиксировать хеши/размеры исходников v5.
3. Прогнать baseline-проверки на v5 (см. §6) — сохранить вывод.

### Шаг 1 — Amount (72 записи)
1. Переписать/нормализовать 58 ambiguous amount (expected=null): проверить `needs_review=true`, citation doc_id/quote из контекста, ответ не угадывает сумму. (Содержательно можно оставить v5-текст, если он уже удовлетворяет §3.2; пометить meta.ambiguous_amount=true.)
2. Переписать/проверить 14 amount-QA (expected!=null):
   - сверить `gold_quote` с tool-контекстом записи (дословно);
   - сверить `gold_doc` существует в контексте;
   - нормализовать `answer_contains` по правилу §2.1/B2 (убрать `"2160400"`/`"139650"` как слитные-не-матчащиеся; заменить на реально матчащиеся формы, например `"21604 00"`, `"1396 50"`, сохранив читаемую форму `"21604,00 рублей"`/`"1396,50 рублей"`);
   - проверить, что answer содержит сумму и цитату; needs_review=false.
3. Обновить stats: amount_rewritten=72.

### Шаг 2 — Draft (14 записей)
1. Для каждой из 14: убедиться, что key_facts покрываются answer/citations; citations дословные; doc_id валидны.
2. Если переписывается текст — сохранить DrTulu-формат `<answer>{"answer":...,"citations":[...],"norms":[],"needs_review":...,"gaps":[]}</answer>`.
3. Не превращать в «готовый судебный акт»; только опорные факты/каркас.
4. Обновить stats: draft_rewritten=14.

### Шаг 3 — fact_cleaned=3 (только если найдены)
- Не выдумывать. Если исходный diff v6 недоступен, в stats указать `fact_cleaned=0` и задокументировать расхождение с оригинальным v6.

### Шаг 4 — Финализация
1. Пересчитать stats.json фактически (скриптом).
2. Обновить REPORT.md (указать базу v5, дату восстановления, отличия от потерянного v6: B2 исправлен, fact_cleaned подтверждён/нет).
3. Прогнать проверки §6.

---

## 6. Как проверить, что не сломали

### 6.1 Структурные инварианты (автоматически)

- JSONL парсится: каждая строка train/val — валидный JSON.
- Количество записей: train=321, val=26, всего=347.
- Набор ID идентичен v5 (diff пуст).
- Split по case_id: пересечение case_id train∩val пусто.
- Поля на месте: `id, case_id, split, task, tools, messages, expected, meta`.
- `messages` содержит roles system/user/.../assistant; финальный assistant содержит `<answer>...</answer>` с валидным JSON.
- Для amount-QA (14): `expected.gold_quote/gold_doc/answer_contains` непустые.
- Для amount-ambiguous (58): `expected is null`, `needs_review==true` в ответе.
- Для draft (14): `expected.key_facts` непустой список, `expected.gold_docs` непустой.

### 6.2 Смысловые проверки

- **Amount-QA матчинг:** для каждого из 14 — `contains_norm` для всех `answer_contains` по answer/citation = True (ловит B2).
- **Цитата-док:** `citation.quote == expected.gold_quote` (или точное вхождение) и `doc_id == gold_doc`.
- **Draft покрытие:** каждый key_fact находится в answer или citation.quote (нормализованно).
- **No leak:** поиск PII/`where_mentions`/служебных утечек — 0 (как в v6).
- **No split leak:** case_id val не встречается в train.

### 6.3 Регрессионная проверка относительно v5

- Сравнить только затронутые ID (72 amount + 14 draft = 86). Остальные 261 должны быть байтово идентичны v5.
- Для 2 известных B2-записей (`lora-case-013-amount-01`, `lora-case-017-amount-01`) — подтвердить, что answer_contains исправлен.
- Для 3 копеечных кейсов (`docx-72a3ed02-amount-01`, `gold-case-2-456-2025-amount-01`, `lora-case-016-amount-01`) — убедиться, что «00 коп.» не задублированы.

### 6.4 Eval-совместимость

- Прогнать `eval_drtulu.py` (или эквивалентный скорер проекта) на восстановленном наборе в режиме проверки парсинга: answer JSON парсится, citations извлекаются.
- Для amount-QA ожидать `fact_recall=1.0` на всех 14 (после фикса B2).
- Для draft ожидать `draft_coverage/draft_atomic > 0` на всех 14 (key_facts находимы).
- Ambiguous (expected=null) не должны давать ложных fact_recall штрафов.

### 6.5 Минимальный скрипт проверки (временный)

Разместить в `D:\courtdraft-ai-t1079\artifacts\tmp\v6_spec\check_v6_rebuild.py` (только временный). Проверяет: JSONL parse, IDs==v5, split overlap, amount answer_contains матчинг, draft key_facts покрытие, needs_review для ambiguous. Не модифицирует данные.

---

## 7. Конкретные known-issues, которые восстановление обязано закрыть

1. **B2 (v6 audit):** `lora-case-013-amount-01` — `answer_contains` содержит `"2160400"`, который НЕ матчится с `"21604,00 рублей"` через `contains_norm` (нормализованный ответ содержит `"21604 00"`). Заменить на `"21604 00"` (или эквивалент, который матчится). Аналогично `lora-case-017-amount-01`: `"139650"` → `"1396 50"`.
2. **B1 (v6 audit, метрика):** 58 ambiguous не должны считаться QA-эталоном. Минимум — документировать; лучше — добавить `meta.ambiguous_amount=true`.
3. **N1 (audit):** не дублировать «00 коп.».
4. **N6 (audit):** stats/REPORT должны честно описывать, что восстановлено из v5 по спецификации (а не «байтово оригинальный v6»).

---

## 8. Что НЕ делать

- Не менять записи вне 72 amount + 14 draft (+ 3 fact_cleaned только при наличии доказательств).
- Не добавлять новые ID без отдельного решения.
- Не менять case_id/split.
- Не придумывать суммы/цитаты/doc_id — только из tool-контекста записи.
- Не превращать draft в «готовое судебное решение».
- Не удалять 58 ambiguous из train молча (см. §4).
- Не использовать сеть; не запускать обучение/тяжёлые процессы в этой задаче.
