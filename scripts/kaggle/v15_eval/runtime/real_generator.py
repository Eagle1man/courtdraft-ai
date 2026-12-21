"""Реальный генератор для eval DR Tulu 2.

Загружает модель (base или base+LoRA), запускает агентный цикл
search/webterminal по документам дела и возвращает финальный ответ.
Без сети, без облака.
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

try:
    from .drtulu_parser import parse_response, validate_tool_call
    from .norm_corpus import norm_docs_for_question
    from .webterminal import WebTerminal, WebTerminalError
except ImportError:
    from drtulu_parser import parse_response, validate_tool_call
    from norm_corpus import norm_docs_for_question
    from webterminal import WebTerminal, WebTerminalError

try:
    from .v15_variants import V15Variant as _V15Variant
    from .v15_variants import augment_messages as _augment_v15_messages
    from .v15_variants import resolve_variant as _resolve_v15_variant
except ImportError:
    try:
        from v15_variants import V15Variant as _V15Variant
        from v15_variants import augment_messages as _augment_v15_messages
        from v15_variants import resolve_variant as _resolve_v15_variant
    except Exception:  # noqa: BLE001
        _augment_v15_messages = None
        _resolve_v15_variant = None
        _V15Variant = None


DEFAULT_MODEL_ID = "allenai/DR-Tulu2-4B"
DEFAULT_MAX_NEW_TOKENS = 768
DEFAULT_MAX_STEPS = 8
ALLOWED_TOOLS = {"search", "webterminal"}


def _tokenize(text: str) -> list[str]:
    return re.findall(r"[0-9a-zа-яё]+", (text or "").lower(), flags=re.IGNORECASE)


class CaseSearchIndex:
    """Простой BM25-поиск по документам дела."""

    def __init__(self, docs: dict[str, str], k1: float = 1.5, b: float = 0.75):
        self.docs = docs
        self.k1 = k1
        self.b = b
        self.doc_ids = list(docs.keys())
        self.doc_tokens: dict[str, list[str]] = {d: _tokenize(t) for d, t in docs.items()}
        self.doc_len = {d: len(toks) for d, toks in self.doc_tokens.items()}
        self.avgdl = (sum(self.doc_len.values()) / len(self.doc_len)) if self.doc_len else 1.0
        self.df: dict[str, int] = {}
        self.tf: dict[str, dict[str, int]] = {}
        for doc_id, toks in self.doc_tokens.items():
            counts: dict[str, int] = {}
            for tok in toks:
                counts[tok] = counts.get(tok, 0) + 1
            self.tf[doc_id] = counts
            for tok in counts:
                self.df[tok] = self.df.get(tok, 0) + 1
        self.n_docs = max(len(self.doc_ids), 1)

    def search(self, query: str, top_k: int = 5) -> list[dict[str, Any]]:
        q_tokens = _tokenize(query)
        if not q_tokens:
            return []
        scores: dict[str, float] = {d: 0.0 for d in self.doc_ids}
        for qt in q_tokens:
            df = self.df.get(qt, 0)
            if df == 0:
                continue
            idf = math.log(1 + (self.n_docs - df + 0.5) / (df + 0.5))
            for doc_id in self.doc_ids:
                tf = self.tf[doc_id].get(qt, 0)
                if tf <= 0:
                    continue
                denom = tf + self.k1 * (1 - self.b + self.b * self.doc_len[doc_id] / self.avgdl)
                scores[doc_id] += idf * (tf * (self.k1 + 1) / denom)
        # Подстрочный бонус для точных фраз/чисел из запроса.
        q_low = (query or "").lower()
        for doc_id, text in self.docs.items():
            if q_low and q_low in text.lower():
                scores[doc_id] += 2.0
        ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
        results = []
        for doc_id, score in ranked[:top_k]:
            if score <= 0:
                continue
            text = self.docs.get(doc_id, "")
            snippet = _make_snippet(text, query, max_len=240)
            results.append({"doc_id": doc_id, "score": round(float(score), 4), "snippet": snippet})
        return results


def _make_snippet(text: str, query: str, max_len: int = 240) -> str:
    low = (text or "").lower()
    q_tokens = _tokenize(query)
    pos = -1
    for qt in q_tokens:
        p = low.find(qt.lower())
        if p != -1 and (pos == -1 or p < pos):
            pos = p
    if pos == -1:
        pos = 0
    start = max(0, pos - 60)
    end = min(len(text), start + max_len)
    snippet = text[start:end].replace("\n", " ").strip()
    if start > 0:
        snippet = "..." + snippet
    if end < len(text):
        snippet = snippet + "..."
    return snippet


def classify_finish_reason(
    generated_tokens: int,
    last_token_id: int | None,
    eos_token_id: int | None,
    max_new_tokens: int,
) -> str:
    """Детерминированно классифицирует причину остановки генерации."""
    if generated_tokens == 0:
        return "empty"
    if max_new_tokens > 0 and generated_tokens >= max_new_tokens:
        return "length"
    if eos_token_id is not None and last_token_id == eos_token_id:
        return "eos"
    return "stop"


def load_case_docs(case_id: str, cases_dir: str | Path) -> dict[str, str]:
    path = Path(cases_dir) / f"{case_id}.json"
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    docs: dict[str, str] = {}
    for item in data.get("docs") or data.get("documents") or []:
        if not isinstance(item, dict):
            continue
        doc_id = str(item.get("doc_id") or item.get("id") or item.get("filename") or "").strip()
        if not doc_id:
            continue
        docs[doc_id] = str(item.get("text") or item.get("content") or "")
    return docs


def extract_case_id(messages: list[dict[str, Any]], example: dict[str, Any] | None = None) -> str | None:
    if isinstance(example, dict):
        case_id = str(example.get("case_id") or "").strip()
        if case_id:
            return case_id
    for msg in messages:
        if msg.get("role") != "user":
            continue
        content = str(msg.get("content") or "")
        m = re.search(r"(?:дело|case)\s*[:#]?\s*([A-Za-z0-9_.\-]+)", content, flags=re.IGNORECASE)
        if m:
            return m.group(1).strip()
    return None


def initial_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Оставляет system+user контекст до начала агентной траектории."""
    last_user = -1
    for i, msg in enumerate(messages):
        if msg.get("role") == "user":
            last_user = i
    if last_user == -1:
        return [dict(m) for m in messages]
    return [dict(m) for m in messages[: last_user + 1]]


class RealGenerator:
    """Генератор на базе DR Tulu/Qwen с агентным циклом tool-calls."""

    def __init__(
        self,
        model_id: str = DEFAULT_MODEL_ID,
        adapter_path: str | Path | None = None,
        cases_dir: str | Path = "pilot/cases",
        device_map: str | dict[str, Any] | None = "auto",
        max_new_tokens: int = DEFAULT_MAX_NEW_TOKENS,
        max_steps: int = DEFAULT_MAX_STEPS,
        load_in_4bit: bool = True,
        torch_dtype: str | None = "auto",
        variant: str | None = None,
    ):
        self.model_id = model_id
        self.adapter_path = Path(adapter_path) if adapter_path else None
        self.cases_dir = Path(cases_dir)
        self.device_map = device_map
        self.max_new_tokens = max_new_tokens
        self.max_steps = max_steps
        self.load_in_4bit = load_in_4bit
        self.torch_dtype = torch_dtype
        self._model = None
        self._tokenizer = None
        self._loaded = False
        self._adapter_loaded = False
        self._load_error: str | None = None
        self._v15_variant = self._resolve_variant(variant)
        self.last_raw_output: str | None = None
        self.last_parse_status: str | None = None
        self.last_finish_reason: str | None = None
        self.last_generated_tokens: int | None = None
        self.last_truncated: bool | None = None
        self.answer_finish_reason: str | None = None
        self.answer_generated_tokens: int | None = None
        self.answer_truncated: bool | None = None

    @property
    def adapter_loaded(self) -> bool:
        return self._adapter_loaded

    @property
    def load_error(self) -> str | None:
        return self._load_error

    @property
    def v15_variant(self) -> str:
        value = self._v15_variant
        return value.value if hasattr(value, "value") else str(value)

    @staticmethod
    def _resolve_variant(variant: str | None):
        if _resolve_v15_variant is None:
            if variant is None:
                import os

                raw = os.getenv("COURTDRAFT_V15_VARIANT") or os.getenv("V15_VARIANT") or "baseline"
                return str(raw).strip().lower() or "baseline"
            return variant
        import os

        env = dict(os.environ)
        if variant is not None and str(variant).strip():
            env["V15_VARIANT"] = str(variant)
        return _resolve_v15_variant(env)

    def set_variant(self, variant: str) -> None:
        self._v15_variant = self._resolve_variant(variant)

    def _augment_prompt_messages(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if _augment_v15_messages is None or _V15Variant is None:
            return [dict(m) for m in messages]
        variant = self._v15_variant
        if isinstance(variant, str):
            try:
                variant = _V15Variant(variant.lower())
            except Exception:  # noqa: BLE001
                variant = _V15Variant.BASELINE
        if variant == _V15Variant.BASELINE:
            return [dict(m) for m in messages]
        return _augment_v15_messages(messages, variant)

    def _record_answer(self, raw: str, answer_text: str | None) -> None:
        self.last_raw_output = raw
        if answer_text is None:
            self.last_parse_status = "no_answer"
        else:
            try:
                parsed = json.loads(answer_text)
                self.last_parse_status = "valid_json" if isinstance(parsed, dict) else "answer_not_object"
            except Exception:  # noqa: BLE001
                self.last_parse_status = "invalid_json"

    def load(self) -> None:
        if self._loaded:
            return
        try:
            import torch
            from transformers import (
                AutoModelForCausalLM,
                AutoTokenizer,
                BitsAndBytesConfig,
            )
            try:
                from transformers import AutoModelForImageTextToText
            except Exception:  # noqa: BLE001
                AutoModelForImageTextToText = None
            try:
                from transformers import Qwen3_5ForConditionalGeneration
            except Exception:  # noqa: BLE001
                Qwen3_5ForConditionalGeneration = None
        except Exception as exc:
            self._load_error = f"import_error:{exc}"
            raise

        quant_config = None
        if self.load_in_4bit:
            compute_dtype = getattr(torch, "bfloat16", torch.float16)
            quant_config = BitsAndBytesConfig(
                load_in_4bit=True,
                bnb_4bit_quant_type="nf4",
                bnb_4bit_use_double_quant=True,
                bnb_4bit_compute_dtype=compute_dtype,
            )

        dtype_arg: Any = "auto"
        if self.torch_dtype == "auto" or self.torch_dtype is None:
            dtype_arg = "auto"
        elif isinstance(self.torch_dtype, str):
            dtype_arg = getattr(torch, self.torch_dtype, "auto")

        model_kwargs: dict[str, Any] = {"device_map": self.device_map, "trust_remote_code": True}
        if quant_config is not None:
            model_kwargs["quantization_config"] = quant_config
        if dtype_arg is not None:
            model_kwargs["torch_dtype"] = dtype_arg

        last_err: Exception | None = None
        model = None
        # Training loaded this checkpoint successfully with AutoModelForCausalLM;
        # try it first so eval uses the same class and memory profile.
        for cls in (AutoModelForCausalLM, AutoModelForImageTextToText, Qwen3_5ForConditionalGeneration):
            if cls is None:
                continue
            try:
                model = cls.from_pretrained(self.model_id, **model_kwargs)
                break
            except Exception as exc:  # noqa: BLE001
                last_err = exc
        if model is None:
            self._load_error = f"model_load_error:{last_err}"
            raise RuntimeError(self._load_error)

        tokenizer = AutoTokenizer.from_pretrained(self.model_id, trust_remote_code=True)
        if tokenizer.pad_token_id is None and tokenizer.eos_token_id is not None:
            tokenizer.pad_token = tokenizer.eos_token

        self._model = model
        self._tokenizer = tokenizer
        self._loaded = True

        if self.adapter_path and self.adapter_path.exists():
            self._load_adapter(self.adapter_path)
        else:
            self._adapter_loaded = False

    def _load_adapter(self, adapter_path: Path) -> None:
        try:
            from peft import PeftModel
        except Exception as exc:
            self._load_error = f"peft_import_error:{exc}"
            raise
        self._model = PeftModel.from_pretrained(self._model, str(adapter_path))
        self._adapter_loaded = True

    def _resolve_tools(self, tools: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
        if tools:
            return tools
        return [
            {
                "type": "function",
                "function": {
                    "name": "search",
                    "description": "Search case documents by query. Returns doc_id and snippet.",
                    "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "webterminal",
                    "description": "Read-only terminal over case documents: browse/head/tail/sed/wc/rg.",
                    "parameters": {"type": "object", "properties": {"command": {"type": "string"}}, "required": ["command"]},
                },
            },
        ]

    def generate(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        max_new_tokens: int | None = None,
        **_: Any,
    ) -> str:
        self.load()
        assert self._model is not None and self._tokenizer is not None
        import torch

        max_new_tokens = int(max_new_tokens or self.max_new_tokens)
        chat_tools = self._resolve_tools(tools)
        prompt_messages = [dict(m) for m in messages]

        template_kwargs: dict[str, Any] = {"tokenize": False, "add_generation_prompt": True}
        try:
            prompt_text = self._tokenizer.apply_chat_template(prompt_messages, tools=chat_tools, **template_kwargs)
        except Exception:  # noqa: BLE001
            prompt_text = self._tokenizer.apply_chat_template(prompt_messages, **template_kwargs)

        inputs = self._tokenizer(prompt_text, return_tensors="pt")
        try:
            model_device = next(self._model.parameters()).device
        except StopIteration:
            model_device = getattr(self._model, "device", None)
        if model_device is not None:
            inputs = {k: v.to(model_device) for k, v in inputs.items()}

        with torch.inference_mode():
            output_ids = self._model.generate(
                **inputs,
                max_new_tokens=max_new_tokens,
                do_sample=False,
                pad_token_id=self._tokenizer.pad_token_id,
                eos_token_id=self._tokenizer.eos_token_id,
            )
        input_len = inputs["input_ids"].shape[-1]
        generated = output_ids[0][input_len:]
        generated_tokens = int(generated.shape[-1])
        last_token_id = int(generated[-1].item()) if generated_tokens > 0 else None
        eos_token_id = getattr(self._tokenizer, "eos_token_id", None)
        finish_reason = classify_finish_reason(
            generated_tokens=generated_tokens,
            last_token_id=last_token_id,
            eos_token_id=eos_token_id,
            max_new_tokens=max_new_tokens,
        )
        self.last_generated_tokens = generated_tokens
        self.last_finish_reason = finish_reason
        self.last_truncated = finish_reason == "length"
        return self._tokenizer.decode(generated, skip_special_tokens=False).strip()

    def _execute_tool(self, name: str, params: dict[str, str], terminal: WebTerminal, index: CaseSearchIndex, case_id: str | None = None) -> str:
        if name == "search":
            query = params.get("query") or params.get("q") or ""
            results = index.search(query, top_k=5)
            return json.dumps({"tool": "search", "status": "ok", "query": query, "results": results, "count": len(results)}, ensure_ascii=False)
        if name == "webterminal":
            command = params.get("command") or params.get("cmd") or ""
            # Models often try `browse <case_id>` before searching. Return the
            # document list instead of a hard error so the agent can recover.
            parts = command.split()
            if case_id and len(parts) == 2 and parts[0] == "browse" and parts[1] == case_id:
                docs = "\n".join(sorted(terminal.docs))
                return json.dumps(
                    {
                        "tool": "webterminal",
                        "status": "ok",
                        "command": command,
                        "output": f"Case documents:\n{docs}\nUse browse <doc_id>.",
                    },
                    ensure_ascii=False,
                )
            try:
                out = terminal.execute(command)
                return json.dumps({"tool": "webterminal", "status": "ok", "command": command, "output": out}, ensure_ascii=False)
            except WebTerminalError as exc:
                err = str(exc)
                payload: dict[str, Any] = {"tool": "webterminal", "status": "error", "command": command, "error": err}
                if "doc_not_found" in err:
                    docs = "\n".join(sorted(terminal.docs))
                    payload["hint"] = "Документ не найден. Используй search по ключевым словам или выбери doc_id из списка."
                    payload["available_docs"] = sorted(terminal.docs)
                    payload["output"] = f"doc_not_found. Доступные документы:\n{docs}"
                return json.dumps(payload, ensure_ascii=False)
        return json.dumps({"tool": name, "status": "error", "error": "unknown_tool"}, ensure_ascii=False)

    @staticmethod
    def _tool_call_key(name: str, params: dict[str, str]) -> str:
        # Канонический ключ для детекции повторов: имя + отсортированные параметры.
        return json.dumps({"name": name, "params": params}, ensure_ascii=False, sort_keys=True)

    def run_agent(
        self,
        messages: list[dict[str, Any]],
        case_id: str | None = None,
        tools: list[dict[str, Any]] | None = None,
        example: dict[str, Any] | None = None,
    ) -> str:
        case_id = case_id or extract_case_id(messages, example)
        self.last_trace: list[dict[str, Any]] = []
        self.last_raw_output = None
        self.last_parse_status = None
        self.last_finish_reason = None
        self.last_generated_tokens = None
        self.last_truncated = None
        self.answer_finish_reason = None
        self.answer_generated_tokens = None
        self.answer_truncated = None
        if not case_id:
            fallback_msg = '<answer>{"answer":"Не указан case_id для поиска по делу.","citations":[],"norms":[],"needs_review":true,"gaps":["missing_case_id"]}</answer>'
            self.last_raw_output = fallback_msg
            self.last_parse_status = "fallback_missing_case_id"
            self.answer_finish_reason = "fallback"
            self.answer_generated_tokens = None
            self.answer_truncated = False
            return fallback_msg
        docs = load_case_docs(case_id, self.cases_dir)
        if not docs:
            fallback_msg = '<answer>{"answer":"Документы дела не найдены.","citations":[],"norms":[],"needs_review":true,"gaps":["case_not_found"]}</answer>'
            self.last_raw_output = fallback_msg
            self.last_parse_status = "fallback_case_not_found"
            self.answer_finish_reason = "fallback"
            self.answer_generated_tokens = None
            self.answer_truncated = False
            return fallback_msg
        # Корпус НПА подключается теми же документами: поиск обещает law corpus,
        # значит норма должна быть доступна через search/browse, а не по памяти.
        question_text = ""
        for msg in messages:
            if msg.get("role") == "user":
                question_text = str(msg.get("content") or "")
        for doc in norm_docs_for_question(question_text, cases_dir=self.cases_dir).values():
            docs.setdefault(str(doc["doc_id"]), str(doc["text"]))
        terminal = WebTerminal(docs={k: _as_case_doc(k, v) for k, v in docs.items()})
        index = CaseSearchIndex(docs)

        prompt = self._augment_prompt_messages(initial_messages(messages))
        all_text: list[str] = []
        seen_tool_calls: dict[str, int] = {}
        for _ in range(self.max_steps):
            raw = self.generate(prompt, tools=tools)
            all_text.append(raw)
            parsed = parse_response(raw)
            if parsed.answer_text is not None:
                if "<answer>" in raw:
                    self.answer_finish_reason = self.last_finish_reason
                    self.answer_generated_tokens = self.last_generated_tokens
                    self.answer_truncated = self.last_truncated
                    self._record_answer(raw, parsed.answer_text)
                    return raw
                wrapped = f"<answer>{parsed.answer_text}</answer>"
                self.answer_finish_reason = self.last_finish_reason
                self.answer_generated_tokens = self.last_generated_tokens
                self.answer_truncated = self.last_truncated
                self._record_answer(wrapped, parsed.answer_text)
                return wrapped
            if not parsed.tool_calls:
                prompt.append({"role": "assistant", "content": raw})
                prompt.append({"role": "user", "content": "Верни финальный ответ в формате <answer>{...json...}</answer>."})
                continue

            prompt.append({"role": "assistant", "content": raw})
            for call in parsed.tool_calls:
                errs = validate_tool_call(call, allowed_tools=ALLOWED_TOOLS)
                call_key = self._tool_call_key(call.name, call.parameters)
                seen_tool_calls[call_key] = seen_tool_calls.get(call_key, 0) + 1
                repeated = seen_tool_calls[call_key] >= 2

                trace_entry: dict[str, Any] = {
                    "name": call.name,
                    "parameters": call.parameters,
                    "errors": errs,
                }
                if repeated:
                    trace_entry["repeated"] = True
                self.last_trace.append(trace_entry)

                if repeated:
                    fallback_msg = (
                        '<answer>{"answer":"Агент зациклился на повторном вызове инструмента.",'
                        '"citations":[],"norms":[],"needs_review":true,"gaps":["repeated_tool_call"]}</answer>'
                    )
                    self._record_answer(fallback_msg, parse_response(fallback_msg).answer_text)
                    self.answer_finish_reason = "fallback"
                    self.answer_generated_tokens = None
                    self.answer_truncated = False
                    return fallback_msg

                if errs:
                    result = json.dumps({"tool": call.name, "status": "error", "errors": errs}, ensure_ascii=False)
                else:
                    result = self._execute_tool(call.name, call.parameters, terminal, index, case_id=case_id)
                # Роль tool соответствует chat_template DR Tulu/Qwen: шаблон сам оборачивает
                # content в <tool_response> и рендерит как user-turn. Эквивалентный user+<tool_response>
                # даёт тот же текст, но role="tool" — нативная форма шаблона.
                prompt.append({"role": "tool", "content": result})

        joined = "\n".join(all_text)
        m = re.search(r"<answer>.*?</answer>", joined, flags=re.DOTALL)
        if m:
            final = m.group(0)
            self.answer_finish_reason = self.last_finish_reason
            self.answer_generated_tokens = self.last_generated_tokens
            self.answer_truncated = self.last_truncated
            self._record_answer(final, parse_response(final).answer_text)
            return final
        fallback = '<answer>{"answer":"Не удалось получить финальный ответ в лимите шагов.","citations":[],"norms":[],"needs_review":true,"gaps":["max_steps_exceeded"]}</answer>'
        self._record_answer(fallback, None)
        self.answer_finish_reason = "fallback"
        self.answer_generated_tokens = None
        self.answer_truncated = False
        return fallback

    def __call__(self, messages: list[dict[str, Any]], **kwargs: Any) -> str:
        example = kwargs.get("example") if isinstance(kwargs.get("example"), dict) else None
        tools = kwargs.get("tools") if isinstance(kwargs.get("tools"), list) else None
        case_id = kwargs.get("case_id")
        try:
            return self.run_agent(messages, case_id=case_id, tools=tools, example=example)
        except Exception as exc:  # noqa: BLE001
            err = str(exc).replace('"', "'")
            fallback_msg = f'<answer>{{"answer":"generator_error:{err}","citations":[],"norms":[],"needs_review":true,"gaps":["generator_error"]}}</answer>'
            self.last_raw_output = fallback_msg
            self.last_parse_status = "generator_error"
            self.answer_finish_reason = "fallback"
            self.answer_generated_tokens = None
            self.answer_truncated = False
            return fallback_msg


def _as_case_doc(doc_id: str, text: str):
    try:
        from .webterminal import CaseDocument
    except ImportError:
        from webterminal import CaseDocument
    return CaseDocument(doc_id=doc_id, text=text)


def build_real_generators(
    *,
    cases_dir: str | Path = "pilot/cases",
    model_id: str = DEFAULT_MODEL_ID,
    base_adapter: str | Path | None = None,
    lora_adapter: str | Path | None = None,
    load_in_4bit: bool = True,
    max_new_tokens: int = DEFAULT_MAX_NEW_TOKENS,
    max_steps: int = DEFAULT_MAX_STEPS,
    variant: str | None = None,
) -> dict[str, RealGenerator]:
    """Создаёт генераторы для рук drtulu_base и drtulu_lora.

    Если LoRA-адаптер не найден, drtulu_lora явно работает как base.
    """
    base = RealGenerator(
        model_id=model_id,
        adapter_path=base_adapter,
        cases_dir=cases_dir,
        load_in_4bit=load_in_4bit,
        max_new_tokens=max_new_tokens,
        max_steps=max_steps,
        variant=variant,
    )
    lora_path = Path(lora_adapter) if lora_adapter else None
    if lora_path and not lora_path.exists():
        lora_path = None
    lora = RealGenerator(
        model_id=model_id,
        adapter_path=lora_path,
        cases_dir=cases_dir,
        load_in_4bit=load_in_4bit,
        max_new_tokens=max_new_tokens,
        max_steps=max_steps,
        variant=variant,
    )
    return {"drtulu_base": base, "drtulu_lora": lora}
