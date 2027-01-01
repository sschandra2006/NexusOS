from __future__ import annotations

"""
Exact full-weight LoRA Model Soup merger on CPU RAM.

Computes:
    W_soup = W_base + sum_i (w_i * scaling_i * (B_i @ A_i))
Never averages A and B separately (which adds cross-terms); instead accumulates exact
delta-W matrices in float32 per linear layer directly onto the base model weights, then
saves FP16 safetensors ready for GGUF quantization.
"""

import argparse
import json
from pathlib import Path

import torch
from safetensors.torch import load_file
from transformers import AutoModelForCausalLM, AutoTokenizer


def _load_lora_deltas(adapter_dir: Path) -> tuple[dict[str, tuple[torch.Tensor, torch.Tensor]], float]:
    cfg = json.loads((adapter_dir / "adapter_config.json").read_text(encoding="utf-8"))
    alpha = float(cfg["lora_alpha"])
    r = float(cfg["r"])
    scaling = alpha / r
    tensors = load_file(str(adapter_dir / "adapter_model.safetensors"), device="cpu")
    pairs: dict[str, list[torch.Tensor | None]] = {}
    for k, v in tensors.items():
        # Typical key: base_model.model.model.layers.0.self_attn.q_proj.lora_A.weight
        if ".lora_A." in k:
            param_name = k.replace("base_model.model.", "").split(".lora_A.")[0] + ".weight"
            pairs.setdefault(param_name, [None, None])[0] = v
        elif ".lora_B." in k:
            param_name = k.replace("base_model.model.", "").split(".lora_B.")[0] + ".weight"
            pairs.setdefault(param_name, [None, None])[1] = v
    resolved = {}
    for pname, (a, b) in pairs.items():
        if a is not None and b is not None:
            resolved[pname] = (a, b)
    return resolved, scaling


def main() -> int:
    ap = argparse.ArgumentParser(description="Build an exact delta-W LoRA Model Soup on CPU RAM")
    ap.add_argument("--base-model", default="Qwen/Qwen2.5-1.5B-Instruct")
    ap.add_argument("--adapters", nargs="+", required=True, help="Adapter dirs as path:weight")
    ap.add_argument("--out-dir", type=Path, required=True)
    args = ap.parse_args()

    parsed: list[tuple[Path, float]] = []
    for spec in args.adapters:
        if ":" in spec and not Path(spec).exists():
            p_str, w_str = spec.rsplit(":", 1)
            parsed.append((Path(p_str), float(w_str)))
        else:
            parsed.append((Path(spec), 1.0))

    total_w = sum(w for _, w in parsed)
    parsed = [(p, w / total_w) for p, w in parsed]
    print("[soup] Normalized adapters:", [(str(p), round(w, 4)) for p, w in parsed], flush=True)

    tok = AutoTokenizer.from_pretrained(args.base_model)
    model = AutoModelForCausalLM.from_pretrained(
        args.base_model,
        torch_dtype=torch.float16,
        device_map="cpu",
        low_cpu_mem_usage=True,
    )
    param_map = dict(model.named_parameters())

    accum: dict[str, torch.Tensor] = {}
    for adir, weight in parsed:
        deltas, scaling = _load_lora_deltas(adir)
        print(f"[soup] Loaded {len(deltas)} LoRA layers from {adir.name} (scaling={scaling}, w={weight:.4f})", flush=True)
        for pname, (a, b) in deltas.items():
            if pname not in param_map:
                raise KeyError(f"Parameter {pname} not found in base model")
            dw = (b.float() @ a.float()) * (scaling * weight)
            if pname in accum:
                accum[pname].add_(dw)
            else:
                accum[pname] = dw

    with torch.no_grad():
        for pname, dw in accum.items():
            param = param_map[pname]
            param.copy_((param.float() + dw).to(param.dtype))

    args.out_dir.mkdir(parents=True, exist_ok=True)
    model.save_pretrained(str(args.out_dir), safe_serialization=True, max_shard_size="2GB")
    tok.save_pretrained(str(args.out_dir))
    print(f"[soup] Saved exact FP16 Model Soup ({len(accum)} updated layers) to {args.out_dir}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
