"""LoRA fine-tuning for WeMM-Embedding-Omni (text-only retrieval MVP).

Текст готовится собственным процессором чекпоинта: ``processor.prepare``
по одному образцу. Обычный HF-батчинг с ``padding=True`` здесь не работает —
у ``OmniProcessor`` нет таких аргументов.

Контрастивная функция потерь с in-batch негативами. Нужен GPU для
практического смысла; в обучающих данных не должно быть PII.
"""

from __future__ import annotations

import argparse
import inspect
import json
import math
import random
import types
from pathlib import Path
from typing import Any

import torch
from peft import LoraConfig, get_peft_model
from torch import nn
from torch.utils.data import DataLoader, Dataset
from tqdm import tqdm
from transformers import AutoModel, AutoProcessor, get_linear_schedule_with_warmup


class PairDataset(Dataset[dict[str, str]]):
    def __init__(self, path: Path) -> None:
        self.rows: list[dict[str, str]] = []
        with path.open("r", encoding="utf-8-sig") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                obj = json.loads(line)
                if isinstance(obj, dict) and obj.get("query") and obj.get("positive"):
                    self.rows.append(
                        {"query": str(obj["query"]), "positive": str(obj["positive"])}
                    )

    def __len__(self) -> int:
        return len(self.rows)

    def __getitem__(self, idx: int) -> dict[str, str]:
        return self.rows[idx]


def _make_trainable_forward(model: Any) -> None:
    """Делает forward пригодным для обучения.

    У чекпоинта ``EmbeddingForwardMixin.forward`` (и ``compute_embedding``)
    обёрнуты в ``@torch.inference_mode()``: граф не строится, и ``loss.backward()``
    падает с «element 0 of tensors does not require grad». Берём исходные
    функции через ``__wrapped__`` — так сохраняется ровно та же математика,
    что и при инференсе, но с автоградом.
    """
    # Класс модели (modeling_wemm_embedding.py) и функции эмбеддинга
    # (embedding_output.py) лежат в разных файлах remote-code, поэтому
    # ищем символы по модулям всех классов из MRO, а не только type(model).
    modules: list[Any] = []
    for cls in type(model).__mro__:
        module = inspect.getmodule(cls)
        if module is not None and module not in modules:
            modules.append(module)
    if not modules:
        raise RuntimeError("не удалось найти модуль remote-code модели")
    compute = None
    output_cls = None
    for module in modules:
        if compute is None:
            compute = getattr(module, "compute_embedding", None)
        if output_cls is None:
            output_cls = getattr(module, "EmbeddingOutput", None)
    if compute is None or output_cls is None:
        raise RuntimeError("в модулях модели нет compute_embedding/EmbeddingOutput")
    compute_fn = getattr(compute, "__wrapped__", None)
    if compute_fn is None:
        raise RuntimeError(
            "compute_embedding без __wrapped__: нельзя обойти inference_mode, "
            "обучение LoRA для этого чекпоинта невозможно без правки remote code"
        )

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
        # Служебные поля peft (inputs_embeds, return_dict, output_*) отбрасываются:
        # эмбеддинг-форвард их не использует.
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


def _pick_lora_targets(model: nn.Module) -> list[str]:
    candidates = [
        "q_proj",
        "k_proj",
        "v_proj",
        "o_proj",
        "gate_proj",
        "up_proj",
        "down_proj",
    ]
    present: set[str] = set()
    for name, _ in model.named_modules():
        for c in candidates:
            if name.endswith(c):
                present.add(c)
    targets = [c for c in candidates if c in present]
    if not targets:
        raise RuntimeError("No LoRA target modules found; inspect model architecture")
    return targets


def _embed_texts(
    model: Any,
    processor: Any,
    texts: list[str],
    *,
    device: torch.device,
) -> torch.Tensor:
    """Эмбеддинги для одного батча: по одному образцу, затем конкатенация."""
    vectors: list[torch.Tensor] = []
    for text in texts:
        inputs = processor.prepare({"text": text, "media": []})
        inputs = {key: value.to(device) for key, value in inputs.items()}
        result = model(**inputs)
        embedding = getattr(result, "embeddings", None)
        if embedding is None:
            raise RuntimeError("модель не вернула embeddings; проверьте AutoModel")
        vectors.append(embedding.float())
    return torch.cat(vectors, dim=0)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", required=True)
    parser.add_argument("--train", required=True)
    parser.add_argument("--eval", default=None)
    parser.add_argument("--output", required=True)
    parser.add_argument("--batch-size", type=int, default=2)
    parser.add_argument("--grad-accum", type=int, default=8)
    parser.add_argument("--epochs", type=int, default=1)
    parser.add_argument("--lr", type=float, default=2e-4)
    parser.add_argument("--max-len", type=int, default=0)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--temperature", type=float, default=0.02)
    args = parser.parse_args()

    random.seed(args.seed)
    torch.manual_seed(args.seed)
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    dtype = torch.bfloat16 if device.type == "cuda" else torch.float32

    processor = AutoProcessor.from_pretrained(args.model, trust_remote_code=True)
    model = AutoModel.from_pretrained(args.model, trust_remote_code=True, dtype=dtype)
    _make_trainable_forward(model)
    model.to(device)
    model.train()

    targets = _pick_lora_targets(model)
    config = LoraConfig(
        r=16,
        lora_alpha=32,
        lora_dropout=0.05,
        target_modules=targets,
        task_type="FEATURE_EXTRACTION",
    )
    model = get_peft_model(model, config)
    model.print_trainable_parameters()

    ds = PairDataset(Path(args.train))
    if len(ds) < 2:
        raise RuntimeError("Need at least 2 training pairs")
    dl = DataLoader(ds, batch_size=args.batch_size, shuffle=True, drop_last=True)
    if len(dl) == 0:
        raise RuntimeError("батч больше выборки: drop_last оставил ноль батчей")

    optimizer = torch.optim.AdamW(model.parameters(), lr=args.lr)
    total_steps = max(1, math.ceil(len(dl) / args.grad_accum) * args.epochs)
    scheduler = get_linear_schedule_with_warmup(
        optimizer,
        num_warmup_steps=max(1, total_steps // 20),
        num_training_steps=total_steps,
    )

    step = 0
    optimizer.zero_grad(set_to_none=True)
    for epoch in range(args.epochs):
        pbar = tqdm(dl, desc=f"epoch {epoch + 1}/{args.epochs}")
        for i, batch in enumerate(pbar, start=1):
            queries = list(batch["query"])
            positives = list(batch["positive"])
            q = _embed_texts(model, processor, queries, device=device)
            p = _embed_texts(model, processor, positives, device=device)
            q = nn.functional.normalize(q, p=2, dim=-1)
            p = nn.functional.normalize(p, p=2, dim=-1)
            logits = (q @ p.t()) / args.temperature
            labels = torch.arange(len(queries), device=device)
            loss = (
                nn.functional.cross_entropy(logits, labels)
                + nn.functional.cross_entropy(logits.t(), labels)
            ) / 2
            loss = loss / args.grad_accum
            loss.backward()
            if i % args.grad_accum == 0:
                optimizer.step()
                scheduler.step()
                optimizer.zero_grad(set_to_none=True)
                step += 1
            pbar.set_postfix(loss=float(loss.item() * args.grad_accum), step=step)

    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    model.save_pretrained(str(out))
    # Процессор весит немного, но без него оценка адаптера не воспроизводится.
    processor.save_pretrained(str(out))
    meta = {
        "base_model": args.model,
        "train_rows": len(ds),
        "epochs": args.epochs,
        "batch_size": args.batch_size,
        "grad_accum": args.grad_accum,
        "lr": args.lr,
        "dimension": args.max_len or None,
        "temperature": args.temperature,
        "lora_targets": targets,
    }
    (out / "train_meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(f"saved: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
