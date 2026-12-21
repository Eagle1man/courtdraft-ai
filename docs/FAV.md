# FAV: факты, упоминания и события

Слой представления фактов для подготовки проекта судебного акта.
Первичная единица — **упоминание факта** (`FactMention`), вторичная —
**событие** (`UniqueEvent`), связь между ними — отдельная сущность
(`EventLink`) со своим статусом и автором решения.

## Зачем так

- Упоминание привязано к точному месту текста: `text[start:end] == quote`.
  Это единственная проверяемая единица — её можно подтвердить цитатой.
- Решение «это одно событие» — юридический вывод, а не факт текста.
  Поэтому оно хранится отдельно и не выдаётся за наблюдение.
- Ошибка склейки необратима, если события уже слиты. Упоминания
  не удаляются, поэтому границу всегда можно восстановить.

## Инварианты

| Инвариант | Где проверяется |
|---|---|
| `text[start:end] == quote` | `TextSpan`, `verify_span`, хранилище |
| Silver не используется как Gold | `assert_gold_annotation` |
| Gold extraction ≠ Gold legal | `assert_gold_separation` |
| Гипотеза не влияет на вывод | `EventLink.affects_output` |
| Терминальный статус не меняется | `can_transition`, `EventLinkDecision` |
| Вероятностная линковка только при APPROVED | `assert_probabilistic_allowed` |
| Копия не считается независимым источником | `SourceRegistry`, `classify_dependency` |
| Внешний адрес отклоняется до соединения | `assert_local_url` |

## Модули

| Модуль | Назначение |
|---|---|
| `schema.py` | контракты и инварианты, без побочных эффектов |
| `store.py` | append-only JSONL, версии через `supersedes` |
| `spans.py` | смещения, страницы, проверка цитаты |
| `ids.py` | детерминированные идентификаторы (uuid5) |
| `sources.py` | реестр источников и подсчёт независимости |
| `dependency.py` | копия / цитата / независимый текст |
| `eir_profiles.py` + `config/eir_profiles.v1.json` | профили событий |
| `eir.py` | детерминированная линковка и решения |
| `approval.py` | загрузка EIR-COST-1.0 и проверка хэша |
| `metrics.py` | VFS, MFR, покрытие по этапам, стоимость ошибок |
| `privacy.py` | Model View: обезличивание с сохранением признаков |
| `review.py` | карточки проверки и слепой режим |
| `egress.py` | LOCAL ONLY, fail-closed |

CGNAT 100.64.0.0/10 (Tailscale/ZeroTier) по умолчанию считается внешним:
он не RFC1918. Для стенда в tailnet включается явным флагом
`ALLOW_CGNAT_LOCAL_HOSTS=true`; публичные адреса не принимаются при любом
значении флага.

## Статусы связи

`LINK_CONFIRMED` — решение принято и обосновано.
`LINK_PROPOSED` — вероятностная гипотеза, на вывод не влияет.
`LINK_REQUIRES_REVIEW` — нужна проверка человеком.
`LINK_SEPARATE` — проверено: события разные.
`LINK_CONFLICT` — данные противоречат друг другу.
`LINK_UNRESOLVED` — недостаточно данных.

Разрешённые переходы — в `ALLOWED_LINK_TRANSITIONS`. Подтверждённый и
разделённый статусы терминальны: это решения, а не промежуточные шаги.

## Политика EIR-COST-1.0

Утверждение хранится в `data/cases/eir/EIR-COST-1.0.approval.json`
(каталог данных, не git). Загрузка:

```python
from app.fav.approval import default_approval_path, load_approval, assert_probabilistic_allowed

approval = load_approval(default_approval_path(settings.storage_dir))
assert_probabilistic_allowed(approval)   # PolicyNotApprovedError, если не утверждено
```

Хэш считается по `policy_id`, `policy_version`, `cost_policy`,
`deterministic_linking`, `probabilistic_linking`. Если веса изменили после
утверждения, `hash_verified=False`, и вероятностная линковка отключается.

## Типовой проход

```python
from app.fav import FavStore, build_span, classify_link, get_profile, link_mentions

span = build_span(text, 120, 180, page_offsets)
mention = FactMention(..., span=span)
store.append_mention(mention)

outcome = classify_link(mention, event, get_profile("DELIVERY"))
link = link_mentions(mention, event, profile=get_profile("DELIVERY"), now=now)
store.append_link(link)
```

## Ограничения текущего состояния

- production pool и parity с eval-пулом ещё не подключены к конвейеру;
- вероятностный кандидат-генератор не выдаёт гипотезы — только гейт и
  контракт под них;
- UI проверки — уровень карточек и `ReviewEvent`, без экрана;
- PII-детекция regex-эвристическая: это осознанное ограничение MVP.
