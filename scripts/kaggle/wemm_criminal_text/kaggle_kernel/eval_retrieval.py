"""Evaluate retrieval quality for WeMM-Embedding-Omni (baseline or LoRA adapter).

Модель использует собственный процессор (`processing_wemm_embedding.py`):
обычные аргументы Hugging Face (`padding`, `truncation`, `max_length`) она не
понимает. Текст готовится через ``processor.prepare(sample)`` по одному
образцу, батч собирается вручную — так же, как в ``inference.py``
чекпоинта. Параллельно форвард патчится: remote-code чекпоинта (особенно
при обёртке PEFT) может отвергать служебные kwargs transformers
(`return_dict`, `output_hidden_states` и т.п.) или считать без градиента;
патч оставляет ту же математику, но принимает лишние kwargs.

Запуск::

    python eval_retrieval.py --model tencent/WeMM-Embedding-Omni-0.9B --data eval.jsonl
"""

from __future__ import annotations

import argparse
import inspect
import json
import types
from pathlib import Path
from typing import Any

import torch
from torch import nn
from transformers import AutoModel, AutoProcessor


def _load_rows(path: Path) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    with path.open("r", encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            obj = json.loads(line)
            if isinstance(obj, dict) and obj.get("query") and obj.get("positive"):
                rows.append({"query": str(obj["query"]), "positive": str(obj["positive"])})
    return rows


def _patch_forward(model: Any) -> None:
    """Делает forward совместимым с PEFT/transformers kwargs.

    remote-code WeMM лежит в нескольких модулях (модель и EmbeddingOutput).
    Ищем символы по MRO. Для оценки достаточно и оригинальной функции, но она
    может быть задекорирована inference_mode; берём __wrapped__ когда есть.
    """
    modules: list[Any] = []
    for cls in type(model).__mro__:
        module = inspect.getmodule(cls)
        if module is not None and module not in modules:
            modules.append(module)
    if not modules:
        return
    compute = None
    output_cls = None
    for module in modules:
        if compute is None:
            compute = getattr(module, "compute_embedding", None)
        if output_cls is None:
            output_cls = getattr(module, "EmbeddingOutput", None)
    if compute is None or output_cls is None:
        return
    compute_fn = getattr(compute, "__wrapped__", compute)

    def forward(
        self: Any,
        input_ids: Any,
        attention_mask: Any,
        position_ids: Any = None,
        pixel_values: Any = None,
        image_grid_thw: Any = None,
        pixel_values_videos: Any = None,
        video_grid_thw: Any = None,
        audio_feature: Any = None,
        audio_lengths: Any = None,
        dimension: int | None = None,
        normalize: bool = True,
        **kwargs: Any,
    ) -> Any:
        # Служебные поля transformers/peft отбрасываются: эмбеддинг-форвард
        # их не использует, а строгий remote-code их отвергает.
        inputs = {
            "input_ids": input_ids,
            "attention_mask": attention_mask,
            "position_ids": position_ids,
            "pixel_values": pixel_values,
            "image_grid_thw": image_grid_thw,
            "pixel_values_videos": pixel_values_videos,
            "video_grid_thw": video_grid_thw,
            "audio_feature": audio_feature,
            "audio_lengths": audio_lengths,
        }
        return output_cls(
            embeddings=compute_fn(self, inputs, dimension, normalize=normalize)
        )

    model.forward = types.MethodType(forward, model)


def _embed_texts(
    model: Any,
    processor: Any,
    texts: list[str],
    *,
    max_len: int,
    device: torch.device,
    batch: int,
) -> torch.Tensor:
    """Векторизует тексты по одному образцу через processor.prepare."""
    vectors: list[torch.Tensor] = []
    with torch.inference_mode():
        for index in range(0, len(texts), batch):
            for text in texts[index : index + batch]:
                inputs = processor.prepare({"text": text, "media": []})
                inputs = {key: value.to(device) for key, value in inputs.items()}
                result = model(**inputs, dimension=max_len if max_len > 0 else None)
                embedding = getattr(result, "embeddings", None)
                if embedding is None:
                    raise RuntimeError("модель не вернула embeddings; проверьте AutoModel")
                vectors.append(nn.functional.normalize(embedding.float(), p=2, dim=-1).cpu())
    return torch.cat(vectors, dim=0)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", required=True)
    parser.add_argument("--adapter", default=None)
    parser.add_argument("--data", required=True)
    parser.add_argument(
        "--max-len",
        type=int,
        default=0,
        help="размерность эмбеддинга (0 — как в модели); не длина текста",
    )
    parser.add_argument("--batch", type=int, default=4)
    args = parser.parse_args()

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    dtype = torch.bfloat16 if device.type == "cuda" else torch.float32
    # Процессор берётся из базовой модели: адаптер LoRA его не меняет.
    processor = AutoProcessor.from_pretrained(args.model, trust_remote_code=True)
    model = AutoModel.from_pretrained(args.model, trust_remote_code=True, dtype=dtype)
    _patch_forward(model)
    if args.adapter:
        from peft import PeftModel

        model = PeftModel.from_pretrained(model, args.adapter)
        # PEFT мог переобернуть forward; патчим ещё раз на актуальном объекте.
        base = getattr(model, "get_base_model", lambda: model)()
        _patch_forward(base)
        _patch_forward(model)
    model.to(device).eval()

    rows = _load_rows(Path(args.data))
    if not rows:
        raise SystemExit("в выборке нет строк query/positive")
    queries = [r["query"] for r in rows]
    docs = [r["positive"] for r in rows]
    q_emb = _embed_texts(
        model, processor, queries, max_len=args.max_len, device=device, batch=args.batch
    )
    d_emb = _embed_texts(
        model, processor, docs, max_len=args.max_len, device=device, batch=args.batch
    )
    scores = q_emb @ d_emb.t()

    recall = {1: 0, 5: 0, 10: 0}
    mrr = 0.0
    for i in range(len(rows)):
        rank = torch.argsort(scores[i], descending=True).tolist()
        pos = rank.index(i) + 1
        for k in recall:
            if pos <= k:
                recall[k] += 1
        mrr += 1.0 / pos

    n = max(1, len(rows))
    result = {
        "rows": len(rows),
        "recall@1": recall[1] / n,
        "recall@5": recall[5] / n,
        "recall@10": recall[10] / n,
        "mrr": mrr / n,
        "dim": int(q_emb.shape[1]),
        "model": args.model,
        "adapter": args.adapter,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
