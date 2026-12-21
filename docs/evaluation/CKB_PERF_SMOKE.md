# CKB Perf Smoke (synthetic, CPU-only)

Дата: 2026-12-06  
Статус: **HYPOTHESIS / UNKNOWN** (smoke, не production SLO)  
Скрипт: `scripts/ckb_perf_smoke.py`

## Цель

Быстрый локальный perf-smoke для детерминированного CKB-контура без реальных данных, без сети и без production-изменений:

- canonical text build (`build_canonical_text`);
- source anchor verification (`verify_source_span`);
- CKB build pipeline (`run_ckb_build`) на временной SQLite DB.

Smoke нужен как дешёвый сигнал "что-то совсем не сломано по времени/памяти на синтетике". Это **не** benchmark качества, **не** нагрузочный тест и **не** production SLO.

## Что измеряется

| Метрика | Как измеряется | Статус |
|---|---|---|
| Wall time | `time.perf_counter()` вокруг фазы | CONFIRMED (в скрипте) |
| Python peak allocations | `tracemalloc` peak | CONFIRMED (Python allocs only) |
| RSS peak (best-effort) | stdlib OS API (`GetProcessMemoryInfo` на Windows / `resource` на POSIX) | UNKNOWN when unavailable |
| DB size | размер temp SQLite файла + `-wal/-shm` | CONFIRMED (temp DB only) |
| Spans verified/unverified | статус `CkbSourceSpan.validation_status` после build | CONFIRMED |
| Docs/pages/chars | счётчики синтетического генератора | CONFIRMED |

## Что НЕ измеряется

- LLM latency/tokens/call count (в этом smoke нет LLM).
- OCR, Qdrant, embeddings, network, UI.
- PostgreSQL поведение, конкуренция, фоновые воркеры.
- Реальные юридические документы/PII.
- GPU/RTX 3050 throughput/VRAM.

## Метод

- Данные: детерминированный синтетический генератор (seed=42), без PII.
- Форма данных: legacy-shaped case/document/page/evidence span/fact/event rows, достаточные для deterministic projection path в `run_ckb_build`.
- DB: временный файл SQLite (`sqlite+aiosqlite`) в temp dir, схема `Base.metadata.create_all`.
- Масштабы (в пределах CPU-only 8GB):

| Scale | Docs | Pages/doc | Chars/page | Spans/page | Total pages | Total chars (approx) |
|---|---:|---:|---:|---:|---:|---:|
| small | 2 | 2 | 400 | 2 | 4 | 1 600 |
| medium | 6 | 5 | 1200 | 3 | 30 | 36 000 |
| large | 12 | 8 | 1800 | 3 | 96 | 172 800 |

## Наблюдаемый smoke-run (локальная машина, HYPOTHESIS)

Команда:

```powershell
python scripts/ckb_perf_smoke.py --scales small,medium,large --md-out -
```

Результат (2026-12-06, Windows-11, Python 3.14.3, CPU count 4):

| Scale | Docs | Pages | Chars | Canonical ms | Verifier ms | Build ms | Spans verified/unverified | DB size | Peak RSS (best-effort) | Py peak (tracemalloc) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| small | 2 | 4 | 1600 | 0.90 | 1.34 | 3489.67 | 8/0 | 1.49 MiB | UNKNOWN | 2.14 MiB |
| medium | 6 | 30 | 36000 | 9.01 | 17.74 | 17376.96 | 90/0 | 1.98 MiB | UNKNOWN | 2.50 MiB |
| large | 12 | 96 | 172800 | 44.05 | 61.64 | 47927.22 | 288/0 | 3.54 MiB | UNKNOWN | 5.28 MiB |

Интерпретация (HYPOTHESIS): canonical/verifier на этой синтетике укладываются в миллисекунды/десятки миллисекунд; основной cost в smoke — DB/build pipeline (секунды) на SQLite + ORM. Это ожидаемо для локального smoke, но **не переносится** на production/реальные дела без отдельного baseline.

## Встроенные smoke tests

Скрипт содержит `--self-test` (без pytest-файла, т.к. задача ограничивает создаваемые файлы):

- generator deterministic (same seed/scale => identical payload);
- small case run on temp SQLite DB;
- expected fields present (canonical/verifier/build/counters/span counts).

Команда:

```powershell
python scripts/ckb_perf_smoke.py --self-test
```

## Ограничения / UNKNOWN

- UNKNOWN: production latency/SLO, p95/p99, конкуренция, реальный объём дел.
- UNKNOWN: поведение на PostgreSQL/Qdrant и при реальных OCR/LLM этапах.
- UNKNOWN: RTX 3050 (VRAM, latency under load) — требует отдельного запуска на целевой машине.
- HYPOTHESIS: рост времени build pipeline примерно линейный по объёму синтетики в этом диапазоне; на реальных данных может отличаться.
- RSS может быть `UNKNOWN` на части платформ (best-effort stdlib). `tracemalloc` показывает только Python-аллокации.
- Smoke не проверяет correctness юридического результата; только технический детерминированный контур CKB.

## Связь с budget-аудитом

См. `docs/audit/CKB_PERFORMANCE_BUDGET_AUDIT.md`: в репо нет persist-леджера latency/tokens/CPU/RAM per run/stage. Этот smoke закрывает только узкий локальный пробел (ручной воспроизводимый сигнал по canonical/verifier/build pipeline на синтетике) и не заменяет полноценный budget instrumentation.
