"""LoRA fine-tuning for WeMM-Embedding-Omni (text-only retrieval MVP).

Trains contrastive embeddings with in-batch negatives.
Requires GPU for practical use. No PII should be in training data.
"""

from __future__ import annotations

import argparse
import json
import math
import random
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
                    self.rows.append({"query": str(obj["query"]), "positive": str(obj["positive"])})

    def __len__(self) -> int:
        return len(self.rows)

    def __getitem__(self, idx: int) -> dict[str, str]:
        return self.rows[idx]


def _pick_lora_targets(model: nn.Module) -> list[str]:
    candidates = ["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"]
    present: set[str] = set()
    for name, _ in model.named_modules():
        for c in candidates:
            if name.endswith(c):
                present.add(c)
    targets = [c for c in candidates if c in present]
    if not targets:
        raise RuntimeError("No LoRA target modules found; inspect model architecture")
    return targets


def _embed_texts(model: Any, processor: Any, texts: list[str], *, max_len: int, device: torch.device) -> torch.Tensor:
    inputs = processor(text=texts, padding=True, truncation=True, max_length=max_len, return_tensors="pt")
    inputs = {k: v.to(device) for k, v in inputs.items()}
    out = model(**inputs)
    emb = out.embeddings if hasattr(out, "embeddings") else out[0]
    emb = emb.float()
    emb = nn.functional.normalize(emb, p=2, dim=-1)
    return emb


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", required=True)
    parser.add_argument("--train", required=True)
    parser.add_argument("--eval", default=None)
    parser.add_argument("--output", required=True)
    parser.add_argument("--batch-size", type=int, default=4)
    parser.add_argument("--grad-accum", type=int, default=8)
    parser.add_argument("--epochs", type=int, default=1)
    parser.add_argument("--lr", type=float, default=2e-4)
    parser.add_argument("--max-len", type=int, default=512)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--temperature", type=float, default=0.02)
    args = parser.parse_args()

    random.seed(args.seed)
    torch.manual_seed(args.seed)
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    dtype = torch.bfloat16 if device.type == "cuda" else torch.float32

    processor = AutoProcessor.from_pretrained(args.model, trust_remote_code=True)
    model = AutoModel.from_pretrained(args.model, trust_remote_code=True, dtype=dtype)
    model.to(device)
    model.train()

    targets = _pick_lora_targets(model)
    config = LoraConfig(r=16, lora_alpha=32, lora_dropout=0.05, target_modules=targets, task_type="FEATURE_EXTRACTION")
    model = get_peft_model(model, config)
    model.print_trainable_parameters()

    ds = PairDataset(Path(args.train))
    if len(ds) < 2:
        raise RuntimeError("Need at least 2 training pairs")
    dl = DataLoader(ds, batch_size=args.batch_size, shuffle=True, drop_last=True)

    optimizer = torch.optim.AdamW(model.parameters(), lr=args.lr)
    total_steps = max(1, math.ceil(len(dl) / args.grad_accum) * args.epochs)
    scheduler = get_linear_schedule_with_warmup(optimizer, num_warmup_steps=max(1, total_steps // 20), num_training_steps=total_steps)

    step = 0
    optimizer.zero_grad(set_to_none=True)
    for epoch in range(args.epochs):
        pbar = tqdm(dl, desc=f"epoch {epoch+1}/{args.epochs}")
        for i, batch in enumerate(pbar, start=1):
            queries = list(batch["query"])
            positives = list(batch["positive"])
            q = _embed_texts(model, processor, queries, max_len=args.max_len, device=device)
            p = _embed_texts(model, processor, positives, max_len=args.max_len, device=device)
            logits = (q @ p.t()) / args.temperature
            labels = torch.arange(len(queries), device=device)
            loss = (nn.functional.cross_entropy(logits, labels) + nn.functional.cross_entropy(logits.t(), labels)) / 2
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
    processor.save_pretrained(str(out))
    meta = {
        "base_model": args.model,
        "train_rows": len(ds),
        "epochs": args.epochs,
        "batch_size": args.batch_size,
        "grad_accum": args.grad_accum,
        "lr": args.lr,
        "max_len": args.max_len,
        "temperature": args.temperature,
        "lora_targets": targets,
    }
    (out / "train_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"saved: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
