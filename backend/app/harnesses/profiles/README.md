# Harness profile manifests (Phase 3 scaffold)

These JSON manifests mirror the five required profiles with **honest, non-runnable** status:
- no invented `revision`, `quantization`, chat template, or token budgets;
- `vikhr7b_lora` remains `requires_adapter` (`adapter_id` unresolved);
- `qwen38_27b` remains `server_only` (not for 8 GB RAM / RTX 3050).

A profile becomes `active` only after:
1. pinning exact `model_id` + `revision` (+ `adapter_id`/revision for LoRA),
2. recording tokenizer/chat template and measured `max_context_tokens` / `max_output_tokens`,
3. measuring budgets with the target tokenizer (`harnesses.budgets.measure_token_budget`),
4. verifying `require_provenance=true`, `require_human_approval=true`, `allow_external_llm=false`.

Runtime routing remains strict (`ModelRouter`) and `model_harness_enabled` defaults to `false`.
