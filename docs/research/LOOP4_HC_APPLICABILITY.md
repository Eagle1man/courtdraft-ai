# Loop4-HC / Looped Qwen4-35B-A3B — применимость к CourtDraft

Дата: 2026-12-07
Статус: research note only. Ничего не внедрялось, зависимости не добавлялись.
Источники: карточка и код `0xBakeer/Loop4-HC-v3.0-Qwen4-35B-A3B`,
коллекция `0xBakeer/loop4-hc-v30-qwen4-35b-a3b`.

## 1. Что это (CONFIRMED по карточке и коду)

- Не полноценные веса, а sidecar: 17.41M параметров, 34.82 MB BF16
  (69.64 MB FP32), отдельные safetensors + JSON.
- «Pure zero-LoRA recurrent-depth adapter» под `Qwen/Qwen4-35B-A3B`
  (`qwen4_moe`, 40 слоёв, `hc_count=4`, hidden=2048, 256 routed experts,
  3-gram PLE).
- Базовые веса не меняются; LoRA ranks в релизе v3 = 0.
- Итерируется только Core `L12..27` (16 слоёв) `T=2` или `T=3` раза;
  Prelude `L0..11` и Coda `L28..39` — один раз.
- Мосты `DepthAttnRes`: workspace entry (rank 128, query_dim 64) перед
  каждым recurrent pass и cross-pass mixer на выходах `L15/19/23/27`.
- Режимы: Uniform `T=3` или Prompt-Split (`T_prompt=1 -> T_gen=3`),
  опционально LoopCD-Hidden.
- Sidecar «never merge & never quantize»: мосты работают в BF16/FP32.

## 2. Требования (CONFIRMED)

- Только `Qwen4-35B-A3B`: BF16/FP8/NVFP4/W4A16, EXL3, MLX (4/6/8 bit).
- vLLM: образ с `qwen4_moe`, `--trust-remote-code`, `--hf-overrides`
  с архитектурой `Loop4HCQwen4MoeForCausalLM`; плагин `vllm-loop4hc`.
  Ограничения кода: `tensor_parallel_size == 1`, `pipeline_parallel_size == 1`.
- MLX: `mlx>=0.30.0`, `mlx-lm>=0.30.0`, Apple Silicon.
- EXL3: ExLlamaV3 v1.7+, single GPU / layer split.
- Лицензия: Apache-2.0 (sidecar и база по README).
- Заявленные бенчмарки: 1x H200, `--think-cap 32768`.
- Минимальный VRAM/RAM, версии CUDA, Windows-совместимость — UNKNOWN.

## 3. Универсальность

**CONFIRMED: это model-family-specific обучаемый адаптер, не плагин к любой
HF-модели.** Геометрия (40 слоёв, core 12..28, mixers 15/19/23/27, hidden
2048, 256 experts, GDN/QSA/PLE/hyper-connection) зашита в конфиг и код.
Перенос на другую архитектуру требует нового mapping и, по смыслу,
переобучения.

## 4. Совместимость с нашими моделями

| Наш путь | Совместимость | Что ломается |
|---|---|---|
| `qwen2.5:1.5b` / `qwen3.5:4b` через Ollama GGUF | Нет | Нет GGUF/llama.cpp/ollama реализации; другой рантайм и формат весов |
| `DR-Tulu2-4B` + LoRA (HF/PEFT, Kaggle T4) | Нет | Sidecar — не LoRA-адаптер; кастомный forward и другие ключи весов |
| `transformers` + обычный PEFT | Нет | PEFT не вставляет recurrent-depth execution graph |
| Qwen4-35B-A3B + vLLM/MLX/EXL3 | Да, при наличии железа | Нужен отдельный стек, `trust-remote-code`, TP=1 |

Вывод: к текущему продукту и eval-стеку **напрямую не применимо**.

## 5. Железо

- 35B-A3B на RTX 3050 (≈4 GB VRAM) / 8 GB RAM — непрактично (HYPOTHESIS;
  точные веса/VRAM не заявлены).
- Даже 1.5B/4B looped-depth увеличивает compute на токен: latency скорее
  вырастет, память под per-pass KV/GDN кэши тоже.
- Смысл для малых моделей не доказан; их узкое место — retrieval,
  provenance, coverage и structured output, а не «глубина рассуждения».

## 6. Заявленные выгоды и доказательность

CONFIRMED как self-reported автором:
- macro +1.18 (Uniform T=3) на 1192 задачах, BF16;
- GPQA Diamond 43.9 → 51.0, AIME 2024 86.7 → 93.3, BBH 63.5 → 68.5;
- AIME 2025: +3.3 pp и −26.2% токенов; AIME 2024: −11.3% токенов;
- есть регрессии: HumanEval+ −3.1 pp, IFEval −4.5 pp и др.

UNKNOWN / не доказано:
- независимое воспроизведение, статистическая значимость, дисперсия;
- полная методология и end-to-end скрипты;
- перенос на другие задачи (юридические, русский язык, JSON-схемы,
  citation behavior, tool-use);
- реальная latency/cost выгода: T=3 — это три прохода по core.

## 7. Риски

- Хрупкая интеграция: monkey-patch внутренних API vLLM, `trust-remote-code`,
  зависимость от конкретного build.
- Supply chain: исполняемый код и веса из HF-репозитория.
- Память/latency: дополнительные per-pass кэши и compute.
- Качество: выигрыш не универсален, есть регрессии.
- Воспроизводимость: без зафиксированных весов/кода/ревизии/лицензии
  результат не повторить.
- Юридический риск: более «умная» генерация без provenance повышает риск
  убедительной галлюцинации.

## 8. Рекомендация

**Не внедрять. Отложить как research backlog.**

- No-go для production/runtime: Ollama GGUF, 1.5B/4B, 35B-A3B на 4 GB VRAM.
- Условный пилот возможен только offline, на отдельной GPU (T4/A100/H200),
  в HF/vLLM-стеке, с моделью класса 4B или DR-Tulu2-4B для сравнимости —
  и не в гражданском production path.
- Go-критерии пилота: публичные веса/код/лицензия; HF inference без
  неподдерживаемых патчей; одинаковый eval harness; улучшение
  `draft_coverage`/fact recall/citation precision без роста галлюцинаций;
  structured JSON не хуже baseline; latency/память в допустимых пределах.
- No-go, если улучшение видно только в формате JSON, но не в содержании,
  цитатах и coverage.

## 9. Что это не исправляет

- Не заменяет RAG.
- Не исправляет `draft_coverage=0.0` (V15), retrieval, provenance,
  verification и structured-output контракт.

Приоритеты для текущих болей: retrieval/tool-loop, provenance-first
evidence pack, schema/repair/validation, task routing и HITL.
